"""Шаг 13А: машина профиля. Чистые правила services/top_car.py."""
from services import top_car

CAR_ALL = {"car_id": 1, "views": {"front": {}, "rear": {}, "angle": {}}}
CAR_FRONT_REAR = {"car_id": 2, "views": {"front": {}, "rear": {}}}
CAR_OLD = {"car_id": 3}   # без views: только спереди


def test_car_views_order_and_fallback():
    assert top_car.car_views(CAR_ALL) == ("front", "rear", "angle")
    assert top_car.car_views(CAR_FRONT_REAR) == ("front", "rear")
    assert top_car.car_views(CAR_OLD) == ("front",)


def test_view_error_for_missing_and_unknown_view():
    assert top_car.view_error(CAR_ALL, "angle") is None
    assert top_car.view_error(CAR_FRONT_REAR, "angle") == "У этой машины нет вида «Под углом»."
    assert top_car.view_error(CAR_OLD, "rear") == "У этой машины нет вида «Сзади»."
    assert "Неизвестный вид" in top_car.view_error(CAR_ALL, "top")


def test_profile_view_falls_back_to_front():
    assert top_car.profile_view(CAR_ALL, "rear") == "rear"
    assert top_car.profile_view(CAR_FRONT_REAR, "angle") == "front"
    assert top_car.profile_view(CAR_ALL, None) == "front"


def test_choose_profile_car_uses_only_explicit_choice():
    garage = [{"car_id": 1, "plate_id": "p1"}, {"car_id": 2, "plate_id": None}]
    catalog = {1: CAR_ALL, 2: CAR_FRONT_REAR}
    assert top_car.choose_profile_car({"profile_car_id": 2}, garage, catalog) == garage[1]
    # Нет поля: ничего не выбрано, даже если машины есть (защитная машина дуэлей не учитывается)
    assert top_car.choose_profile_car({"duel_car_id": 1}, garage, catalog) is None
    assert top_car.choose_profile_car({"profile_car_id": None}, garage, catalog) is None


def test_choose_profile_car_ignores_sold_or_unknown_car():
    garage = [{"car_id": 1}]
    assert top_car.choose_profile_car({"profile_car_id": 2}, garage, {1: CAR_ALL, 2: CAR_FRONT_REAR}) is None
    assert top_car.choose_profile_car({"profile_car_id": 1}, garage, {}) is None
    assert top_car.choose_profile_car({"profile_car_id": 1}, [], {1: CAR_ALL}) is None


def test_top_car_falls_back_to_pinned_then_last_bought():
    # Шаг 18Г: без выбора — закреплённая (последняя закреплённая), иначе последняя купленная
    from datetime import datetime, timezone
    d = lambda day: datetime(2026, 12, day, tzinfo=timezone.utc)
    catalog = {1: CAR_ALL, 2: CAR_FRONT_REAR, 3: CAR_OLD}
    garage = [{"_id": "a", "car_id": 1, "bought_at": d(1)},
              {"_id": "b", "car_id": 2, "bought_at": d(5)},
              {"_id": "c", "car_id": 3, "bought_at": d(3)}]
    assert top_car.top_car({}, garage, catalog) == (garage[1], True)          # последняя купленная
    garage[2]["pinned_at"] = d(4)
    assert top_car.top_car({}, garage, catalog) == (garage[2], True)          # закреплённая важнее
    garage[0]["pinned_at"] = d(6)
    assert top_car.top_car({}, garage, catalog) == (garage[0], True)          # последняя закреплённая
    assert top_car.top_car({"profile_car_id": 2}, garage, catalog) == (garage[1], False)   # выбор главнее
    assert top_car.top_car({}, [{"car_id": 99}], catalog) == (None, False)    # модели нет в каталоге
    assert top_car.top_car({}, [], catalog) == (None, False)
