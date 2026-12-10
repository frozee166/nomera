"""Игровые числа шага 5А в одном месте: шансы, награды, лимиты.
Меняй значения здесь, в коде они не дублируются.
В части 2 сюда же добавятся блоки Апгрейдера, Топа игроков и «Типов и шансов»."""

# ============================ ОБЩЕЕ ============================
# Попыток выдать номер той же редкости при коллизии, потом редкость понижается на ступень
SAME_RARITY_RETRIES = 10

# ============================ СКЛАД ============================
INVENTORY_PIN_LIMIT = 10             # сколько номеров можно закрепить вверху склада (шаг 16)
GARAGE_PIN_LIMIT = 5                 # сколько машин можно закрепить вверху гаража и профиля (шаг 18А)
INVENTORY_RATE_LIMIT_PER_SECOND = 5  # закрепить/удалить: запросов в секунду на игрока

# ============================ ПРОФИЛЬ ИГРОКА (шаг 17) ============================
PROFILE_PLATES_PER_PAGE = 30          # номеров игрока за один запрос (по умолчанию)
PROFILE_PLATES_PER_PAGE_MAX = 50
PROFILE_RATE_LIMIT_PER_SECOND = 5     # список номеров игрока: запросов в секунду на игрока
LIKES_RATE_LIMIT_PER_SECOND = 5       # поставить/снять лайк: запросов в секунду на игрока

# ============================ МАСТЕРСКАЯ ============================
CRAFT_PLATES_COUNT = 20        # сколько номеров сжигается за один крафт
CRAFT_SUCCESS_CHANCE = 0.5     # шанс успеха (при неудаче все номера сгорают)
CRAFT_XP = 100                 # XP за каждый крафт, успешный или нет
CRAFT_VIP_DAYS = 30            # на сколько дней продлевается VIP

# Рецепты: "from" — редкость сжигаемых номеров, "to" — редкость результата
# (None = награда VIP). Порядок важен: так их увидит клиент.
CRAFT_RECIPES = {
    "rare_to_epic":        {"from": "rare",      "to": "epic"},
    "epic_to_legendary":   {"from": "epic",      "to": "legendary"},
    "legendary_to_mythic": {"from": "legendary", "to": "mythic"},
    "mythic_to_vip":       {"from": "mythic",    "to": None},
}

# Что клиент может прислать вместо кода региона, чтобы регион выбрался случайно
RANDOM_REGION_ALIASES = ("", "random", "случайный", "случайно")

WORKSHOP_RATE_LIMIT_PER_SECOND = 3   # запросов крафта в секунду на пользователя
WORKSHOP_TX_ATTEMPTS = 3             # повторов крафта при редкой гонке за ключ номера
CANDIDATES_PER_PAGE_DEFAULT = 30
CANDIDATES_PER_PAGE_MAX = 100

# ============================ АПГРЕЙДЕР ============================
# Очки номеров по редкости (ставка считается в очках)
UPGRADE_POINTS = {"common": 1, "rare": 4, "epic": 16, "legendary": 64, "mythic": 256}
UPGRADE_TARGETS = ("rare", "epic", "legendary", "mythic")   # какие редкости можно получить
UPGRADE_CHANCE_DIVISOR = 2     # шанс = очки / (очки_цели * 2)
UPGRADE_CHANCE_MIN = 0.05      # границы шанса
UPGRADE_CHANCE_MAX = 0.90
UPGRADE_MIN_PLATES = 2         # минимум номеров в ставке
UPGRADE_MAX_PLATES = 50        # максимум номеров в ставке
UPGRADE_RUNS_PER_HOUR = 30     # антифарм: запусков в час на пользователя
UPGRADER_RATE_LIMIT_PER_SECOND = 3          # запросов запуска в секунду на пользователя
UPGRADER_PREVIEW_RATE_LIMIT_PER_SECOND = 10  # запросов предпросмотра в секунду
UPGRADER_TX_ATTEMPTS = 3       # повторов запуска при редкой гонке за ключ номера

# ============================ ТОП ИГРОКОВ ============================
# Очки коллекции (не путать с очками Апгрейдера UPGRADE_POINTS)
SCORE_POINTS = {"common": 1, "rare": 5, "epic": 25, "legendary": 125, "mythic": 625}
TOP_LIMIT_DEFAULT = 200
TOP_LIMIT_MAX = 200
TOP_CACHE_SECONDS = 60
TOP_PLATES_LIMIT_DEFAULT = 50
TOP_PLATES_LIMIT_MAX = 100
TOP_SEARCH_MIN_LEN = 2
TOP_SEARCH_LIMIT = 10
TOP_RATE_LIMIT_PER_SECOND = 5   # запросов /me, /search, /featured в секунду на пользователя
