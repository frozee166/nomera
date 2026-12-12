"""Дуэли (шаг 7А.2): GET /api/duels/config, GET /api/duels/state, POST /api/duels/defense,
POST /api/duels/preview, POST /api/duels/start, GET /api/duels/history.

Дуэль асинхронная: соперник не обязан быть онлайн, игрок бьётся с его «защитной машиной»
(users.duel_car_id, а если не задана или продана, с самой мощной машиной гаража) или с ботом.
Физику заезда считает services/race.py (plate_bonus, car_preview, run_duel), здесь её нет.

ГЛАВНЫЙ ПРИНЦИП (как в market.py и cars.py): списание попытки, выдача лавров и XP, счётчики побед,
запись дуэли и запись в журнал transactions выполняются в ОДНОЙ MongoDB-транзакции.
Лимит атак проверяется и увеличивается условным обновлением ВНУТРИ транзакции, поэтому
два параллельных запроса на последнюю попытку дадут одну дуэль: второй после перезапуска
транзакции не пройдёт условие duel_attacks_today < лимита.
Защитник ничего не получает и не теряет: ему идёт только запись в истории (роль defender).
Случайность (выбор соперника, бот, seed) только через secrets.SystemRandom."""
import asyncio
import logging
import math
import secrets
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from pymongo import ReturnDocument

import cars_data
from services import top_car
import duel_config as dc
import issuing as iss
from services import race
import race_config as rc
from auth import get_current_user
from db import get_duels, get_garage, get_plates, get_users, make_transaction_doc, get_transactions
from routes.profile import is_vip_active, level_info
from services import cosmetics
from services import duel_rules as dr
from services import realtime
from services.realtime import publish_balance
from timeutil import moscow_day, seconds_until_reset

log = logging.getLogger("nomer-club.duels")
router = APIRouter(prefix="/api", tags=["duels"])

ERR_NO_PROFILE = "Профиль не найден. Сначала пройдите регистрацию."
ERR_NO_CARS = "Сначала купите машину в магазине."
ERR_NOT_OWNED = "Этой машины нет в гараже."
ERR_DAILY = ("Дневной лимит дуэлей исчерпан ({limit}). "
             "Новые попытки появятся в 00:00 по Москве.")
ERR_MINUTE = "Слишком много дуэлей подряд. Подождите минуту."
ERR_SPAM = "Слишком много запросов. Подождите секунду."
ERR_CHANGED = "Машина или номер изменились во время запроса. Повторите дуэль."

_PLATE_FIELDS = {"display": 1, "country": 1, "key": 1, "rarity": 1, "region": 1}

_rng = secrets.SystemRandom()
_per_minute = dr.SlidingWindowLimiter(dc.DUEL_PER_MINUTE_LIMIT, 60.0)
_per_second = dr.SlidingWindowLimiter(dc.DUEL_RATE_LIMIT_PER_SECOND, 1.0)


class CarIn(BaseModel):
    car_id: int


# ------------------------------------------------------------------ вспомогательное

def _spam_guard(uid: int) -> None:
    if not _per_second.try_acquire(uid):
        raise HTTPException(429, ERR_SPAM)


async def _get_user(uid: int, projection: dict | None = None) -> dict:
    doc = await get_users().find_one({"telegram_id": uid}, projection)
    if doc is None:
        raise HTTPException(404, ERR_NO_PROFILE)
    return doc


async def _garage_docs(uid: int) -> list[dict]:
    return await get_garage().find(
        {"user_id": uid}, {"car_id": 1, "plate_id": 1}).to_list(None)


def _owned_info(docs: list[dict]) -> list[dict]:
    """[{car_id, power_hp, tier}] для чистых функций. Машины, которых нет в каталоге, пропускаем."""
    out = []
    for d in docs:
        car = cars_data.get_car(d["car_id"])
        if car is not None:
            out.append({"car_id": d["car_id"], "power_hp": car["specs"]["power_hp"],
                        "tier": car["tier"]})
    return out


async def _installed_plate(owner_id: int, garage_doc: dict) -> dict | None:
    """Номер, реально стоящий на машине (проверяем и владельца, и installed_on)."""
    plate_id = garage_doc.get("plate_id")
    if plate_id is None:
        return None
    return await get_plates().find_one(
        {"_id": plate_id, "owner_id": owner_id, "installed_on": garage_doc["car_id"]},
        _PLATE_FIELDS)


def _bonus_of(plate: dict | None) -> float:
    return race.plate_bonus(plate["rarity"]) if plate else 0.0


def _side(car_id: int, plate: dict | None, bonus: float, user: dict | None = None) -> dict:
    """Машина участника: данные каталога, установленный номер (или null), бонус.
    profile_car_view (шаг 13А): ракурс из профиля игрока, если в заезде его машина профиля,
    иначе null (клиент рисует спереди)."""
    car = cars_data.get_car(car_id)
    view = None
    if user and car and user.get("profile_car_id") == car_id:
        view = top_car.profile_view(car, user.get("profile_car_view"))
    return {
        "car": cars_data.public_car(car),
        "plate": iss.public_plate(plate) if plate else None,
        "bonus": bonus,
        "bonus_pct": round(bonus * 100, 2),
        "profile_car_view": view,
    }


def _level(doc: dict) -> dict:
    return level_info(doc.get("xp") or 0)


async def _defense_card(uid: int, user: dict, docs: list[dict]) -> dict:
    """Моя защитная машина с учётом авто-выбора."""
    car_id = dr.choose_defense_car(user.get("duel_car_id"), _owned_info(docs))
    if car_id is None:
        return {"car_id": None, "is_auto": True, "side": None}
    gdoc = next(d for d in docs if d["car_id"] == car_id)
    plate = await _installed_plate(uid, gdoc)
    return {"car_id": car_id, "is_auto": car_id != user.get("duel_car_id"),
            "side": _side(car_id, plate, _bonus_of(plate), user)}


# ------------------------------------------------------------------ подбор соперника

async def _recent_opponent_ids(uid: int) -> set[int]:
    """Игроки, с которыми я бился в последних N своих атаках (боты в счёт не идут)."""
    docs = await get_duels().find(
        {"attacker_id": uid, "defender_id": {"$ne": None}}, {"defender_id": 1}
    ).sort([("created_at", -1)]).limit(dc.DUEL_RECENT_OPPONENTS).to_list(dc.DUEL_RECENT_OPPONENTS)
    return {d["defender_id"] for d in docs}


async def _load_candidates(user_ids: list[int]) -> list[dict]:
    """Для пачки игроков: их защитная машина (с авто-выбором) и данные профиля."""
    users = {u["telegram_id"]: u async for u in get_users().find(
        {"telegram_id": {"$in": user_ids}},
        {"telegram_id": 1, "nickname": 1, "xp": 1, **cosmetics.LOOK_FIELDS,
         "duel_car_id": 1, "profile_car_id": 1, "profile_car_view": 1})}
    by_user: dict[int, list[dict]] = {}
    async for g in get_garage().find({"user_id": {"$in": user_ids}},
                                     {"user_id": 1, "car_id": 1, "plate_id": 1}):
        by_user.setdefault(g["user_id"], []).append(g)

    out = []
    for uid, user in users.items():
        docs = by_user.get(uid) or []
        car_id = dr.choose_defense_car(user.get("duel_car_id"), _owned_info(docs))
        if car_id is None:
            continue
        out.append({"user": user, "garage": next(d for d in docs if d["car_id"] == car_id),
                    "car_id": car_id, "tier": cars_data.get_car(car_id)["tier"]})
    return out


async def _find_real_opponent(uid: int, my_tier: int) -> dict | None:
    """Случайный другой игрок с подходящей защитной машиной, не из последних 10 моих соперников.
    Пачка случайных игроков берётся через $sample (по гаражам: игрок без машин не участвует),
    затем фильтр по tier. До DUEL_MATCH_BATCHES пачек, дальше бот."""
    excluded = {uid} | await _recent_opponent_ids(uid)
    for _ in range(dc.DUEL_MATCH_BATCHES):
        rows = await get_garage().aggregate([
            {"$match": {"user_id": {"$nin": list(excluded)}}},
            {"$group": {"_id": "$user_id"}},
            {"$sample": {"size": dc.DUEL_MATCH_BATCH_SIZE}},
        ]).to_list(dc.DUEL_MATCH_BATCH_SIZE)
        ids = [r["_id"] for r in rows]
        if not ids:
            return None
        excluded.update(ids)
        cands = dr.filter_by_tier(my_tier, await _load_candidates(ids))
        if cands:
            c = _rng.choice(cands)
            plate = await _installed_plate(c["user"]["telegram_id"], c["garage"])
            u = c["user"]
            return {"is_bot": False, "user_id": u["telegram_id"], "bot_name": None,
                    "nickname": u["nickname"], **cosmetics.look_fields(u),
                    "level": _level(u)["level"], "is_vip": is_vip_active(u),
                    "car_id": c["car_id"], "plate": plate, "bonus": _bonus_of(plate),
                    "profile": {"profile_car_id": u.get("profile_car_id"),
                                "profile_car_view": u.get("profile_car_view")}}
    return None


def _make_bot(my_tier: int, my_level: int) -> dict:
    """Бот: случайная машина каталога нужного tier, без номера, ник из BOT_NAMES."""
    car = dr.pick_bot_car(my_tier, cars_data.all_cars(), _rng)
    name = _rng.choice(dc.BOT_NAMES)
    return {"is_bot": True, "user_id": None, "bot_name": name, "nickname": name,
            "avatar": dr.bot_avatar(name, cosmetics.free_avatar_ids()), "look": None,
            "level": dr.bot_level(my_level, _rng),
            "is_vip": False, "car_id": car["car_id"], "plate": None, "bonus": 0.0, "profile": None}


# ------------------------------------------------------------------ чтение

@router.get("/duels/config")
async def duels_config(tg: dict = Depends(get_current_user)):
    uid = tg["id"]
    user = await _get_user(uid, {"duel_day": 1, "duel_attacks_today": 1})
    now = datetime.now(timezone.utc)
    return {
        "distance_m": rc.DUEL_DISTANCE_M,
        "daily_limit": dc.DUEL_DAILY_LIMIT,
        "per_minute_limit": dc.DUEL_PER_MINUTE_LIMIT,
        "attacks_left": dr.attacks_left(user, moscow_day(now)),
        "reset_in": seconds_until_reset(now),
        "tier_range": dc.DUEL_TIER_RANGE,
        "rewards": {
            "win": {"laurels": dc.DUEL_WIN_LAURELS, "xp": dc.DUEL_WIN_XP},
            "lose": {"laurels": dc.DUEL_LOSE_LAURELS, "xp": dc.DUEL_LOSE_XP},
            "win_vs_bot": {"laurels": dr.calc_rewards(True, True)[0], "xp": dc.DUEL_WIN_XP},
            "bot_reward_mult": dc.DUEL_BOT_REWARD_MULT,
        },
        # доля прибавки к мощности по редкости номера; "none" = номера нет
        "plate_bonus": {("none" if k is None else k): v for k, v in rc.PLATE_POWER_BONUS.items()},
    }


def _history_item(uid: int, d: dict, people: dict) -> dict:
    """Строка истории с точки зрения игрока uid (роль attacker или defender)."""
    is_att = d["attacker_id"] == uid
    if is_att:
        other_id = d.get("defender_id")
        opp_name = d.get("bot_name") if d.get("is_bot") else (people.get(other_id) or {}).get("nickname")
        if d.get("is_bot") and d.get("bot_name"):
            opp_look = {"avatar": dr.bot_avatar(d["bot_name"], cosmetics.free_avatar_ids()), "look": None}
        else:
            opp_look = cosmetics.look_fields(people.get(other_id))
        my_car, opp_car = d["attacker_car_id"], d["defender_car_id"]
        my_t, opp_t = d["attacker_time"], d["defender_time"]
        my_v, opp_v = d["attacker_speed"], d["defender_speed"]
        won = d["winner"] == "attacker"
    else:
        other_id = d["attacker_id"]
        opp_name = (people.get(other_id) or {}).get("nickname")
        opp_look = cosmetics.look_fields(people.get(other_id))
        my_car, opp_car = d["defender_car_id"], d["attacker_car_id"]
        my_t, opp_t = d["defender_time"], d["attacker_time"]
        my_v, opp_v = d["defender_speed"], d["attacker_speed"]
        won = d["winner"] == "defender"

    def car_ref(cid):
        car = cars_data.get_car(cid)
        return {"car_id": cid, "title": car["title"] if car else None}

    return {
        "id": str(d["_id"]),
        "role": "attacker" if is_att else "defender",
        "result": "win" if won else "lose",
        "opponent": {"nickname": opp_name or "Игрок", **opp_look,
                     "is_bot": bool(d.get("is_bot")) and is_att,
                     # шаг 17: Telegram ID соперника для профиля; у бота null
                     "id": None if d.get("is_bot") and is_att else other_id},
        "my_car": car_ref(my_car), "opponent_car": car_ref(opp_car),
        "my_time": my_t, "opponent_time": opp_t,
        "my_speed": my_v, "opponent_speed": opp_v,
        # награды получает только атакующий; защитник не получает и не теряет ничего
        "laurels": d.get("laurels", 0) if is_att else 0,
        "xp": d.get("xp", 0) if is_att else 0,
        "created_at": d["created_at"].isoformat(),
    }


async def _history_page(uid: int, page: int, per_page: int) -> dict:
    duels = get_duels()
    flt = {"$or": [{"attacker_id": uid}, {"defender_id": uid}]}
    total = await duels.count_documents(flt)
    docs = await (duels.find(flt).sort([("created_at", -1), ("_id", -1)])
                  .skip((page - 1) * per_page).limit(per_page).to_list(per_page))
    other_ids = {d["defender_id"] if d["attacker_id"] == uid else d["attacker_id"] for d in docs}
    other_ids.discard(None)
    people = {}
    if other_ids:
        async for u in get_users().find({"telegram_id": {"$in": list(other_ids)}},
                                        {"telegram_id": 1, "nickname": 1, **cosmetics.LOOK_FIELDS}):
            people[u["telegram_id"]] = u
    return {"items": [_history_item(uid, d, people) for d in docs],
            "page": page, "per_page": per_page, "total": total,
            "pages": max(1, math.ceil(total / per_page))}


@router.get("/duels/state")
async def duels_state(tg: dict = Depends(get_current_user)):
    """Экран дуэлей: защитная машина (с авто-выбором), попытки, победы/поражения, последние дуэли."""
    uid = tg["id"]
    user = await _get_user(uid)
    docs = await _garage_docs(uid)
    wins, losses = user.get("duel_wins") or 0, user.get("duel_losses") or 0
    now = datetime.now(timezone.utc)
    hist = await _history_page(uid, 1, dc.DUEL_STATE_RECENT)
    return {
        "defense": await _defense_card(uid, user, docs),
        "has_cars": bool(docs),
        "attacks_left": dr.attacks_left(user, moscow_day(now)),
        "daily_limit": dc.DUEL_DAILY_LIMIT,
        "reset_in": seconds_until_reset(now),
        "wins": wins, "losses": losses,
        "winrate": round(dr.calc_winrate(wins, losses) * 100, 1),
        "recent": hist["items"],
    }


@router.get("/duels/history")
async def duels_history(page: int = 1, per_page: int = dc.DUEL_HISTORY_PER_PAGE,
                        tg: dict = Depends(get_current_user)):
    uid = tg["id"]
    await _get_user(uid, {"_id": 1})
    page = max(1, page)
    per_page = min(dc.DUEL_HISTORY_PER_PAGE_MAX, max(1, per_page))
    return await _history_page(uid, page, per_page)


# ------------------------------------------------------------------ защита и превью

async def _my_car_doc(uid: int, car_id: int) -> dict:
    """Своя машина из гаража (чужую выбрать нельзя)."""
    if cars_data.get_car(car_id) is None:
        raise HTTPException(404, ERR_NOT_OWNED)
    doc = await get_garage().find_one({"user_id": uid, "car_id": car_id},
                                      {"car_id": 1, "plate_id": 1})
    if doc is None:
        raise HTTPException(404, ERR_NOT_OWNED)
    return doc


@router.post("/duels/defense")
async def set_defense(body: CarIn, tg: dict = Depends(get_current_user)):
    """Задать защитную машину (только своя из гаража)."""
    uid = tg["id"]
    _spam_guard(uid)
    await _my_car_doc(uid, body.car_id)
    res = await get_users().update_one({"telegram_id": uid}, {"$set": {"duel_car_id": body.car_id}})
    if res.matched_count == 0:
        raise HTTPException(404, ERR_NO_PROFILE)
    user = await _get_user(uid)
    return {"ok": True, "defense": await _defense_card(uid, user, await _garage_docs(uid))}


@router.post("/duels/preview")
async def preview(body: CarIn, tg: dict = Depends(get_current_user)):
    """Итоговые характеристики моей машины с бонусом номера и расчётное время (без случайности)."""
    uid = tg["id"]
    _spam_guard(uid)
    gdoc = await _my_car_doc(uid, body.car_id)
    plate = await _installed_plate(uid, gdoc)
    bonus = _bonus_of(plate)
    data = await asyncio.to_thread(race.car_preview, body.car_id, bonus)
    me = await _get_user(uid, {"profile_car_id": 1, "profile_car_view": 1})
    return {"mine": _side(body.car_id, plate, bonus, me), "preview": data,
            "distance_m": rc.DUEL_DISTANCE_M}


# ------------------------------------------------------------------ дуэль

@router.post("/duels/start")
async def start_duel(body: CarIn, tg: dict = Depends(get_current_user)):
    uid = tg["id"]
    _spam_guard(uid)
    user = await _get_user(uid)
    docs = await _garage_docs(uid)
    if not docs:
        raise HTTPException(400, ERR_NO_CARS)
    mine = await _my_car_doc(uid, body.car_id)
    car = cars_data.get_car(body.car_id)

    now = datetime.now(timezone.utc)
    today = moscow_day(now)
    # Быстрый отказ без нагрузки; окончательное решение принимает условное обновление в транзакции
    if not dr.can_attack(user, today):
        raise HTTPException(429, ERR_DAILY.format(limit=dc.DUEL_DAILY_LIMIT))
    if not _per_minute.try_acquire(uid):
        raise HTTPException(429, ERR_MINUTE)

    my_plate = await _installed_plate(uid, mine)
    my_bonus = _bonus_of(my_plate)
    my_level = _level(user)["level"]

    opp = await _find_real_opponent(uid, car["tier"]) or _make_bot(car["tier"], my_level)

    seed = _rng.getrandbits(62)   # сохраняем в дуэли: результат воспроизводится при жалобах
    res = await asyncio.to_thread(race.run_duel, body.car_id, my_bonus,
                                  opp["car_id"], opp["bonus"], seed)
    won = res["winner"] == "a"
    laurels, xp = dr.calc_rewards(won, opp["is_bot"])

    duel_doc = {
        "attacker_id": uid, "defender_id": opp["user_id"],
        "is_bot": opp["is_bot"], "bot_name": opp["bot_name"],
        "attacker_car_id": body.car_id, "defender_car_id": opp["car_id"],
        "attacker_bonus": my_bonus, "defender_bonus": opp["bonus"],
        "attacker_time": res["a"]["time"], "defender_time": res["b"]["time"],
        "attacker_speed": res["a"]["speed_kmh"], "defender_speed": res["b"]["speed_kmh"],
        "attacker_reaction": res["a"]["reaction"], "defender_reaction": res["b"]["reaction"],
        "winner": "attacker" if won else "defender",
        "laurels": laurels, "xp": xp, "seed": seed, "created_at": now,
    }
    users, garage = get_users(), get_garage()

    async def tx(session):
        # 1. Машина и номер атакующего не изменились с момента расчёта
        if await garage.find_one({"user_id": uid, "car_id": body.car_id,
                                  "plate_id": mine.get("plate_id")}, {"_id": 1},
                                 session=session) is None:
            raise HTTPException(409, ERR_CHANGED)

        # 2. Новый день: сбрасываем счётчик (условие duel_day != today: повтор безопасен)
        await users.update_one({"telegram_id": uid, "duel_day": {"$ne": today}},
                               {"$set": {"duel_day": today, "duel_attacks_today": 0}},
                               session=session)

        # 3. ГЛАВНОЕ: попытка + награда + счётчики одним условным обновлением.
        #    duel_attacks_today < лимита в фильтре: на последнюю попытку пройдёт только один запрос
        after = await users.find_one_and_update(
            {"telegram_id": uid, "duel_day": today,
             "duel_attacks_today": {"$lt": dc.DUEL_DAILY_LIMIT}},
            {"$inc": {"duel_attacks_today": 1, "laurels": laurels, "xp": xp,
                      "duel_wins": 1 if won else 0, "duel_losses": 0 if won else 1}},
            return_document=ReturnDocument.AFTER, session=session)
        if after is None:
            if await users.find_one({"telegram_id": uid}, {"_id": 1}, session=session) is None:
                raise HTTPException(404, ERR_NO_PROFILE)
            raise HTTPException(429, ERR_DAILY.format(limit=dc.DUEL_DAILY_LIMIT))

        # 4. Уровень растёт только вверх ($max), рейтинг дуэлей: доля побед
        await users.update_one(
            {"_id": after["_id"]},
            {"$max": {"level": level_info(after["xp"])["level"]},
             "$set": {"duel_winrate": dr.calc_winrate(after["duel_wins"], after["duel_losses"])}},
            session=session)

        # 5. Запись дуэли (копия: при повторе транзакции _id не должен «залипнуть»)
        ins = await get_duels().insert_one(dict(duel_doc), session=session)

        # 6. Журнал операций
        await get_transactions().insert_one(
            make_transaction_doc(
                uid, "duel_win" if won else "duel_lose", laurels, xp,
                {"duel_id": str(ins.inserted_id), "car_id": body.car_id,
                 "opponent_car_id": opp["car_id"], "opponent_id": opp["user_id"],
                 "is_bot": opp["is_bot"]}),
            session=session)
        return after, ins.inserted_id

    after, duel_id = await iss.run_tx(tx)
    if laurels:
        await publish_balance(uid, "duel_win" if won else "duel_lose", after["laurels"])
    realtime.publish_sync(uid, ("profile",))   # шаг 24: XP, уровень и попытки дуэлей
    if opp["user_id"] is not None:
        # Шаг 24: защитнику — тост «на вас напали» (баланс защитника не меняется; с ограничением частоты)
        await realtime.publish_duel_defended(
            opp["user_id"], str(duel_id),
            {"id": uid, "nickname": user.get("nickname"), **cosmetics.look_fields(user)},
            not won)

    return {
        "ok": True,
        "duel_id": str(duel_id),
        "opponent": {"nickname": opp["nickname"], "avatar": opp["avatar"], "look": opp.get("look"),
                     "level": opp["level"],
                     "is_vip": opp["is_vip"], "is_bot": opp["is_bot"],
                     "id": opp["user_id"]},   # шаг 17: профиль соперника; у бота null
        "attacker": _side(body.car_id, my_plate, my_bonus, user),
        "defender": _side(opp["car_id"], opp["plate"], opp["bonus"], opp["profile"]),
        "result": {"winner": duel_doc["winner"], "won": won,
                   "attacker": res["a"], "defender": res["b"]},
        "timeline": res["timeline"],
        "rewards": {"laurels": laurels, "xp": xp},
        "laurels": after["laurels"], "xp": after["xp"], **level_info(after["xp"]),
        "duel_wins": after["duel_wins"], "duel_losses": after["duel_losses"],
        "attacks_left": max(0, dc.DUEL_DAILY_LIMIT - after["duel_attacks_today"]),
    }
