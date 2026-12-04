"""Ручная проверка гонки покупок (нужна живая MongoDB с поддержкой транзакций, т. е. Atlas).

ЗАПУСКАТЬ ТОЛЬКО НА ТЕСТОВОЙ БАЗЕ: скрипт создаёт и удаляет записи с telegram_id
от 9 000 000 000 до 9 000 000 999. Имя базы должно содержать "test".

    DB_NAME=nomer_club_test MONGO_URI="mongodb+srv://..." python tools/race_buy.py
    ROUNDS=50 ... python tools/race_buy.py        # больше раундов = выше шанс поймать гонку

Сценарий A (повторяется ROUNDS раз): двое покупателей одновременно покупают ОДНО объявление.
  Ожидаем: одна покупка успешна, вторая получает "уже продан", у проигравшего баланс не изменился,
  продавец получил цену минус комиссию, номер у победителя, в sales одна запись.
Сценарий B: у покупателя лавров хватает только на одну из двух покупок, и он покупает оба номера
  одновременно. Ожидаем: одна покупка успешна, вторая "не хватает лавров", баланс не ушёл в минус.
"""
import asyncio
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

from fastapi import HTTPException

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import config  # noqa: E402
import db  # noqa: E402
import rarity as rr  # noqa: E402
from routes import market  # noqa: E402

ID_RANGE = {"$gte": 9_000_000_000, "$lte": 9_000_000_999}
SELLER, BUYER_B, BUYER_C, BUYER_D = 9_000_000_001, 9_000_000_002, 9_000_000_003, 9_000_000_004
ROUNDS = int(os.getenv("ROUNDS", "20"))
failures: list[str] = []


def check(cond: bool, msg: str) -> None:
    if not cond:
        failures.append(msg)
        print("  ✗", msg)


async def cleanup() -> None:
    await db.get_users().delete_many({"telegram_id": ID_RANGE})
    await db.get_plates().delete_many({"owner_id": ID_RANGE})
    await db.get_listings().delete_many({"seller_id": ID_RANGE})
    await db.get_sales().delete_many({"seller_id": ID_RANGE})
    await db.get_transactions().delete_many({"user_id": ID_RANGE})
    await db.get_favorites().delete_many({"user_id": ID_RANGE})


async def make_user(uid: int, laurels: int) -> None:
    nick = f"Race{uid % 1000}"
    await db.get_users().insert_one({
        "telegram_id": uid, "nickname": nick, "nickname_lower": nick.casefold(),
        "avatar": "car", "laurels": laurels, "xp": 0, "level": 1, "is_vip": False,
        "created_at": datetime.now(timezone.utc),
    })


async def make_listing(tag: str, price: int):
    """Создаёт номер у продавца и выставляет его через настоящий сервис рынка."""
    rarity = next(iter(rr.RARITIES))
    key = f"RACE{tag}"
    await db.get_plates().insert_one({
        "country": "RU", "key": key, "display": key, "region": "77",
        "rarity": rarity, "rarity_rank": rr.RARITY_RANK[rarity],
        "owner_id": SELLER, "created_at": datetime.now(timezone.utc),
        "source": "spin", "listed": False,
    })
    doc, _ = await market.list_plate(SELLER, "RU", key, price)
    return doc["_id"], key


async def laurels(uid: int) -> int:
    return (await db.get_users().find_one({"telegram_id": uid}))["laurels"]


async def scenario_a(round_no: int, stats: dict) -> None:
    await cleanup()
    for uid in (SELLER, BUYER_B, BUYER_C):
        await make_user(uid, 100)
    price = 40
    fee = market.mr.calc_fee(price)          # 2
    payout = price - fee                     # 38
    lid, key = await make_listing(f"A{round_no}", price)

    results = await asyncio.gather(
        market.buy_listing(BUYER_B, lid), market.buy_listing(BUYER_C, lid),
        return_exceptions=True)
    wins = [r for r in results if isinstance(r, dict)]
    gone = [r for r in results if isinstance(r, HTTPException) and r.detail == market.ERR_GONE]
    other = [r for r in results if not isinstance(r, dict) and r not in gone]
    check(len(wins) == 1, f"[A{round_no}] успешных покупок {len(wins)}, ожидалась 1")
    check(len(gone) == 1, f"[A{round_no}] ошибок «уже продан» {len(gone)}, ожидалась 1")
    check(not other, f"[A{round_no}] неожиданные исключения: {other}")
    if len(wins) != 1:
        return

    winner = BUYER_B if isinstance(results[0], dict) else BUYER_C
    loser = BUYER_C if winner == BUYER_B else BUYER_B
    stats[winner] = stats.get(winner, 0) + 1

    check(await laurels(winner) == 100 - price, f"[A{round_no}] баланс победителя")
    check(await laurels(loser) == 100, f"[A{round_no}] у проигравшего баланс изменился")
    check(await laurels(SELLER) == 100 + payout, f"[A{round_no}] баланс продавца")
    total = sum([await laurels(u) for u in (SELLER, BUYER_B, BUYER_C)])
    check(total == 300 - fee, f"[A{round_no}] сумма лавров {total}, ожидалось {300 - fee} (комиссия сгорает)")

    plate = await db.get_plates().find_one({"country": "RU", "key": key})
    check(plate["owner_id"] == winner and plate["listed"] is False and plate["source"] == "market",
          f"[A{round_no}] номер не у победителя или остался заблокирован")
    listing = await db.get_listings().find_one({"_id": lid})
    check(listing["status"] == "sold" and listing["buyer_id"] == winner, f"[A{round_no}] статус объявления")
    check(await db.get_sales().count_documents({"listing_id": lid}) == 1, f"[A{round_no}] записей в sales не одна")
    check(await db.get_transactions().count_documents({"meta.listing_id": str(lid)}) == 2,
          f"[A{round_no}] записей в transactions не две")


async def scenario_b() -> None:
    await cleanup()
    await make_user(SELLER, 100)
    await make_user(BUYER_D, 50)
    lid1, _ = await make_listing("B1", 40)
    lid2, _ = await make_listing("B2", 40)

    results = await asyncio.gather(
        market.buy_listing(BUYER_D, lid1), market.buy_listing(BUYER_D, lid2),
        return_exceptions=True)
    wins = [r for r in results if isinstance(r, dict)]
    poor = [r for r in results if isinstance(r, HTTPException) and "Не хватает лавров" in r.detail]
    check(len(wins) == 1 and len(poor) == 1, f"[B] успехов {len(wins)}, «не хватает» {len(poor)}; ожидалось 1 и 1")
    check(await laurels(BUYER_D) == 10, f"[B] баланс покупателя {await laurels(BUYER_D)}, ожидалось 10")
    check(await laurels(SELLER) == 138, "[B] баланс продавца должен быть 138")
    check(await db.get_listings().count_documents({"seller_id": SELLER, "status": "active"}) == 1,
          "[B] должно остаться ровно одно активное объявление")


async def main() -> int:
    if "test" not in config.DB_NAME.lower():
        print(f"Отказ: DB_NAME={config.DB_NAME!r}. Укажите тестовую базу, например DB_NAME=nomer_club_test.")
        return 2
    await db.connect()
    stats: dict = {}
    try:
        for i in range(ROUNDS):
            await scenario_a(i, stats)
        print(f"Сценарий A: {ROUNDS} раундов, побед B/C: {stats.get(BUYER_B, 0)}/{stats.get(BUYER_C, 0)}")
        await scenario_b()
        print("Сценарий B выполнен")
    finally:
        await cleanup()
        await db.close()
    if failures:
        print(f"\nПРОВАЛ: {len(failures)} нарушений")
        return 1
    print("\nOK: гонок и потери лавров не обнаружено")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
