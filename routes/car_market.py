"""Рынок машин между игроками (шаг 18Б).

Правила те же, что у рынка номеров (market_rules: цена, комиссия, лимит лотов, частота
запросов), транзакции — тот же market._run_tx. Лоты лежат в отдельной коллекции car_listings
(рынок номеров читает listings, машина там сломала бы его ответы).

Покупка — смена владельца той же записи гаража (uid, лайки и история остаются):
car_items.transfer_car. Номер с машины остаётся на складе продавца, закрепление снимается,
машина уходит из профиля и защиты дуэлей продавца. Купить модель, которая уже есть, нельзя
(правило «одна модель на игрока», код same_model), свою машину — тоже (код own_listing).
garage.price_paid не меняется: выкуп магазином считается от первой покупки в магазине, иначе
продажа «другу» по завышенной цене с последующим выкупом создавала бы лавры.

Пока машина выставлена (garage.listing_id), её нельзя продать магазину; изъятие админом
закрывает лот (car_items.end_car). Блокировки между игроками не проверяются — как у номеров.

Колбэк транзакции может выполниться повторно: внутри только операции с БД; id лота
создаётся заранее, уведомления (WS balance и market_sold с kind=car, сообщение бота) — после
коммита.

Эндпоинты (префикс /api): POST /market/cars/list, /market/cars/cancel, /market/cars/buy;
GET /market/cars/listings (фильтры, страницы), GET /market/cars/my.
"""
import html
import logging
import math
import re
from datetime import datetime, timezone
from typing import Any

from bson import ObjectId
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError

import cars_data
import market_rules as mr
from auth import get_current_user
from db import get_car_listings, get_garage, get_transactions, get_users, make_transaction_doc
from routes.market import _get_user, _oid, _rate_limit, _run_tx, _spawn
from routes.profile import is_vip_active
from services import car_items, cosmetics, history, realtime
from services.realtime import publish_balance, publish_car_sold

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api", tags=["car_market"])

ERR_NO_PROFILE = "Профиль не найден. Сначала пройдите регистрацию."
ERR_NO_CAR = "Этой машины нет в вашем гараже."
ERR_LISTED = "Эта машина уже выставлена на рынок."
ERR_GONE = "Эта машина уже продана или снята с продажи."
ERR_OWN = "Нельзя купить свою машину."
ERR_SAME_MODEL = "У вас уже есть такая модель. В гараже может быть только одна машина каждой модели."
ERR_NOT_FOUND = "Объявление не найдено."
ERR_NOT_MINE = "Это объявление не ваше."
ERR_CLOSED = "Объявление уже закрыто: машина продана или снята с продажи."

TX_BUY = "car_market_buy"     # тип операции покупателя в transactions
TX_SALE = "car_market_sale"   # тип операции продавца

# Сортировки списка лотов (подходят под индексы car_listings)
SORT_ORDERS = {
    "new": [("created_at", -1), ("_id", -1)],
    "price_asc": [("price", 1), ("created_at", -1), ("_id", -1)],
    "price_desc": [("price", -1), ("created_at", -1), ("_id", -1)],
    "tier": [("tier", -1), ("price", 1), ("_id", -1)],
}


class CodedHTTPException(HTTPException):
    """Ошибка с машинным кодом: main.py отдаёт {"error": текст, "code": код}."""

    def __init__(self, status_code: int, code: str, detail: str):
        super().__init__(status_code, detail)
        self.code = code


def public_listing(doc: dict, uid: int, people: dict | None = None) -> dict:
    """Лот для клиента: машина в публичном формате (как в гараже и топе), без номера и цены покупки.
    people — продавцы с видом (cosmetics.load_people): актуальный ник и тег (шаг 20)."""
    car = cars_data.get_car(doc["car_id"])
    return {
        "id": str(doc["_id"]),
        "uid": doc["uid"],
        "car_id": doc["car_id"],
        "title": doc["title"],
        "tier": doc["tier"],
        "car": cars_data.public_car(car) if car else None,
        "price": doc["price"],
        "seller_id": doc["seller_id"],
        **cosmetics.seller_fields(doc["seller_nickname"], (people or {}).get(doc["seller_id"])),
        "is_mine": doc["seller_id"] == uid,
        "status": doc["status"],
        "created_at": doc["created_at"].isoformat() if doc.get("created_at") else None,
    }


# ---------- Сервисные функции ----------
async def list_car(uid: int, item_uid: str, price: int) -> tuple[dict, int]:
    """Выставить свою машину (по uid). Возвращает (документ лота, баланс лавров)."""
    users, garage, listings = get_users(), get_garage(), get_car_listings()
    now = datetime.now(timezone.utc)
    listing_id = ObjectId()   # заранее: повтор колбэка не меняет id

    async def tx(session):
        # 1. Запись в документ игрока сериализует параллельные выставления: лимит не обходится
        user = await users.find_one_and_update(
            {"telegram_id": uid}, {"$set": {"market_touch_at": now}},
            return_document=ReturnDocument.AFTER, session=session)
        if user is None:
            raise HTTPException(404, ERR_NO_PROFILE)
        limit = mr.listing_limit(is_vip_active(user))
        if await listings.count_documents({"seller_id": uid, "status": "active"},
                                          session=session) >= limit:
            raise HTTPException(400, f"Достигнут лимит активных объявлений машин: {limit}.")

        # 2. Отмечаем машину лотом, только если она своя и ещё не выставлена
        doc = await garage.find_one_and_update(
            {"user_id": uid, "uid": item_uid, "listing_id": {"$exists": False}},
            {"$set": {"listing_id": listing_id}},
            return_document=ReturnDocument.AFTER, session=session)
        if doc is None:
            if await garage.find_one({"user_id": uid, "uid": item_uid}, {"_id": 1}, session=session):
                raise CodedHTTPException(409, "already_listed", ERR_LISTED)
            raise HTTPException(404, ERR_NO_CAR)
        car = cars_data.get_car(doc["car_id"]) or {"title": None, "tier": None}

        listing = {
            "_id": listing_id, "uid": item_uid, "garage_id": doc["_id"], "car_id": doc["car_id"],
            "title": car["title"], "title_lower": (car["title"] or "").lower(), "tier": car["tier"],
            "seller_id": uid, "seller_nickname": user["nickname"], "price": price,
            "status": "active", "created_at": now, "closed_at": None, "buyer_id": None,
        }
        await listings.insert_one(dict(listing), session=session)
        return listing, user["laurels"]

    try:
        return await _run_tx(tx)
    except DuplicateKeyError:   # страховка: частичный уникальный индекс по uid активных лотов
        raise CodedHTTPException(409, "already_listed", ERR_LISTED)


async def cancel_car_listing(uid: int, listing_id: ObjectId) -> dict:
    """Снять своё активное объявление: лот закрывается, у машины снимается отметка лота."""
    listings, garage = get_car_listings(), get_garage()
    now = datetime.now(timezone.utc)

    async def tx(session):
        listing = await listings.find_one_and_update(
            {"_id": listing_id, "seller_id": uid, "status": "active"},
            {"$set": {"status": "cancelled", "close_reason": "seller", "closed_at": now}},
            return_document=ReturnDocument.AFTER, session=session)
        if listing is None:
            cur = await listings.find_one({"_id": listing_id}, {"seller_id": 1}, session=session)
            if cur is None:
                raise HTTPException(404, ERR_NOT_FOUND)
            if cur["seller_id"] != uid:
                raise HTTPException(403, ERR_NOT_MINE)
            raise HTTPException(409, ERR_CLOSED)
        await garage.update_one({"_id": listing["garage_id"], "user_id": uid, "listing_id": listing_id},
                                {"$unset": {"listing_id": ""}}, session=session)
        return listing

    return await _run_tx(tx)


async def buy_car_listing(buyer_id: int, listing_id: ObjectId) -> dict:
    """Покупка машины. ВСЁ в одной транзакции: лот, лавры обоих, смена владельца записи
    гаража (car_items.transfer_car), transactions и событие car_market. Цена — из лота."""
    users, listings, garage = get_users(), get_car_listings(), get_garage()
    now = datetime.now(timezone.utc)

    async def tx(session):
        # 1. «Замок»: закрываем лот. Второй покупатель упрётся в конфликт записи и увидит sold
        listing = await listings.find_one_and_update(
            {"_id": listing_id, "status": "active", "seller_id": {"$ne": buyer_id}},
            {"$set": {"status": "sold", "closed_at": now, "buyer_id": buyer_id}},
            return_document=ReturnDocument.AFTER, session=session)
        if listing is None:
            cur = await listings.find_one({"_id": listing_id}, {"seller_id": 1, "status": 1},
                                          session=session)
            if cur and cur["status"] == "active" and cur["seller_id"] == buyer_id:
                raise CodedHTTPException(400, "own_listing", ERR_OWN)
            raise CodedHTTPException(409, "gone", ERR_GONE)

        # 2. Одна модель на игрока (страхует и уникальный индекс garage (user_id, car_id))
        if await garage.find_one({"user_id": buyer_id, "car_id": listing["car_id"]}, {"_id": 1},
                                 session=session):
            raise CodedHTTPException(409, "same_model", ERR_SAME_MODEL)

        price = listing["price"]
        fee = mr.calc_fee(price)
        payout = price - fee
        seller_id = listing["seller_id"]

        # 3. Лавры: списываем у покупателя (не в минус), продавцу — цена минус комиссия
        buyer = await users.find_one_and_update(
            {"telegram_id": buyer_id, "laurels": {"$gte": price}}, {"$inc": {"laurels": -price}},
            return_document=ReturnDocument.AFTER, session=session)
        if buyer is None:
            cur = await users.find_one({"telegram_id": buyer_id}, {"laurels": 1}, session=session)
            if cur is None:
                raise HTTPException(404, ERR_NO_PROFILE)
            raise CodedHTTPException(
                400, "not_enough_laurels",
                f"Не хватает лавров: нужно {price}, у вас {cur['laurels']}. Ничего не списано.")
        seller = await users.find_one_and_update(
            {"telegram_id": seller_id}, {"$inc": {"laurels": payout}},
            projection={"nickname": 1, "laurels": 1}, return_document=ReturnDocument.AFTER,
            session=session)
        if seller is None:
            raise RuntimeError(f"Продавец {seller_id} не найден (лот {listing_id})")

        # 4. Смена владельца той же записи гаража
        moved = await car_items.transfer_car(session, listing["garage_id"], seller_id, buyer_id,
                                             listing_id)
        await listings.update_one({"_id": listing_id},
                                  {"$set": {"fee": fee, "payout": payout,
                                            "buyer_nickname": buyer.get("nickname")}},
                                  session=session)

        # 5. Журналы: две записи transactions и одно событие истории
        meta = {"listing_id": str(listing_id), "uid": listing["uid"], "car_id": listing["car_id"],
                "title": listing["title"], "price": price, "fee": fee}
        await get_transactions().insert_many([
            make_transaction_doc(buyer_id, TX_BUY, -price, 0, meta),
            make_transaction_doc(seller_id, TX_SALE, payout, 0, meta),
        ], session=session)
        car = cars_data.get_car(listing["car_id"]) or {"car_id": listing["car_id"],
                                                       "title": listing["title"], "tier": listing["tier"]}
        await history.record(session, history.CAR_MARKET, [history.car_obj(car, listing["uid"])],
                             from_id=seller_id, to_id=buyer_id, price=history.price(price, fee=fee),
                             ref_coll="car_listings", ref_id=listing_id, created_at=now)

        return {"listing": listing, "price": price, "fee": fee, "payout": payout,
                "seller_id": seller_id, "buyer_laurels": buyer["laurels"],
                "seller_laurels": seller["laurels"], "released_plate": moved["released_plate"]}

    try:
        return await _run_tx(tx)
    except DuplicateKeyError:   # параллельная покупка той же модели: уникальный индекс гаража
        raise CodedHTTPException(409, "same_model", ERR_SAME_MODEL)


# ---------- Уведомление продавца ----------
def _car_brief(listing: dict) -> dict:
    return {"uid": listing["uid"], "car_id": listing["car_id"], "title": listing["title"],
            "tier": listing["tier"]}


async def _notify_seller(bot, seller_id: int, title: str, price: int, payout: int, fee: int):
    """Ошибка отправки (бот заблокирован и т. п.) не влияет на уже завершённую сделку."""
    try:
        await bot.send_message(
            seller_id,
            f"💰 Ваша машина <b>{html.escape(title or '')}</b> продана за {price} лавров.\n"
            f"На счёт зачислено {payout} (комиссия рынка {fee}).",
        )
    except Exception as exc:
        log.warning("Не удалось уведомить продавца машины %s: %s", seller_id, exc)


# ---------- Модели запросов ----------
class CarListIn(BaseModel):
    uid: str
    price: Any = None   # проверяем сами (mr.parse_price), чтобы отвечать понятным текстом


class CarListingIdIn(BaseModel):
    listing_id: str


def _with_fee(item: dict, price: int) -> dict:
    fee = mr.calc_fee(price)
    return {**item, "fee": fee, "payout": price - fee}


# ---------- Маршруты: действия ----------
@router.post("/market/cars/list")
async def market_cars_list(body: CarListIn, tg: dict = Depends(get_current_user)):
    """Выставить свою машину (по uid экземпляра) за лавры."""
    uid = tg["id"]
    _rate_limit("trade", uid)
    if not car_items.is_uid(body.uid):
        raise HTTPException(400, "Некорректный идентификатор машины.")
    try:
        price = mr.parse_price(body.price)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    doc, laurels = await list_car(uid, body.uid, price)
    fee = mr.calc_fee(price)
    people = await cosmetics.load_people(get_users(), [uid])
    realtime.publish_sync(uid, ("cars",))   # шаг 24 (после commit): гараж и новый лот в лентах
    realtime.publish_market_added("cars", public_listing(doc, 0, people))
    return {"listing": public_listing(doc, uid, people), "fee": fee, "payout": price - fee,
            "laurels": laurels}


@router.post("/market/cars/cancel")
async def market_cars_cancel(body: CarListingIdIn, tg: dict = Depends(get_current_user)):
    """Снять с продажи своё активное объявление машины."""
    uid = tg["id"]
    _rate_limit("trade", uid)
    listing = await cancel_car_listing(uid, _oid(body.listing_id))
    realtime.publish_sync(uid, ("cars",))   # шаг 24
    realtime.publish_market_removed("cars", listing["_id"], "cancelled")
    return {"ok": True, "listing_id": str(listing["_id"]), "uid": listing["uid"]}


@router.post("/market/cars/buy")
async def market_cars_buy(body: CarListingIdIn, request: Request,
                          tg: dict = Depends(get_current_user)):
    """Купить машину. Цена берётся из объявления на момент транзакции."""
    uid = tg["id"]
    _rate_limit("trade", uid)
    res = await buy_car_listing(uid, _oid(body.listing_id))
    listing = res["listing"]

    # Уведомления — только после коммита; их сбой не меняет результат сделки
    await publish_balance(uid, TX_BUY, res["buyer_laurels"])
    if res["payout"]:
        await publish_balance(res["seller_id"], TX_SALE, res["seller_laurels"])
    await publish_car_sold(res["seller_id"], _car_brief(listing), res["price"])
    # Шаг 24: машина сменила владельца (у покупателя может встать в профиль); лот уходит из лент.
    # Номер с машины остаётся на складе продавца — у него меняются и номера
    realtime.publish_sync(uid, ("cars", "profile"))
    realtime.publish_sync(res["seller_id"], ("cars", "plates", "profile"), own=False)
    realtime.publish_market_removed("cars", listing["_id"], "sold")
    bot = getattr(request.app.state, "bot", None)
    if bot is not None:
        _spawn(_notify_seller(bot, res["seller_id"], listing["title"],
                              res["price"], res["payout"], res["fee"]))
    return {"ok": True, "car": _car_brief(listing), "price": res["price"],
            "laurels": res["buyer_laurels"]}


# ---------- Маршруты: чтение ----------
@router.get("/market/cars/listings")
async def market_cars_listings(
    page: int = 1,
    per_page: int = mr.PER_PAGE_DEFAULT,
    q: str | None = None,
    tier: int | None = None,
    car_id: int | None = None,
    sort: str = "new",
    min_price: int | None = None,
    max_price: int | None = None,
    tg: dict = Depends(get_current_user),
):
    """Активные лоты машин: поиск по названию, уровень, модель, цена от и до, сортировки."""
    uid = tg["id"]
    user = await _get_user(uid, {"laurels": 1})
    page = max(1, page)
    per_page = min(mr.PER_PAGE_MAX, max(1, per_page))
    if sort not in SORT_ORDERS:
        raise HTTPException(400, "Неизвестная сортировка. Доступно: new, price_asc, price_desc, tier.")

    flt: dict = {"status": "active"}
    if tier is not None:
        flt["tier"] = tier
    if car_id is not None:
        flt["car_id"] = car_id
    if q and q.strip():
        flt["title_lower"] = {"$regex": re.escape(q.strip()[:40].lower())}
    if min_price is not None or max_price is not None:
        if min_price is not None and max_price is not None and min_price > max_price:
            raise HTTPException(400, "Минимальная цена больше максимальной.")
        price_flt = {}
        if min_price is not None:
            price_flt["$gte"] = min_price
        if max_price is not None:
            price_flt["$lte"] = max_price
        flt["price"] = price_flt

    col = get_car_listings()
    total = await col.count_documents(flt)
    docs = await (col.find(flt).sort(SORT_ORDERS[sort])
                  .skip((page - 1) * per_page).limit(per_page).to_list(per_page))
    people = await cosmetics.load_people(get_users(), (d["seller_id"] for d in docs))
    return {
        "items": [public_listing(d, uid, people) for d in docs],
        "page": page,
        "per_page": per_page,
        "total": total,
        "pages": max(1, math.ceil(total / per_page)),
        "laurels": user["laurels"],
    }


@router.get("/market/cars/my")
async def market_cars_my(tg: dict = Depends(get_current_user)):
    """Мои активные лоты машин и последние продажи и покупки."""
    uid = tg["id"]
    user = await _get_user(uid, {"laurels": 1, "is_vip": 1, "vip_until": 1})
    n = mr.MY_HISTORY_LIMIT
    col = get_car_listings()
    active = await (col.find({"seller_id": uid, "status": "active"})
                    .sort(SORT_ORDERS["new"]).to_list(100))
    sales = await (col.find({"seller_id": uid, "status": "sold"})
                   .sort([("closed_at", -1), ("_id", -1)]).limit(n).to_list(n))
    buys = await (col.find({"buyer_id": uid, "status": "sold"})
                  .sort([("closed_at", -1), ("_id", -1)]).limit(n).to_list(n))

    def closed(d: dict) -> dict:
        return {**_car_brief(d), "price": d["price"],
                "sold_at": d["closed_at"].isoformat() if d.get("closed_at") else None}

    people = await cosmetics.load_people(get_users(), [uid])
    return {
        "listings": [_with_fee(public_listing(d, uid, people), d["price"]) for d in active],
        "active_count": len(active),
        "limit": mr.listing_limit(is_vip_active(user)),
        "sales": [{**closed(d), "fee": d.get("fee", mr.calc_fee(d["price"])),
                   "payout": d.get("payout", d["price"] - mr.calc_fee(d["price"])),
                   "buyer_id": d.get("buyer_id"), "buyer_nickname": d.get("buyer_nickname")}
                  for d in sales],
        "purchases": [{**closed(d), "seller_id": d["seller_id"],
                       "seller_nickname": d["seller_nickname"]} for d in buys],
        "rules": {"fee_percent": mr.FEE_PERCENT, "min_fee": mr.MIN_FEE,
                  "min_price": mr.MIN_PRICE, "max_price": mr.MAX_PRICE},
        "laurels": user["laurels"],
    }
