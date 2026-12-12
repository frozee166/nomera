"""Мастерская (крафт): GET /api/workshop/recipes, GET /api/workshop/candidates,
POST /api/workshop/craft.

Сжигание номеров, выдача результата, XP и запись в журнал выполняются в ОДНОЙ
MongoDB-транзакции: либо всё, либо ничего. Результат случайности (успех/неудача)
определяется ДО транзакции, чтобы повтор колбэка при конфликте не перебрасывал кубик.
Крафт не засчитывается как прокрутки в заданиях (tasks.on_spin не вызывается)."""
import logging
import math
import random
import re
import time
from collections import deque
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError

import game_config as gc
import issuing as iss
import rarity as rr
from auth import get_current_user
from db import get_plates, get_transactions, get_users, make_transaction_doc
from plate_rules import free_plate_filter
from routes.profile import level_info
from services import history, likes, realtime
from services.score import safe_recalc_score

log = logging.getLogger("nomer-club.workshop")
router = APIRouter(prefix="/api", tags=["workshop"])

_rng = random.SystemRandom()
ERR_NO_PROFILE = "Профиль не найден. Сначала пройдите регистрацию."
ERR_UNAVAILABLE = ("Часть выбранных номеров недоступна: они не ваши, выставлены на рынок, "
                   "стоят на машине или не той редкости. Ничего не сожжено.")


# ---------- Защита от частых запросов (в памяти процесса) ----------
_hits: dict[int, deque] = {}


def _rate_limit(user_id: int) -> None:
    now = time.monotonic()
    q = _hits.setdefault(user_id, deque())
    while q and now - q[0] >= 1.0:
        q.popleft()
    if len(q) >= gc.WORKSHOP_RATE_LIMIT_PER_SECOND:
        raise HTTPException(429, "Слишком много запросов. Подождите секунду.")
    q.append(now)
    if len(_hits) > 5000:
        for uid in [u for u, d in _hits.items() if not d or now - d[-1] > 1.0]:
            _hits.pop(uid, None)


# ---------- Вспомогательное ----------
def _aware(dt):
    """Даты из Mongo приходят с UTC (tz_aware), но на всякий случай добавляем пояс."""
    if dt is not None and dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt


def _recipes_out() -> list[dict]:
    out = []
    for rid, r in gc.CRAFT_RECIPES.items():
        out.append({
            "id": rid,
            "from": r["from"], "from_name": rr.RARITY_NAMES_RU[r["from"]],
            "to": r["to"], "to_name": rr.RARITY_NAMES_RU[r["to"]] if r["to"] else None,
            "reward_type": "plate" if r["to"] else "vip",
            "vip_days": None if r["to"] else gc.CRAFT_VIP_DAYS,
            "need": gc.CRAFT_PLATES_COUNT,
            "chance": gc.CRAFT_SUCCESS_CHANCE,
        })
    return out


def _countries_out() -> list[dict]:
    return [{"code": code, "name": c["name"], "regions": list(c["regions"])}
            for code, c in rr.COUNTRIES.items()]


def _parse_ids(plate_ids: list[str]) -> list[tuple[str, str]]:
    """Публичные id -> пары (страна, ключ). Каждый номер можно указать один раз."""
    pairs: list[tuple[str, str]] = []
    for pid in plate_ids:
        try:
            pairs.append(iss.parse_public_plate_id(pid))
        except ValueError:
            raise HTTPException(400, "Некорректный номер в списке.")
    if len(set(pairs)) != len(pairs):
        raise HTTPException(400, "Каждый номер можно указать только один раз.")
    return pairs


def _resolve_region(country: str, rarity: str, raw) -> str | None:
    """Регион результата: None = случайный. Ошибки возвращаем ДО сжигания."""
    if raw is None or str(raw).strip().casefold() in gc.RANDOM_REGION_ALIASES:
        return None
    c = rr.COUNTRIES[country]
    if not c["regions"]:
        raise HTTPException(400, f"В стране «{c['name']}» нет регионов: выберите «случайный».")
    region = rr.normalize_text(raw)
    if region not in c["regions"]:
        raise HTTPException(400, f"Неизвестный код региона «{str(raw)[:8]}» для страны «{c['name']}».")
    if not iss.region_supports(country, rarity, region):
        raise HTTPException(
            400, f"Для региона {region} нельзя получить номер редкости "
                 f"«{rr.RARITY_NAMES_RU[rarity]}». Выберите другой регион или «случайный».")
    return region


# ---------- Модели запросов ----------
class CraftIn(BaseModel):
    recipe: str
    country: str | None = None   # нужна для рецептов, дающих номер
    region: str | None = None    # код региона или "случайный"
    plate_ids: list[str]


# ---------- Маршруты ----------
@router.get("/workshop/recipes")
async def workshop_recipes(tg: dict = Depends(get_current_user)):
    """Рецепты, шанс, сколько у игрока номеров каждой редкости (без выставленных), страны."""
    uid = tg["id"]
    user = await get_users().find_one({"telegram_id": uid}, {"_id": 1, "vip_until": 1})
    if user is None:
        raise HTTPException(404, ERR_NO_PROFILE)

    available = {r: 0 for r in rr.RARITIES}
    async for row in get_plates().aggregate([
        {"$match": {"owner_id": uid, **free_plate_filter()}},
        {"$group": {"_id": "$rarity", "n": {"$sum": 1}}},
    ]):
        if row["_id"] in available:
            available[row["_id"]] = row["n"]

    vip_until = _aware(user.get("vip_until"))
    return {
        "recipes": _recipes_out(),
        "available": available,
        "countries": _countries_out(),
        "success_chance": gc.CRAFT_SUCCESS_CHANCE,
        "xp_per_craft": gc.CRAFT_XP,
        "vip_until": vip_until.isoformat() if vip_until else None,
    }


@router.get("/workshop/candidates")
async def workshop_candidates(
    rarity: str,
    country: str | None = None,
    q: str | None = None,
    page: int = 1,
    per_page: int = gc.CANDIDATES_PER_PAGE_DEFAULT,
    tg: dict = Depends(get_current_user),
):
    """Мои номера этой редкости, доступные для сжигания (свободные: не на рынке и не на машине)."""
    if rarity not in {r["from"] for r in gc.CRAFT_RECIPES.values()}:
        raise HTTPException(400, "Для этой редкости нет рецептов крафта.")
    page = max(1, page)
    per_page = min(gc.CANDIDATES_PER_PAGE_MAX, max(1, per_page))

    flt: dict = {"owner_id": tg["id"], "rarity": rarity, **free_plate_filter()}
    if country:
        if country not in rr.COUNTRIES:
            raise HTTPException(400, "Неизвестная страна.")
        flt["country"] = country
    if q:
        norm = rr.normalize_text(q[:32])  # кириллица/латиница в поиске равнозначны
        if norm:
            flt["key"] = {"$regex": re.escape(norm)}

    plates = get_plates()
    total = await plates.count_documents(flt)
    docs = await (plates.find(flt, {"display": 1, "country": 1, "key": 1, "rarity": 1,
                                    "region": 1, "created_at": 1})
                  .sort([("created_at", -1), ("_id", -1)])
                  .skip((page - 1) * per_page).limit(per_page).to_list(per_page))
    return {
        "items": [{**iss.public_plate(d), "created_at": d["created_at"].isoformat()} for d in docs],
        "page": page, "per_page": per_page, "total": total,
        "pages": max(1, math.ceil(total / per_page)),
        "need": gc.CRAFT_PLATES_COUNT,
    }


@router.post("/workshop/craft")
async def workshop_craft(body: CraftIn, tg: dict = Depends(get_current_user)):
    uid = tg["id"]
    _rate_limit(uid)

    recipe = gc.CRAFT_RECIPES.get(body.recipe)
    if recipe is None:
        raise HTTPException(400, "Неизвестный рецепт.")
    need = gc.CRAFT_PLATES_COUNT
    if len(body.plate_ids) != need:
        raise HTTPException(400, f"Нужно выбрать ровно {need} номеров.")
    pairs = _parse_ids(body.plate_ids)

    # Для рецептов с номером: страна и регион проверяются ДО сжигания
    country = region = None
    if recipe["to"]:
        country = (body.country or "").strip().upper()
        if country not in rr.COUNTRIES:
            raise HTTPException(400, "Выберите страну результата из списка.")
        region = _resolve_region(country, recipe["to"], body.region)

    # Кубик бросаем один раз, вне транзакции (колбэк транзакции может выполниться повторно)
    success = _rng.random() < gc.CRAFT_SUCCESS_CHANCE
    now = datetime.now(timezone.utc)
    users, plates = get_users(), get_plates()

    async def tx(session):
        # 1. Профиль: +XP за крафт. Запись в документ пользователя заодно сериализует
        #    параллельные крафты одного игрока.
        user = await users.find_one_and_update(
            {"telegram_id": uid},
            {"$set": {"workshop_touch_at": now}, "$inc": {"xp": gc.CRAFT_XP}},
            return_document=ReturnDocument.AFTER, session=session)
        if user is None:
            raise HTTPException(404, ERR_NO_PROFILE)

        # 2. Все 20 номеров: свои, свободные (не на рынке и не на машине), нужной редкости
        docs = await plates.find(
            {"owner_id": uid, **free_plate_filter(), "rarity": recipe["from"],
             "$or": [{"country": c, "key": k} for c, k in pairs]},
            {"display": 1, "country": 1, "key": 1, "rarity": 1, "region": 1},
            session=session).to_list(need)
        if len(docs) != need:
            raise HTTPException(400, ERR_UNAVAILABLE)

        # 3. Сжигаем (условия в фильтре страхуют от гонки с выставлением на рынок
        #    и с установкой номера на машину)
        res = await plates.delete_many(
            {"_id": {"$in": [d["_id"] for d in docs]}, "owner_id": uid,
             **free_plate_filter()}, session=session)
        if res.deleted_count != need:
            raise HTTPException(409, "Номера изменились во время запроса. Ничего не сожжено, "
                                     "попробуйте ещё раз.")
        # Лайки сожжённых номеров удаляются вместе с ними (шаг 17)
        await likes.drop_plate_likes(session, docs)

        # 4. Награда
        reward = None
        new_plate = None
        meta = {"recipe": body.recipe, "success": success, "burned": need}
        if success and recipe["to"]:
            plate = await iss.issue_plate(country, recipe["to"], uid, source="craft",
                                          region=region, session=session)
            new_plate = plate
            reward = {"type": "plate", "plate": iss.public_plate(plate),
                      "downgraded": plate["rarity"] != recipe["to"]}
            meta["reward"] = plate["display"]
        elif success:
            # VIP: если уже активен, продлеваем от текущего vip_until
            current = _aware(user.get("vip_until"))
            base = current if current and current > now else now
            until = base + timedelta(days=gc.CRAFT_VIP_DAYS)
            await users.update_one(
                {"_id": user["_id"]}, {"$set": {"vip_until": until, "is_vip": True}},
                session=session)
            reward = {"type": "vip", "days": gc.CRAFT_VIP_DAYS, "vip_until": until.isoformat()}
            meta["reward"] = "vip"

        # 5. Журнал операций (в той же транзакции)
        tx_res = await get_transactions().insert_one(
            make_transaction_doc(uid, "craft", 0, gc.CRAFT_XP, meta), session=session)

        # 6. Журнал событий (шаг 13Б): ровно одно «сожжён» и при выдаче номера одно «получен»
        if new_plate is not None:
            reward_ev = {"type": "plate", "plate": history.plate_obj(new_plate)}
        elif success:
            reward_ev = {"type": "vip", "days": gc.CRAFT_VIP_DAYS}
        else:
            reward_ev = None
        await history.record(
            session, history.PLATE_BURNED, [history.plate_obj(d) for d in docs],
            from_id=uid, to_id=None, source="craft",
            result={"recipe": body.recipe, "chance": gc.CRAFT_SUCCESS_CHANCE,
                    "success": success, "reward": reward_ev},
            ref_coll="transactions", ref_id=tx_res.inserted_id, created_at=now)
        if new_plate is not None:
            await history.record(session, history.PLATE_RECEIVED, [history.plate_obj(new_plate)],
                                 from_id=None, to_id=uid, source="craft",
                                 ref_coll="transactions", ref_id=tx_res.inserted_id,
                                 created_at=now)

        return {"xp": user["xp"], "id": user["_id"], "reward": reward,
                "burned": [d["display"] for d in docs]}

    out = None
    for _ in range(gc.WORKSHOP_TX_ATTEMPTS):
        try:
            out = await iss.run_tx(tx)
            break
        except DuplicateKeyError:
            continue  # редкая гонка за ключ нового номера: транзакция откатилась, повторяем
    if out is None:
        raise HTTPException(409, "Не удалось выдать результат. Номера не сожжены, "
                                 "попробуйте ещё раз.")

    # Очки коллекции: номера сожжены (и, возможно, выдан новый), пересчитываем после коммита.
    # Featured-номер, если он сгорел, сбрасывается внутри recalc_score
    await safe_recalc_score(uid)

    lvl = level_info(out["xp"])
    try:  # уровень в профиле только растёт ($max), как в spin.py
        await users.update_one({"_id": out["id"]}, {"$max": {"level": lvl["level"]}})
    except Exception:
        log.exception("Не удалось обновить уровень")  # не критично: уровень считается из XP
    realtime.publish_sync(uid, ("plates", "profile"))   # шаг 24: номера, XP и VIP

    return {
        "success": success,
        "recipe": body.recipe,
        "reward": out["reward"],      # номер, VIP или None при неудаче
        "burned": out["burned"],      # display сожжённых номеров
        "burned_count": len(out["burned"]),
        "gained_xp": gc.CRAFT_XP,
        "xp": out["xp"],
        **lvl,
    }
