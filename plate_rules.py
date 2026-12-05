"""Единое правило «номер свободен» (шаг 6А). Модуль чистый: без базы и без FastAPI.

Номер свободен, только если он НЕ выставлен на рынок (listed != true) И НЕ стоит
на машине (installed_on пустой: поля нет или null). Только свободный номер можно
выставить на рынок, сжечь в крафте и апгрейдере или поставить на машину.

Два вида одной и той же проверки, и тесты следят, чтобы они не расходились:
  * free_plate_filter() — фильтр для запросов MongoDB (find, update, delete);
  * plate_is_free(doc)  — проверка уже загруженного документа в Python.

Снимая номер с машины, поле installed_on УДАЛЯЕМ ($unset), а не пишем null:
sparse-индекс по installed_on тогда хранит только номера, которые реально стоят на машинах.
Для проверки «поле нет» и «поле null» одно и то же.
"""

BUSY_LISTED = "listed"        # выставлен на рынок
BUSY_INSTALLED = "installed"  # стоит на машине


def free_plate_filter() -> dict:
    """Условие «номер свободен» для запросов MongoDB. {"installed_on": None} в Mongo
    совпадает и с отсутствующим полем (старые документы), и со значением null.
    Каждый раз возвращается новый словарь, чтобы его нельзя было испортить случайно."""
    return {"listed": {"$ne": True}, "installed_on": None}


def plate_is_free(plate: dict) -> bool:
    """Тот же смысл, что free_plate_filter(), но для документа в памяти."""
    return plate.get("listed") is not True and plate.get("installed_on") is None


def busy_reason(plate: dict) -> str | None:
    """Почему номер занят: BUSY_LISTED, BUSY_INSTALLED или None, если он свободен.
    Выставленный на рынок и стоящий на машине одновременно быть не может; если данные
    всё же расходятся, приоритет у рынка."""
    if plate.get("listed") is True:
        return BUSY_LISTED
    if plate.get("installed_on") is not None:
        return BUSY_INSTALLED
    return None
