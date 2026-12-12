import asyncio
import json

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

import services.realtime as realtime


class FakeSocket:
    def __init__(self):
        self.sent = []
        self.closed = None
        self.fail_send = False

    async def send_json(self, message):
        if self.fail_send:
            raise RuntimeError("socket is broken")
        self.sent.append(message)

    async def send_text(self, text):   # шаг 24: события идут готовым текстом; at не сравниваем
        msg = json.loads(text)
        msg.pop("at", None)
        await self.send_json(msg)

    async def close(self, code=1000, reason=""):
        self.closed = (code, reason)


def _no_at(message):
    """Шаг 24: у события есть at (время сервера, мс); в сравнениях формата его убираем."""
    out = dict(message)
    assert isinstance(out.pop("at"), int)
    return out


def test_event_payload_formats():
    assert realtime.event_message("balance", realtime.balance_payload(5, "referral_bonus", 30))["gained"] == 30
    assert _no_at(realtime.event_message("balance", realtime.balance_payload(175, "market_buy"))) == {
        "type": "balance", "laurels": 175, "reason": "market_buy",
    }
    assert _no_at(realtime.event_message(
        "trade_incoming",
        realtime.trade_incoming_payload("abc", {"id": 7, "nickname": "Driver"}, 2),
    )) == {
        "type": "trade_incoming", "trade_id": "abc",
        "from": {"id": 7, "nickname": "Driver"}, "incoming_total": 2,
    }
    assert _no_at(realtime.event_message("trade_update", realtime.trade_update_payload("abc", "accepted", 0))) == {
        "type": "trade_update", "trade_id": "abc", "status": "accepted", "incoming_total": 0,
    }
    assert _no_at(realtime.event_message(
        "market_sold", realtime.market_sold_payload({"id": "RU:A1", "display": "A1"}, 500),
    )) == {
        "type": "market_sold", "plate": {"id": "RU:A1", "display": "A1"}, "price": 500,
        "kind": "plate",
    }
    car = {"uid": "abcdefghij", "car_id": 1, "title": "ВАЗ", "tier": 1}
    assert _no_at(realtime.event_message(
        "market_sold", realtime.market_sold_payload(None, 700, kind="car", car=car),
    )) == {"type": "market_sold", "plate": None, "price": 700, "kind": "car", "car": car}


def test_connection_limit_evicts_oldest_and_disconnect_cleans_up():
    async def scenario():
        manager = realtime.ConnectionManager(max_connections=3)
        sockets = [FakeSocket() for _ in range(4)]
        connections = [await manager.connect(10, socket) for socket in sockets]
        assert manager.connection_count(10) == 3
        assert sockets[0].closed[0] == 1013
        await manager.disconnect(10, connections[1])
        assert manager.connection_count(10) == 2
        await manager.close_all()
        assert manager.connection_count(10) == 0

    asyncio.run(scenario())


def test_notify_without_subscribers_and_bad_socket_does_not_block_others():
    async def scenario():
        manager = realtime.ConnectionManager()
        await manager.notify_user(99, "balance", {"laurels": 1, "reason": "spin"})

        good, bad = FakeSocket(), FakeSocket()
        good_connection = await manager.connect(99, good)
        bad_connection = await manager.connect(99, bad)
        assert await manager.send_hello(99, good_connection, {"type": "hello"})
        assert await manager.send_hello(99, bad_connection, {"type": "hello"})
        bad.fail_send = True

        await manager.notify_user(99, "balance", {"laurels": 12, "reason": "car_sell"})
        await manager.drain()   # шаг 23: доставка — через очередь и задачу записи соединения

        assert good.sent[-1] == {"type": "balance", "laurels": 12, "reason": "car_sell"}
        assert manager.connection_count(99) == 1
        assert bad.closed[0] == 1011
        await manager.close_all()

    asyncio.run(scenario())


def _websocket_test_app(monkeypatch, user_id=77123):
    monkeypatch.setattr(realtime, "validate_init_data", lambda value: {"id": user_id, "username": "test"})

    async def hello(_telegram_user):
        return {"type": "hello", "needs_registration": False,
                "profile": {"laurels": 25}, "incoming_pending": 1, "notify_trades": True}

    monkeypatch.setattr(realtime, "build_hello", hello)
    app = FastAPI()
    app.websocket("/ws")(realtime.serve_websocket)

    @app.post("/_test/publish")
    async def publish_test_event():
        await realtime.notify_user(user_id, "balance", {"laurels": 30, "reason": "daily_bonus"})
        return {"ok": True}

    return app


def test_websocket_auth_hello_ping_and_notify_user_event(monkeypatch):
    user_id = 77123
    app = _websocket_test_app(monkeypatch, user_id)
    with TestClient(app) as client:
        with client.websocket_connect("/ws") as websocket:
            websocket.send_json({"type": "auth", "init_data": "signed-init-data"})
            hello = websocket.receive_json()
            # шаг 24: proto, conn (id соединения для X-WS-Conn) и at добавляет serve_websocket
            assert hello.pop("proto") == realtime.PROTO and len(hello.pop("conn")) >= 16
            assert isinstance(hello.pop("at"), int)
            assert hello == {
                "type": "hello", "needs_registration": False,
                "profile": {"laurels": 25}, "incoming_pending": 1, "notify_trades": True,
            }
            websocket.send_json({"type": "ping"})
            assert websocket.receive_json() == {"type": "pong"}
            assert client.post("/_test/publish").json() == {"ok": True}
            assert _no_at(websocket.receive_json()) == {
                "type": "balance", "laurels": 30, "reason": "daily_bonus",
            }
    assert realtime.manager.connection_count(user_id) == 0


def test_websocket_rejects_non_auth_first_message_without_hello(monkeypatch):
    app = _websocket_test_app(monkeypatch, 77124)
    with TestClient(app) as client:
        with client.websocket_connect("/ws") as websocket:
            websocket.send_json({"type": "ping"})
            with pytest.raises(WebSocketDisconnect) as exc:
                websocket.receive_json()
            assert exc.value.code == 1008
    assert realtime.manager.connection_count(77124) == 0


def test_websocket_rejects_invalid_init_data(monkeypatch):
    app = _websocket_test_app(monkeypatch, 77125)

    def reject(_value):
        raise HTTPException(401, "invalid initData")

    monkeypatch.setattr(realtime, "validate_init_data", reject)
    with TestClient(app) as client:
        with client.websocket_connect("/ws") as websocket:
            websocket.send_json({"type": "auth", "init_data": "invalid"})
            with pytest.raises(WebSocketDisconnect) as exc:
                websocket.receive_json()
            assert exc.value.code == 1008
    assert realtime.manager.connection_count(77125) == 0


def test_websocket_auth_timeout_and_input_size_limits(monkeypatch):
    app = _websocket_test_app(monkeypatch, 77126)
    monkeypatch.setattr(realtime, "AUTH_TIMEOUT_SECONDS", 0.01)
    with TestClient(app) as client:
        with client.websocket_connect("/ws") as websocket:
            with pytest.raises(WebSocketDisconnect) as exc:
                websocket.receive_json()
            assert exc.value.code == 1008

    app = _websocket_test_app(monkeypatch, 77127)
    monkeypatch.setattr(realtime, "MAX_MESSAGE_BYTES", 8)
    with TestClient(app) as client:
        with client.websocket_connect("/ws") as websocket:
            websocket.send_text(json.dumps({"type": "auth", "init_data": "x"}))
            with pytest.raises(WebSocketDisconnect) as exc:
                websocket.receive_json()
            assert exc.value.code == 1009


def test_websocket_ignores_no_unsupported_messages_and_enforces_message_rate(monkeypatch):
    app = _websocket_test_app(monkeypatch, 77128)
    with TestClient(app) as client:
        with client.websocket_connect("/ws") as websocket:
            websocket.send_json({"type": "auth", "init_data": "signed"})
            websocket.receive_json()
            websocket.send_json({"type": "subscribe", "user_id": 1})
            with pytest.raises(WebSocketDisconnect) as exc:
                websocket.receive_json()
            assert exc.value.code == 1008

    app = _websocket_test_app(monkeypatch, 77129)
    monkeypatch.setattr(realtime, "MAX_CLIENT_MESSAGES_PER_WINDOW", 2)
    with TestClient(app) as client:
        with client.websocket_connect("/ws") as websocket:
            websocket.send_json({"type": "auth", "init_data": "signed"})
            websocket.receive_json()
            websocket.send_json({"type": "ping"})
            assert websocket.receive_json() == {"type": "pong"}
            websocket.send_json({"type": "ping"})
            with pytest.raises(WebSocketDisconnect) as exc:
                websocket.receive_json()
            assert exc.value.code == 1008
