"""Машины как предметы (шаг 18А).

У каждой записи гаража есть постоянный публичный id `uid` — 10 символов base32 (a–z, 2–7).
Он появляется при покупке в магазине или выдаче админом и остаётся у машины при смене
владельца (шаг 18Б). Продажа магазину и изъятие админом удаляют запись: «жизнь» машины
заканчивается, следующая покупка той же модели даёт новый uid. uid не повторяется, поэтому
история экземпляра — все события с ключом car-item:{uid} (обрезать её, как у номеров, не нужно).

Правило «одна модель на игрока» остаётся: внутри гаража игрока машину по-прежнему однозначно
задаёт car_id (профиль, дуэли, plates.installed_on).

uid генерируется ДО транзакции: при повторе колбэка он не меняется.
Номер, установленный на машину, с машиной никогда не уходит: end_car и transfer_car
снимают его на склад владельца в той же транзакции.

Шаг 18Б, рынок машин: transfer_car — ЕДИНСТВЕННОЕ место, где машина меняет владельца
(та же запись гаража, тот же uid; лайки и история остаются). Закрепление и лот снимаются,
номер остаётся у продавца, машина уходит из профиля и защиты дуэлей продавца.
"""
import logging
import secrets
from datetime import datetime, timezone

from pymongo.errors import DuplicateKeyError

from db import get_car_listings, get_garage, get_plates, get_users
from services import likes

log = logging.getLogger("nomer-club.car_items")

UID_ALPHABET = "abcdefghijklmnopqrstuvwxyz234567"
UID_LEN = 10


def new_uid() -> str:
    """Новый uid машины: 10 случайных символов base32 (50 бит)."""
    return "".join(secrets.choice(UID_ALPHABET) for _ in range(UID_LEN))


def is_uid(value) -> bool:
    return (isinstance(value, str) and len(value) == UID_LEN
            and all(ch in UID_ALPHABET for ch in value))


async def _detach(session, owner_id: int, doc: dict) -> dict | None:
    """Машина doc уходит от владельца owner_id: номер с неё на склад владельца (installed_on
    снимается), машина уходит из профиля и защиты дуэлей. Документ игрока пишется всегда:
    параллельный выбор машины для профиля конфликтует с этой транзакцией и повторится.
    Возвращает освобождённый номер или None."""
    car_id = doc["car_id"]
    released = None
    if doc.get("plate_id") is not None:
        released = await get_plates().find_one_and_update(
            {"_id": doc["plate_id"], "owner_id": owner_id, "installed_on": car_id},
            {"$unset": {"installed_on": ""}},
            projection={"display": 1, "country": 1, "key": 1, "rarity": 1, "region": 1},
            session=session)
        if released is None:   # не должно случаться; продажу не блокируем, но пишем в лог
            log.warning("Номер %s машины %s не найден у игрока %s", doc["plate_id"], car_id, owner_id)
    users = get_users()
    await users.update_one({"telegram_id": owner_id},
                           {"$set": {"garage_touch_at": datetime.now(timezone.utc)}}, session=session)
    await users.update_one({"telegram_id": owner_id, "profile_car_id": car_id},
                           {"$unset": {"profile_car_id": "", "profile_car_view": ""}}, session=session)
    await users.update_one({"telegram_id": owner_id, "duel_car_id": car_id},
                           {"$unset": {"duel_car_id": ""}}, session=session)
    return released


async def end_car(session, owner_id: int, doc: dict) -> dict | None:
    """Конец «жизни» машины (продажа магазину, изъятие админом) — внутри транзакции, после
    удаления записи doc из гаража. Номер с машины возвращается на склад владельца (installed_on
    снимается), машина уходит из профиля и из защиты дуэлей, лайки машины удаляются, активный
    лот рынка (шаг 18Б) закрывается (status=cancelled, close_reason=removed).
    Возвращает освобождённый номер (display, country, key, rarity, region) или None."""
    if session is None:
        raise RuntimeError("end_car вызывается только внутри транзакции")
    released = await _detach(session, owner_id, doc)
    if doc.get("listing_id") is not None:
        await get_car_listings().update_one(
            {"_id": doc["listing_id"], "status": "active"},
            {"$set": {"status": "cancelled", "close_reason": "removed",
                      "closed_at": datetime.now(timezone.utc)}}, session=session)
    if doc.get("uid"):
        await likes.drop_car_likes(session, [doc["uid"]])
    return released


async def transfer_car(session, garage_id, seller_id: int, buyer_id: int, listing_id) -> dict:
    """Смена владельца машины (рынок, шаг 18Б) — внутри транзакции. Та же запись гаража
    (uid, лайки и история остаются). Условие: машина у продавца и выставлена именно этим лотом.
    Номер остаётся на складе продавца (plate_id машины очищается, installed_on снимается),
    закрепление и отметка лота снимаются, машина уходит из профиля и защиты дуэлей продавца.
    Если у покупателя это первая машина, она встаёт в его профиль (как покупка в магазине).
    Возвращает запись гаража ДО передачи; RuntimeError, если условия не выполнены."""
    if session is None:
        raise RuntimeError("transfer_car вызывается только внутри транзакции")
    garage = get_garage()
    buyer_first = await garage.count_documents({"user_id": buyer_id}, limit=1, session=session) == 0
    before = await garage.find_one_and_update(
        {"_id": garage_id, "user_id": seller_id, "listing_id": listing_id},
        {"$set": {"user_id": buyer_id, "plate_id": None},
         "$unset": {"pinned_at": "", "listing_id": ""}},
        session=session)
    if before is None:
        raise RuntimeError(f"Машина {garage_id} лота {listing_id} не найдена у продавца {seller_id}")
    released = await _detach(session, seller_id, before)
    if buyer_first:
        await get_users().update_one(
            {"telegram_id": buyer_id, "profile_car_id": None},   # выбор игрока не перезаписываем
            {"$set": {"profile_car_id": before["car_id"], "profile_car_view": "front"}},
            session=session)
    return {**before, "released_plate": released}


async def fill_missing_uids() -> int:
    """Запуск: выдать uid записям гаража без него (старые записи). Идемпотентно (только записи
    без uid, условие в фильтре), по одной записи; ошибка не роняет запуск — пишем в лог и идём
    дальше. Событий истории не создаём: начало владения у таких машин просто неизвестно."""
    garage = get_garage()
    done = 0
    try:
        ids = [d["_id"] async for d in garage.find({"uid": {"$exists": False}}, {"_id": 1})]
    except Exception:
        log.exception("Не удалось найти машины без uid")
        return 0
    for _id in ids:
        for _attempt in range(3):   # повтор только при совпадении uid (почти невозможно)
            try:
                res = await garage.update_one({"_id": _id, "uid": {"$exists": False}},
                                              {"$set": {"uid": new_uid()}})
                done += res.modified_count
                break
            except DuplicateKeyError:
                continue
            except Exception:
                log.exception("Не удалось выдать uid машине %s", _id)
                break
    if done:
        log.info("Выдан uid %s машинам без него", done)
    return done
