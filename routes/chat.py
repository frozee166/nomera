"""Общий чат (шаг 23): лента комнаты, отправка, прочитанное и модерация админом.

Игрок:
  GET  /api/chat?room=&before=|after=&limit=  — лента от новых к старым, state (можно ли писать),
       read_cursor (последнее прочитанное) и blocked_ids (мои блокировки: клиент скрывает их
       живые сообщения). Без курсора — «открытие»: если непрочитанных больше страницы, отдаются
       самые старые непрочитанные (has_more_after) — клиент ставит над ними «Непрочитанные сообщения»;
  POST /api/chat/send {room, text, client_id}  — client_id против дублей при повторе;
  POST /api/chat/read {room, cursor}           — курсор последнего прочитанного только растёт.
Админ (/api/admin/chat, не-админу 404): настройки (только чтение, пауза), мягкое удаление сообщения,
мут на срок с охватом (chat — только чат, all — чат и личные сообщения), сообщения игрока.

Сообщения игроков, которых я заблокировал, скрываются на сервере (from_id $nin), удалённые
админом — у всех. Живые сообщения — пачками chat_batch по /ws только подписчикам темы chat:<room>
(services/realtime), после commit; запасной путь без /ws — догрузка after."""
import logging
from datetime import datetime, timedelta, timezone
from typing import Literal

from bson import ObjectId
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError

import chat_config as cc
import dm_config as dc
import issuing as iss
from auth import get_current_user
from db import get_admin_settings, get_blocks, get_chat_messages, get_users
from routes.admin import _admin_ids, _log, admin_only
from services import chat_rules as rules, chat_settings, cosmetics, msg_cursor, realtime
from services.dm_rules import DMError, mute_until
from services.moderation import clean_text

log = logging.getLogger("nomer-club.chat")
router = APIRouter(prefix="/api/chat", tags=["chat"])
admin_router = APIRouter(prefix="/api/admin/chat", tags=["admin-chat"])

# Поля users, нужные чату: карточка игрока, правила «кто может писать», темп и прочитанное
USER_FIELDS = {**cosmetics.CARD_FIELDS, "created_at": 1, "muted_until": 1, "chat_muted_until": 1,
               "chat_last_at": 1, "chat_last_text": 1, "chat_seen": 1}
DELETE_REASON_MAX = 200


class ChatHTTPException(HTTPException):
    """Ошибка с машинным кодом: main.py отдаёт {"error", "code", ...extra}."""

    def __init__(self, status_code: int, code: str, detail: str, extra: dict | None = None):
        super().__init__(status_code, detail)
        self.code = code
        self.extra = extra or {}


def _fail(exc: rules.ChatError) -> ChatHTTPException:
    return ChatHTTPException(exc.status, exc.code, str(exc), exc.extra)


def _err(code: str, detail: str) -> ChatHTTPException:
    return ChatHTTPException(rules.CODES[code], code, detail)


class SendIn(BaseModel):
    room: str = cc.CHAT_DEFAULT_ROOM
    text: str
    client_id: str | None = None


class ReadIn(BaseModel):
    room: str = cc.CHAT_DEFAULT_ROOM
    cursor: str


class SettingsIn(BaseModel):
    read_only: bool | None = None
    slow_seconds: int | None = None


class DeleteIn(BaseModel):
    message_id: str
    reason: str = ""


class MuteIn(BaseModel):
    user_id: int
    hours: int                       # 0 — снять мут этого охвата
    scope: Literal["chat", "all"] = "chat"


def _iso(value):
    return value.isoformat() if value else None


def _room(room) -> str:
    try:
        return rules.validate_room(room)
    except rules.ChatError as exc:
        raise _fail(exc)


def _is_admin(uid: int) -> bool:
    return uid in _admin_ids()


def _oid(value: str, what: str = "Сообщение не найдено.") -> ObjectId:
    if not isinstance(value, str) or not ObjectId.is_valid(value):
        raise _err("chat_message_not_found", what)
    return ObjectId(value)


async def _me(uid: int) -> dict:
    me = await get_users().find_one({"telegram_id": uid}, USER_FIELDS)
    if me is None:
        raise _err("profile_not_found", rules.ERR_PROFILE)
    return me


async def blocked_ids(uid: int) -> list[int]:
    """Кого я заблокировал (не больше BLOCKS_MAX): их сообщения в чате мне не показываются."""
    return [d["blocked_id"] async for d in get_blocks().find(
        {"blocker_id": uid}, {"blocked_id": 1}).limit(dc.BLOCKS_MAX)]


async def _people(ids) -> dict:
    ids = list({i for i in ids if i is not None})
    if not ids:
        return {}
    return {u["telegram_id"]: u async for u in get_users().find(
        {"telegram_id": {"$in": ids}}, cosmetics.CARD_FIELDS)}


def public_message(doc: dict, viewer: int | None, people: dict, now: datetime) -> dict:
    """Сообщение для клиента; client_id — только автору (склейка своей отправки)."""
    out = {"id": str(doc["_id"]), "room": doc["room"], "from_id": doc["from_id"], "text": doc["text"],
           "created_at": _iso(doc["created_at"]), "cursor": msg_cursor.encode(doc["created_at"], doc["_id"]),
           "user": cosmetics.player_card(people.get(doc["from_id"]), now, doc["from_id"])}
    if viewer is not None and doc["from_id"] == viewer and doc.get("client_id"):
        out["client_id"] = doc["client_id"]
    return out


def _seen(user: dict, room: str):
    """Последнее прочитанное в комнате: (created_at, _id) или None."""
    s = ((user.get("chat_seen") or {}).get(room)) or {}
    at, oid = s.get("at"), s.get("id")
    return (at, oid) if isinstance(at, datetime) and isinstance(oid, ObjectId) else None


@router.get("")
async def get_feed(room: str = cc.CHAT_DEFAULT_ROOM, before: str | None = None, after: str | None = None,
                   limit: int = cc.CHAT_PAGE_DEFAULT, tg: dict = Depends(get_current_user)):
    uid = tg["id"]
    room = _room(room)
    if before and after:
        raise _err("chat_cursor", "Укажите только один курсор: before или after.")
    try:
        cursor_flt = rules.before_filter(before) if before else rules.after_filter(after) if after else None
    except rules.ChatError as exc:
        raise _fail(exc)
    me = await _me(uid)
    blocked = await blocked_ids(uid)
    now = datetime.now(timezone.utc)
    limit = min(cc.CHAT_PAGE_MAX, max(1, limit))
    base = {"room": room, "deleted_at": None}
    if blocked:
        base["from_id"] = {"$nin": blocked}
    messages = get_chat_messages()
    seen = _seen(me, room)
    newest, oldest = [("created_at", -1), ("_id", -1)], [("created_at", 1), ("_id", 1)]
    unread_more = False

    if before:
        docs = await messages.find({**base, **cursor_flt}).sort(newest).limit(limit).to_list(limit)
    elif after:
        docs = await messages.find({**base, **cursor_flt}).sort(oldest).limit(limit).to_list(limit)
        docs.reverse()
    else:
        docs = None
        if seen is not None:
            # Открытие: чужих непрочитанных больше страницы — начинаем с первого непрочитанного
            unread_flt = {**base, **msg_cursor.after(*seen), "from_id": {"$nin": [*blocked, uid]}}
            if await messages.count_documents(unread_flt, limit=limit + 1) > limit:
                docs = await messages.find({**base, **msg_cursor.after(*seen)}).sort(oldest).limit(
                    limit).to_list(limit)
                docs.reverse()
                unread_more = True
        if docs is None:
            docs = await messages.find(base).sort(newest).limit(limit).to_list(limit)

    people = await _people(d["from_id"] for d in docs)
    items = [public_message(d, uid, people, now) for d in docs]
    settings = await chat_settings.get()
    return {
        "room": room, "items": items,
        "next_before": items[-1]["cursor"] if items and (unread_more or (not after and len(docs) == limit)) else None,
        "has_more_after": unread_more or (bool(after) and len(docs) == limit),
        "read_cursor": msg_cursor.encode(*seen) if seen else None,
        "state": rules.chat_state(me, now, settings, _is_admin(uid)),
        "blocked_ids": blocked,
    }


@router.post("/send")
async def send_message(body: SendIn, tg: dict = Depends(get_current_user)):
    uid = tg["id"]
    room = _room(body.room)
    try:
        text = rules.validate_text(body.text)
        client_id = rules.validate_client_id(body.client_id)
    except rules.ChatError as exc:
        raise _fail(exc)
    messages, users = get_chat_messages(), get_users()
    me = await _me(uid)
    now = datetime.now(timezone.utc)
    if client_id:   # повтор уже принятой отправки: то же сообщение, без второго
        existing = await messages.find_one({"from_id": uid, "client_id": client_id})
        if existing is not None:
            return {"ok": True, "duplicate": True,
                    "message": public_message(existing, uid, {uid: me}, now)}
    settings = await chat_settings.get()
    admin = _is_admin(uid)
    problem = rules.write_problem(me, now, settings, admin) or rules.pace_problem(me, now, settings, text)
    if problem:
        raise _fail(problem)

    oid = ObjectId()   # до транзакции: повтор callback вставит тот же _id (прошлая попытка откатилась)
    doc = {"_id": oid, "room": room, "from_id": uid, "text": text, "created_at": now}
    if client_id:
        doc["client_id"] = client_id

    async def tx(session):
        # Одна запись в профиль — и блокировка документа, и отметка темпа. Правила проверяются по
        # состоянию ДО неё: две параллельные отправки сериализуются, вторая увидит chat_last_at первой.
        before_doc = await users.find_one_and_update(
            {"telegram_id": uid},
            {"$set": {"chat_last_at": now, "chat_last_text": rules.repeat_key(text),
                      f"chat_seen.{room}": {"at": now, "id": oid}}},   # своё сообщение — прочитано
            projection=USER_FIELDS, return_document=ReturnDocument.BEFORE, session=session)
        if before_doc is None:
            raise rules.ChatError(rules.ERR_PROFILE, "profile_not_found")
        p = rules.write_problem(before_doc, now, settings, admin) or rules.pace_problem(
            before_doc, now, settings, text)
        if p:
            raise p   # транзакция откатывается вместе с отметкой темпа
        await messages.insert_one(doc, session=session)

    try:
        await iss.run_tx(tx)
    except rules.ChatError as exc:
        raise _fail(exc)
    except DuplicateKeyError:
        # Параллельный повтор с тем же client_id успел первым: отдаём его сообщение
        existing = await messages.find_one({"from_id": uid, "client_id": client_id}) if client_id else None
        if existing is None:
            raise
        return {"ok": True, "duplicate": True, "message": public_message(existing, uid, {uid: me}, now)}

    # После commit: живое сообщение подписчикам комнаты (без client_id) и ответ автору (с ним)
    realtime.publish_chat_message(room, public_message(doc, None, {uid: me}, now))
    return {"ok": True, "duplicate": False, "message": public_message(doc, uid, {uid: me}, now)}


@router.post("/read")
async def read_feed(body: ReadIn, tg: dict = Depends(get_current_user)):
    """Последнее прочитанное в комнате; курсор только растёт (старый запрос не откатит)."""
    uid = tg["id"]
    room = _room(body.room)
    try:
        at, oid = rules.decode_cursor(body.cursor)
    except rules.ChatError as exc:
        raise _fail(exc)
    if at > datetime.now(timezone.utc) + timedelta(minutes=1):
        raise _err("chat_cursor", "Некорректный курсор сообщений.")
    key = f"chat_seen.{room}"
    users = get_users()
    await users.update_one(
        {"telegram_id": uid, "$or": [
            {key: {"$exists": False}},
            {f"{key}.at": {"$lt": at}},
            {f"{key}.at": at, f"{key}.id": {"$lt": oid}},
        ]},
        {"$set": {key: {"at": at, "id": oid}}})
    me = await users.find_one({"telegram_id": uid}, {"chat_seen": 1})
    if me is None:
        raise _err("profile_not_found", rules.ERR_PROFILE)
    seen = _seen(me, room)
    return {"ok": True, "read_cursor": msg_cursor.encode(*seen) if seen else None}


# ------------------------------------------------------------------ админ
async def _settings_doc() -> dict:
    return rules.normalize_settings(await get_admin_settings().find_one({"_id": chat_settings.DOC_ID}))


@admin_router.get("/settings")
async def admin_get_settings(uid: int = Depends(admin_only)):
    return {"ok": True, **await _settings_doc()}


@admin_router.post("/settings")
async def admin_set_settings(body: SettingsIn, uid: int = Depends(admin_only)):
    """«Только чтение» (кроме админов) и пауза между сообщениями; применяются без деплоя."""
    changes = {}
    if body.read_only is not None:
        changes["read_only"] = body.read_only
    if body.slow_seconds is not None:
        try:
            changes["slow_seconds"] = rules.validate_slow(body.slow_seconds)
        except rules.ChatError as exc:
            raise _fail(exc)
    if not changes:
        raise HTTPException(400, "Нечего менять: укажите read_only или slow_seconds.")
    now = datetime.now(timezone.utc)
    coll = get_admin_settings()

    async def tx(session):
        after = await coll.find_one_and_update(
            {"_id": chat_settings.DOC_ID},
            {"$set": {**changes, "updated_at": now, "updated_by": uid}},
            upsert=True, return_document=ReturnDocument.AFTER, session=session)
        await _log(session, uid, "chat_settings", dict(changes))
        return rules.normalize_settings(after)

    value = await iss.run_tx(tx)
    chat_settings.remember(value)
    await realtime.publish_chat_settings(value)
    return {"ok": True, **value}


@admin_router.post("/delete")
async def admin_delete(body: DeleteIn, uid: int = Depends(admin_only)):
    """Мягкое удаление: сообщение скрывается у всех, запись остаётся для разбора до TTL."""
    oid = _oid(body.message_id)
    reason = clean_text(body.reason)[:DELETE_REASON_MAX]
    now = datetime.now(timezone.utc)
    messages = get_chat_messages()

    async def tx(session):
        doc = await messages.find_one_and_update(
            {"_id": oid, "deleted_at": None},
            {"$set": {"deleted_at": now, "deleted_by": uid, "delete_reason": reason}},
            return_document=ReturnDocument.AFTER, session=session)
        if doc is None:
            if await messages.find_one({"_id": oid}, {"_id": 1}, session=session) is None:
                raise _err("chat_message_not_found", "Сообщение не найдено.")
            return None   # уже удалено: повтор ничего не меняет
        await _log(session, uid, "chat_delete", {
            "message_id": str(oid), "room": doc["room"], "from_id": doc["from_id"], "reason": reason})
        return doc

    doc = await iss.run_tx(tx)
    if doc is not None:
        realtime.publish_chat_deleted(doc["room"], str(oid))
    return {"ok": True, "already": doc is None}


@admin_router.post("/mute")
async def admin_mute(body: MuteIn, uid: int = Depends(admin_only)):
    """Мут на hours часов: scope chat — chat_muted_until, all — muted_until (чат и личные сообщения).
    hours = 0 снимает мут этого охвата."""
    field = "chat_muted_until" if body.scope == "chat" else "muted_until"
    now = datetime.now(timezone.utc)
    if body.hours == 0:
        until, update = None, {"$unset": {field: ""}}
    else:
        try:
            until = mute_until(now, body.hours)
        except DMError as exc:
            raise _err("chat_mute_hours", str(exc))
        update = {"$set": {field: until}}
    users = get_users()

    async def tx(session):
        res = await users.update_one({"telegram_id": body.user_id}, update, session=session)
        if res.matched_count == 0:
            raise HTTPException(404, "Игрок не найден.")
        await _log(session, uid, "chat_mute", {
            "target_id": body.user_id, "scope": body.scope, "hours": body.hours})

    await iss.run_tx(tx)
    return {"ok": True, "user_id": body.user_id, "scope": body.scope, "until": _iso(until)}


@admin_router.get("/user/{user_id}")
async def admin_user_messages(user_id: int, before: str | None = None, uid: int = Depends(admin_only)):
    """Последние сообщения игрока во всех комнатах, включая удалённые (с пометкой), и его муты."""
    flt = {"from_id": user_id}
    if before:
        try:
            flt.update(rules.before_filter(before))
        except rules.ChatError as exc:
            raise _fail(exc)
    user = await get_users().find_one({"telegram_id": user_id}, USER_FIELDS)
    now = datetime.now(timezone.utc)
    docs = await get_chat_messages().find(flt).sort([("created_at", -1), ("_id", -1)]).limit(
        cc.CHAT_ADMIN_PAGE).to_list(cc.CHAT_ADMIN_PAGE)
    people = {user_id: user} if user else {}
    items = [{**public_message(d, None, people, now), "deleted": d.get("deleted_at") is not None,
              "deleted_at": _iso(d.get("deleted_at")), "deleted_by": d.get("deleted_by"),
              "delete_reason": d.get("delete_reason")} for d in docs]
    for it in items:
        it.pop("user", None)   # карточка игрока — одна, ниже
    return {
        "user": cosmetics.player_card(user, now, user_id),
        "muted_until": _iso(user.get("muted_until")) if user else None,
        "chat_muted_until": _iso(user.get("chat_muted_until")) if user else None,
        "items": items,
        "next_before": items[-1]["cursor"] if len(docs) == cc.CHAT_ADMIN_PAGE else None,
    }
