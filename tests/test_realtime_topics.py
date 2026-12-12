"""Шаг 23: темы подписки /ws, очереди соединений и пачки сообщений чата chat_batch.

Проверяется: белый список тем и предел на соединение, замена и сброс подписки, очистка при
отключении, рассылка только подписчикам, медленный клиент (переполнение очереди — 1013) не мешает
остальным, пачки (порядок, удаления, more, окно), sub по настоящему /ws, приватность пачки."""
import asyncio
import json
from datetime import datetime, timezone

import pytest
from bson import ObjectId
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

import chat_config as cc
import services.realtime as realtime

TOPIC = cc.topic("global")


class FakeSocket:
    def __init__(self, block=False):
        self.sent = []
        self.closed = None
        self.block = block

    async def send_json(self, message):
        if self.block and self.sent:
            await asyncio.Event().wait()   # после hello никогда не дождётся: «медленный» клиент
        self.sent.append(message)

    async def send_text(self, text):   # шаг 24: события идут готовым текстом; at не сравниваем
        msg = json.loads(text)
        msg.pop("at", None)
        await self.send_json(msg)

    async def close(self, code=1000, reason=""):
        self.closed = (code, reason)


async def _ready(manager, uid, socket):
    conn = await manager.connect(uid, socket)
    assert await manager.send_hello(uid, conn, {"type": "hello"})
    return conn


def test_topics_allowlist_limit_replace_and_cleanup():
    async def scenario():
        manager = realtime.ConnectionManager()
        conn = await _ready(manager, 1, FakeSocket())
        assert manager.set_topics(conn, [TOPIC, "user:2", 5, TOPIC]) == [TOPIC]
        # шаг 24: темы рынков разрешены, чужие и приватные — нет
        assert manager.set_topics(conn, ["market:cars", "market:plates", "market:x"]) == ["market:cars", "market:plates"]
        assert manager.set_topics(conn, [TOPIC]) == [TOPIC]
        assert manager.subscriber_count(TOPIC) == 1
        assert manager.set_topics(conn, []) == []
        assert manager.subscriber_count(TOPIC) == 0
        manager.set_topics(conn, [TOPIC])
        await manager.disconnect(1, conn)
        assert manager.subscriber_count(TOPIC) == 0
        assert manager.set_topics(conn, [TOPIC]) == []   # закрытое соединение не подписывается
        await manager.close_all()

    asyncio.run(scenario())


def test_topic_limit_per_connection(monkeypatch):
    async def scenario():
        monkeypatch.setattr(realtime, "ALLOWED_TOPICS", frozenset({"a", "b", "c", "d", "e"}))
        manager = realtime.ConnectionManager()
        conn = await _ready(manager, 1, FakeSocket())
        assert manager.set_topics(conn, ["a", "b", "c", "d", "e"]) == ["a", "b", "c", "d"]
        await manager.close_all()

    asyncio.run(scenario())


def test_broadcast_only_to_subscribers_and_slow_client_is_dropped(monkeypatch):
    async def scenario():
        monkeypatch.setattr(realtime, "MAX_PENDING_EVENTS", 3)
        manager = realtime.ConnectionManager()
        fast, slow, other = FakeSocket(), FakeSocket(block=True), FakeSocket()
        c_fast = await _ready(manager, 1, fast)
        c_slow = await _ready(manager, 2, slow)
        await _ready(manager, 3, other)
        manager.set_topics(c_fast, [TOPIC])
        manager.set_topics(c_slow, [TOPIC])
        for i in range(6):
            await manager.broadcast(TOPIC, {"type": "chat_batch", "n": i})
            await asyncio.sleep(0.01)   # быстрый клиент успевает отправить, медленный копит очередь
        await manager.drain(timeout=0.5)
        assert [m["n"] for m in fast.sent[1:]] == list(range(6))   # [0] — hello
        assert other.sent == [{"type": "hello"}]                   # не подписан
        assert slow.closed[0] == 1013 and manager.connection_count(2) == 0
        assert manager.subscriber_count(TOPIC) == 1
        await manager.close_all()

    asyncio.run(scenario())


def test_events_before_hello_wait_in_queue_and_keep_order():
    async def scenario():
        manager = realtime.ConnectionManager()
        socket = FakeSocket()
        conn = await manager.connect(5, socket)
        await manager.notify_user(5, "balance", {"laurels": 1, "reason": "a"})
        await manager.notify_user(5, "balance", {"laurels": 2, "reason": "b"})
        assert socket.sent == []
        assert await manager.send_hello(5, conn, {"type": "hello"})
        await manager.drain()
        assert [m.get("laurels") for m in socket.sent] == [None, 1, 2]
        await manager.close_all()

    asyncio.run(scenario())


def _msg(i, from_id=1):
    return {"id": str(ObjectId()), "room": "global", "from_id": from_id, "text": f"m{i}"}


def test_batcher_groups_messages_and_deletions(monkeypatch):
    async def scenario():
        manager = realtime.ConnectionManager()
        socket = FakeSocket()
        conn = await _ready(manager, 1, socket)
        batcher = realtime.ChatBatcher(manager, window=60, max_items=3)
        batcher.add("global", message=_msg(1))
        # Нет подписчиков — пачка не строится и не шлётся
        await batcher.flush("global")
        await manager.drain()
        assert socket.sent == [{"type": "hello"}]

        manager.set_topics(conn, [TOPIC])
        msgs = [_msg(i) for i in range(5)]
        for m in msgs:
            batcher.add("global", message=m)
        batcher.add("global", deleted="abc")
        await batcher.flush_all()
        await manager.drain()
        batch = socket.sent[-1]
        assert batch["type"] == "chat_batch" and batch["room"] == "global"
        assert [m["text"] for m in batch["messages"]] == ["m0", "m1", "m2"]
        assert batch["deleted"] == ["abc"] and batch["more"] is True
        assert len(socket.sent) == 2
        await manager.close_all()

    asyncio.run(scenario())


def test_batcher_window_sends_one_batch():
    async def scenario():
        manager = realtime.ConnectionManager()
        socket = FakeSocket()
        conn = await _ready(manager, 1, socket)
        manager.set_topics(conn, [TOPIC])
        batcher = realtime.ChatBatcher(manager, window=0.02)
        for i in range(4):
            batcher.add("global", message=_msg(i))
        await asyncio.sleep(0.1)
        await manager.drain()
        batches = [m for m in socket.sent if m["type"] == "chat_batch"]
        assert len(batches) == 1 and len(batches[0]["messages"]) == 4 and batches[0]["more"] is False
        batcher.add("global", deleted="x")
        await asyncio.sleep(0.1)
        await manager.drain()
        assert socket.sent[-1]["deleted"] == ["x"] and socket.sent[-1]["messages"] == []
        await manager.close_all()

    asyncio.run(scenario())


def test_chat_settings_message_shape():
    msg = realtime.chat_settings_message({"read_only": True, "slow_seconds": 10})
    assert isinstance(msg.pop("at"), int)   # шаг 24: время сервера
    assert msg == {"type": "chat_settings", "read_only": True, "slow_seconds": 10}


def test_live_message_has_no_client_id_or_private_fields():
    from routes.chat import public_message
    now = datetime(2026, 12, 12, tzinfo=timezone.utc)
    doc = {"_id": ObjectId(), "room": "global", "from_id": 7, "text": "Привет", "created_at": now,
           "client_id": "secret-client-id", "deleted_by": 1}
    person = {"telegram_id": 7, "nickname": "Racer", "xp": 300, "laurels": 999, "muted_until": now,
              "chat_seen": {"global": {}}}
    live = public_message(doc, None, {7: person}, now)
    own = public_message(doc, 7, {7: person}, now)
    assert "client_id" not in live and own["client_id"] == "secret-client-id"
    assert public_message(doc, 8, {7: person}, now).get("client_id") is None
    assert set(live) == {"id", "room", "from_id", "text", "created_at", "cursor", "user"}
    assert set(live["user"]) == {"id", "nickname", "avatar", "look", "level", "vip"}
    assert live["user"]["level"] == 3
    batch = realtime.chat_batch_message("global", [live], [], False)
    flat = repr(batch)
    for private in ("laurels", "muted_until", "chat_seen", "client_id", "deleted_by"):
        assert private not in flat


def _ws_app(monkeypatch, user_id):
    monkeypatch.setattr(realtime, "validate_init_data", lambda value: {"id": user_id})

    async def hello(_telegram_user):
        return {"type": "hello"}

    monkeypatch.setattr(realtime, "build_hello", hello)
    app = FastAPI()
    app.websocket("/ws")(realtime.serve_websocket)

    @app.post("/_test/chat")
    async def publish_chat():
        realtime.publish_chat_message("global", {"id": "1", "room": "global", "from_id": 9, "text": "hi"})
        await realtime.chat_batcher.flush_all()
        return {"ok": True}

    return app


def test_websocket_sub_receives_chat_batch_and_rejects_bad_sub(monkeypatch):
    app = _ws_app(monkeypatch, 77201)
    with TestClient(app) as client:
        with client.websocket_connect("/ws") as ws:
            ws.send_json({"type": "auth", "init_data": "signed"})
            hello = ws.receive_json()
            assert hello["type"] == "hello" and hello["proto"] == realtime.PROTO and hello["conn"]
            ws.send_json({"type": "sub", "topics": [TOPIC, "market:plates", "dm:1"]})
            assert ws.receive_json() == {"type": "subbed", "topics": [TOPIC, "market:plates"]}
            assert client.post("/_test/chat").json() == {"ok": True}
            batch = ws.receive_json()
            assert batch["type"] == "chat_batch" and batch["messages"][0]["text"] == "hi"
            ws.send_json({"type": "sub", "topics": []})
            assert ws.receive_json() == {"type": "subbed", "topics": []}
            ws.send_json({"type": "ping"})
            assert ws.receive_json() == {"type": "pong"}
            ws.send_json({"type": "sub", "topics": "chat:global"})   # не список — нарушение протокола
            with pytest.raises(WebSocketDisconnect) as exc:
                ws.receive_json()
            assert exc.value.code == 1008
    assert realtime.manager.subscriber_count(TOPIC) == 0
    assert realtime.manager.connection_count(77201) == 0
