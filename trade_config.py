"""Константы обменов номерами между игроками (шаг 8А). Все числа обменов лежат ТОЛЬКО здесь."""

# --- Срок и лимиты ---
TRADE_TTL_HOURS = 48               # сколько живёт предложение, часов
TRADE_MAX_PLATES = 10              # номеров с одной стороны
TRADE_MAX_LAURELS = 1_000_000      # лавров с одной стороны (0..N)
TRADE_MAX_ACTIVE_OUT = 20          # активных исходящих предложений одновременно
TRADE_DAILY_LIMIT = 50             # создано предложений за сутки (день как в duels: timeutil.moscow_day)
TRADE_RATE_LIMIT_PER_SECOND = 5    # запросов в секунду на игрока (все эндпоинты обменов)

# --- Постраничный вывод ---
TRADE_PER_PAGE_DEFAULT = 20
TRADE_PER_PAGE_MAX = 50
TRADE_PLATES_PER_PAGE_DEFAULT = 20
TRADE_PLATES_PER_PAGE_MAX = 50

# --- Статусы и журнал ---
STATUS_PENDING = "pending"
STATUSES = ("pending", "accepted", "declined", "cancelled", "expired", "failed")
TX_TYPE_LAURELS = "trade_laurels"  # тип записи в transactions
PLATE_SOURCE = "trade"             # plates.source у нового владельца

# Сколько номеров перечислять в сообщении боту (остальные «и ещё N»)
NOTICE_MAX_PLATES = 3
