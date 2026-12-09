"""Тестовая админка (routes/admin.py): GET /api/admin/me, POST /api/admin/laurels,
POST /api/admin/car/grant, POST /api/admin/car/remove, POST /api/admin/duels/reset.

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
import issuing as iss
from auth import get_current_user
from db import (get_admin_log, get_garage, get_plates, get_transactions, get_users,
                make_transaction_doc)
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
    """Выдать машину (или все) бесплатно. Уже имеющиеся пропускаем без ошибки."""
    ids, is_all = _target_ids(body.car_id)
    garage = get_garage()

    async def tx(session):
        have = {d["car_id"] async for d in garage.find(
            {"user_id": uid, "car_id": {"$in": ids}}, {"car_id": 1}, session=session)}
        new = [i for i in ids if i not in have]
        if new:
            now = datetime.now(timezone.utc)
            await garage.insert_many(
                [{"user_id": uid, "car_id": i, "plate_id": None, "price_paid": 0, "bought_at": now}
                 for i in new], session=session)
        await _log(session, uid, "car_grant", {"car_id": "all" if is_all else ids[0], "granted": len(new)})
        return len(new)

    return {"ok": True, "granted": await iss.run_tx(tx)}


@router.post("/car/remove")
async def admin_car_remove(body: CarsIn, uid: int = Depends(admin_only)):
    """Забрать машину (или все). Установленные номера возвращаются на склад, лавры НЕ начисляются.
    Если машина была защитной, duel_car_id сбрасывается; если стояла в профиле, снимается и там."""
    ids, is_all = _target_ids(body.car_id)
    garage, plates, users = get_garage(), get_plates(), get_users()

    async def tx(session):
        gflt = {"user_id": uid} if is_all else {"user_id": uid, "car_id": ids[0]}
        removed = (await garage.delete_many(gflt, session=session)).deleted_count
        # Номера, стоявшие на этих машинах, освобождаем (поле удаляется, как при продаже машины)
        pflt = ({"owner_id": uid, "installed_on": {"$exists": True}} if is_all
                else {"owner_id": uid, "installed_on": ids[0]})
        await plates.update_many(pflt, {"$unset": {"installed_on": ""}}, session=session)
        # Защитная машина
        dflt = ({"telegram_id": uid, "duel_car_id": {"$exists": True}} if is_all
                else {"telegram_id": uid, "duel_car_id": ids[0]})
        await users.update_one(dflt, {"$unset": {"duel_car_id": ""}}, session=session)
        # Машина профиля (шаг 13А)
        pcflt = ({"telegram_id": uid, "profile_car_id": {"$exists": True}} if is_all
                 else {"telegram_id": uid, "profile_car_id": ids[0]})
        await users.update_one(pcflt, {"$unset": {"profile_car_id": "", "profile_car_view": ""}},
                               session=session)
        await _log(session, uid, "car_remove", {"car_id": "all" if is_all else ids[0], "removed": removed})
        return removed

    return {"ok": True, "removed": await iss.run_tx(tx)}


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
