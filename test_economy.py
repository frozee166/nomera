"""Тесты чистых функций экономики: день по МСК, стрик, прогресс заданий, снежинка.
Запуск из корня репозитория:  pytest -q
"""
from datetime import datetime, timedelta, timezone

import pytest

import rarity as rr
from routes import bonus, tasks
from timeutil import moscow_day, next_reset, prev_day, seconds_until_reset

UTC = timezone.utc
LOW = min(rr.RARITY_RANK, key=rr.RARITY_RANK.get)   # самая обычная редкость
TOP = max(rr.RARITY_RANK, key=rr.RARITY_RANK.get)   # самая высокая редкость


# ---------- День по МСК ----------
def test_moscow_day_midnight_boundary():
    # 00:00 МСК = 21:00 UTC предыдущего дня
    assert moscow_day(datetime(2026, 12, 3, 20, 59, 59, tzinfo=UTC)) == "2026-12-03"
    assert moscow_day(datetime(2026, 12, 3, 21, 0, 0, tzinfo=UTC)) == "2026-12-04"


def test_moscow_day_new_year():
    assert moscow_day(datetime(2026, 12, 31, 21, 0, tzinfo=UTC)) == "2027-01-01"


def test_moscow_day_naive_treated_as_utc():
    assert moscow_day(datetime(2026, 12, 3, 21, 0)) == "2026-12-04"


def test_prev_day_month_and_year_boundary():
    assert prev_day("2026-12-03") == "2026-12-02"
    assert prev_day("2026-03-01") == "2026-02-28"
    assert prev_day("2027-01-01") == "2026-12-31"


def test_seconds_until_reset():
    assert seconds_until_reset(datetime(2026, 12, 3, 21, 0, tzinfo=UTC)) == 86400   # ровно полночь
    assert seconds_until_reset(datetime(2026, 12, 4, 20, 59, 59, tzinfo=UTC)) == 1
    assert seconds_until_reset(datetime(2026, 12, 3, 9, 0, tzinfo=UTC)) == 12 * 3600  # 12:00 МСК


def test_next_reset_is_utc_2100():
    assert next_reset(datetime(2026, 12, 3, 9, 0, tzinfo=UTC)) == datetime(2026, 12, 3, 21, 0, tzinfo=UTC)


# ---------- Ежедневный бонус: стрик ----------
def test_streak_first_claim():
    s = bonus.daily_state(None, None, "2026-12-03")
    assert s == {"can_claim": True, "day": 1, "completed_days": 0, "reward": 1}


def test_streak_already_claimed_today():
    s = bonus.daily_state(3, "2026-12-03", "2026-12-03")
    assert s["can_claim"] is False and s["day"] == 3 and s["reward"] == 2


def test_streak_continues_next_day():
    s = bonus.daily_state(3, "2026-12-02", "2026-12-03")
    assert s["can_claim"] is True and s["day"] == 4 and s["reward"] == 2 and s["completed_days"] == 3


def test_streak_resets_after_skip():
    s = bonus.daily_state(5, "2026-12-01", "2026-12-03")  # пропущен целый день
    assert s["day"] == 1 and s["reward"] == 1 and s["completed_days"] == 0


def test_streak_cycle_restarts_after_day_7():
    s = bonus.daily_state(7, "2026-12-02", "2026-12-03")
    assert s["day"] == 1 and s["reward"] == 1


def test_streak_new_cycle_starts_from_zero_completed():
    s = bonus.daily_state(7, "2026-12-02", "2026-12-03")
    assert s["day"] == 1 and s["completed_days"] == 0


def test_streak_day_7_gives_5():
    s = bonus.daily_state(6, "2026-12-02", "2026-12-03")
    assert s["day"] == 7 and s["reward"] == 5


def test_streak_across_month_boundary():
    assert bonus.next_streak_day(2, "2026-11-30", "2026-12-01") == 3


def test_streak_rewards_table():
    assert bonus.DAILY_REWARDS == (1, 1, 2, 2, 3, 3, 5)
    assert sum(bonus.DAILY_REWARDS) == 17


def test_full_week_simulation():
    streak, last, gained = 0, None, []
    day = "2026-12-01"
    for i in range(8):
        st = bonus.daily_state(streak, last, day)
        assert st["can_claim"]
        gained.append(st["reward"])
        streak, last = st["day"], day
        # завтра
        d = datetime.fromisoformat(day) + timedelta(days=1)
        day = d.strftime("%Y-%m-%d")
    assert gained == [1, 1, 2, 2, 3, 3, 5, 1]


# ---------- Прогресс заданий ----------
def test_spin_update_single_common():
    u = tasks.build_spin_update("RU", [LOW])
    assert u["$inc"]["progress.warmup"] == 1
    assert u["$inc"]["progress.restock"] == 1
    assert "progress.rare_find" not in u["$inc"]
    assert "progress.big_spin" not in u["$inc"]
    assert u["$addToSet"] == {"progress.route": "RU"}


def test_spin_update_x10_counts_ten_and_big_spin():
    u = tasks.build_spin_update("UA", [LOW] * 10)
    assert u["$inc"]["progress.warmup"] == 10
    assert u["$inc"]["progress.restock"] == 10
    assert u["$inc"]["progress.big_spin"] == 1


def test_manual_spin_defers_restock_until_claim():
    u = tasks.build_spin_update("RU", [LOW], include_restock=False)
    assert u["$inc"]["progress.warmup"] == 1
    assert "progress.restock" not in u["$inc"]


def test_spin_update_rare_counted():
    u = tasks.build_spin_update("RU", [LOW, TOP, TOP])
    assert u["$inc"]["progress.rare_find"] == 2


def test_spin_update_empty():
    assert tasks.build_spin_update("RU", []) == {}


def test_progress_value_route_counts_unique_countries():
    assert tasks.progress_value("route", {"route": ["RU", "UA", "RU"]}) == 2
    assert tasks.progress_value("route", {}) == 0
    assert tasks.progress_value("warmup", {"warmup": 7}) == 7
    assert tasks.progress_value("warmup", None) == 0


def test_task_done_thresholds():
    assert not tasks.is_task_done("warmup", {"warmup": 19})
    assert tasks.is_task_done("warmup", {"warmup": 20})
    assert not tasks.is_task_done("route", {"route": ["RU", "UA"]})
    assert tasks.is_task_done("route", {"route": ["RU", "UA", "BY"]})
    assert tasks.is_task_done("big_spin", {"big_spin": 1})


def test_tasks_config_matches_spec():
    spec = {"warmup": (20, 2, 25), "route": (3, 2, 25), "restock": (3, 2, 25),
            "rare_find": (1, 3, 25), "big_spin": (1, 2, 25)}
    assert {t["id"]: (t["goal"], t["laurels"], t["xp"]) for t in tasks.TASKS} == spec
    assert tasks.ALL_BONUS_LAURELS == 5


def test_tasks_view_empty_day():
    now = datetime(2026, 12, 3, 9, 0, tzinfo=UTC)
    v = tasks.build_tasks_view(None, "2026-12-03", now)
    assert len(v["tasks"]) == 5
    assert all(t["progress"] == 0 and not t["can_claim"] for t in v["tasks"])
    assert v["all_bonus"]["can_claim"] is False
    assert v["reset_in"] == 12 * 3600


def test_tasks_view_progress_capped_and_claimable():
    now = datetime(2026, 12, 3, 9, 0, tzinfo=UTC)
    doc = {"progress": {"warmup": 35, "route": ["RU", "UA"]}, "claimed": {}}
    v = tasks.build_tasks_view(doc, "2026-12-03", now)
    warm = next(t for t in v["tasks"] if t["id"] == "warmup")
    assert warm["progress"] == 20 and warm["can_claim"] is True
    route = next(t for t in v["tasks"] if t["id"] == "route")
    assert route["progress"] == 2 and route["can_claim"] is False
    assert route["countries"] == ["RU", "UA"]


def test_tasks_view_all_bonus_available_only_after_all_claimed():
    now = datetime(2026, 12, 3, 9, 0, tzinfo=UTC)
    claimed = {t["id"]: True for t in tasks.TASKS}
    progress = {"warmup": 20, "route": ["RU", "UA", "BY"], "restock": 3, "rare_find": 1, "big_spin": 1}
    v = tasks.build_tasks_view({"progress": progress, "claimed": claimed}, "2026-12-03", now)
    assert v["all_bonus"] == {"laurels": 5, "claimed": False, "can_claim": True}
    claimed["all_bonus"] = True
    v = tasks.build_tasks_view({"progress": progress, "claimed": claimed}, "2026-12-03", now)
    assert v["all_bonus"]["claimed"] is True and v["all_bonus"]["can_claim"] is False


# ---------- Снежинка ----------
NOW = datetime(2026, 12, 3, 9, 0, tzinfo=UTC)  # 12:00 МСК, день 2026-12-03
TODAY = "2026-12-03"


def test_snowflake_first_time_available():
    s = bonus.snowflake_state(None, None, None, NOW, TODAY)
    assert s["available"] is True and s["next_in"] == 0 and s["left_today"] == 5


def test_snowflake_cooldown():
    s = bonus.snowflake_state(NOW - timedelta(hours=1), TODAY, 1, NOW, TODAY)
    assert s["available"] is False and s["reason"] == "cooldown"
    assert s["next_in"] == 2 * 3600 and s["left_today"] == 4


def test_snowflake_available_after_cooldown():
    s = bonus.snowflake_state(NOW - timedelta(hours=3), TODAY, 1, NOW, TODAY)
    assert s["available"] is True


def test_snowflake_daily_limit_waits_until_midnight_msk():
    s = bonus.snowflake_state(NOW - timedelta(hours=4), TODAY, 5, NOW, TODAY)
    assert s["available"] is False and s["reason"] == "daily_limit"
    assert s["next_in"] == 12 * 3600 and s["left_today"] == 0


def test_snowflake_counter_from_previous_day_ignored():
    s = bonus.snowflake_state(NOW - timedelta(hours=4), "2026-12-02", 5, NOW, TODAY)
    assert s["available"] is True and s["left_today"] == 5


def test_snowflake_reward_range():
    assert all(5 <= bonus.roll_snowflake() <= 10 for _ in range(500))
