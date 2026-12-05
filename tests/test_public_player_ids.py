"""Публичные player IDs в ответах top и market."""
import ast
from datetime import datetime
from pathlib import Path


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
