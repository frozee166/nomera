"""Чистый выбор машины игрока для публичной карточки рейтинга."""

from services.duel_rules import choose_defense_car


def choose_display_car(duel_car_id: int | None, garage_cars: list[dict], catalog: dict[int, dict]) -> dict | None:
    """Выбирает garage-документ: duel_car_id при владении, иначе самый мощный.

    В catalog передаётся словарь car_id -> запись каталога. Отсутствующие модели
    пропускаются, чтобы устаревшая запись гаража не ломала выдачу рейтинга.
    """
    owned = []
    for item in garage_cars:
        car_id = item.get("car_id")
        car = catalog.get(car_id)
        if not car:
            continue
        specs = car.get("specs") or {}
        power_hp, tier = specs.get("power_hp"), car.get("tier")
        if power_hp is None or tier is None:
            continue
        owned.append({"car_id": car_id, "power_hp": power_hp, "tier": tier})

    chosen_id = choose_defense_car(duel_car_id, owned)
    if chosen_id is None:
        return None
    return next((item for item in garage_cars if item.get("car_id") == chosen_id), None)
