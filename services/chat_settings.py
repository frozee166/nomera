"""Настройки общего чата, которые меняет админ без деплоя (шаг 23): «только чтение» и пауза.

Хранятся в admin_settings, документ {_id: "chat", read_only, slow_seconds, updated_at, updated_by}.
Чтение — с коротким кешем в памяти процесса (CHAT_SETTINGS_CACHE_SECONDS): изменение применяется
за секунды и в других процессах; в своём процессе save() сбрасывает кеш сразу."""
import time

import chat_config as cc
from db import get_admin_settings
from services.chat_rules import normalize_settings

DOC_ID = "chat"
_cache: dict = {"at": 0.0, "value": None}


async def get() -> dict:
    """{read_only, slow_seconds}; нет документа — значения по умолчанию."""
    now = time.monotonic()
    if _cache["value"] is not None and now - _cache["at"] < cc.CHAT_SETTINGS_CACHE_SECONDS:
        return dict(_cache["value"])
    doc = await get_admin_settings().find_one({"_id": DOC_ID})
    value = normalize_settings(doc)
    _cache.update(at=now, value=value)
    return dict(value)


def remember(value: dict) -> None:
    """Сохранить свежие настройки в кеш (после записи админом)."""
    _cache.update(at=time.monotonic(), value=normalize_settings(value))


def reset_cache() -> None:
    _cache.update(at=0.0, value=None)
