"""Константы машин (шаг 6А). ВСЕ числа магазина машин лежат здесь, больше нигде.

Если захочешь, этот блок можно перенести в game_config.py: остальной код обращается
к константам только через модуль car_config (cc.CAR_TIER_PRICES и т.д.).
"""
import math

# ---------- Экономика ----------
# Цена машины по уровню (tier из каталога), в лаврах.
# Ориентиры: платная прокрутка = 1 лавр, стартовый баланс = 50 лавров.
CAR_TIER_PRICES: dict[int, int] = {
    1: 300,      # ВАЗы, Lada
    2: 1_000,    # E34, E60, Camry, Silvia, C200
    3: 3_000,    # Skyline, Supra, RS2, S600, A8, E38 и др.
    4: 10_000,   # Mustang GT, M3, M5 Touring, C63, G-Class
    5: 30_000,   # M5 F90, RS6
}

# Доля, которую магазин возвращает при продаже машины обратно (от цены, заплаченной игроком).
CAR_SELL_RATE = 0.5

# ---------- Каталог и списки ----------
CARS_PER_PAGE_DEFAULT = 12
CARS_PER_PAGE_MAX = 30
CAR_SORTS = ("price", "power", "name")   # price: дешёвые первыми; power: мощные первыми; name: А-Я
CAR_SEARCH_MAX_LEN = 32

PLATE_CANDIDATES_PER_PAGE_DEFAULT = 24
PLATE_CANDIDATES_PER_PAGE_MAX = 60

# ---------- Защита от частых запросов ----------
CARS_RATE_LIMIT_PER_SECOND = 5


def tier_price(tier: int) -> int:
    """Цена машины уровня tier. KeyError, если такого уровня нет в CAR_TIER_PRICES."""
    return CAR_TIER_PRICES[tier]


def sell_payout(price_paid: int) -> int:
    """Сколько лавров вернёт магазин за машину: price_paid * CAR_SELL_RATE, округление вниз.
    Поправка 1e-9 защищает от ошибок float (например 0.35 * 300)."""
    return math.floor(price_paid * CAR_SELL_RATE + 1e-9)
