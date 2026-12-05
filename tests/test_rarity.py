"""Тесты редкости автономеров. Запуск из корня репозитория:  pytest -q"""
import os
import sys

# Запасной путь на случай запуска без pytest.ini
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import rarity as rr  # noqa: E402

# (страна, номер, ожидаемая редкость). По 6+ проверок на страну.
KNOWN = [
    # --- Россия (кириллица) ---
    ("RU", "К482НТ 52", "common"),
    ("RU", "В112ЕК 56", "rare"),        # две одинаковые цифры
    ("RU", "Е358ММ 56", "rare"),        # одинаковые буквы
    ("RU", "К482НТ 78", "rare"),        # красивый регион (СПб)
    ("RU", "К482НТ 77", "rare"),        # столичный регион
    ("RU", "К333НТ 56", "epic"),        # три одинаковые цифры
    ("RU", "Т121ОР 56", "epic"),        # зеркало
    ("RU", "Е123КХ 56", "epic"),        # лесенка
    ("RU", "М777ТС 56", "legendary"),
    ("RU", "Н500ВС 56", "legendary"),   # ровная сотня
    ("RU", "С001КМ 56", "legendary"),
    ("RU", "А777АА 77", "mythic"),
    ("RU", "О001ОО 97", "mythic"),
    ("RU", "А777АА 56", "mythic"),      # легендарные цифры + одинаковые буквы
    ("RU", "К333КК 77", "mythic"),      # тройные цифры + одинаковые буквы + столица
    ("RU", "К333КК 56", "epic"),        # то же, но не столичный регион
    ("RU", "К333НК 177", "epic"),
    # --- Украина ---
    ("UA", "BA 4857 KM", "common"),
    ("UA", "BA 1123 KM", "rare"),
    ("UA", "BA 4857 CC", "rare"),       # одинаковые буквы суффикса
    ("UA", "AX 4857 KM", "rare"),       # красивый регион (Харьков)
    ("UA", "BA 3331 KM", "epic"),
    ("UA", "BA 1221 KM", "epic"),
    ("UA", "BA 1234 KM", "epic"),
    ("UA", "BA 0007 KM", "legendary"),
    ("UA", "BA 5000 KM", "legendary"),
    ("UA", "BA 7777 KM", "legendary"),
    ("UA", "BA 7777 CC", "mythic"),
    ("UA", "AA 3331 KK", "mythic"),     # тройные + одинаковые + Киев
    ("UA", "KA 0001 BB", "mythic"),
    ("UA", "AA 3331 KM", "epic"),
    # --- Беларусь ---
    ("BY", "4857 KM-3", "common"),
    ("BY", "4857 KM-7", "rare"),        # Минск
    ("BY", "1123 KM-3", "rare"),
    ("BY", "3331 KM-3", "epic"),
    ("BY", "1221 KM-3", "epic"),
    ("BY", "1234 KM-3", "epic"),
    ("BY", "0007 KM-3", "legendary"),
    ("BY", "7777 KM-3", "legendary"),
    ("BY", "5000 KM-3", "legendary"),
    ("BY", "7777 AA-3", "mythic"),
    ("BY", "3331 AA-7", "mythic"),
    ("BY", "0001 TT-1", "mythic"),
    # --- Казахстан ---
    ("KZ", "482 KMT 09", "common"),
    ("KZ", "112 KMT 09", "rare"),
    ("KZ", "482 KKT 09", "rare"),
    ("KZ", "482 KMT 02", "rare"),       # Алматы
    ("KZ", "333 KMT 09", "epic"),
    ("KZ", "121 KMT 09", "epic"),
    ("KZ", "123 KMT 09", "epic"),
    ("KZ", "777 KMT 09", "legendary"),
    ("KZ", "500 KMT 09", "legendary"),
    ("KZ", "001 KMT 09", "legendary"),
    ("KZ", "777 AAA 09", "mythic"),
    ("KZ", "333 AAA 02", "mythic"),
    ("KZ", "007 BBB 05", "mythic"),
    ("KZ", "333 AAA 09", "epic"),
    # --- Грузия (региона нет) ---
    ("GE", "KM-482-TB", "common"),
    ("GE", "KM-112-TB", "rare"),
    ("GE", "KK-482-TB", "rare"),
    ("GE", "KM-333-TB", "epic"),
    ("GE", "KM-121-TB", "epic"),
    ("GE", "KM-123-TB", "epic"),
    ("GE", "KM-777-TB", "legendary"),
    ("GE", "KM-500-TB", "legendary"),
    ("GE", "AA-777-BC", "legendary"),   # пара, но не «одинаковые»
    ("GE", "AA-777-BB", "mythic"),
    ("GE", "AA-333-BB", "mythic"),
    ("GE", "KK-001-TT", "mythic"),
]


def test_classify_known_plates():
    for country, plate, expected in KNOWN:
        got = rr.classify(country, plate)
        assert got == expected, f"{country} {plate}: ожидали {expected}, получили {got}"


def test_at_least_six_known_per_country():
    for country in rr.COUNTRIES:
        assert sum(1 for c, _, _ in KNOWN if c == country) >= 6


def test_generate_matches_requested_rarity():
    """Для каждой пары (страна, редкость): 500 генераций, и все с нужной редкостью."""
    for country in rr.COUNTRIES:
        for rarity in rr.RARITIES:
            for _ in range(500):
                g = rr.generate(country, rarity)
                assert set(g) == {"text", "key", "region", "display"}
                got = rr.classify(country, g["display"])
                assert got == rarity, f"{country}/{rarity}: {g['display']} -> {got}"
                assert rr.classify(country, g["text"]) == rarity
                assert g["key"] == rr.normalize_key(country, g["display"])
                if country == "GE":
                    assert g["region"] is None
                else:
                    assert g["region"]


def test_generate_formats():
    for country, sample in (("RU", "А777АА 77"), ("UA", "AA 1234 BB"), ("BY", "1234 AB-7"),
                            ("KZ", "123 ABC 02"), ("GE", "AB-123-CD")):
        g = rr.generate(country, "common")
        assert len(g["display"]) == len(sample) or country == "RU"


def test_normalize_key_cyrillic_equals_latin():
    assert rr.normalize_key("RU", "А777АА 77") == rr.normalize_key("RU", "A777AA 77") == "A777AA77"
    assert rr.normalize_key("RU", "у123хе 197") == "Y123XE197"          # У -> Y, Х -> X
    assert rr.normalize_key("BY", "1234 ab-7") == "1234AB7"
    assert rr.normalize_key("UA", "аа 1234 вв") == "AA1234BB"
    assert rr.normalize_key("GE", "ab-123-cd") == "AB123CD"
    assert rr.normalize_key("KZ", "123 abc 02") == "123ABC02"


def test_classify_cyrillic_and_latin_are_equal():
    assert rr.classify("RU", "А777АА 77") == rr.classify("RU", "A777AA77") == "mythic"
    assert rr.classify("UA", "АА 7777 ВВ") == rr.classify("UA", "AA-7777-BB") == "mythic"


def test_ru_alphabet_is_cyrillic():
    assert all(ord(ch) > 127 for ch in rr.COUNTRIES["RU"]["alphabet"])


def test_invalid_plates_raise():
    bad = [("RU", "А000АА 77"), ("RU", "А777АА 20"), ("UA", "ZZ 1234 BB"), ("BY", "1234 AB-8"),
           ("KZ", "123 ABC 21"), ("GE", "AB-12-CD"), ("RU", "Б777АА 77")]
    for country, plate in bad:
        try:
            rr.classify(country, plate)
        except ValueError:
            continue
        raise AssertionError(f"{country} {plate} должен быть отвергнут")


def test_weights_sum_and_order():
    assert abs(sum(rr.RARITY_WEIGHTS.values()) - 100) < 1e-9
    assert set(rr.RARITY_WEIGHTS) == set(rr.RARITIES)
    assert rr.downgrade("mythic") == "legendary" and rr.downgrade("common") is None


def test_pick_rarity_distribution_is_sane():
    n = 20000
    counts = {r: 0 for r in rr.RARITIES}
    for _ in range(n):
        counts[rr.pick_rarity()] += 1
    assert 0.66 < counts["common"] / n < 0.74
    assert 0.19 < counts["rare"] / n < 0.25
    assert counts["mythic"] / n < 0.01
