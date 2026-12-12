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


def test_preview_themes_and_image_avatars_match_public_look():
    """Шаг 22: тема в виде игрока стенда — как public_look; VIP-тема без VIP не показывается."""
    from datetime import datetime, timedelta, timezone

    from services import cosmetics
    srv = _server()
    vip_until = datetime.now(timezone.utc) + timedelta(days=1)
    for avatar, theme, vip in (("keys", "port", False), ("limo", "patrol", True), ("car", "patrol", False)):
        doc = {"avatar": avatar, "equipped": {"theme": theme}, **({"vip_until": vip_until} if vip else {})}
        assert srv.own_look(avatar, {"theme": theme}, vip) == cosmetics.public_look(doc)
    assert set(srv.AVATAR_CYCLE) <= {i["id"] for i in srv.COSMETICS if i["type"] == "avatar"}
    assert {t for t in srv.THEME_CYCLE if t} <= {i["id"] for i in srv.COSMETICS if i["type"] == "theme"}
    tops = srv.players(30)
    assert any(p["look"]["theme"] and p["look"]["theme"]["id"] == "patrol" for p in tops if p["is_vip"])
    assert not any(p["look"]["theme"] and p["look"]["theme"]["id"] == "patrol" for p in tops if not p["is_vip"])
    assert {"keys", "racer", "sedan", "limo"} <= {p["avatar"] for p in tops}


def test_preview_themes_variant_and_badimg():
    srv = _server()
    st = srv.scenario_state("full", frozenset({"themes"}))
    assert {"tunnel", "penthouse", "keys", "limo"} <= st["cos_owned"] and "patrol" not in st["cos_owned"]
    assert st["cos_equipped"]["theme"] == "skyline" and st["avatar"] == "racer"
    assert {"themes", "badimg"} <= set(srv.COS_VARIANTS)

    class _Stub:
        def __init__(self, cos):
            self.cos, self.res, self.sent = frozenset(cos), None, None

        def _cookie_cos(self):
            return self.cos

        def _json(self, data, status=200):
            self.res = status

        def _file(self, path):
            self.sent = path

    bad, ok = _Stub({"badimg"}), _Stub(())
    srv.PreviewHandler._static(bad, "/static/cosmetics/avatars/keys_s.webp")
    srv.PreviewHandler._static(ok, "/static/cosmetics/avatars/keys_s.webp")
    assert bad.res == 404 and bad.sent is None and ok.sent and ok.sent.name == "keys_s.webp"
    srv.PreviewHandler._static(bad, "/static/style.css")   # остальное badimg не трогает
    assert bad.sent and bad.sent.name == "style.css"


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


class _Out:
    """Подмена обработчика стенда: _json запоминает ответ вместо отправки."""
    def __init__(self):
        self.res = None

    def _json(self, data, status=200):
        self.res = (status, data)


def _call(srv, meth, *args):
    out = _Out()
    getattr(srv.PreviewHandler, meth)(out, *args)
    return out.res


def test_preview_cos_variants_have_own_state():
    srv = _server()
    base = srv.scenario_state("full")
    poor = srv.scenario_state("full", frozenset({"poor"}))
    owned = srv.scenario_state("full", frozenset({"owned"}))
    assert poor is not base and owned is not base and srv.scenario_state("full") is base
    assert poor["laurels"] < base["laurels"]
    assert "tag_driver" in owned["cos_owned"] and owned["cos_equipped"].get("tag") == "tag_driver"
    assert "cos_owned" not in base or not base["cos_owned"]
    assert set(srv.COS_VARIANTS) >= {"owned", "vip", "level", "poor", "signal", "admin"}


def test_preview_cosmetic_buy_debits_and_reports_shortage():
    srv = _server()
    own = {"is_vip": False, "level": 8, "avatar": "car", "laurels": 0}
    rich = {"laurels": 500}
    st, d = _call(srv, "_cosmetics", "cosmetics/buy", {"item_id": "tag_driver"}, rich, own)
    price = srv.COSMETICS_BY_ID["tag_driver"]["price"]["amount"]
    assert st == 200 and d["price"] == price and rich["laurels"] == 500 - price == d["laurels"]
    assert next(i for i in d["items"] if i["id"] == "tag_driver")["owned"] is True
    poor = {"laurels": 1}
    st, d = _call(srv, "_cosmetics", "cosmetics/buy", {"item_id": "tag_driver"}, poor, own)
    assert (st, d["code"]) == (400, "not_enough_laurels") and poor["laurels"] == 1
    # VIP-предмет без VIP не надевается, с VIP — надевается
    st, d = _call(srv, "_cosmetics", "cosmetics/equip", {"type": "tag", "item_id": "tag_vip"}, {"laurels": 0}, own)
    assert (st, d["code"]) == (403, "need_vip")
    st, d = _call(srv, "_cosmetics", "cosmetics/equip", {"type": "tag", "item_id": "tag_vip"}, {"laurels": 0},
                  {**own, "is_vip": True})
    assert st == 200 and d["look"]["tag"]["id"] == "tag_vip"


def test_preview_car_cosmetic_blocked_while_listed():
    srv = _server()
    sig = next(s for s in srv.TEST_SIGNALS if s["price"]["kind"] == "laurels")
    car = srv.CATALOG[0]
    st_listed = {"laurels": 1000, "garage": {car["car_id"]: {"car_id": car["car_id"], "uid": "U1", "market_price": 900,
                                                             "price_paid": 1, "bought_at": "x"}}}
    st, d = _call(srv, "_car_cosmetic", "garage/cosmetic/buy", {"uid": "U1", "item_id": sig["id"]}, st_listed)
    assert (st, d["code"]) == (409, "car_listed") and st_listed["laurels"] == 1000
    free = {"laurels": 1000, "garage": {car["car_id"]: {"car_id": car["car_id"], "uid": "U2", "price_paid": 1, "bought_at": "x"}}}
    st, d = _call(srv, "_car_cosmetic", "garage/cosmetic/buy", {"uid": "U2", "item_id": sig["id"]}, free)
    assert st == 200 and free["laurels"] == 1000 - sig["price"]["amount"]
    st, d = _call(srv, "_car_cosmetic", "garage/cosmetic", {"uid": "U2", "slot": "signal", "item_id": sig["id"]}, free)
    assert st == 200 and d["item"]["cosmetics"]["equipped"]["signal"]["id"] == sig["id"]


def test_preview_seller_tag_is_not_sent():
    srv = _server()
    out = srv.with_looks({"items": [{"seller_nickname": "B", "seller_avatar": "key", "seller_tag": "tag_driver"}]})
    lot = out["items"][0]
    assert "seller_tag" not in lot and lot["seller_look"]["tag"]["id"] == "tag_driver"


def test_preview_admin_cosmetic_targets_player():
    srv = _server()
    state = {"laurels": 0}
    st, _ = _call(srv, "_admin", "admin/cosmetic/grant", {"item_id": "tag_founder"}, state)
    assert st == 200 and "tag_founder" in state["cos_owned"]
    st, _ = _call(srv, "_admin", "admin/cosmetic/grant", {"item_id": "tag_founder", "user_id": 999}, state)
    assert st == 404
    st, _ = _call(srv, "_admin", "admin/cosmetic/remove", {"item_id": "tag_founder"}, state)
    assert st == 200 and "tag_founder" not in state["cos_owned"]


# ---------- Шаг 18З: описания номеров ----------
def test_preview_plate_note_matches_service():
    from services import plate_notes
    srv = _server()
    st = {"garage": {}, "deleted_plates": set(), "pinned": {}}
    rows = srv.inventory_rows(srv.plates(60), st) + srv.listing_rows(30) + srv.player_plate_rows(5, 60, {})
    with_note = [r for r in rows if "note" in r]
    assert with_note and len(with_note) < len(rows)   # описание есть не у всех
    for r in rows:
        assert r.get("note") == plate_notes.note_for(r["country"], r["display"])


def test_preview_pickers_have_no_note():
    srv = _server()
    assert all("note" not in p for p in srv.plates(60))
    assert "note" not in srv.public_plate(srv.with_note({**srv.plates(366)[365]}))


def _dm(scenario="full", key=None, muted=False):
    srv = _server()
    st = srv.dm_stand.state_for(key or f"test-{scenario}-{muted}-{id(srv)}", scenario, srv.look_of)
    me = {"id": srv.PLAYER_ID}

    def call(method, path, q=None, body=None):
        return srv.dm_stand.handle(method, path, q or {}, body or {}, st, me, muted)
    return srv.dm_stand, call


def test_preview_dm_threads_and_states():
    dm, call = _dm()
    st, data = call("GET", "dm/threads")
    assert st == 200 and data["total"] == 7 and data["items"][0]["user"]["id"] == dm.DM_BASE + 2
    expired = [t for t in data["items"] if t["expired"]]
    assert len(expired) == 1 and expired[0]["last_text"] is None
    assert any(t["user"]["nickname"] is None for t in data["items"])   # удалённый игрок
    assert call("GET", "dm/summary")[1] == {"unread_threads": 2, "unread_messages": 5, "notify_dm": True}
    reasons = {n: call("GET", f"dm/with/{dm.DM_BASE + n}")[1]["state"]["reason"] for n in (1, 3, 4, 7)}
    assert reasons == {1: None, 3: "blocked_by_me", 4: "dm_blocked", 7: "dm_unanswered"}
    assert call("GET", "dm/summary")[1]["unread_messages"] == 3   # открыли GoldDriver
    _, long_dm = _dm("long")
    assert long_dm("GET", "dm/threads")[1]["pages"] == 2
    _, empty = _dm("empty")
    assert empty("GET", "dm/threads")[1]["items"] == []


def test_preview_dm_pages_send_and_codes():
    dm, call = _dm()
    other = dm.DM_BASE + 2
    first = call("GET", f"dm/with/{other}")[1]
    assert len(first["items"]) == 30 and len(first["items"][0]["text"]) == 500 and " " not in first["items"][0]["text"]
    second = call("GET", f"dm/with/{other}", {"before": first["next_before"]})[1]
    assert len(second["items"]) == 30 and second["items"][0]["id"] < first["items"][-1]["id"]
    st, sent = call("POST", "dm/send", {}, {"to_id": other, "text": "Привет", "client_id": "abcdefgh-1"})
    assert st == 200 and sent["message"]["client_id"] == "abcdefgh-1"
    assert call("POST", "dm/send", {}, {"to_id": other, "text": "Привет", "client_id": "abcdefgh-1"})[1]["duplicate"]
    newer = call("GET", f"dm/with/{other}", {"after": first["items"][0]["cursor"]})[1]
    assert [m["text"] for m in newer["items"]] == ["Привет"]
    assert call("POST", "dm/send", {}, {"to_id": other, "text": "сайт example.com"}) [1]["code"] == "dm_links"
    assert call("POST", "dm/send", {}, {"to_id": dm.DM_BASE + 4, "text": "Эй"}) == (
        403, {"error": "Нельзя написать этому игроку.", "code": "dm_blocked"})
    assert call("GET", f"dm/with/{other}", {"before": "oops"})[1]["code"] == "dm_cursor"
    assert call("POST", "blocks", {}, {"user_id": other})[0] == 200
    assert other in [b["id"] for b in call("GET", "blocks")[1]["items"]]
    assert call("DELETE", f"blocks/{other}")[0] == 200
    assert call("POST", "reports", {}, {"user_id": other, "kind": "dm", "reason": "spam"})[1] == {"ok": True, "ignored": False}
    _, muted = _dm(muted=True)
    st, err = muted("POST", "dm/send", {}, {"to_id": dm.DM_BASE + 1, "text": "Привет"})
    assert st == 403 and err["code"] == "dm_muted" and err["until"]


# ---------- Шаг 23: общий чат на стенде ----------
def _chat(variants=(), scenario="full"):
    srv = _server()
    me = {"id": srv.PLAYER_ID, "nickname": "Demo_Racer", "avatar": "car", "look": srv.look_of("car"),
          "level": 8, "is_vip": False}
    people = [p for p in srv.players(12) if not p["is_me"]]
    st = srv.chat_stand.state_for(f"test-{scenario}-{sorted(variants)}-{id(srv)}", scenario,
                                  frozenset(variants), people, me)

    def call(method, path, q=None, body=None):
        return srv.chat_stand.handle(method, path, q or {}, body or {}, st, {"id": srv.PLAYER_ID})
    return srv, call


def test_preview_chat_matches_server_format():
    from datetime import datetime, timezone

    from bson import ObjectId

    from routes.chat import public_message
    from services import chat_rules
    srv, call = _chat()
    status, feed = call("GET", "chat")
    assert status == 200 and len(feed["items"]) == 50 and feed["next_before"]
    now = datetime.now(timezone.utc)
    real_state = chat_rules.chat_state({"xp": 0}, now, chat_rules.normalize_settings(None), False)
    assert set(feed["state"]) == set(real_state)
    real_msg = public_message({"_id": ObjectId(), "room": "global", "from_id": 1, "text": "x", "created_at": now},
                              None, {}, now)
    assert set(feed["items"][0]) - {"client_id"} == set(real_msg)
    assert set(feed["items"][0]["user"]) == set(real_msg["user"])
    assert set(feed) == {"room", "items", "next_before", "has_more_after", "read_cursor", "state", "blocked_ids"}
    # 6 непрочитанных: курсор прочитанного — седьмое сверху
    assert [i["cursor"] for i in feed["items"]].index(feed["read_cursor"]) == 6
    status, body = call("POST", "chat/send", body={"text": "смотри t.me/x"})
    assert status == 400 and body["code"] == "chat_links"
    assert call("POST", "chat/send", body={"text": "Привет"})[0] == 200
    status, body = call("POST", "chat/send", body={"text": "Ещё"})
    assert status == 429 and body["code"] == "chat_slow" and body["retry_after"] >= 1
    assert call("GET", "admin/chat/settings")[0] == 404   # не админ


def test_preview_chat_variants():
    expected = {"readonly": "chat_read_only", "muted": "chat_muted", "lowlevel": "chat_level",
                "newacc": "chat_new_account"}
    for variant, code in expected.items():
        _, call = _chat({variant})
        assert call("GET", "chat")[1]["state"]["reason"] == code
        status, body = call("POST", "chat/send", body={"text": "тест"})
        assert body["code"] == code and status == chat_rules_status(code)
    _, call = _chat({"unread", "blocked", "admin", "readonly"})
    feed = call("GET", "chat")[1]
    assert feed["has_more_after"] is True and feed["blocked_ids"]
    assert not any(i["from_id"] in feed["blocked_ids"] for i in feed["items"])
    assert call("POST", "chat/send", body={"text": "админ"})[0] == 200   # админу «только чтение» не мешает
    assert call("POST", "admin/chat/delete", body={"message_id": feed["items"][0]["id"]})[1]["already"] is False
    assert feed["items"][0]["id"] not in [i["id"] for i in call("GET", "chat")[1]["items"]]
    _, call = _chat(scenario="empty")
    assert call("GET", "chat")[1]["items"] == []


def chat_rules_status(code):
    from services import chat_rules
    return chat_rules.CODES[code]


# ---------- Шаг 24: /ws стенда и шаблоны /__ws/emit ----------
def _ws_ctx(srv):
    state = srv.scenario_state("full")
    own = srv.PreviewHandler._own_profile("full", frozenset(), state)
    return srv, srv.ws_context(own, state, 1, [])


def test_preview_ws_templates_match_server_builders():
    from datetime import datetime, timezone

    from bson import ObjectId

    import cars_data
    import routes.car_market as car_market
    import routes.market as market
    from services import realtime as rt
    if not cars_data._loaded:
        cars_data.load()
    srv, ctx = _ws_ctx(_server())
    t = srv.ws_templates.TEMPLATES
    names = set(t)
    real = {
        "balance": rt.event_message("balance", rt.balance_payload(1, "x")),
        "balance_referral": rt.event_message("balance", rt.balance_payload(1, "referral_bonus", 30)),
        "trade_incoming": rt.event_message("trade_incoming", rt.trade_incoming_payload("t", {"id": 1}, 1)),
        "trade_update": rt.event_message("trade_update", rt.trade_update_payload("t", "accepted", 0)),
        "market_sold": rt.event_message("market_sold", rt.market_sold_payload({"id": "a"}, 1)),
        "market_sold_car": rt.event_message("market_sold", rt.market_sold_payload(None, 1, kind="car", car={})),
        "dm_read": rt.event_message("dm_read", rt.dm_read_payload(1, {})),
        "chat_settings": rt.chat_settings_message({"read_only": False, "slow_seconds": 0}),
        "sync": rt.event_message("sync", rt.sync_payload(["plates"])),
        "duel_defended_win": rt.event_message("duel_defended", rt.duel_defended_payload("d", {}, True)),
    }
    batch = rt.market_batch_message("plates", [], [], False)
    for name in names:
        msg = t[name](ctx)
        ref = real.get(name) or (batch if name.startswith("market_") and msg["type"] == "market_batch"
                                 else real.get(name.replace("_lose", "_win")))
        assert ref is not None, f"шаблон {name} без сверки с боевым построителем"
        assert set(msg) == set(ref) - {"at"}, name
        assert msg["type"] == ref["type"], name
    assert set(t["sync"]({**ctx, "scopes": ["cars", "bogus"]})["scopes"]) == {"cars"}
    assert set(srv.ws_templates.SYNC_SCOPES) == rt.SYNC_SCOPES
    # Лоты в пачке — как боевой публичный лот (без полей смотрящего) плюс key у номера
    now = datetime.now(timezone.utc)
    plate = market.public_listing({"_id": ObjectId(), "seller_id": 1, "display": "A", "country": "RU",
                                   "key": "A", "rarity": "common", "price": 1, "seller_nickname": "n",
                                   "created_at": now}, 0, set(), {})
    want = (set(plate) - {"is_mine", "is_favorite", "note"}) | {"key"}
    assert want <= set(ctx["plate_lot"]) and not {"is_mine", "is_favorite"} & set(ctx["plate_lot"])
    car = car_market.public_listing({"_id": ObjectId(), "uid": "u", "car_id": 1, "title": "t", "tier": 1,
                                     "price": 1, "seller_id": 1, "seller_nickname": "n", "status": "active",
                                     "created_at": now}, 0, {})
    assert set(car) - {"is_mine"} <= set(ctx["car_lot"]) and "is_mine" not in ctx["car_lot"]
    for name in ("duel_defended_win", "trade_incoming"):
        person = t[name](ctx).get("attacker") or t[name](ctx)["from"]
        assert {"id", "nickname", "avatar", "look"} <= set(person)


def _ws_client(port, cookie):
    import base64
    import os
    import socket
    sock = socket.create_connection(("127.0.0.1", port), timeout=5)
    key = base64.b64encode(os.urandom(16)).decode()
    sock.sendall((f"GET /ws HTTP/1.1\r\nHost: 127.0.0.1\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                  f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\nCookie: {cookie}\r\n\r\n").encode())
    head = b""
    while b"\r\n\r\n" not in head:
        head += sock.recv(1)
    return sock, head.decode()


def _ws_send(sock, obj):
    import json
    import os
    import struct
    data = json.dumps(obj).encode()
    mask = os.urandom(4)
    sock.sendall(struct.pack("!BB", 0x81, 0x80 | len(data)) + mask
                 + bytes(b ^ mask[i % 4] for i, b in enumerate(data)))


def _ws_recv(sock):
    import json
    import struct
    head = sock.recv(2)
    if len(head) < 2:
        return None
    n = head[1] & 0x7F
    if n == 126:
        n = struct.unpack("!H", sock.recv(2))[0]
    buf = b""
    while len(buf) < n:
        buf += sock.recv(n - len(buf))
    return json.loads(buf) if head[0] & 0x0F == 1 else {"opcode": head[0] & 0x0F}


def test_preview_ws_is_opt_in_and_speaks_protocol(monkeypatch):
    import json
    import threading
    import urllib.request
    srv = _server()
    server = srv.PreviewHTTPServer(("127.0.0.1", 0), srv.PreviewHandler)
    port = server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        # Без ?ws= стенд отвечает 404, как раньше
        sock, head = _ws_client(port, "preview_scenario=full")
        assert head.startswith("HTTP/1.0 404") or " 404 " in head.split("\r\n")[0]
        sock.close()
        sock, head = _ws_client(port, "preview_scenario=full; preview_ws=on")
        assert " 101 " in head.split("\r\n")[0]
        _ws_send(sock, {"type": "auth", "init_data": "preview"})
        hello = _ws_recv(sock)
        assert hello["type"] == "hello" and hello["proto"] == 2 and hello["conn"] and hello["at"]
        assert {"profile", "incoming_pending", "dm_unread_threads"} <= set(hello)
        _ws_send(sock, {"type": "ping"})
        assert _ws_recv(sock) == {"type": "pong"}
        _ws_send(sock, {"type": "sub", "topics": ["market:plates", "dm:1"]})
        assert _ws_recv(sock) == {"type": "subbed", "topics": ["market:plates"]}

        def emit(name, extra=""):
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/__ws/emit?name={name}{extra}") as r:
                return json.loads(r.read())

        assert emit("market_cars_added")["sent"] == 0          # не подписан на market:cars
        assert emit("market_plates_added")["sent"] == 1
        batch = _ws_recv(sock)
        assert batch["type"] == "market_batch" and batch["added"][0]["id"].startswith("ws-lot-")
        assert emit("sync", "&scopes=plates,cars")["sent"] == 1
        assert _ws_recv(sock)["scopes"] == ["cars", "plates"]
        assert emit("duel_defended_lose")["sent"] == 1 and _ws_recv(sock)["won"] is False
        sock.close()
        # ?ws=drop: обрыв без кадра закрытия через DROP_AFTER секунд
        monkeypatch.setattr(srv.ws_stand, "DROP_AFTER", 0.2)
        sock, head = _ws_client(port, "preview_ws=drop")
        _ws_send(sock, {"type": "auth", "init_data": "preview"})
        assert _ws_recv(sock)["type"] == "hello"
        assert _ws_recv(sock) is None
        sock.close()
    finally:
        server.shutdown()
        server.server_close()
