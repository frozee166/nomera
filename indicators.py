"""Индикаторы раздела «Бонусы» для профиля: daily_streak, can_claim_daily, unclaimed_tasks.

Лежит отдельно от profile.py: tasks.py сам импортирует profile, поэтому profile.py
подключает этот модуль внутри функции (ленивый импорт), иначе получится цикл.
"""
from datetime import datetime, timezone

from db import get_daily_tasks
from routes import bonus, tasks
from timeutil import moscow_day


async def economy_flags(user_doc: dict, now: datetime | None = None) -> dict:
    """Поля для public_profile и /api/me. Один лёгкий запрос в daily_tasks."""
    now = now or datetime.now(timezone.utc)
    today = moscow_day(now)
    state = bonus.daily_state(user_doc.get("daily_streak"), user_doc.get("last_daily_day"), today)
    day_doc = await get_daily_tasks().find_one(
        {"user_id": user_doc["telegram_id"], "day": today}, {"progress": 1, "claimed": 1})
    return {
        "daily_streak": state["completed_days"],  # сколько дней серии засчитано (0, если серия оборвана)
        "can_claim_daily": state["can_claim"],
        "unclaimed_tasks": tasks.count_claimable(day_doc),
    }
