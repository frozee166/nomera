"""Настройки журнала событий (шаг 13Б): кто видит цены и условия сделок в истории.

Цена продажи на рынке, цены покупки/продажи машин и лавры с обеих сторон обмена показываются
по режиму PRICE_VISIBILITY. Комиссия рынка видна только участникам сделки при любом режиме,
кроме «никому»."""

PRICE_VISIBLE_ALL = "all"                    # всем
PRICE_VISIBLE_PARTICIPANTS = "participants"  # только участникам события
PRICE_VISIBLE_NONE = "none"                  # никому

PRICE_VISIBILITY_MODES = (PRICE_VISIBLE_ALL, PRICE_VISIBLE_PARTICIPANTS, PRICE_VISIBLE_NONE)

# Текущий режим. Меняется только здесь.
PRICE_VISIBILITY = PRICE_VISIBLE_ALL

# Валюта цен в событиях (в игре одна валюта — лавры)
CURRENCY = "laurels"

# Чтение истории: размер страницы и защита от частых запросов (в памяти процесса)
PAGE_DEFAULT = 20
PAGE_MAX = 50
RATE_LIMIT_PER_SECOND = 5
