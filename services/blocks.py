"""Общие проверки блокировок игроков."""

from db import get_blocks


async def block_flags(me: int, other: int, session=None) -> tuple[bool, bool]:
    """(blocked_by_them, blocked_by_me): другой игрок заблокировал меня / я его."""
    coll = get_blocks()
    by_them = await coll.find_one({"blocker_id": other, "blocked_id": me}, {"_id": 1},
                                  session=session) is not None
    by_me = await coll.find_one({"blocker_id": me, "blocked_id": other}, {"_id": 1},
                                session=session) is not None
    return by_them, by_me


async def is_blocked(user_a: int, user_b: int, session=None) -> bool:
    """True, если один из игроков заблокировал другого (в любую сторону)."""
    pair = {"$or": [
        {"blocker_id": user_a, "blocked_id": user_b},
        {"blocker_id": user_b, "blocked_id": user_a},
    ]}
    return await get_blocks().find_one(pair, {"_id": 1}, session=session) is not None
