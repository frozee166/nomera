from tools.preview.server import _preview_parse_plate, _preview_plate, _preview_protection


def test_preview_plate_parser_uses_display_formats_and_ru_homoglyphs():
    ru = _preview_parse_plate("RU", "A777AA 77")
    assert ru["display"] == "А777АА 77"
    assert ru["key"] == "A777AA77"
    assert _preview_parse_plate("BY", "1234 AB-3")["key"] == "1234AB3"


def test_preview_plate_parser_rejects_bad_formats():
    for country, text in (("RU", "А777-АА 77"), ("UA", "ZZ 1234 BB"),
                          ("BY", "1234 AB-8"), ("KZ", "123 ABC 21"),
                          ("GE", "AB-12-CD")):
        try:
            _preview_parse_plate(country, text)
        except ValueError:
            pass
        else:
            raise AssertionError(f"{country} {text} must be rejected")


def test_preview_protection_prefers_auto_rarity_then_antiskip_rules():
    assert _preview_protection({"rarity": "mythic"}, []) == "auto_rarity"
    assert _preview_protection({"rarity": "epic"}, [{"kind": "rarity", "rarity": "epic"}]) == "antiskip_rarity"
    assert _preview_protection({"rarity": "common", "country": "RU", "key": "A123AA77"},
                               [{"kind": "plate", "country": "RU", "key": "A123AA77"}]) == "antiskip_plate"


def test_preview_spin_force_matches_displayed_plate_rarity():
    for country in ("RU", "UA", "BY", "KZ", "GE"):
        for rarity in ("common", "rare", "epic", "legendary", "mythic"):
            plate = _preview_plate(country, 0, rarity)
            parsed = _preview_parse_plate(country, plate["display"])
            assert parsed["rarity"] == rarity
            assert parsed["key"] == plate["key"]
