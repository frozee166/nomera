"""Тесты чистых функций рефералки и индикаторов. Запуск из корня репозитория:  pytest -q"""
import pytest

import referral as rf
from routes import friends, tasks


# ---------- Разбор ref_<id> ----------
@pytest.mark.parametrize("arg, expected", [
    ("ref_12345", 12345),
    ("ref_1", 1),
    ("  ref_777  ", 777),
    ("ref_123456789012345", 123456789012345),  # 15 цифр: предел
])
def test_parse_ref_ok(arg, expected):
    assert rf.parse_ref_arg(arg) == expected


@pytest.mark.parametrize("arg", [
    None, "", "ref_", "ref_0", "ref_-5", "ref_abc", "ref_12a", "REF_12", "ref12",
    "xref_12", "ref_12 34", "ref_1234567890123456",  # 16 цифр: слишком длинно
    "ref_١٢٣",  # не ASCII-цифры
    "ref_12\nref_13",
])
def test_parse_ref_bad(arg):
    assert rf.parse_ref_arg(arg) is None


def test_invite_link():
    assert rf.invite_link("nomer_club_bot", 42) == "https://t.me/nomer_club_bot?start=ref_42"


# ---------- Условие выплаты бонуса ----------
def test_bonus_threshold_20_spins():
    assert rf.bonus_decision(19, True, False) == "wait"
    assert rf.bonus_decision(20, True, False) == "pay"
    assert rf.bonus_decision(500, True, False) == "pay"


def test_bonus_only_once():
    assert rf.bonus_decision(20, True, True) == "done"
    assert rf.bonus_decision(1000, True, True) == "done"


def test_bonus_needs_referrer():
    assert rf.bonus_decision(50, False, False) == "done"


def test_bonus_cap_100():
    assert rf.bonus_decision(20, True, False, 99) == "pay"
    assert rf.bonus_decision(20, True, False, 100) == "cap"
    assert rf.bonus_decision(20, True, False, 250) == "cap"


def test_bonus_cap_does_not_matter_before_threshold():
    assert rf.bonus_decision(5, True, False, 100) == "wait"


def test_bonus_total_spins_missing():
    assert rf.bonus_decision(None, True, False) == "wait"


def test_reward_constants_match_spec():
    assert (rf.NEW_USER_BONUS, rf.INVITER_SIGNUP_BONUS, rf.INVITER_ACTIVITY_BONUS) == (10, 20, 30)
    assert rf.ACTIVITY_SPINS == 20 and rf.MAX_PAID_REFERRALS == 100


def test_cap_filter_matches_users_without_counter():
    flt = rf._under_cap_filter(5)
    assert flt == {"telegram_id": 5, "referral_paid_count": {"$not": {"$gte": 100}}}


# ---------- Список друзей ----------
def test_friend_view_brought_bonus():
    v = friends.friend_view({"nickname": "Ivan", "avatar": "crown", "level": 3, "referral_bonus_paid": True})
    assert v == {"id": None, "nickname": "Ivan", "avatar": "crown",
                 "look": {"avatar": "crown", "theme": None, "tag": None, "plate_anim": None},
                 "level": 3, "brought_bonus": True}
    assert friends.friend_view({"telegram_id": 7, "nickname": "Ivan"})["id"] == 7


def test_friend_view_not_yet_active():
    v = friends.friend_view({"nickname": "Petr"})
    # шаг 20: аватар не выбран — показывается аватар по умолчанию из каталога
    assert v["brought_bonus"] is False and v["level"] == 1 and v["avatar"] == "car"


def test_friend_view_skipped_by_cap_is_not_bonus():
    v = friends.friend_view({"nickname": "X", "referral_bonus_paid": True, "referral_bonus_skipped": True})
    assert v["brought_bonus"] is False


# ---------- Индикатор «неполученные задания» ----------
def test_count_claimable_empty():
    assert tasks.count_claimable(None) == 0
    assert tasks.count_claimable({}) == 0


def test_count_claimable_counts_done_and_unclaimed_only():
    doc = {"progress": {"warmup": 20, "restock": 3, "rare_find": 0, "big_spin": 1, "route": ["RU"]},
           "claimed": {"restock": True}}
    # warmup и big_spin выполнены и не забраны; restock забран; route и rare_find не выполнены
    assert tasks.count_claimable(doc) == 2
