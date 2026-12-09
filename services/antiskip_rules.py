"""Чистые правила ручного сохранения выпавшего номера и антискипа."""
import math
import re
from datetime import datetime, timedelta

import config
import rarity as rr


_RU_LATIN_TO_CYR = {rr._CYR2LAT[ch]: ch for ch in rr.COUNTRIES["RU"]["alphabet"]}
_RU_INPUT_LETTERS = rr.COUNTRIES["RU"]["alphabet"] + "".join(_RU_LATIN_TO_CYR)
_FORMATS = {
    "RU": re.compile(rf"([{re.escape(_RU_INPUT_LETTERS)}])(\d{{3}})([{re.escape(_RU_INPUT_LETTERS)}]{{2}})\s+(\d{{2,3}})$", re.IGNORECASE),
    "UA": re.compile(r"([A-Z]{2})\s+(\d{4})\s+([A-Z]{2})$", re.IGNORECASE),
    "BY": re.compile(r"(\d{4})\s+([A-Z]{2})-([1-7])$", re.IGNORECASE),
    "KZ": re.compile(r"(\d{3})\s+([A-Z]{3})\s+(\d{2})$", re.IGNORECASE),
    "GE": re.compile(r"([A-Z]{2})-(\d{3})-([A-Z]{2})$", re.IGNORECASE),
}


def parse_plate(country: str, text: str) -> dict:
    """Строго разбирает отображаемый формат страны и классифицирует теми же правилами, что spin."""
    if not isinstance(country, str) or not isinstance(text, str):
        raise ValueError("Укажите страну и номер текстом.")
    country = country.strip().upper()
    pattern = _FORMATS.get(country)
    if pattern is None:
        raise ValueError("Неизвестная страна.")
    match = pattern.fullmatch(text.strip())
    if match is None:
        raise ValueError("Номер не соответствует формату страны.")

    groups = [part.upper() for part in match.groups()]
    if country == "RU":
        first, digits, tail, region = groups
        letters = "".join(_RU_LATIN_TO_CYR.get(ch, ch) for ch in first + tail)
        display = f"{letters[0]}{digits}{letters[1:]} {region}"
    elif country == "UA":
        region, digits, letters = groups
        display = f"{region} {digits} {letters}"
    elif country == "BY":
        digits, letters, region = groups
        display = f"{digits} {letters}-{region}"
    elif country == "KZ":
        digits, letters, region = groups
        display = f"{digits} {letters} {region}"
    else:
        left, digits, right = groups
        display = f"{left}-{digits}-{right}"

    rarity = rr.classify(country, display)
    return {"country": country, "display": display,
            "key": rr.normalize_key(country, display), "rarity": rarity,
            "region": rr._parse(country, display)[2]}


def protection_match(plate: dict, items: list[dict] | None) -> str | None:
    """Возвращает причину защиты; автоматическая редкость имеет наивысший приоритет."""
    rarity = plate.get("rarity")
    if rarity in config.AUTO_PROTECTED_RARITIES:
        return "auto_rarity"
    for item in items or []:
        if item.get("kind") == "rarity" and item.get("rarity") == rarity:
            return "antiskip_rarity"
    for item in items or []:
        if (item.get("kind") == "plate" and item.get("country") == plate.get("country")
                and item.get("key") == plate.get("key")):
            return "antiskip_plate"
    return None


def make_pending(plate: dict, items: list[dict] | None, now: datetime,
                 pending_id: str, lock_seconds: int | None = None) -> dict:
    matched = protection_match(plate, items)
    protected = matched is not None
    seconds = config.ANTISKIP_LOCK_SECONDS if lock_seconds is None else lock_seconds
    return {
        "id": pending_id,
        "plate": {key: plate[key] for key in
                  ("country", "key", "display", "region", "rarity", "rarity_rank")},
        "spun_at": now,
        "protected": protected,
        "matched": matched,
        "lock_until": now + timedelta(seconds=seconds) if protected else None,
    }


def retry_after(lock_until: datetime | None, now: datetime) -> int:
    if lock_until is None:
        return 0
    return max(0, math.ceil((lock_until - now).total_seconds()))


def pending_status(pending: dict | None, now: datetime, public_plate) -> dict | None:
    if pending is None:
        return None
    return {
        "plate": public_plate(pending["plate"]),
        "protected": bool(pending.get("protected")),
        "matched": pending.get("matched"),
        "lock_seconds_left": retry_after(pending.get("lock_until"), now),
    }


def replacement_error(pending: dict | None, now: datetime,
                      confirm_skip: bool) -> dict | None:
    """Правила замены pending. Сначала истекает короткий lock, затем нужно подтверждение."""
    if pending is None:
        return None
    left = retry_after(pending.get("lock_until"), now)
    if left:
        return {"code": "spin_locked", "retry_after": left}
    if pending.get("protected") and not confirm_skip:
        return {"code": "skip_confirm_required"}
    return None


def pending_for_claim(pending: dict | None, expected_id: str) -> dict | None:
    """Идентификатор защищает claim от гонки с заменой pending; повторный вызов вернёт None."""
    if pending is None or pending.get("id") != expected_id:
        return None
    return pending


def request_mode(manual_claim: bool) -> str:
    """Без флага manual_claim запрос считается legacy; с шага 13Б POST /api/spin его отклоняет (410)."""
    return "manual" if manual_claim is True else "legacy"
