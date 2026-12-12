"""Шаг 24: sync своих данных, пачки рынков, duel_defended, X-WS-Conn и сериализация один раз.

Проверяется: склейка областей sync за окно, пропуск соединения-источника только у самого
игрока (чужой conn ничего не пропускает, own=False — без пропуска), игрок без /ws не копит
очередь; market_batch (окно, more, нет подписчиков, лот добавлен и закрыт в одном окне,
публичные поля), ограничение частоты duel_defended, middleware X-WS-Conn, одна сериализация."""
import asyncio
import json

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import duel_config as dc
import services.realtime as realtime


class FakeSocket:
    def __init__(self):
        self.sent = []
        self.texts = []

    async def send_json(self, message):
        self.sent.append(message)

    async def send_text(self, text):
        self.texts.append(text)
        self.sent.append(json.loads(text))

    async def close(self, code=1000, reason=""):
        pass


async def _ready(manager, uid, socket):
    conn = await manager.connect(uid, socket)
    assert await manager.send_hello(uid, conn, {"type": "hello"})
    return conn


@pytest.fixture
def mgr(monkeypatch):
    manager = realtime.ConnectionManager()
    monkeypatch.setattr(realtime, "manager", manager)
    monkeypatch.setattr(realtime, "sync_coalescer", realtime.SyncCoalescer(manager, window=60))
    monkeypatch.setattr(realtime, "market_batcher", realtime.MarketBatcher(manager, window=60, max_items=3))
    monkeypatch.setattr(realtime, "_duel_notified", {})
    return manager


def _events(socket, kind):
    return [m for m in socket.sent if m["type"] == kind]


def test_serialized_once_for_all_receivers():
    async def scenario():
        manager = realtime.ConnectionManager()
        a, b = FakeSocket(), FakeSocket()
        ca, cb = await _ready(manager, 1, a), await _ready(manager, 2, b)
        manager.set_topics(ca, ["market:plates"])
        manager.set_topics(cb, ["market:plates"])
        await manager.broadcast("market:plates", {"type": "market_batch", "x": 1})
        # Одна и та же строка лежит в обеих очередях до отправки
        assert ca.queue and ca.queue[0] is cb.queue[0] and isinstance(ca.queue[0], str)
        await manager.drain()
        assert a.texts == b.texts and json.loads(a.texts[0]) == {"type": "market_batch", "x": 1}
        await manager.close_all()

    asyncio.run(scenario())


def test_sync_coalesces_and_skips_origin_connection(mgr):
    async def scenario():
        phone, tablet = FakeSocket(), FakeSocket()
        c_phone = await _ready(mgr, 1, phone)
        await _ready(mgr, 1, tablet)
        token = realtime.ORIGIN_CONN.set(c_phone.conn_id)   # действие сделано с «телефона»
        try:
            realtime.publish_sync(1, ("plates",))
            realtime.publish_sync(1, ["cars", "plates", "bogus"])
        finally:
            realtime.ORIGIN_CONN.reset(token)
        realtime.publish_sync(1, ("profile",))   # без X-WS-Conn: всем соединениям
        await realtime.sync_coalescer.flush_all()
        await mgr.drain()
        assert [m["scopes"] for m in _events(tablet, "sync")] == [["cars", "plates", "profile"]]
        assert [m["scopes"] for m in _events(phone, "sync")] == [["profile"]]
        assert all(isinstance(m["at"], int) for m in _events(tablet, "sync"))
        await mgr.close_all()

    asyncio.run(scenario())


def test_foreign_conn_and_other_party_are_not_skipped(mgr):
    async def scenario():
        mine, theirs = FakeSocket(), FakeSocket()
        c_mine = await _ready(mgr, 1, mine)
        await _ready(mgr, 2, theirs)
        token = realtime.ORIGIN_CONN.set(c_mine.conn_id)
        try:
            # conn игрока 1 не принадлежит игроку 2: у игрока 2 ничего не пропускается
            realtime.publish_sync(2, ("trades",))
            # Вторая сторона сделки: own=False — источник не учитывается вовсе
            realtime.publish_sync(1, ("plates",), own=False)
        finally:
            realtime.ORIGIN_CONN.reset(token)
        await realtime.sync_coalescer.flush_all()
        await mgr.drain()
        assert [m["scopes"] for m in _events(theirs, "sync")] == [["trades"]]
        assert [m["scopes"] for m in _events(mine, "sync")] == [["plates"]]
        await mgr.close_all()

    asyncio.run(scenario())


def test_sync_without_connections_keeps_nothing(mgr):
    async def scenario():
        realtime.publish_sync(42, ("plates",))
        assert realtime.sync_coalescer._pending == {} and realtime.sync_coalescer._tasks == {}

    asyncio.run(scenario())


def test_sync_window_sends_one_event():
    async def scenario():
        manager = realtime.ConnectionManager()
        socket = FakeSocket()
        await _ready(manager, 1, socket)
        coalescer = realtime.SyncCoalescer(manager, window=0.02)
        coalescer.add(1, ("plates",))
        coalescer.add(1, ("cars",))
        await asyncio.sleep(0.1)
        await manager.drain()
        assert [m["scopes"] for m in _events(socket, "sync")] == [["cars", "plates"]]
        await manager.close_all()

    asyncio.run(scenario())


def _lot(i, **extra):
    return {"id": f"L{i}", "price": 100 + i, "is_mine": True, "is_favorite": True, **extra}


def test_market_batch_window_more_and_dedupe(mgr):
    async def scenario():
        socket = FakeSocket()
        conn = await _ready(mgr, 1, socket)
        realtime.publish_market_added("plates", _lot(0))   # нет подписчиков — не копится
        assert realtime.market_batcher._buffers == {}
        mgr.set_topics(conn, ["market:plates"])
        for i in range(1, 6):
            realtime.publish_market_added("plates", _lot(i, key="A00%d" % i))
        realtime.publish_market_removed("plates", "L2", "sold")        # появился и продан в окне
        realtime.publish_market_removed("plates", "X9", "cancelled")
        realtime.publish_market_removed("plates", "X9", "cancelled")   # повтор — одна запись
        await realtime.market_batcher.flush_all()
        await mgr.drain()
        (batch,) = _events(socket, "market_batch")
        assert batch["market"] == "plates" and isinstance(batch["at"], int)
        assert [a["id"] for a in batch["added"]] == ["L1", "L3", "L4"] and batch["more"] is True
        assert batch["removed"] == [{"id": "L2", "reason": "sold"}, {"id": "X9", "reason": "cancelled"}]
        # Личные поля смотрящего не уходят в общую ленту
        assert all("is_mine" not in a and "is_favorite" not in a for a in batch["added"])
        await mgr.close_all()

    asyncio.run(scenario())


def test_market_topics_are_separate_and_reasons_checked(mgr):
    async def scenario():
        plates, cars = FakeSocket(), FakeSocket()
        cp, cc_ = await _ready(mgr, 1, plates), await _ready(mgr, 2, cars)
        mgr.set_topics(cp, ["market:plates"])
        mgr.set_topics(cc_, ["market:cars"])
        realtime.publish_market_removed("cars", "C1", "removed")
        realtime.publish_market_removed("cars", "C2", "stolen")   # неизвестная причина — не публикуется
        await realtime.market_batcher.flush_all()
        await mgr.drain()
        assert _events(plates, "market_batch") == []
        (batch,) = _events(cars, "market_batch")
        assert batch["removed"] == [{"id": "C1", "reason": "removed"}] and batch["added"] == []
        await mgr.close_all()

    asyncio.run(scenario())


def test_duel_defended_rate_limit_and_offline(mgr, monkeypatch):
    async def scenario():
        attacker = {"id": 7, "nickname": "Racer", "avatar": "car", "look": None}
        await realtime.publish_duel_defended(5, "d0", attacker, True)   # защитник не в сети
        assert realtime._duel_notified == {}                            # лимит не потрачен
        socket = FakeSocket()
        await _ready(mgr, 5, socket)
        await realtime.publish_duel_defended(5, "d1", attacker, True)
        await realtime.publish_duel_defended(5, "d2", attacker, False)  # в пределах окна — нет
        await mgr.drain()
        events = _events(socket, "duel_defended")
        assert len(events) == 1
        assert events[0]["duel_id"] == "d1" and events[0]["won"] is True
        assert events[0]["attacker"] == attacker
        monkeypatch.setattr(dc, "DUEL_DEFENDED_NOTIFY_SECONDS", 0)
        await realtime.publish_duel_defended(5, "d3", attacker, False)
        await mgr.drain()
        assert [e["duel_id"] for e in _events(socket, "duel_defended")] == ["d1", "d3"]
        await mgr.close_all()

    asyncio.run(scenario())


def test_balance_gained_and_no_db_read_without_connections(mgr):
    async def scenario():
        # Без соединений publish_balance не ходит в базу (laurels=None потребовал бы чтения)
        await realtime.publish_balance(9, "referral_bonus", gained=30)
        socket = FakeSocket()
        await _ready(mgr, 9, socket)
        await realtime.publish_balance(9, "referral_bonus", 130, gained=30)
        await mgr.drain()
        (event,) = _events(socket, "balance")
        assert event["laurels"] == 130 and event["gained"] == 30 and event["reason"] == "referral_bonus"
        await mgr.close_all()

    asyncio.run(scenario())


def test_origin_middleware_reads_header_only_during_request():
    app = FastAPI()
    app.add_middleware(realtime.OriginConnMiddleware)

    @app.get("/who")
    async def who():
        return {"conn": realtime.ORIGIN_CONN.get()}

    with TestClient(app) as client:
        assert client.get("/who", headers={"X-WS-Conn": "abc123"}).json() == {"conn": "abc123"}
        assert client.get("/who", headers={"X-WS-Conn": "x" * 33}).json() == {"conn": None}
        assert client.get("/who").json() == {"conn": None}
    assert realtime.ORIGIN_CONN.get() is None


def test_conn_ids_are_unique_and_known_only_to_owner():
    async def scenario():
        manager = realtime.ConnectionManager()
        c1 = await _ready(manager, 1, FakeSocket())
        c2 = await _ready(manager, 1, FakeSocket())
        c3 = await _ready(manager, 2, FakeSocket())
        assert len({c1.conn_id, c2.conn_id, c3.conn_id}) == 3
        assert manager.connection_ids(1) == {c1.conn_id, c2.conn_id}
        assert manager.connection_ids(2) == {c3.conn_id}
        await manager.close_all()

    asyncio.run(scenario())
