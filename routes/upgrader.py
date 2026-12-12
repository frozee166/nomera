"""Апгрейдер: GET /api/upgrader/config, GET /api/upgrader/candidates,
POST /api/upgrader/preview, POST /api/upgrader/run.

Игрок ставит свои номера более низкой редкости и пытается получить номер целевой редкости.
Шанс = clamp(сумма_очков / (очки_цели * UPGRADE_CHANCE_DIVISOR), мин, макс). Он ВСЕГДА
считается на сервере по данным из базы: клиенту не доверяем ни очки, ни редкость.

Поставленные номера сгорают при любом исходе (при успехе они «обмениваются» на результат,
иначе при успехе игрок оставлял бы ставку себе и фармил номера бесконечно).

Сжигание, выдача результата, журнал операций и запись в upgrade_log выполняются в ОДНОЙ
MongoDB-транзакции. Случайное число бросается ДО транзакции (колбэк может выполниться
повторно, и повтор не должен перебрасывать кубик), а шанс, с которым оно сравнивается,
считается уже внутри транзакции по реально прочитанным номерам.
Улучшение не засчитывается как прокрутка в заданиях (tasks.on_spin не вызывается)."""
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
from db import get_plates, get_upgrade_log, get_users, get_transactions, make_transaction_doc
from plate_rules import free_plate_filter
from services import history, likes, realtime
from services.score import safe_recalc_score

log = logging.getLogger("nomer-club.upgrader")
router = APIRouter(prefix="/api", tags=["upgrader"])

_rng = random.SystemRandom()  # криптостойкий генератор: результат нельзя предсказать
ERR_NO_PROFILE = "Профиль не найден. Сначала пройдите регистрацию."
ERR_UNAVAILABLE = ("Часть выбранных номеров недоступна: они не ваши, выставлены на рынок, "
                   "стоят на машине или их редкость не ниже целевой. Ничего не сожжено.")


# ---------- Защита от частых запросов (в памяти процесса) ----------
_run_hits: dict[int, deque] = {}
_preview_hits: dict[int, deque] = {}
_candidates_hits: dict[int, deque] = {}


def _rate_limit(hits: dict[int, deque], limit: int, user_id: int) -> None:
    now = time.monotonic()
    q = hits.setdefault(user_id, deque())
    while q and now - q[0] >= 1.0:
        q.popleft()
    if len(q) >= limit:
        raise HTTPException(429, "Слишком много запросов. Подождите секунду.")
    q.append(now)
    if len(hits) > 5000:  # чистим давно неактивных, чтобы словарь не рос бесконечно
        for uid in [u for u, d in hits.items() if not d or now - d[-1] > 1.0]:
            hits.pop(uid, None)


# ---------- Чистые функции ----------
def compute_chance(points: int, target: str) -> float:
    """Шанс успеха (0..1): очки ставки / (очки цели * делитель), в границах из game_config."""
    raw = points / (gc.UPGRADE_POINTS[target] * gc.UPGRADE_CHANCE_DIVISOR)
    return min(gc.UPGRADE_CHANCE_MAX, max(gc.UPGRADE_CHANCE_MIN, raw))


def _lower_rarities(target: str) -> list[str]:
    """Редкости, номера которых можно ставить на эту цель (строго ниже целевой)."""
    rank = rr.RARITY_RANK[target]
    return [r for r in gc.UPGRADE_POINTS if rr.RARITY_RANK[r] < rank]


def _check_target(target: str) -> str:
    if target not in gc.UPGRADE_TARGETS:
        raise HTTPException(400, "Выберите целевую редкость: "
                                 + ", ".join(gc.UPGRADE_TARGETS) + ".")
    return target


def _parse_ids(plate_ids: list[str]) -> list[tuple[str, str]]:
    """Публичные id -> пары (страна, ключ). Каждый номер можно указать один раз."""
    if len(plate_ids) > gc.UPGRADE_MAX_PLATES:  # режем до любых запросов к базе
        raise HTTPException(400, f"В ставке не больше {gc.UPGRADE_MAX_PLATES} номеров.")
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


async def _load_bet(uid: int, target: str, pairs: list[tuple[str, str]], session=None) -> list[dict]:
    """Ставка из базы: номера свои, свободные (не на рынке и не на машине), редкость ниже целевой.
    Очки считаются по редкости из базы, а не по данным клиента."""
    if not pairs:
        return []
    docs = await get_plates().find(
        {"owner_id": uid, **free_plate_filter(), "rarity": {"$in": _lower_rarities(target)},
         "$or": [{"country": c, "key": k} for c, k in pairs]},
        {"display": 1, "rarity": 1, "country": 1, "key": 1, "region": 1},
        session=session).to_list(len(pairs))
    if len(docs) != len(pairs):
        raise HTTPException(400, ERR_UNAVAILABLE)
    return docs


def _points(docs: list[dict]) -> int:
    return sum(gc.UPGRADE_POINTS[d["rarity"]] for d in docs)


# ---------- Модели запросов ----------
class PreviewIn(BaseModel):
    target: str
    plate_ids: list[str]


class RunIn(BaseModel):
    target: str
    country: str
    region: str | None = None    # код региона или "случайный"
    plate_ids: list[str]


# ---------- Маршруты ----------
@router.get("/upgrader/config")
async def upgrader_config(tg: dict = Depends(get_current_user)):
    """Очки, формула, границы и страны. Всё берётся из game_config, клиент ничего не хардкодит."""
    return {
        "points": dict(gc.UPGRADE_POINTS),
        "targets": [
            {"id": t, "name": rr.RARITY_NAMES_RU[t], "points": gc.UPGRADE_POINTS[t],
             "allowed_rarities": _lower_rarities(t)}
            for t in gc.UPGRADE_TARGETS
        ],
        "formula": {
            "chance": "clamp(сумма_очков / (очки_цели * divisor), min, max)",
            "divisor": gc.UPGRADE_CHANCE_DIVISOR,
            "min": gc.UPGRADE_CHANCE_MIN,
            "max": gc.UPGRADE_CHANCE_MAX,
        },
        "min_plates": gc.UPGRADE_MIN_PLATES,
        "max_plates": gc.UPGRADE_MAX_PLATES,
        "runs_per_hour": gc.UPGRADE_RUNS_PER_HOUR,
        "countries": [{"code": code, "name": c["name"], "regions": list(c["regions"])}
                      for code, c in rr.COUNTRIES.items()],
    }


@router.get("/upgrader/candidates")
async def upgrader_candidates(
    target: str,
    rarity: str | None = None,
    country: str | None = None,
    q: str | None = None,
    page: int = 1,
    per_page: int = gc.CANDIDATES_PER_PAGE_DEFAULT,
    tg: dict = Depends(get_current_user),
):
    """Мои номера, которые можно поставить на эту цель: редкость строго ниже целевой, свободные
    (не на рынке и не на машине). В отличие от /api/workshop/candidates не зависит от рецептов крафта. Без параметра
    rarity отдаёт все подходящие редкости сразу. Те же условия, что в _load_bet: сервер всё равно
    перепроверяет ставку при preview и run."""
    uid = tg["id"]
    _rate_limit(_candidates_hits, gc.UPGRADER_PREVIEW_RATE_LIMIT_PER_SECOND, uid)
    target = _check_target(target)
    allowed = _lower_rarities(target)
    if rarity:
        if rarity not in allowed:
            raise HTTPException(400, "Эта редкость не подходит для выбранной цели.")
        rarities = [rarity]
    else:
        rarities = allowed
    page = max(1, page)
    per_page = min(gc.CANDIDATES_PER_PAGE_MAX, max(1, per_page))

    flt: dict = {"owner_id": uid, **free_plate_filter(), "rarity": {"$in": rarities}}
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
        "target": target, "allowed_rarities": allowed,
    }


@router.post("/upgrader/preview")
async def upgrader_preview(body: PreviewIn, tg: dict = Depends(get_current_user)):
    """Шанс для текущей ставки без сжигания (для живого показа). Состав ставки может быть
    неполным (меньше минимума): тогда can_run = False с пояснением."""
    uid = tg["id"]
    _rate_limit(_preview_hits, gc.UPGRADER_PREVIEW_RATE_LIMIT_PER_SECOND, uid)
    target = _check_target(body.target)
    pairs = _parse_ids(body.plate_ids)
    docs = await _load_bet(uid, target, pairs)

    points = _points(docs)
    chance = compute_chance(points, target)
    count = len(docs)
    reason = None
    if count < gc.UPGRADE_MIN_PLATES:
        reason = f"Нужно минимум {gc.UPGRADE_MIN_PLATES} номера."
    return {
        "target": target,
        "count": count,
        "points": points,
        "target_points": gc.UPGRADE_POINTS[target],
        "chance": chance,
        "chance_percent": round(chance * 100, 2),
        "can_run": reason is None,
        "reason": reason,
    }


@router.post("/upgrader/run")
async def upgrader_run(body: RunIn, tg: dict = Depends(get_current_user)):
    uid = tg["id"]
    _rate_limit(_run_hits, gc.UPGRADER_RATE_LIMIT_PER_SECOND, uid)

    target = _check_target(body.target)
    pairs = _parse_ids(body.plate_ids)
    if len(pairs) < gc.UPGRADE_MIN_PLATES:
        raise HTTPException(400, f"Нужно положить минимум {gc.UPGRADE_MIN_PLATES} номера.")

    # Страна и регион проверяются ДО сжигания
    country = (body.country or "").strip().upper()
    if country not in rr.COUNTRIES:
        raise HTTPException(400, "Выберите страну результата из списка.")
    region = _resolve_region(country, target, body.region)

    # Кубик бросаем один раз, вне транзакции (колбэк транзакции может выполниться повторно)
    roll = _rng.random()
    now = datetime.now(timezone.utc)
    users, plates = get_users(), get_plates()

    async def tx(session):
        # 1. Запись в документ пользователя сериализует параллельные запуски одного игрока:
        #    два одновременных запуска не проскочат лимит и не потратят один номер дважды.
        user = await users.find_one_and_update(
            {"telegram_id": uid}, {"$set": {"upgrader_touch_at": now}},
            return_document=ReturnDocument.AFTER, session=session)
        if user is None:
            raise HTTPException(404, ERR_NO_PROFILE)

        # 2. Лимит запусков в час (считаем по журналу, уже внутри транзакции)
        runs = await get_upgrade_log().count_documents(
            {"user_id": uid, "created_at": {"$gte": now - timedelta(hours=1)}}, session=session)
        if runs >= gc.UPGRADE_RUNS_PER_HOUR:
            raise HTTPException(
                429, f"Лимит: {gc.UPGRADE_RUNS_PER_HOUR} запусков в час. Попробуйте позже.")

        # 3. Ставка и шанс считаются на сервере по данным базы
        docs = await _load_bet(uid, target, pairs, session=session)
        points = _points(docs)
        chance = compute_chance(points, target)
        success = roll < chance

        # 4. Сжигаем ставку (условия в фильтре страхуют от гонки с выставлением на рынок
        #    и с установкой номера на машину)
        res = await plates.delete_many(
            {"_id": {"$in": [d["_id"] for d in docs]}, "owner_id": uid,
             **free_plate_filter()}, session=session)
        if res.deleted_count != len(docs):
            raise HTTPException(409, "Номера изменились во время запроса. Ничего не сожжено, "
                                     "попробуйте ещё раз.")
        # Лайки сожжённых номеров удаляются вместе с ними (шаг 17)
        await likes.drop_plate_likes(session, docs)

        # 5. Награда при успехе
        reward = None
        meta = {"target": target, "success": success, "burned": len(docs),
                "points": points, "chance": round(chance, 4)}
        if success:
            plate = await iss.issue_plate(country, target, uid, source="upgrade",
                                          region=region, session=session)
            reward = {"type": "plate", "plate": iss.public_plate(plate),
                      "downgraded": plate["rarity"] != target}
            meta["reward"] = plate["display"]

        # 6. Журнал операций и upgrade_log (для разбора жалоб) в той же транзакции
        await get_transactions().insert_one(
            make_transaction_doc(uid, "upgrade", 0, 0, meta), session=session)
        log_res = await get_upgrade_log().insert_one({
            "user_id": uid, "target": target, "chance": round(chance, 4), "success": success,
            "burned_count": len(docs), "created_at": now,
            # дополнительно для разбора жалоб:
            "points": points, "country": country, "region": region,
            "reward": meta.get("reward"),
        }, session=session)

        # 7. Журнал событий (шаг 13Б): ровно одно «сожжён» и при успехе одно «получен»
        await history.record(
            session, history.PLATE_BURNED, [history.plate_obj(d) for d in docs],
            from_id=uid, to_id=None, source="upgrade",
            result={"target": target, "chance": round(chance, 4), "success": success,
                    "reward": ({"type": "plate", "plate": history.plate_obj(plate)}
                               if success else None)},
            ref_coll="upgrade_log", ref_id=log_res.inserted_id, created_at=now)
        if success:
            await history.record(session, history.PLATE_RECEIVED, [history.plate_obj(plate)],
                                 from_id=None, to_id=uid, source="upgrade",
                                 ref_coll="upgrade_log", ref_id=log_res.inserted_id,
                                 created_at=now)

        return {"chance": chance, "points": points, "reward": reward,
                "burned": [d["display"] for d in docs], "success": success}

    out = None
    for _ in range(gc.UPGRADER_TX_ATTEMPTS):
        try:
            out = await iss.run_tx(tx)
            break
        except DuplicateKeyError:
            continue  # редкая гонка за ключ нового номера: транзакция откатилась, повторяем
    if out is None:
        raise HTTPException(409, "Не удалось выдать результат. Номера не сожжены, "
                                 "попробуйте ещё раз.")

    # Очки коллекции: ставка сожжена (и, возможно, выдан результат), пересчёт после коммита.
    # Featured-номер, если он сгорел, сбрасывается внутри recalc_score
    await safe_recalc_score(uid)
    realtime.publish_sync(uid, ("plates",))   # шаг 24: ставка сожжена, результат на складе

    return {
        "success": out["success"],
        "target": target,
        "chance": out["chance"],
        "chance_percent": round(out["chance"] * 100, 2),
        "points": out["points"],
        "reward": out["reward"],      # номер или None при неудаче
        "burned": out["burned"],      # display сожжённых номеров
        "burned_count": len(out["burned"]),
    }
