"""API личных сообщений между зарегистрированными игроками.

Шаг 21: ошибки с машинным `code` (services/dm_rules.CODES), client_id против дублей при повторе,
состояние диалога в GET /with, курсор created_at+_id, догрузка after, POST /read, события /ws
dm_message и dm_read после commit, уведомление бота только офлайн-получателю и не чаще раза
в DM_NOTIFY_INTERVAL_SECONDS на получателя."""
import asyncio
import logging
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError

import dm_config as dc
import issuing as iss
from auth import get_current_user
from db import get_dm_messages, get_dm_threads, get_users
from services import blocks, cosmetics, dm_rules as rules, realtime
from services.vip import is_vip_active
from timeutil import moscow_day

log = logging.getLogger("nomer-club.dm")
router = APIRouter(prefix="/api/dm", tags=["dm"])
ERR_BLOCKED = rules.ERR_BLOCKED
ERR_PLAYER = "Игрок не найден."
ERR_PROFILE = "Профиль не найден. Сначала пройдите регистрацию."
_bg_tasks: set = set()


class DMHTTPException(HTTPException):
    """Ошибка с машинным кодом: main.py отдаёт {"error", "code", ...extra}."""

    def __init__(self, status_code: int, code: str, detail: str, extra: dict | None = None):
        super().__init__(status_code, detail)
        self.code = code
        self.extra = extra or {}


def _fail(exc: rules.DMError) -> DMHTTPException:
    return DMHTTPException(exc.status, exc.code, str(exc), exc.extra)


def _err(code: str, detail: str) -> DMHTTPException:
    return DMHTTPException(rules.CODES[code], code, detail)


class SendIn(BaseModel):
    to_id: int
    text: str
    client_id: str | None = None


class HideIn(BaseModel):
    user_id: int


class ReadIn(BaseModel):
    user_id: int


class NotifyIn(BaseModel):
    enabled: bool


def _side(pair: tuple[int, int], uid: int) -> str:
    if uid == pair[0]:
        return "lo"
    if uid == pair[1]:
        return "hi"
    raise _err("dm_thread_not_found", "Диалог не найден.")


def _pair(uid: int, other_id: int) -> tuple[int, int]:
    try:
        return rules.thread_pair(uid, other_id)
    except rules.DMError as exc:
        raise _fail(exc)


async def _profiles(uid: int, other_id: int) -> tuple[dict, dict]:
    users = get_users()
    docs = await users.find(
        {"telegram_id": {"$in": [uid, other_id]}},
        {"telegram_id": 1, "nickname": 1, "xp": 1, **cosmetics.LOOK_FIELDS,
         "muted_until": 1, "notify_dm": 1},
    ).to_list(2)
    people = {u["telegram_id"]: u for u in docs}
    if uid not in people:
        raise _err("profile_not_found", ERR_PROFILE)
    if other_id not in people:
        raise _err("player_not_found", ERR_PLAYER)
    return people[uid], people[other_id]


def _spawn(coro) -> None:
    task = asyncio.create_task(coro)
    _bg_tasks.add(task)
    task.add_done_callback(_bg_tasks.discard)


async def unread_counts(uid: int) -> dict:
    """Непрочитанные игрока по видимым диалогам: для /summary, hello и событий /ws."""
    rows = await get_dm_threads().aggregate([
        {"$match": {"$or": [
            {"user_lo": uid, "hidden_lo": {"$ne": True}, "unread_lo": {"$gt": 0}},
            {"user_hi": uid, "hidden_hi": {"$ne": True}, "unread_hi": {"$gt": 0}},
        ]}},
        {"$project": {"unread": {"$cond": [
            {"$eq": ["$user_lo", uid]}, "$unread_lo", "$unread_hi"]}}},
        {"$group": {"_id": None, "unread_threads": {"$sum": 1}, "unread_messages": {"$sum": "$unread"}}},
    ]).to_list(1)
    counts = rows[0] if rows else {}
    return {"unread_threads": int(counts.get("unread_threads", 0)),
            "unread_messages": int(counts.get("unread_messages", 0))}


def _public_message(doc: dict, uid: int) -> dict:
    out = {"id": str(doc["_id"]), "from_id": doc["from_id"], "text": doc["text"],
           "created_at": _iso(doc["created_at"]), "cursor": rules.encode_cursor(doc["created_at"], doc["_id"])}
    if doc["from_id"] == uid and doc.get("client_id"):
        out["client_id"] = doc["client_id"]   # своё сообщение: клиент склеивает его с отправкой
    return out


def _user_card(user: dict, now: datetime) -> dict:
    is_vip = is_vip_active(user, now)   # шаг 20: общая проверка (services/vip.py) вместо своей копии
    xp = max(0, int(user.get("xp", 0) or 0))
    # Уровень хранится как вычисляемая характеристика; не раскрываем прочие поля профиля.
    from routes.profile import level_info
    return {"id": user["telegram_id"], "nickname": user.get("nickname"),
            **cosmetics.look_fields(user), "level": level_info(xp)["level"], "vip": is_vip}


def _iso(value):
    return value.isoformat() if value else None


async def _send_notification(bot, target: dict, sender_nick: str, now: datetime) -> None:
    """Best-effort уведомление бота без текста сообщения (шаг 21): только если уведомления
    включены (notify_dm), у получателя нет живого /ws и прошло DM_NOTIFY_INTERVAL_SECONDS с прошлого
    уведомления ему (по всем диалогам). Отметка users.dm_notify_at ставится атомарно."""
    target_id = target["telegram_id"]
    try:
        online = realtime.manager.connection_count(target_id) > 0
        if not rules.should_notify(target.get("notify_dm", True) is not False, online, None, now):
            return
        changed = await get_users().find_one_and_update(
            {"telegram_id": target_id, "$or": [
                {"dm_notify_at": {"$exists": False}},
                {"dm_notify_at": {"$lte": now - timedelta(seconds=dc.DM_NOTIFY_INTERVAL_SECONDS)}},
            ]},
            {"$set": {"dm_notify_at": now}}, projection={"_id": 1},
        )
        if changed is None:
            return
        from bot import notify_dm
        await notify_dm(bot, target_id, sender_nick)
    except Exception as exc:
        log.warning("Не удалось отправить уведомление о личном сообщении игроку %s: %s",
                    target_id, exc)


async def _publish_read(uid: int, other_id: int) -> None:
    """dm_read себе: другие устройства игрока снимают отметки и обновляют счётчик."""
    await realtime.publish_dm_read(uid, other_id, await unread_counts(uid))


async def _mark_read(uid: int, side: str, thread: dict | None) -> bool:
    if not thread:
        return False
    res = await get_dm_threads().update_one(
        {"_id": thread["_id"], f"unread_{side}": {"$gt": 0}}, {"$set": {f"unread_{side}": 0}})
    return res.modified_count > 0


@router.get("/threads")
async def list_threads(page: int = 1, tg: dict = Depends(get_current_user)):
    uid = tg["id"]
    page = max(1, page)
    per_page = dc.DM_THREAD_PAGE_DEFAULT
    query = {"$or": [
        {"user_lo": uid, "hidden_lo": {"$ne": True}},
        {"user_hi": uid, "hidden_hi": {"$ne": True}},
    ]}
    total = await get_dm_threads().count_documents(query)
    docs = await get_dm_threads().find(query).sort([("last_at", -1), ("_id", -1)]).skip(
        (page - 1) * per_page).limit(per_page).to_list(per_page)
    visible = [(d, _side((d["user_lo"], d["user_hi"]), uid)) for d in docs]
    ids = {d["user_hi"] if side == "lo" else d["user_lo"] for d, side in visible}
    people = {}
    if ids:
        async for u in get_users().find(
            {"telegram_id": {"$in": list(ids)}},
            {"telegram_id": 1, "nickname": 1, "xp": 1, **cosmetics.LOOK_FIELDS},
        ):
            people[u["telegram_id"]] = u
    now = datetime.now(timezone.utc)
    items = []
    for d, side in visible:
        other_id = d["user_hi"] if side == "lo" else d["user_lo"]
        other = people.get(other_id)
        items.append({
            "user": _user_card(other, now) if other else {"id": other_id, "nickname": None,
                                                           "avatar": None, "look": None, "level": None,
                                                           "vip": False},
            # Шаг 21: последнее сообщение старше срока хранения — превью нет, клиент пишет «Сообщения удалены»
            **({"last_text": None, "expired": True} if rules.preview_expired(d.get("last_at"), now)
               else {"last_text": d.get("last_text", ""), "expired": False}),
            "last_from": d.get("last_from"),
            "last_at": _iso(d.get("last_at")), "unread": int(d.get(f"unread_{side}", 0) or 0),
        })
    return {"items": items, "page": page, "per_page": per_page, "total": total,
            "pages": max(1, (total + per_page - 1) // per_page)}


@router.get("/with/{user_id}")
async def get_dialog(user_id: int, before: str | None = None, after: str | None = None,
                     limit: int = dc.DM_PAGE_DEFAULT, tg: dict = Depends(get_current_user)):
    """Карточка собеседника, состояние диалога (state) и сообщения от новых к старым.
    before — старше курсора (подгрузка вверх), after — новее курсора (догрузка после разрыва /ws);
    курсор — поле cursor сообщения. Непрочитанные обнуляет только запрос без before (первая
    страница или after); подгрузка старых их не трогает. Отдельно — POST /read."""
    uid = tg["id"]
    pair = _pair(uid, user_id)
    if before and after:
        raise _err("dm_cursor", "Укажите только один курсор: before или after.")
    try:
        cursor_flt = rules.before_filter(before) if before else rules.after_filter(after) if after else None
    except rules.DMError as exc:
        raise _fail(exc)
    me, other = await _profiles(uid, user_id)
    side = _side(pair, uid)
    thread = await get_dm_threads().find_one({"user_lo": pair[0], "user_hi": pair[1]})
    limit = min(dc.DM_PAGE_MAX, max(1, limit))
    now = datetime.now(timezone.utc)
    docs = []
    if thread:
        flt = {"thread_id": thread["_id"], **(cursor_flt or {})}
        if after:   # новее курсора: берём ближайшие к нему, отдаём в общем порядке (новые первыми)
            docs = await get_dm_messages().find(flt).sort([("created_at", 1), ("_id", 1)]).limit(
                limit).to_list(limit)
            docs.reverse()
        else:
            docs = await get_dm_messages().find(flt).sort([("created_at", -1), ("_id", -1)]).limit(
                limit).to_list(limit)
    if not before and await _mark_read(uid, side, thread):
        await _publish_read(uid, user_id)
    by_them, by_me = await blocks.block_flags(uid, user_id)
    items = [_public_message(d, uid) for d in docs]
    return {
        "user": _user_card(other, now),
        "state": rules.dialog_state(uid, thread, by_me, by_them, me.get("muted_until"), now),
        "items": items,
        "next_before": items[-1]["cursor"] if not after and len(docs) == limit else None,
        "has_more_after": bool(after) and len(docs) == limit,
    }


@router.post("/read")
async def read_dialog(body: ReadIn, tg: dict = Depends(get_current_user)):
    """Отметить диалог прочитанным (новые сообщения пришли по /ws, пока он открыт)."""
    uid = tg["id"]
    pair = _pair(uid, body.user_id)
    side = _side(pair, uid)
    thread = await get_dm_threads().find_one({"user_lo": pair[0], "user_hi": pair[1]}, {"_id": 1})
    if await _mark_read(uid, side, thread):
        await _publish_read(uid, body.user_id)
    return {"ok": True, **await unread_counts(uid)}


@router.post("/send")
async def send_message(body: SendIn, request: Request, tg: dict = Depends(get_current_user)):
    uid, target_id = tg["id"], body.to_id
    pair = _pair(uid, target_id)
    try:
        text = rules.validate_message(body.text)
        client_id = rules.validate_client_id(body.client_id)
    except rules.DMError as exc:
        raise _fail(exc)
    now = datetime.now(timezone.utc)
    me, target = await _profiles(uid, target_id)
    users, threads, messages = get_users(), get_dm_threads(), get_dm_messages()
    if client_id:   # повтор уже принятой отправки: возвращаем то же сообщение, без второго
        existing = await messages.find_one({"from_id": uid, "client_id": client_id})
        if existing is not None:
            return {"ok": True, "duplicate": True, "message": _public_message(existing, uid)}
    muted = rules.muted_error(me.get("muted_until"), now)
    if muted:
        raise _fail(muted)
    if await blocks.is_blocked(uid, target_id):
        raise _err("dm_blocked", ERR_BLOCKED)

    side = _side(pair, uid)
    other_side = "hi" if side == "lo" else "lo"
    day = moscow_day(now)
    message_doc = {"from_id": uid, "text": text, "created_at": now}
    if client_id:
        message_doc["client_id"] = client_id
    result = {}

    async def tx(session):
        message_doc.pop("_id", None)   # callback может повториться: insert_one ставит _id заново
        # Сериализуем обе стороны с блокировкой/отправками, чтобы повторно проверить отношения
        # внутри транзакции и не принять сообщение, если блокировка была создана параллельно.
        me_in_tx = await users.find_one_and_update(
            {"telegram_id": uid}, {"$inc": {"dm_activity_lock": 1}},
            return_document=ReturnDocument.AFTER, session=session)
        if me_in_tx is None:
            raise _err("profile_not_found", ERR_PROFILE)
        muted_tx = rules.muted_error(me_in_tx.get("muted_until"), now)
        if muted_tx:
            raise muted_tx
        await users.update_one({"telegram_id": target_id}, {"$inc": {"dm_activity_lock": 1}},
                               session=session)
        recent_count = await messages.count_documents(
            {"from_id": uid, "created_at": {"$gt": now - timedelta(minutes=1)}}, session=session)
        rules.check_rate(recent_count)   # DMError -> 429 dm_rate (раньше уходила в 500)
        if await blocks.is_blocked(uid, target_id, session=session):
            raise _err("dm_blocked", ERR_BLOCKED)

        query = {"user_lo": pair[0], "user_hi": pair[1]}
        thread = await threads.find_one(query, session=session)
        if thread is None:
            # Дополнительная дневная квота хранимая на профиле для атомарности между процессами.
            quota = await users.find_one_and_update(
                {"telegram_id": uid, "$or": [
                    {"dm_threads_day": {"$ne": day}},
                    {"dm_threads_today": {"$lt": dc.DM_NEW_THREADS_PER_DAY}},
                    {"dm_threads_today": {"$exists": False}},
                ]},
                [{"$set": {
                    "dm_threads_today": {"$cond": [
                        {"$eq": [{"$ifNull": ["$dm_threads_day", ""]}, day]},
                        {"$add": [{"$ifNull": ["$dm_threads_today", 0]}, 1]}, 1]},
                    "dm_threads_day": day,
                }}],
                return_document=ReturnDocument.AFTER, session=session,
            )
            if quota is None:
                raise _err("dm_new_threads_limit", rules.ERR_NEW_THREADS)
            thread_doc = {
                **query, "last_text": "", "last_from": None, "last_at": now,
                "unread_lo": 0, "unread_hi": 0, "hidden_lo": False, "hidden_hi": False,
                "created_at": now, "unanswered_count": 0, "unanswered_from": None,
            }
            await threads.insert_one(thread_doc, session=session)
            thread = thread_doc
            thread["_id"] = thread_doc.get("_id")

        unanswered = rules.unanswered_of(thread, uid)
        rules.check_unanswered(unanswered)   # DMError -> 429 dm_unanswered

        message_doc["thread_id"] = thread["_id"]
        await messages.insert_one(message_doc, session=session)
        updated = await threads.find_one_and_update(
            {"_id": thread["_id"]},
            {"$set": {
                "last_text": text[:80], "last_from": uid, "last_at": now,
                "unanswered_from": uid, "unanswered_count": unanswered + 1,
                f"hidden_{other_side}": False,
                f"hidden_{side}": False,   # шаг 21: написал в скрытый у себя диалог — он снова виден
            }, "$inc": {f"unread_{other_side}": 1}},
            return_document=ReturnDocument.AFTER, session=session,
        )
        if updated is None:
            raise HTTPException(409, "Не удалось обновить диалог.")
        result.update(thread_id=updated["_id"], count=unanswered + 1)
        return updated

    try:
        await iss.run_tx(tx)
    except rules.DMError as exc:
        raise _fail(exc)
    except DuplicateKeyError:
        # Параллельный повтор с тем же client_id успел первым: отдаём его сообщение
        existing = await messages.find_one({"from_id": uid, "client_id": client_id}) if client_id else None
        if existing is None:
            raise
        return {"ok": True, "duplicate": True, "message": _public_message(existing, uid)}

    # После commit: события /ws обоим и уведомление бота офлайн-получателю
    msg_for_target = _public_message(message_doc, target_id)   # без client_id: он только у отправителя
    msg_for_me = _public_message(message_doc, uid)
    target_counts, my_counts = await asyncio.gather(unread_counts(target_id), unread_counts(uid))
    await realtime.publish_dm_message(target_id, msg_for_target, _user_card(me, now), target_counts)
    await realtime.publish_dm_message(uid, msg_for_me, _user_card(target, now), my_counts)
    bot = getattr(request.app.state, "bot", None)
    if bot is not None:
        _spawn(_send_notification(bot, target, me.get("nickname") or "игрок", now))
    return {"ok": True, "duplicate": False, "message": msg_for_me}


@router.post("/hide")
async def hide_dialog(body: HideIn, tg: dict = Depends(get_current_user)):
    pair = _pair(tg["id"], body.user_id)
    side = _side(pair, tg["id"])
    result = await get_dm_threads().update_one(
        {"user_lo": pair[0], "user_hi": pair[1]}, {"$set": {f"hidden_{side}": True}})
    if result.matched_count == 0:
        raise _err("dm_thread_not_found", "Диалог не найден.")
    return {"ok": True}


@router.get("/summary")
async def dm_summary(tg: dict = Depends(get_current_user)):
    uid = tg["id"]
    user = await get_users().find_one({"telegram_id": uid}, {"notify_dm": 1})
    if user is None:
        raise _err("profile_not_found", ERR_PROFILE)
    return {**await unread_counts(uid), "notify_dm": user.get("notify_dm", True) is not False}


@router.post("/notify")
async def dm_notify(body: NotifyIn, tg: dict = Depends(get_current_user)):
    result = await get_users().update_one({"telegram_id": tg["id"]},
                                          {"$set": {"notify_dm": body.enabled}})
    if result.matched_count == 0:
        raise _err("profile_not_found", ERR_PROFILE)
    return {"ok": True, "notify_dm": body.enabled}
