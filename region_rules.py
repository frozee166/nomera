"""Выбор региона для прокрутки (шаг 12А). Чистые функции, БЕЗ базы данных.

Источник названий — `regions_data.REGIONS` (подтверждённые коды; `RU_DISPUTED`, `RU_UNVERIFIED`
и `BY_UNVERIFIED` не используются). Выбирать можно только коды из ПЕРЕСЕЧЕНИЯ `REGIONS` и
`rarity.COUNTRIES[...]["regions"]`: генератор и `classify` знают только коды из `rarity.py`,
а `rarity.py` (веса, редкости, списки регионов) этим модулем не меняется.
Коды остаются строками (у KZ есть ведущие нули).
"""
import game_config as gc
import rarity as rr
import regions_data


def region_supports(country: str, rarity: str, region: str) -> bool:
    """Можно ли получить номер этой редкости с этим регионом (по шаблонам rarity.py)."""
    cls = rr._region_class(country, region)
    return any(t[2] == cls for t in rr._templates(country, rarity))


def supports_all_rarities(country: str, region: str) -> bool:
    """Регион применяется при любой выпавшей редкости. Столичные и «красивые» коды обычной редкости
    не даются (вариант A), поэтому для них False. Из таких кодов клиент берёт кнопку «Случайный»:
    выбранный ею регион должен попасть в номер при любом исходе прокрутки."""
    return all(region_supports(country, r, region) for r in rr.RARITY_RANK)


def _build() -> dict:
    out = {}
    for country, items in regions_data.REGIONS.items():
        if country not in rr.COUNTRIES:
            continue
        known = set(rr.COUNTRIES[country]["regions"])
        seen, rows = set(), []
        for item in items:
            code = item["code"]
            if code in known and code not in seen:
                seen.add(code)
                rows.append({"code": code, "name": item["name"],
                             "all_rarities": supports_all_rarities(country, code)})
        out[country] = rows
    return out


_SELECTABLE = _build()
_CODES = {c: frozenset(x["code"] for x in rows) for c, rows in _SELECTABLE.items()}


def selectable_regions(country: str) -> list[dict]:
    """Список {code, name, all_rarities} для выбора в UI. Для стран без регионов (GE) — пустой."""
    return [dict(x) for x in _SELECTABLE.get(country, ())]


def has_selectable_regions(country: str) -> bool:
    return bool(_SELECTABLE.get(country))


def region_name(country: str, code: str) -> str | None:
    for x in _SELECTABLE.get(country, ()):
        if x["code"] == code:
            return x["name"]
    return None


def resolve_region_choice(country: str, raw) -> str | None:
    """Код выбранного региона или None («случайный»). Неверный выбор -> ValueError с текстом для игрока.
    Вызывать ДО списания попытки."""
    if raw is None or str(raw).strip().casefold() in gc.RANDOM_REGION_ALIASES:
        return None
    name = rr.COUNTRIES[country]["name"]
    if not has_selectable_regions(country):
        raise ValueError(f"В стране «{name}» нет выбора региона.")
    code = rr.normalize_text(raw)
    if code not in _CODES[country]:
        raise ValueError(f"Регион «{str(raw).strip()[:8]}» недоступен для страны «{name}».")
    return code


# Название региона по коду для склада и истории номера (шаг 16); None, если кода нет в справочнике
_REGION_NAMES = {(c, r["code"]): r["name"] for c, rows in regions_data.REGIONS.items() for r in rows}


def region_name(country: str, code: str | None) -> str | None:
    return _REGION_NAMES.get((country, code))
