from services.top_car import choose_display_car


def test_choose_display_car_prefers_owned_duel_car():
    garage = [{"car_id": 1, "plate_id": "slow"}, {"car_id": 2, "plate_id": "duel"}]
    catalog = {
        1: {"tier": 2, "specs": {"power_hp": 100}},
        2: {"tier": 1, "specs": {"power_hp": 80}},
    }

    assert choose_display_car(2, garage, catalog) == garage[1]


def test_choose_display_car_falls_back_to_maximum_power():
    garage = [{"car_id": 1}, {"car_id": 2}]
    catalog = {
        1: {"tier": 5, "specs": {"power_hp": 120}},
        2: {"tier": 2, "specs": {"power_hp": 200}},
    }

    assert choose_display_car(99, garage, catalog) == garage[1]


def test_choose_display_car_returns_none_for_empty_garage():
    assert choose_display_car(None, [], {}) is None
