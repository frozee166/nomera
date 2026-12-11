"""Описания номеров (шаг 18З): data/plate_notes.json, plate_notes_data, services/plate_notes."""
import copy
import json

import pytest

import issuing
import plate_notes_data as data
from services.plate_notes import note_for, with_note

RAW = json.loads(data.NOTES_PATH.read_text(encoding="utf-8"))
T = RAW["auto"]


@pytest.fixture(autouse=True)
def _loaded():
    data.load()


# ---------- приоритет ----------
def test_manual_series_beats_manual_digits_and_auto():
    assert note_for("RU", "К777ОТ 77") == RAW["series"]["RU"]["КОТ"]
    assert note_for("RU", "О123ОО 77") == RAW["series"]["RU"]["ООО"]


def test_manual_digits_beat_auto():
    assert note_for("RU", "А777ВС 77") == RAW["digits"]["3"]["777"]   # не «три одинаковые цифры»
    assert note_for("RU", "А101ВС 77") == RAW["digits"]["3"]["101"]   # не «зеркальные»


@pytest.mark.parametrize("plate, kind", [
    ("А500ВС 77", "round"),
    ("А111ВС 77", "triple_digits"),   # и зеркальное, но три одинаковые выше
    ("А123ВС 77", "ladder"),
    ("А321ВС 77", "ladder"),
    ("А303ВС 77", "mirror"),
    ("В121ВВ 77", "mirror"),          # шаблон цифр выше трёх одинаковых букв
    ("В512ВВ 77", "triple_letters"),
])
def test_auto_order(plate, kind):
    assert note_for("RU", plate) == T[kind]


def test_plain_plate_has_no_note_and_pair_of_letters_is_not_described():
    assert note_for("RU", "А512ВС 77") is None
    assert note_for("RU", "А512ВВ 77") is None   # пара букв — шаблона нет


# ---------- регистр, раскладка, страны ----------
def test_cyrillic_latin_and_case_give_same_result():
    expected = RAW["series"]["RU"]["КОТ"]
    for plate in ("К512ОТ 77", "K512OT77", "k512ot77", "к512от 77", "К 512 ОТ-77"):
        assert note_for("RU", plate) == expected


def test_ru_series_does_not_apply_to_other_countries():
    assert note_for("KZ", "512 KOT 01") is None
    assert note_for("GE", "KO-512-TA") is None
    assert note_for("KZ", "512 AAA 01") == T["triple_letters"]
    assert note_for("GE", "AA-512-AB") is None   # у GE серия из 4 букв


def test_four_digit_countries_use_own_entries():
    assert note_for("UA", "AA 7777 KX") == RAW["digits"]["4"]["7777"]
    assert note_for("BY", "8888 AB-7") == RAW["digits"]["4"]["8888"]
    assert note_for("UA", "AA 0777 KX") == T["triple_digits"]   # «777» из 3-значных не срабатывает
    assert note_for("BY", "1234 AB-7") == T["ladder"]
    assert note_for("BY", "1221 AB-7") == T["mirror"]
    # круглое выше трёх одинаковых: у 4-значных круглых всегда есть «000»
    assert note_for("UA", "AA 3000 KX") == T["round"]
    assert note_for("BY", "1000 AB-7") == T["round"]
    assert note_for("UA", "AA 0007 KX") == T["triple_digits"]   # три нуля подряд, не круглое
    assert note_for("UA", "AA 0100 KX") is None                  # ведущий ноль — не круглое


@pytest.mark.parametrize("country, plate", [
    ("RU", "А000ВС 77"), ("KZ", "000 ABC 01"), ("GE", "AB-000-CD"),
    ("UA", "AA 0000 KX"), ("BY", "0000 AB-7"),
])
def test_all_zero_digits_give_no_note(country, plate):
    assert note_for(country, plate) is None   # такого номера не бывает (rarity.parse отклоняет)
    assert note_for("UA", "AA 5128 KX") is None


def test_three_digit_entries_apply_in_ge_and_kz():
    assert note_for("GE", "AB-911-CD") == RAW["digits"]["3"]["911"]
    assert note_for("KZ", "404 ABC 01") == RAW["digits"]["3"]["404"]


@pytest.mark.parametrize("country, plate", [("RU", "bad"), ("XX", "А777ВС77"), ("RU", None), ("RU", "")])
def test_bad_input_gives_none(country, plate):
    assert note_for(country, plate) is None


def test_with_note_adds_field_only_when_present():
    assert with_note({"id": 1}, "RU", "А777ВС 77") == {"id": 1, "note": RAW["digits"]["3"]["777"]}
    assert with_note({"id": 1}, "RU", "А512ВС 77") == {"id": 1}


def test_public_plate_for_pickers_has_no_note():
    doc = {"country": "RU", "key": "A777BC77", "display": "А777ВС 77", "rarity": "epic", "region": "77"}
    assert "note" not in issuing.public_plate(doc)


# ---------- файл ----------
def test_file_content_counts_and_limits():
    assert set(RAW["series"]) == {"RU", "KZ"} and RAW["series"]["KZ"] == {}
    assert len(RAW["series"]["RU"]) == 6
    assert len(RAW["digits"]["3"]) == 13 and set(RAW["digits"]["4"]) == {"7777", "8888"}
    assert tuple(RAW["auto"]) == data.AUTO_KINDS
    texts = [t for c in RAW["series"].values() for t in c.values()]
    texts += [t for c in RAW["digits"].values() for t in c.values()] + list(RAW["auto"].values())
    assert texts and all(0 < len(t) <= data.TEXT_MAX for t in texts)


def _bad(mutate) -> str:
    raw = copy.deepcopy(RAW)
    mutate(raw)
    with pytest.raises(data.CatalogError) as e:
        data.validate(raw)
    return str(e.value)


def test_validate_accepts_real_file():
    series, digits, auto = data.validate(RAW)
    assert ("RU", "KOT") in series and "7777" in digits and set(auto) == set(data.AUTO_KINDS)


@pytest.mark.parametrize("mutate, needle", [
    (lambda r: r["series"].update({"UA": {"AB": "x."}}), "не поддерживает серии"),
    (lambda r: r["series"]["RU"].update({"ЛЕВ": "x."}), "алфавита страны"),
    (lambda r: r["series"]["RU"].update({"КО": "x."}), "алфавита страны"),
    (lambda r: r["series"]["RU"].update({"KOT": "x."}), "повтор серии"),
    (lambda r: r["series"]["KZ"].update({"КОТ": "x."}), "алфавита страны"),
    (lambda r: r["digits"].update({"5": {"12345": "x."}}), "длина"),
    (lambda r: r["digits"]["3"].update({"77": "x."}), "3 цифры"),
    (lambda r: r["digits"]["4"].update({"0000": "x."}), "одних нулей"),
    (lambda r: r["digits"]["3"].update({"123": ""}), "пустой текст"),
    (lambda r: r["digits"]["3"].update({"123": " x."}), "пробелы"),
    (lambda r: r["digits"]["3"].update({"123": "x" * 121}), "длиннее 120"),
    (lambda r: r["digits"]["3"].update({"123": "Раз. Два. Три."}), "предложений"),
    (lambda r: r["auto"].pop("mirror"), "нет текста"),
    (lambda r: r["auto"].update({"pair_letters": "x."}), "неизвестный шаблон"),
    (lambda r: r.update({"extra": {}}), "лишние разделы"),
])
def test_validate_rejects(mutate, needle):
    assert needle in _bad(mutate)


def test_validate_lists_all_errors():
    def mutate(r):
        r["series"]["RU"]["ЛЕВ"] = "x."
        r["auto"].pop("round")
    msg = _bad(mutate)
    assert "ЛЕВ" in msg and "round" in msg


def test_load_missing_file(tmp_path):
    with pytest.raises(data.CatalogError, match="Не найден"):
        data.load(tmp_path / "nope.json")
