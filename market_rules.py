"""Чистые правила рынка: комиссия, лимиты, проверка цены.

Здесь нет обращений к БД и зависимостей от FastAPI, поэтому модуль легко тестируется
(tests/test_market_rules.py). Все настройки рынка собраны в константах ниже.
"""

# ---------- Настройки (меняйте только здесь) ----------
FEE_PERCENT = 5                  # комиссия рынка с цены продавца, %
MIN_FEE = 1                      # минимальная комиссия, лавров
MIN_PRICE = 1                    # минимальная цена, лавров
MAX_PRICE = 100_000              # максимальная цена, лавров
MAX_ACTIVE_LISTINGS = 20         # лимит активных объявлений
MAX_ACTIVE_LISTINGS_VIP = 50     # лимит для VIP
MAX_FAVORITES = 200              # сколько номеров можно держать в избранном
RATE_LIMIT_PER_SECOND = 5        # запросов в секунду на пользователя (list/buy/cancel)
PER_PAGE_DEFAULT = 20
PER_PAGE_MAX = 50
MY_HISTORY_LIMIT = 50            # сколько последних продаж/покупок отдаём в /market/my

PRICE_ERROR = f"Цена должна быть целым числом от {MIN_PRICE} до {MAX_PRICE} лавров."


def parse_price(value) -> int:
    """Проверяет цену из запроса и возвращает целое число.
    Принимает int и float без дробной части (10.0 -> 10). Строки, bool, None, NaN отклоняет.
    При ошибке бросает ValueError с понятным текстом."""
    if isinstance(value, bool):  # bool в Python — подкласс int, но True как цена бессмысленно
        raise ValueError(PRICE_ERROR)
    if isinstance(value, float):
        if not value.is_integer():  # отсекает 10.5, NaN и бесконечности
            raise ValueError(PRICE_ERROR)
        value = int(value)
    if not isinstance(value, int):
        raise ValueError(PRICE_ERROR)
    if not (MIN_PRICE <= value <= MAX_PRICE):
        raise ValueError(PRICE_ERROR)
    return value


def calc_fee(price: int) -> int:
    """Комиссия рынка: FEE_PERCENT % от цены, округление вниз, но не меньше MIN_FEE.
    Целочисленная арифметика, без float. Комиссия сгорает (никому не начисляется)."""
    return max(MIN_FEE, price * FEE_PERCENT // 100)


def seller_payout(price: int) -> int:
    """Сколько лавров получит продавец. При цене 1 это 0 (комиссия минимум 1 лавр)."""
    return price - calc_fee(price)


def listing_limit(is_vip) -> int:
    """Максимум одновременно активных объявлений."""
    return MAX_ACTIVE_LISTINGS_VIP if is_vip else MAX_ACTIVE_LISTINGS
