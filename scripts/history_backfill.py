"""Добор прошлой истории в history_events (шаг 13Б). ТОЛЬКО ЛОКАЛЬНАЯ / ТЕСТОВАЯ БАЗА.

Восстанавливается только то, что надёжно известно полностью:
  * sales                              -> plate_market (продавец -> покупатель, цена, комиссия);
  * trades со status="accepted"        -> plate_trade (номера по снимкам, лавры обеих сторон);
  * transactions type car_buy/car_sell -> car_bought / car_sold.
«Получен», «сожжён» и админские события не восстанавливаются.

Идемпотентно: dedup_key события = «тип:коллекция:id исходной записи», тот же, что у живой
записи (services/history.py). Уже записанное (живьём или прошлым запуском) пропускается;
уникальный частичный индекс страхует от гонки.

Запуск (база — по умолчанию локальная):
  python scripts/history_backfill.py --dry-run                 # только посчитать
  python scripts/history_backfill.py                           # записать
  python scripts/history_backfill.py --uri mongodb://127.0.0.1:27017 --db nomer_club
Не локальный адрес отклоняется без --allow-remote (не используйте его на боевой базе)."""
import argparse
import asyncio
import os
import sys
from pathlib import Path
from urllib.parse import urlparse

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from pymongo.errors import DuplicateKeyError  # noqa: E402

import cars_data  # noqa: E402
import rarity as rr  # noqa: E402
from services import history  # noqa: E402

LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}
BATCH = 500


# ---------- Источники -> события ----------
def _plate_from_public(p: dict) -> dict:
    """Снимок номера из trades (формат issuing.public_plate) -> объект события."""
    country, _, key = p["id"].partition(":")
    return history.plate_obj({"country": country, "key": key, "display": p["display"],
                              "rarity": p["rarity"], "region": p.get("region")})


async def _sale_event(db, s: dict) -> dict:
    region = None
    if s.get("plate_id") is not None:
        plate = await db.plates.find_one({"_id": s["plate_id"]}, {"region": 1})
        region = (plate or {}).get("region")
    obj = history.plate_obj({"country": s["country"], "key": rr.normalize_text(s["display"]),
                             "display": s["display"], "rarity": s["rarity"], "region": region})
    return history.build_event(
        history.PLATE_MARKET, [obj], from_id=s["seller_id"], to_id=s["buyer_id"],
        price=history.price(s["price"], fee=s.get("fee", 0)),
        ref_coll="sales", ref_id=s["_id"], created_at=s["sold_at"], backfilled=True)


async def _trade_event(db, t: dict) -> dict:
    give = [_plate_from_public(p) for p in t.get("give_plates") or []]
    want = [_plate_from_public(p) for p in t.get("want_plates") or []]
    return history.build_event(
        history.PLATE_TRADE, give + want, from_id=t["from_id"], to_id=t["to_id"],
        trade={"trade_id": t["_id"], "give": give, "want": want,
               "give_laurels": t.get("give_laurels", 0), "want_laurels": t.get("want_laurels", 0)},
        ref_coll="trades", ref_id=t["_id"],
        created_at=t.get("resolved_at") or t["created_at"], backfilled=True)


def _car(meta: dict) -> dict:
    cat = cars_data.get_car(meta["car_id"]) or {}
    return history.car_obj({"car_id": meta["car_id"], "title": meta.get("title") or cat.get("title"),
                            "tier": meta.get("tier", cat.get("tier"))})


async def _car_event(db, tx: dict) -> dict:
    meta = tx.get("meta") or {}
    if tx["type"] == "car_buy":
        return history.build_event(
            history.CAR_BOUGHT, [_car(meta)], from_id=None, to_id=tx["user_id"],
            price=history.price(meta.get("price", -tx.get("laurels", 0))),
            ref_coll="transactions", ref_id=tx["_id"], created_at=tx["created_at"], backfilled=True)
    extra = {"paid": meta["price_paid"]} if "price_paid" in meta else {}
    return history.build_event(
        history.CAR_SOLD, [_car(meta)], from_id=tx["user_id"], to_id=None,
        price=history.price(meta.get("payout", tx.get("laurels", 0)), **extra),
        ref_coll="transactions", ref_id=tx["_id"], created_at=tx["created_at"], backfilled=True)


# Источник: (имя, коллекция, фильтр, преобразование документа в событие)
SOURCES = (
    ("sales", "sales", {}, _sale_event),
    ("trades", "trades", {"status": "accepted"}, _trade_event),
    ("cars", "transactions", {"type": {"$in": ["car_buy", "car_sell"]}}, _car_event),
)


# ---------- Добор ----------
async def _flush(db, batch: list[dict], dry_run: bool, stats: dict) -> None:
    keys = [e["dedup_key"] for e in batch]
    have = {d["dedup_key"] async for d in db.history_events.find(
        {"dedup_key": {"$in": keys}}, {"dedup_key": 1})}
    for ev in batch:
        if ev["dedup_key"] in have:
            stats["existing"] += 1
            continue
        if dry_run:
            stats["to_insert"] += 1
            continue
        try:
            await db.history_events.insert_one(ev)
            stats["inserted"] += 1
        except DuplicateKeyError:
            stats["existing"] += 1


async def backfill(db, dry_run: bool = False) -> dict:
    """db — объект с коллекциями sales, trades, transactions, plates, history_events.
    Возвращает статистику по источникам: found, existing, to_insert (dry-run), inserted, errors."""
    if not cars_data._loaded:
        cars_data.load()
    report = {}
    for name, coll, flt, convert in SOURCES:
        stats = {"found": 0, "existing": 0, "to_insert": 0, "inserted": 0, "errors": 0}
        batch: list[dict] = []
        async for doc in getattr(db, coll).find(flt):
            try:
                ev = await convert(db, doc)
            except (KeyError, TypeError, ValueError) as e:   # битая запись: считаем и идём дальше
                stats["errors"] += 1
                print(f"[{name}] пропущена запись {doc.get('_id')}: {e!r}", file=sys.stderr)
                continue
            stats["found"] += 1
            batch.append(ev)
            if len(batch) >= BATCH:
                await _flush(db, batch, dry_run, stats)
                batch = []
        if batch:
            await _flush(db, batch, dry_run, stats)
        report[name] = stats
    return report


def _check_local(uri: str, allow_remote: bool) -> None:
    hosts = [h.split(":")[0].strip("[]") for h in (urlparse(uri).netloc.split("@")[-1]).split(",")]
    if not allow_remote and (uri.startswith("mongodb+srv://") or not set(hosts) <= LOCAL_HOSTS):
        sys.exit("Отказ: база не локальная. Добор запускается только на локальной/тестовой базе "
                 "(для тестового стенда — флаг --allow-remote).")


async def _main(args) -> None:
    from motor.motor_asyncio import AsyncIOMotorClient
    client = AsyncIOMotorClient(args.uri, tz_aware=True, serverSelectionTimeoutMS=5000)
    try:
        report = await backfill(client[args.db], dry_run=args.dry_run)
    finally:
        client.close()
    mode = "посчитать без записи" if args.dry_run else "запись"
    print(f"Добор history_events ({mode}), база {args.db}:")
    for name, st in report.items():
        print(f"  {name}: найдено {st['found']}, уже есть {st['existing']}, "
              f"{'будет записано' if args.dry_run else 'записано'} "
              f"{st['to_insert'] if args.dry_run else st['inserted']}, ошибок {st['errors']}")


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--uri", default=os.environ.get("BACKFILL_MONGO_URI", "mongodb://127.0.0.1:27017"))
    ap.add_argument("--db", default=os.environ.get("DB_NAME", "nomer_club"))
    ap.add_argument("--dry-run", action="store_true", help="только посчитать, ничего не писать")
    ap.add_argument("--allow-remote", action="store_true", help="разрешить не локальный адрес")
    args = ap.parse_args(argv)
    _check_local(args.uri, args.allow_remote)
    asyncio.run(_main(args))


if __name__ == "__main__":
    main()
