"""Рефералка: разбор ссылки, награды при регистрации, бонус за активность друга.

Модуль не зависит от profile.py (чтобы не было циклических импортов): bot.py, profile.py
и spin.py просто вызывают функции отсюда.

Поля в users:
  у приглашённого: referrer_id, referral_bonus_paid (бонус за 20 прокруток обработан),
                   referral_bonus_skipped (обработан, но не выплачен из-за лимита);
  у пригласившего: referral_paid_count (сколько оплаченных рефералов),
                   referral_earned (всего лавров с рефералки).
Коллекция pending_refs: {telegram_id, referrer_id, created_at}.
"""
import logging
import re
from datetime import datetime, timezone

from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError

from db import get_pending_refs, get_users, log_transaction

log = logging.getLogger("nomer-club.referral")

# ---------- Настройки ----------
NEW_USER_BONUS = 10         # новому игроку при регистрации по ссылке
INVITER_SIGNUP_BONUS = 20   # пригласившему при регистрации друга
INVITER_ACTIVITY_BONUS = 30  # пригласившему, когда друг сделал 20 прокруток
ACTIVITY_SPINS = 20         # порог активности друга (total_spins)
MAX_PAID_REFERRALS = 100    # максимум оплаченных рефералов на одного пригласившего

_REF_RE = re.compile(r"^ref_([0-9]{1,15})$")


# ---------- Чистые функции (покрыты тестами) ----------
def parse_ref_arg(arg: str | None) -> int | None:
    """Разбор параметра /start: 'ref_12345' -> 12345. Всё остальное -> None."""
    if not arg:
        return None
    m = _REF_RE.match(arg.strip())
    if not m:
        return None
    value = int(m.group(1))
    return value if value > 0 else None


def invite_link(bot_username: str, user_id: int) -> str:
    """Ссылка-приглашение для кнопки «Пригласить»."""
    return f"https://t.me/{bot_username}?start=ref_{user_id}"


def bonus_decision(total_spins: int | None, has_referrer: bool, already_paid: bool,
                   referrer_paid_count: int = 0) -> str:
    """Что делать с бонусом за активность друга:
      "done" — реферера нет или бонус уже обработан (повторно не платим);
      "wait" — друг сделал меньше 20 прокруток;
      "cap"  — у пригласившего уже 100 оплаченных рефералов;
      "pay"  — пора платить."""
    if not has_referrer or already_paid:
        return "done"
    if (total_spins or 0) < ACTIVITY_SPINS:
        return "wait"
    if referrer_paid_count >= MAX_PAID_REFERRALS:
        return "cap"
    return "pay"


def _under_cap_filter(telegram_id: int) -> dict:
    """Фильтр «лимит не исчерпан». $not+$gte, чтобы подходили и пользователи без поля."""
    return {"telegram_id": telegram_id,
            "referral_paid_count": {"$not": {"$gte": MAX_PAID_REFERRALS}}}


# ---------- Бот: сохранить приглашение ----------
async def save_pending_ref(telegram_id: int, referrer_id: int) -> bool:
    """Запоминает, кто пригласил, пока человек не прошёл регистрацию.
    Не сохраняет, если уже зарегистрирован, пригласил сам себя или реферера нет.
    Первое приглашение не перезаписывается."""
    if referrer_id == telegram_id:
        return False
    users = get_users()
    if await users.count_documents({"telegram_id": telegram_id}, limit=1):
        return False  # уже играет: приглашать поздно
    if not await users.count_documents({"telegram_id": referrer_id}, limit=1):
        return False  # пригласивший не зарегистрирован
    try:
        await get_pending_refs().update_one(
            {"telegram_id": telegram_id},
            {"$setOnInsert": {"referrer_id": referrer_id, "created_at": datetime.now(timezone.utc)}},
            upsert=True,
        )
    except DuplicateKeyError:
        pass  # параллельный /start уже создал запись
    return True


# ---------- Регистрация: награды ----------
async def apply_on_register(user_doc: dict) -> dict:
    """Вызывать в /api/register сразу после создания профиля.
    Если есть pending_refs: подставляет referrer_id, выдаёт +10 новому и +20 пригласившему.
    Возвращает актуальный документ нового пользователя. Исключений не бросает."""
    uid = user_doc["telegram_id"]
    users = get_users()
    try:
        # Забираем запись одним атомарным действием: второй раз она не достанется никому
        pending = await get_pending_refs().find_one_and_delete({"telegram_id": uid})
        if pending is None:
            return user_doc
        rid = pending["referrer_id"]
        if rid == uid or not await users.count_documents({"telegram_id": rid}, limit=1):
            return user_doc

        # Условие $exists: referrer_id ставится только один раз
        updated = await users.find_one_and_update(
            {"_id": user_doc["_id"], "referrer_id": {"$exists": False}},
            {"$set": {"referrer_id": rid}, "$inc": {"laurels": NEW_USER_BONUS}},
            return_document=ReturnDocument.AFTER,
        )
        if updated is None:
            return user_doc
        await log_transaction(uid, "referral", NEW_USER_BONUS, 0,
                              {"kind": "invited", "referrer_id": rid})
    except Exception:
        log.exception("Ошибка рефералки при регистрации пользователя %s", uid)
        return user_doc

    try:
        # Пригласившему платим, пока у него не набралось 100 оплаченных рефералов
        paid = await users.find_one_and_update(
            _under_cap_filter(rid),
            {"$inc": {"laurels": INVITER_SIGNUP_BONUS, "referral_earned": INVITER_SIGNUP_BONUS}},
            projection={"_id": 1},
        )
        if paid is not None:
            await log_transaction(rid, "referral", INVITER_SIGNUP_BONUS, 0,
                                  {"kind": "signup", "friend_id": uid})
            # Шаг 24: пригласивший узнаёт сразу — баланс и тост «Бонус за друга» (без ника друга)
            await _publish_bonus(rid, INVITER_SIGNUP_BONUS)
    except Exception:
        log.exception("Не удалось начислить пригласившему %s за друга %s", rid, uid)
    return updated


# ---------- Прокрутки: бонус за активность друга ----------
async def maybe_pay_activity_bonus(friend_doc: dict) -> bool:
    """Вызывать в POST /api/spin после успешной прокрутки (friend_doc — профиль после списания).
    Когда total_spins >= 20, пригласившему +30 лавров ровно один раз. True, если выплачено."""
    rid = friend_doc.get("referrer_id")
    decision = bonus_decision(friend_doc.get("total_spins"), rid is not None,
                              bool(friend_doc.get("referral_bonus_paid")))
    if decision != "pay":
        return False  # частый случай: в базу ходить не нужно

    users = get_users()
    # Шаг 1: атомарно «занимаем» выплату. Из параллельных запросов пройдёт только один
    claimed = await users.find_one_and_update(
        {"_id": friend_doc["_id"], "referrer_id": rid, "referral_bonus_paid": {"$ne": True}},
        {"$set": {"referral_bonus_paid": True}},
        projection={"_id": 1},
    )
    if claimed is None:
        return False

    # Шаг 2: платим пригласившему с условием по лимиту
    try:
        paid = await users.find_one_and_update(
            _under_cap_filter(rid),
            {"$inc": {"laurels": INVITER_ACTIVITY_BONUS, "referral_earned": INVITER_ACTIVITY_BONUS,
                      "referral_paid_count": 1}},
            projection={"_id": 1},
        )
    except BaseException:
        # Не выплатили из-за сбоя: снимаем отметку, чтобы попробовать при следующей прокрутке
        try:
            await users.update_one({"_id": friend_doc["_id"]}, {"$unset": {"referral_bonus_paid": ""}})
        except Exception:
            log.exception("Не удалось снять отметку бонуса у пользователя %s", friend_doc.get("telegram_id"))
        raise

    if paid is None:
        # Лимит исчерпан (или пригласивший удалён): повторно не проверяем
        await users.update_one({"_id": friend_doc["_id"]}, {"$set": {"referral_bonus_skipped": True}})
        return False

    await log_transaction(rid, "referral", INVITER_ACTIVITY_BONUS, 0,
                          {"kind": "friend_activity", "friend_id": friend_doc["telegram_id"]})
    await _publish_bonus(rid, INVITER_ACTIVITY_BONUS)   # шаг 24
    return True


async def _publish_bonus(rid: int, amount: int) -> None:
    """/ws пригласившему (шаг 24): balance с reason=referral_bonus и gained; ник друга не уходит."""
    from services.realtime import publish_balance   # лениво: referral импортирует bot.py
    await publish_balance(rid, "referral_bonus", gained=amount)
