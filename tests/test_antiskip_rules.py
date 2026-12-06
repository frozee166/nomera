from datetime import datetime, timedelta, timezone

from services.antiskip_rules import (make_pending, parse_plate, pending_for_claim,
                                     pending_status, protection_match, replacement_error,
                                     request_mode, retry_after)


def test_preview_parser_normalizes_ru_homoglyphs_and_formats_all_countries():
    ru = parse_plate("ru", "A777AA 77")
    assert ru == {"country": "RU", "display": "А777АА 77", "key": "A777AA77",
                  "rarity": "mythic", "region": "77"}
    assert parse_plate("UA", "AA 1234 BB")["key"] == "AA1234BB"
    assert parse_plate("BY", "1234 AB-3")["key"] == "1234AB3"
    assert parse_plate("KZ", "123 ABC 02")["key"] == "123ABC02"
    assert parse_plate("GE", "AB-123-CD")["key"] == "AB123CD"


def test_preview_parser_rejects_noncanonical_formats_and_bad_regions():
    for country, text in (("RU", "А777-АА 77"), ("UA", "ZZ 1234 BB"),
                          ("BY", "1234 AB-8"), ("KZ", "123 ABC 21"),
                          ("GE", "AB-12-CD")):
        try:
            parse_plate(country, text)
        except ValueError:
            pass
        else:
            raise AssertionError(f"{country} {text} must be rejected")


def test_protection_match_priority_and_match_kinds():
    plate = {"country": "RU", "key": "A777AA77", "rarity": "epic"}
    assert protection_match({**plate, "rarity": "legendary"}, []) == "auto_rarity"
    assert protection_match(plate, [{"kind": "rarity", "rarity": "epic"}]) == "antiskip_rarity"
    assert protection_match(plate, [{"kind": "plate", "country": "RU", "key": "A777AA77"}]) == "antiskip_plate"
    assert protection_match(plate, [{"kind": "plate", "country": "BY", "key": "A777AA77"}]) is None


def test_lock_deadline_and_retry_after_round_up():
    now = datetime(2026, 12, 6, tzinfo=timezone.utc)
    pending = make_pending({"country": "RU", "key": "A777AA77", "display": "А777АА 77",
                            "region": "77", "rarity": "mythic", "rarity_rank": 4}, [], now, "id-1")
    assert pending["lock_until"] == now + timedelta(seconds=5)
    assert retry_after(pending["lock_until"], now + timedelta(milliseconds=4100)) == 1
    assert retry_after(pending["lock_until"], now + timedelta(seconds=5)) == 0


def test_locked_spin_takes_precedence_then_requires_skip_confirmation():
    now = datetime(2026, 12, 6, tzinfo=timezone.utc)
    pending = {"protected": True, "lock_until": now + timedelta(seconds=2)}
    assert replacement_error(pending, now, True) == {"code": "spin_locked", "retry_after": 2}
    assert replacement_error(pending, now + timedelta(seconds=2), False) == {
        "code": "skip_confirm_required"}
    assert replacement_error(pending, now + timedelta(seconds=2), True) is None
    assert replacement_error(None, now, False) is None


def test_pending_status_is_public_and_claim_identifier_is_one_time():
    now = datetime(2026, 12, 6, tzinfo=timezone.utc)
    pending = {"id": "roll-1", "plate": {"country": "RU", "key": "A777AA77"},
               "protected": False, "matched": None, "lock_until": None}
    public = pending_status(pending, now, lambda plate: {"id": "RU:A777AA77"})
    assert public == {"plate": {"id": "RU:A777AA77"}, "protected": False,
                      "matched": None, "lock_seconds_left": 0}
    claimed = pending_for_claim(pending, "roll-1")
    assert claimed is pending
    pending = None  # successful atomic claim removes it from the user document
    assert pending_for_claim(pending, "roll-1") is None
    assert pending_for_claim({"id": "new-roll"}, "roll-1") is None


def test_absent_manual_claim_flag_keeps_legacy_route():
    assert request_mode(False) == "legacy"
    assert request_mode(True) == "manual"
