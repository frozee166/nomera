"""Чтение журнала событий (шаг 13Б): история номера, машины (модели) и игрока.

GET /api/history/plate/{plate_id}   — «RU:A777AA77»; только текущая «жизнь» номера:
                                      события после последнего «сожжён» или «удалён»
                                      (шаг 16) этого ключа.
GET /api/history/plate/{plate_id}/owners — экран «История номера» (шаг 16): номер, где он
                                      сейчас, счётчики и периоды владения (новые сверху).
GET /api/history/car/{car_id}       — все события модели машины по всем игрокам.
GET /api/history/player/{user_id}   — события, где игрок участник (from или to).

Пагинация курсором: ?limit=1..PAGE_MAX&cursor=<next_cursor прошлой страницы>; новые сверху.
Ответ: {"items": [...], "next_cursor": str | null}. Игроки — числовой публичный id
(Telegram ID, как в топе и на рынке), текущие ник и аватарка. Цены и лавры обмена — по
history_config.PRICE_VISIBILITY, комиссия рынка — только участникам сделки."""
import time
from collections import deque
from datetime import timezone

from fastapi import APIRouter, Depends, HTTPException, Query

import cars_data
import history_config as hc
import issuing as iss
import region_rules
from auth import get_current_user
from db import get_history_events, get_plates, get_users
from routes.profile import level_info
from services import history

router = APIRouter(prefix="/api", tags=["history"])

ERR_CURSOR = "Некорректный курсор."
ERR_NO_PLAYER = "Игрок не найден."
ERR_NO_CAR = "Машина не найдена."
ERR_NO_PLATE = "Номер не найден."
_LIFE_EVENTS_MAX = 1000   # событий одной «жизни» номера читаем не больше (на практике единицы)
_SORT = [("created_at", -1), ("_id", -1)]

_hits: dict[int, deque] = {}


def _rate_limit(user_id: int) -> None:
    now = time.monotonic()
    q = _hits.setdefault(user_id, deque())
    while q and now - q[0] >= 1.0:
        q.popleft()
    if len(q) >= hc.RATE_LIMIT_PER_SECOND:
        raise HTTPException(429, "Слишком много запросов. Подождите секунду.")
    q.append(now)
    if len(_hits) > 5000:
        for uid in [u for u, d in _hits.items() if not d or now - d[-1] > 1.0]:
            _hits.pop(uid, None)


def _level(xp: int) -> int:
    return level_info(xp)["level"]


async def _page(base: dict, viewer_id: int, limit: int, cursor: str | None) -> dict:
    """Страница событий по фильтру base (новые сверху) с текущими ником/аватаркой игроков."""
    conds = [base]
    if cursor:
        try:
            created_at, oid = history.decode_cursor(cursor)
        except ValueError:
            raise HTTPException(400, ERR_CURSOR)
        conds.append(history.older_than(created_at, oid))
    flt = conds[0] if len(conds) == 1 else {"$and": conds}
    docs = await get_history_events().find(flt).sort(_SORT).limit(limit + 1).to_list(limit + 1)
    more = len(docs) > limit
    docs = docs[:limit]

    ids = {uid for d in docs for uid in (d.get("from_id"), d.get("to_id")) if uid is not None}
    people = {}
    if ids:
        async for u in get_users().find({"telegram_id": {"$in": list(ids)}},
                                        {"telegram_id": 1, "nickname": 1, "avatar": 1, "xp": 1}):
            people[u["telegram_id"]] = u
    return {"items": [history.public_event(d, viewer_id, people, _level) for d in docs],
            "next_cursor": history.encode_cursor(docs[-1]) if more and docs else None}


_LIMIT = Query(hc.PAGE_DEFAULT, ge=1, le=hc.PAGE_MAX)


@router.get("/history/plate/{plate_id}")
async def plate_history(plate_id: str, limit: int = _LIMIT, cursor: str | None = None,
                        tg: dict = Depends(get_current_user)):
    _rate_limit(tg["id"])
    try:
        country, key = iss.parse_public_plate_id(plate_id)
    except ValueError as e:
        raise HTTPException(400, str(e))
    okey = history.plate_key(country, key)
    base: dict = {"object_keys": okey}
    # Текущая «жизнь» номера: всё, что было до последнего сожжения или удаления ключа, не показываем
    burned = await get_history_events().find_one(
        {"object_keys": okey, "type": {"$in": list(history.PLATE_END_TYPES)}},
        {"created_at": 1}, sort=_SORT)
    if burned is not None:
        base = {"$and": [base, history.newer_than(burned["created_at"], burned["_id"])]}
    return await _page(base, tg["id"], limit, cursor)


async def _people(ids: set) -> dict:
    people = {}
    if ids:
        async for u in get_users().find({"telegram_id": {"$in": list(ids)}},
                                        {"telegram_id": 1, "nickname": 1, "avatar": 1, "xp": 1}):
            people[u["telegram_id"]] = u
    return people


def _iso(dt):
    """Полный момент времени с часовым поясом (клиент показывает дату и время в поясе устройства).
    Дата без пояса считается UTC: так её пишет приложение, а без «+00:00» браузер принял бы её за местную."""
    if not dt:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.isoformat()


@router.get("/history/plate/{plate_id}/owners")
async def plate_owners(plate_id: str, limit: int = _LIMIT, cursor: str | None = None,
                       tg: dict = Depends(get_current_user)):
    """Периоды владения номером: {plate, current, owners_count, periods_count, items,
    earlier_unknown, next_cursor}. current.state — stash | market. Элемент:
    {owner, from, to, how: {kind, price, giver}}; kind — spin | craft | upgrade | market |
    trade | gift; from = null — дата неизвестна, to = null — по настоящее время.
    earlier_unknown — у номера нет события «получен»: более ранняя история недоступна."""
    _rate_limit(tg["id"])
    viewer = tg["id"]
    try:
        country, key = iss.parse_public_plate_id(plate_id)
    except ValueError as e:
        raise HTTPException(400, str(e))
    try:
        offset = int(cursor) if cursor else 0
        if offset < 0:
            raise ValueError
    except ValueError:
        raise HTTPException(400, ERR_CURSOR)
    plate = await get_plates().find_one({"country": country, "key": key},
                                        {"country": 1, "key": 1, "display": 1, "rarity": 1,
                                         "region": 1, "owner_id": 1, "listed": 1, "source": 1,
                                         "created_at": 1})
    if plate is None:
        raise HTTPException(404, ERR_NO_PLATE)
    okey = history.plate_key(country, key)
    base: dict = {"object_keys": okey}
    ended = await get_history_events().find_one(
        {"object_keys": okey, "type": {"$in": list(history.PLATE_END_TYPES)}},
        {"created_at": 1}, sort=_SORT)
    if ended is not None:
        base = {"$and": [base, history.newer_than(ended["created_at"], ended["_id"])]}
    events = await (get_history_events().find(base).sort([("created_at", 1), ("_id", 1)])
                    .limit(_LIFE_EVENTS_MAX).to_list(_LIFE_EVENTS_MAX))
    periods, unknown = history.plate_periods(events, plate, viewer)
    periods.reverse()   # новые сверху
    page = periods[offset:offset + limit]

    ids = {plate.get("owner_id")} | {p["owner_id"] for p in page} | \
          {p["how"]["giver_id"] for p in page if p["how"]["giver_id"] is not None}
    people = await _people({i for i in ids if i is not None})
    card = lambda uid: history.player_card(uid, people, viewer, _level)  # noqa: E731
    more = offset + limit < len(periods)
    return {
        "plate": {"id": f"{country}:{key}", "display": plate["display"], "country": country,
                  "rarity": plate["rarity"], "region": plate.get("region"),
                  "region_name": region_rules.region_name(country, plate.get("region"))},
        "current": {"state": "market" if plate.get("listed") else "stash",
                    "owner": card(plate.get("owner_id"))},
        "owners_count": len({p["owner_id"] for p in periods}),
        "periods_count": len(periods),
        "items": [{"owner": card(p["owner_id"]), "from": _iso(p["from"]), "to": _iso(p["to"]),
                   "how": {"kind": p["how"]["kind"], "price": p["how"]["price"],
                           "giver": card(p["how"]["giver_id"])}} for p in page],
        # строка «Более ранняя история недоступна» — в самом конце списка, на последней странице
        "earlier_unknown": unknown and not more,
        "next_cursor": str(offset + limit) if more else None,
    }


@router.get("/history/car/{car_id}")
async def car_history(car_id: int, limit: int = _LIMIT, cursor: str | None = None,
                      tg: dict = Depends(get_current_user)):
    _rate_limit(tg["id"])
    if cars_data.get_car(car_id) is None:
        raise HTTPException(404, ERR_NO_CAR)
    return await _page({"object_keys": history.car_key(car_id)}, tg["id"], limit, cursor)


@router.get("/history/player/{user_id}")
async def player_history(user_id: int, limit: int = _LIMIT, cursor: str | None = None,
                         tg: dict = Depends(get_current_user)):
    _rate_limit(tg["id"])
    if await get_users().find_one({"telegram_id": user_id}, {"_id": 1}) is None:
        raise HTTPException(404, ERR_NO_PLAYER)
    return await _page({"actors": user_id}, tg["id"], limit, cursor)
