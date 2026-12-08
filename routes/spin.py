"""API прокруток и склада: GET /api/spin/status, POST /api/spin, GET /api/inventory."""
import asyncio
import logging
import math
import re
import time
import uuid
from collections import deque
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError

import config
import referral
import rarity as rr
import region_rules
from auth import get_current_user
from db import get_listings, get_plate_reservations, get_plates, get_users, log_transaction
from issuing import generate_pending_plate, issue_plate, public_plate, run_tx
from services.antiskip_rules import (make_pending, parse_plate, pending_for_claim,
                                     pending_status, replacement_error, request_mode)
from services.score import recalc_score, safe_recalc_score
from routes import tasks
from routes.profile import level_info

log = logging.getLogger("nomer-club.spin")
router = APIRouter(prefix="/api", tags=["spin"])

# ---------- Настройки ----------
FREE_SPINS_MAX = 10              # максимум бесплатного запаса
FREE_SPIN_REGEN_SECONDS = 6 * 60  # +1 бесплатная прокрутка каждые 6 минут
SPIN_RATE_LIMIT = 5              # не больше 5 запросов /api/spin в секунду на пользователя
ALLOWED_COUNTS = (1, 10)


class SpinIn(BaseModel):
    country: str
    count: int
    manual_claim: bool = False
    confirm_skip: bool = False
    region: str | None = None   # шаг 12А: код региона; None/«случайный» — случайный регион


class AntiskipPreviewIn(BaseModel):
    country: str
    text: str


class AntiskipAddIn(BaseModel):
    kind: str
    rarity: str | None = None
    country: str | None = None
    text: str | None = None


class AntiskipRemoveIn(BaseModel):
    id: str


# ---------- Защита от частых запросов (в памяти процесса) ----------
_hits: dict[int, deque] = {}


def _rate_limit(user_id: int) -> None:
    now = time.monotonic()
    q = _hits.setdefault(user_id, deque())
    while q and now - q[0] >= 1.0:
        q.popleft()
    if len(q) >= SPIN_RATE_LIMIT:
        raise HTTPException(429, "Слишком много запросов. Подождите секунду.")
    q.append(now)
    if len(_hits) > 5000:  # чистим давно неактивных, чтобы словарь не рос бесконечно
        for uid in [u for u, d in _hits.items() if not d or now - d[-1] > 1.0]:
            _hits.pop(uid, None)


# ---------- Бесплатный запас: ленивое восстановление ----------
def compute_regen(free: int, anchor: datetime, now: datetime):
    """Чистая функция. Возвращает (free, anchor) после восстановления.
    anchor — момент, от которого идёт отсчёт следующей прокрутки."""
    if free >= FREE_SPINS_MAX:
        return free, anchor
    gained = int((now - anchor).total_seconds() // FREE_SPIN_REGEN_SECONDS)
    if gained <= 0:
        return free, anchor
    new_free = min(FREE_SPINS_MAX, free + gained)
    if new_free >= FREE_SPINS_MAX:
        return new_free, now
    return new_free, anchor + timedelta(seconds=gained * FREE_SPIN_REGEN_SECONDS)


def _next_free_in(doc: dict, now: datetime) -> int:
    """Секунд до следующей бесплатной прокрутки (0, если запас полный)."""
    if doc["free_spins"] >= FREE_SPINS_MAX:
        return 0
    left = doc["free_spins_updated_at"] + timedelta(seconds=FREE_SPIN_REGEN_SECONDS) - now
    return max(0, math.ceil(left.total_seconds()))


async def _load_user(telegram_id: int) -> dict:
    """Профиль с актуальным бесплатным запасом. Старым пользователям ставит значения по умолчанию."""
    users = get_users()
    now = datetime.now(timezone.utc)
    doc = await users.find_one({"telegram_id": telegram_id})
    if doc is None:
        raise HTTPException(404, "Профиль не найден. Сначала пройдите регистрацию.")

    if "free_spins" not in doc:
        # Условие $exists делает подстановку безопасной при параллельных запросах
        await users.update_one(
            {"telegram_id": telegram_id, "free_spins": {"$exists": False}},
            {"$set": {"free_spins": FREE_SPINS_MAX, "free_spins_updated_at": now, "total_spins": 0}},
        )
        doc = await users.find_one({"telegram_id": telegram_id})

    for _ in range(3):
        free = doc["free_spins"]
        anchor = doc.get("free_spins_updated_at") or now
        new_free, new_anchor = compute_regen(free, anchor, now)
        if (new_free, new_anchor) == (free, anchor):
            return doc
        # Пишем только если никто не успел изменить запас (иначе перечитываем и считаем заново)
        upd = await users.find_one_and_update(
            {"_id": doc["_id"], "free_spins": free, "free_spins_updated_at": anchor},
            {"$set": {"free_spins": new_free, "free_spins_updated_at": new_anchor}},
            return_document=ReturnDocument.AFTER,
        )
        if upd is not None:
            return upd
        doc = await users.find_one({"_id": doc["_id"]})
    return doc


def _xp_fields(xp: int) -> dict:
    return level_info(xp)


async def _refund(user_id, use_free: int, use_laurels: int, count: int, plate_ids: list) -> None:
    """Компенсация: вернуть списанное, откатить XP и счётчик, удалить уже сохранённые номера."""
    try:
        if plate_ids:
            await get_plates().delete_many({"_id": {"$in": plate_ids}})
        await get_users().update_one(
            {"_id": user_id},
            {"$inc": {"free_spins": use_free, "laurels": use_laurels, "xp": -count, "total_spins": -count}},
        )
    except Exception:
        log.exception("Не удалось выполнить компенсацию для пользователя %s", user_id)


def _api_error(code: str, message: str, status: int) -> JSONResponse:
    return JSONResponse({"error": message, "code": code}, status_code=status)


class PendingReservationMissing(RuntimeError):
    pass


async def _spin_manual(body: SpinIn, uid: int, region: str | None = None):
    """Новая ветка 11Б: тратит одну попытку и атомарно заменяет pending без выдачи в plates."""
    users, reservations = get_users(), get_plate_reservations()
    requested_rarity = rr.pick_rarity()

    for _ in range(5):
        doc = await _load_user(uid)
        now = datetime.now(timezone.utc)
        skip_error = replacement_error(doc.get("pending_spin"), now, body.confirm_skip)
        if skip_error:
            if skip_error["code"] == "spin_locked":
                return JSONResponse(
                    {"error": "Подождите перед следующей прокруткой.", **skip_error}, status_code=429)
            return _api_error("skip_confirm_required", "Подтвердите удаление защищённого номера.", 409)

        free, laurels = doc["free_spins"], doc["laurels"]
        if free + laurels < 1:
            raise HTTPException(400, "Не хватает прокруток: нет бесплатных попыток и лавров. Ничего не списано.")
        use_free, use_laurels = (1, 0) if free else (0, 1)

        plate = await generate_pending_plate(body.country, requested_rarity, region)
        pending_id = uuid.uuid4().hex
        spin_at = datetime.now(timezone.utc)
        pending = make_pending(plate, doc.get("antiskip", []), spin_at, pending_id)
        previous = doc.get("pending_spin")
        previous_id = previous.get("id") if previous else None
        flt = {
            "_id": doc["_id"],
            "free_spins": {"$gte": use_free},
            "laurels": {"$gte": use_laurels},
        }
        if previous_id:
            flt["pending_spin.id"] = previous_id
        else:
            flt["pending_spin"] = {"$exists": False}

        async def tx(session):
            after = await users.find_one_and_update(
                flt,
                [
                    {"$set": {"free_spins_updated_at": {
                        "$cond": [{"$gte": ["$free_spins", FREE_SPINS_MAX]}, spin_at,
                                  "$free_spins_updated_at"]}}},
                    {"$set": {
                        "free_spins": {"$subtract": ["$free_spins", use_free]},
                        "laurels": {"$subtract": ["$laurels", use_laurels]},
                        "xp": {"$add": ["$xp", 1]},
                        "total_spins": {"$add": [{"$ifNull": ["$total_spins", 0]}, 1]},
                        "pending_spin": pending,
                    }},
                ],
                return_document=ReturnDocument.AFTER,
                session=session,
            )
            if after is None:
                return None
            if previous_id:
                removed = await reservations.delete_one(
                    {"_id": previous_id, "owner_id": uid, "kind": "pending"}, session=session)
                if removed.deleted_count != 1:
                    raise PendingReservationMissing("Старая резервация pending не найдена")
            await reservations.insert_one({
                "_id": pending_id, "country": plate["country"], "key": plate["key"],
                "owner_id": uid, "kind": "pending",
            }, session=session)
            return after

        try:
            after = await run_tx(tx)
        except DuplicateKeyError:
            # Ключ успели занять параллельная выдача или другой pending; попытка ещё не списана.
            continue
        except PendingReservationMissing:
            log.exception("Нет резервации заменяемого pending для пользователя %s", uid)
            return _api_error("pending_conflict", "Не удалось безопасно заменить сохранённый номер.", 409)
        if after is None:
            continue
        break
    else:
        return _api_error("spin_conflict", "Данные прокрутки изменились. Попробуйте ещё раз.", 409)

    lvl = _xp_fields(after["xp"])
    try:
        await users.update_one({"_id": after["_id"]}, {"$max": {"level": lvl["level"]}})
    except Exception:
        log.exception("Не удалось обновить уровень")
    if use_laurels:
        await log_transaction(uid, "spin", -use_laurels, 0, {"count": 1})
    try:
        await tasks.on_spin(uid, body.country, [plate], include_restock=False)
    except Exception:
        log.exception("Не удалось обновить прогресс ежедневных заданий")
    try:
        await referral.maybe_pay_activity_bonus(after)
    except Exception:
        log.exception("Не удалось проверить реферальный бонус")

    return {
        "pending": pending_status(after.get("pending_spin"), datetime.now(timezone.utc), public_plate),
        "region_applied": plate["region_applied"],
        "spent": {"free": use_free, "laurels": use_laurels},
        "free_spins": after["free_spins"],
        "next_free_in": _next_free_in(after, datetime.now(timezone.utc)),
        "laurels": after["laurels"],
        "xp": after["xp"],
        **lvl,
    }


# ---------- Маршруты ----------
@router.get("/spin/regions")
async def spin_regions(tg: dict = Depends(get_current_user)):
    """Регионы, доступные для выбора перед прокруткой (шаг 12А): {country: [{code, name}]}.
    Страны без регионов (GE) отдают пустой список; клиент скрывает для них строку выбора."""
    return {"countries": {c: region_rules.selectable_regions(c) for c in rr.COUNTRIES}}


@router.get("/spin/status")
async def spin_status(tg: dict = Depends(get_current_user)):
    doc = await _load_user(tg["id"])
    now = datetime.now(timezone.utc)
    return {
        "free_spins": doc["free_spins"],
        "free_spins_max": FREE_SPINS_MAX,
        "next_free_in": _next_free_in(doc, now),
        "regen_seconds": FREE_SPIN_REGEN_SECONDS,
        "laurels": doc["laurels"],
        "pending": pending_status(doc.get("pending_spin"), now, public_plate),
    }


@router.post("/spin")
async def spin(body: SpinIn, tg: dict = Depends(get_current_user)):
    _rate_limit(tg["id"])
    manual = request_mode(body.manual_claim) == "manual"
    if manual and body.count != 1:
        return _api_error("manual_count_must_be_one", "Ручной режим поддерживает только одну прокрутку.", 400)
    if body.country not in rr.COUNTRIES:
        raise HTTPException(400, "Выберите страну из списка: RU, UA, BY, KZ, GE.")
    try:
        region = region_rules.resolve_region_choice(body.country, body.region)
    except ValueError as e:
        return _api_error("invalid_region", str(e), 400)
    if manual:
        return await _spin_manual(body, tg["id"], region)
    # LEGACY до шага 11В: клиенты без manual_claim сохраняют прежний count и автосохранение.
    if body.count not in ALLOWED_COUNTS:
        raise HTTPException(400, "Можно крутить 1 или 10 раз за раз.")
    count = body.count
    users = get_users()
    now = datetime.now(timezone.utc)

    # 1. Атомарное списание: сначала бесплатный запас, потом лавры. Условия в фильтре
    #    не дают уйти в минус при параллельных запросах.
    after = None
    for _ in range(3):
        doc = await _load_user(tg["id"])
        free, laurels = doc["free_spins"], doc["laurels"]
        if free + laurels < count:
            raise HTTPException(
                400,
                f"Не хватает прокруток: нужно {count}, у вас {free} бесплатных и {laurels} лавров. "
                "Ничего не списано.",
            )
        use_free = min(free, count)
        use_laurels = count - use_free
        after = await users.find_one_and_update(
            {"_id": doc["_id"], "free_spins": {"$gte": use_free}, "laurels": {"$gte": use_laurels}},
            [  # конвейер обновления (MongoDB 4.2+): всё считается на стороне базы
                {"$set": {"free_spins_updated_at": {
                    # если запас был полным, отсчёт восстановления начинается с этого момента
                    "$cond": [{"$gte": ["$free_spins", FREE_SPINS_MAX]}, now, "$free_spins_updated_at"]}}},
                {"$set": {
                    "free_spins": {"$subtract": ["$free_spins", use_free]},
                    "laurels": {"$subtract": ["$laurels", use_laurels]},
                    "xp": {"$add": ["$xp", count]},
                    "total_spins": {"$add": [{"$ifNull": ["$total_spins", 0]}, count]},
                }},
            ],
            return_document=ReturnDocument.AFTER,
        )
        if after is not None:
            break
    if after is None:
        raise HTTPException(409, "Баланс изменился во время запроса. Попробуйте ещё раз.")

    # 2. Выдача номеров. Редкость выбирается первой, потом под неё генерируется номер.
    rarities = [rr.pick_rarity() for _ in range(count)]
    try:
        results = await asyncio.gather(
            *(issue_plate(body.country, r, tg["id"], source="spin") for r in rarities),
            return_exceptions=True)
    except BaseException:
        await _refund(after["_id"], use_free, use_laurels, count, [])
        raise
    saved = [r for r in results if isinstance(r, dict)]
    if len(saved) != count:
        for r in results:
            if isinstance(r, BaseException):
                log.error("Ошибка выдачи номера: %r", r)
        await _refund(after["_id"], use_free, use_laurels, count, [p["_id"] for p in saved])
        raise HTTPException(500, "Не удалось выдать номера. Списанное возвращено, попробуйте ещё раз.")

    # 2а. Очки коллекции: пересчёт после выдачи (ошибка пересчёта не ломает прокрутку)
    await safe_recalc_score(tg["id"])

    # 3. Уровень хранится в профиле; $max гарантирует, что он только растёт
    lvl = _xp_fields(after["xp"])
    try:
        await users.update_one({"_id": after["_id"]}, {"$max": {"level": lvl["level"]}})
    except Exception:
        log.exception("Не удалось обновить уровень")  # не критично: уровень считается из XP

    if use_laurels:
        # Платная часть списания попадает в общий журнал только после успешной выдачи номеров.
        await log_transaction(tg["id"], "spin", -use_laurels, 0, {"count": count})

    # 4. Прогресс ежедневных заданий. Ошибка здесь не должна ломать прокрутку
    try:
        await tasks.on_spin(tg["id"], body.country, saved)
    except Exception:
        log.exception("Не удалось обновить прогресс ежедневных заданий")

    # 5. Реферальный бонус пригласившему (друг дошёл до 20 прокруток). Ошибка не ломает прокрутку
    try:
        await referral.maybe_pay_activity_bonus(after)
    except Exception:
        log.exception("Не удалось проверить реферальный бонус")

    return {
        "results": [
            {"display": p["display"], "country": p["country"], "rarity": p["rarity"], "region": p["region"]}
            for p in saved
        ],
        "spent": {"free": use_free, "laurels": use_laurels},
        "free_spins": after["free_spins"],
        "next_free_in": _next_free_in(after, datetime.now(timezone.utc)),
        "laurels": after["laurels"],
        "xp": after["xp"],
        **lvl,
    }


@router.post("/spin/claim")
async def claim_pending_spin(tg: dict = Depends(get_current_user)):
    """Один раз переносит pending в plates; pending, резервация и рейтинг меняются транзакционно."""
    uid = tg["id"]
    _rate_limit(uid)
    users, plates, reservations = get_users(), get_plates(), get_plate_reservations()
    current = await users.find_one({"telegram_id": uid}, {"_id": 1, "pending_spin": 1})
    pending = (current or {}).get("pending_spin")
    if not pending or not pending.get("id"):
        return _api_error("no_pending", "Нет выпавшего номера для сохранения.", 409)
    expected_id = pending["id"]
    claim_day = await tasks.prepare_plate_claim_day(uid, datetime.now(timezone.utc))

    async def tx(session):
        before = await users.find_one_and_update(
            {"_id": current["_id"], "pending_spin.id": expected_id},
            {"$unset": {"pending_spin": ""}},
            return_document=ReturnDocument.BEFORE,
            session=session,
        )
        if before is None:
            return None
        claimed = pending_for_claim(before.get("pending_spin"), expected_id)
        if claimed is None:
            return None
        plate = dict(claimed["plate"])
        plate.update({
            "owner_id": uid,
            "created_at": claimed["spun_at"],
            "source": "spin",
            "listed": False,
        })
        await plates.insert_one(plate, session=session)
        removed = await reservations.delete_one(
            {"_id": expected_id, "owner_id": uid, "kind": "pending"}, session=session)
        if removed.deleted_count != 1:
            raise PendingReservationMissing("Резервация pending не найдена при claim")
        score = await recalc_score(uid, session=session)
        await tasks.on_plate_claim(uid, claim_day, session=session)
        return {"plate": public_plate(plate), "score": score}

    try:
        result = await run_tx(tx)
    except (DuplicateKeyError, PendingReservationMissing):
        log.exception("Не удалось подтвердить pending для пользователя %s", uid)
        return _api_error("pending_conflict", "Номер изменился. Обновите статус и попробуйте ещё раз.", 409)
    if result is None:
        return _api_error("no_pending", "Нет выпавшего номера для сохранения.", 409)
    score = result["score"] or {"score": 0, "plates_count": 0}
    return {"ok": True, "plate": result["plate"],
            "score": score["score"], "plates_count": score["plates_count"]}


@router.get("/antiskip")
async def get_antiskip(tg: dict = Depends(get_current_user)):
    uid = tg["id"]
    _rate_limit(uid)
    doc = await get_users().find_one({"telegram_id": uid}, {"antiskip": 1})
    if doc is None:
        raise HTTPException(404, "Профиль не найден. Сначала пройдите регистрацию.")
    return {
        "items": doc.get("antiskip") or [],
        "max": config.ANTISKIP_MAX_ENTRIES,
        "lock_seconds": config.ANTISKIP_LOCK_SECONDS,
        "selectable_rarities": list(config.ANTISKIP_SELECTABLE_RARITIES),
        "auto_protected_rarities": list(config.AUTO_PROTECTED_RARITIES),
    }


@router.post("/antiskip/preview")
async def preview_antiskip(body: AntiskipPreviewIn, tg: dict = Depends(get_current_user)):
    _rate_limit(tg["id"])
    try:
        parsed = parse_plate(body.country, body.text)
    except ValueError as exc:
        return {"valid": False, "display": None, "key": None, "rarity": None,
                "error": str(exc)}
    return {"valid": True, "display": parsed["display"], "key": parsed["key"],
            "rarity": parsed["rarity"]}


def _antiskip_same(item: dict, kind: str, rarity: str | None,
                   country: str | None, key: str | None) -> bool:
    if item.get("kind") != kind:
        return False
    if kind == "rarity":
        return item.get("rarity") == rarity
    return item.get("country") == country and item.get("key") == key


@router.post("/antiskip")
async def add_antiskip(body: AntiskipAddIn, tg: dict = Depends(get_current_user)):
    uid = tg["id"]
    _rate_limit(uid)
    rarity = country = key = display = None
    if body.kind == "rarity":
        if body.rarity not in config.ANTISKIP_SELECTABLE_RARITIES:
            return _api_error("invalid_rarity", "Можно выбрать только rare или epic.", 400)
        rarity = body.rarity
        entry = {"id": uuid.uuid4().hex, "kind": "rarity", "rarity": rarity}
        duplicate_match = {"kind": "rarity", "rarity": rarity}
    elif body.kind == "plate":
        try:
            parsed = parse_plate(body.country or "", body.text or "")
        except ValueError as exc:
            return _api_error("invalid_plate", str(exc), 400)
        country, key, display, rarity = (parsed[name] for name in ("country", "key", "display", "rarity"))
        entry = {"id": uuid.uuid4().hex, "kind": "plate", "country": country,
                 "key": key, "display": display, "rarity": rarity}
        duplicate_match = {"kind": "plate", "country": country, "key": key}
    else:
        return _api_error("invalid_kind", "kind должен быть rarity или plate.", 400)

    users = get_users()
    updated = await users.find_one_and_update(
        {
            "telegram_id": uid,
            "antiskip": {"$not": {"$elemMatch": duplicate_match}},
            "$expr": {"$lt": [{"$size": {"$ifNull": ["$antiskip", []]}},
                              config.ANTISKIP_MAX_ENTRIES]},
        },
        {"$push": {"antiskip": entry}},
        projection={"antiskip": 1},
        return_document=ReturnDocument.AFTER,
    )
    if updated is not None:
        return {"items": updated.get("antiskip") or [], "max": config.ANTISKIP_MAX_ENTRIES}

    current = await users.find_one({"telegram_id": uid}, {"antiskip": 1})
    if current is None:
        return _api_error("profile_not_found", "Профиль не найден.", 404)
    items = current.get("antiskip") or []
    if any(_antiskip_same(item, body.kind, rarity, country, key) for item in items):
        return _api_error("duplicate_antiskip", "Такая защита уже добавлена.", 409)
    if len(items) >= config.ANTISKIP_MAX_ENTRIES:
        return _api_error("antiskip_full", "Достигнут лимит антискипа.", 409)
    return _api_error("antiskip_conflict", "Список изменился. Обновите его и попробуйте ещё раз.", 409)


@router.post("/antiskip/remove")
async def remove_antiskip(body: AntiskipRemoveIn, tg: dict = Depends(get_current_user)):
    uid = tg["id"]
    _rate_limit(uid)
    if not body.id.strip():
        return _api_error("invalid_id", "Укажите id записи.", 400)
    users = get_users()
    removed = await users.update_one(
        {"telegram_id": uid, "antiskip.id": body.id},
        {"$pull": {"antiskip": {"id": body.id}}},
    )
    if not removed.matched_count:
        return _api_error("antiskip_not_found", "Запись антискипа не найдена.", 404)
    doc = await users.find_one({"telegram_id": uid}, {"antiskip": 1})
    return {"items": (doc or {}).get("antiskip") or [], "max": config.ANTISKIP_MAX_ENTRIES}


@router.get("/inventory")
async def inventory(
    page: int = 1,
    per_page: int = 24,
    rarity: str | None = None,
    country: str | None = None,
    q: str | None = None,
    listed: bool | None = None,
    tg: dict = Depends(get_current_user),
):
    """Склад: сначала самые редкие, внутри редкости — новые выше.
    listed=true — только выставленные на рынок, listed=false — только не выставленные."""
    page = max(1, page)
    per_page = min(100, max(1, per_page))
    flt: dict = {"owner_id": tg["id"]}
    if rarity:
        if rarity not in rr.RARITY_RANK:
            raise HTTPException(400, "Неизвестная редкость.")
        flt["rarity"] = rarity
    if country:
        if country not in rr.COUNTRIES:
            raise HTTPException(400, "Неизвестная страна.")
        flt["country"] = country
    if q:
        norm = rr.normalize_text(q)  # кириллица/латиница в поиске равнозначны
        if norm:
            flt["key"] = {"$regex": re.escape(norm)}
    if listed is True:
        flt["listed"] = True
    elif listed is False:
        flt["listed"] = {"$ne": True}  # у старых документов поля нет: считаем «не выставлен»

    plates = get_plates()
    total = await plates.count_documents(flt)
    cursor = (
        plates.find(flt, {"display": 1, "country": 1, "rarity": 1, "region": 1, "created_at": 1,
                          "listed": 1})
        .sort([("rarity_rank", -1), ("created_at", -1), ("_id", -1)])
        .skip((page - 1) * per_page)
        .limit(per_page)
    )
    docs = await cursor.to_list(per_page)

    # Цена и id объявления для выставленных номеров этой страницы (один запрос на страницу).
    # Среди активных объявлений plate_id уникален (частичный индекс), так что путаницы нет.
    listing_by_plate: dict = {}
    listed_ids = [d["_id"] for d in docs if d.get("listed")]
    if listed_ids:
        async for lst in get_listings().find(
                {"plate_id": {"$in": listed_ids}, "status": "active"}, {"plate_id": 1, "price": 1}):
            listing_by_plate[lst["plate_id"]] = lst

    items = []
    for d in docs:
        lst = listing_by_plate.get(d["_id"])
        items.append({
            "display": d["display"], "country": d["country"], "rarity": d["rarity"],
            "region": d.get("region"), "created_at": d["created_at"].isoformat(),
            "listed": bool(d.get("listed")),
            "price": lst["price"] if lst else None,
            "listing_id": str(lst["_id"]) if lst else None,  # нужен для «Снять с продажи»
        })

    # Счётчики по всему складу (без учёта фильтров), чтобы вкладки показывали числа
    counts = {r: 0 for r in rr.RARITIES}
    async for row in plates.aggregate([{"$match": {"owner_id": tg["id"]}},
                                       {"$group": {"_id": "$rarity", "n": {"$sum": 1}}}]):
        if row["_id"] in counts:
            counts[row["_id"]] = row["n"]
    counts["total"] = sum(counts.values())

    return {
        "items": items, "page": page, "per_page": per_page, "total": total,
        "pages": max(1, math.ceil(total / per_page)), "counts": counts,
    }
