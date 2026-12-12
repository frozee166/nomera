"""Тестовая админка (routes/admin.py): GET /api/admin/me, POST /api/admin/laurels,
POST /api/admin/car/grant, POST /api/admin/car/remove, POST /api/admin/duels/reset,
POST /api/admin/cosmetic/grant, POST /api/admin/cosmetic/remove (шаг 20; user_id — игрок, по умолчанию сам админ).

ТОЛЬКО ДЛЯ ТЕСТИРОВАНИЯ. Доступ определяется на сервере: Telegram id из проверенного initData
должен входить в переменную окружения ADMIN_TG_IDS (числа через запятую). Иначе на ЛЮБОЙ
запрос к /api/admin/* отвечаем 404 с тем же текстом, что и у несуществующего адреса,
чтобы не раскрывать существование админки. Клиенту ничего не доверяем: чужие id не принимаются,
все действия применяются только к аккаунту самого админа.

Изменение баланса, гаража, номеров и записи в журналах (transactions, admin_log) выполняются
в одной MongoDB-транзакции, как в cars.py."""
import logging
import os
from datetime import datetime, timezone
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from pymongo import ReturnDocument

import cars_data
import cosmetics_data as cd
import issuing as iss
from auth import get_current_user
from db import (get_admin_log, get_garage, get_plates, get_transactions, get_user_cosmetics, get_users,
                make_transaction_doc)
from services import car_items, cosmetics, history, realtime
from services.realtime import publish_balance

log = logging.getLogger("nomer-club.admin")
router = APIRouter(prefix="/api/admin", tags=["admin"])

# Тот же текст, что main.py отдаёт для несуществующего адреса ("Not Found" -> "Не найдено.")
ERR_HIDDEN = "Не найдено."
ERR_NO_PROFILE = "Профиль не найден. Сначала пройдите регистрацию."
ERR_NO_CAR = "Машина не найдена."
LAURELS_LIMIT = 10_000_000


def _admin_ids() -> set[int]:
    """Список админов из ADMIN_TG_IDS. Мусор в списке пропускаем, пустая переменная = нет админов."""
    ids: set[int] = set()
    for part in os.environ.get("ADMIN_TG_IDS", "").split(","):
        part = part.strip()
        if part.isdigit():
            ids.add(int(part))
    return ids


async def admin_only(tg: dict = Depends(get_current_user)) -> int:
    """Зависимость всех админ-маршрутов: пропускает только админа, возвращает его Telegram id."""
    if tg["id"] not in _admin_ids():
        raise HTTPException(404, ERR_HIDDEN)
    return tg["id"]


async def _log(session, uid: int, action: str, payload: dict) -> None:
    """Запись в admin_log (внутри транзакции, если передана session)."""
    await get_admin_log().insert_one(
        {"tg_id": uid, "action": action, "payload": payload, "created_at": datetime.now(timezone.utc)},
        session=session)


class LaurelsIn(BaseModel):
    amount: int


class CarsIn(BaseModel):
    car_id: int | Literal["all"]


def _target_ids(car_id: int | str) -> tuple[list[int], bool]:
    """Список car_id из каталога и флаг «все»."""
    if car_id == "all":
        return [c["car_id"] for c in cars_data.all_cars()], True
    if cars_data.get_car(car_id) is None:
        raise HTTPException(404, ERR_NO_CAR)
    return [car_id], False


@router.get("/me")
async def admin_me(uid: int = Depends(admin_only)):
    return {"is_admin": True}


# ------------------------------------------------------------------ лавры
@router.post("/laurels")
async def admin_laurels(body: LaurelsIn, uid: int = Depends(admin_only)):
    a = body.amount
    if a == 0 or abs(a) > LAURELS_LIMIT:
        raise HTTPException(400, "Сумма: целое число от -10 000 000 до 10 000 000, не ноль.")
    users = get_users()

    async def tx(session):
        # laurels >= -a: при списании баланс не уйдёт ниже нуля, при начислении условие всегда верно
        after = await users.find_one_and_update(
            {"telegram_id": uid, "laurels": {"$gte": -a}}, {"$inc": {"laurels": a}},
            return_document=ReturnDocument.AFTER, session=session)
        if after is None:
            if await users.find_one({"telegram_id": uid}, {"_id": 1}, session=session) is None:
                raise HTTPException(404, ERR_NO_PROFILE)
            raise HTTPException(400, "Баланс не может стать отрицательным.")
        await get_transactions().insert_one(
            make_transaction_doc(uid, "admin_grant", a, 0, {}), session=session)
        await _log(session, uid, "laurels", {"amount": a, "balance": after["laurels"]})
        return after["laurels"]

    laurels = await iss.run_tx(tx)
    await publish_balance(uid, "admin_grant", laurels)
    return {"ok": True, "amount": a, "laurels": laurels}


# ------------------------------------------------------------------ машины
@router.post("/car/grant")
async def admin_car_grant(body: CarsIn, uid: int = Depends(admin_only)):
    """Выдать машину (или все) бесплатно. Уже имеющиеся пропускаем без ошибки.
    Шаг 18А: у каждой новой машины свой uid и событие car_granted (source="admin")."""
    ids, is_all = _target_ids(body.car_id)
    garage = get_garage()
    uids = {i: car_items.new_uid() for i in ids}   # до транзакции: повтор колбэка их не меняет
    now = datetime.now(timezone.utc)

    async def tx(session):
        have = {d["car_id"] async for d in garage.find(
            {"user_id": uid, "car_id": {"$in": ids}}, {"car_id": 1}, session=session)}
        new = [i for i in ids if i not in have]
        for i in new:
            res = await garage.insert_one(
                {"user_id": uid, "car_id": i, "uid": uids[i], "plate_id": None, "price_paid": 0,
                 "bought_at": now}, session=session)
            await history.record(session, history.CAR_GRANTED,
                                 [history.car_obj(cars_data.get_car(i) or {"car_id": i}, uids[i])],
                                 from_id=None, to_id=uid, source=history.SOURCE_ADMIN,
                                 ref_coll="garage", ref_id=res.inserted_id, created_at=now)
        await _log(session, uid, "car_grant", {"car_id": "all" if is_all else ids[0], "granted": len(new)})
        return len(new)

    granted = await iss.run_tx(tx)
    realtime.publish_sync(uid, ("cars",))   # шаг 24: гараж на других устройствах
    return {"ok": True, "granted": granted}


@router.post("/car/remove")
async def admin_car_remove(body: CarsIn, uid: int = Depends(admin_only)):
    """Забрать машину (или все), лавры НЕ начисляются. Как продажа магазину (car_items.end_car):
    установленный номер возвращается на склад, машина уходит из профиля и защиты дуэлей,
    лайки машины удаляются. Шаг 18А: событие car_removed (source="admin") на каждую машину."""
    ids, is_all = _target_ids(body.car_id)
    garage, plates = get_garage(), get_plates()

    listings: list = []   # лоты изъятых машин: после commit уходят из открытых лент (шаг 24)

    async def tx(session):
        now = datetime.now(timezone.utc)
        gflt = {"user_id": uid} if is_all else {"user_id": uid, "car_id": ids[0]}
        removed = 0
        listings.clear()   # колбэк может повториться
        for doc in [d async for d in garage.find(gflt, session=session)]:
            # Кто удалил запись, тот и завершает «жизнь» машины: двойное изъятие невозможно
            if await garage.find_one_and_delete({"_id": doc["_id"]}, session=session) is None:
                continue
            removed += 1
            if doc.get("listing_id") is not None:
                listings.append(doc["listing_id"])
            await car_items.end_car(session, uid, doc)
            await history.record(session, history.CAR_REMOVED,
                                 [history.car_obj(cars_data.get_car(doc["car_id"]) or {"car_id": doc["car_id"]},
                                                  doc.get("uid"))],
                                 from_id=uid, to_id=None, source=history.SOURCE_ADMIN,
                                 ref_coll="garage", ref_id=doc["_id"], created_at=now)
        # Страховка для рассинхрона garage.plate_id <-> plates.installed_on: номера, оставшиеся
        # на изъятых моделях, тоже на склад (поле удаляется, как при продаже машины)
        pflt = ({"owner_id": uid, "installed_on": {"$exists": True}} if is_all
                else {"owner_id": uid, "installed_on": ids[0]})
        await plates.update_many(pflt, {"$unset": {"installed_on": ""}}, session=session)
        await _log(session, uid, "car_remove", {"car_id": "all" if is_all else ids[0], "removed": removed})
        return removed

    removed = await iss.run_tx(tx)
    realtime.publish_sync(uid, ("cars", "plates", "profile"))   # шаг 24
    for listing_id in listings:
        realtime.publish_market_removed("cars", listing_id, "removed")
    return {"ok": True, "removed": removed}


# ------------------------------------------------------------------ косметика (шаг 20)
class CosmeticAdminIn(BaseModel):
    item_id: str
    uid: str | None = None       # машина игрока — для косметики машины
    user_id: int | None = None   # кому выдать или у кого забрать (фаза 3); нет — сам админ


def _cosmetic_item(item_id: str) -> dict:
    item = cd.get_item(item_id)
    if item is None:
        raise HTTPException(404, cosmetics.ERR_TEXT[cosmetics.NOT_FOUND])
    if item["price"]["kind"] == "free":
        raise HTTPException(400, "Бесплатный предмет и так есть у всех.")
    return item


async def _target(session, admin_id: int, user_id: int | None) -> int:
    """Игрок, которому админ выдаёт предмет или у которого забирает: по умолчанию сам админ."""
    target = admin_id if user_id is None else user_id
    if await get_users().find_one({"telegram_id": target}, {"_id": 1}, session=session) is None:
        raise HTTPException(404, "Игрок с таким id не найден.")
    return target


async def _admin_car(session, uid: int, car_uid: str | None) -> dict:
    if not car_uid or not car_items.is_uid(car_uid):
        raise HTTPException(400, "Для косметики машины укажите uid машины игрока.")
    doc = await get_garage().find_one({"uid": car_uid, "user_id": uid}, session=session)
    if doc is None:
        raise HTTPException(404, ERR_NO_CAR)
    return doc


@router.post("/cosmetic/grant")
async def admin_cosmetic_grant(body: CosmeticAdminIn, uid: int = Depends(admin_only)):
    """Выдать предмет игроку (user_id, по умолчанию себе) или на его машину бесплатно.
    Событие cosmetic_granted, source="admin". Уже есть — 409, ничего не меняется."""
    item = _cosmetic_item(body.item_id)
    now = datetime.now(timezone.utc)

    async def tx(session):
        who = await _target(session, uid, body.user_id)
        if item["type"] in cd.CAR_TYPES:
            doc = await _admin_car(session, who, body.uid)
            res = await get_garage().update_one(
                {"_id": doc["_id"], "user_id": who, "cosmetics.owned": {"$ne": item["id"]}},
                {"$addToSet": {"cosmetics.owned": item["id"]}}, session=session)
            if res.matched_count == 0:
                raise HTTPException(409, "Этот предмет уже есть на машине.")
            objects = [history.cosmetic_obj(item),
                       history.car_obj(cars_data.get_car(doc["car_id"]) or {"car_id": doc["car_id"]}, doc.get("uid"))]
            ref = doc["_id"]
            ref_coll = "garage"
        else:
            inv = get_user_cosmetics()
            if await inv.find_one({"user_id": who, "item_id": item["id"]}, {"_id": 1}, session=session):
                raise HTTPException(409, cosmetics.ERR_TEXT[cosmetics.ALREADY_OWNED])
            res = await inv.insert_one({"user_id": who, "item_id": item["id"], "acquired_at": now,
                                        "source": "admin"}, session=session)
            objects, ref, ref_coll = [history.cosmetic_obj(item)], res.inserted_id, "user_cosmetics"
        await history.record(session, history.COSMETIC_GRANTED, objects, from_id=None, to_id=who,
                             source=history.SOURCE_ADMIN, ref_coll=ref_coll, ref_id=ref, created_at=now)
        await _log(session, uid, "cosmetic_grant", {"item_id": item["id"], "uid": body.uid, "user_id": who})
        return who

    who = await iss.run_tx(tx)
    # Шаг 24: у цели (не обязательно админ) меняются косметика, вид в профиле и машины
    realtime.publish_sync(who, ("cosmetics", "profile", "cars"), own=who == uid)
    return {"ok": True, "item_id": item["id"]}


@router.post("/cosmetic/remove")
async def admin_cosmetic_remove(body: CosmeticAdminIn, uid: int = Depends(admin_only)):
    """Забрать предмет у игрока (user_id, по умолчанию у себя) или с его машины, лавры НЕ возвращаются. Надетый предмет
    снимается в той же транзакции (аватар — на аватар по умолчанию). Событие cosmetic_removed."""
    item = _cosmetic_item(body.item_id)
    now = datetime.now(timezone.utc)

    async def tx(session):
        who = await _target(session, uid, body.user_id)
        if item["type"] in cd.CAR_TYPES:
            doc = await _admin_car(session, who, body.uid)
            slot = cd.CAR_TYPES[item["type"]]
            upd: dict = {"$pull": {"cosmetics.owned": item["id"]}}
            if ((doc.get("cosmetics") or {}).get("equipped") or {}).get(slot) == item["id"]:
                upd["$unset"] = {f"cosmetics.equipped.{slot}": ""}
            res = await get_garage().update_one(
                {"_id": doc["_id"], "user_id": who, "cosmetics.owned": item["id"]}, upd, session=session)
            if res.matched_count == 0:
                raise HTTPException(404, "Этого предмета нет на машине.")
            objects = [history.cosmetic_obj(item),
                       history.car_obj(cars_data.get_car(doc["car_id"]) or {"car_id": doc["car_id"]}, doc.get("uid"))]
            ref, ref_coll = doc["_id"], "garage"
        else:
            gone = await get_user_cosmetics().find_one_and_delete(
                {"user_id": who, "item_id": item["id"]}, session=session)
            if gone is None:
                raise HTTPException(404, cosmetics.ERR_TEXT[cosmetics.NOT_OWNED])
            users = get_users()
            if item["type"] == "avatar":
                await users.update_one({"telegram_id": who, "avatar": item["id"]},
                                       {"$set": {"avatar": cd.DEFAULT_AVATAR}}, session=session)
            else:
                field = f"equipped.{item['type']}"
                await users.update_one({"telegram_id": who, field: item["id"]},
                                       {"$unset": {field: ""}}, session=session)
            objects, ref, ref_coll = [history.cosmetic_obj(item)], gone["_id"], "user_cosmetics"
        await history.record(session, history.COSMETIC_REMOVED, objects, from_id=who, to_id=None,
                             source=history.SOURCE_ADMIN, ref_coll=ref_coll, ref_id=ref, created_at=now)
        await _log(session, uid, "cosmetic_remove", {"item_id": item["id"], "uid": body.uid, "user_id": who})
        return who

    who = await iss.run_tx(tx)
    realtime.publish_sync(who, ("cosmetics", "profile", "cars"), own=who == uid)   # шаг 24
    return {"ok": True, "item_id": item["id"]}


# ------------------------------------------------------------------ дуэли
@router.post("/duels/reset")
async def admin_duels_reset(uid: int = Depends(admin_only)):
    """Сбросить счётчик атак на сегодня. Минутный и секундный лимиты хранятся в памяти процесса
    (routes/duels.py) и сами истекают за минуту, в базе их нет."""
    res = await get_users().update_one({"telegram_id": uid}, {"$set": {"duel_attacks_today": 0}})
    if res.matched_count == 0:
        raise HTTPException(404, ERR_NO_PROFILE)
    await _log(None, uid, "duels_reset", {})
    return {"ok": True}
