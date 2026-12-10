"""Профиль игрока (шаг 17): номера игрока и лайки.

GET  /api/players/{user_id}/plates?country=&q=&rarity=&sort=rarity|likes&page=&per_page=
    Все номера игрока (и на рынке, и на машине). Закреплённые игроком — всегда первыми.
    sort=rarity (по умолчанию): редкость, затем новые; sort=likes: больше лайков, затем как rarity.
    Элемент: id, display, country, rarity, region, region_name, pinned, state (free|market|car),
    likes, liked_by_me. Дат нет: plates.created_at — не дата получения текущим владельцем.
    counts — по всем номерам игрока без фильтров (как на складе). Список открывается всегда,
    даже при блокировке (действия с номером проверяются отдельно).
GET  /api/players/{user_id}/cars (шаг 18А)
    Все машины игрока: закреплённые первыми, затем новые покупки. Элемент: uid, car_id, title,
    tier, car (публичный формат машины, как в гараже и топе, с views), plate (установленный
    номер или null), pinned, likes, liked_by_me, in_profile, profile_car_view (ракурс, только у
    машины профиля). Цен и дат нет. Открывается всегда, даже при блокировке.
POST /api/likes {kind: "player"|"plate"|"car", target, liked: true|false} -> {kind, target, liked, likes}
    kind="car" (шаг 18А): target — uid машины; свои машины лайкать нельзя.
    Клиент передаёт нужное состояние (повторное нажатие на сердце = liked:false), поэтому
    двойной тап безопасен. Свой профиль и свои номера лайкать нельзя. Новый лайк при блокировке
    в любую сторону запрещён (403 с причиной); снять уже поставленный можно всегда.
Карточка профиля — GET /api/top/player/{id} (routes/top.py): likes, liked_by_me, cars_count."""
import math
import re
import time
from collections import deque
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

import cars_data
import game_config as gc
import issuing as iss
import rarity as rr
import region_rules
from auth import get_current_user
from db import get_car_listings, get_garage, get_plates, get_users
from services import blocks, car_items, likes

router = APIRouter(prefix="/api", tags=["players"])

ERR_NO_PROFILE = "Профиль не найден. Сначала пройдите регистрацию."
ERR_PLAYER = "Игрок не найден."
ERR_PLATE = "Номер не найден."
ERR_SELF_PLAYER = "Свой профиль лайкать нельзя."
ERR_SELF_PLATE = "Свои номера лайкать нельзя."
ERR_CAR = "Машина не найдена."
ERR_SELF_CAR = "Свои машины лайкать нельзя."
_ERR_SELF = {likes.PLAYER: ERR_SELF_PLAYER, likes.PLATE: ERR_SELF_PLATE, likes.CAR: ERR_SELF_CAR}
ERR_BLOCKED_BY_THEM = "Лайк недоступен: этот игрок вас заблокировал"
ERR_BLOCKED_BY_ME = "Лайк недоступен: вы заблокировали этого игрока"
SORTS = ("rarity", "likes")

_hits: dict[str, dict[int, deque]] = {"plates": {}, "cars": {}, "likes": {}}


def _rate_limit(bucket: str, user_id: int, per_second: int) -> None:
    hits = _hits[bucket]
    now = time.monotonic()
    q = hits.setdefault(user_id, deque())
    while q and now - q[0] >= 1.0:
        q.popleft()
    if len(q) >= per_second:
        raise HTTPException(429, "Слишком много запросов. Подождите секунду.")
    q.append(now)
    if len(hits) > 5000:
        for uid in [u for u, d in hits.items() if not d or now - d[-1] > 1.0]:
            hits.pop(uid, None)


def _state(doc: dict) -> str:
    if doc.get("listed") is True:
        return "market"
    if doc.get("installed_on") is not None:
        return "car"
    return "free"


# ---------- Номера игрока ----------
@router.get("/players/{user_id}/plates")
async def player_plates(
    user_id: int,
    country: str | None = None,
    q: str | None = None,
    rarity: str | None = None,
    sort: str = "rarity",
    page: int = 1,
    per_page: int = gc.PROFILE_PLATES_PER_PAGE,
    tg: dict = Depends(get_current_user),
):
    uid = tg["id"]
    _rate_limit("plates", uid, gc.PROFILE_RATE_LIMIT_PER_SECOND)
    if sort not in SORTS:
        raise HTTPException(400, "Неизвестная сортировка. Доступны: rarity, likes.")
    if rarity is not None and rarity not in rr.RARITY_RANK:
        raise HTTPException(400, "Неизвестная редкость.")
    if country is not None and country not in rr.COUNTRIES:
        raise HTTPException(400, "Неизвестная страна.")
    if await get_users().find_one({"telegram_id": user_id}, {"_id": 1}) is None:
        raise HTTPException(404, ERR_PLAYER)
    page = max(1, page)
    per_page = min(gc.PROFILE_PLATES_PER_PAGE_MAX, max(1, per_page))

    flt: dict = {"owner_id": user_id}
    if rarity:
        flt["rarity"] = rarity
    if country:
        flt["country"] = country
    if q:
        norm = rr.normalize_text(q[:32])  # кириллица/латиница в поиске равнозначны
        if norm:
            flt["key"] = {"$regex": re.escape(norm)}

    order = [("pinned_at", -1)]
    if sort == "likes":
        order.append(("likes", -1))
    order += [("rarity_rank", -1), ("created_at", -1), ("_id", -1)]

    plates = get_plates()
    total = await plates.count_documents(flt)
    docs = await (plates.find(flt, {"display": 1, "country": 1, "key": 1, "rarity": 1,
                                    "region": 1, "listed": 1, "installed_on": 1,
                                    "pinned_at": 1, "likes": 1})
                  .sort(order).skip((page - 1) * per_page).limit(per_page).to_list(per_page))

    ids = [iss.public_plate_id(d) for d in docs]
    mine = set() if user_id == uid else await likes.liked_set(uid, likes.PLATE, ids)
    items = [{
        **iss.public_plate(d),
        "region_name": region_rules.region_name(d["country"], d.get("region")),
        "pinned": d.get("pinned_at") is not None,
        "state": _state(d),
        "likes": max(0, d.get("likes") or 0),
        "liked_by_me": pid in mine,
    } for d, pid in zip(docs, ids)]

    counts = {r: 0 for r in rr.RARITIES}
    async for row in plates.aggregate([{"$match": {"owner_id": user_id}},
                                       {"$group": {"_id": "$rarity", "n": {"$sum": 1}}}]):
        if row["_id"] in counts:
            counts[row["_id"]] = row["n"]
    counts["total"] = sum(counts.values())

    return {"items": items, "page": page, "per_page": per_page, "total": total,
            "pages": max(1, math.ceil(total / per_page)), "counts": counts,
            "is_me": user_id == uid}


# ---------- Машины игрока (шаг 18А) ----------
_PLATE_FIELDS = {"display": 1, "country": 1, "key": 1, "rarity": 1, "region": 1}


@router.get("/players/{user_id}/cars")
async def player_cars(user_id: int, tg: dict = Depends(get_current_user)):
    uid = tg["id"]
    _rate_limit("cars", uid, gc.PROFILE_RATE_LIMIT_PER_SECOND)
    user = await get_users().find_one({"telegram_id": user_id},
                                      {"profile_car_id": 1, "profile_car_view": 1})
    if user is None:
        raise HTTPException(404, ERR_PLAYER)
    docs = await (get_garage().find({"user_id": user_id},
                                    {"car_id": 1, "uid": 1, "plate_id": 1, "pinned_at": 1, "likes": 1,
                                     "listing_id": 1})
                  .sort([("pinned_at", -1), ("bought_at", -1), ("_id", -1)]).to_list(None))
    plate_ids = [d["plate_id"] for d in docs if d.get("plate_id") is not None]
    plates_by_id: dict = {}
    if plate_ids:
        async for p in get_plates().find({"_id": {"$in": plate_ids}, "owner_id": user_id}, _PLATE_FIELDS):
            plates_by_id[p["_id"]] = p
    # Шаг 18Б: машина на рынке — активный лот по garage.listing_id (цена и id лота)
    listing_ids = [d["listing_id"] for d in docs if d.get("listing_id") is not None]
    lots: dict = {}
    if listing_ids:
        async for lot in get_car_listings().find(
                {"_id": {"$in": listing_ids}, "seller_id": user_id, "status": "active"},
                {"price": 1}):
            lots[lot["_id"]] = lot
    uids = [d["uid"] for d in docs if d.get("uid")]
    mine = set() if user_id == uid else await likes.liked_set(uid, likes.CAR, uids)
    profile_id = user.get("profile_car_id")
    items = []
    for d in docs:
        car = cars_data.get_car(d["car_id"])
        if car is None:   # машину убрали из каталога: не ломаем весь список
            continue
        plate = plates_by_id.get(d.get("plate_id"))
        in_profile = d["car_id"] == profile_id
        lot = lots.get(d.get("listing_id"))
        items.append({
            "uid": d.get("uid"), "car_id": d["car_id"], "title": car["title"], "tier": car["tier"],
            "car": cars_data.public_car(car),
            "plate": iss.public_plate(plate) if plate else None,
            "pinned": d.get("pinned_at") is not None,
            "likes": max(0, d.get("likes") or 0),
            "liked_by_me": d.get("uid") in mine,
            "in_profile": in_profile,
            "profile_car_view": (user.get("profile_car_view") or "front") if in_profile else None,
            "on_market": lot is not None,
            "market_price": lot["price"] if lot else None,
            "market_listing_id": str(lot["_id"]) if lot else None,
        })
    return {"items": items, "total": len(items), "is_me": user_id == uid,
            "pin_limit": gc.GARAGE_PIN_LIMIT}


# ---------- Лайки ----------
class LikeIn(BaseModel):
    kind: str
    target: str | int
    liked: bool = True


def _norm_target(kind: str, target) -> str:
    if kind == likes.PLAYER:
        try:
            return str(int(str(target).strip()))
        except ValueError:
            raise HTTPException(400, "Некорректный игрок.")
    if kind == likes.CAR:
        if not car_items.is_uid(str(target).strip()):
            raise HTTPException(400, "Некорректная машина.")
        return str(target).strip()
    try:
        country, key = iss.parse_public_plate_id(str(target))
    except ValueError:
        raise HTTPException(400, "Некорректный номер.")
    return likes.plate_target(country, key)


@router.post("/likes")
async def set_like(body: LikeIn, tg: dict = Depends(get_current_user)):
    uid = tg["id"]
    _rate_limit("likes", uid, gc.LIKES_RATE_LIMIT_PER_SECOND)
    if body.kind not in likes.KINDS:
        raise HTTPException(400, "Неизвестный тип лайка. Доступны: player, plate, car.")
    target = _norm_target(body.kind, body.target)
    now = datetime.now(timezone.utc)

    async def tx(session):
        if await get_users().find_one({"telegram_id": uid}, {"_id": 1}, session=session) is None:
            raise HTTPException(404, ERR_NO_PROFILE)
        if body.kind == likes.PLAYER:
            owner = int(target)
            if await get_users().find_one({"telegram_id": owner}, {"_id": 1},
                                          session=session) is None:
                raise HTTPException(404, ERR_PLAYER)
        elif body.kind == likes.CAR:
            car = await get_garage().find_one({"uid": target}, {"user_id": 1}, session=session)
            if car is None:
                raise HTTPException(404, ERR_CAR)
            owner = car["user_id"]
        else:
            country, _, key = target.partition(":")
            plate = await get_plates().find_one({"country": country, "key": key},
                                                {"owner_id": 1}, session=session)
            if plate is None:
                raise HTTPException(404, ERR_PLATE)
            owner = plate["owner_id"]
        if body.liked:   # ограничения только на новый лайк; снять можно всегда
            if owner == uid:
                raise HTTPException(400, _ERR_SELF[body.kind])
            by_them, by_me = await blocks.block_flags(uid, owner, session=session)
            if by_them:
                raise HTTPException(403, ERR_BLOCKED_BY_THEM)
            if by_me:
                raise HTTPException(403, ERR_BLOCKED_BY_ME)
        _, liked = await likes.set_like(session, uid, body.kind, target, body.liked, now)
        return liked, await likes.count(body.kind, target, session=session)

    liked, n = await iss.run_tx(tx)
    return {"kind": body.kind, "target": target, "liked": liked, "likes": n}
