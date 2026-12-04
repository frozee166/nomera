"""Типы и шансы: GET /api/info/odds.

Все числа берутся из конфигов (rarity.py, game_config.py, market_rules.py) в момент запроса,
поэтому цифры на экране не могут разойтись с игровой логикой. Единственное, что кешируется,
это примеры номеров: они генерируются через rr.generate один раз при старте сервиса.

Тексты правил редкости собраны из таблицы в шапке rarity.py. Всё, что в них можно взять
из конфига (легендарные цифры, страны по числу цифр), берётся оттуда. Если поменяете САМИ
правила классификации в rarity.py, обновите и тексты в _rarity_rules() / _LETTER_RULES."""
import logging

from fastapi import APIRouter, Depends

import game_config as gc
import market_rules as mr
import rarity as rr
from auth import get_current_user

log = logging.getLogger("nomer-club.info")
router = APIRouter(prefix="/api", tags=["info"])


# ---------- Примеры номеров (генерируются один раз при старте) ----------
def _build_examples() -> dict[str, dict[str, str | None]]:
    """{страна: {редкость: пример номера}}. Ошибка генерации одного примера не роняет сервис."""
    out: dict[str, dict[str, str | None]] = {}
    for code in rr.COUNTRIES:
        row: dict[str, str | None] = {}
        for rarity in rr.RARITIES:
            try:
                row[rarity] = rr.generate(code, rarity)["display"]
            except Exception:
                log.exception("Не удалось сгенерировать пример %s/%s", code, rarity)
                row[rarity] = None
        out[code] = row
    return out


_EXAMPLES = _build_examples()


# ---------- Тексты правил ----------
# Правила по буквам зависят от страны (см. таблицу в rarity.py)
_LETTER_RULES = {
    "RU": {"pair": "Две последние буквы равны (К777НН, но не ННН).",
           "uniform": "Все три буквы одинаковые (ААА)."},
    "UA": {"pair": None,
           "uniform": "Две буквы суффикса одинаковые (ВВ)."},
    "BY": {"pair": None,
           "uniform": "Две буквы суффикса одинаковые (ВВ)."},
    "KZ": {"pair": "Две соседние буквы равны (AAB, ABB).",
           "uniform": "Все три буквы одинаковые (AAA)."},
    "GE": {"pair": "Удвоена одна из групп (AA-123-CD или AB-123-CC).",
           "uniform": "Обе группы удвоены (AA-123-BB)."},
}


def _countries_with(digits: int | None = None, regions: bool | None = None) -> str:
    """Коды стран через запятую по числу цифр и/или по наличию региона."""
    codes = []
    for code, c in rr.COUNTRIES.items():
        if digits is not None and c["digits"] != digits:
            continue
        if regions is not None and bool(c["regions"]) != regions:
            continue
        codes.append(code)
    return ", ".join(codes)


def _rarity_rules() -> dict[str, dict]:
    """Описание и список правил для каждой редкости, человеческим языком."""
    leg3 = ", ".join(sorted(rr.LEGENDARY_DIGITS[3]))
    leg4 = ", ".join(sorted(rr.LEGENDARY_DIGITS[4]))
    c3, c4 = _countries_with(digits=3), _countries_with(digits=4)
    no_region = _countries_with(regions=False)
    return {
        "common": {
            "description": "Всё остальное: ни одно правило более высокой редкости не сработало.",
            "rules": [],
        },
        "rare": {
            "description": "Две одинаковые цифры подряд, пара или одинаковые буквы, "
                           "либо столичный или «красивый» регион.",
            "rules": [
                "Две одинаковые цифры подряд (112, 1123).",
                "Пара букв или одинаковые буквы (правила по странам ниже).",
                "Столичный или «красивый» регион (списки по странам ниже).",
            ],
        },
        "epic": {
            "description": "Три одинаковые цифры подряд, зеркало или лесенка.",
            "rules": [
                "Три одинаковые цифры подряд (333, 3331).",
                "Зеркало (121, 1221).",
                "Лесенка по всей цифровой части (123, 789, 321, 4567).",
            ],
        },
        "legendary": {
            "description": "Особые цифры: 777, 001, 007, ровные сотни и тысячи.",
            "rules": [
                f"Для 3 цифр ({c3}): {leg3}, ровные сотни (200, 500, …).",
                f"Для 4 цифр ({c4}): {leg4}, ровные тысячи (2000, 5000, …), "
                "четыре одинаковые цифры.",
            ],
        },
        "mythic": {
            "description": "Самое редкое: особые цифры или тройные цифры вместе с "
                           "одинаковыми буквами.",
            "rules": [
                "Легендарные цифры + одинаковые буквы (А777АА, О001ОО, AA-777-BB).",
                "Тройные цифры + одинаковые буквы + столичный регион (К333КК 77).",
                f"Где региона нет ({no_region}), достаточно тройных цифр и одинаковых букв.",
            ],
        },
    }


RULES_NOTE = ("Итоговая редкость номера равна наивысшей из сработавших правил. "
              "Мифический номер перекрывает все остальные правила.")


# ---------- Сборка ответа ----------
def _weights_percent() -> dict[str, float]:
    """Веса выпадения в процентах. Нормируем на сумму, чтобы ответ всегда давал 100%."""
    total = sum(rr.RARITY_WEIGHTS[r] for r in rr.RARITIES)
    return {r: round(rr.RARITY_WEIGHTS[r] / total * 100, 4) for r in rr.RARITIES}


def _format_mask(code: str) -> str | None:
    """Маска формата, выведенная из реального примера: цифра -> 0, буква -> A."""
    example = _EXAMPLES.get(code, {}).get("common")
    if not example:
        return None
    return "".join("0" if ch.isdigit() else ("A" if ch.isalpha() else ch) for ch in example)


def _rarities_out() -> list[dict]:
    weights = _weights_percent()
    rules = _rarity_rules()
    return [{
        "id": r,
        "name": rr.RARITY_NAMES_RU[r],
        "weight_percent": weights[r],
        "description": rules[r]["description"],
        "rules": rules[r]["rules"],
        "upgrade_points": gc.UPGRADE_POINTS.get(r),
        "score_points": gc.SCORE_POINTS.get(r),
    } for r in rr.RARITIES]


def _countries_out() -> list[dict]:
    out = []
    for code, c in rr.COUNTRIES.items():
        regions = c["regions"]
        out.append({
            "code": code,
            "name": c["name"],
            "digits": c["digits"],
            "format_mask": _format_mask(code),
            "alphabet": list(c["alphabet"]),
            "has_regions": bool(regions),
            "regions_count": len(regions),
            "region_kind": (None if not regions
                            else "digits" if all(x.isdigit() for x in regions) else "letters"),
            "region_lengths": sorted({len(x) for x in regions}),
            "capital_regions": [x for x in regions if x in c["capital"]],
            "beauty_regions": [x for x in regions if x in c["beauty"]],
            "letter_rules": _LETTER_RULES.get(code),
            "examples": dict(_EXAMPLES.get(code, {})),
        })
    return out


def _workshop_out() -> dict:
    recipes = []
    for rid, r in gc.CRAFT_RECIPES.items():
        recipes.append({
            "id": rid,
            "from": r["from"], "from_name": rr.RARITY_NAMES_RU[r["from"]],
            "to": r["to"], "to_name": rr.RARITY_NAMES_RU[r["to"]] if r["to"] else None,
            "reward_type": "plate" if r["to"] else "vip",
            "vip_days": None if r["to"] else gc.CRAFT_VIP_DAYS,
            "need": gc.CRAFT_PLATES_COUNT,
            "chance": gc.CRAFT_SUCCESS_CHANCE,
            "chance_percent": round(gc.CRAFT_SUCCESS_CHANCE * 100, 2),
        })
    return {
        "recipes": recipes,
        "plates_per_craft": gc.CRAFT_PLATES_COUNT,
        "success_chance": gc.CRAFT_SUCCESS_CHANCE,
        "success_percent": round(gc.CRAFT_SUCCESS_CHANCE * 100, 2),
        "xp_per_craft": gc.CRAFT_XP,
        "vip_days": gc.CRAFT_VIP_DAYS,
        "note": "При неудаче все номера сгорают. XP начисляется в любом случае.",
    }


def _upgrader_out() -> dict:
    return {
        "points": dict(gc.UPGRADE_POINTS),
        "targets": list(gc.UPGRADE_TARGETS),
        "formula": {
            "chance": "clamp(сумма_очков / (очки_цели * divisor), min, max)",
            "divisor": gc.UPGRADE_CHANCE_DIVISOR,
            "min": gc.UPGRADE_CHANCE_MIN,
            "max": gc.UPGRADE_CHANCE_MAX,
            "min_percent": round(gc.UPGRADE_CHANCE_MIN * 100, 2),
            "max_percent": round(gc.UPGRADE_CHANCE_MAX * 100, 2),
        },
        "min_plates": gc.UPGRADE_MIN_PLATES,
        "max_plates": gc.UPGRADE_MAX_PLATES,
        "runs_per_hour": gc.UPGRADE_RUNS_PER_HOUR,
        "note": "Поставленные номера сгорают при любом исходе.",
    }


def _market_out() -> dict:
    return {
        "fee_percent": mr.FEE_PERCENT,
        "min_fee": mr.MIN_FEE,
        "min_price": mr.MIN_PRICE,
        "max_price": mr.MAX_PRICE,
        "max_active_listings": mr.MAX_ACTIVE_LISTINGS,
        "max_active_listings_vip": mr.MAX_ACTIVE_LISTINGS_VIP,
        "note": "Комиссия удерживается с цены продавца и сгорает.",
    }


def _top_out() -> dict:
    return {
        "score_points": dict(gc.SCORE_POINTS),
        "note": "Очки коллекции считаются по всем номерам игрока, включая выставленные на рынок.",
    }


def build_odds() -> dict:
    """Весь ответ целиком. Чистая функция от конфигов (без базы данных)."""
    return {
        "rarities": _rarities_out(),
        "rules_note": RULES_NOTE,
        "countries": _countries_out(),
        "workshop": _workshop_out(),
        "upgrader": _upgrader_out(),
        "market": _market_out(),
        "top": _top_out(),
    }


# ---------- Маршруты ----------
@router.get("/info/odds")
async def info_odds(tg: dict = Depends(get_current_user)):
    """Типы и шансы: веса выпадения, страны и примеры, правила редкости, мастерская,
    апгрейдер, комиссия рынка, очки для топа. Всё из конфигов."""
    return build_odds()
