"""Фильтры списка номеров игрока (шаг 19): общие для склада (GET /api/inventory,
routes/spin.py) и профиля игрока (GET /api/players/{id}/plates, routes/players.py).

filter_error — текст ошибки 400 для неизвестной редкости или страны (сначала редкость);
owner_filter — фильтр MongoDB по владельцу, редкости, стране и поиску по ключу номера;
rarity_counts — счётчики номеров владельца по редкостям без фильтров (и total)."""
import re

import rarity as rr

ERR_RARITY = "Неизвестная редкость."
ERR_COUNTRY = "Неизвестная страна."


def filter_error(rarity: str | None, country: str | None) -> str | None:
    """None — фильтры допустимы; None в аргументе — «без фильтра». Пустая строка — ошибка:
    склад, где пустой параметр значит «без фильтра», передаёт `rarity or None`."""
    if rarity is not None and rarity not in rr.RARITY_RANK:
        return ERR_RARITY
    if country is not None and country not in rr.COUNTRIES:
        return ERR_COUNTRY
    return None


def owner_filter(owner_id: int, rarity: str | None = None, country: str | None = None,
                 q: str | None = None, q_max: int | None = None) -> dict:
    """Фильтр номеров владельца. q ищется по нормализованному ключу (кириллица и латиница
    равнозначны); q_max — сколько символов запроса учитывать (None — весь запрос)."""
    flt: dict = {"owner_id": owner_id}
    if rarity:
        flt["rarity"] = rarity
    if country:
        flt["country"] = country
    if q:
        norm = rr.normalize_text(q if q_max is None else q[:q_max])
        if norm:
            flt["key"] = {"$regex": re.escape(norm)}
    return flt


async def rarity_counts(plates, owner_id: int) -> dict[str, int]:
    """{редкость: число, ..., "total": всего} по всем номерам владельца."""
    counts = {r: 0 for r in rr.RARITIES}
    async for row in plates.aggregate([{"$match": {"owner_id": owner_id}},
                                       {"$group": {"_id": "$rarity", "n": {"$sum": 1}}}]):
        if row["_id"] in counts:
            counts[row["_id"]] = row["n"]
    counts["total"] = sum(counts.values())
    return counts
