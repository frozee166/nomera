"""Чистые правила личных сообщений для маршрутов и unit-тестов."""
import re
from datetime import datetime, timedelta, timezone

from bson import ObjectId

import dm_config as dc
from timeutil import _aware

# Машинные коды ошибок (шаг 21): код -> HTTP-статус. Текст для игрока — в самой ошибке.
CODES = {
    "dm_self": 400, "dm_player": 400, "player_not_found": 404, "profile_not_found": 404,
    "dm_text_invalid": 400, "dm_text_length": 400, "dm_repeat": 400, "dm_links": 400, "dm_stop_word": 400,
    "dm_cursor": 400, "dm_client_id": 400, "dm_thread_not_found": 404,
    "dm_blocked": 403, "dm_muted": 403,
    "dm_rate": 429, "dm_unanswered": 429, "dm_new_threads_limit": 429,
}
ERR_BLOCKED = "Нельзя написать этому игроку."
ERR_UNANSWERED = "Дождитесь ответа собеседника, прежде чем отправлять новые сообщения."
ERR_RATE = "Слишком много сообщений. Подождите минуту."
ERR_NEW_THREADS = "Достигнут дневной лимит новых диалогов."
_CLIENT_ID_RE = re.compile(r"^[A-Za-z0-9_-]{8,64}$")


class DMError(ValueError):
    """Ошибка валидации/лимита личных сообщений; code — машинный код из CODES."""

    def __init__(self, message: str, code: str = "dm_text_invalid", extra: dict | None = None):
        super().__init__(message)
        self.code = code
        self.extra = extra or {}

    @property
    def status(self) -> int:
        return CODES.get(self.code, 400)


def thread_pair(user_a: int, user_b: int) -> tuple[int, int]:
    if isinstance(user_a, bool) or isinstance(user_b, bool) or user_a <= 0 or user_b <= 0:
        raise DMError("Некорректный игрок.", "dm_player")
    if user_a == user_b:
        raise DMError("Нельзя написать самому себе.", "dm_self")
    return (user_a, user_b) if user_a < user_b else (user_b, user_a)


def validate_message(text: str) -> str:
    from services.moderation import clean_text, text_problem
    value = clean_text(text)
    problem = text_problem(value)
    if problem is not None:
        raise DMError(problem[1], problem[0])
    return value


def validate_client_id(value) -> str | None:
    """client_id отправки (uuid клиента) для защиты от дублей при повторе; None — без него."""
    if value is None:
        return None
    if not isinstance(value, str) or not _CLIENT_ID_RE.match(value):
        raise DMError("Некорректный идентификатор сообщения.", "dm_client_id")
    return value


def check_unanswered(unanswered: int) -> None:
    if unanswered >= dc.DM_MAX_UNANSWERED:
        raise DMError(ERR_UNANSWERED, "dm_unanswered")


def unanswered_of(thread: dict | None, uid: int) -> int:
    """Сколько моих сообщений подряд без ответа собеседника."""
    if not thread or thread.get("unanswered_from") != uid:
        return 0
    return int(thread.get("unanswered_count", 0) or 0)


def check_daily_threads(created_today: int) -> None:
    if created_today >= dc.DM_NEW_THREADS_PER_DAY:
        raise DMError(ERR_NEW_THREADS, "dm_new_threads_limit")


def check_rate(count_in_minute: int) -> None:
    if count_in_minute >= dc.DM_RATE_PER_MIN:
        raise DMError(ERR_RATE, "dm_rate")


def muted_error(until: datetime | None, now: datetime) -> DMError | None:
    """Ошибка dm_muted с полем until (ISO) или None, если мута нет."""
    text = mute_error(until, now) if until else None
    if text is None:
        return None
    return DMError(text, "dm_muted", {"until": _aware(until).isoformat()})


# ---------- Курсор ленты: created_at + _id (переживает удаление сообщения по TTL) ----------
def encode_cursor(created_at: datetime, oid) -> str:
    ms = int(_aware(created_at).timestamp() * 1000)
    return f"{ms}_{oid}"


def decode_cursor(value) -> tuple[datetime, ObjectId]:
    try:
        ms, _, oid = str(value).partition("_")
        if not ms.isdigit() or not ObjectId.is_valid(oid):
            raise ValueError
        return datetime.fromtimestamp(int(ms) / 1000, tz=timezone.utc), ObjectId(oid)
    except (ValueError, OverflowError, OSError):
        raise DMError("Некорректный курсор сообщений.", "dm_cursor")


def before_filter(cursor: str) -> dict:
    """Сообщения строго старше курсора (порядок created_at ↓, _id ↓)."""
    at, oid = decode_cursor(cursor)
    return {"$or": [{"created_at": {"$lt": at}}, {"created_at": at, "_id": {"$lt": oid}}]}


def after_filter(cursor: str) -> dict:
    """Сообщения строго новее курсора — догрузка после переподключения."""
    at, oid = decode_cursor(cursor)
    return {"$or": [{"created_at": {"$gt": at}}, {"created_at": at, "_id": {"$gt": oid}}]}


# ---------- Список диалогов и состояние диалога ----------
def preview_expired(last_at: datetime | None, now: datetime) -> bool:
    """Последнее сообщение старше срока хранения: показываем «Сообщения удалены»."""
    return bool(last_at) and _aware(last_at) <= _aware(now) - timedelta(days=dc.DM_TTL_DAYS)


def dialog_state(uid: int, thread: dict | None, blocked_by_me: bool, blocked_by_them: bool,
                 muted_until: datetime | None, now: datetime) -> dict:
    """Что клиент показывает вместо поля ввода. reason — код первой причины, почему нельзя писать.
    Порядок: я заблокировал > меня заблокировали > мут > нет ответа."""
    unanswered = unanswered_of(thread, uid)
    muted = muted_error(muted_until, now)
    reason = ("blocked_by_me" if blocked_by_me else "dm_blocked" if blocked_by_them
              else "dm_muted" if muted else "dm_unanswered" if unanswered >= dc.DM_MAX_UNANSWERED else None)
    return {
        "can_send": reason is None, "reason": reason,
        "blocked_by_me": bool(blocked_by_me), "blocked_by_them": bool(blocked_by_them),
        "muted_until": muted.extra["until"] if muted else None,
        "unanswered_left": max(0, dc.DM_MAX_UNANSWERED - unanswered),
        "text_max": dc.DM_TEXT_MAX, "ttl_days": dc.DM_TTL_DAYS,
    }


def should_notify(enabled: bool, online: bool, last_at: datetime | None, now: datetime) -> bool:
    """Уведомление бота: включено, у получателя нет живого /ws и прошло DM_NOTIFY_INTERVAL_SECONDS
    с прошлого уведомления этому получателю (по всем диалогам)."""
    if not enabled or online:
        return False
    return last_at is None or _aware(last_at) <= _aware(now) - timedelta(seconds=dc.DM_NOTIFY_INTERVAL_SECONDS)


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
