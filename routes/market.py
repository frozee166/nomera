"""API рынка номеров между игроками (шаг 4А).

ГЛАВНЫЙ ПРИНЦИП: любая операция, которая меняет владельца номера и/или баланс игроков
(выставить, снять, купить), выполняется в ОДНОЙ MongoDB-транзакции. Если что-то пошло
не так, не меняется ничего: ни номер, ни лавры, ни объявление.

Важно про транзакции:
  * колбэк session.with_transaction может быть выполнен ПОВТОРНО (при конфликте записи),
    поэтому внутри него только операции с БД, без побочных эффектов; сообщение продавцу
    бот отправляет уже после успешного коммита;
  * HTTPException, брошенный внутри колбэка, откатывает транзакцию и уходит клиенту;
  * победитель в гонке покупок один: второй получает конфликт записи, колбэк
    перезапускается, видит status="sold" и отвечает «уже продан».

Эндпоинты:
  POST /api/market/list, /cancel, /buy, /favorite
  GET  /api/market/listings, /my, /history, /favorites
  GET  /api/plates/lookup
"""
import asyncio
import html
import logging
import math
import re
import time
from collections import deque
from datetime import datetime, timezone
from typing import Any

from bson import ObjectId
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel
from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError
from pymongo.read_concern import ReadConcern
from pymongo.write_concern import WriteConcern

import market_rules as mr
import rarity as rr
from auth import get_current_user
from plate_rules import BUSY_INSTALLED, busy_reason, free_plate_filter
from services import cosmetics, history, plate_notes, realtime
from services.score import safe_recalc_score
from services.realtime import publish_balance, publish_market_sold
from db import (
    get_client,
    get_favorites,
    get_listings,
    get_plates,
    get_sales,
    get_transactions,
    get_users,
    make_transaction_doc,
)
from routes.profile import is_vip_active, level_info

log = logging.getLogger("nomer-club.market")
router = APIRouter(prefix="/api", tags=["market"])

ERR_GONE = "Этот номер уже продан или снят с продажи"
ERR_NO_PROFILE = "Профиль не найден. Сначала пройдите регистрацию."

# Сортировки списка объявлений (подходят под индексы listings)
SORT_ORDERS = {
    "new": [("created_at", -1), ("_id", -1)],
    "price_asc": [("price", 1), ("created_at", -1), ("_id", -1)],
    "price_desc": [("price", -1), ("created_at", -1), ("_id", -1)],
    "rarity": [("rarity_rank", -1), ("price", 1), ("_id", -1)],
}


# ---------- Защита от частых запросов (в памяти процесса) ----------
_hits: dict[tuple[str, int], deque] = {}


def _rate_limit(bucket: str, user_id: int) -> None:
    """Не больше RATE_LIMIT_PER_SECOND запросов в секунду на пользователя в «корзине»."""
    now = time.monotonic()
    q = _hits.setdefault((bucket, user_id), deque())
    while q and now - q[0] >= 1.0:
        q.popleft()
    if len(q) >= mr.RATE_LIMIT_PER_SECOND:
        raise HTTPException(429, "Слишком много запросов. Подождите секунду.")
    q.append(now)
    if len(_hits) > 5000:  # чистим давно неактивных, чтобы словарь не рос бесконечно
        for k in [k for k, d in _hits.items() if not d or now - d[-1] > 1.0]:
            _hits.pop(k, None)


# ---------- Вспомогательное ----------
async def _run_tx(callback):
    """Выполняет callback(session) в транзакции. Повторяет при временных конфликтах."""
    async with await get_client().start_session() as session:
        return await session.with_transaction(
            callback,
            read_concern=ReadConcern("snapshot"),
            write_concern=WriteConcern("majority"),
        )


def _oid(value) -> ObjectId:
    if not isinstance(value, str) or not ObjectId.is_valid(value):
        raise HTTPException(400, "Некорректный номер объявления.")
    return ObjectId(value)


def _iso(dt) -> str | None:
    return dt.isoformat() if dt else None


async def _get_user(uid: int, projection: dict | None = None) -> dict:
    doc = await get_users().find_one({"telegram_id": uid}, projection)
    if doc is None:
        raise HTTPException(404, ERR_NO_PROFILE)
    return doc


def public_listing(doc: dict, uid: int, fav_keys: set, people: dict | None = None) -> dict:
    """Объявление для клиента. Внутренние _id номеров не раскрываем.
    people — продавцы с видом (cosmetics.load_people): актуальный ник и тег (шаг 20).
    note — описание номера (шаг 18З), если есть."""
    return plate_notes.with_note({
        "id": str(doc["_id"]),
        "seller_id": doc["seller_id"],
        "display": doc["display"],
        "country": doc["country"],
        "region": doc.get("region"),
        "rarity": doc["rarity"],
        "price": doc["price"],
        **cosmetics.seller_fields(doc["seller_nickname"], (people or {}).get(doc["seller_id"])),
        "is_mine": doc["seller_id"] == uid,
        "is_favorite": (doc["country"], doc["key"]) in fav_keys,
        "created_at": _iso(doc["created_at"]),
    }, doc["country"], doc["key"])


def _public_plate(doc: dict) -> dict:
    return {"display": doc["display"], "country": doc["country"],
            "rarity": doc["rarity"], "region": doc.get("region")}


def _public_lookup(plate: dict, owner: dict | None, listing: dict | None) -> dict:
    """Публичный результат поиска номера с Telegram ID владельца, если профиль есть.
    note — описание номера (шаг 18З), если есть."""
    return plate_notes.with_note({
        "exists": True,
        "display": plate["display"],
        "country": plate["country"],
        "rarity": plate["rarity"],
        "owner_id": owner["telegram_id"] if owner else None,
        "owner_nickname": owner["nickname"] if owner else None,
        "owner_level": level_info(owner.get("xp", 0))["level"] if owner else None,
        "listed": bool(plate.get("listed")),
        "price": listing["price"] if listing else None,
        "listing_id": str(listing["_id"]) if listing else None,
    }, plate["country"], plate["key"])


async def _fav_keys(uid: int, docs: list[dict]) -> set:
    """Какие из этих номеров у пользователя в избранном: множество (country, key)."""
    pairs = [{"country": d["country"], "key": d["key"]} for d in docs]
    if not pairs:
        return set()
    cursor = get_favorites().find({"user_id": uid, "$or": pairs},
                                  {"country": 1, "key": 1, "_id": 0})
    return {(f["country"], f["key"]) async for f in cursor}


# ---------- Сервисные функции (их же использует скрипт проверки гонки) ----------
async def list_plate(uid: int, country: str, plate_display: str, price: int) -> tuple[dict, int]:
    """Выставляет свой номер на продажу. Возвращает (документ объявления, баланс лавров)."""
    users, plates, listings = get_users(), get_plates(), get_listings()
    now = datetime.now(timezone.utc)
    norm = rr.normalize_text(plate_display)
    # Ищем только среди СВОИХ номеров: чужой номер неотличим от несуществующего
    own = {"country": country, "owner_id": uid,
           "$or": [{"display": plate_display}, {"key": norm}]}

    async def tx(session):
        # 1. «Материализуем конфликт»: запись в документ пользователя заставляет две
        #    одновременные попытки выставить номера сериализоваться, и лимит объявлений
        #    нельзя обойти параллельными запросами.
        user = await users.find_one_and_update(
            {"telegram_id": uid}, {"$set": {"market_touch_at": now}},
            return_document=ReturnDocument.AFTER, session=session)
        if user is None:
            raise HTTPException(404, ERR_NO_PROFILE)

        limit = mr.listing_limit(is_vip_active(user))
        active = await listings.count_documents(
            {"seller_id": uid, "status": "active"}, session=session)
        if active >= limit:
            raise HTTPException(400, f"Достигнут лимит активных объявлений: {limit}.")

        # 2. Блокируем номер: listed=true ставится только если номер свободен, то есть
        #    не выставлен и не стоит на машине (plate_rules; у старых документов полей нет,
        #    это считается «свободен»)
        plate = await plates.find_one_and_update(
            {**own, **free_plate_filter()}, {"$set": {"listed": True}},
            return_document=ReturnDocument.AFTER, session=session)
        if plate is None:
            cur = await plates.find_one(own, {"listed": 1, "installed_on": 1}, session=session)
            if cur:
                if busy_reason(cur) == BUSY_INSTALLED:
                    raise HTTPException(
                        409, "Этот номер стоит на машине. Сначала снимите его в гараже.")
                raise HTTPException(409, "Этот номер уже выставлен на рынок.")
            raise HTTPException(404, "У вас нет такого номера.")

        doc = {
            "plate_id": plate["_id"],
            "seller_id": uid,
            "seller_nickname": user["nickname"],
            "country": plate["country"],
            "display": plate["display"],
            "key": plate["key"],
            "region": plate.get("region"),
            "rarity": plate["rarity"],
            "rarity_rank": plate.get("rarity_rank", rr.RARITY_RANK[plate["rarity"]]),
            "price": price,
            "status": "active",
            "created_at": now,
            "closed_at": None,
            "buyer_id": None,
        }
        await listings.insert_one(doc, session=session)
        return doc, user["laurels"]

    try:
        return await _run_tx(tx)
    except DuplicateKeyError:
        # Страховка: уникальный частичный индекс не даёт выставить один номер дважды
        raise HTTPException(409, "Этот номер уже выставлен на рынок.")


async def cancel_listing(uid: int, listing_id: ObjectId) -> dict:
    """Снимает своё активное объявление и разблокирует номер. Возвращает документ объявления."""
    listings, plates = get_listings(), get_plates()
    now = datetime.now(timezone.utc)

    async def tx(session):
        listing = await listings.find_one_and_update(
            {"_id": listing_id, "seller_id": uid, "status": "active"},
            {"$set": {"status": "cancelled", "closed_at": now}},
            return_document=ReturnDocument.AFTER, session=session)
        if listing is None:
            cur = await listings.find_one({"_id": listing_id}, {"seller_id": 1}, session=session)
            if cur is None:
                raise HTTPException(404, "Объявление не найдено.")
            if cur["seller_id"] != uid:
                raise HTTPException(403, "Это объявление не ваше.")
            raise HTTPException(409, "Объявление уже закрыто: номер продан или снят с продажи.")
        res = await plates.update_one(
            {"_id": listing["plate_id"], "owner_id": uid}, {"$set": {"listed": False}},
            session=session)
        if res.matched_count != 1:
            # Не должно случаться; не блокируем снятие объявления, но пишем в лог
            log.warning("Номер объявления %s не найден у продавца %s", listing_id, uid)
        return listing

    return await _run_tx(tx)


async def buy_listing(buyer_id: int, listing_id: ObjectId) -> dict:
    """Покупка. ВСЁ в одной транзакции: статус объявления, владелец номера, баланс покупателя,
    баланс продавца, запись в sales и обе записи в transactions. Цена берётся из объявления
    в момент транзакции, клиент присылает только listing_id."""
    users, plates, listings = get_users(), get_plates(), get_listings()
    now = datetime.now(timezone.utc)

    async def tx(session):
        # 1. Закрываем объявление. Это «замок»: параллельный покупатель упрётся в конфликт
        #    записи, перезапустится и увидит status != "active". Своё объявление не берём.
        listing = await listings.find_one_and_update(
            {"_id": listing_id, "status": "active", "seller_id": {"$ne": buyer_id}},
            {"$set": {"status": "sold", "closed_at": now, "buyer_id": buyer_id}},
            return_document=ReturnDocument.AFTER, session=session)
        if listing is None:
            cur = await listings.find_one(
                {"_id": listing_id}, {"seller_id": 1, "status": 1}, session=session)
            if cur and cur["status"] == "active" and cur["seller_id"] == buyer_id:
                raise HTTPException(400, "Нельзя купить своё объявление.")
            raise HTTPException(409, ERR_GONE)

        price = listing["price"]
        fee = mr.calc_fee(price)
        payout = price - fee
        seller_id = listing["seller_id"]

        # 2. Списываем у покупателя. Условие laurels >= price не даёт уйти в минус.
        buyer = await users.find_one_and_update(
            {"telegram_id": buyer_id, "laurels": {"$gte": price}},
            {"$inc": {"laurels": -price}},
            return_document=ReturnDocument.AFTER, session=session)
        if buyer is None:
            cur = await users.find_one({"telegram_id": buyer_id}, {"laurels": 1}, session=session)
            if cur is None:
                raise HTTPException(404, ERR_NO_PROFILE)
            raise HTTPException(
                400, f"Не хватает лавров: нужно {price}, у вас {cur['laurels']}. Ничего не списано.")

        # 3. Начисляем продавцу цену минус комиссия (комиссия сгорает)
        seller = await users.find_one_and_update(
            {"telegram_id": seller_id}, {"$inc": {"laurels": payout}},
            projection={"nickname": 1, "laurels": 1}, session=session)
        if seller is None:
            raise RuntimeError(f"Продавец {seller_id} не найден (объявление {listing_id})")

        # 4. Передаём номер: владелец меняется, блокировка снимается
        moved = await plates.update_one(
            {"_id": listing["plate_id"], "owner_id": seller_id, "listed": True},
            {"$set": {"owner_id": buyer_id, "listed": False, "source": "market"},
             "$unset": {"pinned_at": ""}},   # закрепление на складе (шаг 16) не переходит
            session=session)
        if moved.matched_count != 1:
            raise RuntimeError(f"Номер объявления {listing_id} не найден у продавца {seller_id}")

        # 5. Журналы: продажа и две записи в transactions (внутри той же транзакции)
        sale = await get_sales().insert_one({
            "listing_id": listing["_id"],
            "plate_id": listing["plate_id"],
            "country": listing["country"],
            "display": listing["display"],
            "rarity": listing["rarity"],
            "price": price,
            "fee": fee,
            "seller_id": seller_id,
            "buyer_id": buyer_id,
            "seller_nickname": seller["nickname"],
            "buyer_nickname": buyer["nickname"],
            "sold_at": now,
        }, session=session)
        meta = {"listing_id": str(listing["_id"]), "display": listing["display"],
                "country": listing["country"], "price": price, "fee": fee}
        await get_transactions().insert_many([
            make_transaction_doc(buyer_id, "market_buy", -price, 0, meta),
            make_transaction_doc(seller_id, "market_sale", payout, 0, meta),
        ], session=session)
        # Журнал событий (шаг 13Б): одно событие на продажу, от продавца к покупателю
        await history.record(session, history.PLATE_MARKET, [history.plate_obj(listing)],
                             from_id=seller_id, to_id=buyer_id,
                             price=history.price(price, fee=fee),
                             ref_coll="sales", ref_id=sale.inserted_id, created_at=now)

        return {"listing": listing, "price": price, "fee": fee, "payout": payout,
                "seller_id": seller_id, "buyer_laurels": buyer["laurels"],
                "seller_laurels": seller["laurels"]}

    return await _run_tx(tx)


# ---------- Сообщение продавцу (best effort) ----------
_bg_tasks: set[asyncio.Task] = set()


def _spawn(coro) -> None:
    """Запускает корутину в фоне и держит ссылку, чтобы задачу не съел сборщик мусора."""
    task = asyncio.create_task(coro)
    _bg_tasks.add(task)
    task.add_done_callback(_bg_tasks.discard)


async def _notify_seller(bot, seller_id: int, display: str, price: int, payout: int, fee: int):
    """Ошибка отправки (бот заблокирован и т. п.) не влияет на уже завершённую сделку."""
    try:
        await bot.send_message(
            seller_id,
            f"💰 Ваш номер <b>{html.escape(display)}</b> продан за {price} лавров.\n"
            f"На счёт зачислено {payout} (комиссия рынка {fee}).",
        )
    except Exception as exc:
        log.warning("Не удалось уведомить продавца %s: %s", seller_id, exc)


# ---------- Модели запросов ----------
class ListIn(BaseModel):
    plate_display: str
    country: str
    price: Any = None  # проверяем сами (mr.parse_price), чтобы отвечать понятным текстом


class ListingIdIn(BaseModel):
    listing_id: str


# ---------- Маршруты: действия ----------
@router.post("/market/list")
async def market_list(body: ListIn, tg: dict = Depends(get_current_user)):
    """Выставить свой номер. Клиент указывает номер текстом (display) и страну."""
    uid = tg["id"]
    _rate_limit("trade", uid)
    if body.country not in rr.COUNTRIES:
        raise HTTPException(400, "Неизвестная страна.")
    display = (body.plate_display or "").strip()
    if not display or len(display) > 32:
        raise HTTPException(400, "Укажите номер, который хотите выставить.")
    try:
        price = mr.parse_price(body.price)
    except ValueError as exc:
        raise HTTPException(400, str(exc))

    doc, laurels = await list_plate(uid, body.country, display, price)
    fee = mr.calc_fee(price)
    people = await cosmetics.load_people(get_users(), [uid])
    # Шаг 24 (после commit): свой склад на других устройствах и новый лот в открытых лентах.
    # key — нормализованный номер (публичный, как в id «страна:ключ»): клиент сверяет поиск q
    realtime.publish_sync(uid, ("plates",))
    realtime.publish_market_added("plates", {**public_listing(doc, 0, set(), people), "key": doc["key"]})
    return {
        "listing": public_listing(doc, uid, set(), people),
        "fee": fee,
        "payout": price - fee,
        "laurels": laurels,
    }


@router.post("/market/cancel")
async def market_cancel(body: ListingIdIn, tg: dict = Depends(get_current_user)):
    """Снять с продажи своё активное объявление."""
    uid = tg["id"]
    _rate_limit("trade", uid)
    listing = await cancel_listing(uid, _oid(body.listing_id))
    realtime.publish_sync(uid, ("plates",))   # шаг 24
    realtime.publish_market_removed("plates", listing["_id"], "cancelled")
    return {"ok": True, "listing_id": str(listing["_id"]), "plate": _public_plate(listing)}


@router.post("/market/buy")
async def market_buy(body: ListingIdIn, request: Request, tg: dict = Depends(get_current_user)):
    """Купить номер. Цена берётся из объявления на момент транзакции."""
    uid = tg["id"]
    _rate_limit("trade", uid)
    res = await buy_listing(uid, _oid(body.listing_id))

    listing = res["listing"]
    await publish_balance(uid, "market_buy", res["buyer_laurels"])
    if res["payout"]:
        await publish_balance(res["seller_id"], "market_sale", res["seller_laurels"])
    await publish_market_sold(res["seller_id"], _public_plate(listing), res["price"])
    # Шаг 24: номер ушёл от продавца к покупателю; лот исчезает из открытых лент
    realtime.publish_sync(uid, ("plates",))
    realtime.publish_sync(res["seller_id"], ("plates",), own=False)
    realtime.publish_market_removed("plates", listing["_id"], "sold")

    # Очки коллекции обоих участников, уже после коммита сделки
    await asyncio.gather(safe_recalc_score(uid), safe_recalc_score(res["seller_id"]))

    bot = getattr(request.app.state, "bot", None)
    if bot is not None:
        _spawn(_notify_seller(bot, res["seller_id"], listing["display"],
                              res["price"], res["payout"], res["fee"]))
    return {
        "ok": True,
        "plate": _public_plate(listing),
        "price": res["price"],
        "laurels": res["buyer_laurels"],
    }


@router.post("/market/favorite")
async def market_favorite(body: ListingIdIn, tg: dict = Depends(get_current_user)):
    """Переключатель избранного. Храним сам номер (страна + key), а не объявление:
    избранное переживает снятие и повторное выставление номера."""
    uid = tg["id"]
    await _get_user(uid, {"_id": 1})
    listing = await get_listings().find_one(
        {"_id": _oid(body.listing_id)}, {"country": 1, "key": 1, "display": 1})
    if listing is None:
        raise HTTPException(404, "Объявление не найдено.")

    favs = get_favorites()
    key = {"user_id": uid, "country": listing["country"], "key": listing["key"]}
    if (await favs.delete_one(key)).deleted_count:
        return {"is_favorite": False}
    if await favs.count_documents({"user_id": uid}) >= mr.MAX_FAVORITES:
        raise HTTPException(400, f"В избранном может быть не больше {mr.MAX_FAVORITES} номеров.")
    try:
        await favs.insert_one({**key, "display": listing["display"],
                               "created_at": datetime.now(timezone.utc)})
    except DuplicateKeyError:
        pass  # параллельный двойной тап: номер уже в избранном
    return {"is_favorite": True}


# ---------- Маршруты: чтение ----------
@router.get("/market/listings")
async def market_listings(
    page: int = 1,
    per_page: int = mr.PER_PAGE_DEFAULT,
    q: str | None = None,
    region: str | None = None,
    country: str | None = None,
    type_: str | None = Query(default=None, alias="type"),
    rarity: str | None = None,
    sort: str = "new",
    min_price: int | None = None,
    max_price: int | None = None,
    tg: dict = Depends(get_current_user),
):
    """Активные объявления с фильтрами. «type» — синоним «rarity» (тип номера = редкость)."""
    uid = tg["id"]
    user = await _get_user(uid, {"laurels": 1})
    page = max(1, page)
    per_page = min(mr.PER_PAGE_MAX, max(1, per_page))
    if sort not in SORT_ORDERS:
        raise HTTPException(400, "Неизвестная сортировка. Доступно: new, price_asc, price_desc, rarity.")

    flt: dict = {"status": "active"}
    if country:
        if country not in rr.COUNTRIES:
            raise HTTPException(400, "Неизвестная страна.")
        flt["country"] = country
    rar = rarity or type_
    if rar:
        if rar not in rr.RARITY_RANK:
            raise HTTPException(400, "Неизвестная редкость.")
        flt["rarity"] = rar
    if region and region.strip():
        code = region.strip()[:8]
        # Точное совпадение кода региона; на случай, если где-то он хранится числом
        flt["region"] = {"$in": [code, int(code)] if code.isdigit() else [code]}
    if q:
        norm = rr.normalize_text(q[:32])  # кириллица/латиница в поиске равнозначны
        if norm:
            flt["key"] = {"$regex": re.escape(norm)}
    if min_price is not None or max_price is not None:
        if min_price is not None and max_price is not None and min_price > max_price:
            raise HTTPException(400, "Минимальная цена больше максимальной.")
        price_flt = {}
        if min_price is not None:
            price_flt["$gte"] = min_price
        if max_price is not None:
            price_flt["$lte"] = max_price
        flt["price"] = price_flt

    col = get_listings()
    total = await col.count_documents(flt)
    docs = await (col.find(flt).sort(SORT_ORDERS[sort])
                  .skip((page - 1) * per_page).limit(per_page).to_list(per_page))
    favs = await _fav_keys(uid, docs)
    people = await cosmetics.load_people(get_users(), (d["seller_id"] for d in docs))
    return {
        "items": [public_listing(d, uid, favs, people) for d in docs],
        "page": page,
        "per_page": per_page,
        "total": total,
        "pages": max(1, math.ceil(total / per_page)),
        "laurels": user["laurels"],
    }


@router.get("/market/my")
async def market_my(tg: dict = Depends(get_current_user)):
    """Мои активные объявления + мои последние продажи и покупки."""
    uid = tg["id"]
    user = await _get_user(uid, {"laurels": 1, "is_vip": 1, "vip_until": 1})
    n = mr.MY_HISTORY_LIMIT

    active = await (get_listings().find({"seller_id": uid, "status": "active"})
                    .sort(SORT_ORDERS["new"]).to_list(100))
    favs = await _fav_keys(uid, active)
    sales = await get_sales().find({"seller_id": uid}).sort("sold_at", -1).limit(n).to_list(n)
    buys = await get_sales().find({"buyer_id": uid}).sort("sold_at", -1).limit(n).to_list(n)

    listings_out = []
    people = await cosmetics.load_people(get_users(), [uid])
    for d in active:
        item = public_listing(d, uid, favs, people)
        item["fee"] = mr.calc_fee(d["price"])
        item["payout"] = d["price"] - item["fee"]
        listings_out.append(item)

    return {
        "listings": listings_out,
        "active_count": len(active),
        "limit": mr.listing_limit(is_vip_active(user)),
        "sales": [{"display": s["display"], "country": s["country"], "rarity": s["rarity"],
                   "price": s["price"], "fee": s["fee"], "payout": s["price"] - s["fee"],
                   "buyer_nickname": s["buyer_nickname"], "sold_at": _iso(s["sold_at"])}
                  for s in sales],
        "purchases": [{"display": s["display"], "country": s["country"], "rarity": s["rarity"],
                       "price": s["price"], "seller_nickname": s["seller_nickname"],
                       "sold_at": _iso(s["sold_at"])}
                      for s in buys],
        "rules": {"fee_percent": mr.FEE_PERCENT, "min_fee": mr.MIN_FEE,
                  "min_price": mr.MIN_PRICE, "max_price": mr.MAX_PRICE},
        "laurels": user["laurels"],
    }


@router.get("/market/history")
async def market_history(
    page: int = 1,
    per_page: int = mr.PER_PAGE_DEFAULT,
    country: str | None = None,
    rarity: str | None = None,
    tg: dict = Depends(get_current_user),
):
    """Публичная история продаж: номер, цена, редкость, дата. Без ников и id."""
    page = max(1, page)
    per_page = min(mr.PER_PAGE_MAX, max(1, per_page))
    flt: dict = {}
    if country:
        if country not in rr.COUNTRIES:
            raise HTTPException(400, "Неизвестная страна.")
        flt["country"] = country
    if rarity:
        if rarity not in rr.RARITY_RANK:
            raise HTTPException(400, "Неизвестная редкость.")
        flt["rarity"] = rarity

    col = get_sales()
    total = await col.count_documents(flt)
    docs = await (col.find(flt).sort("sold_at", -1)
                  .skip((page - 1) * per_page).limit(per_page).to_list(per_page))
    return {
        "items": [{"display": s["display"], "country": s["country"], "rarity": s["rarity"],
                   "price": s["price"], "sold_at": _iso(s["sold_at"])} for s in docs],
        "page": page,
        "per_page": per_page,
        "total": total,
        "pages": max(1, math.ceil(total / per_page)),
    }


@router.get("/market/favorites")
async def market_favorites(tg: dict = Depends(get_current_user)):
    """Активные объявления по номерам из избранного (до MAX_FAVORITES штук, без пагинации)."""
    uid = tg["id"]
    user = await _get_user(uid, {"laurels": 1})
    n = mr.MAX_FAVORITES
    favs = await get_favorites().find({"user_id": uid}).sort("created_at", -1).limit(n).to_list(n)
    docs = []
    if favs:
        docs = await (get_listings()
                      .find({"status": "active",
                             "$or": [{"country": f["country"], "key": f["key"]} for f in favs]})
                      .sort(SORT_ORDERS["new"]).to_list(n))
    fav_set = {(f["country"], f["key"]) for f in favs}
    people = await cosmetics.load_people(get_users(), (d["seller_id"] for d in docs))
    return {
        "items": [public_listing(d, uid, fav_set, people) for d in docs],
        "total_favorites": len(favs),  # включая номера, которые сейчас не продаются
        "laurels": user["laurels"],
    }


@router.get("/plates/lookup")
async def plates_lookup(country: str, q: str, tg: dict = Depends(get_current_user)):
    """Кто владеет номером."""
    uid = tg["id"]
    _rate_limit("lookup", uid)
    if country not in rr.COUNTRIES:
        raise HTTPException(400, "Неизвестная страна.")
    text = (q or "").strip()
    norm = rr.normalize_text(text[:32])
    if not norm:
        raise HTTPException(400, "Введите номер для поиска.")

    plate = await get_plates().find_one(
        {"country": country, "$or": [{"key": norm}, {"display": text}]})
    if plate is None:
        return {"exists": False, "message": "Номер свободен, его можно выбить в прокрутках"}

    owner = await get_users().find_one(
        {"telegram_id": plate["owner_id"]}, {"telegram_id": 1, "nickname": 1, "xp": 1})
    listed = bool(plate.get("listed"))
    listing = None
    if listed:
        listing = await get_listings().find_one(
            {"plate_id": plate["_id"], "status": "active"}, {"price": 1})
    return _public_lookup(plate, owner, listing)
