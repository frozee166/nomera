"""Стенд tools/preview (шаг 19): совпадение с боевым форматом ежедневного бонуса и разбор сценария error."""
import importlib.util
from pathlib import Path

import routes.bonus as bonus
import routes.tasks as tasks

ROOT = Path(__file__).resolve().parents[1]


def _server():
    spec = importlib.util.spec_from_file_location("preview_server", ROOT / "tools" / "preview" / "server.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_daily_rewards_match_server():
    assert tuple(_server().DAILY_REWARDS) == tuple(bonus.DAILY_REWARDS)


def test_preview_daily_has_server_fields():
    srv = _server()
    state = {"daily_streak": 3, "daily_claimed": False}
    got = srv.preview_daily(state)
    real = bonus.daily_state(3, "2026-12-10", "2026-12-11")
    for key in ("can_claim", "day", "completed_days", "reward"):
        assert got[key] == real[key]
    assert got["rewards"] == list(bonus.DAILY_REWARDS) and got["cycle"] == bonus.CYCLE
    assert isinstance(got["reset_in"], int) and got["reset_in"] > 0
    claimed = srv.preview_daily({"daily_streak": 4, "daily_claimed": True})
    real = bonus.daily_state(4, "2026-12-11", "2026-12-11")
    assert {k: claimed[k] for k in ("can_claim", "day", "completed_days", "reward")} == real


def test_error_startup_paths_are_api_paths():
    srv = _server()
    assert {"me", "spin/status", "bonus/daily"} <= srv.ERROR_STARTUP_PATHS
    assert all(not p.startswith("/") for p in srv.ERROR_STARTUP_PATHS)


def test_tasks_match_server():
    srv = _server()
    keys = ("id", "title", "text", "goal", "laurels", "xp")
    assert [{k: t[k] for k in keys} for t in srv.TASKS] == [{k: t[k] for k in keys} for t in tasks.TASKS]
    assert srv.ALL_BONUS_LAURELS == tasks.ALL_BONUS_LAURELS
    assert set(srv.TASK_PROGRESS) == {t["id"] for t in tasks.TASKS}


def test_preview_tasks_has_server_fields():
    from datetime import datetime, timezone
    srv = _server()
    got = srv.preview_tasks({"tasks_claimed": {"big_spin"}, "daily_streak": 3, "daily_claimed": False}, empty=False)
    real = tasks.build_tasks_view(None, "2026-12-11", datetime.now(timezone.utc))
    assert set(got) == set(real)
    assert set(got["all_bonus"]) == set(real["all_bonus"])
    assert [set(i) for i in got["tasks"]] == [set(i) for i in real["tasks"]]


# ---------- Шаг 20: косметика ----------
def test_preview_look_matches_public_look():
    from services import cosmetics
    srv = _server()
    for avatar, tag in (("crown", None), ("gone", None), ("car", "tag_driver")):
        real = cosmetics.public_look({"avatar": avatar, "equipped": {"tag": tag} if tag else {}})
        assert srv.look_of(avatar, tag) == real


def test_preview_adds_look_to_player_cards_and_lots():
    srv = _server()
    out = srv.with_looks({"items": [{"nickname": "A", "avatar": "key"}, {"seller_nickname": "B"}],
                          "me": {"avatar": None}})
    assert out["items"][0]["look"]["avatar"] == "key"
    assert out["items"][1]["seller_look"]["avatar"] == "car"
    assert out["me"]["look"] is None
    again = srv.with_looks(out)   # вид не вкладывается сам в себя
    assert again == out and "look" not in again["items"][0]["look"]
    assert all("look" in p for p in srv.players(6))


def test_preview_cosmetics_state_has_server_fields():
    """Ключи ответа GET /api/cosmetics и предметов — как в routes/cosmetics._state."""
    import ast
    srv = _server()
    src = (ROOT / "routes" / "cosmetics.py").read_text(encoding="utf-8")
    fn = next(n for n in ast.walk(ast.parse(src)) if isinstance(n, ast.AsyncFunctionDef) and n.name == "_state")
    ret = next(n for n in ast.walk(fn) if isinstance(n, ast.Return))
    server_keys = {k.value for k in ret.value.keys}
    assert server_keys == {"items", "owned", "equipped", "look", "level", "is_vip", "laurels"}
    assert srv.PLAYER_TYPES == __import__("cosmetics_data").PLAYER_TYPES
    assert {i["id"] for i in srv.COSMETICS} == {i["id"] for i in __import__("cosmetics_data").all_items()}
    assert "cosmetics" in srv.garage_item(srv.CATALOG[0], {"price_paid": 100, "bought_at": "x", "uid": "U"})
