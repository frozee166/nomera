"""API управления блокировками между игроками."""
import asyncio
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from pymongo import ReturnDocument

import issuing as iss
import dm_config as dc
from auth import get_current_user
from db import get_blocks, get_trades, get_users
from services import cosmetics
from services.realtime import publish_trade_update

router = APIRouter(prefix="/api/blocks", tags=["blocks"])


class BlockIn(BaseModel):
    user_id: int


async def _cancel_pending(a: int, b: int, now: datetime, session) -> list[dict]:
    trades = get_trades()
    pending = await trades.find(
        {"status": "pending", "$or": [
            {"from_id": a, "to_id": b}, {"from_id": b, "to_id": a},
        ]},
        {"_id": 1, "from_id": 1, "to_id": 1}, session=session,
    ).to_list(None)
    cancelled = []
    for trade in pending:
        updated = await trades.find_one_and_update(
            {"_id": trade["_id"], "status": "pending"},
            {"$set": {"status": "cancelled", "fail_reason": "Игрок заблокирован",
                      "resolved_at": now}},
            return_document=ReturnDocument.AFTER, session=session,
        )
        if updated is not None:
            cancelled.append(updated)
    return cancelled


@router.get("")
async def list_blocks(tg: dict = Depends(get_current_user)):
    uid = tg["id"]
    docs = await get_blocks().find(
        {"blocker_id": uid}, {"blocked_id": 1, "created_at": 1}
    ).sort("created_at", -1).to_list(dc.BLOCKS_MAX)
    ids = [d["blocked_id"] for d in docs]
    people = {}
    if ids:
        async for user in get_users().find(
            {"telegram_id": {"$in": ids}}, {"telegram_id": 1, "nickname": 1, **cosmetics.LOOK_FIELDS}
        ):
            people[user["telegram_id"]] = user
    return {"items": [
        {"id": user_id, "nickname": people[user_id].get("nickname"),
         **cosmetics.look_fields(people[user_id])}
        for user_id in ids if user_id in people
    ]}


@router.post("")
async def add_block(body: BlockIn, tg: dict = Depends(get_current_user)):
    uid, target_id = tg["id"], body.user_id
    if uid == target_id:
        raise HTTPException(400, "Нельзя заблокировать самого себя.")
    if await get_users().find_one({"telegram_id": target_id}, {"_id": 1}) is None:
        raise HTTPException(404, "Игрок не найден.")

    now = datetime.now(timezone.utc)
    blocks, users = get_blocks(), get_users()

    async def tx(session):
        exists = await blocks.find_one(
            {"blocker_id": uid, "blocked_id": target_id}, {"_id": 1}, session=session)
        if exists is None:
            # Сериализуем параллельные новые блокировки одного аккаунта до проверки лимита.
            await users.update_one({"telegram_id": uid}, {"$inc": {"blocks_lock": 1}}, session=session)
            # Изменение обоих профилей конфликтует с отправкой DM, если запросы идут одновременно.
            await users.update_one({"telegram_id": target_id}, {"$inc": {"blocks_lock": 1}},
                                   session=session)
            if await users.find_one({"telegram_id": uid}, {"_id": 1}, session=session) is None:
                raise HTTPException(404, "Профиль не найден. Сначала пройдите регистрацию.")
            count = await blocks.count_documents({"blocker_id": uid}, session=session)
            if count >= dc.BLOCKS_MAX:
                raise HTTPException(429, f"Достигнут лимит блокировок: {dc.BLOCKS_MAX}.")
            await blocks.insert_one(
                {"blocker_id": uid, "blocked_id": target_id, "created_at": now}, session=session)
        cancelled = await _cancel_pending(uid, target_id, now, session)
        return cancelled

    cancelled = await iss.run_tx(tx)
    await asyncio.gather(*(
        publish_trade_update(str(trade["_id"]), "cancelled",
                             trade["from_id"], trade["to_id"])
        for trade in cancelled
    ), return_exceptions=True)
    return {"ok": True, "user_id": target_id}


@router.delete("/{user_id}")
async def remove_block(user_id: int, tg: dict = Depends(get_current_user)):
    await get_blocks().delete_one({"blocker_id": tg["id"], "blocked_id": user_id})
    return {"ok": True, "user_id": user_id}
