"""API профиля: GET /api/me, POST /api/register, POST /api/profile."""
import logging
import re
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError

import referral
from auth import get_current_user
from db import get_garage, get_users, log_transaction

log = logging.getLogger("nomer-club.profile")
router = APIRouter(prefix="/api", tags=["profile"])

# Пресеты аватарок. Те же id должны быть в static/app.js (там нарисованы SVG)
AVATAR_IDS = ("car", "gentleman", "helmet", "crown", "plate", "key", "wheel", "trophy")

# Ник: 3-16 символов, латиница, кириллица, цифры и подчёркивание.
# Другие алфавиты не пускаем, чтобы не плодить ники-двойники из похожих букв.
NICK_RE = re.compile(r"^[A-Za-z0-9_А-Яа-яЁё]+$")
NICK_MIN, NICK_MAX = 3, 16

START_LAURELS = 50  # стартовый баланс лавров
START_FREE_SPINS = 10  # стартовый бесплатный запас прокруток (максимум тоже 10)


def level_info(xp: int) -> dict:
    """Уровень по XP. Чтобы перейти с уровня L на L+1, нужно 100 * L XP."""
    level, rest = 1, max(0, int(xp))
    while rest >= 100 * level:
        rest -= 100 * level
        level += 1
    return {"level": level, "xp_into_level": rest, "xp_for_next": 100 * level}


def is_vip_active(doc: dict) -> bool:
    """VIP активен, пока vip_until в будущем. Если vip_until нет (старые профили),
    работает прежнее поле is_vip."""
    until = doc.get("vip_until")
    if until is None:
        return bool(doc.get("is_vip"))
    if until.tzinfo is None:
        until = until.replace(tzinfo=timezone.utc)
    return until > datetime.now(timezone.utc)


class RegisterIn(BaseModel):
    nickname: str
    avatar: str


class ProfileIn(BaseModel):
    # Можно прислать что-то одно или оба поля сразу
    nickname: str | None = None
    avatar: str | None = None


def check_nickname(raw: str) -> str:
    """Проверяет ник и возвращает его без пробелов по краям."""
    nickname = (raw or "").strip()
    if not (NICK_MIN <= len(nickname) <= NICK_MAX):
        raise HTTPException(400, f"Ник должен быть от {NICK_MIN} до {NICK_MAX} символов.")
    if not NICK_RE.match(nickname):
        raise HTTPException(400, "Ник может содержать только буквы, цифры и знак подчёркивания.")
    return nickname


def check_avatar(avatar: str) -> str:
    if avatar not in AVATAR_IDS:
        raise HTTPException(400, "Выберите аватарку из списка.")
    return avatar


def public_profile(doc: dict, flags: dict | None = None) -> dict:
    """Что отдаём клиенту (без _id и служебных полей).
    flags — индикаторы «Бонусов» из indicators.economy_flags (daily_streak,
    can_claim_daily, unclaimed_tasks); без них поля не добавляются."""
    created = doc.get("created_at")
    lvl = level_info(doc["xp"])  # уровень всегда считаем из XP, чтобы он не расходился
    profile = {
        "telegram_id": doc["telegram_id"],
        "username": doc.get("username"),
        "nickname": doc["nickname"],
        "avatar": doc["avatar"],
        "laurels": doc["laurels"],
        "xp": doc["xp"],
        "level": lvl["level"],
        "xp_into_level": lvl["xp_into_level"],
        "xp_for_next": lvl["xp_for_next"],
        "is_vip": is_vip_active(doc),
        "vip_until": doc["vip_until"].isoformat() if doc.get("vip_until") else None,
        "created_at": created.isoformat() if created else None,
        "referrer_id": doc.get("referrer_id"),
        # дуэли: у старых игроков полей нет, отдаём нули
        "duel_wins": doc.get("duel_wins") or 0,
        "duel_losses": doc.get("duel_losses") or 0,
        # уведомления об обменах в Telegram: у старых игроков поля нет, считаем включёнными
        "notify_trades": doc.get("notify_trades", True) is not False,
    }
    if flags:
        profile.update(flags)
    return profile


async def _flags(doc: dict) -> dict:
    """Индикаторы раздела «Бонусы». Ленивый импорт: indicators -> tasks -> profile (иначе цикл).
    Сбой не должен ломать профиль: тогда точка-индикатор просто не горит."""
    try:
        from routes.indicators import economy_flags
        return await economy_flags(doc)
    except Exception:
        log.exception("Не удалось посчитать индикаторы профиля")
        return {"daily_streak": 0, "can_claim_daily": False, "unclaimed_tasks": 0}


async def _with_cars(profile: dict, uid: int) -> dict:
    """Добавляет в профиль cars_count (машин в гараже). Сбой не должен ломать профиль."""
    try:
        profile["cars_count"] = await get_garage().count_documents({"user_id": uid})
    except Exception:
        log.exception("Не удалось посчитать машины для профиля")
        profile["cars_count"] = 0
    return profile


@router.get("/me")
async def get_me(tg: dict = Depends(get_current_user)):
    """Профиль текущего пользователя. Если не зарегистрирован — needs_registration: true."""
    doc = await get_users().find_one({"telegram_id": tg["id"]})
    if doc is None:
        return {
            "needs_registration": True,
            # Пригодится фронтенду, чтобы подсказать ник в форме регистрации
            "telegram": {
                "username": tg.get("username"),
                "first_name": tg.get("first_name"),
            },
        }
    profile = public_profile(doc, await _flags(doc))
    return {"needs_registration": False, "profile": await _with_cars(profile, tg["id"])}


@router.post("/register")
async def register(body: RegisterIn, tg: dict = Depends(get_current_user)):
    """Создаёт профиль: ник + аватарка. Стартовые значения задаются здесь.
    Если человек пришёл по реферальной ссылке, referral.apply_on_register выдаёт награды."""
    nickname = check_nickname(body.nickname)
    avatar = check_avatar(body.avatar)
    users = get_users()

    if await users.find_one({"telegram_id": tg["id"]}, {"_id": 1}):
        raise HTTPException(409, "Вы уже зарегистрированы.")

    doc = {
        "telegram_id": tg["id"],
        "username": tg.get("username"),
        "nickname": nickname,
        "nickname_lower": nickname.casefold(),  # для уникальности без учёта регистра
        "avatar": avatar,
        "laurels": START_LAURELS,
        "xp": 0,
        "level": 1,
        "is_vip": False,
        "created_at": datetime.now(timezone.utc),
        # referrer_id НЕ задаём: referral.apply_on_register ставит его условием $exists: False
        "free_spins": START_FREE_SPINS,
        "free_spins_updated_at": datetime.now(timezone.utc),
        "total_spins": 0,
        "notify_trades": True,  # уведомления об обменах номерами
        "notify_dm": True,  # уведомления о личных сообщениях
    }
    try:
        await users.insert_one(doc)
    except DuplicateKeyError as exc:
        # Уникальные индексы защищают и от гонки двух одновременных запросов
        if "telegram_id" in str(exc):
            raise HTTPException(409, "Вы уже зарегистрированы.")
        raise HTTPException(409, "Этот ник уже занят. Попробуйте другой.")

    await log_transaction(tg["id"], "register", START_LAURELS, 0, {})

    # Рефералка: награды новому (+10) и пригласившему (+20). Исключений не бросает
    doc = await referral.apply_on_register(doc)

    profile = public_profile(doc, await _flags(doc))
    return {"needs_registration": False, "profile": await _with_cars(profile, tg["id"])}


@router.post("/profile")
async def update_profile(body: ProfileIn, tg: dict = Depends(get_current_user)):
    """Смена ника и/или аватарки."""
    changes: dict = {}
    if body.nickname is not None:
        nickname = check_nickname(body.nickname)
        changes["nickname"] = nickname
        changes["nickname_lower"] = nickname.casefold()
    if body.avatar is not None:
        changes["avatar"] = check_avatar(body.avatar)
    if not changes:
        raise HTTPException(400, "Нечего менять: укажите новый ник или аватарку.")

    try:
        doc = await get_users().find_one_and_update(
            {"telegram_id": tg["id"]},
            {"$set": changes},
            return_document=ReturnDocument.AFTER,
        )
    except DuplicateKeyError:
        raise HTTPException(409, "Этот ник уже занят. Попробуйте другой.")

    if doc is None:
        raise HTTPException(404, "Профиль не найден. Сначала пройдите регистрацию.")
    profile = public_profile(doc, await _flags(doc))
    return {"profile": await _with_cars(profile, tg["id"])}
