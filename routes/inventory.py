"""Действия с номером на складе (шаг 16): закрепить/открепить и удалить.

POST /api/inventory/pin     {id: "RU:A777AA77", pinned: true|false}
    Закреплённые номера идут первыми в GET /api/inventory (plates.pinned_at, новые выше).
    Лимит — game_config.INVENTORY_PIN_LIMIT. При смене владельца (рынок, обмен) поле снимается.
POST /api/inventory/delete  {id: "RU:A777AA77"}
    Только свой номер; нельзя, если он выставлен на рынок или участвует в активном обмене.
    Если номер стоит на машине, машина остаётся без номера. Лавров взамен нет. В одной
    транзакции: удаление, событие истории plate_deleted, пересчёт очков коллекции.

Передача номера (подарок) отдельного API не имеет: это обычное предложение обмена
POST /api/trades/create с give=[номер], want=[] и нулём лавров (получатель принимает)."""
import time
from collections import deque
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

import game_config as gc
import issuing as iss
import trade_config as tc
from auth import get_current_user
from db import get_garage, get_plates, get_trades, get_users
from services import history, likes, realtime
from services.score import recalc_score

router = APIRouter(prefix="/api", tags=["inventory"])

ERR_NO_PROFILE = "Профиль не найден. Сначала пройдите регистрацию."
ERR_NO_PLATE = "У вас нет такого номера."
ERR_PIN_LIMIT = "Можно закрепить не больше {limit} номеров. Открепите какой-нибудь из закреплённых."
ERR_LISTED = "Номер выставлен на рынок. Сначала снимите его с продажи."
ERR_IN_TRADE = ("Номер участвует в активном обмене. Отзовите или отклоните предложение, "
                "потом удалите номер.")
ERR_CHANGED = "Номер изменился во время запроса. Обновите склад и попробуйте ещё раз."

_hits: dict[int, deque] = {}


def _rate_limit(user_id: int) -> None:
    now = time.monotonic()
    q = _hits.setdefault(user_id, deque())
    while q and now - q[0] >= 1.0:
        q.popleft()
    if len(q) >= gc.INVENTORY_RATE_LIMIT_PER_SECOND:
        raise HTTPException(429, "Слишком много запросов. Подождите секунду.")
    q.append(now)
    if len(_hits) > 5000:
        for uid in [u for u, d in _hits.items() if not d or now - d[-1] > 1.0]:
            _hits.pop(uid, None)


def _parse(pid: str) -> tuple[str, str]:
    try:
        return iss.parse_public_plate_id(pid)
    except ValueError:
        raise HTTPException(400, "Некорректный номер.")


async def _touch_user(uid: int, now: datetime, session) -> None:
    """Запись в документ игрока сериализует параллельные действия со складом одного игрока
    (лимит закреплений не обходится параллельными запросами; создание обмена тоже пишет сюда)."""
    res = await get_users().update_one({"telegram_id": uid}, {"$set": {"inventory_touch_at": now}},
                                       session=session)
    if res.matched_count != 1:
        raise HTTPException(404, ERR_NO_PROFILE)


class PinIn(BaseModel):
    id: str
    pinned: bool = True


class DeleteIn(BaseModel):
    id: str


# ---------- Закрепить / открепить ----------
@router.post("/inventory/pin")
async def pin_plate(body: PinIn, tg: dict = Depends(get_current_user)):
    uid = tg["id"]
    _rate_limit(uid)
    country, key = _parse(body.id)
    plates = get_plates()
    now = datetime.now(timezone.utc)

    async def tx(session):
        await _touch_user(uid, now, session)
        own = {"owner_id": uid, "country": country, "key": key}
        plate = await plates.find_one(own, {"pinned_at": 1}, session=session)
        if plate is None:
            raise HTTPException(404, ERR_NO_PLATE)
        if body.pinned and plate.get("pinned_at") is None:
            pinned = await plates.count_documents(
                {"owner_id": uid, "pinned_at": {"$exists": True}}, session=session)
            if pinned >= gc.INVENTORY_PIN_LIMIT:
                raise HTTPException(409, ERR_PIN_LIMIT.format(limit=gc.INVENTORY_PIN_LIMIT))
            await plates.update_one({"_id": plate["_id"]}, {"$set": {"pinned_at": now}},
                                    session=session)
        elif not body.pinned and plate.get("pinned_at") is not None:
            await plates.update_one({"_id": plate["_id"]}, {"$unset": {"pinned_at": ""}},
                                    session=session)
        return await plates.count_documents({"owner_id": uid, "pinned_at": {"$exists": True}},
                                            session=session)

    count = await iss.run_tx(tx)
    realtime.publish_sync(uid, ("plates",))   # шаг 24
    return {"ok": True, "id": f"{country}:{key}", "pinned": body.pinned,
            "pinned_count": count, "pin_limit": gc.INVENTORY_PIN_LIMIT}


# ---------- Удалить ----------
@router.post("/inventory/delete")
async def delete_plate(body: DeleteIn, tg: dict = Depends(get_current_user)):
    uid = tg["id"]
    _rate_limit(uid)
    country, key = _parse(body.id)
    pid = f"{country}:{key}"
    plates, garage, trades = get_plates(), get_garage(), get_trades()
    now = datetime.now(timezone.utc)

    async def tx(session):
        await _touch_user(uid, now, session)
        plate = await plates.find_one({"owner_id": uid, "country": country, "key": key},
                                      session=session)
        if plate is None:
            raise HTTPException(404, ERR_NO_PLATE)
        if plate.get("listed") is True:
            raise HTTPException(409, ERR_LISTED)
        # Активный обмен: мой номер отдаю (я отправитель) или его у меня просят (я получатель)
        if await trades.find_one(
                {"status": tc.STATUS_PENDING, "expires_at": {"$gt": now},
                 "$or": [{"from_id": uid, "give": pid}, {"to_id": uid, "want": pid}]},
                {"_id": 1}, session=session):
            raise HTTPException(409, ERR_IN_TRADE)
        # Стоит на машине: машина остаётся без номера (обе стороны связи — в этой транзакции)
        car_id = plate.get("installed_on")
        if car_id is not None:
            await garage.update_one({"user_id": uid, "car_id": car_id, "plate_id": plate["_id"]},
                                    {"$set": {"plate_id": None}}, session=session)
        res = await plates.delete_one({"_id": plate["_id"], "owner_id": uid, "listed": {"$ne": True}},
                                      session=session)
        if res.deleted_count != 1:
            raise HTTPException(409, ERR_CHANGED)
        await likes.drop_plate_likes(session, [plate])   # лайки номера уходят вместе с ним (шаг 17)
        await history.record(session, history.PLATE_DELETED, [history.plate_obj(plate)],
                             from_id=uid, to_id=None, ref_coll="plates", ref_id=plate["_id"],
                             created_at=now)
        score = await recalc_score(uid, session=session)
        return {"car_id": car_id, "score": score}

    out = await iss.run_tx(tx)
    realtime.publish_sync(uid, ("plates", "cars") if out["car_id"] else ("plates",))   # шаг 24
    score = out["score"] or {"score": 0, "plates_count": 0}
    return {"ok": True, "id": pid, "uninstalled_car_id": out["car_id"],
            "score": score["score"], "plates_count": score["plates_count"]}
