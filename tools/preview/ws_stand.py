"""Шаг 24: /ws стенда на стандартной библиотеке — только по выбору (?ws=on или ?ws=drop).

Без выбора стенд отвечает на /ws 404, как раньше: клиент живёт на HTTP и опросах.
?ws=on   — рукопожатие RFC 6455, auth → hello (proto 2, conn, at), ping → pong, sub → subbed.
?ws=drop — то же, но соединение рвётся без кадра закрытия через DROP_AFTER секунд после hello:
           проверка переподключения и повторного hello. ?ws=off — сброс выбора.
События шлёт GET /__ws/emit?name=<шаблон>[&scopes=plates,cars][&count=N] (шаблоны — ws_templates.py):
личные — всем соединениям стенда, пачки market_batch / chat_batch — только подписчикам темы.
Ничего не проверяет по-настоящему: initData стенда не подписан, игрок один."""
from __future__ import annotations

import base64
import hashlib
import json
import secrets
import socket
import struct
import threading
import time

WS_MODES = frozenset({"on", "drop"})
DROP_AFTER = 6.0
PROTO = 2
TOPICS = frozenset({"chat:global", "market:plates", "market:cars"})
MAX_TOPICS = 4
_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"

_clients: set["_Client"] = set()
_lock = threading.Lock()


class _Client:
    def __init__(self, sock: socket.socket):
        self.sock = sock
        self.send_lock = threading.Lock()
        self.topics: set[str] = set()
        self.conn = secrets.token_urlsafe(12)
        self.ready = False

    def send(self, message: dict) -> bool:
        data = json.dumps(message, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        return self.frame(0x1, data)

    def frame(self, opcode: int, data: bytes) -> bool:
        n = len(data)
        if n < 126:
            head = struct.pack("!BB", 0x80 | opcode, n)
        elif n < 65536:
            head = struct.pack("!BBH", 0x80 | opcode, 126, n)
        else:
            head = struct.pack("!BBQ", 0x80 | opcode, 127, n)
        try:
            with self.send_lock:
                self.sock.sendall(head + data)
            return True
        except OSError:
            return False

    def drop(self) -> None:
        """Обрыв без кадра закрытия: у клиента close с кодом 1006."""
        try:
            self.sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass


def now_ms() -> int:
    return int(time.time() * 1000)


def _recv_exact(sock: socket.socket, n: int) -> bytes | None:
    buf = b""
    while len(buf) < n:
        try:
            chunk = sock.recv(n - len(buf))
        except OSError:
            return None
        if not chunk:
            return None
        buf += chunk
    return buf


def _read_frame(sock: socket.socket) -> tuple[int, bytes] | None:
    head = _recv_exact(sock, 2)
    if head is None:
        return None
    opcode, size = head[0] & 0x0F, head[1] & 0x7F
    masked = head[1] & 0x80
    if size == 126:
        ext = _recv_exact(sock, 2)
        size = struct.unpack("!H", ext)[0] if ext else None
    elif size == 127:
        ext = _recv_exact(sock, 8)
        size = struct.unpack("!Q", ext)[0] if ext else None
    if size is None or size > 64 * 1024:
        return None
    mask = _recv_exact(sock, 4) if masked else b"\0\0\0\0"
    data = _recv_exact(sock, size) if size else b""
    if mask is None or data is None:
        return None
    return opcode, bytes(b ^ mask[i % 4] for i, b in enumerate(data))


def serve(handler, mode: str, hello) -> None:
    """Принять /ws в обработчике стенда. hello() — снимок как realtime.build_hello."""
    key = handler.headers.get("Sec-WebSocket-Key", "")
    if mode not in WS_MODES or handler.headers.get("Upgrade", "").lower() != "websocket" or not key:
        handler._json({"error": "Не найдено (стенд: /ws включается ?ws=on или ?ws=drop)"}, 404)
        return
    accept = base64.b64encode(hashlib.sha1((key + _GUID).encode()).digest()).decode()
    handler._response_started = True
    handler.send_response(101, "Switching Protocols")
    handler.send_header("Upgrade", "websocket")
    handler.send_header("Connection", "Upgrade")
    handler.send_header("Sec-WebSocket-Accept", accept)
    handler.end_headers()
    handler.wfile.flush()
    handler.close_connection = True
    client = _Client(handler.connection)
    handler.connection.settimeout(None)
    timer = None
    try:
        while True:
            got = _read_frame(client.sock)
            if got is None:
                break
            opcode, data = got
            if opcode == 0x8:   # close
                client.frame(0x8, data[:2])
                break
            if opcode == 0x9:   # ping протокола
                client.frame(0xA, data)
                continue
            if opcode != 0x1:
                continue
            try:
                msg = json.loads(data.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                break
            kind = msg.get("type") if isinstance(msg, dict) else None
            if kind == "auth" and not client.ready:
                client.send({"type": "hello", **hello(), "proto": PROTO, "conn": client.conn, "at": now_ms()})
                client.ready = True
                with _lock:
                    _clients.add(client)
                if mode == "drop":
                    timer = threading.Timer(DROP_AFTER, client.drop)
                    timer.daemon = True
                    timer.start()
            elif kind == "ping":
                client.send({"type": "pong"})
            elif kind == "sub" and client.ready and isinstance(msg.get("topics"), list):
                wanted = [t for t in msg["topics"] if isinstance(t, str) and t in TOPICS]
                client.topics = set(list(dict.fromkeys(wanted))[:MAX_TOPICS])
                client.send({"type": "subbed", "topics": sorted(client.topics)})
            else:
                break
    finally:
        if timer is not None:
            timer.cancel()
        with _lock:
            _clients.discard(client)
        try:
            client.sock.close()
        except OSError:
            pass


def emit(message: dict) -> int:
    """Разослать событие: пачки — подписчикам темы, остальное — всем соединениям стенда."""
    kind = message.get("type")
    topic = (f"market:{message.get('market')}" if kind == "market_batch"
             else "chat:global" if kind == "chat_batch" else None)
    with _lock:
        targets = [c for c in _clients if topic is None or topic in c.topics]
    return sum(1 for c in targets if c.send(message))


def status() -> dict:
    with _lock:
        return {"connections": len(_clients), "topics": sorted({t for c in _clients for t in c.topics})}
