"""Время по Москве: «игровой день» для заданий, бонуса и снежинок.

Все функции чистые (принимают now явно), поэтому легко тестируются.
"""
import math
from datetime import date, datetime, time, timedelta, timezone

try:
    from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
    try:
        MSK = ZoneInfo("Europe/Moscow")
    except ZoneInfoNotFoundError:
        # На урезанных образах нет базы часовых поясов (лечится пакетом tzdata).
        # Москва с 2014 года живёт без перевода часов: фиксированный UTC+3.
        MSK = timezone(timedelta(hours=3), "MSK")
except ImportError:  # pragma: no cover
    MSK = timezone(timedelta(hours=3), "MSK")


def _aware(now: datetime) -> datetime:
    """Naive-время считаем UTC."""
    return now if now.tzinfo is not None else now.replace(tzinfo=timezone.utc)


def moscow_day(now: datetime) -> str:
    """Игровой день: строка YYYY-MM-DD по Москве."""
    return _aware(now).astimezone(MSK).strftime("%Y-%m-%d")


def prev_day(day: str) -> str:
    """Предыдущий день для строки YYYY-MM-DD."""
    return (date.fromisoformat(day) - timedelta(days=1)).isoformat()


def next_reset(now: datetime) -> datetime:
    """Ближайшая полночь по Москве (в UTC)."""
    local = _aware(now).astimezone(MSK)
    tomorrow = local.date() + timedelta(days=1)
    return datetime.combine(tomorrow, time.min, tzinfo=MSK).astimezone(timezone.utc)


def seconds_until_reset(now: datetime) -> int:
    """Секунд до 00:00 по Москве (всегда от 1 до 86400)."""
    left = (next_reset(now) - _aware(now)).total_seconds()
    return max(1, math.ceil(left))
