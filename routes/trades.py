"""Обмены номерами между игроками (шаг 8А): только бэкенд.

ГЛАВНЫЙ ПРИНЦИП (как в market.py): смена владельца номеров и лавров выполняется в ОДНОЙ
MongoDB-транзакции. Любая причина провала внутри транзакции (_TradeFail) откатывает ВСЁ,
а статус failed/expired записывается уже после отката отдельным условным обновлением.

Про совпадение ключа номера у получателя: номер в игре существует в единственном экземпляре
(уникальный индекс country+key), поэтому, как и в market.buy_listing, номер НЕ копируется,
а переходит к новому владельцу сменой plates.owner_id. Конфликта ключей быть не может.

Номера на время ожидания НЕ блокируются: при создании они проверяются, при принятии
проверяются заново в транзакции.

Эндпоинты:
  GET  /api/trades/player/{user_id}/plates   свободные номера другого игрока
  POST /api/trades/create
  GET  /api/trades/incoming, /outgoing, /summary
  POST /api/trades/{id}/accept, /decline, /cancel
  POST /api/trades/notify
Для выбора СВОИХ номеров используется уже готовый GET /api/garage/plate-candidates.
"""
import asyncio
import logging
import math
import re
import time
from collections import deque
from datetime import datetime, timezone
from typing import Any

from bson import ObjectId
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError

import issuing as iss
import rarity as rr
import trade_config as tc
from auth import get_current_user
from bot import notify_trade_offer
from db import get_plates, get_trades, get_transactions, get_users, make_transaction_doc
from plate_rules import busy_reason, free_plate_filter
from routes.profile import level_info
from services import blocks, cosmetics
from services import history
from services import trade_rules as tr
from services.score import safe_recalc_score
from services import realtime
from services.realtime import publish_balance, publish_trade_incoming, publish_trade_update
from timeutil import moscow_day

log = logging.getLogger("nomer-club.trades")
router = APIRouter(prefix="/api", tags=["trades"])

ERR_NO_PROFILE = "Профиль не найден. Сначала пройдите регистрацию."
ERR_NOT_FOUND = "Предложение не найдено."
ERR_PLAYER = "Игрок не найден."
ERR_BLOCKED = "Обмен с этим игроком недоступен."

_PLATE_FIELDS = {"display": 1, "country": 1, "key": 1, "rarity": 1, "region": 1}


# ---------- Защита от частых запросов (в памяти процесса) ----------
_hits: dict[int, deque] = {}


def _rate_limit(user_id: int) -> None:
    now = time.monotonic()
    q = _hits.setdefault(user_id, deque())
    while q and now - q[0] >= 1.0:
        q.popleft()
    if len(q) >= tc.TRADE_RATE_LIMIT_PER_SECOND:
        raise HTTPException(429, "Слишком много запросов. Подождите секунду.")
    q.append(now)
    if len(_hits) > 5000:
        for uid in [u for u, d in _hits.items() if not d or now - d[-1] > 1.0]:
            _hits.pop(uid, None)


# ---------- Фоновые задачи (уведомления) ----------
_bg_tasks: set[asyncio.Task] = set()


def _spawn(coro) -> None:
    task = asyncio.create_task(coro)
    _bg_tasks.add(task)
    task.add_done_callback(_bg_tasks.discard)


class _TradeFail(Exception):
    """Обмен не может состояться (номер ушёл, не хватает лавров, срок вышел).
    Бросается внутри транзакции: откатывает всё, статус пишется после отката."""
    def __init__(self, status: str, reason: str):
        super().__init__(reason)
        self.status, self.reason = status, reason


# ---------- Вспомогательное ----------
def _oid(value) -> ObjectId:
    if not isinstance(value, str) or not ObjectId.is_valid(value):
        raise HTTPException(400, "Некорректный номер предложения.")
    return ObjectId(value)


def _iso(dt) -> str | None:
    return dt.isoformat() if dt else None


def _snapshot(doc: dict) -> dict:
    """Описание номера, которое хранится в предложении (переживает сжигание и перепродажу)."""
    return {**iss.public_plate(doc)}


async def _get_user(uid: int, projection: dict | None = None) -> dict:
    doc = await get_users().find_one({"telegram_id": uid}, projection)
    if doc is None:
        raise HTTPException(404, ERR_NO_PROFILE)
    return doc


async def _fetch_free(owner_id: int, pairs: list, session=None) -> list[dict]:
    """Свободные номера владельца из списка пар (страна, ключ)."""
    if not pairs:
        return []
    return await get_plates().find(
        {"owner_id": owner_id, **free_plate_filter(),
         "$or": [{"country": c, "key": k} for c, k in pairs]},
        _PLATE_FIELDS, session=session).to_list(len(pairs))


async def _explain_missing(owner_id: int, pairs: list, found: list[dict], label: str,
                           session=None) -> str:
    """Понятная причина, почему не нашлись все номера (первый проблемный)."""
    have = {(d["country"], d["key"]) for d in found}
    for c, k in pairs:
        if (c, k) in have:
            continue
        cur = await get_plates().find_one({"country": c, "key": k}, {"display": 1, "owner_id": 1,
                                          "listed": 1, "installed_on": 1}, session=session)
        name = cur["display"] if cur else f"{c}:{k}"
        if cur is None:
            why = "такого номера уже нет"
        elif cur["owner_id"] != owner_id:
            why = "он сменил владельца"
        elif busy_reason(cur) == "listed":
            why = "он выставлен на рынок"
        else:
            why = "он стоит на машине"
        return f"{label} {name} недоступен: {why}."
    return f"{label}: часть номеров недоступна."


async def _expire_stale(field: str, uid: int, now: datetime) -> None:
    """Ленивое истечение: просроченные pending игрока становятся expired."""
    trades = get_trades()
    stale = await trades.find(
        {field: uid, "status": tc.STATUS_PENDING, "expires_at": {"$lte": now}},
        {"_id": 1, "from_id": 1, "to_id": 1},
    ).to_list(None)
    expired = []
    for item in stale:
        updated = await trades.find_one_and_update(
            {"_id": item["_id"], field: uid, "status": tc.STATUS_PENDING,
             "expires_at": {"$lte": now}},
            {"$set": {"status": "expired", "resolved_at": now}},
            return_document=ReturnDocument.AFTER,
        )
        if updated is not None:
            expired.append(updated)
    if expired:
        await asyncio.gather(*(
            publish_trade_update(str(item["_id"]), "expired",
                                 item["from_id"], item["to_id"])
            for item in expired
        ), return_exceptions=True)


def _status_error(status: str) -> HTTPException:
    return HTTPException(409, f"Предложение уже обработано (статус: {tr.STATUS_RU.get(status, status)}).")


async def _present(docs: list[dict], viewer_id: int, direction: str, now: datetime) -> list[dict]:
    """Предложения для клиента: данные номеров, ник, аватарка и уровень второй стороны."""
    other_field = "from_id" if direction == "incoming" else "to_id"
    ids = list({d[other_field] for d in docs})
    people = {}
    if ids:
        async for u in get_users().find({"telegram_id": {"$in": ids}},
                                        {"telegram_id": 1, "nickname": 1, "xp": 1, **cosmetics.LOOK_FIELDS}):
            people[u["telegram_id"]] = u
    out = []
    for d in docs:
        status = tr.effective_status(d["status"], d["expires_at"], now)
        p = people.get(d[other_field])
        out.append({
            "id": str(d["_id"]),
            "direction": direction,
            "status": status,
            "fail_reason": d.get("fail_reason"),
            "give": d.get("give_plates", []),     # номера отправителя
            "want": d.get("want_plates", []),     # номера получателя
            "give_laurels": d["give_laurels"],
            "want_laurels": d["want_laurels"],
            "other": {
                "id": d[other_field],
                "nickname": p["nickname"] if p else None,
                **cosmetics.look_fields(p),
                "level": level_info(p.get("xp", 0))["level"] if p else None,
            },
            "created_at": _iso(d["created_at"]),
            "expires_at": _iso(d["expires_at"]),
            "resolved_at": _iso(d.get("resolved_at")),
            "expires_in": (max(0, int((tr._aware(d["expires_at"]) - now).total_seconds()))
                           if status == tc.STATUS_PENDING else None),
        })
    return out


class CreateIn(BaseModel):
    to_id: int
    give: list[str] = []
    want: list[str] = []
    give_laurels: Any = 0     # проверяем сами (tr.parse_laurels): понятный текст ошибки
    want_laurels: Any = 0


class NotifyIn(BaseModel):
    enabled: bool


# ---------- Конфигурация ----------
@router.get("/trades/config")
async def trades_config(tg: dict = Depends(get_current_user)):
    """Публичные для Mini App лимиты обменов. Числа читаются только из trade_config."""
    return {
        "max_items_per_side": tc.TRADE_MAX_PLATES,
        "max_laurels": tc.TRADE_MAX_LAURELS,
        "ttl_hours": tc.TRADE_TTL_HOURS,
        "max_active_out": tc.TRADE_MAX_ACTIVE_OUT,
        "daily_limit": tc.TRADE_DAILY_LIMIT,
    }


# ---------- Чужой склад ----------
@router.get("/trades/player/{user_id}/plates")
async def player_plates(
    user_id: int,
    q: str | None = None,
    rarity: str | None = None,
    page: int = 1,
    per_page: int = tc.TRADE_PLATES_PER_PAGE_DEFAULT,
    tg: dict = Depends(get_current_user),
):
    """Свободные номера другого игрока (не на рынке и не на машине) для выбора в предложении."""
    uid = tg["id"]
    _rate_limit(uid)
    if user_id == uid:
        raise HTTPException(400, "Это ваш склад: свои номера выбирайте через /api/garage/plate-candidates.")
    owner = await get_users().find_one({"telegram_id": user_id},
                                       {"nickname": 1, "xp": 1, **cosmetics.LOOK_FIELDS})
    if owner is None:
        raise HTTPException(404, ERR_PLAYER)
    if await blocks.is_blocked(uid, user_id):
        raise HTTPException(403, ERR_BLOCKED)
    if rarity is not None and rarity not in rr.RARITY_RANK:
        raise HTTPException(400, "Неизвестная редкость.")
    page = max(1, page)
    per_page = min(tc.TRADE_PLATES_PER_PAGE_MAX, max(1, per_page))

    flt: dict = {"owner_id": user_id, **free_plate_filter()}
    if rarity:
        flt["rarity"] = rarity
    if q:
        norm = rr.normalize_text(q[:32])
        if norm:
            flt["key"] = {"$regex": re.escape(norm)}
    plates = get_plates()
    total = await plates.count_documents(flt)
    docs = await (plates.find(flt, {**_PLATE_FIELDS, "created_at": 1})
                  .sort([("rarity_rank", -1), ("created_at", -1), ("_id", -1)])
                  .skip((page - 1) * per_page).limit(per_page).to_list(per_page))
    return {
        "player": {"id": user_id, "nickname": owner["nickname"], **cosmetics.look_fields(owner),
                   "level": level_info(owner.get("xp", 0))["level"]},
        "items": [{**iss.public_plate(d), "created_at": d["created_at"].isoformat()} for d in docs],
        "page": page, "per_page": per_page, "total": total,
        "pages": max(1, math.ceil(total / per_page)),
    }


# ---------- Создание ----------
@router.post("/trades/create")
async def trade_create(body: CreateIn, request: Request, tg: dict = Depends(get_current_user)):
    uid = tg["id"]
    _rate_limit(uid)
    try:
        offer = tr.validate_offer(uid, body.to_id, body.give, body.want,
                                  body.give_laurels, body.want_laurels, iss.parse_public_plate_id)
    except tr.TradeError as e:
        raise HTTPException(400, str(e))

    me = await _get_user(uid, {"laurels": 1, "nickname": 1, "xp": 1, **cosmetics.LOOK_FIELDS})
    target = await get_users().find_one({"telegram_id": body.to_id}, {"nickname": 1, "notify_trades": 1})
    if target is None:
        raise HTTPException(404, ERR_PLAYER)
    if await blocks.is_blocked(uid, body.to_id):
        raise HTTPException(403, ERR_BLOCKED)
    if offer.give_laurels > me["laurels"]:
        raise HTTPException(400, f"Не хватает лавров: вы предлагаете {offer.give_laurels}, "
                                 f"а у вас {me['laurels']}.")

    now = datetime.now(timezone.utc)
    trades = get_trades()
    await _expire_stale("from_id", uid, now)    # просроченные не считаются активными и не мешают дублям
    active = await trades.count_documents({"from_id": uid, "status": tc.STATUS_PENDING})
    today = moscow_day(now)
    created_today = await trades.count_documents({"from_id": uid, "day": today})
    try:
        tr.check_limits(active, created_today)
    except tr.TradeError as e:
        raise HTTPException(429, str(e))

    give_docs = await _fetch_free(uid, offer.give)
    if len(give_docs) != len(offer.give):
        raise HTTPException(400, await _explain_missing(uid, offer.give, give_docs, "Ваш номер"))
    want_docs = await _fetch_free(body.to_id, offer.want)
    if len(want_docs) != len(offer.want):
        raise HTTPException(400, await _explain_missing(
            body.to_id, offer.want, want_docs, "Номер игрока"))
    by_key = lambda docs: sorted(docs, key=lambda d: (d["country"], d["key"]))  # noqa: E731

    doc = {
        "from_id": uid, "to_id": body.to_id,
        "give": [tr.plate_pid(p) for p in offer.give],
        "want": [tr.plate_pid(p) for p in offer.want],
        # описания номеров на момент предложения: история читается без обращения к plates
        "give_plates": [_snapshot(d) for d in by_key(give_docs)],
        "want_plates": [_snapshot(d) for d in by_key(want_docs)],
        "give_laurels": offer.give_laurels, "want_laurels": offer.want_laurels,
        "status": tc.STATUS_PENDING, "fail_reason": None,
        "offer_key": tr.offer_key(uid, body.to_id, offer),   # уникален среди pending (индекс в db.py)
        "day": today,
        "created_at": now, "expires_at": tr.calc_expires_at(now), "resolved_at": None,
    }
    async def insert_offer(session):
        # Синхронизация по профилям не даёт создать обмен параллельно транзакционной блокировке.
        await get_users().update_one({"telegram_id": uid}, {"$inc": {"blocks_lock": 1}},
                                     session=session)
        await get_users().update_one({"telegram_id": body.to_id}, {"$inc": {"blocks_lock": 1}},
                                     session=session)
        if await blocks.is_blocked(uid, body.to_id, session=session):
            raise HTTPException(403, ERR_BLOCKED)
        result = await trades.insert_one(doc, session=session)
        return result.inserted_id

    try:
        inserted_id = await iss.run_tx(insert_offer)
    except DuplicateKeyError:
        raise HTTPException(409, "Такое предложение этому игроку уже отправлено и ещё действует.")
    doc["_id"] = inserted_id

    try:
        incoming_total = await trades.count_documents({
            "to_id": body.to_id, "status": tc.STATUS_PENDING, "expires_at": {"$gt": now},
        })
        await publish_trade_incoming(
            body.to_id, str(inserted_id),
            {"id": uid, "nickname": me["nickname"], **cosmetics.look_fields(me),
             "level": level_info(me.get("xp", 0))["level"]},
            incoming_total,
        )
    except Exception:
        log.exception("Не удалось опубликовать новое предложение обмена %s", inserted_id)
    realtime.publish_sync(uid, ("trades",))   # шаг 24: исходящие на других устройствах

    # Уведомление: best effort, сбой не ломает создание предложения
    bot = getattr(request.app.state, "bot", None)
    if bot is not None and target.get("notify_trades", True) is not False:
        _spawn(notify_trade_offer(
            bot, body.to_id, me["nickname"],
            [p["display"] for p in doc["give_plates"]], [p["display"] for p in doc["want_plates"]],
            offer.give_laurels, offer.want_laurels))
    return {"ok": True, "trade": (await _present([doc], uid, "outgoing", now))[0]}


# ---------- Списки ----------
async def _list(uid: int, direction: str, status: str | None, page: int, per_page: int) -> dict:
    field = "to_id" if direction == "incoming" else "from_id"
    if status in (None, "", "all"):
        status = None
    elif status not in tc.STATUSES:
        raise HTTPException(400, "Неизвестный статус.")
    page = max(1, page)
    per_page = min(tc.TRADE_PER_PAGE_MAX, max(1, per_page))
    now = datetime.now(timezone.utc)
    await _expire_stale(field, uid, now)

    flt: dict = {field: uid}
    if status:
        flt["status"] = status
    trades = get_trades()
    total = await trades.count_documents(flt)
    docs = await (trades.find(flt).sort([("created_at", -1), ("_id", -1)])
                  .skip((page - 1) * per_page).limit(per_page).to_list(per_page))
    return {"items": await _present(docs, uid, direction, now),
            "page": page, "per_page": per_page, "total": total,
            "pages": max(1, math.ceil(total / per_page))}


@router.get("/trades/incoming")
async def trades_incoming(status: str | None = None, page: int = 1,
                          per_page: int = tc.TRADE_PER_PAGE_DEFAULT,
                          tg: dict = Depends(get_current_user)):
    _rate_limit(tg["id"])
    return await _list(tg["id"], "incoming", status, page, per_page)


@router.get("/trades/outgoing")
async def trades_outgoing(status: str | None = None, page: int = 1,
                          per_page: int = tc.TRADE_PER_PAGE_DEFAULT,
                          tg: dict = Depends(get_current_user)):
    _rate_limit(tg["id"])
    return await _list(tg["id"], "outgoing", status, page, per_page)


@router.get("/trades/summary")
async def trades_summary(tg: dict = Depends(get_current_user)):
    """Для значка на кнопке: сколько входящих предложений ждут ответа."""
    uid = tg["id"]
    _rate_limit(uid)
    return await trades_summary_data(uid)


async def trades_summary_data(uid: int) -> dict:
    """Shared summary DTO for /api/trades/summary and the authenticated WS hello."""
    user = await _get_user(uid, {"notify_trades": 1})
    now = datetime.now(timezone.utc)
    await _expire_stale("to_id", uid, now)
    n = await get_trades().count_documents({"to_id": uid, "status": tc.STATUS_PENDING})
    return {"incoming_pending": n, "notify_trades": user.get("notify_trades", True) is not False}


# ---------- Принять ----------
@router.post("/trades/{trade_id}/accept")
async def trade_accept(trade_id: str, tg: dict = Depends(get_current_user)):
    uid = tg["id"]
    _rate_limit(uid)
    tid = _oid(trade_id)
    trades, plates, users = get_trades(), get_plates(), get_users()

    pre = await trades.find_one({"_id": tid, "to_id": uid}, {"from_id": 1})
    if pre is None:   # чужое предложение неотличимо от несуществующего
        raise HTTPException(404, ERR_NOT_FOUND)
    if await blocks.is_blocked(uid, pre["from_id"]):
        raise HTTPException(403, ERR_BLOCKED)

    now = datetime.now(timezone.utc)

    async def tx(session):
        # 1. «Замок»: pending -> accepted. Второй параллельный accept упрётся в конфликт записи,
        #    перезапустится и увидит уже не pending. Если дальше что-то не так, откатится и это.
        t = await trades.find_one_and_update(
            {"_id": tid, "to_id": uid, "status": tc.STATUS_PENDING},
            {"$set": {"status": "accepted", "resolved_at": now}},
            return_document=ReturnDocument.AFTER, session=session)
        if t is None:
            cur = await trades.find_one({"_id": tid}, {"to_id": 1, "status": 1}, session=session)
            if cur is None or cur["to_id"] != uid:
                raise HTTPException(404, ERR_NOT_FOUND)
            raise _status_error(cur["status"])
        if await blocks.is_blocked(uid, t["from_id"], session=session):
            raise HTTPException(403, ERR_BLOCKED)
        if tr.is_expired(t["expires_at"], now):
            raise _TradeFail("expired", "Срок предложения истёк.")

        from_id = t["from_id"]
        give_pairs = [iss.parse_public_plate_id(p) for p in t["give"]]
        want_pairs = [iss.parse_public_plate_id(p) for p in t["want"]]

        # 2. Номера обеих сторон всё ещё свои и свободные
        give_docs = await _fetch_free(from_id, give_pairs, session)
        if len(give_docs) != len(give_pairs):
            raise _TradeFail("failed", await _explain_missing(
                from_id, give_pairs, give_docs, "Номер отправителя", session))
        want_docs = await _fetch_free(uid, want_pairs, session)
        if len(want_docs) != len(want_pairs):
            raise _TradeFail("failed", await _explain_missing(
                uid, want_pairs, want_docs, "Ваш номер", session))
        if await users.find_one({"telegram_id": from_id}, {"_id": 1}, session=session) is None:
            raise _TradeFail("failed", "Отправитель больше не найден.")

        # 3. Лавры: условное списание (laurels >= суммы), затем начисление другой стороне
        gl, wl = t["give_laurels"], t["want_laurels"]
        if gl:
            r = await users.update_one({"telegram_id": from_id, "laurels": {"$gte": gl}},
                                       {"$inc": {"laurels": -gl}}, session=session)
            if r.matched_count != 1:
                raise _TradeFail("failed", f"У отправителя не хватает лавров (нужно {gl}).")
            await users.update_one({"telegram_id": uid}, {"$inc": {"laurels": gl}}, session=session)
        if wl:
            r = await users.update_one({"telegram_id": uid, "laurels": {"$gte": wl}},
                                       {"$inc": {"laurels": -wl}}, session=session)
            if r.matched_count != 1:
                raise _TradeFail("failed", f"Вам не хватает лавров (нужно {wl}).")
            await users.update_one({"telegram_id": from_id}, {"$inc": {"laurels": wl}}, session=session)

        # 4. Передаём номера: владелец меняется (как в market.buy_listing). Условия в фильтре
        #    страхуют от гонки с рынком и установкой на машину
        for docs, old, new in ((give_docs, from_id, uid), (want_docs, uid, from_id)):
            if not docs:
                continue
            r = await plates.update_many(
                {"_id": {"$in": [d["_id"] for d in docs]}, "owner_id": old, **free_plate_filter()},
                {"$set": {"owner_id": new, "source": tc.PLATE_SOURCE},
                 "$unset": {"pinned_at": ""}},   # закрепление на складе (шаг 16) не переходит
                session=session)
            if r.modified_count != len(docs):
                raise _TradeFail("failed", "Номера изменились во время обмена.")

        # 5. Журнал: по одной записи trade_laurels на игрока с ненулевым итогом
        meta = {"trade_id": str(tid), "give_laurels": gl, "want_laurels": wl,
                "from_id": from_id, "to_id": uid}
        logs = [make_transaction_doc(p, tc.TX_TYPE_LAURELS, d, 0, meta)
                for p, d in ((from_id, wl - gl), (uid, gl - wl)) if d]
        if logs:
            await get_transactions().insert_many(logs, session=session)

        # 6. Журнал событий (шаг 13Б): одно событие на обмен со всеми номерами обеих сторон
        pk = lambda d: (d["country"], d["key"])  # noqa: E731
        give_objs = [history.plate_obj(d) for d in sorted(give_docs, key=pk)]
        want_objs = [history.plate_obj(d) for d in sorted(want_docs, key=pk)]
        await history.record(
            session, history.PLATE_TRADE, give_objs + want_objs,
            from_id=from_id, to_id=uid,
            trade={"trade_id": tid, "give": give_objs, "want": want_objs,
                   "give_laurels": gl, "want_laurels": wl},
            ref_coll="trades", ref_id=tid, created_at=now)
        return {"from_id": from_id, "trade": t}

    try:
        out = await iss.run_tx(tx)
    except _TradeFail as f:
        # Транзакция откатилась: ничего не изменилось. Фиксируем исход условным обновлением
        updated = await trades.update_one(
            {"_id": tid, "status": tc.STATUS_PENDING},
            {"$set": {"status": f.status, "fail_reason": f.reason, "resolved_at": now}})
        if updated.modified_count:
            await publish_trade_update(str(tid), f.status, pre["from_id"], uid)
        if f.status == "expired":
            raise HTTPException(409, f.reason)
        raise HTTPException(409, f"Обмен не состоялся: {f.reason} Ничего не изменилось.")

    t = out["trade"]
    if t["want_laurels"] != t["give_laurels"]:
        await asyncio.gather(
            publish_balance(out["from_id"], tc.TX_TYPE_LAURELS),
            publish_balance(uid, tc.TX_TYPE_LAURELS),
        )
    await publish_trade_update(str(tid), "accepted", out["from_id"], uid)
    # Шаг 24: номера перешли — склад обоих (у автора действие сделал не он: own=False)
    realtime.publish_sync(uid, ("plates",))
    realtime.publish_sync(out["from_id"], ("plates",), own=False)
    # Очки коллекции обоих (после коммита)
    await asyncio.gather(safe_recalc_score(uid), safe_recalc_score(out["from_id"]))
    me = await users.find_one({"telegram_id": uid}, {"laurels": 1})
    return {"ok": True, "status": "accepted", "gave": t["want_plates"], "got": t["give_plates"],
            "laurels": me["laurels"] if me else None}


# ---------- Отклонить / отозвать ----------
async def _close(trade_id: str, uid: int, owner_field: str, new_status: str) -> dict:
    """Единственное условное обновление: срабатывает только для pending и непросроченного."""
    tid = _oid(trade_id)
    trades = get_trades()
    now = datetime.now(timezone.utc)
    t = await trades.find_one_and_update(
        {"_id": tid, owner_field: uid, "status": tc.STATUS_PENDING, "expires_at": {"$gt": now}},
        {"$set": {"status": new_status, "resolved_at": now}},
        return_document=ReturnDocument.AFTER)
    if t is not None:
        await publish_trade_update(str(tid), new_status, t["from_id"], t["to_id"])
        return t
    cur = await trades.find_one({"_id": tid}, {owner_field: 1, "status": 1})
    if cur is None or cur[owner_field] != uid:
        raise HTTPException(404, ERR_NOT_FOUND)
    if cur["status"] == tc.STATUS_PENDING:      # pending, но срок вышел
        expired = await trades.find_one_and_update(
            {"_id": tid, "status": tc.STATUS_PENDING, "expires_at": {"$lte": now}},
            {"$set": {"status": "expired", "resolved_at": now}},
            return_document=ReturnDocument.AFTER,
        )
        if expired is not None:
            await publish_trade_update(str(tid), "expired", expired["from_id"], expired["to_id"])
        raise HTTPException(409, "Срок предложения истёк.")
    raise _status_error(cur["status"])


@router.post("/trades/{trade_id}/decline")
async def trade_decline(trade_id: str, tg: dict = Depends(get_current_user)):
    _rate_limit(tg["id"])
    await _close(trade_id, tg["id"], "to_id", "declined")
    return {"ok": True, "status": "declined"}


@router.post("/trades/{trade_id}/cancel")
async def trade_cancel(trade_id: str, tg: dict = Depends(get_current_user)):
    _rate_limit(tg["id"])
    await _close(trade_id, tg["id"], "from_id", "cancelled")
    return {"ok": True, "status": "cancelled"}


# ---------- Уведомления ----------
@router.post("/trades/notify")
async def trade_notify(body: NotifyIn, tg: dict = Depends(get_current_user)):
    _rate_limit(tg["id"])
    res = await get_users().update_one({"telegram_id": tg["id"]},
                                       {"$set": {"notify_trades": body.enabled}})
    if res.matched_count != 1:
        raise HTTPException(404, ERR_NO_PROFILE)
    return {"ok": True, "notify_trades": body.enabled}
