"""Тесты чистых правил обменов (шаг 8А). Запуск из корня проекта: python -m pytest tests/test_trade_rules.py -v"""
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest  # noqa: E402

import trade_config as tc  # noqa: E402
from services import trade_rules as tr  # noqa: E402


def parse(pid):
    """Упрощённый разбор «RU:A777AA77» (настоящий — issuing.parse_public_plate_id)."""
    if not isinstance(pid, str) or ":" not in pid:
        raise ValueError("Некорректный номер.")
    c, _, k = pid.partition(":")
    c, k = c.strip().upper(), k.strip().upper()
    if c not in ("RU", "UA", "BY") or not k:
        raise ValueError("Некорректный номер.")
    return c, k


def offer(give=(), want=(), gl=0, wl=0, a=1, b=2):
    return tr.validate_offer(a, b, list(give), list(want), gl, wl, parse)


def fails(**kw):
    with pytest.raises(tr.TradeError):
        offer(**kw)


# ---------- валидация ----------
def test_valid_plates_for_plates():
    o = offer(give=["RU:A1"], want=["RU:B2"])
    assert o.give == [("RU", "A1")] and o.want == [("RU", "B2")]


def test_self_trade():
    with pytest.raises(tr.TradeError):
        tr.validate_offer(5, 5, ["RU:A1"], [], 0, 0, parse)


def test_empty_offer():
    fails()


def test_laurels_for_laurels():
    fails(gl=100, wl=100)
    fails(gl=100)
    fails(wl=100)


def test_plates_for_laurels_and_gift_allowed():
    assert offer(give=["RU:A1"], wl=500).want_laurels == 500   # продаю номер за лавры
    assert offer(want=["RU:B2"], gl=500).give_laurels == 500   # покупаю номер за лавры
    assert offer(give=["RU:A1"]).want == []                    # подарок


def test_duplicates_in_list():
    fails(give=["RU:A1", "ru:a1"])           # тот же номер в другом регистре
    fails(want=["RU:B2", "RU:B2"])


def test_same_plate_on_both_sides():
    fails(give=["RU:A1"], want=["RU:A1"])


def test_plate_limit():
    ok = [f"RU:K{i}" for i in range(tc.TRADE_MAX_PLATES)]
    assert len(offer(give=ok).give) == tc.TRADE_MAX_PLATES
    fails(give=ok + ["RU:EXTRA"])


def test_bad_plate_id():
    fails(give=["мусор"])
    fails(give=[123])
    fails(give="RU:A1")                      # не список


@pytest.mark.parametrize("bad", [-1, tc.TRADE_MAX_LAURELS + 1, 1.5, "10", True, float("nan")])
def test_bad_laurels(bad):
    fails(give=["RU:A1"], gl=bad)
    fails(want=["RU:B2"], wl=bad)


def test_laurels_bounds_and_float_int():
    assert offer(give=["RU:A1"], gl=tc.TRADE_MAX_LAURELS).give_laurels == tc.TRADE_MAX_LAURELS
    assert offer(give=["RU:A1"], gl=10.0).give_laurels == 10
    assert tr.parse_laurels(None, "x") == 0


# ---------- одинаковые предложения ----------
def test_offer_key_ignores_order_and_case():
    a = offer(give=["RU:A1", "RU:A2"], want=["RU:B1"], gl=5)
    b = offer(give=["ru:a2", "RU:A1"], want=["RU:B1"], gl=5)
    assert tr.offer_key(1, 2, a) == tr.offer_key(1, 2, b)


def test_offer_key_differs():
    a = offer(give=["RU:A1"], want=["RU:B1"])
    assert tr.offer_key(1, 2, a) != tr.offer_key(2, 1, a)                            # другое направление
    assert tr.offer_key(1, 2, a) != tr.offer_key(1, 3, a)                            # другой получатель
    assert tr.offer_key(1, 2, a) != tr.offer_key(1, 2, offer(give=["RU:A1"], want=["RU:B1"], wl=1))


# ---------- срок ----------
NOW = datetime(2026, 12, 5, 12, 0, tzinfo=timezone.utc)


def test_expires_at_is_ttl():
    assert tr.calc_expires_at(NOW) - NOW == timedelta(hours=tc.TRADE_TTL_HOURS)


def test_is_expired_boundaries():
    exp = tr.calc_expires_at(NOW)
    assert not tr.is_expired(exp, exp - timedelta(seconds=1))
    assert tr.is_expired(exp, exp)
    assert tr.is_expired(exp, exp + timedelta(hours=1))


def test_naive_datetime_treated_as_utc():
    assert tr.is_expired(datetime(2026, 12, 5, 12, 0), NOW + timedelta(seconds=1))


def test_effective_status():
    exp = NOW + timedelta(hours=1)
    assert tr.effective_status("pending", exp, NOW) == "pending"
    assert tr.effective_status("pending", exp, exp) == "expired"
    assert tr.effective_status("accepted", exp, exp + timedelta(days=9)) == "accepted"   # итог не меняется


# ---------- лимиты ----------
def test_limits():
    tr.check_limits(tc.TRADE_MAX_ACTIVE_OUT - 1, tc.TRADE_DAILY_LIMIT - 1)
    with pytest.raises(tr.TradeError):
        tr.check_limits(tc.TRADE_MAX_ACTIVE_OUT, 0)
    with pytest.raises(tr.TradeError):
        tr.check_limits(0, tc.TRADE_DAILY_LIMIT)


def test_all_statuses_have_russian_names():
    assert set(tc.STATUSES) == set(tr.STATUS_RU)
