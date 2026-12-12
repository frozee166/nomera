"""In-process, per-user WebSocket events for the single FastAPI worker.

Шаг 23: у каждого соединения своя очередь и задача записи; темы подписки ({"type": "sub",
"topics": [...]}, только ALLOWED_TOPICS — сейчас chat:global) и пачки сообщений чата chat_batch
раз в CHAT_BATCH_WINDOW_SECONDS. Несколько worker — нужен общий канал (Redis pub/sub), см. docs/api.md."""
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

import chat_config as cc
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
MAX_TOPICS_PER_CONNECTION = 4
# Темы подписки (шаг 23): только публичные ленты; подписка не даёт доступа к приватным данным
ALLOWED_TOPICS = frozenset(cc.CHAT_TOPICS)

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


def chat_batch_message(room: str, messages: list[dict], deleted: list[str], more: bool) -> dict:
    """Пачка живых сообщений комнаты чата (шаг 23): новые (по порядку), удалённые id и more —
    в окне было больше CHAT_BATCH_MAX сообщений, остальное клиент догружает по after."""
    return {"type": "chat_batch", "room": str(room), "messages": [dict(m) for m in messages],
            "deleted": [str(i) for i in deleted], "more": bool(more)}


def chat_settings_message(settings: dict) -> dict:
    """Админ сменил настройки чата (шаг 23): «только чтение» и пауза — сразу у открытых чатов."""
    return {"type": "chat_settings", "read_only": bool(settings.get("read_only")),
            "slow_seconds": int(settings.get("slow_seconds") or 0)}


@dataclass(slots=True, eq=False)
class _Connection:
    """Соединение: своя очередь исходящих (не больше MAX_PENDING_EVENTS) и своя задача записи
    (шаг 23). publish только кладёт в очередь и не ждёт сеть: медленный клиент никого не тормозит,
    переполнение очереди закрывает его соединение (1013), клиент переподключится и получит hello."""
    websocket: WebSocket
    telegram_id: int = 0
    connected_at: float = field(default_factory=time.monotonic)
    send_lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    ready: bool = False
    closed: bool = False
    queue: deque[dict] = field(default_factory=deque)
    wakeup: asyncio.Event = field(default_factory=asyncio.Event)
    idle: asyncio.Event = field(default_factory=asyncio.Event)
    writer: asyncio.Task | None = None
    topics: set[str] = field(default_factory=set)


class ConnectionManager:
    """Tracks at most three authenticated sockets per Telegram user and topic subscriptions."""

    def __init__(self, max_connections: int = MAX_CONNECTIONS_PER_USER):
        self.max_connections = max(1, int(max_connections))
        self._connections: dict[int, OrderedDict[int, _Connection]] = {}
        self._topics: dict[str, set[_Connection]] = {}
        self._lock = RLock()

    def _snapshot(self, telegram_id: int) -> list[_Connection]:
        with self._lock:
            return list(self._connections.get(telegram_id, {}).values())

    def connection_count(self, telegram_id: int) -> int:
        with self._lock:
            return len(self._connections.get(telegram_id, {}))

    def subscriber_count(self, topic: str) -> int:
        with self._lock:
            return len(self._topics.get(topic, ()))

    async def connect(self, telegram_id: int, websocket: WebSocket) -> _Connection:
        connection = _Connection(websocket, telegram_id=telegram_id)
        connection.idle.set()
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
            self._forget(old)
            await self._safe_close(old, code=1013, reason="Слишком много подключений")
        return connection

    def _forget(self, connection: _Connection) -> None:
        """Убрать соединение из тем, очистить очередь и остановить задачу записи."""
        with self._lock:
            connection.closed = True
            for topic in connection.topics:
                subs = self._topics.get(topic)
                if subs is not None:
                    subs.discard(connection)
                    if not subs:
                        self._topics.pop(topic, None)
            connection.topics.clear()
            connection.queue.clear()
        connection.idle.set()
        connection.wakeup.set()
        writer = connection.writer
        if writer is not None and writer is not asyncio.current_task() and not writer.done():
            writer.cancel()

    async def disconnect(self, telegram_id: int, connection: _Connection) -> None:
        with self._lock:
            sockets = self._connections.get(telegram_id)
            if sockets is not None:
                sockets.pop(id(connection), None)
                if not sockets:
                    self._connections.pop(telegram_id, None)
        self._forget(connection)

    def set_topics(self, connection: _Connection, topics) -> list[str]:
        """Заменить набор тем соединения (шаг 23). Неизвестные темы молча отбрасываются,
        больше MAX_TOPICS_PER_CONNECTION — лишние тоже. Возвращает принятые темы."""
        wanted: list[str] = []
        for topic in topics:
            if isinstance(topic, str) and topic in ALLOWED_TOPICS and topic not in wanted:
                wanted.append(topic)
            if len(wanted) >= MAX_TOPICS_PER_CONNECTION:
                break
        with self._lock:
            if connection.closed:
                return []
            for topic in connection.topics - set(wanted):
                subs = self._topics.get(topic)
                if subs is not None:
                    subs.discard(connection)
                    if not subs:
                        self._topics.pop(topic, None)
            for topic in wanted:
                self._topics.setdefault(topic, set()).add(connection)
            connection.topics = set(wanted)
        return wanted

    async def _safe_close(self, connection: _Connection, code: int, reason: str) -> None:
        try:
            await asyncio.wait_for(
                connection.websocket.close(code=code, reason=reason),
                timeout=SEND_TIMEOUT_SECONDS,
            )
        except Exception:
            pass

    async def send_hello(self, telegram_id: int, connection: _Connection, message: dict) -> bool:
        """Send the snapshot before queued events so a just-authenticated socket is ordered.
        Шаг 23: события, пришедшие до снимка, ждут в очереди; после снимка запускается задача записи."""
        try:
            async with connection.send_lock:
                await asyncio.wait_for(connection.websocket.send_json(message), SEND_TIMEOUT_SECONDS)
        except Exception:
            await self.disconnect(telegram_id, connection)
            return False
        with self._lock:
            if connection.closed:
                return False
            connection.ready = True
            connection.writer = asyncio.create_task(self._writer(connection))
        return True

    async def _writer(self, connection: _Connection) -> None:
        """Задача записи соединения: шлёт очередь по порядку; ошибка или таймаут — закрытие 1011."""
        try:
            while not connection.closed:
                with self._lock:
                    message = connection.queue.popleft() if connection.queue else None
                    if message is None:
                        connection.idle.set()
                        connection.wakeup.clear()
                if message is None:
                    await connection.wakeup.wait()
                    continue
                if not await self.send(connection, message):
                    await self.disconnect(connection.telegram_id, connection)
                    await self._safe_close(connection, 1011, "Ошибка доставки события")
                    return
        except asyncio.CancelledError:
            pass
        finally:
            connection.idle.set()

    def _enqueue(self, connection: _Connection, message: dict) -> bool:
        """Положить сообщение в очередь соединения; False — очередь переполнена."""
        with self._lock:
            if connection.closed:
                return True
            if len(connection.queue) >= MAX_PENDING_EVENTS:
                return False
            connection.queue.append(message)
            connection.idle.clear()
            connection.wakeup.set()
        return True

    async def _deliver(self, connections: list[_Connection], message: dict) -> None:
        overflow = [c for c in connections if not self._enqueue(c, message)]
        for connection in overflow:
            await self.disconnect(connection.telegram_id, connection)
            await self._safe_close(connection, 1013, "Слишком много событий")

    async def drain(self, timeout: float = 2.0) -> None:
        """Дождаться, пока очереди готовых соединений опустеют (для тестов и остановки)."""
        with self._lock:
            live = [c for sockets in self._connections.values() for c in sockets.values()
                    if c.ready and not c.closed]
        if live:
            try:
                await asyncio.wait_for(asyncio.gather(*(c.idle.wait() for c in live)), timeout)
            except asyncio.TimeoutError:
                pass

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
            await self._deliver(self._snapshot(telegram_id), message)
        except Exception:
            log.exception("Не удалось отправить WebSocket-событие %s пользователю %s", event_type, telegram_id)

    async def broadcast(self, topic: str, message: dict) -> None:
        """Сообщение всем подписчикам темы (шаг 23); только в очереди, без ожидания сети."""
        try:
            with self._lock:
                connections = list(self._topics.get(topic, ()))
            await self._deliver(connections, message)
        except Exception:
            log.exception("Не удалось разослать WebSocket-сообщение теме %s", topic)

    async def close_all(self) -> None:
        with self._lock:
            connections = [conn for sockets in self._connections.values() for conn in sockets.values()]
            self._connections.clear()
        for conn in connections:
            self._forget(conn)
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


class ChatBatcher:
    """Копит живые сообщения и удаления комнат чата и раз в window секунд шлёт подписчикам темы
    одну пачку chat_batch (шаг 23): при потоке сообщений у клиента не больше ~4 пачек в секунду."""

    def __init__(self, mgr: ConnectionManager, window: float = cc.CHAT_BATCH_WINDOW_SECONDS,
                 max_items: int = cc.CHAT_BATCH_MAX):
        self.manager = mgr
        self.window = window
        self.max_items = max_items
        self._buffers: dict[str, dict] = {}
        self._tasks: dict[str, asyncio.Task] = {}

    def add(self, room: str, message: dict | None = None, deleted: str | None = None) -> None:
        buf = self._buffers.setdefault(room, {"messages": [], "deleted": []})
        if message is not None:
            buf["messages"].append(message)
        if deleted is not None:
            buf["deleted"].append(deleted)
        if room not in self._tasks:
            self._tasks[room] = asyncio.create_task(self._flush_later(room))

    async def _flush_later(self, room: str) -> None:
        try:
            await asyncio.sleep(self.window)
        finally:
            self._tasks.pop(room, None)
        await self.flush(room)

    async def flush(self, room: str) -> None:
        buf = self._buffers.pop(room, None)
        if not buf or (not buf["messages"] and not buf["deleted"]):
            return
        if self.manager.subscriber_count(cc.topic(room)) == 0:
            return
        msgs = buf["messages"]
        message = chat_batch_message(room, msgs[:self.max_items], buf["deleted"][:cc.CHAT_BATCH_DELETED_MAX],
                                     more=len(msgs) > self.max_items)
        await self.manager.broadcast(cc.topic(room), message)

    async def flush_all(self) -> None:
        for task in list(self._tasks.values()):
            task.cancel()
        self._tasks.clear()
        for room in list(self._buffers):
            await self.flush(room)


chat_batcher = ChatBatcher(manager)


def publish_chat_message(room: str, message: dict) -> None:
    """Новое сообщение чата (после commit): попадёт в ближайшую пачку chat_batch."""
    try:
        chat_batcher.add(room, message=message)
    except Exception:
        log.exception("Не удалось поставить сообщение чата в пачку")


def publish_chat_deleted(room: str, message_id: str) -> None:
    """Админ удалил сообщение (после commit): id попадёт в ближайшую пачку chat_batch."""
    try:
        chat_batcher.add(room, deleted=message_id)
    except Exception:
        log.exception("Не удалось поставить удаление сообщения чата в пачку")


async def publish_chat_settings(settings: dict) -> None:
    """Новые настройки чата — сразу всем, у кого открыт чат (любая комната)."""
    message = chat_settings_message(settings)
    for topic in cc.CHAT_TOPICS:
        await manager.broadcast(topic, message)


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
    """Authenticate the first frame, send a private snapshot, then accept ping and sub (шаг 23)."""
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
            mtype = message.get("type") if isinstance(message, dict) else None
            if mtype == "sub" and isinstance(message.get("topics"), list):
                # Шаг 23: набор тем заменяется целиком; [] — отписка от всех
                accepted = manager.set_topics(connection, message["topics"][:MAX_TOPICS_PER_CONNECTION * 4])
                if not await manager.send(connection, {"type": "subbed", "topics": accepted}):
                    await manager.disconnect(telegram_id, connection)
                    await manager._safe_close(connection, 1011, "Ошибка отправки ответа")
                    return
                continue
            if mtype != "ping":
                await _close_websocket(websocket, 1008, "Поддерживаются только ping и sub")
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
    await chat_batcher.flush_all()
    await manager.close_all()
