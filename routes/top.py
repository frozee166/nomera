"""Топ игроков: GET /api/top, GET /api/top/me, GET /api/top/search,
GET|POST /api/top/featured, GET /api/top/plates.

Рейтинги: «По очкам» (users.score, считается services/score.py), «По лаврам» (users.laurels),
«По прокруткам» (users.total_spins), «По дуэлям» (users.duel_wins, затем доля побед duel_winrate;
в рейтинге только игравшие, у них есть duel_winrate).
Порядок при равенстве значений: раньше зарегистрировался -> выше (created_at, затем _id),
поэтому место игрока всегда однозначно и совпадает с позицией в списке.
Списки кэшируются в памяти процесса на TOP_CACHE_SECONDS.

Важно: у старых игроков поля score и total_spins появятся после одноразовой миграции
(часть 4). До неё такие игроки в рейтингах не видны."""
import asyncio
import logging
import re
import time
from collections import deque

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

import game_config as gc
import rarity as rr
import cars_data
import issuing as iss
from auth import get_current_user
from db import get_garage, get_plates, get_users
from routes.profile import is_vip_active, level_info
from services.score import recalc_score
from services.top_car import choose_display_car

log = logging.getLogger("nomer-club.top")
router = APIRouter(prefix="/api", tags=["top"])

ERR_NO_PROFILE = "Профиль не найден. Сначала пройдите регистрацию."
# kind -> поле в users, по которому показывается значение
KIND_FIELDS = {"score": "score", "laurels": "laurels", "spins": "total_spins", "duels": "duel_wins"}
KIND_DUELS = "duels"
# Дуэли: сортировка победы -> доля побед -> раньше зарегистрировался; в рейтинге только игравшие
DUELS_FILTER = {"duel_winrate": {"$exists": True}}
DUELS_SORT = [("duel_wins", -1), ("duel_winrate", -1), ("created_at", 1), ("_id", 1)]
ERR_KIND = "Неизвестный рейтинг. Доступны: score, laurels, spins, duels."

_USER_FIELDS = {"telegram_id": 1, "nickname": 1, "avatar": 1, "xp": 1, "vip_until": 1,
                "is_vip": 1, "score": 1, "laurels": 1, "total_spins": 1, "plates_count": 1,
                "featured": 1, "created_at": 1, "duel_wins": 1, "duel_losses": 1, "duel_winrate": 1,
                "duel_car_id": 1}


# ---------- Защита от частых запросов (в памяти процесса) ----------
_hits: dict[int, deque] = {}


def _rate_limit(user_id: int) -> None:
    now = time.monotonic()
    q = _hits.setdefault(user_id, deque())
    while q and now - q[0] >= 1.0:
        q.popleft()
    if len(q) >= gc.TOP_RATE_LIMIT_PER_SECOND:
        raise HTTPException(429, "Слишком много запросов. Подождите секунду.")
    q.append(now)
    if len(_hits) > 5000:
        for uid in [u for u, d in _hits.items() if not d or now - d[-1] > 1.0]:
            _hits.pop(uid, None)


# ---------- Кэш в памяти ----------
_cache: dict[str, tuple[float, list]] = {}
_locks: dict[str, asyncio.Lock] = {}


async def _cached(key: str, loader) -> list:
    """Значение из кэша или loader(). Один одновременный пересчёт на ключ (без «давки»).
    Кэшируем всегда полный список максимальной длины, а нужную часть режем уже при ответе."""
    hit = _cache.get(key)
    if hit and hit[0] > time.monotonic():
        return hit[1]
    async with _locks.setdefault(key, asyncio.Lock()):
        hit = _cache.get(key)
        if hit and hit[0] > time.monotonic():
            return hit[1]
        data = await loader()
        _cache[key] = (time.monotonic() + gc.TOP_CACHE_SECONDS, data)
        return data


# ---------- Вспомогательное ----------
def _clamp_limit(limit: int, default_max: int) -> int:
    return min(default_max, max(1, limit))


def _public_featured(feat: dict | None) -> dict | None:
    if not feat:
        return None
    return {"display": feat.get("display"), "country": feat.get("country"),
            "rarity": feat.get("rarity"), "region": feat.get("region")}


def _card(doc: dict, place: int, field: str) -> dict:
    """Карточка игрока. _tid — служебный telegram_id для публичного id и is_me."""
    return {
        "place": place,
        "nickname": doc["nickname"],
        "avatar": doc["avatar"],
        "level": level_info(doc.get("xp") or 0)["level"],
        "is_vip": is_vip_active(doc),
        "value": doc.get(field) or 0,
        "score": doc.get("score") or 0,
        "plates_count": doc.get("plates_count") or 0,
        "total_spins": doc.get("total_spins") or 0,
        "duel_wins": doc.get("duel_wins") or 0,
        "duel_losses": doc.get("duel_losses") or 0,
        "duel_winrate": round((doc.get("duel_winrate") or 0) * 100, 1),  # проценты
        "featured": _public_featured(doc.get("featured")),
        "_tid": doc["telegram_id"],
        "_duel_car_id": doc.get("duel_car_id"),
    }


def _out(card: dict, uid: int) -> dict:
    out = {k: v for k, v in card.items() if k not in {"_tid", "_duel_car_id"}}
    out["id"] = card["_tid"]
    out["is_me"] = card["_tid"] == uid
    return out


def _public_car_with_plate(catalog_car: dict | None, plate: dict | None) -> tuple[dict | None, dict | None]:
    """Возвращает машину в формате каталога/гаража и установленный номер отдельно."""
    if catalog_car is None:
        return None, None
    return cars_data.public_car(catalog_car, owned=True), iss.public_plate(plate) if plate else None


async def _attach_cars(cards: list[dict]) -> None:
    """Обогащает карточки машиной пакетно: один запрос в garage и максимум один в plates."""
    if not cards:
        return

    ids = [card["_tid"] for card in cards]
    garage_by_user: dict[int, list[dict]] = {}
    async for item in get_garage().find(
        {"user_id": {"$in": ids}},
        {"_id": 0, "user_id": 1, "car_id": 1, "plate_id": 1},
    ):
        garage_by_user.setdefault(item["user_id"], []).append(item)

    catalog = {car["car_id"]: car for car in cars_data.all_cars()}
    chosen_by_user = {
        card["_tid"]: choose_display_car(
            card.get("_duel_car_id"), garage_by_user.get(card["_tid"], []), catalog
        )
        for card in cards
    }
    plate_ids = list({item["plate_id"] for item in chosen_by_user.values()
                      if item and item.get("plate_id") is not None})
    plates_by_id = {}
    if plate_ids:
        async for plate in get_plates().find(
            {"_id": {"$in": plate_ids}},
            {"display": 1, "country": 1, "key": 1, "rarity": 1, "region": 1},
        ):
            plates_by_id[plate["_id"]] = plate

    for card in cards:
        garage_car = chosen_by_user.get(card["_tid"])
        catalog_car = catalog.get(garage_car["car_id"]) if garage_car else None
        if not garage_car or not catalog_car:
            card["car"] = None
            card["car_plate"] = None
            continue
        plate = plates_by_id.get(garage_car.get("plate_id"))
        card["car"], card["car_plate"] = _public_car_with_plate(catalog_car, plate)


async def _place(field: str, doc: dict) -> int:
    """Место игрока в рейтинге: 1 + сколько игроков стоят выше (с тем же порядком, что у списка)."""
    value = doc.get(field) or 0
    created, oid = doc.get("created_at"), doc["_id"]
    clauses: list[dict] = [{field: {"$gt": value}}]
    if created is not None:
        clauses.append({field: value, "created_at": {"$lt": created}})
        clauses.append({field: value, "created_at": created, "_id": {"$lt": oid}})
    return 1 + await get_users().count_documents({"$or": clauses})


async def _place_duels(doc: dict) -> int | None:
    """Место в рейтинге дуэлей (победы, затем доля побед, затем дата регистрации).
    None, если игрок ещё не сыграл ни одной дуэли: в рейтинге его нет."""
    wr = doc.get("duel_winrate")
    if wr is None:
        return None
    wins = doc.get("duel_wins") or 0
    created, oid = doc.get("created_at"), doc["_id"]
    eq = {"duel_wins": wins, "duel_winrate": wr}
    clauses: list[dict] = [{"duel_wins": {"$gt": wins}},
                           {"duel_wins": wins, "duel_winrate": {"$gt": wr}}]
    if created is not None:
        clauses.append({**eq, "created_at": {"$lt": created}})
        clauses.append({**eq, "created_at": created, "_id": {"$lt": oid}})
    return 1 + await get_users().count_documents({"$and": [DUELS_FILTER, {"$or": clauses}]})


async def _load_top(kind: str) -> list[dict]:
    field = KIND_FIELDS[kind]
    flt, order = (DUELS_FILTER, DUELS_SORT) if kind == KIND_DUELS else (
        {}, [(field, -1), ("created_at", 1), ("_id", 1)])
    cur = (get_users().find(flt, _USER_FIELDS)
           .sort(order)
           .limit(gc.TOP_LIMIT_MAX))
    docs = await cur.to_list(gc.TOP_LIMIT_MAX)
    return [_card(d, i + 1, field) for i, d in enumerate(docs)]


async def _my_doc(uid: int) -> dict:
    doc = await get_users().find_one({"telegram_id": uid}, _USER_FIELDS)
    if doc is None:
        raise HTTPException(404, ERR_NO_PROFILE)
    return doc


# ---------- Рейтинги игроков ----------
@router.get("/top")
async def top(kind: str = "score", limit: int = gc.TOP_LIMIT_DEFAULT,
              tg: dict = Depends(get_current_user)):
    """Топ игроков: место, ник, аватарка, уровень, VIP, значение, номеров, прокруток,
    выбранный номер. Список общий для всех и кэшируется на 60 секунд."""
    if kind not in KIND_FIELDS:
        raise HTTPException(400, ERR_KIND)
    limit = _clamp_limit(limit, gc.TOP_LIMIT_MAX)
    full = await _cached(f"players:{kind}", lambda: _load_top(kind))
    cards = [dict(card) for card in full[:limit]]
    await _attach_cars(cards)
    return {"kind": kind, "coming_soon": False,
            "items": [_out(card, tg["id"]) for card in cards]}


@router.get("/top/me")
async def top_me(kind: str = "score", tg: dict = Depends(get_current_user)):
    """Моё место и значение (даже вне топа). Считается по базе, без кэша."""
    _rate_limit(tg["id"])
    field = KIND_FIELDS.get(kind)
    if field is None:
        raise HTTPException(400, ERR_KIND)

    doc = await _my_doc(tg["id"])
    if kind == KIND_DUELS:
        place = await _place_duels(doc)   # None: ещё не играл
        card = _card(doc, place or 0, field)
        await _attach_cars([card])
        return {
            "kind": kind, "coming_soon": False,
            "car": card["car"],
            "car_plate": card["car_plate"],
            "place": place, "value": doc.get("duel_wins") or 0,
            "in_top": place is not None and place <= gc.TOP_LIMIT_MAX, "top_limit": gc.TOP_LIMIT_MAX,
            "duel_wins": doc.get("duel_wins") or 0, "duel_losses": doc.get("duel_losses") or 0,
            "duel_winrate": round((doc.get("duel_winrate") or 0) * 100, 1),
            "score": doc.get("score") or 0, "plates_count": doc.get("plates_count") or 0,
            "total_players": await get_users().count_documents(DUELS_FILTER),
        }
    if "score" not in doc:  # старый профиль, до миграции: считаем сразу
        rec = await recalc_score(tg["id"])
        if rec:
            doc.update(rec)
    place = await _place(field, doc)
    card = _card(doc, place, field)
    await _attach_cars([card])
    return {
        "kind": kind, "coming_soon": False,
        "car": card["car"],
        "car_plate": card["car_plate"],
        "place": place, "value": doc.get(field) or 0,
        "in_top": place <= gc.TOP_LIMIT_MAX, "top_limit": gc.TOP_LIMIT_MAX,
        "score": doc.get("score") or 0, "plates_count": doc.get("plates_count") or 0,
        "total_players": await get_users().estimated_document_count(),
    }


@router.get("/top/search")
async def top_search(q: str, kind: str = "score", tg: dict = Depends(get_current_user)):
    """Поиск игрока по началу ника (без учёта регистра), до 10 результатов.
    Место — в выбранном рейтинге (по умолчанию по очкам). В рейтинге дуэлей у тех,
    кто ещё не играл, place = null."""
    _rate_limit(tg["id"])
    field = KIND_FIELDS.get(kind)
    if field is None:
        raise HTTPException(400, ERR_KIND)
    q = (q or "").strip()[:16]
    if len(q) < gc.TOP_SEARCH_MIN_LEN:
        raise HTTPException(400, f"Введите минимум {gc.TOP_SEARCH_MIN_LEN} символа.")
    order = DUELS_SORT if kind == KIND_DUELS else [
        ("score", -1), ("created_at", 1), ("_id", 1)]
    docs = await (get_users()
                  .find({"nickname_lower": {"$regex": "^" + re.escape(q.casefold())}},
                        _USER_FIELDS)
                  .sort(order)
                  .limit(gc.TOP_SEARCH_LIMIT).to_list(gc.TOP_SEARCH_LIMIT))
    if kind == KIND_DUELS:
        places = await asyncio.gather(*(_place_duels(d) for d in docs))
    else:
        places = await asyncio.gather(*(_place(field, d) for d in docs))
    cards = [_card(d, p, field) for d, p in zip(docs, places)]
    await _attach_cars(cards)
    return {"items": [_out(card, tg["id"]) for card in cards]}


# ---------- Номер для показа в топе ----------
class FeaturedIn(BaseModel):
    country: str | None = None
    display: str | None = None   # пустое значение = убрать номер из карточки


@router.get("/top/featured")
async def get_featured(tg: dict = Depends(get_current_user)):
    """Мой выбранный номер (если он всё ещё мой; иначе выбор сбрасывается)."""
    uid = tg["id"]
    doc = await _my_doc(uid)
    feat = doc.get("featured")
    if feat and not await get_plates().find_one(
            {"owner_id": uid, "country": feat.get("country"), "key": feat.get("key")}, {"_id": 1}):
        await get_users().update_one({"telegram_id": uid}, {"$unset": {"featured": ""}})
        feat = None
    return {"featured": _public_featured(feat)}


@router.post("/top/featured")
async def set_featured(body: FeaturedIn, tg: dict = Depends(get_current_user)):
    """Выбрать свой номер для карточки в топе. Только свой и не выставленный на рынок.
    Пустой display убирает выбор."""
    _rate_limit(tg["id"])
    uid = tg["id"]
    users, plates = get_users(), get_plates()

    display = (body.display or "").strip()[:32]
    if not display:
        res = await users.update_one({"telegram_id": uid}, {"$unset": {"featured": ""}})
        if res.matched_count == 0:
            raise HTTPException(404, ERR_NO_PROFILE)
        _cache.clear()
        return {"featured": None}

    country = (body.country or "").strip().upper()
    if country not in rr.COUNTRIES:
        raise HTTPException(400, "Выберите страну номера из списка.")
    plate = await plates.find_one(
        {"owner_id": uid, "country": country, "display": {"$in": [display, display.upper()]}},
        {"display": 1, "country": 1, "key": 1, "rarity": 1, "region": 1, "listed": 1})
    if plate is None:
        raise HTTPException(404, "Такого номера нет на вашем складе.")
    if plate.get("listed"):
        raise HTTPException(400, "Этот номер выставлен на рынок. Сначала снимите его с продажи.")

    feat = {"country": plate["country"], "key": plate["key"], "display": plate["display"],
            "rarity": plate["rarity"], "region": plate.get("region")}
    res = await users.update_one({"telegram_id": uid}, {"$set": {"featured": feat}})
    if res.matched_count == 0:
        raise HTTPException(404, ERR_NO_PROFILE)
    # Если номер успели продать или сжечь между проверкой и записью, выбор не оставляем
    if not await plates.find_one({"owner_id": uid, "country": feat["country"], "key": feat["key"]},
                                 {"_id": 1}):
        await users.update_one({"telegram_id": uid}, {"$unset": {"featured": ""}})
        raise HTTPException(409, "Номер изменился во время запроса. Попробуйте ещё раз.")
    _cache.clear()  # чтобы выбор появился в топе сразу, а не через минуту
    return {"featured": _public_featured(feat)}


# ---------- Топ номеров ----------
async def _load_top_plates() -> list[dict]:
    docs = await (get_plates().find({}, {"display": 1, "country": 1, "rarity": 1, "region": 1,
                                         "owner_id": 1, "created_at": 1})
                  .sort([("rarity_rank", -1), ("created_at", -1), ("_id", -1)])
                  .limit(gc.TOP_PLATES_LIMIT_MAX).to_list(gc.TOP_PLATES_LIMIT_MAX))
    owners: dict[int, dict] = {}
    ids = list({d["owner_id"] for d in docs})
    if ids:
        async for u in get_users().find({"telegram_id": {"$in": ids}},
                                        {"telegram_id": 1, "nickname": 1, "avatar": 1}):
            owners[u["telegram_id"]] = u
    items = []
    for i, d in enumerate(docs):
        o = owners.get(d["owner_id"])
        items.append({
            "place": i + 1, "display": d["display"], "country": d["country"],
            "rarity": d["rarity"], "region": d.get("region"),
            "created_at": d["created_at"].isoformat(),
            "owner": {"nickname": o["nickname"], "avatar": o["avatar"]} if o else None,
        })
    return items


@router.get("/top/plates")
async def top_plates(kind: str = "civil", limit: int = gc.TOP_PLATES_LIMIT_DEFAULT,
                     tg: dict = Depends(get_current_user)):
    """Самые редкие номера в игре: по редкости, затем по свежести. Кэш 60 секунд.
    kind=special пока заглушка."""
    if kind == "special":
        return {"kind": kind, "coming_soon": True, "items": []}
    if kind != "civil":
        raise HTTPException(400, "Неизвестный тип номеров. Доступны: civil, special.")
    limit = _clamp_limit(limit, gc.TOP_PLATES_LIMIT_MAX)
    full = await _cached("plates:civil", _load_top_plates)
    return {"kind": kind, "coming_soon": False, "items": full[:limit]}
