"""Чистая проверка пользовательского текста для личных сообщений и будущего чата."""
import re
import unicodedata

import config
import dm_config as dc

_LINK_RE = re.compile(
    r"(?:https?://|www\.)\S+|(?:^|[\s(])t\.me(?:/|\b)[^\s]*|"
    r"(?<![@\w])(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}(?:/\S*)?",
    re.IGNORECASE,
)
_MENTION_RE = re.compile(r"(?<!\w)@[A-Za-z0-9_]{3,32}\b")
_REPEAT_RE = re.compile(r"(.)\1{12,}", re.DOTALL)


def clean_text(text: str) -> str:
    """Обрезает края и удаляет управляющие символы, сохраняя остальной текст как есть."""
    if not isinstance(text, str):
        return ""
    return "".join(ch for ch in text.strip() if unicodedata.category(ch) != "Cc")


def text_problem(text: str) -> tuple[str, str] | None:
    """Первая проблема текста как (машинный код, текст для игрока) или None (шаг 21).
    Проверяет длину, управляющие символы, спам-повторы, ссылки и стоп-слова."""
    if not isinstance(text, str):
        return "dm_text_invalid", "Сообщение должно быть текстом."
    value = text.strip()
    if not dc.DM_TEXT_MIN <= len(value) <= dc.DM_TEXT_MAX:
        return "dm_text_length", f"Сообщение должно содержать от {dc.DM_TEXT_MIN} до {dc.DM_TEXT_MAX} символов."
    if any(unicodedata.category(ch) == "Cc" for ch in value):
        return "dm_text_invalid", "Сообщение содержит недопустимые управляющие символы."
    if _REPEAT_RE.search(value):
        return "dm_repeat", "Нельзя отправлять слишком много одинаковых символов подряд."
    if not config.ALLOW_LINKS and (_LINK_RE.search(value) or _MENTION_RE.search(value)):
        return "dm_links", "Ссылки и упоминания в сообщениях запрещены."
    lowered = value.casefold()
    if any(word and word in lowered for word in config.STOP_WORDS):
        return "dm_stop_word", "Сообщение содержит запрещённое слово."
    return None


def check_text(text: str) -> tuple[bool, str | None]:
    """(ok, текст причины) — прежний формат поверх text_problem."""
    problem = text_problem(text)
    return (True, None) if problem is None else (False, problem[1])
