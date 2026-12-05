"""Чистые проверки личных сообщений без подключения к MongoDB."""
from datetime import datetime, timedelta, timezone

import pytest

import dm_config as dc
from services.dm_rules import (
    DMError, check_daily_threads, check_rate, check_unanswered, mute_error, mute_until,
    thread_pair, validate_message,
)


def test_sorted_thread_pair():
    assert thread_pair(42, 17) == (17, 42)
    with pytest.raises(DMError):
        thread_pair(4, 4)
    with pytest.raises(DMError):
        thread_pair(-1, 4)


def test_message_trim_clean_and_validation():
    assert validate_message("  Привет!  ") == "Привет!"
    assert validate_message("Привет\x00!") == "Привет!"
    with pytest.raises(DMError):
        validate_message("   ")
    with pytest.raises(DMError):
        validate_message("x" * (dc.DM_TEXT_MAX + 1))


def test_message_limits():
    check_rate(dc.DM_RATE_PER_MIN - 1)
    with pytest.raises(DMError):
        check_rate(dc.DM_RATE_PER_MIN)
    check_daily_threads(dc.DM_NEW_THREADS_PER_DAY - 1)
    with pytest.raises(DMError):
        check_daily_threads(dc.DM_NEW_THREADS_PER_DAY)
    check_unanswered(dc.DM_MAX_UNANSWERED - 1)
    with pytest.raises(DMError):
        check_unanswered(dc.DM_MAX_UNANSWERED)


def test_mute_calculation_and_expiry():
    now = datetime(2026, 12, 6, 12, tzinfo=timezone.utc)
    until = mute_until(now, 24)
    assert until == now + timedelta(hours=24)
    assert mute_error(until, now).startswith("Вы ограничены до ")
    assert mute_error(until, until) is None
    with pytest.raises(DMError):
        mute_until(now, 0)
    with pytest.raises(DMError):
        mute_until(now, dc.MUTE_MAX_HOURS + 1)
