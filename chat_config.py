"""Настройки общего чата (шаг 23).

Пауза между сообщениями и режим «только чтение» меняет админ без деплоя (admin_settings,
services/chat_settings.py); здесь — их значения по умолчанию и пределы."""

CHAT_ROOMS = ("global",)          # комнаты; по странам или VIP — позже
CHAT_DEFAULT_ROOM = "global"
CHAT_TTL_DAYS = 7                 # сообщения хранятся 7 дней (TTL по created_at)
CHAT_TEXT_MAX = 300
CHAT_MIN_LEVEL = 3                # писать можно с 3-го уровня (level_info(xp))
CHAT_MIN_ACCOUNT_HOURS = 24       # и не раньше чем через 24 ч после регистрации
CHAT_REPEAT_SECONDS = 120         # свой же текст нельзя повторить 2 минуты
CHAT_PAGE_DEFAULT = 50
CHAT_PAGE_MAX = 100

# Пауза между сообщениями (по умолчанию и пределы ввода админом), секунды
CHAT_SLOW_DEFAULT = 3
CHAT_SLOW_MIN = 0
CHAT_SLOW_MAX = 86_400
CHAT_SETTINGS_CACHE_SECONDS = 5   # короткий кеш настроек: изменение применяется за секунды

# Жалоба на сообщение: по столько соседних сообщений до и после в снимке
CHAT_REPORT_CONTEXT = 5
CHAT_ADMIN_PAGE = 50              # сообщения игрока в админке, страница

# /ws: живые сообщения пачками раз в CHAT_BATCH_WINDOW_SECONDS, не больше CHAT_BATCH_MAX в пачке
CHAT_BATCH_WINDOW_SECONDS = 0.25
CHAT_BATCH_MAX = 30
CHAT_BATCH_DELETED_MAX = 100


def topic(room: str) -> str:
    """Тема /ws комнаты: chat:<room>."""
    return f"chat:{room}"


CHAT_TOPICS = frozenset(topic(r) for r in CHAT_ROOMS)
