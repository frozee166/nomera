"""Гараж (шаг 6А): GET /api/garage, GET /api/garage/plate-candidates,
POST /api/garage/plate, POST /api/garage/plate/remove.
Шаг 18А: POST /api/garage/pin {uid, pinned} — закрепить машину (лимит game_config.GARAGE_PIN_LIMIT);
закреплённые идут первыми в GET /api/garage и в GET /api/players/{id}/cars. Карточка гаража
дополнена полями uid, pinned, likes.

Связь машины и номера хранится с двух сторон: garage.plate_id (ObjectId номера или null)
и plates.installed_on (car_id или поля нет). Обе стороны меняются в ОДНОЙ транзакции.
Свободен ли номер, решает plate_rules (listed != true И installed_on пустой): так номер
на машине нельзя выставить на рынок, сжечь в крафте и апгрейдере или поставить на вторую машину.
Установка номера и рынок пишут в один и тот же документ номера, поэтому гонка между ними
невозможна: проигравший перезапускается и видит новое состояние."""
import logging
import math
import re
import time
from collections import deque
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from pymongo import ReturnDocument

import car_config as cc
import cars_data
import game_config as gc
import issuing as iss
import rarity as rr
from auth import get_current_user
from db import get_car_listings, get_garage, get_plates, get_users
from plate_rules import free_plate_filter
from services import cosmetics, realtime

log = logging.getLogger("nomer-club.garage")
router = APIRouter(prefix="/api", tags=["garage"])

ERR_NO_PROFILE = "Профиль не найден. Сначала пройдите регистрацию."
ERR_NOT_OWNED = "Этой машины нет в гараже."
ERR_PIN_LIMIT = "Можно закрепить не больше {limit} машин. Открепите одну из закреплённых."

_PLATE_FIELDS = {"display": 1, "country": 1, "key": 1, "rarity": 1, "region": 1}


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


async def _lots(uid: int, docs: list[dict]) -> dict:
    """Активные лоты рынка машин (шаг 18Б) по garage.listing_id: {listing_id: лот}."""
    ids = [d["listing_id"] for d in docs if d.get("listing_id") is not None]
    if not ids:
        return {}
    return {lot["_id"]: lot async for lot in get_car_listings().find(
        {"_id": {"$in": ids}, "seller_id": uid, "status": "active"}, {"price": 1})}


def _garage_item(car: dict, garage_doc: dict, plate: dict | None, lot: dict | None = None) -> dict:
    """Одна машина гаража: данные каталога, установленный номер (или null), цена покупки.
    lot — активный лот рынка машин этой машины (или None)."""
    return {
        "car": cars_data.public_car(car, owned=True),
        "plate": iss.public_plate(plate) if plate else None,
        "price_paid": garage_doc["price_paid"],
        "sell_price": cc.sell_payout(garage_doc["price_paid"]),
        "bought_at": garage_doc["bought_at"].isoformat(),
        # Шаг 18А (только добавления): экземпляр машины, закрепление, лайки
        "uid": garage_doc.get("uid"),
        "pinned": garage_doc.get("pinned_at") is not None,
        "likes": max(0, garage_doc.get("likes") or 0),
        # Шаг 18В (только добавления): машина на рынке, как в /api/players/{id}/cars
        "on_market": lot is not None,
        "market_price": lot["price"] if lot else None,
        "market_listing_id": str(lot["_id"]) if lot else None,
        # Шаг 20: косметика машины — купленное на эту машину и надетое по слотам
        "cosmetics": {"owned": cosmetics.car_owned(garage_doc), "equipped": cosmetics.car_look(garage_doc)},
    }


async def _item_by_car(uid: int, car_id: int) -> dict:
    """Свежая карточка одной машины гаража (для ответа после установки/снятия номера)."""
    doc = await get_garage().find_one({"user_id": uid, "car_id": car_id})
    car = cars_data.get_car(car_id)
    if doc is None or car is None:
        raise HTTPException(404, ERR_NOT_OWNED)
    plate = None
    if doc.get("plate_id") is not None:
        plate = await get_plates().find_one({"_id": doc["plate_id"], "owner_id": uid}, _PLATE_FIELDS)
    lots = await _lots(uid, [doc])
    return _garage_item(car, doc, plate, lots.get(doc.get("listing_id")))


class PlateSetIn(BaseModel):
    car_id: int
    plate_id: str   # публичный id номера, тот же, что в крафте и апгрейдере


class PlateRemoveIn(BaseModel):
    car_id: int


class CarPinIn(BaseModel):
    uid: str
    pinned: bool = True


# ---------- Чтение ----------
@router.get("/garage")
async def my_garage(tg: dict = Depends(get_current_user)):
    """Мои машины и итоги. collection_value = сумма ТЕКУЩИХ цен каталога по моим машинам."""
    uid = tg["id"]
    user = await _get_user(uid, {"laurels": 1, "profile_car_id": 1, "profile_car_view": 1})
    # Закреплённые первыми (шаг 18А), затем прежний порядок: новые покупки выше
    docs = await get_garage().find({"user_id": uid}).sort(
        [("pinned_at", -1), ("bought_at", -1), ("_id", -1)]).to_list(None)

    plate_ids = [d["plate_id"] for d in docs if d.get("plate_id") is not None]
    plates_by_id: dict = {}
    if plate_ids:
        async for p in get_plates().find({"_id": {"$in": plate_ids}, "owner_id": uid}, _PLATE_FIELDS):
            plates_by_id[p["_id"]] = p

    lots = await _lots(uid, docs)
    items, value = [], 0
    for d in docs:
        car = cars_data.get_car(d["car_id"])
        if car is None:   # машину убрали из каталога: не ломаем весь гараж
            log.warning("В гараже игрока %s машина %s, которой нет в каталоге", uid, d["car_id"])
            continue
        items.append(_garage_item(car, d, plates_by_id.get(d.get("plate_id")), lots.get(d.get("listing_id"))))
        value += car["price"]
    # Машина профиля (шаг 13А): id выбранной машины и её ракурс, null если ничего не выбрано
    owned_ids = {it["car"]["car_id"] for it in items}
    pcid = user.get("profile_car_id") if user.get("profile_car_id") in owned_ids else None
    return {"items": items, "cars_count": len(docs), "collection_value": value,
            "laurels": user["laurels"], "profile_car_id": pcid,
            "profile_car_view": user.get("profile_car_view") if pcid is not None else None}


@router.get("/garage/plate-candidates")
async def plate_candidates(
    q: str | None = None,
    page: int = 1,
    per_page: int = cc.PLATE_CANDIDATES_PER_PAGE_DEFAULT,
    tg: dict = Depends(get_current_user),
):
    """Свободные номера для окна выбора: мои, не на рынке и не на машине."""
    uid = tg["id"]
    _rate_limit(uid)
    page = max(1, page)
    per_page = min(cc.PLATE_CANDIDATES_PER_PAGE_MAX, max(1, per_page))

    flt: dict = {"owner_id": uid, **free_plate_filter()}
    if q:
        norm = rr.normalize_text(q[:32])  # кириллица/латиница в поиске равнозначны
        if norm:
            flt["key"] = {"$regex": re.escape(norm)}

    plates = get_plates()
    total = await plates.count_documents(flt)
    docs = await (plates.find(flt, {**_PLATE_FIELDS, "created_at": 1})
                  .sort([("rarity_rank", -1), ("created_at", -1), ("_id", -1)])
                  .skip((page - 1) * per_page).limit(per_page).to_list(per_page))
    return {
        "items": [{**iss.public_plate(d), "created_at": d["created_at"].isoformat()} for d in docs],
        "page": page, "per_page": per_page, "total": total,
        "pages": max(1, math.ceil(total / per_page)),
    }


# ---------- Установка и снятие номера ----------
@router.post("/garage/plate")
async def set_plate(body: PlateSetIn, tg: dict = Depends(get_current_user)):
    """Поставить свой свободный номер на свою машину. Если там уже стоит другой номер,
    он заменяется в той же транзакции (старый возвращается на склад)."""
    uid = tg["id"]
    _rate_limit(uid)
    car_id = body.car_id
    try:
        country, key = iss.parse_public_plate_id(body.plate_id)
    except ValueError:
        raise HTTPException(400, "Некорректный номер.")
    garage, plates = get_garage(), get_plates()
    own = {"country": country, "key": key, "owner_id": uid}

    async def tx(session):
        # 1. Машина моя?
        car_doc = await garage.find_one({"user_id": uid, "car_id": car_id}, session=session)
        if car_doc is None:
            raise HTTPException(404, ERR_NOT_OWNED)

        # 2. Занимаем номер: условие «свободен» в самом фильтре, поэтому номер на другой
        #    машине или на рынке не пройдёт даже при параллельных запросах
        plate = await plates.find_one_and_update(
            {**own, **free_plate_filter()}, {"$set": {"installed_on": car_id}},
            return_document=ReturnDocument.AFTER, session=session)
        if plate is None:
            cur = await plates.find_one(own, {"listed": 1, "installed_on": 1}, session=session)
            if cur is None:   # чужой номер неотличим от несуществующего
                raise HTTPException(404, "У вас нет такого номера.")
            if cur.get("listed") is True:
                raise HTTPException(409, "Этот номер выставлен на рынок. Сначала снимите его с продажи.")
            if cur.get("installed_on") == car_id:
                raise HTTPException(409, "Этот номер уже стоит на этой машине.")
            raise HTTPException(409, "Этот номер уже стоит на другой машине. Сначала снимите его там.")

        # 3. Старый номер этой машины уходит на склад
        old_id = car_doc.get("plate_id")
        if old_id is not None and old_id != plate["_id"]:
            await plates.update_one({"_id": old_id, "owner_id": uid, "installed_on": car_id},
                                    {"$unset": {"installed_on": ""}}, session=session)

        # 4. Запись в гараже (пишем и сюда: параллельная продажа машины упрётся в конфликт)
        await garage.update_one({"_id": car_doc["_id"]},
                                {"$set": {"plate_id": plate["_id"]}}, session=session)

    await iss.run_tx(tx)
    realtime.publish_sync(uid, ("cars", "plates"))   # шаг 24: номер на машине и на складе
    return {"ok": True, "item": await _item_by_car(uid, car_id)}


@router.post("/garage/plate/remove")
async def remove_plate(body: PlateRemoveIn, tg: dict = Depends(get_current_user)):
    """Снять номер с машины: он возвращается на склад."""
    uid = tg["id"]
    _rate_limit(uid)
    car_id = body.car_id
    garage, plates = get_garage(), get_plates()

    async def tx(session):
        car_doc = await garage.find_one({"user_id": uid, "car_id": car_id}, session=session)
        if car_doc is None:
            raise HTTPException(404, ERR_NOT_OWNED)
        plate_id = car_doc.get("plate_id")
        if plate_id is None:
            raise HTTPException(400, "На этой машине нет номера.")
        res = await plates.update_one({"_id": plate_id, "owner_id": uid, "installed_on": car_id},
                                      {"$unset": {"installed_on": ""}}, session=session)
        if res.matched_count != 1:   # не должно случаться; гараж всё равно приводим в порядок
            log.warning("Номер %s машины %s не найден у игрока %s", plate_id, car_id, uid)
        await garage.update_one({"_id": car_doc["_id"]}, {"$set": {"plate_id": None}}, session=session)

    await iss.run_tx(tx)
    realtime.publish_sync(uid, ("cars", "plates"))   # шаг 24: номер на машине и на складе
    return {"ok": True, "item": await _item_by_car(uid, car_id)}


# ---------- Закрепление машины (шаг 18А) ----------
@router.post("/garage/pin")
async def pin_car(body: CarPinIn, tg: dict = Depends(get_current_user)):
    """Закрепить или открепить свою машину по uid. Лимит — game_config.GARAGE_PIN_LIMIT.
    Запись в документ игрока сериализует параллельные закрепления: лимит не обходится."""
    uid = tg["id"]
    _rate_limit(uid)
    garage = get_garage()
    now = datetime.now(timezone.utc)

    async def tx(session):
        res = await get_users().update_one({"telegram_id": uid}, {"$set": {"garage_touch_at": now}},
                                           session=session)
        if res.matched_count != 1:
            raise HTTPException(404, ERR_NO_PROFILE)
        doc = await garage.find_one({"user_id": uid, "uid": body.uid}, {"pinned_at": 1},
                                    session=session)
        if doc is None:
            raise HTTPException(404, ERR_NOT_OWNED)
        pinned_flt = {"user_id": uid, "pinned_at": {"$exists": True}}
        if body.pinned and doc.get("pinned_at") is None:
            if await garage.count_documents(pinned_flt, session=session) >= gc.GARAGE_PIN_LIMIT:
                raise HTTPException(409, ERR_PIN_LIMIT.format(limit=gc.GARAGE_PIN_LIMIT))
            await garage.update_one({"_id": doc["_id"]}, {"$set": {"pinned_at": now}}, session=session)
        elif not body.pinned and doc.get("pinned_at") is not None:
            await garage.update_one({"_id": doc["_id"]}, {"$unset": {"pinned_at": ""}}, session=session)
        return await garage.count_documents(pinned_flt, session=session)

    count = await iss.run_tx(tx)
    realtime.publish_sync(uid, ("cars",))   # шаг 24
    return {"ok": True, "uid": body.uid, "pinned": body.pinned,
            "pinned_count": count, "pin_limit": gc.GARAGE_PIN_LIMIT}
