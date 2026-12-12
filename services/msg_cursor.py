"""Курсор ленты сообщений: created_at + _id (шаг 21, общий для личных сообщений и чата с шага 23).

Курсор переживает удаление сообщения (TTL, мягкое удаление): в нём только время и id.
Ошибка разбора — ValueError; вызывающий превращает её в свою ошибку с машинным кодом
(dm_cursor у личных сообщений, chat_cursor у чата)."""
from datetime import datetime, timezone

from bson import ObjectId

from timeutil import _aware


def encode(created_at: datetime, oid) -> str:
    ms = int(_aware(created_at).timestamp() * 1000)
    return f"{ms}_{oid}"


def decode(value) -> tuple[datetime, ObjectId]:
    try:
        ms, _, oid = str(value).partition("_")
        if not ms.isdigit() or not ObjectId.is_valid(oid):
            raise ValueError
        return datetime.fromtimestamp(int(ms) / 1000, tz=timezone.utc), ObjectId(oid)
    except (ValueError, OverflowError, OSError):
        raise ValueError("bad cursor")


def before(at: datetime, oid: ObjectId) -> dict:
    """Сообщения строго старше курсора (порядок created_at ↓, _id ↓)."""
    return {"$or": [{"created_at": {"$lt": at}}, {"created_at": at, "_id": {"$lt": oid}}]}


def after(at: datetime, oid: ObjectId) -> dict:
    """Сообщения строго новее курсора — догрузка после переподключения."""
    return {"$or": [{"created_at": {"$gt": at}}, {"created_at": at, "_id": {"$gt": oid}}]}


def newer(a: tuple[datetime, ObjectId], b: tuple[datetime, ObjectId] | None) -> bool:
    """a новее b (b = None — ничего ещё не было)."""
    if b is None:
        return True
    return (_aware(a[0]), a[1]) > (_aware(b[0]), b[1])
