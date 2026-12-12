"""Шаг 24, фаза 3: клиент /ws говорит на том же протоколе, что сервер.

Статическая сверка static/js с services/realtime.py: какие события клиент разбирает, заголовок X-WS-Conn,
области sync, темы подписки, причины закрытия лотов, нормализация поиска номера, keep-alive.
Поведение клиента (вставка лотов, отложка при вводе, переподключение) проверяется на стенде (docs/preview.md)."""
import re
from pathlib import Path

import rarity
from services import realtime

JS = Path(__file__).resolve().parent.parent / "static" / "js"


def _js(name: str) -> str:
    return (JS / name).read_text(encoding="utf-8")


def _js_list(src: str, name: str) -> list[str]:
    m = re.search(rf"const {name} = \[([^\]]*)\]", src)
    assert m, name
    return re.findall(r"'([^']+)'", m.group(1))


def _js_int(src: str, name: str) -> int:
    m = re.search(rf"\b{name} = (\d+)", src)
    assert m, name
    return int(m.group(1))


def test_client_handles_every_server_event():
    rt = _js("realtime.js")
    handled = set(re.findall(r"msg(?:\?)?\.type === '([a-z_]+)'", rt))
    expected = set(realtime.EVENT_TYPES) | {"hello", "pong", "subbed", "chat_batch", "chat_settings", "market_batch"}
    assert expected <= handled, expected - handled


def test_conn_header_only_on_mutating_requests():
    api = _js("api.js")
    assert "headers['X-WS-Conn'] = wsConn" in api
    assert "if (wsConn && method !== 'GET')" in api
    assert "X-WS-Conn".lower() == realtime.CONN_HEADER
    assert ".slice(0, 32)" in api   # сервер принимает conn до 32 символов
    rt = _js("realtime.js")
    assert "setWsConn(W.conn)" in rt and "setWsConn('')" in rt   # без живого /ws заголовка нет


def test_sync_scopes_and_topics_match_server():
    assert set(_js_list(_js("live.js"), "SYNC_SCOPES")) == set(realtime.SYNC_SCOPES)
    rt = _js("realtime.js")
    assert _js_int(rt, "MAX_TOPICS") == realtime.MAX_TOPICS_PER_CONNECTION
    sub_lines = "\n".join(line for line in _js("market.js").splitlines() if "setWsTopics(" in line)
    used = set(re.findall(r"'((?:market|chat):[a-z]+)'", sub_lines))   # темы рынка — только в строке подписки
    used |= {f"chat:{room}" for room in re.findall(r"TOPIC = 'chat:([a-z]+)'", _js("chat.js"))}
    assert {"market:plates", "market:cars", "chat:global"} <= used
    assert used and used <= set(realtime.ALLOWED_TOPICS), used - set(realtime.ALLOWED_TOPICS)
    # каждый экран подписывается своей частью: setWsTopics(owner, list)
    for name in ("market.js", "chat.js"):
        for call in re.findall(r"setWsTopics\(([^)]*)\)", _js(name)):
            assert re.match(r"'[a-z]+', ", call), (name, call)


def test_market_gone_reasons_match_server():
    src = _js("market-live.js")
    m = re.search(r"const GONE = \{([^}]*)\}", src)
    assert m
    assert set(re.findall(r"(\w+):", m.group(1))) == set(realtime.MARKET_REMOVE_REASONS)


def test_plate_search_normalization_matches_server():
    src = _js("market-live.js")
    cyr = re.search(r"const CYR = '([^']+)', LAT = '([^']+)'", src)
    assert cyr
    assert dict(zip(cyr.group(1), cyr.group(2))) == rarity._CYR2LAT


def test_keepalive_and_reconnect_limits():
    rt = _js("realtime.js")
    assert _js_int(rt, "PING_MS") < realtime.CLIENT_IDLE_TIMEOUT_SECONDS * 1000
    assert _js_int(rt, "PONG_WAIT_MS") == 5000
    assert _js_int(rt, "RETRY_JITTER") == 3000
    assert _js_int(rt, "RETRY_MAX") == 60000


def test_trade_badge_polls_only_without_ws():
    src = _js("trades.js")
    polls = re.findall(r"refreshTradeSummary\(\); \}?", src)
    assert polls
    assert "if (!document.hidden && !wsOpen()) refreshTradeSummary(); }, 60000)" in src
    assert "if (!document.hidden && !wsOpen()) refreshTradeSummary(); });" in src
