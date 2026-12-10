"""Лайки игроков и номеров (шаг 17).

Коллекция likes: {user_id, kind, target, created_at}; один лайк игрока на цель
(уникальный индекс (user_id, kind, target)). kind="player" — target = Telegram ID строкой,
kind="plate" — target = «страна:ключ». Счётчики лежат на цели: users.likes и plates.likes,
меняются в той же транзакции, что и запись в likes. При нуле поле удаляется: у всех целей
без лайков поля нет, и сортировка «По лайкам» не делит их на «0» и «нет поля».

Лайки номера принадлежат номеру: при смене владельца (рынок, обмен) остаются, при удалении
номера (склад, апгрейдер, мастерская) удаляются в той же транзакции — drop_plate_likes.
Иначе при повторной выдаче того же (страна, ключ) вернулись бы чужие лайки.
Лайки ни на что не влияют: ни на очки, ни на топ.

Шаг 18А: kind="car" — target = uid машины (services/car_items), счётчик garage.likes.
Лайки машины принадлежат машине: остаются при смене владельца, удаляются вместе с машиной
(продажа магазину, изъятие админом) — drop_car_likes в той же транзакции."""
from datetime import datetime

from db import get_garage, get_likes, get_plates, get_users

PLAYER = "player"
PLATE = "plate"
CAR = "car"
KINDS = (PLAYER, PLATE, CAR)


def plate_target(country: str, key: str) -> str:
    return f"{country}:{key}"


async def drop_plate_likes(session, plates: list[dict]) -> int:
    """Удаляет все лайки удаляемых номеров. Вызывать в транзакции удаления номеров
    (без session — ошибка, как у history.record). plates — документы с country и key.
    Счётчик plates.likes уходит вместе с документом номера."""
    if session is None:
        raise RuntimeError("drop_plate_likes вызывается только внутри транзакции")
    targets = [plate_target(p["country"], p["key"]) for p in plates]
    if not targets:
        return 0
    res = await get_likes().delete_many({"kind": PLATE, "target": {"$in": targets}},
                                        session=session)
    return res.deleted_count


async def drop_car_likes(session, uids: list[str]) -> int:
    """Удаляет все лайки удаляемых машин (uid). Только в транзакции удаления машины.
    Счётчик garage.likes уходит вместе с записью гаража."""
    if session is None:
        raise RuntimeError("drop_car_likes вызывается только внутри транзакции")
    targets = [u for u in uids if u]
    if not targets:
        return 0
    res = await get_likes().delete_many({"kind": CAR, "target": {"$in": targets}},
                                        session=session)
    return res.deleted_count


async def liked_set(user_id: int, kind: str, targets: list[str]) -> set[str]:
    """Какие из целей лайкнул игрок (одним запросом на страницу)."""
    if not targets:
        return set()
    out = set()
    async for row in get_likes().find({"user_id": user_id, "kind": kind,
                                       "target": {"$in": targets}}, {"target": 1}):
        out.add(row["target"])
    return out


def _target_coll_filter(kind: str, target: str) -> tuple:
    if kind == PLAYER:
        return get_users(), {"telegram_id": int(target)}
    if kind == CAR:
        return get_garage(), {"uid": target}
    country, _, key = target.partition(":")
    return get_plates(), {"country": country, "key": key}


async def set_like(session, user_id: int, kind: str, target: str, liked: bool,
                   now: datetime) -> tuple[bool, bool]:
    """Ставит или снимает лайк внутри транзакции. Возвращает (изменилось, лайк стоит).
    Проверки цели (существует, не своя, нет блокировки) делает вызывающий до этого."""
    likes = get_likes()
    key = {"user_id": user_id, "kind": kind, "target": target}
    existing = await likes.find_one(key, {"_id": 1}, session=session)
    coll, flt = _target_coll_filter(kind, target)
    if liked and existing is None:
        await likes.insert_one({**key, "created_at": now}, session=session)
        await coll.update_one(flt, {"$inc": {"likes": 1}}, session=session)
        return True, True
    if not liked and existing is not None:
        await likes.delete_one({"_id": existing["_id"]}, session=session)
        await coll.update_one(flt, {"$inc": {"likes": -1}}, session=session)
        # При нуле поле удаляем (см. описание модуля)
        await coll.update_one({**flt, "likes": {"$lte": 0}}, {"$unset": {"likes": ""}},
                              session=session)
        return True, False
    return False, existing is not None


async def count(kind: str, target: str, session=None) -> int:
    coll, flt = _target_coll_filter(kind, target)
    doc = await coll.find_one(flt, {"likes": 1}, session=session)
    return max(0, (doc or {}).get("likes") or 0)
