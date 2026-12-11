"""Интеграционные сценарии личных сообщений (шаг 21) с настоящей MongoDB и транзакциями.

Запуск — docs/preview.md, раздел «Интеграционные тесты». Каждый тест — своя временная база nomera_it_*.
Проверяются: отправка и коды ошибок, client_id, курсоры before/after, непрочитанные и /read,
скрытие, блокировки, мут, лимиты (429 вместо 500), превью после TTL, жалоба со снимком,
события /ws (dm_message, dm_read) и уведомления бота."""
import asyncio
from datetime import datetime, timedelta, timezone

import dm_config as dc
import db
from routes import dm as dm_route
from services import realtime

from ._harness import run

A, B, C = 920_000_001, 920_000_002, 920_000_003


class FakeBot:
    def __init__(self):
        self.sent = []

    async def send_message(self, chat_id, text, reply_markup=None):
        self.sent.append((chat_id, text, reply_markup))


def _record_events(monkeypatch) -> list:
    events = []

    async def fake_notify(telegram_id, event_type, payload):
        events.append((telegram_id, realtime.event_message(event_type, payload)))
    monkeypatch.setattr(realtime.manager, "notify_user", fake_notify)
    return events


async def _drain():
    """Дождаться фоновых уведомлений бота (routes/dm._spawn)."""
    for _ in range(3):
        if dm_route._bg_tasks:
            await asyncio.gather(*list(dm_route._bg_tasks), return_exceptions=True)
        await asyncio.sleep(0)


async def _pair(player):
    a, b = player(A), player(B)
    await a.register("it_dm_alice", 0)
    await b.register("it_dm_bob", 0)
    return a, b


def test_dm_send_read_cursor_and_events(monkeypatch):
    events = _record_events(monkeypatch)

    async def body(player):
        a, b = await _pair(player)
        cid = "c1d2e3f4-0000-4000-8000-000000000001"
        sent = await a.call("POST", "/api/dm/send", {"to_id": B, "text": " Привет ", "client_id": cid})
        assert sent["duplicate"] is False and sent["message"]["text"] == "Привет"
        assert sent["message"]["client_id"] == cid and sent["message"]["cursor"]
        again = await a.call("POST", "/api/dm/send", {"to_id": B, "text": "Привет", "client_id": cid})
        assert again["duplicate"] is True and again["message"]["id"] == sent["message"]["id"]
        assert await db.get_dm_messages().count_documents({"from_id": A}) == 1

        # События после commit: получателю без client_id, отправителю — с ним
        to_b = [e for uid, e in events if uid == B and e["type"] == "dm_message"]
        to_a = [e for uid, e in events if uid == A and e["type"] == "dm_message"]
        assert len(to_b) == len(to_a) == 1
        assert "client_id" not in to_b[0]["message"] and to_b[0]["user"]["id"] == A
        assert to_b[0]["unread_threads"] == 1 and to_b[0]["unread_messages"] == 1
        assert to_a[0]["message"]["client_id"] == cid and to_a[0]["user"]["id"] == B

        threads = await b.call("GET", "/api/dm/threads")
        assert threads["items"][0]["unread"] == 1 and threads["items"][0]["expired"] is False
        assert (await b.call("GET", "/api/dm/summary"))["unread_messages"] == 1

        for i in range(4):   # ещё 4 подряд: всего 5 без ответа
            await a.call("POST", "/api/dm/send", {"to_id": B, "text": f"сообщение {i}"})
        page = await b.call("GET", f"/api/dm/with/{A}?limit=2")
        assert [m["text"] for m in page["items"]] == ["сообщение 3", "сообщение 2"]
        assert page["state"]["can_send"] is True and page["state"]["unanswered_left"] == dc.DM_MAX_UNANSWERED
        assert (await b.call("GET", "/api/dm/summary"))["unread_messages"] == 0   # первая страница прочитала
        assert any(uid == B and e["type"] == "dm_read" and e["user_id"] == A for uid, e in events)

        await a.call("POST", "/api/dm/send", {"to_id": B, "text": "лишнее"}, expect=429)
        err = (await a.http.post("/api/dm/send", json={"to_id": B, "text": "лишнее"})).json()
        assert err["code"] == "dm_unanswered"
        a_view = await a.call("GET", f"/api/dm/with/{B}")
        assert a_view["state"]["reason"] == "dm_unanswered" and a_view["state"]["unanswered_left"] == 0

        older = await b.call("GET", f"/api/dm/with/{A}?limit=2&before={page['next_before']}")
        assert [m["text"] for m in older["items"]] == ["сообщение 1", "сообщение 0"]
        # Подгрузка старых не трогает непрочитанные
        await a.call("POST", "/api/dm/send", {"to_id": C, "text": "x"}, expect=404)   # C не зарегистрирован
        await b.call("POST", "/api/dm/send", {"to_id": A, "text": "Ответ"})
        assert (await a.call("GET", "/api/dm/summary"))["unread_messages"] == 1
        await a.call("GET", f"/api/dm/with/{B}?before={older['items'][-1]['cursor']}")
        assert (await a.call("GET", "/api/dm/summary"))["unread_messages"] == 1
        read = await a.call("POST", "/api/dm/read", {"user_id": B})
        assert read["unread_messages"] == 0

        # after: только новее курсора, тоже новыми первыми
        newer = await b.call("GET", f"/api/dm/with/{A}?after={page['items'][0]['cursor']}")
        assert [m["text"] for m in newer["items"]] == ["Ответ"] and newer["next_before"] is None
        bad = (await b.http.get(f"/api/dm/with/{A}?before=oops")).json()
        assert bad["code"] == "dm_cursor"
        # Курсор переживает удаление сообщения (TTL)
        await db.get_dm_messages().delete_one({"text": "сообщение 1"})
        after_ttl = await b.call("GET", f"/api/dm/with/{A}?before={page['next_before']}")
        assert [m["text"] for m in after_ttl["items"]] == ["сообщение 0", "Привет"]
    run(body)


def test_dm_hide_blocks_mute_and_ttl_preview():
    async def body(player):
        a, b = await _pair(player)
        await a.call("POST", "/api/dm/send", {"to_id": B, "text": "Привет"})
        await a.call("POST", "/api/dm/hide", {"user_id": B})
        assert (await a.call("GET", "/api/dm/threads"))["items"] == []
        await a.call("POST", "/api/dm/send", {"to_id": B, "text": "Снова"})   # своё сообщение снимает скрытие
        assert len((await a.call("GET", "/api/dm/threads"))["items"]) == 1

        await b.call("POST", "/api/blocks", {"user_id": A})
        r = await a.http.post("/api/dm/send", json={"to_id": B, "text": "Эй"})
        assert r.status_code == 403 and r.json()["code"] == "dm_blocked"
        assert (await a.call("GET", f"/api/dm/with/{B}"))["state"]["reason"] == "dm_blocked"
        st = (await b.call("GET", f"/api/dm/with/{A}"))["state"]
        assert st["reason"] == "blocked_by_me" and st["blocked_by_me"] is True
        await b.call("DELETE", f"/api/blocks/{A}")
        await a.call("POST", "/api/dm/send", {"to_id": B, "text": "Мир"})

        until = datetime.now(timezone.utc) + timedelta(hours=3)
        await db.get_users().update_one({"telegram_id": A}, {"$set": {"muted_until": until}})
        r = await a.http.post("/api/dm/send", json={"to_id": B, "text": "Эй"})
        assert r.status_code == 403 and r.json()["code"] == "dm_muted" and r.json()["until"]
        assert (await a.call("GET", f"/api/dm/with/{B}"))["state"]["reason"] == "dm_muted"
        await db.get_users().update_one({"telegram_id": A}, {"$unset": {"muted_until": ""}})

        old = datetime.now(timezone.utc) - timedelta(days=dc.DM_TTL_DAYS + 1)
        await db.get_dm_threads().update_one({}, {"$set": {"last_at": old}})
        item = (await b.call("GET", "/api/dm/threads"))["items"][0]
        assert item["expired"] is True and item["last_text"] is None

        r = await a.http.post("/api/dm/send", json={"to_id": A, "text": "сам"})
        assert r.status_code == 400 and r.json()["code"] == "dm_self"
        r = await a.http.post("/api/dm/send", json={"to_id": B, "text": "сайт example.com"})
        assert r.json()["code"] == "dm_links"
        r = await a.http.post("/api/dm/send", json={"to_id": B, "text": "Привет", "client_id": "плохой"})
        assert r.json()["code"] == "dm_client_id"
    run(body)


def test_dm_rate_and_new_thread_limits_are_429():
    async def body(player):
        sender = player(A)
        await sender.register("it_dm_sender", 0)
        targets = []
        for i in range(5):
            p = player(B + 10 + i)
            await p.register(f"it_dm_t{i}", 0)
            targets.append(p)
        n = 0
        for p in targets[:4]:   # 4 диалога × 5 без ответа = DM_RATE_PER_MIN за минуту
            for _ in range(dc.DM_MAX_UNANSWERED):
                await sender.call("POST", "/api/dm/send", {"to_id": p.id, "text": f"m{n}"})
                n += 1
        assert n == dc.DM_RATE_PER_MIN
        r = await sender.http.post("/api/dm/send", json={"to_id": targets[4].id, "text": "ещё"})
        assert r.status_code == 429 and r.json()["code"] == "dm_rate"   # раньше — 500

        await db.get_dm_messages().update_many({}, {"$set": {"created_at": datetime.now(timezone.utc) - timedelta(minutes=5)}})
        from timeutil import moscow_day
        await db.get_users().update_one({"telegram_id": A}, {"$set": {
            "dm_threads_day": moscow_day(datetime.now(timezone.utc)), "dm_threads_today": dc.DM_NEW_THREADS_PER_DAY}})
        r = await sender.http.post("/api/dm/send", json={"to_id": targets[4].id, "text": "ещё"})
        assert r.status_code == 429 and r.json()["code"] == "dm_new_threads_limit"
    run(body)


def test_dm_report_snapshot_is_private():
    async def body(player):
        a, b = await _pair(player)
        await a.call("POST", "/api/dm/send", {"to_id": B, "text": "Купи у меня"})
        res = await b.call("POST", "/api/reports", {"user_id": A, "kind": "dm", "reason": "spam"})
        assert "snapshot" not in res
        doc = await db.get_reports().find_one({"reporter_id": B})
        assert [m["text"] for m in doc["snapshot"]] == ["Купи у меня"]
    run(body)


def test_dm_bot_notice_only_offline_and_throttled(monkeypatch):
    online = set()
    monkeypatch.setattr(realtime.manager, "connection_count", lambda uid: 1 if uid in online else 0)
    _record_events(monkeypatch)

    async def body(player):
        a, b = await _pair(player)
        c = player(C)
        await c.register("it_dm_carol", 0)
        bot = FakeBot()
        a.app.state.bot = bot
        await a.call("POST", "/api/dm/send", {"to_id": B, "text": "раз"})
        await _drain()
        assert len(bot.sent) == 1 and bot.sent[0][0] == B and "раз" not in bot.sent[0][1]
        assert bot.sent[0][2].inline_keyboard[0][0].text == "Открыть"
        await c.call("POST", "/api/dm/send", {"to_id": B, "text": "два"})   # другой диалог, тот же получатель
        await _drain()
        assert len(bot.sent) == 1   # не чаще раза в DM_NOTIFY_INTERVAL_SECONDS на получателя

        online.add(A)
        await b.call("POST", "/api/dm/send", {"to_id": A, "text": "ответ"})
        await _drain()
        assert len(bot.sent) == 1   # у получателя живой /ws

        online.clear()
        await b.call("POST", "/api/dm/notify", {"enabled": False})
        await db.get_users().update_one({"telegram_id": B}, {"$unset": {"dm_notify_at": ""}})
        await a.call("POST", "/api/dm/send", {"to_id": B, "text": "три"})
        await _drain()
        assert len(bot.sent) == 1   # уведомления выключены
        await c.call("POST", "/api/dm/send", {"to_id": A, "text": "четыре"})
        await _drain()
        assert len(bot.sent) == 2 and bot.sent[1][0] == A
    run(body)
