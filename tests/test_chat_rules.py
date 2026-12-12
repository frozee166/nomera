"""Шаг 23: правила общего чата без MongoDB — коды ошибок, текст, кто может писать (только чтение,
мут с охватом, уровень, возраст аккаунта), темп (пауза админа и повтор текста), состояние для клиента,
настройки админа, курсор (общий с личными сообщениями) и коды текста личных сообщений без изменений."""
from datetime import datetime, timedelta, timezone

import pytest
from bson import ObjectId

import chat_config as cc
import config
import dm_config as dc
from services import chat_rules as rules, dm_rules, msg_cursor
from services.moderation import text_problem

NOW = datetime(2026, 12, 12, 12, tzinfo=timezone.utc)
SETTINGS = {"read_only": False, "slow_seconds": 3}
XP_LEVEL3 = 300   # 100 (1→2) + 200 (2→3)


def _user(**kw):
    base = {"telegram_id": 1, "nickname": "Racer", "xp": XP_LEVEL3, "created_at": NOW - timedelta(days=3)}
    base.update(kw)
    return base


def _code(fn, *args):
    with pytest.raises(rules.ChatError) as info:
        fn(*args)
    return info.value.code, info.value.status


def test_every_code_has_a_status():
    assert all(isinstance(s, int) and 400 <= s < 500 for s in rules.CODES.values())
    assert rules.CODES["chat_slow"] == rules.CODES["chat_duplicate"] == 429
    for code in rules.WRITE_REASONS:
        assert rules.CODES[code] == 403


def test_text_uses_shared_moderation_with_chat_codes(monkeypatch):
    assert _code(rules.validate_text, "   ") == ("chat_text_length", 400)
    assert _code(rules.validate_text, "ab" * (cc.CHAT_TEXT_MAX // 2 + 1)) == ("chat_text_length", 400)
    longest = ("abcdefghij" * cc.CHAT_TEXT_MAX)[:cc.CHAT_TEXT_MAX]
    assert rules.validate_text(longest) == longest
    assert _code(rules.validate_text, "a" * 13) == ("chat_repeat", 400)
    assert _code(rules.validate_text, "смотри example.com") == ("chat_links", 400)
    assert _code(rules.validate_text, "пиши @someone") == ("chat_links", 400)
    monkeypatch.setattr(config, "STOP_WORDS", ("плохо",))
    assert _code(rules.validate_text, "Это плохо") == ("chat_stop_word", 400)
    assert rules.validate_text("  Привет\x00!  ") == "Привет!"


def test_dm_text_codes_and_limit_unchanged():
    assert text_problem(("abcdefghij" * dc.DM_TEXT_MAX)[:dc.DM_TEXT_MAX]) is None
    assert text_problem("ab" * (dc.DM_TEXT_MAX // 2 + 1))[0] == "dm_text_length"
    assert text_problem("смотри example.com")[0] == "dm_links"
    assert _code_dm(("abcdefghij" * 40)[:cc.CHAT_TEXT_MAX + 1]) is None   # 301 знак в личных сообщениях можно


def _code_dm(text):
    try:
        dm_rules.validate_message(text)
    except dm_rules.DMError as exc:
        return exc.code
    return None


def test_room_and_client_id():
    assert rules.validate_room("global") == "global"
    assert _code(rules.validate_room, "vip") == ("chat_room", 400)
    assert _code(rules.validate_room, None) == ("chat_room", 400)
    assert rules.validate_client_id(None) is None
    assert rules.validate_client_id("8f14e45f-ceea-467a") == "8f14e45f-ceea-467a"
    for bad in ("short", "x" * 65, "with space!", 123, ""):
        assert _code(rules.validate_client_id, bad) == ("chat_client_id", 400)


def test_cursor_shared_with_dm():
    oid = ObjectId()
    at = datetime(2026, 12, 1, 10, 0, 0, 123000, tzinfo=timezone.utc)
    cur = msg_cursor.encode(at, oid)
    assert cur == dm_rules.encode_cursor(at, oid)
    assert rules.decode_cursor(cur) == dm_rules.decode_cursor(cur) == (at, oid)
    assert rules.before_filter(cur) == dm_rules.before_filter(cur)
    assert rules.after_filter(cur) == dm_rules.after_filter(cur)
    assert _code(rules.decode_cursor, "abc") == ("chat_cursor", 400)
    with pytest.raises(dm_rules.DMError) as info:
        dm_rules.decode_cursor("abc")
    assert info.value.code == "dm_cursor"
    later = (at + timedelta(milliseconds=1), oid)
    assert msg_cursor.newer(later, (at, oid)) and not msg_cursor.newer((at, oid), later)
    assert msg_cursor.newer((at, oid), None)


def test_write_problem_order_and_admin_bypass_read_only():
    ro = {"read_only": True, "slow_seconds": 3}
    low = _user(xp=0, created_at=NOW - timedelta(hours=1), chat_muted_until=NOW + timedelta(hours=2))
    assert rules.write_problem(low, NOW, ro, False).code == "chat_read_only"
    assert rules.write_problem(low, NOW, ro, True).code == "chat_muted"   # админу «только чтение» не мешает
    assert rules.write_problem(_user(xp=0, created_at=NOW - timedelta(hours=1)), NOW, SETTINGS, False).code == "chat_level"
    assert rules.write_problem(_user(created_at=NOW - timedelta(hours=1)), NOW, SETTINGS, False).code == "chat_new_account"
    assert rules.write_problem(_user(), NOW, SETTINGS, False) is None
    assert rules.write_problem(_user(), NOW, ro, True) is None


def test_mute_takes_later_of_full_and_chat_mute():
    full, chat = NOW + timedelta(hours=5), NOW + timedelta(hours=2)
    p = rules.write_problem(_user(muted_until=full, chat_muted_until=chat), NOW, SETTINGS, False)
    assert p.code == "chat_muted" and p.extra["until"] == full.isoformat()
    assert str(p).startswith("Вы ограничены до ")
    p = rules.write_problem(_user(chat_muted_until=chat), NOW, SETTINGS, False)
    assert p.extra["until"] == chat.isoformat()
    # Истёкшие муты и наивные даты из Mongo
    naive_past = (NOW - timedelta(hours=1)).replace(tzinfo=None)
    assert rules.write_problem(_user(muted_until=naive_past, chat_muted_until=naive_past), NOW, SETTINGS, False) is None
    naive_future = (NOW + timedelta(hours=1)).replace(tzinfo=None)
    assert rules.mute_of(_user(chat_muted_until=naive_future), NOW) == NOW + timedelta(hours=1)


def test_level_and_new_account_texts():
    p = rules.write_problem(_user(xp=150), NOW, SETTINGS, False)
    assert str(p) == "Писать можно с 3 уровня · у вас 2" and p.extra == {"level": 2, "need_level": 3}
    p = rules.write_problem(_user(created_at=NOW - timedelta(hours=20, minutes=30)), NOW, SETTINGS, False)
    assert str(p) == "Писать можно через 4 ч после регистрации" and p.extra["hours_left"] == 4
    assert rules.write_problem(_user(created_at=NOW - timedelta(hours=24)), NOW, SETTINGS, False) is None
    # Нет даты регистрации (старые профили) — не мешает
    assert rules.write_problem(_user(created_at=None), NOW, SETTINGS, False) is None


def test_pace_slow_and_repeat():
    u = _user(chat_last_at=NOW - timedelta(seconds=1), chat_last_text=rules.repeat_key("Привет"))
    p = rules.pace_problem(u, NOW, SETTINGS, "  ПРИВЕТ ")
    assert p.code == "chat_duplicate" and p.extra["retry_after"] == cc.CHAT_REPEAT_SECONDS - 1
    p = rules.pace_problem(u, NOW, SETTINGS, "Другое")
    assert p.code == "chat_slow" and p.extra["retry_after"] == 2 and "2 с" in str(p)
    later = NOW + timedelta(seconds=5)
    assert rules.pace_problem(u, later, SETTINGS, "Другое") is None
    assert rules.pace_problem(u, later, SETTINGS, "привет").code == "chat_duplicate"
    assert rules.pace_problem(u, NOW + timedelta(seconds=cc.CHAT_REPEAT_SECONDS), SETTINGS, "привет") is None
    # Пауза из настроек админа: 0 — без паузы, 60 — минута
    assert rules.pace_problem(u, NOW, {"slow_seconds": 0}, "Другое") is None
    assert rules.pace_problem(u, NOW + timedelta(seconds=30), {"slow_seconds": 60}, "Другое").extra["retry_after"] == 29
    assert rules.pace_problem(_user(), NOW, SETTINGS, "Первое") is None


def test_chat_state_for_client():
    st = rules.chat_state(_user(xp=0), NOW, SETTINGS, False)
    assert st["can_send"] is False and st["reason"] == "chat_level" and st["level"] == 1
    assert st["need_level"] == cc.CHAT_MIN_LEVEL and st["text_max"] == cc.CHAT_TEXT_MAX
    assert st["ttl_days"] == cc.CHAT_TTL_DAYS and st["slow_seconds"] == 3 and st["is_admin"] is False
    st = rules.chat_state(_user(), NOW, {"read_only": True, "slow_seconds": 10}, False)
    assert st["reason"] == "chat_read_only" and st["message"] == rules.ERR_READ_ONLY and st["read_only"] is True
    st = rules.chat_state(_user(), NOW, SETTINGS, True)
    assert st["can_send"] is True and st["reason"] is None and st["is_admin"] is True
    assert st["muted_until"] is None and st["new_account_until"] is None


def test_admin_settings_validation_and_defaults():
    assert rules.validate_slow(0) == 0 and rules.validate_slow(cc.CHAT_SLOW_MAX) == cc.CHAT_SLOW_MAX
    for bad in (-1, cc.CHAT_SLOW_MAX + 1, True, 2.5, "3"):
        assert _code(rules.validate_slow, bad) == ("chat_slow_value", 400)
    assert rules.normalize_settings(None) == {"read_only": False, "slow_seconds": cc.CHAT_SLOW_DEFAULT}
    assert rules.normalize_settings({"read_only": True, "slow_seconds": 15}) == {"read_only": True, "slow_seconds": 15}
    assert rules.normalize_settings({"read_only": "yes", "slow_seconds": -5}) == {
        "read_only": False, "slow_seconds": cc.CHAT_SLOW_DEFAULT}
