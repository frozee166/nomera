"""Общие проверки блокировок игроков."""

from db import get_blocks


async def is_blocked(user_a: int, user_b: int, session=None) -> bool:
    """True, если один из игроков заблокировал другого (в любую сторону)."""
    pair = {"$or": [
        {"blocker_id": user_a, "blocked_id": user_b},
        {"blocker_id": user_b, "blocked_id": user_a},
    ]}
    return await get_blocks().find_one(pair, {"_id": 1}, session=session) is not None
