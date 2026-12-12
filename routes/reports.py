"""Игрокские жалобы и скрытый административный разбор.

Шаг 23: жалоба на сообщение общего чата (kind=chat, message_id): цель — автор сообщения, снимок —
сообщение и соседние в комнате; повтор — та же пара «репортёр + сообщение». Мут по жалобе — с охватом
(chat — users.chat_muted_until, all — users.muted_until)."""
from datetime import datetime, timedelta, timezone
from typing import Literal

from bson import ObjectId
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from pymongo import ReturnDocument

import chat_config as cc
import dm_config as dc
import issuing as iss
from auth import get_current_user
from db import get_chat_messages, get_dm_messages, get_dm_threads, get_reports, get_users
from routes.admin import _log, admin_only
from services import msg_cursor
from services.dm_rules import mute_until, DMError, thread_pair
from services.moderation import clean_text
from timeutil import moscow_day

router = APIRouter(prefix="/api/reports", tags=["reports"])
admin_router = APIRouter(prefix="/api/admin/reports", tags=["admin-reports"])
class ReportIn(BaseModel):
    user_id: int | None = None       # dm и user — обязателен; chat — берётся из сообщения
    kind: Literal["dm", "user", "chat"]
    reason: Literal["spam", "abuse", "scam", "other"]
    comment: str = ""
    message_id: str | None = None    # шаг 23: только у kind=chat


class ResolveIn(BaseModel):
    action: Literal["dismiss", "mute"]
    hours: int | None = None
    scope: Literal["chat", "all"] | None = None   # шаг 23: охват мута; по умолчанию chat у жалоб на чат


async def _chat_snapshot(message_id: str) -> tuple[dict, list]:
    """Сообщение чата и по CHAT_REPORT_CONTEXT соседних до и после в той же комнате (шаг 23).
    Снимок хранится в жалобе и виден только в скрытой админке."""
    if not message_id or not ObjectId.is_valid(message_id):
        raise HTTPException(404, "Сообщение не найдено.")
    messages = get_chat_messages()
    msg = await messages.find_one({"_id": ObjectId(message_id)})
    if msg is None:
        raise HTTPException(404, "Сообщение не найдено.")
    n = cc.CHAT_REPORT_CONTEXT
    room, at, oid = msg["room"], msg["created_at"], msg["_id"]
    older = await messages.find({"room": room, **msg_cursor.before(at, oid)}).sort(
        [("created_at", -1), ("_id", -1)]).limit(n).to_list(n)
    newer = await messages.find({"room": room, **msg_cursor.after(at, oid)}).sort(
        [("created_at", 1), ("_id", 1)]).limit(n).to_list(n)
    rows = [*reversed(older), msg, *newer]
    snapshot = [{"id": str(d["_id"]), "from_id": d["from_id"], "text": d["text"],
                 "created_at": d["created_at"], "deleted": d.get("deleted_at") is not None,
                 "reported": d["_id"] == oid} for d in rows]
    return msg, snapshot


@router.post("")
async def create_report(body: ReportIn, tg: dict = Depends(get_current_user)):
    reporter_id = tg["id"]
    message_oid = None
    if body.kind == "chat":
        msg, snapshot = await _chat_snapshot(body.message_id)
        if msg.get("deleted_at") is not None:   # уже удалено модератором: жалоба не нужна
            return {"ok": True, "ignored": True}
        target_id, message_oid = msg["from_id"], msg["_id"]
    elif body.user_id is None:
        raise HTTPException(400, "Укажите игрока.")
    else:
        target_id = body.user_id
    if reporter_id == target_id:
        raise HTTPException(400, "Нельзя пожаловаться на самого себя.")
    if await get_users().find_one({"telegram_id": target_id}, {"_id": 1}) is None:
        raise HTTPException(404, "Игрок не найден.")
    comment = clean_text(body.comment)
    if len(comment) > dc.REPORT_COMMENT_MAX:
        raise HTTPException(400, f"Комментарий должен быть не длиннее {dc.REPORT_COMMENT_MAX} символов.")

    if body.kind != "chat":
        snapshot = None
    if body.kind == "dm":
        try:
            pair = thread_pair(reporter_id, target_id)
        except DMError as exc:
            raise HTTPException(400, str(exc))
        thread = await get_dm_threads().find_one({"user_lo": pair[0], "user_hi": pair[1]}, {"_id": 1})
        if thread is None:
            raise HTTPException(404, "Диалог для жалобы не найден.")
        docs = await get_dm_messages().find(
            {"thread_id": thread["_id"]}, {"from_id": 1, "text": 1, "created_at": 1}
        ).sort([("created_at", -1), ("_id", -1)]).limit(10).to_list(10)
        snapshot = [{"from_id": d["from_id"], "text": d["text"],
                     "created_at": d["created_at"]} for d in reversed(docs)]

    now = datetime.now(timezone.utc)
    day = moscow_day(now)
    users, reports = get_users(), get_reports()

    async def tx(session):
        # Персональная запись сериализует параллельные повторы и дневной лимит одного репортёра.
        locked = await users.update_one(
            {"telegram_id": reporter_id}, {"$inc": {"reports_lock": 1}}, session=session)
        if locked.matched_count == 0:
            raise HTTPException(404, "Профиль не найден. Сначала пройдите регистрацию.")
        # Повтор: dm/user — тот же игрок за 24 ч; chat — то же сообщение (на разные — можно)
        dup_query = ({"reporter_id": reporter_id, "message_id": message_oid} if message_oid is not None
                     else {"reporter_id": reporter_id, "target_id": target_id, "kind": body.kind,
                           "created_at": {"$gt": now - timedelta(hours=24)}})
        duplicate = await reports.find_one(dup_query, {"_id": 1}, session=session)
        if duplicate:
            return "ignored"
        count = await reports.count_documents({"reporter_id": reporter_id, "day": day}, session=session)
        if count >= dc.REPORTS_PER_DAY:
            raise HTTPException(429, f"Достигнут дневной лимит жалоб: {dc.REPORTS_PER_DAY}.")
        doc = {
            "reporter_id": reporter_id, "target_id": target_id, "kind": body.kind,
            "reason": body.reason, "comment": comment, "snapshot": snapshot,
            "status": "new", "resolution": None, "created_at": now, "resolved_at": None,
            "day": day,
        }
        if message_oid is not None:
            doc["message_id"] = message_oid
        await reports.insert_one(doc, session=session)
        return "created"

    outcome = await iss.run_tx(tx)
    return {"ok": True, "ignored": outcome == "ignored"}


@admin_router.get("")
async def list_reports(status: str = "new", page: int = 1, uid: int = Depends(admin_only)):
    if status not in {"new", "reviewed"}:
        raise HTTPException(400, "Неизвестный статус жалобы.")
    page = max(1, page)
    per_page = dc.REPORT_PAGE_DEFAULT
    reports = get_reports()
    flt = {"status": status}
    total = await reports.count_documents(flt)
    docs = await reports.find(flt).sort([("created_at", -1), ("_id", -1)]).skip(
        (page - 1) * per_page).limit(per_page).to_list(per_page)
    return {"items": [{
        "id": str(d["_id"]), "reporter_id": d["reporter_id"], "target_id": d["target_id"],
        "kind": d["kind"], "reason": d["reason"], "comment": d.get("comment", ""),
        "message_id": str(d["message_id"]) if d.get("message_id") else None,
        "snapshot": d.get("snapshot"), "status": d["status"],
        "resolution": d.get("resolution"), "created_at": d["created_at"].isoformat(),
        "resolved_at": d["resolved_at"].isoformat() if d.get("resolved_at") else None,
    } for d in docs], "page": page, "per_page": per_page, "total": total}


@admin_router.post("/{report_id}/resolve")
async def resolve_report(report_id: str, body: ResolveIn, uid: int = Depends(admin_only)):
    if not ObjectId.is_valid(report_id):
        raise HTTPException(400, "Некорректный номер жалобы.")
    if body.action == "mute":
        try:
            until = mute_until(datetime.now(timezone.utc), body.hours)
        except DMError as exc:
            raise HTTPException(400, str(exc))
    else:
        if body.hours is not None:
            raise HTTPException(400, "Для отклонения жалобы срок мута не указывается.")
        until = None
    reports, users = get_reports(), get_users()
    now = datetime.now(timezone.utc)

    async def tx(session):
        report = await reports.find_one_and_update(
            {"_id": ObjectId(report_id), "status": "new"},
            {"$set": {"status": "reviewed", "resolution": body.action, "resolved_at": now}},
            return_document=ReturnDocument.AFTER, session=session,
        )
        if report is None:
            raise HTTPException(404, "Новая жалоба не найдена.")
        # Шаг 23: охват мута — chat (только чат) или all (чат и личные сообщения)
        scope = body.scope or ("chat" if report["kind"] == "chat" else "all")
        if body.action == "mute":
            field = "chat_muted_until" if scope == "chat" else "muted_until"
            changed = await users.update_one(
                {"telegram_id": report["target_id"]}, {"$set": {field: until}}, session=session)
            if changed.matched_count == 0:
                raise HTTPException(404, "Игрок не найден.")
        await _log(session, uid, "report_resolve", {
            "report_id": report_id, "target_id": report["target_id"],
            "action": body.action, "hours": body.hours if body.action == "mute" else None,
            "scope": scope if body.action == "mute" else None,
        })
        return {"ok": True, "status": "reviewed", "resolution": body.action,
                "muted_until": until.isoformat() if until else None,
                "scope": scope if body.action == "mute" else None}

    return await iss.run_tx(tx)
