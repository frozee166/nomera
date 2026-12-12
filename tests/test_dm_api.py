"""Шаг 21: правила и контракт личных сообщений без MongoDB (коды ошибок, курсор, состояние диалога,
превью после TTL, решение об уведомлении бота, события /ws, формат ошибки)."""
import asyncio
import json
from datetime import datetime, timedelta, timezone

import pytest
from bson import ObjectId

import config
import dm_config as dc
from services import dm_rules as rules
import services.realtime as realtime

NOW = datetime(2026, 12, 11, 12, tzinfo=timezone.utc)


def _code(fn, *args):
    with pytest.raises(rules.DMError) as info:
        fn(*args)
    return info.value.code, info.value.status


def test_every_code_has_a_status():
    assert all(isinstance(s, int) and 400 <= s < 500 for s in rules.CODES.values())
    assert rules.CODES["dm_rate"] == rules.CODES["dm_unanswered"] == rules.CODES["dm_new_threads_limit"] == 429
    assert rules.CODES["dm_blocked"] == rules.CODES["dm_muted"] == 403


def test_text_problems_have_machine_codes(monkeypatch):
    assert _code(rules.validate_message, "   ") == ("dm_text_length", 400)
    assert _code(rules.validate_message, "x" * (dc.DM_TEXT_MAX + 1)) == ("dm_text_length", 400)
    assert _code(rules.validate_message, "a" * 13) == ("dm_repeat", 400)
    assert _code(rules.validate_message, "смотри example.com") == ("dm_links", 400)
    assert _code(rules.validate_message, "пиши @someone") == ("dm_links", 400)
    assert _code(rules.validate_message, 5) == ("dm_text_length", 400)   # не строка -> пусто после clean_text
    monkeypatch.setattr(config, "STOP_WORDS", ("плохо",))
    assert _code(rules.validate_message, "Это плохо") == ("dm_stop_word", 400)
    assert rules.validate_message("  Привет\x00!  ") == "Привет!"
    longest = ("abcdefghij" * dc.DM_TEXT_MAX)[:dc.DM_TEXT_MAX]
    assert rules.validate_message(longest) == longest


def test_limits_and_pair_codes():
    assert _code(rules.check_rate, dc.DM_RATE_PER_MIN) == ("dm_rate", 429)
    assert _code(rules.check_unanswered, dc.DM_MAX_UNANSWERED) == ("dm_unanswered", 429)
    assert _code(rules.check_daily_threads, dc.DM_NEW_THREADS_PER_DAY) == ("dm_new_threads_limit", 429)
    assert _code(rules.thread_pair, 5, 5) == ("dm_self", 400)
    assert _code(rules.thread_pair, 0, 5) == ("dm_player", 400)


def test_unanswered_counts_only_my_streak():
    assert rules.unanswered_of(None, 1) == 0
    assert rules.unanswered_of({"unanswered_from": 2, "unanswered_count": 4}, 1) == 0
    assert rules.unanswered_of({"unanswered_from": 1, "unanswered_count": 4}, 1) == 4


def test_client_id_validation():
    assert rules.validate_client_id(None) is None
    assert rules.validate_client_id("8f14e45f-ceea-467a-9575-1c2d3e4f5a6b") == "8f14e45f-ceea-467a-9575-1c2d3e4f5a6b"
    for bad in ("short", "x" * 65, "with space!", 123, ""):
        assert _code(rules.validate_client_id, bad) == ("dm_client_id", 400)


def test_cursor_roundtrip_and_filters():
    oid = ObjectId()
    at = datetime(2026, 12, 1, 10, 0, 0, 123000, tzinfo=timezone.utc)
    cur = rules.encode_cursor(at, oid)
    assert rules.decode_cursor(cur) == (at, oid)
    assert rules.before_filter(cur) == {"$or": [{"created_at": {"$lt": at}}, {"created_at": at, "_id": {"$lt": oid}}]}
    assert rules.after_filter(cur) == {"$or": [{"created_at": {"$gt": at}}, {"created_at": at, "_id": {"$gt": oid}}]}
    # Курсор не требует, чтобы сообщение ещё существовало (TTL мог его удалить)
    for bad in ("", "abc", "123", "123_zz", str(oid), "-5_" + str(oid), "9" * 30 + "_" + str(oid)):
        assert _code(rules.decode_cursor, bad) == ("dm_cursor", 400)


def test_preview_expired_after_ttl():
    edge = NOW - timedelta(days=dc.DM_TTL_DAYS)
    assert rules.preview_expired(edge, NOW) is True
    assert rules.preview_expired(edge + timedelta(seconds=1), NOW) is False
    assert rules.preview_expired(None, NOW) is False


def test_dialog_state_reasons_in_order():
    mine = {"unanswered_from": 1, "unanswered_count": dc.DM_MAX_UNANSWERED}
    later = NOW + timedelta(hours=2)
    s = rules.dialog_state(1, None, False, False, None, NOW)
    assert s == {"can_send": True, "reason": None, "blocked_by_me": False, "blocked_by_them": False,
                 "muted_until": None, "unanswered_left": dc.DM_MAX_UNANSWERED,
                 "text_max": dc.DM_TEXT_MAX, "ttl_days": dc.DM_TTL_DAYS}
    assert rules.dialog_state(1, mine, True, True, later, NOW)["reason"] == "blocked_by_me"
    assert rules.dialog_state(1, mine, False, True, later, NOW)["reason"] == "dm_blocked"
    muted = rules.dialog_state(1, mine, False, False, later, NOW)
    assert muted["reason"] == "dm_muted" and muted["muted_until"] == later.isoformat()
    assert rules.dialog_state(1, mine, False, False, NOW - timedelta(hours=1), NOW)["reason"] == "dm_unanswered"
    two = rules.dialog_state(1, {"unanswered_from": 1, "unanswered_count": 2}, False, False, None, NOW)
    assert two["can_send"] and two["unanswered_left"] == dc.DM_MAX_UNANSWERED - 2


def test_muted_error_carries_until():
    later = NOW + timedelta(hours=1)
    err = rules.muted_error(later, NOW)
    assert err.code == "dm_muted" and err.status == 403 and err.extra == {"until": later.isoformat()}
    assert rules.muted_error(None, NOW) is None and rules.muted_error(NOW, NOW) is None


def test_bot_notify_decision():
    step = timedelta(seconds=dc.DM_NOTIFY_INTERVAL_SECONDS)
    assert rules.should_notify(True, False, None, NOW) is True
    assert rules.should_notify(False, False, None, NOW) is False          # notify_dm выключен
    assert rules.should_notify(True, True, None, NOW) is False            # есть живой /ws
    assert rules.should_notify(True, False, NOW - step, NOW) is True
    assert rules.should_notify(True, False, NOW - step + timedelta(seconds=1), NOW) is False


def test_dm_events_on_ws():
    msg = {"id": "m1", "from_id": 1, "text": "Привет", "created_at": NOW.isoformat(), "cursor": "1_x"}
    user = {"id": 1, "nickname": "A", "avatar": "car", "look": {}, "level": 3, "vip": False}
    out = realtime.event_message("dm_message", realtime.dm_message_payload(
        msg, user, {"unread_threads": 1, "unread_messages": 2}))
    assert isinstance(out.pop("at"), int)   # шаг 24: время сервера
    assert out == {"type": "dm_message", "message": msg, "user": user,
                   "unread_threads": 1, "unread_messages": 2}
    read = realtime.event_message("dm_read", realtime.dm_read_payload(7, {}))
    read.pop("at")
    assert read == {
        "type": "dm_read", "user_id": 7, "unread_threads": 0, "unread_messages": 0}


def test_bot_notice_has_no_message_text():
    from bot import dm_notice_text
    text = dm_notice_text("<Racer>")
    assert "&lt;Racer&gt;" in text and "<Racer>" not in text
    assert dm_notice_text("") .endswith("<b>игрок</b>.")


def test_coded_error_body_keeps_code_and_until():
    import main
    from routes.dm import _fail
    exc = _fail(rules.muted_error(NOW + timedelta(hours=1), NOW))
    resp = asyncio.run(main.http_error_handler(None, exc))
    body = json.loads(resp.body)
    assert resp.status_code == 403 and body["code"] == "dm_muted" and body["until"]
    assert body["error"].startswith("Вы ограничены до ")
