"""API профиля: GET /api/me, POST /api/register, POST /api/profile, POST /api/profile/car."""
import logging
import re
import time
from collections import deque
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError

import referral
import cars_data
import issuing as iss
from auth import get_current_user
from db import get_garage, get_plates, get_user_cosmetics, get_users, log_transaction
from services import cosmetics, realtime, top_car
from services.vip import is_vip_active  # noqa: F401  (реэкспорт для маршрутов)

log = logging.getLogger("nomer-club.profile")
router = APIRouter(prefix="/api", tags=["profile"])

# Аватарки — предметы косметики типа avatar (шаг 20, data/cosmetics.json): 8 прежних пресетов
# бесплатны и с теми же id; SVG нарисованы в static/js/profile.js. Проверка — services/cosmetics.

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


# is_vip_active — общая проверка VIP (services/vip.py, шаг 20); импорт отсюда оставлен для маршрутов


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


def check_avatar(avatar: str, doc: dict | None = None, owned_ids=()) -> str:
    """Аватар из каталога косметики, доступный игроку (doc — профиль; None — регистрация:
    уровень 1, без VIP и покупок). Шаг 20: общий check_equip вместо списка AVATAR_IDS."""
    doc = doc or {}
    try:
        return cosmetics.check_equip("avatar", avatar, owned_ids=owned_ids,
                                     level=level_info(doc.get("xp") or 0)["level"],
                                     vip=is_vip_active(doc))["id"]
    except cosmetics.CosmeticError as e:
        if e.code in (cosmetics.NOT_FOUND, cosmetics.WRONG_TYPE):
            raise HTTPException(400, "Выберите аватарку из списка.")
        raise HTTPException(e.status, e.text)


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
        **cosmetics.look_fields(doc),   # шаг 20: avatar (id) и look (аватар, тема, тег, анимация номера)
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
        me = await get_users().find_one({"telegram_id": tg["id"]}, {"xp": 1, **cosmetics.LOOK_FIELDS})
        if me is None:
            raise HTTPException(404, "Профиль не найден. Сначала пройдите регистрацию.")
        owned = {d["item_id"] async for d in get_user_cosmetics().find({"user_id": tg["id"]}, {"item_id": 1})}
        changes["avatar"] = check_avatar(body.avatar, me, owned)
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
    realtime.publish_sync(tg["id"], ("profile",))   # шаг 24: ник и аватар на других устройствах
    return {"profile": await _with_cars(profile, tg["id"])}


# ---------- Машина в профиле (шаг 13А) ----------
ERR_CAR_NOT_OWNED = "Этой машины нет в вашем гараже."
ERR_NO_PROFILE = "Профиль не найден. Сначала пройдите регистрацию."
PROFILE_CAR_RATE_PER_SECOND = 3   # смена ракурса шлётся клиентом с задержкой; это страховка
_car_hits: dict[int, deque] = {}


def _car_rate_limit(uid: int) -> None:
    now = time.monotonic()
    q = _car_hits.setdefault(uid, deque())
    while q and now - q[0] >= 1.0:
        q.popleft()
    if len(q) >= PROFILE_CAR_RATE_PER_SECOND:
        raise HTTPException(429, "Слишком много запросов. Подождите секунду.")
    q.append(now)


class ProfileCarIn(BaseModel):
    car_id: int | None = None   # null снимает машину с профиля
    view: str | None = None     # front | rear | angle; не указан: прежний у той же машины, иначе front


def public_profile_car(catalog_car: dict | None, plate: dict | None, view: str | None) -> dict:
    """Машина профиля в публичном формате, одинаковом с топом: car, car_plate, profile_car_view."""
    if catalog_car is None:
        return {"car": None, "car_plate": None, "profile_car_view": None}
    return {"car": cars_data.public_car(catalog_car, owned=True),
            "car_plate": iss.public_plate(plate) if plate else None,
            "profile_car_view": top_car.profile_view(catalog_car, view)}


@router.post("/profile/car")
async def set_profile_car(body: ProfileCarIn, tg: dict = Depends(get_current_user)):
    """Выбрать свою машину для профиля и топа (и её ракурс) или снять выбор.
    Владение проверяется в той же транзакции, что и запись: продажа машины пишет тот же
    документ users, поэтому параллельные продажа и выбор не могут оба пройти."""
    uid = tg["id"]
    _car_rate_limit(uid)
    users = get_users()

    if body.car_id is None:
        res = await users.update_one({"telegram_id": uid},
                                     {"$unset": {"profile_car_id": "", "profile_car_view": ""}})
        if res.matched_count == 0:
            raise HTTPException(404, ERR_NO_PROFILE)
        realtime.publish_sync(uid, ("profile", "cars"))   # шаг 24
        return public_profile_car(None, None, None)

    car = cars_data.get_car(body.car_id)
    if car is None:
        raise HTTPException(404, ERR_CAR_NOT_OWNED)
    if body.view is not None and (err := top_car.view_error(car, body.view)):
        raise HTTPException(400, err)

    async def tx(session):
        gdoc = await get_garage().find_one({"user_id": uid, "car_id": car["car_id"]},
                                           {"car_id": 1, "plate_id": 1}, session=session)
        if gdoc is None:
            raise HTTPException(404, ERR_CAR_NOT_OWNED)
        user = await users.find_one({"telegram_id": uid},
                                    {"profile_car_id": 1, "profile_car_view": 1}, session=session)
        if user is None:
            raise HTTPException(404, ERR_NO_PROFILE)
        view = body.view
        if view is None:   # та же машина: ракурс сохраняется; новая: спереди
            same = user.get("profile_car_id") == car["car_id"]
            view = top_car.profile_view(car, user.get("profile_car_view") if same else None)
        await users.update_one({"telegram_id": uid},
                               {"$set": {"profile_car_id": car["car_id"], "profile_car_view": view}},
                               session=session)
        plate = None
        if gdoc.get("plate_id") is not None:
            plate = await get_plates().find_one(
                {"_id": gdoc["plate_id"], "owner_id": uid, "installed_on": car["car_id"]},
                {"display": 1, "country": 1, "key": 1, "rarity": 1, "region": 1}, session=session)
        return view, plate

    view, plate = await iss.run_tx(tx)
    realtime.publish_sync(uid, ("profile", "cars"))   # шаг 24
    return public_profile_car(car, plate, view)
