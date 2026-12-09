"""Шаг 12А: выбор региона при прокрутке (region_rules + issuing.generate_pending_plate)."""
import asyncio

import pytest

import issuing
import rarity as rr
import region_rules as rg
import regions_data


def test_selectable_is_intersection_and_strings():
    for country, rows in regions_data.REGIONS.items():
        got = {x["code"] for x in rg.selectable_regions(country)}
        assert got == {x["code"] for x in rows} & set(rr.COUNTRIES[country]["regions"])
        assert all(isinstance(c, str) for c in got)
    assert {"118", "122", "172", "193"}.isdisjoint(x["code"] for x in rg.selectable_regions("RU"))
    assert "8" not in {x["code"] for x in rg.selectable_regions("BY")}
    assert rg.selectable_regions("GE") == []


def test_no_disputed_or_unverified_codes():
    ru = {x["code"] for x in rg.selectable_regions("RU")}
    bad = {x["code"] for x in regions_data.RU_DISPUTED} | {x["code"] for x in regions_data.RU_UNVERIFIED}
    assert ru.isdisjoint(bad)
    assert {"725", "761", "763", "774"}.isdisjoint(ru)


def test_kz_leading_zeros_preserved():
    kz = [x["code"] for x in rg.selectable_regions("KZ")]
    assert kz[:2] == ["01", "02"] and len(kz) == 20


def test_every_selectable_region_is_generatable_and_classifiable():
    for country in rr.COUNTRIES:
        for x in rg.selectable_regions(country):
            plate = issuing.generate_plate(country, "mythic", x["code"]) \
                if issuing.region_supports(country, "mythic", x["code"]) else None
            assert plate and plate["region"] == x["code"]
            assert rr.classify(country, plate["display"]) == "mythic"


def test_resolve_region_choice():
    assert rg.resolve_region_choice("RU", None) is None
    assert rg.resolve_region_choice("RU", "  ") is None
    assert rg.resolve_region_choice("RU", "Случайный") is None
    assert rg.resolve_region_choice("RU", "77") == "77"
    assert rg.resolve_region_choice("UA", "аа") == "AA"          # кириллица -> латиница
    assert rg.resolve_region_choice("KZ", "02") == "02"
    for country, raw in (("RU", "118"), ("RU", "82"), ("RU", "999"), ("BY", "8"),
                         ("KZ", "2"), ("GE", "77")):
        with pytest.raises(ValueError):
            rg.resolve_region_choice(country, raw)


class _Col:
    async def find_one(self, *a, **k):
        return None


@pytest.fixture
def fake_db(monkeypatch):
    monkeypatch.setattr(issuing, "get_plates", lambda: _Col())
    monkeypatch.setattr(issuing, "get_plate_reservations", lambda: _Col())


def _pending(country, rarity, region):
    return asyncio.run(issuing.generate_pending_plate(country, rarity, region))


def test_common_with_capital_or_beauty_region_not_applied(fake_db):
    for region in ("77", "78"):
        for _ in range(20):
            p = _pending("RU", "common", region)
            assert p["region_applied"] is False
            assert p["region"] not in rr.COUNTRIES["RU"]["capital"] | rr.COUNTRIES["RU"]["beauty"]
            assert p["rarity"] == "common" and rr.classify("RU", p["display"]) == "common"


def test_common_with_plain_region_applied(fake_db):
    p = _pending("RU", "common", "52")
    assert p["region_applied"] is True and p["region"] == "52"


def test_higher_rarities_apply_region_and_keep_rarity(fake_db):
    for rarity in ("rare", "epic", "legendary", "mythic"):
        for region in ("77", "78", "52"):
            p = _pending("RU", rarity, region)
            assert p["region_applied"] is True and p["region"] == region
            assert p["rarity"] == rarity and rr.classify("RU", p["display"]) == rarity
            assert p["rarity_rank"] == rr.RARITY_RANK[rarity]


def test_no_region_requested_is_not_applied(fake_db):
    p = _pending("RU", "rare", None)
    assert p["region_applied"] is False
    p = _pending("GE", "epic", None)
    assert p["region_applied"] is False and p["region"] is None


def test_downgrade_drops_incompatible_region(fake_db, monkeypatch):
    # коллизии на всех ключах rare/epic: редкость падает до common, где 77 не поддерживается
    orig = issuing.generate_plate

    class Busy(_Col):
        async def find_one(self, flt, *a, **k):
            return {"_id": 1} if rr.classify("RU", flt["key"]) != "common" else None

    monkeypatch.setattr(issuing, "get_plates", lambda: Busy())
    p = _pending("RU", "rare", "77")
    assert p["rarity"] == "common" and p["region_applied"] is False
    assert rr.classify("RU", p["display"]) == "common"
    assert orig is issuing.generate_plate


def test_all_rarities_flag_matches_generator():
    for country in rr.COUNTRIES:
        for x in rg.selectable_regions(country):
            want = all(issuing.region_supports(country, r, x["code"]) for r in rr.RARITY_RANK)
            assert x["all_rarities"] is want
    flags = {x["code"]: x["all_rarities"] for x in rg.selectable_regions("RU")}
    assert flags["77"] is False and flags["78"] is False and flags["52"] is True
    assert any(flags.values())
    assert {x["code"]: x["all_rarities"] for x in rg.selectable_regions("BY")}["7"] is False


def test_random_button_region_applies_on_every_spin(fake_db):
    """Баг «Случайный»: после нажатия кнопки регион должен закрепиться. Клиент берёт код с all_rarities
    и отправляет его в каждом прокруте; два прокрута подряд при любой редкости дают этот регион."""
    import random
    rnd = random.Random(7)
    for country in ("RU", "UA", "BY", "KZ"):
        pool = [x["code"] for x in rg.selectable_regions(country) if x["all_rarities"]]
        for _ in range(15):
            code = rnd.choice(pool)
            for rarity in (rnd.choice(list(rr.RARITY_RANK)), rnd.choice(list(rr.RARITY_RANK))):
                p = _pending(country, rarity, code)
                assert p["region_applied"] is True and p["region"] == code
                assert rr.classify(country, p["display"]) == p["rarity"] == rarity
