"""Ежедневные задания: GET /api/tasks, POST /api/tasks/claim и хук on_spin для spin.py.

Сброс в 00:00 по Москве. День = строка YYYY-MM-DD по МСК.
Документ daily_tasks: {user_id, day, progress: {...}, claimed: {...}}.
  progress.warmup / restock / rare_find / big_spin — счётчики,
  progress.route — список уникальных стран (множество через $addToSet).
  claimed.<id> = True — награда забрана; claimed.all_bonus — бонус за все 5 заданий.
"""
import logging
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError

import rarity as rr
from auth import get_current_user
from db import get_daily_tasks, get_users, log_transaction
from routes.profile import level_info
from services import realtime
from timeutil import moscow_day, seconds_until_reset

log = logging.getLogger("nomer-club.tasks")
router = APIRouter(prefix="/api", tags=["tasks"])

# ---------- Настройки ----------
ALL_BONUS_ID = "all_bonus"
ALL_BONUS_LAURELS = 5
BIG_SPIN_COUNT = 10  # «Десятка»: прокрутка x10
# «Редкая находка»: rare и выше (сравниваем по рангу редкости из rarity.py)
RARE_MIN_RANK = rr.RARITY_RANK["rare"]

TASKS = (
    {"id": "warmup", "title": "Разогреть мотор", "text": "Сделать 20 прокруток",
     "goal": 20, "laurels": 2, "xp": 25},
    {"id": "route", "title": "Маршрут дня", "text": "Выбить номера из 3 разных стран",
     "goal": 3, "laurels": 2, "xp": 25},
    {"id": "restock", "title": "Пополнить склад", "text": "Получить 3 новых номера",
     "goal": 3, "laurels": 2, "xp": 25},
    {"id": "rare_find", "title": "Редкая находка", "text": "Выбить 1 номер редкости rare или выше",
     "goal": 1, "laurels": 3, "xp": 25},
    {"id": "big_spin", "title": "Десятка", "text": "Сделать одну прокрутку x10",
     "goal": 1, "laurels": 2, "xp": 25},
)
TASKS_BY_ID = {t["id"]: t for t in TASKS}


# ---------- Чистые функции (покрыты тестами) ----------
def build_spin_update(country: str, rarities: list[str], include_restock: bool = True) -> dict:
    """Mongo-обновление прогресса за одну прокрутку. Пустой dict — нечего обновлять.
    Только $inc/$addToSet, поэтому параллельные прокрутки не затирают друг друга.
    LEGACY до 11В сохраняет restock на броске; ручной claim переносит этот прогресс на владение."""
    n = len(rarities)
    if n == 0:
        return {}
    inc = {"progress.warmup": n}
    if include_restock:
        inc["progress.restock"] = n  # LEGACY: x10 засчитывает 10 новых номеров на броске
    rare = sum(1 for r in rarities if rr.RARITY_RANK.get(r, -1) >= RARE_MIN_RANK)
    if rare:
        inc["progress.rare_find"] = rare
    if n >= BIG_SPIN_COUNT:
        inc["progress.big_spin"] = 1
    return {"$inc": inc, "$addToSet": {"progress.route": country}}


def progress_value(task_id: str, progress: dict | None) -> int:
    """Текущее значение прогресса. Для «Маршрута дня» это число уникальных стран."""
    progress = progress or {}
    if task_id == "route":
        return len(set(progress.get("route") or []))
    return int(progress.get(task_id) or 0)


def is_task_done(task_id: str, progress: dict | None) -> bool:
    return progress_value(task_id, progress) >= TASKS_BY_ID[task_id]["goal"]


def count_claimable(doc: dict | None) -> int:
    """Сколько заданий выполнено, но награда ещё не забрана (для точки-индикатора)."""
    progress = (doc or {}).get("progress") or {}
    claimed = (doc or {}).get("claimed") or {}
    return sum(1 for t in TASKS if is_task_done(t["id"], progress) and not claimed.get(t["id"]))


def build_tasks_view(doc: dict | None, day: str, now: datetime) -> dict:
    """Ответ GET /api/tasks. doc может быть None (сегодня ещё ничего не делали)."""
    progress = (doc or {}).get("progress") or {}
    claimed = (doc or {}).get("claimed") or {}
    items = []
    for t in TASKS:
        value = progress_value(t["id"], progress)
        done = value >= t["goal"]
        got = bool(claimed.get(t["id"]))
        item = {
            "id": t["id"], "title": t["title"], "text": t["text"],
            "goal": t["goal"],
            "progress": min(value, t["goal"]),  # для полоски прогресса не выше цели
            "done": done, "claimed": got, "can_claim": done and not got,
            "reward": {"laurels": t["laurels"], "xp": t["xp"]},
        }
        if t["id"] == "route":
            item["countries"] = sorted(set(progress.get("route") or []))
        items.append(item)
    all_claimed = all(i["claimed"] for i in items)
    bonus_got = bool(claimed.get(ALL_BONUS_ID))
    return {
        "day": day,
        "tasks": items,
        "all_bonus": {"laurels": ALL_BONUS_LAURELS, "claimed": bonus_got,
                      "can_claim": all_claimed and not bonus_got},
        "reset_in": seconds_until_reset(now),
    }


def _progress_expr(task_id: str) -> dict:
    """Выражение для $expr: текущий прогресс задания на стороне базы."""
    if task_id == "route":
        return {"$size": {"$ifNull": ["$progress.route", []]}}
    return {"$ifNull": [f"$progress.{task_id}", 0]}


# ---------- Хук для spin.py ----------
async def on_spin(user_id: int, country: str, results: list[dict],
                  include_restock: bool = True) -> None:
    """Засчитывает прокрутку в задания. results — выданные номера (у каждого есть "rarity").
    Вызывать после успешного броска; вызывающий код оборачивает вызов в try/except."""
    update = build_spin_update(country, [p["rarity"] for p in results], include_restock)
    if not update:
        return
    now = datetime.now(timezone.utc)
    update["$setOnInsert"] = {"created_at": now}
    flt = {"user_id": user_id, "day": moscow_day(now)}
    col = get_daily_tasks()
    for _ in range(2):
        try:
            await col.update_one(flt, update, upsert=True)
            return
        except DuplicateKeyError:
            # Две прокрутки одновременно создавали документ дня: повторяем уже как обычный update
            continue
    log.warning("Прогресс заданий не записан для пользователя %s", user_id)


async def prepare_plate_claim_day(user_id: int, now: datetime) -> str:
    """Гарантирует документ дня до транзакции claim, чтобы рост restock вошёл в неё атомарно."""
    day = moscow_day(now)
    try:
        await get_daily_tasks().update_one(
            {"user_id": user_id, "day": day},
            {"$setOnInsert": {"created_at": now}},
            upsert=True,
        )
    except DuplicateKeyError:
        # Параллельная прокрутка уже создала дневной документ.
        pass
    return day


async def on_plate_claim(user_id: int, day: str, session=None) -> None:
    """Засчитывает владение одним номером внутри транзакции успешного claim."""
    result = await get_daily_tasks().update_one(
        {"user_id": user_id, "day": day},
        {"$inc": {"progress.restock": 1}},
        session=session,
    )
    if result.matched_count != 1:
        raise RuntimeError("Не найден дневной документ для прогресса получения номера")


# ---------- Выдача награды ----------
async def _grant(user_id: int, laurels: int, xp: int, tx_type: str, meta: dict) -> dict:
    """Атомарно начисляет лавры и XP и пишет в журнал. Возвращает профиль после начисления."""
    users = get_users()
    inc = {"laurels": laurels}
    if xp:
        inc["xp"] = xp
    after = await users.find_one_and_update(
        {"telegram_id": user_id}, {"$inc": inc}, return_document=ReturnDocument.AFTER)
    if after is None:
        raise HTTPException(404, "Профиль не найден. Сначала пройдите регистрацию.")
    try:
        # Уровень в профиле только растёт ($max), как и в spin.py
        await users.update_one(
            {"_id": after["_id"]}, {"$max": {"level": level_info(after["xp"])["level"]}})
    except Exception:
        log.exception("Не удалось обновить уровень")  # не критично: уровень считается из XP
    await log_transaction(user_id, tx_type, laurels, xp, meta)
    return after


async def _unmark(user_id: int, day: str, claim_key: str) -> None:
    """Компенсация: награду выдать не удалось, снимаем отметку «забрано»."""
    try:
        await get_daily_tasks().update_one(
            {"user_id": user_id, "day": day}, {"$unset": {f"claimed.{claim_key}": ""}})
    except Exception:
        log.exception("Не удалось снять отметку награды %s у пользователя %s", claim_key, user_id)


async def _claim_task(user_id: int, day: str, task_id: str) -> dict | None:
    """Ставит claimed.<id> = True одним запросом, только если задание выполнено и не забрано.
    Возвращает профиль после начисления или None, если условие не выполнено."""
    task = TASKS_BY_ID[task_id]
    marked = await get_daily_tasks().find_one_and_update(
        {
            "user_id": user_id, "day": day,
            f"claimed.{task_id}": {"$ne": True},
            "$expr": {"$gte": [_progress_expr(task_id), task["goal"]]},
        },
        {"$set": {f"claimed.{task_id}": True}},
        projection={"_id": 1},
    )
    if marked is None:
        return None
    try:
        return await _grant(user_id, task["laurels"], task["xp"], "task",
                            {"task_id": task_id, "day": day})
    except BaseException:
        await _unmark(user_id, day, task_id)
        raise


async def _claim_all_bonus(user_id: int, day: str) -> dict | None:
    """Бонус за все 5 заданий: выдаётся один раз (условие на claimed.all_bonus в фильтре)."""
    flt: dict = {"user_id": user_id, "day": day, f"claimed.{ALL_BONUS_ID}": {"$ne": True}}
    for t in TASKS:
        flt[f"claimed.{t['id']}"] = True
    marked = await get_daily_tasks().find_one_and_update(
        flt, {"$set": {f"claimed.{ALL_BONUS_ID}": True}}, projection={"_id": 1})
    if marked is None:
        return None
    try:
        return await _grant(user_id, ALL_BONUS_LAURELS, 0, "task",
                            {"task_id": ALL_BONUS_ID, "day": day})
    except BaseException:
        await _unmark(user_id, day, ALL_BONUS_ID)
        raise


# ---------- Маршруты ----------
class ClaimIn(BaseModel):
    task_id: str


@router.get("/tasks")
async def get_tasks(tg: dict = Depends(get_current_user)):
    now = datetime.now(timezone.utc)
    day = moscow_day(now)
    doc = await get_daily_tasks().find_one({"user_id": tg["id"], "day": day})
    return build_tasks_view(doc, day, now)


@router.post("/tasks/claim")
async def claim_task(body: ClaimIn, tg: dict = Depends(get_current_user)):
    """Забрать награду за задание (или за «все 5», task_id = "all_bonus").
    Когда забрано последнее из 5 заданий, бонус за все 5 выдаётся сразу в этом же ответе."""
    task_id = body.task_id
    if task_id != ALL_BONUS_ID and task_id not in TASKS_BY_ID:
        raise HTTPException(400, "Неизвестное задание.")

    uid = tg["id"]
    now = datetime.now(timezone.utc)
    day = moscow_day(now)
    gained_laurels, gained_xp, bonus_laurels = 0, 0, 0

    if task_id == ALL_BONUS_ID:
        after = await _claim_all_bonus(uid, day)
        if after is not None:
            bonus_laurels = ALL_BONUS_LAURELS
    else:
        after = await _claim_task(uid, day, task_id)
        if after is not None:
            gained_laurels = TASKS_BY_ID[task_id]["laurels"]
            gained_xp = TASKS_BY_ID[task_id]["xp"]
            # Если это было последнее задание, сразу выдаём бонус за все 5.
            # Сбой здесь не должен скрыть уже выданную награду: бонус можно забрать отдельно.
            try:
                bonus_after = await _claim_all_bonus(uid, day)
            except Exception:
                log.exception("Не удалось выдать бонус за все задания пользователю %s", uid)
                bonus_after = None
            if bonus_after is not None:
                after, bonus_laurels = bonus_after, ALL_BONUS_LAURELS

    doc = await get_daily_tasks().find_one({"user_id": uid, "day": day})
    if after is None:
        # Выясняем причину отказа, чтобы дать понятное сообщение
        claimed = (doc or {}).get("claimed") or {}
        if claimed.get(task_id):
            raise HTTPException(409, "Награда уже получена.")
        if task_id == ALL_BONUS_ID:
            raise HTTPException(400, "Сначала заберите награды за все 5 заданий.")
        raise HTTPException(400, "Задание ещё не выполнено.")

    # Шаг 24 (после записи): баланс и уровень/задания — на другие устройства игрока
    await realtime.publish_balance(uid, "task", after["laurels"])
    realtime.publish_sync(uid, ("profile",))
    return {
        "task_id": task_id,
        "gained": {"laurels": gained_laurels + bonus_laurels, "xp": gained_xp},
        "all_bonus_laurels": bonus_laurels,  # > 0, если бонус за все 5 выдан прямо сейчас
        "laurels": after["laurels"],
        "xp": after["xp"],
        **level_info(after["xp"]),
        **build_tasks_view(doc, day, now),
    }
