"""Интеграционные сценарии общего чата (шаг 23) с настоящей MongoDB и транзакциями.

Запуск — docs/preview.md, раздел «Интеграционные тесты». Каждый тест — своя временная база nomera_it_*.
Проверяются: индексы (TTL 7 дней, частичный уникальный client_id), отправка и client_id (в том числе
параллельный повтор), темп с откатом отметки, кто может писать, «только чтение» и пауза из
admin_settings, события только после commit, блокировки без дыр в странице, мягкое удаление,
прочитанное, мут с охватом, жалоба kind=chat со снимком и журнал админки в одной транзакции."""
import asyncio
from datetime import datetime, timedelta, timezone

import chat_config as cc
import db
from services import chat_settings, realtime

from ._harness import run

A, B, C, ADM = 930_000_001, 930_000_002, 930_000_003, 930_000_009


def _record(monkeypatch) -> dict:
    out = {"messages": [], "deleted": [], "settings": []}
    monkeypatch.setattr(realtime, "publish_chat_message", lambda room, m: out["messages"].append(m))
    monkeypatch.setattr(realtime, "publish_chat_deleted", lambda room, i: out["deleted"].append(i))

    async def settings(value):
        out["settings"].append(value)
    monkeypatch.setattr(realtime, "publish_chat_settings", settings)
    return out


async def _ready(player, uid, nick):
    """Игрок, которому можно писать: уровень 3 и аккаунт старше суток."""
    p = player(uid)
    await p.register(nick, 0)
    await db.get_users().update_one({"telegram_id": uid}, {"$set": {
        "xp": 300, "created_at": datetime.now(timezone.utc) - timedelta(days=2)}})
    return p


async def _unpace(uid):
    await db.get_users().update_one({"telegram_id": uid}, {"$set": {
        "chat_last_at": datetime.now(timezone.utc) - timedelta(seconds=cc.CHAT_REPEAT_SECONDS + 1)}})


def test_chat_indexes_send_and_client_id(monkeypatch):
    events = _record(monkeypatch)
    chat_settings.reset_cache()

    async def body(player):
        info = await db.get_chat_messages().index_information()
        ttl = [v for v in info.values() if v.get("expireAfterSeconds") is not None]
        assert ttl and ttl[0]["expireAfterSeconds"] == cc.CHAT_TTL_DAYS * 24 * 3600
        assert any(v.get("unique") and v.get("partialFilterExpression") for v in info.values())

        a = await _ready(player, A, "it_chat_alice")
        cid = "c1d2e3f4-0000-4000-8000-0000000000aa"
        sent = await a.call("POST", "/api/chat/send", {"text": " Привет ", "client_id": cid})
        assert sent["duplicate"] is False and sent["message"]["client_id"] == cid
        again = await a.call("POST", "/api/chat/send", {"text": "Привет", "client_id": cid})
        assert again["duplicate"] is True and again["message"]["id"] == sent["message"]["id"]
        assert await db.get_chat_messages().count_documents({"from_id": A}) == 1
        assert len(events["messages"]) == 1 and "client_id" not in events["messages"][0]

        # Параллельный повтор одной отправки: одно сообщение, оба ответа с ним
        await _unpace(A)
        cid2 = "c1d2e3f4-0000-4000-8000-0000000000bb"
        r1, r2 = await asyncio.gather(
            a.http.post("/api/chat/send", json={"text": "Два раза", "client_id": cid2}),
            a.http.post("/api/chat/send", json={"text": "Два раза", "client_id": cid2}))
        ok = [r for r in (r1, r2) if r.status_code == 200]
        assert ok and len({r.json()["message"]["id"] for r in ok}) == 1
        assert await db.get_chat_messages().count_documents({"from_id": A, "client_id": cid2}) == 1

        # Темп: отказ не сдвигает отметку и не пишет событие
        before = len(events["messages"])
        r = await a.http.post("/api/chat/send", json={"text": "Сразу"})
        assert r.status_code == 429 and r.json()["code"] in ("chat_slow", "chat_duplicate")
        assert len(events["messages"]) == before
    run(body)


def test_chat_rules_settings_and_feed(monkeypatch):
    events = _record(monkeypatch)
    monkeypatch.setenv("ADMIN_TG_IDS", str(ADM))
    chat_settings.reset_cache()

    async def body(player):
        a = await _ready(player, A, "it_chat_alice")
        b = await _ready(player, B, "it_chat_bob")
        c = player(C)
        await c.register("it_chat_newbie", 0)   # уровень 1, аккаунт новый
        adm = await _ready(player, ADM, "it_chat_admin")
        err = (await c.http.post("/api/chat/send", json={"text": "Привет"})).json()
        assert err["code"] == "chat_level" and err["need_level"] == cc.CHAT_MIN_LEVEL
        await db.get_users().update_one({"telegram_id": C}, {"$set": {"xp": 300}})
        err = (await c.http.post("/api/chat/send", json={"text": "Привет"})).json()
        assert err["code"] == "chat_new_account" and err["hours_left"] >= 23

        for i in range(4):
            await a.call("POST", "/api/chat/send", {"text": f"a{i}"})
            await _unpace(A)
            await b.call("POST", "/api/chat/send", {"text": f"b{i}"})
            await _unpace(B)
        await a.call("POST", "/api/blocks", {"user_id": B})
        page = await a.call("GET", "/api/chat?limit=2")
        assert [m["text"] for m in page["items"]] == ["a3", "a2"] and page["blocked_ids"] == [B]
        older = await a.call("GET", f"/api/chat?limit=2&before={page['next_before']}")
        assert [m["text"] for m in older["items"]] == ["a1", "a0"]          # без дыр от скрытых
        assert [m["text"] for m in (await b.call("GET", "/api/chat?limit=2"))["items"]] == ["b3", "a3"]

        # Мягкое удаление: скрыто у всех, запись и журнал админки — в базе
        target = (await b.call("GET", "/api/chat?limit=1"))["items"][0]
        await adm.call("POST", "/api/admin/chat/delete", {"message_id": target["id"], "reason": "тест"})
        assert events["deleted"] == [target["id"]]
        assert target["id"] not in [m["id"] for m in (await b.call("GET", "/api/chat"))["items"]]
        assert await db.get_admin_log().count_documents({"action": "chat_delete"}) == 1
        await a.call("POST", "/api/admin/chat/delete", {"message_id": target["id"]}, expect=404)

        # «Только чтение» и пауза: без деплоя, журнал админки
        await adm.call("POST", "/api/admin/chat/settings", {"read_only": True, "slow_seconds": 10})
        await _unpace(A)
        err = (await a.http.post("/api/chat/send", json={"text": "Можно?"})).json()
        assert err["code"] == "chat_read_only"
        await adm.call("POST", "/api/chat/send", {"text": "Админ пишет"})
        await adm.call("POST", "/api/admin/chat/settings", {"read_only": False})
        assert (await db.get_admin_settings().find_one({"_id": "chat"}))["slow_seconds"] == 10
        assert await db.get_admin_log().count_documents({"action": "chat_settings"}) == 2

        # Мут с охватом: chat — DM можно, all — нельзя ни там, ни там
        await adm.call("POST", "/api/admin/chat/mute", {"user_id": B, "hours": 1, "scope": "chat"})
        await _unpace(B)
        assert (await b.http.post("/api/chat/send", json={"text": "x1"})).json()["code"] == "chat_muted"
        await b.call("POST", "/api/dm/send", {"to_id": C, "text": "в личку можно"})
        await adm.call("POST", "/api/admin/chat/mute", {"user_id": B, "hours": 0, "scope": "chat"})
        await adm.call("POST", "/api/admin/chat/mute", {"user_id": B, "hours": 1, "scope": "all"})
        assert (await b.http.post("/api/chat/send", json={"text": "x2"})).json()["code"] == "chat_muted"
        assert (await b.http.post("/api/dm/send", json={"to_id": C, "text": "x3"})).json()["code"] == "dm_muted"
    run(body)


def test_chat_read_cursor_and_report(monkeypatch):
    _record(monkeypatch)
    monkeypatch.setenv("ADMIN_TG_IDS", str(ADM))
    chat_settings.reset_cache()

    async def body(player):
        a = await _ready(player, A, "it_chat_alice")
        b = await _ready(player, B, "it_chat_bob")
        adm = await _ready(player, ADM, "it_chat_admin")
        ids = []
        for i in range(8):
            ids.append((await b.call("POST", "/api/chat/send", {"text": f"m{i}"}))["message"])
            await _unpace(B)
        await a.call("POST", "/api/chat/read", {"cursor": ids[1]["cursor"]})
        opened = await a.call("GET", "/api/chat?limit=3")
        assert opened["read_cursor"] == ids[1]["cursor"] and opened["has_more_after"] is True
        assert [m["text"] for m in opened["items"]] == ["m4", "m3", "m2"]
        await a.call("POST", "/api/chat/read", {"cursor": ids[0]["cursor"]})   # назад не откатывается
        assert (await a.call("GET", "/api/chat"))["read_cursor"] == ids[1]["cursor"]

        r = await a.call("POST", "/api/reports", {"kind": "chat", "reason": "abuse", "message_id": ids[4]["id"]})
        assert r == {"ok": True, "ignored": False}
        rep = await db.get_reports().find_one({"reporter_id": A})
        assert rep["target_id"] == B and [s["text"] for s in rep["snapshot"]] == [f"m{i}" for i in range(8)]
        again = await a.call("POST", "/api/reports", {"kind": "chat", "reason": "abuse", "message_id": ids[4]["id"]})
        assert again["ignored"] is True
        listed = await adm.call("GET", "/api/admin/reports")
        assert listed["items"][0]["message_id"] == ids[4]["id"]
        await a.call("GET", "/api/admin/reports", expect=404)   # снимок — только в скрытой админке
        out = await adm.call("POST", f"/api/admin/reports/{listed['items'][0]['id']}/resolve",
                             {"action": "mute", "hours": 2})
        assert out["scope"] == "chat"
        bob = await db.get_users().find_one({"telegram_id": B})
        assert bob.get("chat_muted_until") and not bob.get("muted_until")
    run(body)
