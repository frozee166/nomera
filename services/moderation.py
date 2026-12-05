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


def check_text(text: str) -> tuple[bool, str | None]:
    """Проверяет длину, управляющие символы, спам-повторы, ссылки и стоп-слова."""
    if not isinstance(text, str):
        return False, "Сообщение должно быть текстом."
    value = text.strip()
    if not dc.DM_TEXT_MIN <= len(value) <= dc.DM_TEXT_MAX:
        return False, f"Сообщение должно содержать от {dc.DM_TEXT_MIN} до {dc.DM_TEXT_MAX} символов."
    if any(unicodedata.category(ch) == "Cc" for ch in value):
        return False, "Сообщение содержит недопустимые управляющие символы."
    if _REPEAT_RE.search(value):
        return False, "Нельзя отправлять слишком много одинаковых символов подряд."
    if not config.ALLOW_LINKS and (_LINK_RE.search(value) or _MENTION_RE.search(value)):
        return False, "Ссылки и упоминания в сообщениях запрещены."
    lowered = value.casefold()
    if any(word and word in lowered for word in config.STOP_WORDS):
        return False, "Сообщение содержит запрещённое слово."
    return True, None
