"""Публичные player IDs в ответах top и market."""
import ast
from datetime import datetime
import json
from pathlib import Path
from types import SimpleNamespace

import car_config
import cars_data


ROOT = Path(__file__).resolve().parents[1]


def _load_functions(relative_path, names, namespace):
    path = ROOT / relative_path
    tree = ast.parse(path.read_text(encoding="utf-8"))
    funcs = [node for node in tree.body
             if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
             and node.name in names]
    assert {node.name for node in funcs} == set(names)
    exec(compile(ast.Module(body=funcs, type_ignores=[]), str(path), "exec"), namespace)
    return namespace


def test_top_public_card_returns_numeric_player_id_without_private_tid():
    ns = _load_functions("routes/top.py", {"_out"}, {})

    card = ns["_out"]({"_tid": 123456, "nickname": "Driver", "score": 10}, 9)

    assert card["id"] == 123456
    assert isinstance(card["id"], int)
    assert card["is_me"] is False
    assert "_tid" not in card
    assert card["nickname"] == "Driver"


def test_top_car_keeps_catalog_geometry_and_installed_plate_separate():
    ns = _load_functions("routes/top.py", {"_public_car_with_plate"}, {
        "cars_data": SimpleNamespace(public_car=lambda car, owned=None: {**car, "owned": owned}),
        "iss": SimpleNamespace(public_plate=lambda plate: {
            key: plate[key] for key in ("display", "country", "rarity")
        }),
    })
    geometry = {"cx": 0.5, "cy": 0.7, "slot_w": 0.25, "slot_h": 0.08, "plate_w": 0.22, "mode": "standard"}
    installed = {"display": "A777AA77", "country": "RU", "rarity": "epic", "owner_id": 7}
    catalog_car = {"car_id": 4, "title": "Demo", "plate": geometry}

    car, car_plate = ns["_public_car_with_plate"](catalog_car, installed)

    assert car["plate"] == geometry
    assert car["owned"] is True
    assert car_plate == {"display": "A777AA77", "country": "RU", "rarity": "epic"}
    assert car["plate"] != car_plate


def test_top_car_without_model_has_no_installed_plate():
    ns = _load_functions("routes/top.py", {"_public_car_with_plate"}, {})

    assert ns["_public_car_with_plate"](None, {"display": "A777AA77"}) == (None, None)


def test_preview_top_player_uses_garage_car_and_sibling_public_plate():
    ns = _load_functions("tools/preview/server.py",
                         {"_sample_display", "plates", "public_plate", "public_featured", "car_public", "players"}, {
        "CATALOG": json.loads((ROOT / "data" / "cars_catalog.json").read_text(encoding="utf-8"))["cars"],
        "CAR_TIER_PRICES": car_config.CAR_TIER_PRICES,
        "public_views": cars_data.public_views,
        "PLAYER_ID": 1_000_000_001,
        "NAMES": ["Demo_Racer", "GoldDriver", "PlateHunter", "NightRoad", "AutoFan", "RoadStar"],
        "RARITIES": ["common", "rare", "epic", "legendary", "mythic"],
        "COUNTRIES": ["RU", "KZ", "BY", "UA", "GE"],
    })

    player = ns["players"](2)[1]
    installed = ns["plates"](80)[1]

    assert player["car"]["plate"] == ns["CATALOG"][1]["plate"]
    assert player["car_plate"] == ns["public_plate"](installed)
    assert set(player["car_plate"]) == {"id", "display", "country", "rarity", "region"}
    assert player["featured"] == ns["public_featured"](installed)


def test_market_public_listing_returns_numeric_seller_id():
    ns = _load_functions("routes/market.py", {"public_listing"},
                         {"_iso": lambda dt: dt.isoformat()})

    listing = ns["public_listing"]({
        "_id": "listing-1", "seller_id": 123456, "display": "A777AA77",
        "country": "RU", "key": "A777AA77", "rarity": "epic", "price": 50,
        "seller_nickname": "Driver", "created_at": datetime(2026, 1, 1),
    }, 9, set())

    assert listing["seller_id"] == 123456
    assert isinstance(listing["seller_id"], int)
    assert listing["id"] == "listing-1"  # сохраняем прежний смысл id объявления


def test_lookup_returns_owner_id_when_owner_profile_exists():
    ns = _load_functions("routes/market.py", {"_public_lookup"},
                         {"level_info": lambda xp: {"level": xp}})

    result = ns["_public_lookup"](
        {"display": "A777AA77", "country": "RU", "rarity": "epic", "listed": False},
        {"telegram_id": 123456, "nickname": "Driver", "xp": 3},
        None,
    )

    assert result["owner_id"] == 123456
    assert isinstance(result["owner_id"], int)
