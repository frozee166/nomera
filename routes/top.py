"""Топ игроков: GET /api/top, GET /api/top/me, GET /api/top/search,
GET|POST /api/top/featured (устарело, заглушки), GET /api/top/plates.
Машина и номер в карточках — машина профиля игрока (шаг 13А, routes/profile.py).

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

import game_config as gc
import cars_data
from auth import get_current_user
from db import get_garage, get_plates, get_users
from routes.profile import public_profile_car, is_vip_active, level_info
from services import blocks, likes
from services.score import recalc_score
from services import top_car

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
ERR_PLAYER_NOT_FOUND = "Игрок не найден."

_USER_FIELDS = {"telegram_id": 1, "nickname": 1, "avatar": 1, "xp": 1, "vip_until": 1,
                "is_vip": 1, "score": 1, "laurels": 1, "total_spins": 1, "plates_count": 1,
                "created_at": 1, "duel_wins": 1, "duel_losses": 1, "duel_winrate": 1,
                "likes": 1}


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
        # Устарело (шаг 13А): номер для топа больше не выбирается и не показывается.
        # Ключ остаётся всегда null, чтобы старые клиенты в кеше телефонов не падали
        "featured": None,
        "_tid": doc["telegram_id"],
    }


def _out(card: dict, uid: int) -> dict:
    out = {k: v for k, v in card.items() if k != "_tid"}
    out["id"] = card["_tid"]
    out["is_me"] = card["_tid"] == uid
    return out


async def _attach_cars(cards: list[dict]) -> None:
    """Машина профиля (шаг 13А) в карточки, пакетно: users, garage и максимум один запрос в plates.
    car, car_plate и profile_car_view в той же форме, что у POST /api/profile/car.
    Выбор читается из users при каждом запросе (список топа кэшируется, а выбор должен
    появляться сразу). Шаг 18Г: без выбора — машина из гаража (top_car.top_car), спереди;
    car_auto=True говорит, что игрок её не выбирал (так профиль на «Ещё» показывает подсказку)."""
    if not cards:
        return

    ids = [card["_tid"] for card in cards]
    choice = {u["telegram_id"]: u async for u in get_users().find(
        {"telegram_id": {"$in": ids}}, {"telegram_id": 1, "profile_car_id": 1, "profile_car_view": 1})}
    garage_by_user: dict[int, list[dict]] = {}
    async for item in get_garage().find(
        {"user_id": {"$in": ids}},
        {"_id": 1, "user_id": 1, "car_id": 1, "plate_id": 1, "pinned_at": 1, "bought_at": 1},
    ):
        garage_by_user.setdefault(item["user_id"], []).append(item)

    catalog = {car["car_id"]: car for car in cars_data.all_cars()}
    picked = {
        card["_tid"]: top_car.top_car(
            choice.get(card["_tid"], {}), garage_by_user.get(card["_tid"], []), catalog)
        for card in cards
    }
    chosen_by_user = {tid: item for tid, (item, _auto) in picked.items()}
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
        plate = plates_by_id.get(garage_car.get("plate_id")) if garage_car else None
        auto = picked[card["_tid"]][1]
        view = None if auto else choice.get(card["_tid"], {}).get("profile_car_view")
        card.update(public_profile_car(catalog_car, plate, view))
        card["car_auto"] = auto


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
            "profile_car_view": card["profile_car_view"],
            "car_auto": card["car_auto"],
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
        "profile_car_view": card["profile_car_view"],
        "car_auto": card["car_auto"],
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


@router.get("/top/player/{user_id}")
async def top_player(user_id: int, kind: str = "score", tg: dict = Depends(get_current_user)):
    """Карточка одного игрока по публичному id (шаг 16: ник в истории номера) — те же поля,
    что у карточки в /api/top/search; место — в выбранном рейтинге (в дуэлях может быть null).
    Карточка открывается всегда, даже при блокировке; добавлены два флага:
    blocked_by_them — игрок заблокировал меня, blocked_by_me — я заблокировал игрока.
    Шаг 17 (профиль игрока): likes (лайки профиля), liked_by_me, cars_count."""
    _rate_limit(tg["id"])
    field = KIND_FIELDS.get(kind)
    if field is None:
        raise HTTPException(400, ERR_KIND)
    doc = await get_users().find_one({"telegram_id": user_id}, _USER_FIELDS)
    if doc is None:
        raise HTTPException(404, ERR_PLAYER_NOT_FOUND)
    place = await (_place_duels(doc) if kind == KIND_DUELS else _place(field, doc))
    card = _card(doc, place, field)
    await _attach_cars([card])
    out = _out(card, tg["id"])
    by_them = by_me = liked = False
    if user_id != tg["id"]:
        by_them, by_me = await blocks.block_flags(tg["id"], user_id)
        liked = bool(await likes.liked_set(tg["id"], likes.PLAYER, [str(user_id)]))
    out["blocked_by_them"] = by_them
    out["blocked_by_me"] = by_me
    # Профиль игрока (шаг 17): лайки профиля и число машин в гараже
    out["likes"] = max(0, doc.get("likes") or 0)
    out["liked_by_me"] = liked
    out["cars_count"] = await get_garage().count_documents({"user_id": user_id})
    return out


# ---------- Номер для показа в топе: устарело (шаг 13А) ----------
# В топе показывается номер, установленный на машину профиля. Эндпоинты оставлены заглушками
# для старых клиентов в кеше телефонов. Данные users.featured не удаляются (их по-прежнему
# сбрасывает services/score.py), но нигде не показываются.
ERR_FEATURED_GONE = ("Номер для топа больше не выбирается: в топе показывается номер "
                     "с машины в профиле. Поставьте машину в профиль в гараже.")


@router.get("/top/featured")
async def get_featured(tg: dict = Depends(get_current_user)):
    """Устарело: всегда {"featured": null}."""
    return {"featured": None}


@router.post("/top/featured")
async def set_featured(tg: dict = Depends(get_current_user)):
    """Устарело: выбор номера для топа отключён."""
    raise HTTPException(410, ERR_FEATURED_GONE)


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
