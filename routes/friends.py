"""GET /api/friends: ссылка-приглашение, список приглашённых и заработок с рефералки."""
import logging

from fastapi import APIRouter, Depends, HTTPException, Request

import referral
from auth import get_current_user
from db import get_users
from services import cosmetics

log = logging.getLogger("nomer-club.friends")
router = APIRouter(prefix="/api", tags=["friends"])

LIST_LIMIT = 200  # сколько приглашённых отдаём в списке (новые первыми)


def friend_view(doc: dict) -> dict:
    """Строка списка друзей. Чистая функция (покрыта тестами).
    brought_bonus — друг принёс бонус: дошёл до 20 прокруток и выплата прошла."""
    return {
        "id": doc.get("telegram_id"),   # шаг 17: профиль друга
        "nickname": doc.get("nickname"),
        **cosmetics.look_fields(doc),   # шаг 20: avatar и look (тег, тема) — services/cosmetics
        "level": int(doc.get("level") or 1),
        "brought_bonus": bool(doc.get("referral_bonus_paid")) and not doc.get("referral_bonus_skipped"),
    }


async def _bot_username(request: Request) -> str:
    """username бота: берём из app.state (сохранён при старте), иначе спрашиваем у Telegram."""
    name = getattr(request.app.state, "bot_username", None)
    if name:
        return name
    try:
        me = await request.app.state.bot.get_me()
        request.app.state.bot_username = me.username
        return me.username
    except Exception:
        log.exception("Не удалось получить username бота")
        raise HTTPException(503, "Ссылка-приглашение временно недоступна. Попробуйте позже.")


@router.get("/friends")
async def friends(request: Request, tg: dict = Depends(get_current_user)):
    uid = tg["id"]
    users = get_users()
    me = await users.find_one(
        {"telegram_id": uid}, {"referral_earned": 1, "referral_paid_count": 1})
    if me is None:
        raise HTTPException(404, "Профиль не найден. Сначала пройдите регистрацию.")

    username = await _bot_username(request)
    total = await users.count_documents({"referrer_id": uid})
    cursor = (
        users.find({"referrer_id": uid},
                   {"telegram_id": 1, "nickname": 1, **cosmetics.LOOK_FIELDS, "level": 1,
                    "referral_bonus_paid": 1, "referral_bonus_skipped": 1})
        .sort("_id", -1)
        .limit(LIST_LIMIT)
    )
    items = [friend_view(d) for d in await cursor.to_list(LIST_LIMIT)]

    return {
        "link": referral.invite_link(username, uid),
        "bot_username": username,
        "friends": items,
        "total": total,
        "paid_count": int(me.get("referral_paid_count") or 0),
        "max_paid": referral.MAX_PAID_REFERRALS,
        "earned_laurels": int(me.get("referral_earned") or 0),
        "rewards": {
            "invited": referral.NEW_USER_BONUS,
            "signup": referral.INVITER_SIGNUP_BONUS,
            "activity": referral.INVITER_ACTIVITY_BONUS,
            "activity_spins": referral.ACTIVITY_SPINS,
        },
    }
