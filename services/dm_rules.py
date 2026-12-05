"""Чистые правила личных сообщений для маршрутов и unit-тестов."""
from datetime import datetime, timedelta, timezone

import dm_config as dc
from timeutil import _aware


class DMError(ValueError):
    """Ошибка валидации/лимита личных сообщений."""


def thread_pair(user_a: int, user_b: int) -> tuple[int, int]:
    if isinstance(user_a, bool) or isinstance(user_b, bool) or user_a <= 0 or user_b <= 0:
        raise DMError("Некорректный игрок.")
    if user_a == user_b:
        raise DMError("Нельзя написать самому себе.")
    return (user_a, user_b) if user_a < user_b else (user_b, user_a)


def validate_message(text: str) -> str:
    from services.moderation import check_text, clean_text
    value = clean_text(text)
    ok, reason = check_text(value)
    if not ok:
        raise DMError(reason or "Некорректное сообщение.")
    return value


def check_unanswered(unanswered: int) -> None:
    if unanswered >= dc.DM_MAX_UNANSWERED:
        raise DMError("Дождитесь ответа собеседника, прежде чем отправлять новые сообщения.")


def check_daily_threads(created_today: int) -> None:
    if created_today >= dc.DM_NEW_THREADS_PER_DAY:
        raise DMError("Достигнут дневной лимит новых диалогов.")


def check_rate(count_in_minute: int) -> None:
    if count_in_minute >= dc.DM_RATE_PER_MIN:
        raise DMError("Слишком много сообщений. Подождите минуту.")


def mute_error(until: datetime, now: datetime | None = None) -> str | None:
    now = _aware(now or datetime.now(timezone.utc))
    until = _aware(until)
    if until <= now:
        return None
    return f"Вы ограничены до {until.astimezone(timezone.utc).strftime('%d.%m.%Y %H:%M UTC')}"


def mute_until(now: datetime, hours: int) -> datetime:
    if isinstance(hours, bool) or not isinstance(hours, int) or not dc.MUTE_MIN_HOURS <= hours <= dc.MUTE_MAX_HOURS:
        raise DMError(f"Срок мута должен быть от {dc.MUTE_MIN_HOURS} до {dc.MUTE_MAX_HOURS} часов.")
    return _aware(now) + timedelta(hours=hours)
