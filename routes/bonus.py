"""Ежедневный бонус со стриком и золотая снежинка (новогодний ивент).

  GET  /api/bonus/daily          состояние серии
  POST /api/bonus/daily/claim    забрать бонус (раз в календарный день по МСК)
  GET  /api/snowflake/status     когда будет доступна следующая снежинка
  POST /api/snowflake/catch      поймать снежинку

Поля в users: daily_streak, last_daily_day (МСК),
              last_snowflake_at, snowflake_day (МСК), snowflake_count.
"""
import logging
import math
import random
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException
from pymongo import ReturnDocument

from auth import get_current_user
from db import get_users, log_transaction
from services import realtime
from timeutil import moscow_day, next_reset, prev_day, seconds_until_reset

log = logging.getLogger("nomer-club.bonus")
router = APIRouter(prefix="/api", tags=["bonus"])

# ---------- Настройки ----------
DAILY_REWARDS = (1, 1, 2, 2, 3, 3, 5)  # лавры по дням серии
CYCLE = len(DAILY_REWARDS)

SNOWFLAKE_MIN, SNOWFLAKE_MAX = 5, 10      # награда, лавры
SNOWFLAKE_COOLDOWN = timedelta(hours=3)   # кулдаун на пользователя
SNOWFLAKE_PER_DAY = 5                     # максимум в сутки (сутки по МСК)


# ---------- Чистые функции: стрик (покрыты тестами) ----------
def next_streak_day(streak: int, last_day: str | None, today: str) -> int:
    """Номер дня серии (1..7), который игрок получит, если заберёт бонус сегодня."""
    if last_day == prev_day(today):          # вчера забирал: серия продолжается
        streak = max(0, int(streak or 0))
        return 1 if streak >= CYCLE else streak + 1  # после 7-го дня цикл начинается заново
    return 1                                 # пропуск дня (или первый раз): серия с нуля


def daily_state(streak: int | None, last_day: str | None, today: str) -> dict:
    """Состояние ежедневного бонуса.
    day — день серии (который можно забрать сегодня или который уже забран сегодня),
    completed_days — сколько дней серии засчитано (0, если серия оборвана)."""
    streak = max(0, min(int(streak or 0), CYCLE))
    if last_day == today:  # сегодня уже забрано
        day = max(1, streak)
        return {"can_claim": False, "day": day, "completed_days": streak,
                "reward": DAILY_REWARDS[day - 1]}
    day = next_streak_day(streak, last_day, today)
    # новый цикл (день 1) и пропуск дня начинаются с нуля засчитанных дней
    completed = streak if (last_day == prev_day(today) and streak < CYCLE) else 0
    return {"can_claim": True, "day": day, "completed_days": completed,
            "reward": DAILY_REWARDS[day - 1]}


# ---------- Чистые функции: снежинка (покрыты тестами) ----------
def _aware(dt: datetime | None) -> datetime | None:
    if dt is not None and dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt


def snowflake_state(last_at: datetime | None, sf_day: str | None, sf_count: int | None,
                    now: datetime, today: str) -> dict:
    """Можно ли ловить снежинку сейчас и когда будет можно."""
    count_today = int(sf_count or 0) if sf_day == today else 0
    last_at = _aware(last_at)
    ready_at = last_at + SNOWFLAKE_COOLDOWN if last_at else now
    reason = None
    next_at = ready_at
    if count_today >= SNOWFLAKE_PER_DAY:
        next_at = max(ready_at, next_reset(now))  # лимит исчерпан: ждём новых суток по МСК
        reason = "daily_limit"
    available = next_at <= now
    if not available and reason is None:
        reason = "cooldown"
    next_in = 0 if available else max(1, math.ceil((next_at - now).total_seconds()))
    return {
        "available": available,
        "next_in": next_in,
        "next_at": next_at.isoformat() if not available else None,
        "left_today": max(0, SNOWFLAKE_PER_DAY - count_today),
        "reason": None if available else reason,
    }


def roll_snowflake() -> int:
    """Награда за снежинку: случайно 5–10 лавров."""
    return random.randint(SNOWFLAKE_MIN, SNOWFLAKE_MAX)


# ---------- Общее ----------
async def _get_user(user_id: int) -> dict:
    doc = await get_users().find_one({"telegram_id": user_id})
    if doc is None:
        raise HTTPException(404, "Профиль не найден. Сначала пройдите регистрацию.")
    return doc


# ---------- Ежедневный бонус ----------
@router.get("/bonus/daily")
async def daily_status(tg: dict = Depends(get_current_user)):
    doc = await _get_user(tg["id"])
    now = datetime.now(timezone.utc)
    state = daily_state(doc.get("daily_streak"), doc.get("last_daily_day"), moscow_day(now))
    return {**state, "rewards": list(DAILY_REWARDS), "cycle": CYCLE,
            "reset_in": seconds_until_reset(now)}


@router.post("/bonus/daily/claim")
async def daily_claim(tg: dict = Depends(get_current_user)):
    now = datetime.now(timezone.utc)
    today = moscow_day(now)
    users = get_users()

    after, state = None, None
    for _ in range(3):
        doc = await _get_user(tg["id"])
        streak, last_day = doc.get("daily_streak"), doc.get("last_daily_day")
        state = daily_state(streak, last_day, today)
        if not state["can_claim"]:
            raise HTTPException(409, "Бонус за сегодня уже получен. Приходите завтра!")
        # Атомарно: запись обновится, только если серия и дата остались ровно такими, как мы прочитали.
        # Если параллельный запрос успел раньше, фильтр не совпадёт, и мы пересчитаем заново.
        after = await users.find_one_and_update(
            {"_id": doc["_id"], "daily_streak": streak, "last_daily_day": last_day},
            {"$inc": {"laurels": state["reward"]},
             "$set": {"daily_streak": state["day"], "last_daily_day": today}},
            return_document=ReturnDocument.AFTER,
        )
        if after is not None:
            break
    if after is None:
        raise HTTPException(409, "Баланс изменился во время запроса. Попробуйте ещё раз.")

    await log_transaction(tg["id"], "daily_bonus", state["reward"], 0,
                          {"day": state["day"], "date": today})
    # Шаг 24 (после записи): баланс и отметка бонуса — на другие устройства игрока
    await realtime.publish_balance(tg["id"], "daily_bonus", after["laurels"])
    realtime.publish_sync(tg["id"], ("profile",))
    return {
        "day": state["day"],
        "gained": {"laurels": state["reward"]},
        "laurels": after["laurels"],
        "rewards": list(DAILY_REWARDS),
        "cycle": CYCLE,
        "can_claim": False,
        "completed_days": state["day"],
        "reset_in": seconds_until_reset(now),
    }


# ---------- Золотая снежинка ----------
@router.get("/snowflake/status")
async def snowflake_status(tg: dict = Depends(get_current_user)):
    doc = await _get_user(tg["id"])
    now = datetime.now(timezone.utc)
    state = snowflake_state(doc.get("last_snowflake_at"), doc.get("snowflake_day"),
                            doc.get("snowflake_count"), now, moscow_day(now))
    return {**state, "max_per_day": SNOWFLAKE_PER_DAY,
            "cooldown_seconds": int(SNOWFLAKE_COOLDOWN.total_seconds())}


@router.post("/snowflake/catch")
async def snowflake_catch(tg: dict = Depends(get_current_user)):
    """Сервер сам решает, можно ли ловить: проверка кулдауна, суточного лимита и начисление
    выполняются ОДНИМ атомарным запросом."""
    now = datetime.now(timezone.utc)
    today = moscow_day(now)
    reward = roll_snowflake()
    users = get_users()

    after = await users.find_one_and_update(
        {
            "telegram_id": tg["id"],
            "$and": [
                # кулдаун: снежинок ещё не было или с последней прошло >= 3 часов
                {"$or": [
                    {"last_snowflake_at": {"$exists": False}},
                    {"last_snowflake_at": None},
                    {"last_snowflake_at": {"$lte": now - SNOWFLAKE_COOLDOWN}},
                ]},
                # суточный лимит: сегодня ещё не набрано 5 (счётчик другого дня не в счёт)
                {"$or": [
                    {"snowflake_day": {"$ne": today}},
                    {"snowflake_count": {"$lt": SNOWFLAKE_PER_DAY}},
                ]},
            ],
        },
        [  # конвейер обновления (MongoDB 4.2+), как в spin.py
            {"$set": {"snowflake_count": {"$cond": [
                {"$eq": ["$snowflake_day", today]},
                {"$add": [{"$ifNull": ["$snowflake_count", 0]}, 1]},
                1,  # новый день: счёт начинается с единицы
            ]}}},
            {"$set": {
                "snowflake_day": today,
                "last_snowflake_at": now,
                "laurels": {"$add": ["$laurels", reward]},
            }},
        ],
        return_document=ReturnDocument.AFTER,
    )

    if after is None:
        # Не поймали: выясняем причину, чтобы дать понятное сообщение
        doc = await _get_user(tg["id"])
        state = snowflake_state(doc.get("last_snowflake_at"), doc.get("snowflake_day"),
                                doc.get("snowflake_count"), now, today)
        if state["reason"] == "daily_limit":
            raise HTTPException(
                409, f"На сегодня все снежинки пойманы ({SNOWFLAKE_PER_DAY}). Новые появятся завтра.")
        if state["reason"] == "cooldown":
            raise HTTPException(409, "Снежинка ещё не появилась. Попробуйте позже.")
        raise HTTPException(409, "Не получилось поймать снежинку. Попробуйте ещё раз.")

    await log_transaction(tg["id"], "snowflake", reward, 0,
                          {"count_today": after["snowflake_count"], "date": today})
    state = snowflake_state(after["last_snowflake_at"], after["snowflake_day"],
                            after["snowflake_count"], now, today)
    await realtime.publish_balance(tg["id"], "snowflake", after["laurels"])   # шаг 24
    realtime.publish_sync(tg["id"], ("profile",))
    return {
        "gained": {"laurels": reward},
        "laurels": after["laurels"],
        "next_in": state["next_in"],
        "next_at": state["next_at"],
        "left_today": state["left_today"],
    }
