"""Описания номеров (шаг 18З): загрузка data/plate_notes.json в память и строгая проверка.

Вызывается при старте (main.py, lifespan): plate_notes_data.load(). Ошибка в файле даёт
CatalogError со списком ВСЕХ проблем, и сервис не запускается (как cars_data, cosmetics_data).
Если load() ещё не вызывался (импорт в тестах, утилиты), файл читается при первом обращении.

Формат:
  series — {страна: {серия: текст}}: ручные записи по буквам серии. Только страны SERIES_COUNTRIES
           (серия из трёх букв); буквы — из алфавита страны, кириллица и латиница равны
           (ключ приводится к латинице, как rarity.normalize_text);
  digits — {"3"|"4": {цифры: текст}}: ручные записи по цифрам, длина — как у номеров страны
           (RU, KZ, GE — 3 цифры; UA, BY — 4); запись срабатывает только на номере этой длины;
  auto   — {шаблон: текст} для всех AUTO_KINDS (какой шаблон подошёл, решает services/plate_notes).
Текст: непустой, без пробелов по краям, не длиннее TEXT_MAX знаков, не больше двух предложений.
Тексты задаёт только этот файл: код и клиент их не дублируют."""
import json
import logging
import re
from pathlib import Path

import rarity as rr

log = logging.getLogger("nomer-club.plate-notes")

BASE_DIR = Path(__file__).parent
NOTES_PATH = BASE_DIR / "data" / "plate_notes.json"

# Страны, где серия — три буквы подряд и её можно прочитать (KZ — пока пустой словарь)
SERIES_COUNTRIES = ("RU", "KZ")
SERIES_LEN = 3
DIGIT_LENGTHS = tuple(sorted({c["digits"] for c in rr.COUNTRIES.values()}))   # (3, 4)
# Порядок — приоритет автошаблонов (services/plate_notes)
AUTO_KINDS = ("triple_digits", "round", "ladder", "mirror", "triple_letters")
TEXT_MAX = 120
SENTENCES_MAX = 2
_SENTENCE_END = re.compile(r"[.!?…](?=\s|$)")


class CatalogError(RuntimeError):
    """Файл описаний номеров не прошёл проверку."""


_SERIES: dict[tuple[str, str], str] = {}
_DIGITS: dict[str, str] = {}
_AUTO: dict[str, str] = {}
_loaded = False


def _text_errors(where: str, text) -> list[str]:
    if not isinstance(text, str) or not text.strip():
        return [f"{where}: пустой текст"]
    errors = []
    if text != text.strip():
        errors.append(f"{where}: пробелы по краям текста")
    if len(text) > TEXT_MAX:
        errors.append(f"{where}: текст длиннее {TEXT_MAX} знаков ({len(text)})")
    if len(_SENTENCE_END.findall(text)) > SENTENCES_MAX:
        errors.append(f"{where}: больше {SENTENCES_MAX} предложений")
    return errors


def _series_key(country: str, raw: str) -> str | None:
    """Серия -> латиница, если все буквы из алфавита страны и их ровно SERIES_LEN."""
    alphabet = rr.COUNTRIES[country]["alphabet"]
    latin = {rr.normalize_text(ch) for ch in alphabet}
    up = raw.upper()
    key = rr.normalize_text(up)
    if len(up) != SERIES_LEN or len(key) != SERIES_LEN:
        return None
    if any(ch not in alphabet and ch not in latin for ch in up):
        return None
    return key


def validate(raw) -> tuple[dict, dict, dict]:
    """Проверяет сырой JSON и возвращает (series, digits, auto) в нормальном виде:
    series {(страна, серия латиницей): текст}, digits {цифры: текст}, auto {шаблон: текст}."""
    errors: list[str] = []
    if not isinstance(raw, dict):
        raise CatalogError("Описания номеров: ожидается объект JSON")
    extra = set(raw) - {"series", "digits", "auto"}
    if extra:
        errors.append(f"лишние разделы: {sorted(extra)}")

    series: dict[tuple[str, str], str] = {}
    raw_series = raw.get("series", {})
    if not isinstance(raw_series, dict):
        errors.append("series: ожидается объект")
        raw_series = {}
    for country, entries in raw_series.items():
        if country not in SERIES_COUNTRIES:
            errors.append(f"series: страна {country!r} не поддерживает серии (только {SERIES_COUNTRIES})")
            continue
        if not isinstance(entries, dict):
            errors.append(f"series.{country}: ожидается объект")
            continue
        for name, text in entries.items():
            where = f"series.{country}.{name}"
            key = _series_key(country, name) if isinstance(name, str) else None
            if key is None:
                errors.append(f"{where}: серия должна быть из {SERIES_LEN} букв алфавита страны")
                continue
            if (country, key) in series:
                errors.append(f"{where}: повтор серии (кириллица и латиница считаются одинаково)")
            errors += _text_errors(where, text)
            series[(country, key)] = text

    digits: dict[str, str] = {}
    raw_digits = raw.get("digits", {})
    if not isinstance(raw_digits, dict):
        errors.append("digits: ожидается объект")
        raw_digits = {}
    for length, entries in raw_digits.items():
        if length not in {str(n) for n in DIGIT_LENGTHS}:
            errors.append(f"digits: длина {length!r} не из {DIGIT_LENGTHS}")
            continue
        if not isinstance(entries, dict):
            errors.append(f"digits.{length}: ожидается объект")
            continue
        for d, text in entries.items():
            where = f"digits.{length}.{d}"
            if not (isinstance(d, str) and d.isascii() and d.isdigit() and len(d) == int(length)):
                errors.append(f"{where}: ожидается {length} цифры")
                continue
            if set(d) == {"0"}:
                errors.append(f"{where}: цифры номера не бывают из одних нулей")
                continue
            errors += _text_errors(where, text)
            digits[d] = text

    auto: dict[str, str] = {}
    raw_auto = raw.get("auto", {})
    if not isinstance(raw_auto, dict):
        errors.append("auto: ожидается объект")
        raw_auto = {}
    for kind in raw_auto:
        if kind not in AUTO_KINDS:
            errors.append(f"auto: неизвестный шаблон {kind!r}")
    for kind in AUTO_KINDS:
        if kind not in raw_auto:
            errors.append(f"auto: нет текста для шаблона {kind!r}")
            continue
        errors += _text_errors(f"auto.{kind}", raw_auto[kind])
        auto[kind] = raw_auto[kind]

    if errors:
        raise CatalogError("Описания номеров с ошибками:\n  - " + "\n  - ".join(errors))
    return series, digits, auto


def load(path: Path | None = None) -> int:
    """Читает и проверяет файл, кладёт записи в память. Возвращает число ручных записей."""
    global _SERIES, _DIGITS, _AUTO, _loaded
    path = path or NOTES_PATH
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise CatalogError(f"Не найден файл описаний номеров: {path}") from None
    except (OSError, json.JSONDecodeError) as exc:
        raise CatalogError(f"Не удалось прочитать описания номеров {path}: {exc}") from exc
    _SERIES, _DIGITS, _AUTO = validate(raw)
    _loaded = True
    log.info("Описания номеров загружены: серий %d, цифр %d.", len(_SERIES), len(_DIGITS))
    return len(_SERIES) + len(_DIGITS)


def _ensure() -> None:
    if not _loaded:
        load()


def series_text(country: str, letters: str) -> str | None:
    """Ручная запись по серии (буквы латиницей, как в rarity.parse)."""
    _ensure()
    return _SERIES.get((country, letters))


def digits_text(digits: str) -> str | None:
    _ensure()
    return _DIGITS.get(digits)


def auto_text(kind: str) -> str:
    _ensure()
    return _AUTO[kind]
