"""In-process, per-user WebSocket events for the single FastAPI worker."""
from __future__ import annotations

import asyncio
import json
import logging
import time
from collections import OrderedDict, deque
from dataclasses import dataclass, field
from datetime import datetime, timezone
from threading import RLock
from urllib.parse import urlsplit

from fastapi import HTTPException, WebSocket, WebSocketDisconnect

import config
import trade_config as tc
from auth import validate_init_data

log = logging.getLogger("nomer-club.realtime")

AUTH_TIMEOUT_SECONDS = 10
CLIENT_IDLE_TIMEOUT_SECONDS = 60
MAX_MESSAGE_BYTES = 8 * 1024
CLIENT_RATE_WINDOW_SECONDS = 60
MAX_CLIENT_MESSAGES_PER_WINDOW = 60
SEND_TIMEOUT_SECONDS = 2
MAX_PENDING_EVENTS = 100
MAX_CONNECTIONS_PER_USER = 3

EVENT_TYPES = frozenset({"balance", "trade_incoming", "trade_update", "market_sold",
                         "dm_message", "dm_read"})   # dm_* — шаг 21


def event_message(event_type: str, payload: dict) -> dict:
    """Build a protocol message; only the known personal events (EVENT_TYPES) are allowed."""
    if event_type not in EVENT_TYPES or not isinstance(payload, dict):
        raise ValueError("Unsupported realtime event")
    return {**payload, "type": event_type}


def balance_payload(laurels: int, reason: str) -> dict:
    return {"laurels": int(laurels), "reason": str(reason)}


def trade_incoming_payload(trade_id: str, sender: dict, incoming_total: int) -> dict:
    return {"trade_id": str(trade_id), "from": dict(sender), "incoming_total": int(incoming_total)}


def trade_update_payload(trade_id: str, status: str, incoming_total: int) -> dict:
    return {"trade_id": str(trade_id), "status": str(status), "incoming_total": int(incoming_total)}


def market_sold_payload(plate: dict | None, price: int, kind: str = "plate",
                        car: dict | None = None) -> dict:
    """Продажа на рынке. kind — plate | car (шаг 18Б): у номера plate — карточка номера, у машины
    plate = null, а car = {uid, car_id, title, tier}. kind и car — только добавленные поля."""
    out = {"plate": dict(plate) if plate is not None else None, "price": int(price), "kind": kind}
    if car is not None:
        out["car"] = dict(car)
    return out


def dm_message_payload(message: dict, user: dict, counts: dict) -> dict:
    """Новое личное сообщение (шаг 21). user — собеседник (у отправителя — получатель),
    message.client_id — только у отправителя; counts — его непрочитанные после commit."""
    return {"message": dict(message), "user": dict(user),
            "unread_threads": int(counts.get("unread_threads", 0)),
            "unread_messages": int(counts.get("unread_messages", 0))}


def dm_read_payload(user_id: int, counts: dict) -> dict:
    """Диалог с user_id прочитан на одном из устройств игрока (шаг 21)."""
    return {"user_id": int(user_id),
            "unread_threads": int(counts.get("unread_threads", 0)),
            "unread_messages": int(counts.get("unread_messages", 0))}


@dataclass(slots=True, eq=False)
class _Connection:
    websocket: WebSocket
    connected_at: float = field(default_factory=time.monotonic)
    send_lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    ready: bool = False
    pending: deque[dict] = field(default_factory=deque)


class ConnectionManager:
    """Tracks at most three authenticated sockets per Telegram user."""

    def __init__(self, max_connections: int = MAX_CONNECTIONS_PER_USER):
        self.max_connections = max(1, int(max_connections))
        self._connections: dict[int, OrderedDict[int, _Connection]] = {}
        self._lock = RLock()

    def _snapshot(self, telegram_id: int) -> list[_Connection]:
        with self._lock:
            return list(self._connections.get(telegram_id, {}).values())

    def connection_count(self, telegram_id: int) -> int:
        with self._lock:
            return len(self._connections.get(telegram_id, {}))

    async def connect(self, telegram_id: int, websocket: WebSocket) -> _Connection:
        connection = _Connection(websocket)
        evicted: list[_Connection] = []
        with self._lock:
            sockets = self._connections.setdefault(telegram_id, OrderedDict())
            sockets[id(connection)] = connection
            while len(sockets) > self.max_connections:
                _, oldest = sockets.popitem(last=False)
                evicted.append(oldest)
            if not sockets:
                self._connections.pop(telegram_id, None)
        for old in evicted:
            await self._safe_close(old, code=1013, reason="Слишком много подключений")
        return connection

    async def disconnect(self, telegram_id: int, connection: _Connection) -> None:
        with self._lock:
            sockets = self._connections.get(telegram_id)
            if sockets is None:
                return
            sockets.pop(id(connection), None)
            if not sockets:
                self._connections.pop(telegram_id, None)

    async def _safe_close(self, connection: _Connection, code: int, reason: str) -> None:
        try:
            await asyncio.wait_for(
                connection.websocket.close(code=code, reason=reason),
                timeout=SEND_TIMEOUT_SECONDS,
            )
        except Exception:
            pass

    async def send_hello(self, telegram_id: int, connection: _Connection, message: dict) -> bool:
        """Send the snapshot before queued events so a just-authenticated socket is ordered."""
        try:
            async with connection.send_lock:
                await asyncio.wait_for(connection.websocket.send_json(message), SEND_TIMEOUT_SECONDS)
                while True:
                    with self._lock:
                        if connection.pending:
                            pending = list(connection.pending)
                            connection.pending.clear()
                        else:
                            connection.ready = True
                            return True
                    for event in pending:
                        await asyncio.wait_for(connection.websocket.send_json(event), SEND_TIMEOUT_SECONDS)
        except Exception:
            await self.disconnect(telegram_id, connection)
            return False

    async def send(self, connection: _Connection, message: dict) -> bool:
        async def send_locked() -> None:
            async with connection.send_lock:
                await connection.websocket.send_json(message)

        try:
            await asyncio.wait_for(send_locked(), SEND_TIMEOUT_SECONDS)
            return True
        except Exception:
            return False

    async def notify_user(self, telegram_id: int, event_type: str, payload: dict) -> None:
        """Best-effort personal delivery. A failed socket is removed without affecting peers."""
        try:
            message = event_message(event_type, payload)
            ready: list[_Connection] = []
            overflow: list[_Connection] = []
            with self._lock:
                for connection in self._connections.get(telegram_id, {}).values():
                    if connection.ready:
                        ready.append(connection)
                    elif len(connection.pending) < MAX_PENDING_EVENTS:
                        connection.pending.append(message)
                    else:
                        overflow.append(connection)
            for connection in overflow:
                await self.disconnect(telegram_id, connection)
                await self._safe_close(connection, 1013, "Слишком много событий")
            results = await asyncio.gather(
                *(self.send(connection, message) for connection in ready),
                return_exceptions=True,
            )
            for connection, result in zip(ready, results):
                if result is not True:
                    await self.disconnect(telegram_id, connection)
                    await self._safe_close(connection, 1011, "Ошибка доставки события")
        except Exception:
            log.exception("Не удалось отправить WebSocket-событие %s пользователю %s", event_type, telegram_id)

    async def close_all(self) -> None:
        with self._lock:
            connections = [conn for sockets in self._connections.values() for conn in sockets.values()]
            self._connections.clear()
        await asyncio.gather(
            *(self._safe_close(conn, 1001, "Сервер останавливается") for conn in connections),
            return_exceptions=True,
        )


manager = ConnectionManager()


async def notify_user(telegram_id: int, event_type: str, payload: dict) -> None:
    """Public best-effort delivery API; callers never receive transport exceptions."""
    await manager.notify_user(telegram_id, event_type, payload)


async def publish(telegram_id: int, event_type: str, payload: dict) -> None:
    """Safe helper for ordinary HTTP handlers and post-commit hooks."""
    try:
        await notify_user(telegram_id, event_type, payload)
    except Exception:
        log.exception("Не удалось опубликовать WebSocket-событие %s пользователю %s", event_type, telegram_id)


async def publish_balance(telegram_id: int, reason: str, laurels: int | None = None) -> None:
    try:
        if laurels is None:
            from db import get_users
            user = await get_users().find_one({"telegram_id": telegram_id}, {"laurels": 1})
            if user is None:
                return
            laurels = user.get("laurels")
        if laurels is None:
            return
        await publish(telegram_id, "balance", balance_payload(laurels, reason))
    except Exception:
        log.exception("Не удалось подготовить WebSocket-событие balance для пользователя %s", telegram_id)


async def publish_trade_incoming(telegram_id: int, trade_id: str, sender: dict,
                                incoming_total: int) -> None:
    await publish(telegram_id, "trade_incoming",
                  trade_incoming_payload(trade_id, sender, incoming_total))


async def publish_trade_update(trade_id: str, status: str, from_id: int, to_id: int) -> None:
    """Notify each participant with that user's current, non-expired incoming count."""
    try:
        from db import get_trades

        users = list(dict.fromkeys((from_id, to_id)))
        now = datetime.now(timezone.utc)
        counts = await asyncio.gather(*(
            get_trades().count_documents({
                "to_id": uid, "status": tc.STATUS_PENDING, "expires_at": {"$gt": now},
            }) for uid in users
        ), return_exceptions=True)
        await asyncio.gather(*(
            publish(uid, "trade_update", trade_update_payload(trade_id, status, count))
            for uid, count in zip(users, counts) if not isinstance(count, Exception)
        ), return_exceptions=True)
    except Exception:
        log.exception("Не удалось подготовить WebSocket-событие trade_update для %s", trade_id)


async def publish_market_sold(telegram_id: int, plate: dict, price: int) -> None:
    await publish(telegram_id, "market_sold", market_sold_payload(plate, price))


async def publish_car_sold(telegram_id: int, car: dict, price: int) -> None:
    """Машина продана на рынке (шаг 18Б): то же событие market_sold, kind = car."""
    await publish(telegram_id, "market_sold", market_sold_payload(None, price, kind="car", car=car))


async def publish_dm_message(telegram_id: int, message: dict, user: dict, counts: dict) -> None:
    await publish(telegram_id, "dm_message", dm_message_payload(message, user, counts))


async def publish_dm_read(telegram_id: int, user_id: int, counts: dict) -> None:
    await publish(telegram_id, "dm_read", dm_read_payload(user_id, counts))


async def build_hello(telegram_user: dict) -> dict:
    """Use the same profile and trade-summary DTO fields as their HTTP endpoints.
    Шаг 21: плюс непрочитанные личные сообщения dm_unread_threads / dm_unread_messages."""
    from routes.dm import unread_counts
    from routes.profile import get_me
    from routes.trades import trades_summary_data

    me = await get_me(telegram_user)
    message = {"type": "hello", **me}
    if not me.get("needs_registration"):
        message.update(await trades_summary_data(telegram_user["id"]))
        dm = await unread_counts(telegram_user["id"])
        message.update(dm_unread_threads=dm["unread_threads"], dm_unread_messages=dm["unread_messages"])
    return message


def _origin_mismatch(origin: str | None) -> bool:
    if not origin:
        return False
    try:
        configured = urlsplit(config.WEBAPP_URL)
        expected = f"{configured.scheme}://{configured.netloc}".rstrip("/")
        actual_parts = urlsplit(origin)
        actual = f"{actual_parts.scheme}://{actual_parts.netloc}".rstrip("/")
        return not expected or actual.casefold() != expected.casefold()
    except Exception:
        return True


def _rate_allowed(timestamps: deque[float], now: float) -> bool:
    while timestamps and now - timestamps[0] >= CLIENT_RATE_WINDOW_SECONDS:
        timestamps.popleft()
    if len(timestamps) >= MAX_CLIENT_MESSAGES_PER_WINDOW:
        return False
    timestamps.append(now)
    return True


async def _close_websocket(websocket: WebSocket, code: int, reason: str) -> None:
    try:
        await asyncio.wait_for(websocket.close(code=code, reason=reason), SEND_TIMEOUT_SECONDS)
    except Exception:
        pass


async def serve_websocket(websocket: WebSocket) -> None:
    """Authenticate the first frame, send a private snapshot, then accept ping only."""
    origin = websocket.headers.get("origin")
    if _origin_mismatch(origin):
        # Telegram WebView Origin varies across clients; valid initData remains authoritative.
        log.warning("WebSocket Origin не совпадает с WEBAPP_URL: %s; соединение проверит initData", origin)
    try:
        await websocket.accept()
    except Exception:
        return

    connection = None
    telegram_id = None
    timestamps: deque[float] = deque()
    try:
        try:
            raw = await asyncio.wait_for(websocket.receive_text(), AUTH_TIMEOUT_SECONDS)
        except asyncio.TimeoutError:
            await _close_websocket(websocket, 1008, "Требуется авторизация")
            return
        if len(raw.encode("utf-8")) > MAX_MESSAGE_BYTES:
            await _close_websocket(websocket, 1009, "Сообщение слишком большое")
            return
        if not _rate_allowed(timestamps, time.monotonic()):
            await _close_websocket(websocket, 1008, "Слишком много сообщений")
            return
        try:
            auth_message = json.loads(raw)
        except (json.JSONDecodeError, TypeError):
            auth_message = None
        if (not isinstance(auth_message, dict) or auth_message.get("type") != "auth"
                or not isinstance(auth_message.get("init_data"), str)
                or not auth_message["init_data"].strip()):
            await _close_websocket(websocket, 1008, "Требуется авторизация")
            return
        try:
            telegram_user = validate_init_data(auth_message["init_data"].strip())
        except HTTPException:
            await _close_websocket(websocket, 1008, "Авторизация не пройдена")
            return
        except Exception:
            log.exception("Ошибка проверки initData в WebSocket")
            await _close_websocket(websocket, 1008, "Авторизация не пройдена")
            return

        telegram_id = telegram_user["id"]
        connection = await manager.connect(telegram_id, websocket)
        hello = await build_hello(telegram_user)
        if not await manager.send_hello(telegram_id, connection, hello):
            await manager._safe_close(connection, 1011, "Не удалось отправить снимок")
            return

        while True:
            try:
                raw = await asyncio.wait_for(websocket.receive_text(), CLIENT_IDLE_TIMEOUT_SECONDS)
            except asyncio.TimeoutError:
                await _close_websocket(websocket, 1001, "Нет активности клиента")
                return
            if len(raw.encode("utf-8")) > MAX_MESSAGE_BYTES:
                await _close_websocket(websocket, 1009, "Сообщение слишком большое")
                return
            if not _rate_allowed(timestamps, time.monotonic()):
                await _close_websocket(websocket, 1008, "Слишком много сообщений")
                return
            try:
                message = json.loads(raw)
            except (json.JSONDecodeError, TypeError):
                message = None
            if not isinstance(message, dict) or message.get("type") != "ping":
                await _close_websocket(websocket, 1008, "Поддерживается только ping")
                return
            if not await manager.send(connection, {"type": "pong"}):
                await manager.disconnect(telegram_id, connection)
                await manager._safe_close(connection, 1011, "Ошибка отправки pong")
                return
    except WebSocketDisconnect:
        return
    except Exception:
        log.exception("Ошибка WebSocket-соединения пользователя %s", telegram_id)
        await _close_websocket(websocket, 1011, "Внутренняя ошибка")
    finally:
        if connection is not None and telegram_id is not None:
            await manager.disconnect(telegram_id, connection)


async def shutdown() -> None:
    await manager.close_all()
