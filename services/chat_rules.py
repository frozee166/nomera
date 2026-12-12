"""Чистые правила общего чата (шаг 23) для маршрутов и unit-тестов, без MongoDB.

Кто может писать (по порядку причин): «только чтение» (кроме админов) > мут (полный
users.muted_until или только чата users.chat_muted_until — берётся более поздний) > уровень
ниже CHAT_MIN_LEVEL > аккаунт моложе CHAT_MIN_ACCOUNT_HOURS. Темп: свой же текст нельзя повторить
CHAT_REPEAT_SECONDS, между сообщениями — пауза из настроек админа (slow_seconds).
Текст проверяет общая services.moderation (коды chat_*), курсор — services.msg_cursor."""
import math
import re
from datetime import datetime, timedelta

import chat_config as cc
from services import msg_cursor
from services.dm_rules import mute_error
from timeutil import _aware

# Машинные коды ошибок: код -> HTTP-статус. Текст для игрока — в самой ошибке.
CODES = {
    "chat_room": 400, "chat_cursor": 400, "chat_client_id": 400,
    "chat_text_invalid": 400, "chat_text_length": 400, "chat_repeat": 400,
    "chat_links": 400, "chat_stop_word": 400,
    "profile_not_found": 404, "chat_message_not_found": 404,
    "chat_read_only": 403, "chat_muted": 403, "chat_level": 403, "chat_new_account": 403,
    "chat_slow": 429, "chat_duplicate": 429,
    "chat_slow_value": 400, "chat_mute_hours": 400,   # ввод админа
}
# Причины, по которым нельзя писать (state.reason), в порядке проверки
WRITE_REASONS = ("chat_read_only", "chat_muted", "chat_level", "chat_new_account")
ERR_READ_ONLY = "Чат временно только для чтения."
ERR_PROFILE = "Профиль не найден. Сначала пройдите регистрацию."
_CLIENT_ID_RE = re.compile(r"^[A-Za-z0-9_-]{8,64}$")
_SPACES_RE = re.compile(r"\s+")


class ChatError(ValueError):
    """Ошибка чата; code — машинный код из CODES, extra — доп. поля ответа (until, retry_after…)."""

    def __init__(self, message: str, code: str = "chat_text_invalid", extra: dict | None = None):
        super().__init__(message)
        self.code = code
        self.extra = extra or {}

    @property
    def status(self) -> int:
        return CODES.get(self.code, 400)


# ---------- Ввод ----------
def validate_room(room) -> str:
    if room not in cc.CHAT_ROOMS:
        raise ChatError("Такой комнаты нет.", "chat_room")
    return room


def validate_text(text) -> str:
    from services.moderation import clean_text, text_problem
    value = clean_text(text)
    problem = text_problem(value, cc.CHAT_TEXT_MAX, "chat")
    if problem is not None:
        raise ChatError(problem[1], problem[0])
    return value


def validate_client_id(value) -> str | None:
    """client_id отправки (uuid клиента) против дублей при повторе; None — без него."""
    if value is None:
        return None
    if not isinstance(value, str) or not _CLIENT_ID_RE.match(value):
        raise ChatError("Некорректный идентификатор сообщения.", "chat_client_id")
    return value


def decode_cursor(value):
    try:
        return msg_cursor.decode(value)
    except ValueError:
        raise ChatError("Некорректный курсор сообщений.", "chat_cursor")


def before_filter(cursor: str) -> dict:
    return msg_cursor.before(*decode_cursor(cursor))


def after_filter(cursor: str) -> dict:
    return msg_cursor.after(*decode_cursor(cursor))


def repeat_key(text: str) -> str:
    """Текст для сравнения «тот же текст»: без регистра и лишних пробелов."""
    return _SPACES_RE.sub(" ", text).strip().casefold()


# ---------- Кто может писать ----------
def level_of(user: dict) -> int:
    from routes.profile import level_info   # лениво: routes.profile тянет много модулей
    return level_info(max(0, int(user.get("xp", 0) or 0)))["level"]


def mute_of(user: dict, now: datetime) -> datetime | None:
    """Действующий мут чата: более поздний из полного (muted_until) и чатового (chat_muted_until)."""
    active = [_aware(v) for v in (user.get("muted_until"), user.get("chat_muted_until"))
              if isinstance(v, datetime) and _aware(v) > _aware(now)]
    return max(active) if active else None


def new_account_until(user: dict, now: datetime) -> datetime | None:
    """С какого момента новичку можно писать; None — уже можно (или дата регистрации неизвестна)."""
    created = user.get("created_at")
    if not isinstance(created, datetime):
        return None
    until = _aware(created) + timedelta(hours=cc.CHAT_MIN_ACCOUNT_HOURS)
    return until if until > _aware(now) else None


def write_problem(user: dict, now: datetime, settings: dict, is_admin: bool) -> ChatError | None:
    """Почему игрок не может писать сейчас (без учёта текста и темпа) или None."""
    if settings.get("read_only") and not is_admin:
        return ChatError(ERR_READ_ONLY, "chat_read_only")
    muted = mute_of(user, now)
    if muted is not None:
        return ChatError(mute_error(muted, now), "chat_muted", {"until": muted.isoformat()})
    level = level_of(user)
    if level < cc.CHAT_MIN_LEVEL:
        return ChatError(f"Писать можно с {cc.CHAT_MIN_LEVEL} уровня · у вас {level}", "chat_level",
                         {"level": level, "need_level": cc.CHAT_MIN_LEVEL})
    until = new_account_until(user, now)
    if until is not None:
        hours = max(1, math.ceil((until - _aware(now)).total_seconds() / 3600))
        return ChatError(f"Писать можно через {hours} ч после регистрации", "chat_new_account",
                         {"until": until.isoformat(), "hours_left": hours})
    return None


def pace_problem(user: dict, now: datetime, settings: dict, text: str) -> ChatError | None:
    """Повтор своего же текста за CHAT_REPEAT_SECONDS или пауза slow_seconds с прошлого сообщения."""
    last_at = user.get("chat_last_at")
    if not isinstance(last_at, datetime):
        return None
    passed = (_aware(now) - _aware(last_at)).total_seconds()
    if user.get("chat_last_text") == repeat_key(text) and passed < cc.CHAT_REPEAT_SECONDS:
        wait = max(1, math.ceil(cc.CHAT_REPEAT_SECONDS - passed))
        return ChatError("Вы уже отправили это сообщение.", "chat_duplicate", {"retry_after": wait})
    slow = int(settings.get("slow_seconds", cc.CHAT_SLOW_DEFAULT) or 0)
    if passed < slow:
        wait = max(1, math.ceil(slow - passed))
        return ChatError(f"Слишком часто. Подождите {wait} с.", "chat_slow", {"retry_after": wait})
    return None


def chat_state(user: dict, now: datetime, settings: dict, is_admin: bool) -> dict:
    """Что клиент показывает вместо поля ввода: reason — код первой причины (WRITE_REASONS) или None."""
    problem = write_problem(user, now, settings, is_admin)
    muted = mute_of(user, now)
    until = new_account_until(user, now)
    return {
        "can_send": problem is None, "reason": problem.code if problem else None,
        "message": str(problem) if problem else None,
        "read_only": bool(settings.get("read_only")),
        "muted_until": muted.isoformat() if muted else None,
        "level": level_of(user), "need_level": cc.CHAT_MIN_LEVEL,
        "new_account_until": until.isoformat() if until else None,
        "slow_seconds": int(settings.get("slow_seconds", cc.CHAT_SLOW_DEFAULT) or 0),
        "text_max": cc.CHAT_TEXT_MAX, "ttl_days": cc.CHAT_TTL_DAYS, "is_admin": bool(is_admin),
    }


# ---------- Настройки админа ----------
def validate_slow(value) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not cc.CHAT_SLOW_MIN <= value <= cc.CHAT_SLOW_MAX:
        raise ChatError(f"Пауза — целое число секунд от {cc.CHAT_SLOW_MIN} до {cc.CHAT_SLOW_MAX}.", "chat_slow_value")
    return value


def normalize_settings(doc: dict | None) -> dict:
    """Настройки чата из admin_settings с безопасными значениями по умолчанию."""
    doc = doc or {}
    slow = doc.get("slow_seconds")
    if isinstance(slow, bool) or not isinstance(slow, int) or not cc.CHAT_SLOW_MIN <= slow <= cc.CHAT_SLOW_MAX:
        slow = cc.CHAT_SLOW_DEFAULT
    return {"read_only": doc.get("read_only") is True, "slow_seconds": slow}
