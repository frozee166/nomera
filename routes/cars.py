"""Магазин машин (шаг 6А): GET /api/cars, GET /api/cars/{car_id},
POST /api/cars/buy, POST /api/cars/sell.

ГЛАВНЫЙ ПРИНЦИП (как в market.py): списание и начисление лавров, запись в garage,
освобождение номера и запись в журнал transactions выполняются в ОДНОЙ MongoDB-транзакции.
Цену клиент не присылает: она берётся из каталога на сервере.

Параллельные запросы:
  * покупка: условное списание (laurels >= цены) и уникальный индекс garage (user_id, car_id).
    Два одновременных запроса на одну машину: один записывает владение, второй получает
    конфликт записи, перезапускается, видит машину в гараже и отвечает ошибкой. Лавры списаны один раз;
  * продажа: запись гаража удаляется через find_one_and_delete, деньги начисляются только тому,
    кто реально удалил запись.
Колбэк транзакции может выполниться повторно, поэтому внутри только операции с БД."""
import logging
import math
import time
from collections import deque
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError

import car_config as cc
import cars_data
import issuing as iss
from auth import get_current_user
from db import get_garage, get_transactions, get_users, make_transaction_doc
from services import car_items, history
from services import realtime
from services.realtime import publish_balance

log = logging.getLogger("nomer-club.cars")
router = APIRouter(prefix="/api", tags=["cars"])

ERR_NO_PROFILE = "Профиль не найден. Сначала пройдите регистрацию."
ERR_NO_CAR = "Машина не найдена."
ERR_OWNED = "Эта машина уже в гараже"
ERR_NOT_OWNED = "Этой машины нет в гараже."
ERR_LISTED = "Машина выставлена на рынок. Сначала снимите её с продажи."


# ---------- Защита от частых запросов (в памяти процесса) ----------
_hits: dict[int, deque] = {}


def _rate_limit(user_id: int) -> None:
    now = time.monotonic()
    q = _hits.setdefault(user_id, deque())
    while q and now - q[0] >= 1.0:
        q.popleft()
    if len(q) >= cc.CARS_RATE_LIMIT_PER_SECOND:
        raise HTTPException(429, "Слишком много запросов. Подождите секунду.")
    q.append(now)
    if len(_hits) > 5000:
        for uid in [u for u, d in _hits.items() if not d or now - d[-1] > 1.0]:
            _hits.pop(uid, None)


# ---------- Вспомогательное ----------
async def _get_user(uid: int, projection: dict | None = None) -> dict:
    doc = await get_users().find_one({"telegram_id": uid}, projection)
    if doc is None:
        raise HTTPException(404, ERR_NO_PROFILE)
    return doc


async def _owned_ids(uid: int) -> set[int]:
    return {d["car_id"] async for d in get_garage().find({"user_id": uid}, {"car_id": 1, "_id": 0})}


def _car_or_404(car_id: int) -> dict:
    car = cars_data.get_car(car_id)
    if car is None:
        raise HTTPException(404, ERR_NO_CAR)
    return car


class CarIn(BaseModel):
    car_id: int


# ---------- Чтение ----------
@router.get("/cars")
async def list_cars(
    q: str | None = None,
    tier: int | None = None,
    sort: str = "price",
    page: int = 1,
    per_page: int = cc.CARS_PER_PAGE_DEFAULT,
    tg: dict = Depends(get_current_user),
):
    """Каталог: поиск по названию, фильтр по уровню, сортировка price (дешёвые первыми),
    power (мощные первыми) или name (А-Я). Цена и флаг owned у каждой машины."""
    uid = tg["id"]
    user = await _get_user(uid, {"laurels": 1})
    if sort not in cc.CAR_SORTS:
        raise HTTPException(400, "Неизвестная сортировка. Доступно: " + ", ".join(cc.CAR_SORTS) + ".")
    if tier is not None and tier not in cc.CAR_TIER_PRICES:
        raise HTTPException(400, f"Неизвестный уровень машины. Доступно: {min(cc.CAR_TIER_PRICES)}"
                                 f"-{max(cc.CAR_TIER_PRICES)}.")
    page = max(1, page)
    per_page = min(cc.CARS_PER_PAGE_MAX, max(1, per_page))

    cars = cars_data.all_cars()
    if tier is not None:
        cars = [c for c in cars if c["tier"] == tier]
    needle = (q or "").strip()[:cc.CAR_SEARCH_MAX_LEN].casefold()
    if needle:
        cars = [c for c in cars
                if needle in " ".join(str(c.get(f) or "") for f in
                                      ("title", "subtitle", "full_name", "slug")).casefold()]

    if sort == "price":
        cars.sort(key=lambda c: (c["price"], c["title"].casefold(), c["car_id"]))
    elif sort == "power":
        cars.sort(key=lambda c: (-c["specs"]["power_hp"], c["title"].casefold(), c["car_id"]))
    else:
        cars.sort(key=lambda c: (c["title"].casefold(), c["car_id"]))

    total = len(cars)
    chunk = cars[(page - 1) * per_page: page * per_page]
    owned = await _owned_ids(uid)
    return {
        "items": [cars_data.public_car(c, owned=c["car_id"] in owned) for c in chunk],
        "page": page, "per_page": per_page, "total": total,
        "pages": max(1, math.ceil(total / per_page)),
        "laurels": user["laurels"],
    }


@router.get("/cars/{car_id}")
async def get_car(car_id: int, tg: dict = Depends(get_current_user)):
    """Полная карточка машины."""
    uid = tg["id"]
    user = await _get_user(uid, {"laurels": 1})
    car = _car_or_404(car_id)
    owned = car_id in await _owned_ids(uid)
    return {"car": cars_data.public_car(car, owned=owned), "laurels": user["laurels"]}


# ---------- Покупка ----------
@router.post("/cars/buy")
async def buy_car(body: CarIn, tg: dict = Depends(get_current_user)):
    uid = tg["id"]
    _rate_limit(uid)
    car = _car_or_404(body.car_id)
    car_id, price = car["car_id"], car["price"]   # цена из каталога, не от клиента
    now = datetime.now(timezone.utc)
    uid_item = car_items.new_uid()   # шаг 18А: uid экземпляра, до транзакции (повтор колбэка не меняет его)
    users, garage = get_users(), get_garage()

    async def tx(session):
        # 1. Уже есть? (при гонке второй запрос после перезапуска увидит запись первого)
        if await garage.find_one({"user_id": uid, "car_id": car_id}, {"_id": 1}, session=session):
            raise HTTPException(409, ERR_OWNED)

        # 2. Атомарное списание: условие laurels >= price не даёт уйти в минус
        user = await users.find_one_and_update(
            {"telegram_id": uid, "laurels": {"$gte": price}},
            {"$inc": {"laurels": -price}},
            return_document=ReturnDocument.AFTER, session=session)
        if user is None:
            cur = await users.find_one({"telegram_id": uid}, {"laurels": 1}, session=session)
            if cur is None:
                raise HTTPException(404, ERR_NO_PROFILE)
            raise HTTPException(
                400, f"Не хватает лавров: нужно {price}, у вас {cur['laurels']}. Ничего не списано.")

        # 3. Первая машина в гараже встаёт в профиль, если там ничего не выбрано (шаг 13А).
        #    Остальные покупки профиль не меняют. Условие в фильтре: выбор игрока не перезаписывается
        if await garage.count_documents({"user_id": uid}, limit=1, session=session) == 0:
            await users.update_one(
                {"telegram_id": uid, "profile_car_id": None},   # None: поля нет или оно null
                {"$set": {"profile_car_id": car_id, "profile_car_view": "front"}}, session=session)

        # 4. Машина в гараж. Уникальный индекс (user_id, car_id): вторая копия невозможна
        await garage.insert_one({"user_id": uid, "car_id": car_id, "uid": uid_item, "plate_id": None,
                                 "price_paid": price, "bought_at": now}, session=session)

        # 5. Журнал операций (в той же транзакции)
        tx_res = await get_transactions().insert_one(
            make_transaction_doc(uid, "car_buy", -price, 0,
                                 {"car_id": car_id, "uid": uid_item, "title": car["title"],
                                  "tier": car["tier"], "price": price}),
            session=session)
        # 6. Журнал событий (шаг 13Б)
        await history.record(session, history.CAR_BOUGHT, [history.car_obj(car, uid_item)],
                             from_id=None, to_id=uid, price=history.price(price),
                             ref_coll="transactions", ref_id=tx_res.inserted_id, created_at=now)
        return user["laurels"]

    try:
        laurels = await iss.run_tx(tx)
    except DuplicateKeyError:
        # Страховка: индекс сработал раньше проверки. Транзакция откатилась, лавры не списаны
        raise HTTPException(409, ERR_OWNED)
    await publish_balance(uid, "car_buy", laurels)
    realtime.publish_sync(uid, ("cars", "profile"))   # шаг 24: гараж; первая машина встаёт в профиль
    return {"ok": True, "car": cars_data.public_car(car, owned=True), "price": price,
            "laurels": laurels}


# ---------- Продажа ----------
@router.post("/cars/sell")
async def sell_car(body: CarIn, tg: dict = Depends(get_current_user)):
    """Продажа машины магазину: price_paid * CAR_SELL_RATE. Установленный номер
    возвращается на склад (installed_on убирается) в той же транзакции."""
    uid = tg["id"]
    _rate_limit(uid)
    car = _car_or_404(body.car_id)
    car_id = car["car_id"]
    users, garage = get_users(), get_garage()

    async def tx(session):
        # 1. Удаляем запись гаража. Кто удалил, тот и получает деньги: двойная продажа невозможна.
        #    Машину, выставленную на рынок (шаг 18Б), магазину не продать: сначала снять с продажи
        doc = await garage.find_one_and_delete(
            {"user_id": uid, "car_id": car_id, "listing_id": {"$exists": False}}, session=session)
        if doc is None:
            if await garage.find_one({"user_id": uid, "car_id": car_id}, {"_id": 1}, session=session):
                raise HTTPException(409, ERR_LISTED)
            raise HTTPException(404, ERR_NOT_OWNED)

        # 2. Конец «жизни» машины (шаг 18А, car_items.end_car): номер на склад (installed_on
        #    снимается), машина уходит из профиля и защиты дуэлей, лайки машины удаляются
        released = await car_items.end_car(session, uid, doc)

        # 3. Начисляем деньги
        payout = cc.sell_payout(doc["price_paid"])
        user = await users.find_one_and_update(
            {"telegram_id": uid}, {"$inc": {"laurels": payout}},
            return_document=ReturnDocument.AFTER, session=session)
        if user is None:
            raise HTTPException(404, ERR_NO_PROFILE)

        # 4. Из профиля машина ушла в end_car (шаг 13А). Тот же документ users пишется выше,
        #    поэтому параллельный выбор машины для профиля конфликтует с продажей и повторится

        # 5. Журнал операций
        tx_res = await get_transactions().insert_one(
            make_transaction_doc(uid, "car_sell", payout, 0,
                                 {"car_id": car_id, "uid": doc.get("uid"), "title": car["title"],
                                  "price_paid": doc["price_paid"], "payout": payout,
                                  "rate": cc.CAR_SELL_RATE, "plate_released": released is not None}),
            session=session)
        # 6. Журнал событий (шаг 13Б)
        await history.record(session, history.CAR_SOLD, [history.car_obj(car, doc.get("uid"))],
                             from_id=uid, to_id=None,
                             price=history.price(payout, paid=doc["price_paid"]),
                             ref_coll="transactions", ref_id=tx_res.inserted_id)
        return {"payout": payout, "laurels": user["laurels"], "released": released}

    out = await iss.run_tx(tx)
    await publish_balance(uid, "car_sell", out["laurels"])
    # Шаг 24: машина ушла (выставленную продать магазину нельзя — лот рынка не закрывается),
    # номер с неё вернулся на склад, профиль мог потерять машину
    realtime.publish_sync(uid, ("cars", "plates", "profile"))
    return {"ok": True, "car_id": car_id, "payout": out["payout"], "laurels": out["laurels"],
            "released_plate": iss.public_plate(out["released"]) if out["released"] else None}
