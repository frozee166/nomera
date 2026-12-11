"""Описание номера (шаг 18З): одна короткая строка «чем интересен номер».

Чистые функции, без базы. Тексты — только из data/plate_notes.json (plate_notes_data).
Приоритет: ручная серия > ручные цифры > автошаблон. Автошаблоны по порядку:
круглое > три одинаковые цифры подряд > лесенка > зеркальное > три одинаковые буквы серии.
Проверки цифр общие с правилами редкости (rarity.has_triple, is_round, is_ladder, is_mirror).
«Три одинаковые буквы» — только у серии из трёх букв (RU, KZ); пара букв не описывается.

Описание считает сервер на лету и кладёт полем note только в DTO для показа номера
(склад, номера игрока, рынок, поиск номера, история номера); пустое — поля нет."""
import plate_notes_data as data
import rarity as rr


def _auto_kind(digits: str, letters: str) -> str | None:
    if rr.is_round(digits):          # выше трёх одинаковых: у «3000» всегда есть «000»
        return "round"
    if rr.has_triple(digits):
        return "triple_digits"
    if rr.is_ladder(digits):
        return "ladder"
    if rr.is_mirror(digits):
        return "mirror"
    if len(letters) == data.SERIES_LEN and len(set(letters)) == 1:
        return "triple_letters"
    return None


def note_for(country: str, plate: str) -> str | None:
    """Описание номера или None. plate — ключ или display в любом написании.
    Неизвестная страна или неверный формат -> None (показ номера не ломается)."""
    try:
        digits, letters, _region = rr.parse(country, plate)
    except (ValueError, TypeError):
        return None
    text = data.series_text(country, letters) or data.digits_text(digits)
    if text:
        return text
    kind = _auto_kind(digits, letters)
    return data.auto_text(kind) if kind else None


def with_note(dto: dict, country: str, plate: str) -> dict:
    """Добавляет к DTO поле note, если описание есть. Возвращает тот же dict."""
    note = note_for(country, plate)
    if note:
        dto["note"] = note
    return dto
