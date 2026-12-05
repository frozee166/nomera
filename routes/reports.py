"""Игрокские жалобы и скрытый административный разбор."""
from datetime import datetime, timedelta, timezone
from typing import Literal

from bson import ObjectId
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from pymongo import ReturnDocument

import dm_config as dc
import issuing as iss
from auth import get_current_user
from db import get_dm_messages, get_dm_threads, get_reports, get_users
from routes.admin import _log, admin_only
from services.dm_rules import mute_until, DMError, thread_pair
from services.moderation import clean_text
from timeutil import moscow_day

router = APIRouter(prefix="/api/reports", tags=["reports"])
admin_router = APIRouter(prefix="/api/admin/reports", tags=["admin-reports"])
class ReportIn(BaseModel):
    user_id: int
    kind: Literal["dm", "user"]
    reason: Literal["spam", "abuse", "scam", "other"]
    comment: str = ""


class ResolveIn(BaseModel):
    action: Literal["dismiss", "mute"]
    hours: int | None = None


@router.post("")
async def create_report(body: ReportIn, tg: dict = Depends(get_current_user)):
    reporter_id, target_id = tg["id"], body.user_id
    if reporter_id == target_id:
        raise HTTPException(400, "Нельзя пожаловаться на самого себя.")
    if await get_users().find_one({"telegram_id": target_id}, {"_id": 1}) is None:
        raise HTTPException(404, "Игрок не найден.")
    comment = clean_text(body.comment)
    if len(comment) > dc.REPORT_COMMENT_MAX:
        raise HTTPException(400, f"Комментарий должен быть не длиннее {dc.REPORT_COMMENT_MAX} символов.")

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
        duplicate = await reports.find_one({
            "reporter_id": reporter_id, "target_id": target_id, "kind": body.kind,
            "created_at": {"$gt": now - timedelta(hours=24)},
        }, {"_id": 1}, session=session)
        if duplicate:
            return "ignored"
        count = await reports.count_documents({"reporter_id": reporter_id, "day": day}, session=session)
        if count >= dc.REPORTS_PER_DAY:
            raise HTTPException(429, f"Достигнут дневной лимит жалоб: {dc.REPORTS_PER_DAY}.")
        await reports.insert_one({
            "reporter_id": reporter_id, "target_id": target_id, "kind": body.kind,
            "reason": body.reason, "comment": comment, "snapshot": snapshot,
            "status": "new", "resolution": None, "created_at": now, "resolved_at": None,
            "day": day,
        }, session=session)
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
        if body.action == "mute":
            changed = await users.update_one(
                {"telegram_id": report["target_id"]}, {"$set": {"muted_until": until}}, session=session)
            if changed.matched_count == 0:
                raise HTTPException(404, "Игрок не найден.")
        await _log(session, uid, "report_resolve", {
            "report_id": report_id, "target_id": report["target_id"],
            "action": body.action, "hours": body.hours if body.action == "mute" else None,
        })
        return {"ok": True, "status": "reviewed", "resolution": body.action,
                "muted_until": until.isoformat() if until else None}

    return await iss.run_tx(tx)
