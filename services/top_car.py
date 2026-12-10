"""Машина в профиле игрока (шаг 13А): чистые правила без FastAPI и БД.

Машину для профиля игрок выбирает сам (users.profile_car_id и users.profile_car_view).
Нет поля profile_car_id: ничего не выбрано. Шаг 18Г: тогда в топе и карточке игрока
показывается машина из гаража — закреплённая (последняя закреплённая), иначе последняя
купленная (`top_car`, признак `car_auto`). Выбор игрока главнее; в базу ничего не пишется.
Защитная машина дуэлей (users.duel_car_id) с профилем не связана.
"""

VIEW_NAMES = ("front", "rear", "angle")
VIEW_LABELS = {"front": "Спереди", "rear": "Сзади", "angle": "Под углом"}
DEFAULT_VIEW = "front"


def car_views(car: dict) -> tuple[str, ...]:
    """Виды машины из каталога в порядке переключателя. У машины без views есть только front."""
    views = car.get("views") or {}
    names = tuple(name for name in VIEW_NAMES if name in views)
    return names or (DEFAULT_VIEW,)


def view_error(car: dict, view) -> str | None:
    """Текст ошибки, если вида нет у машины (или это не вид вообще); иначе None."""
    if view not in VIEW_NAMES:
        return "Неизвестный вид машины. Доступны: спереди, сзади, под углом."
    if view not in car_views(car):
        return f"У этой машины нет вида «{VIEW_LABELS[view]}»."
    return None


def profile_view(car: dict, view) -> str:
    """Вид для показа: сохранённый, если он есть у машины, иначе спереди."""
    return view if view in car_views(car) else DEFAULT_VIEW


def choose_profile_car(user: dict, garage_cars: list[dict], catalog: dict[int, dict]) -> dict | None:
    """garage-документ машины, выбранной для профиля, или None.

    None, если ничего не выбрано, машины уже нет в гараже или её модели нет в каталоге.
    catalog — словарь car_id -> запись каталога.
    """
    car_id = user.get("profile_car_id")
    if car_id is None or car_id not in catalog:
        return None
    return next((item for item in garage_cars if item.get("car_id") == car_id), None)


def _garage_order(item: dict):
    """Порядок гаража (как GET /api/garage): закреплённые первыми, новые сверху."""
    pinned = item.get("pinned_at")
    return (pinned is not None, pinned or 0, item.get("bought_at") or 0, str(item.get("_id") or ""))


def top_car(user: dict, garage_cars: list[dict], catalog: dict[int, dict]) -> tuple[dict | None, bool]:
    """Машина для топа и карточки игрока (шаг 18Г): (garage-документ или None, auto).

    Сначала выбор игрока (choose_profile_car), auto=False. Если его нет — машина из гаража:
    закреплённая, иначе последняя купленная (только модели из каталога), auto=True."""
    chosen = choose_profile_car(user, garage_cars, catalog)
    if chosen is not None:
        return chosen, False
    known = [item for item in garage_cars if item.get("car_id") in catalog]
    if not known:
        return None, False
    try:
        return max(known, key=_garage_order), True
    except TypeError:   # смешанные типы дат в старых записях: порядок гаража без сортировки
        return known[0], True
