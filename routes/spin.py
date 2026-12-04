"""API прокруток и склада: GET /api/spin/status, POST /api/spin, GET /api/inventory."""
import asyncio
import logging
import math
import re
import time
from collections import deque
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError

import referral
import rarity as rr
from auth import get_current_user
from db import get_listings, get_plates, get_users
from routes import tasks
from routes.profile import level_info

log = logging.getLogger("nomer-club.spin")
router = APIRouter(prefix="/api", tags=["spin"])

# ---------- Настройки ----------
FREE_SPINS_MAX = 10              # максимум бесплатного запаса
FREE_SPIN_REGEN_SECONDS = 6 * 60  # +1 бесплатная прокрутка каждые 6 минут
SPIN_RATE_LIMIT = 5              # не больше 5 запросов /api/spin в секунду на пользователя
SAME_RARITY_RETRIES = 10         # попыток при коллизии номера, потом редкость понижается
ALLOWED_COUNTS = (1, 10)


class SpinIn(BaseModel):
    country: str
    count: int


# ---------- Защита от частых запросов (в памяти процесса) ----------
_hits: dict[int, deque] = {}


def _rate_limit(user_id: int) -> None:
    now = time.monotonic()
    q = _hits.setdefault(user_id, deque())
    while q and now - q[0] >= 1.0:
        q.popleft()
    if len(q) >= SPIN_RATE_LIMIT:
        raise HTTPException(429, "Слишком много запросов. Подождите секунду.")
    q.append(now)
    if len(_hits) > 5000:  # чистим давно неактивных, чтобы словарь не рос бесконечно
        for uid in [u for u, d in _hits.items() if not d or now - d[-1] > 1.0]:
            _hits.pop(uid, None)


# ---------- Бесплатный запас: ленивое восстановление ----------
def compute_regen(free: int, anchor: datetime, now: datetime):
    """Чистая функция. Возвращает (free, anchor) после восстановления.
    anchor — момент, от которого идёт отсчёт следующей прокрутки."""
    if free >= FREE_SPINS_MAX:
        return free, anchor
    gained = int((now - anchor).total_seconds() // FREE_SPIN_REGEN_SECONDS)
    if gained <= 0:
        return free, anchor
    new_free = min(FREE_SPINS_MAX, free + gained)
    if new_free >= FREE_SPINS_MAX:
        return new_free, now
    return new_free, anchor + timedelta(seconds=gained * FREE_SPIN_REGEN_SECONDS)


def _next_free_in(doc: dict, now: datetime) -> int:
    """Секунд до следующей бесплатной прокрутки (0, если запас полный)."""
    if doc["free_spins"] >= FREE_SPINS_MAX:
        return 0
    left = doc["free_spins_updated_at"] + timedelta(seconds=FREE_SPIN_REGEN_SECONDS) - now
    return max(0, math.ceil(left.total_seconds()))


async def _load_user(telegram_id: int) -> dict:
    """Профиль с актуальным бесплатным запасом. Старым пользователям ставит значения по умолчанию."""
    users = get_users()
    now = datetime.now(timezone.utc)
    doc = await users.find_one({"telegram_id": telegram_id})
    if doc is None:
        raise HTTPException(404, "Профиль не найден. Сначала пройдите регистрацию.")

    if "free_spins" not in doc:
        # Условие $exists делает подстановку безопасной при параллельных запросах
        await users.update_one(
            {"telegram_id": telegram_id, "free_spins": {"$exists": False}},
            {"$set": {"free_spins": FREE_SPINS_MAX, "free_spins_updated_at": now, "total_spins": 0}},
        )
        doc = await users.find_one({"telegram_id": telegram_id})

    for _ in range(3):
        free = doc["free_spins"]
        anchor = doc.get("free_spins_updated_at") or now
        new_free, new_anchor = compute_regen(free, anchor, now)
        if (new_free, new_anchor) == (free, anchor):
            return doc
        # Пишем только если никто не успел изменить запас (иначе перечитываем и считаем заново)
        upd = await users.find_one_and_update(
            {"_id": doc["_id"], "free_spins": free, "free_spins_updated_at": anchor},
            {"$set": {"free_spins": new_free, "free_spins_updated_at": new_anchor}},
            return_document=ReturnDocument.AFTER,
        )
        if upd is not None:
            return upd
        doc = await users.find_one({"_id": doc["_id"]})
    return doc


def _xp_fields(xp: int) -> dict:
    return level_info(xp)


# ---------- Выдача номеров ----------
async def _issue_plate(country: str, rarity: str, owner_id: int) -> dict:
    """Генерирует и сохраняет один номер. При коллизии: до 10 попыток той же редкости,
    потом редкость понижается на ступень."""
    plates = get_plates()
    current = rarity
    while True:
        for _ in range(SAME_RARITY_RETRIES):
            g = rr.generate(country, current)
            doc = {
                "country": country, "key": g["key"], "display": g["display"], "region": g["region"],
                "rarity": current, "rarity_rank": rr.RARITY_RANK[current],
                "owner_id": owner_id, "created_at": datetime.now(timezone.utc), "source": "spin",
                "listed": False,  # выставлен ли номер на рынок (у старых документов поля нет = False)
            }
            try:
                await plates.insert_one(doc)  # insert_one добавит в doc поле _id
                return doc
            except DuplicateKeyError:
                continue  # такой номер уже у кого-то есть
        lower = rr.downgrade(current)
        if lower is None:
            raise RuntimeError(f"Не удалось выдать номер {country}/{rarity}")
        current = lower


async def _refund(user_id, use_free: int, use_laurels: int, count: int, plate_ids: list) -> None:
    """Компенсация: вернуть списанное, откатить XP и счётчик, удалить уже сохранённые номера."""
    try:
        if plate_ids:
            await get_plates().delete_many({"_id": {"$in": plate_ids}})
        await get_users().update_one(
            {"_id": user_id},
            {"$inc": {"free_spins": use_free, "laurels": use_laurels, "xp": -count, "total_spins": -count}},
        )
    except Exception:
        log.exception("Не удалось выполнить компенсацию для пользователя %s", user_id)


# ---------- Маршруты ----------
@router.get("/spin/status")
async def spin_status(tg: dict = Depends(get_current_user)):
    doc = await _load_user(tg["id"])
    now = datetime.now(timezone.utc)
    return {
        "free_spins": doc["free_spins"],
        "free_spins_max": FREE_SPINS_MAX,
        "next_free_in": _next_free_in(doc, now),
        "regen_seconds": FREE_SPIN_REGEN_SECONDS,
        "laurels": doc["laurels"],
    }


@router.post("/spin")
async def spin(body: SpinIn, tg: dict = Depends(get_current_user)):
    _rate_limit(tg["id"])
    if body.country not in rr.COUNTRIES:
        raise HTTPException(400, "Выберите страну из списка: RU, UA, BY, KZ, GE.")
    if body.count not in ALLOWED_COUNTS:
        raise HTTPException(400, "Можно крутить 1 или 10 раз за раз.")
    count = body.count
    users = get_users()
    now = datetime.now(timezone.utc)

    # 1. Атомарное списание: сначала бесплатный запас, потом лавры. Условия в фильтре
    #    не дают уйти в минус при параллельных запросах.
    after = None
    for _ in range(3):
        doc = await _load_user(tg["id"])
        free, laurels = doc["free_spins"], doc["laurels"]
        if free + laurels < count:
            raise HTTPException(
                400,
                f"Не хватает прокруток: нужно {count}, у вас {free} бесплатных и {laurels} лавров. "
                "Ничего не списано.",
            )
        use_free = min(free, count)
        use_laurels = count - use_free
        after = await users.find_one_and_update(
            {"_id": doc["_id"], "free_spins": {"$gte": use_free}, "laurels": {"$gte": use_laurels}},
            [  # конвейер обновления (MongoDB 4.2+): всё считается на стороне базы
                {"$set": {"free_spins_updated_at": {
                    # если запас был полным, отсчёт восстановления начинается с этого момента
                    "$cond": [{"$gte": ["$free_spins", FREE_SPINS_MAX]}, now, "$free_spins_updated_at"]}}},
                {"$set": {
                    "free_spins": {"$subtract": ["$free_spins", use_free]},
                    "laurels": {"$subtract": ["$laurels", use_laurels]},
                    "xp": {"$add": ["$xp", count]},
                    "total_spins": {"$add": [{"$ifNull": ["$total_spins", 0]}, count]},
                }},
            ],
            return_document=ReturnDocument.AFTER,
        )
        if after is not None:
            break
    if after is None:
        raise HTTPException(409, "Баланс изменился во время запроса. Попробуйте ещё раз.")

    # 2. Выдача номеров. Редкость выбирается первой, потом под неё генерируется номер.
    rarities = [rr.pick_rarity() for _ in range(count)]
    try:
        results = await asyncio.gather(
            *(_issue_plate(body.country, r, tg["id"]) for r in rarities), return_exceptions=True)
    except BaseException:
        await _refund(after["_id"], use_free, use_laurels, count, [])
        raise
    saved = [r for r in results if isinstance(r, dict)]
    if len(saved) != count:
        for r in results:
            if isinstance(r, BaseException):
                log.error("Ошибка выдачи номера: %r", r)
        await _refund(after["_id"], use_free, use_laurels, count, [p["_id"] for p in saved])
        raise HTTPException(500, "Не удалось выдать номера. Списанное возвращено, попробуйте ещё раз.")

    # 3. Уровень хранится в профиле; $max гарантирует, что он только растёт
    lvl = _xp_fields(after["xp"])
    try:
        await users.update_one({"_id": after["_id"]}, {"$max": {"level": lvl["level"]}})
    except Exception:
        log.exception("Не удалось обновить уровень")  # не критично: уровень считается из XP

    # 4. Прогресс ежедневных заданий. Ошибка здесь не должна ломать прокрутку
    try:
        await tasks.on_spin(tg["id"], body.country, saved)
    except Exception:
        log.exception("Не удалось обновить прогресс ежедневных заданий")

    # 5. Реферальный бонус пригласившему (друг дошёл до 20 прокруток). Ошибка не ломает прокрутку
    try:
        await referral.maybe_pay_activity_bonus(after)
    except Exception:
        log.exception("Не удалось проверить реферальный бонус")

    return {
        "results": [
            {"display": p["display"], "country": p["country"], "rarity": p["rarity"], "region": p["region"]}
            for p in saved
        ],
        "spent": {"free": use_free, "laurels": use_laurels},
        "free_spins": after["free_spins"],
        "next_free_in": _next_free_in(after, datetime.now(timezone.utc)),
        "laurels": after["laurels"],
        "xp": after["xp"],
        **lvl,
    }


@router.get("/inventory")
async def inventory(
    page: int = 1,
    per_page: int = 24,
    rarity: str | None = None,
    country: str | None = None,
    q: str | None = None,
    listed: bool | None = None,
    tg: dict = Depends(get_current_user),
):
    """Склад: сначала самые редкие, внутри редкости — новые выше.
    listed=true — только выставленные на рынок, listed=false — только не выставленные."""
    page = max(1, page)
    per_page = min(100, max(1, per_page))
    flt: dict = {"owner_id": tg["id"]}
    if rarity:
        if rarity not in rr.RARITY_RANK:
            raise HTTPException(400, "Неизвестная редкость.")
        flt["rarity"] = rarity
    if country:
        if country not in rr.COUNTRIES:
            raise HTTPException(400, "Неизвестная страна.")
        flt["country"] = country
    if q:
        norm = rr.normalize_text(q)  # кириллица/латиница в поиске равнозначны
        if norm:
            flt["key"] = {"$regex": re.escape(norm)}
    if listed is True:
        flt["listed"] = True
    elif listed is False:
        flt["listed"] = {"$ne": True}  # у старых документов поля нет: считаем «не выставлен»

    plates = get_plates()
    total = await plates.count_documents(flt)
    cursor = (
        plates.find(flt, {"display": 1, "country": 1, "rarity": 1, "region": 1, "created_at": 1,
                          "listed": 1})
        .sort([("rarity_rank", -1), ("created_at", -1), ("_id", -1)])
        .skip((page - 1) * per_page)
        .limit(per_page)
    )
    docs = await cursor.to_list(per_page)

    # Цена и id объявления для выставленных номеров этой страницы (один запрос на страницу).
    # Среди активных объявлений plate_id уникален (частичный индекс), так что путаницы нет.
    listing_by_plate: dict = {}
    listed_ids = [d["_id"] for d in docs if d.get("listed")]
    if listed_ids:
        async for lst in get_listings().find(
                {"plate_id": {"$in": listed_ids}, "status": "active"}, {"plate_id": 1, "price": 1}):
            listing_by_plate[lst["plate_id"]] = lst

    items = []
    for d in docs:
        lst = listing_by_plate.get(d["_id"])
        items.append({
            "display": d["display"], "country": d["country"], "rarity": d["rarity"],
            "region": d.get("region"), "created_at": d["created_at"].isoformat(),
            "listed": bool(d.get("listed")),
            "price": lst["price"] if lst else None,
            "listing_id": str(lst["_id"]) if lst else None,  # нужен для «Снять с продажи»
        })

    # Счётчики по всему складу (без учёта фильтров), чтобы вкладки показывали числа
    counts = {r: 0 for r in rr.RARITIES}
    async for row in plates.aggregate([{"$match": {"owner_id": tg["id"]}},
                                       {"$group": {"_id": "$rarity", "n": {"$sum": 1}}}]):
        if row["_id"] in counts:
            counts[row["_id"]] = row["n"]
    counts["total"] = sum(counts.values())

    return {
        "items": items, "page": page, "per_page": per_page, "total": total,
        "pages": max(1, math.ceil(total / per_page)), "counts": counts,
    }
