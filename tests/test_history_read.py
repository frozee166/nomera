"""Шаг 13Б, фаза 3: чтение журнала событий и добор прошлой истории.

Эндпоинты истории номера/машины/игрока, пагинация курсором, видимость цен по константе,
история номера только с последнего «сожжён», публичные id и текущие ники, идемпотентный добор."""
import asyncio
import importlib.util
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from bson import ObjectId
from fastapi import HTTPException

import cars_data
import history_config as hc
import rarity as rr
from history_fakes import FakeDB
from routes import history as history_route
from routes import market as market_route
from services import history

ME, SELLER, BUYER, STRANGER = 101, 202, 303, 404
AVATARS = {ME: "car", SELLER: "crown", BUYER: "helmet", STRANGER: "key"}   # id из data/cosmetics.json
T0 = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)
ROOT = Path(__file__).resolve().parents[1]


def run(coro):
    return asyncio.run(coro)


def _plate(n=1, rarity="rare"):
    return {"country": "RU", "key": rr.normalize_text(f"A{n:03d}BC77"), "display": f"A {n:03d} BC 77",
            "rarity": rarity, "region": "77"}


@pytest.fixture
def db(monkeypatch):
    fake = FakeDB()
    fake.users.docs = [
        {"telegram_id": uid, "nickname": name, "avatar": AVATARS[uid], "xp": 0}
        for uid, name in ((ME, "Me"), (SELLER, "Seller"), (BUYER, "Buyer"), (STRANGER, "Stranger"))
    ]
    fake.patch(monkeypatch, history, history_route, market_route)
    monkeypatch.setattr(history_route, "_rate_limit", lambda uid: None)
    if not cars_data._loaded:
        cars_data.load()
    return fake


def _add(db, etype, objects, minutes, **kw):
    kw.setdefault("ref_coll", "test")
    kw.setdefault("ref_id", ObjectId())
    ev = history.build_event(etype, objects, created_at=T0 + timedelta(minutes=minutes), **kw)
    ev["_id"] = ObjectId()
    db.history_events.docs.append(ev)
    return ev


def _sale(db, minutes=0, plate=None, price=1000, fee=50):
    return _add(db, history.PLATE_MARKET, [history.plate_obj(plate or _plate())], minutes,
                from_id=SELLER, to_id=BUYER, price=history.price(price, fee=fee))


def _get(fn, *args, viewer=ME, **kw):
    kw.setdefault("limit", hc.PAGE_DEFAULT)
    kw.setdefault("cursor", None)
    return run(fn(*args, tg={"id": viewer}, **kw))


# ---------- форма ответа и игроки ----------
def test_player_history_item_has_public_fields_only_and_current_nicknames(db):
    _sale(db)
    db.users.docs[1]["nickname"] = "SellerRenamed"      # ник меняется после события
    out = _get(history_route.player_history, BUYER)
    item = out["items"][0]
    assert set(item) == {"type", "source", "objects", "from", "to", "price", "trade", "result",
                         "created_at"}
    assert item["type"] == "plate_market"
    assert item["objects"] == [{"kind": "plate", "id": f"RU:{_plate()['key']}", "display": "A 001 BC 77",
                                "country": "RU", "rarity": "rare", "region": "77"}]
    # Шаг 20: вид игрока (аватар из каталога, тег) — cosmetics.look_fields
    assert item["from"] == {"id": SELLER, "nickname": "SellerRenamed", "avatar": AVATARS[SELLER],
                            "look": {"avatar": AVATARS[SELLER], "theme": None, "tag": None, "plate_anim": None},
                            "level": 1, "is_me": False}
    assert isinstance(item["from"]["id"], int)
    assert item["to"]["id"] == BUYER and item["to"]["nickname"] == "Buyer"
    assert out["next_cursor"] is None


def test_unknown_player_car_and_bad_ids(db):
    with pytest.raises(HTTPException) as e:
        _get(history_route.player_history, 999)
    assert e.value.status_code == 404
    with pytest.raises(HTTPException) as e:
        _get(history_route.car_history, -1)
    assert e.value.status_code == 404
    with pytest.raises(HTTPException) as e:
        _get(history_route.plate_history, "XX")
    assert e.value.status_code == 400
    with pytest.raises(HTTPException) as e:
        _get(history_route.player_history, BUYER, cursor="garbage")
    assert e.value.status_code == 400


# ---------- пагинация ----------
def test_cursor_pagination_walks_all_events_newest_first(db):
    # 7 событий, два из них в одну и ту же миллисекунду (порядок решает _id)
    evs = [_sale(db, minutes=m) for m in (0, 1, 2, 3, 3, 4, 5)]
    seen, cursor, pages = [], None, 0
    while True:
        out = _get(history_route.player_history, BUYER, limit=3, cursor=cursor)
        pages += 1
        seen += [it["created_at"] for it in out["items"]]
        cursor = out["next_cursor"]
        if cursor is None:
            break
    assert pages == 3 and len(seen) == len(evs)
    assert seen == sorted(seen, reverse=True)
    expected = sorted(evs, key=lambda e: (e["created_at"], e["_id"]), reverse=True)
    assert seen == [e["created_at"].isoformat() for e in expected]


def test_cursor_round_trip_is_exact():
    ev = {"created_at": datetime(2026, 12, 9, 1, 2, 3, 456789, tzinfo=timezone.utc), "_id": ObjectId()}
    assert history.decode_cursor(history.encode_cursor(ev)) == (ev["created_at"], ev["_id"])
    for bad in ("", "123", "abc_def", "1_zz", "9" * 30 + "_" + str(ObjectId())):
        with pytest.raises(ValueError):
            history.decode_cursor(bad)


# ---------- видимость цен ----------
def test_price_visible_to_all_but_fee_only_to_participants(db, monkeypatch):
    monkeypatch.setattr(hc, "PRICE_VISIBILITY", hc.PRICE_VISIBLE_ALL)
    _sale(db)
    stranger = _get(history_route.player_history, BUYER, viewer=STRANGER)["items"][0]
    assert stranger["price"] == {"amount": 1000, "currency": "laurels"}
    seller = _get(history_route.player_history, BUYER, viewer=SELLER)["items"][0]
    assert seller["price"] == {"amount": 1000, "currency": "laurels", "fee": 50}


def test_price_visible_to_participants_only(db, monkeypatch):
    monkeypatch.setattr(hc, "PRICE_VISIBILITY", hc.PRICE_VISIBLE_PARTICIPANTS)
    _sale(db)
    _add(db, history.PLATE_TRADE, [history.plate_obj(_plate(2))], 1, from_id=SELLER, to_id=BUYER,
         trade={"trade_id": ObjectId(), "give": [history.plate_obj(_plate(2))], "want": [],
                "give_laurels": 0, "want_laurels": 70})
    items = _get(history_route.player_history, BUYER, viewer=STRANGER)["items"]
    assert all(i["price"] is None for i in items)
    trade = next(i for i in items if i["type"] == "plate_trade")["trade"]
    assert trade["give_laurels"] is None and trade["want_laurels"] is None
    assert trade["give"][0]["id"] == f"RU:{_plate(2)['key']}"     # номера обмена видны
    mine = _get(history_route.player_history, BUYER, viewer=BUYER)["items"]
    assert next(i for i in mine if i["type"] == "plate_market")["price"]["fee"] == 50
    assert next(i for i in mine if i["type"] == "plate_trade")["trade"]["want_laurels"] == 70


def test_price_visible_to_nobody(db, monkeypatch):
    monkeypatch.setattr(hc, "PRICE_VISIBILITY", hc.PRICE_VISIBLE_NONE)
    _sale(db)
    for viewer in (BUYER, SELLER, STRANGER):
        assert _get(history_route.player_history, BUYER, viewer=viewer)["items"][0]["price"] is None


# ---------- история номера: только текущая «жизнь» ----------
def test_plate_history_starts_after_last_burn(db):
    p = _plate(7)
    obj = history.plate_obj(p)
    _add(db, history.PLATE_RECEIVED, [obj], 0, from_id=None, to_id=SELLER, source="spin")
    _sale(db, minutes=1, plate=p)
    _add(db, history.PLATE_BURNED, [obj], 2, from_id=BUYER, to_id=None, source="craft",
         result={"recipe": "rare_to_epic", "chance": 0.5, "success": False, "reward": None})
    _add(db, history.PLATE_RECEIVED, [obj], 3, from_id=None, to_id=ME, source="spin")
    out = _get(history_route.plate_history, f"RU:{p['key']}", viewer=ME)
    assert [(i["type"], i["to"]["id"]) for i in out["items"]] == [("plate_received", ME)]
    # «сожжён» остаётся в журнале и в истории игрока
    buyer = _get(history_route.player_history, BUYER)["items"]
    burned = next(i for i in buyer if i["type"] == "plate_burned")
    assert burned["result"] == {"recipe": "rare_to_epic", "chance": 0.5, "success": False,
                                "reward": None}


def test_plate_history_without_burn_shows_everything(db):
    p = _plate(8)
    _add(db, history.PLATE_RECEIVED, [history.plate_obj(p)], 0, from_id=None, to_id=SELLER)
    _sale(db, minutes=1, plate=p)
    _sale(db, minutes=2, plate=_plate(9))            # чужой номер не попадает
    out = _get(history_route.plate_history, f"RU:{p['key']}")
    assert [i["type"] for i in out["items"]] == ["plate_market", "plate_received"]


def test_car_history_by_model(db):
    car = cars_data.all_cars()[0]
    other = cars_data.all_cars()[1]
    _add(db, history.CAR_BOUGHT, [history.car_obj(car)], 0, from_id=None, to_id=ME,
         price=history.price(car["price"]))
    _add(db, history.CAR_SOLD, [history.car_obj(car)], 1, from_id=ME, to_id=None,
         price=history.price(10, paid=car["price"]))
    _add(db, history.CAR_BOUGHT, [history.car_obj(other)], 2, from_id=None, to_id=SELLER)
    out = _get(history_route.car_history, car["car_id"], viewer=STRANGER)
    assert [i["type"] for i in out["items"]] == ["car_sold", "car_bought"]
    assert out["items"][0]["price"] == {"amount": 10, "currency": "laurels", "paid": car["price"]}
    assert out["items"][0]["to"] is None and out["items"][0]["from"]["id"] == ME


def test_live_market_purchase_is_readable(db):
    """Сквозной путь: покупка на рынке пишет событие, история номера его показывает."""
    db.users.docs[1]["laurels"], db.users.docs[2]["laurels"] = 0, 10_000
    p = _plate(11)
    pid = ObjectId()
    db.plates.docs.append({"_id": pid, **p, "owner_id": SELLER, "listed": True})
    lid = ObjectId()
    db.listings.docs.append({"_id": lid, "plate_id": pid, "seller_id": SELLER, "price": 500,
                             "status": "active", **p})
    run(market_route.buy_listing(BUYER, lid))
    item = _get(history_route.plate_history, f"RU:{p['key']}", viewer=BUYER)["items"][0]
    assert item["type"] == "plate_market"
    assert (item["from"]["id"], item["to"]["id"]) == (SELLER, BUYER)
    assert item["price"]["amount"] == 500 and "fee" in item["price"]


# ---------- добор прошлого ----------
def _load_backfill():
    spec = importlib.util.spec_from_file_location("history_backfill",
                                                  ROOT / "scripts" / "history_backfill.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _seed_old_data(db):
    car = cars_data.all_cars()[0]
    p1, p2, p3 = _plate(21), _plate(22), _plate(23)
    sale_id = ObjectId()
    db.sales.docs.append({"_id": sale_id, "listing_id": ObjectId(), "plate_id": ObjectId(),
                          "country": "RU", "display": p1["display"], "rarity": "rare", "price": 300,
                          "fee": 15, "seller_id": SELLER, "buyer_id": BUYER, "sold_at": T0})
    snap = lambda p: {"id": f"RU:{p['key']}", "display": p["display"], "country": "RU",  # noqa: E731
                      "rarity": p["rarity"], "region": "77"}
    for status in ("accepted", "declined", "cancelled", "expired"):
        db.trades.docs.append({"_id": ObjectId(), "from_id": SELLER, "to_id": BUYER, "status": status,
                               "give_plates": [snap(p2)], "want_plates": [snap(p3)],
                               "give_laurels": 5, "want_laurels": 0,
                               "created_at": T0, "resolved_at": T0 + timedelta(hours=1)})
    db.transactions.docs += [
        {"_id": ObjectId(), "user_id": ME, "type": "car_buy", "laurels": -car["price"],
         "meta": {"car_id": car["car_id"], "title": car["title"], "tier": car["tier"],
                  "price": car["price"]}, "created_at": T0},
        {"_id": ObjectId(), "user_id": ME, "type": "car_sell", "laurels": 40,
         "meta": {"car_id": car["car_id"], "title": car["title"], "price_paid": car["price"],
                  "payout": 40}, "created_at": T0 + timedelta(days=1)},
        {"_id": ObjectId(), "user_id": ME, "type": "spin", "laurels": -1, "meta": {}, "created_at": T0},
        {"_id": ObjectId(), "user_id": ME, "type": "car_buy", "laurels": -1, "meta": {},   # битая
         "created_at": T0},
    ]
    return sale_id


def test_backfill_dry_run_then_write_then_idempotent(db):
    bf = _load_backfill()
    _seed_old_data(db)

    dry = run(bf.backfill(db, dry_run=True))
    assert db.history_events.docs == []
    assert {k: (v["found"], v["to_insert"]) for k, v in dry.items()} == {
        "sales": (1, 1), "trades": (1, 1), "cars": (2, 2)}
    assert dry["cars"]["errors"] == 1

    first = run(bf.backfill(db))
    assert {k: v["inserted"] for k, v in first.items()} == {"sales": 1, "trades": 1, "cars": 2}
    assert len(db.history_events.docs) == 4
    assert all(e["backfilled"] for e in db.history_events.docs)

    again = run(bf.backfill(db))
    assert {k: (v["inserted"], v["existing"]) for k, v in again.items()} == {
        "sales": (0, 1), "trades": (0, 1), "cars": (0, 2)}
    assert len(db.history_events.docs) == 4

    by_type = {e["type"]: e for e in db.history_events.docs}
    sale = by_type["plate_market"]
    assert (sale["from_id"], sale["to_id"]) == (SELLER, BUYER)
    assert sale["price"] == {"amount": 300, "currency": "laurels", "fee": 15}
    assert sale["object_keys"] == [f"plate:RU:{_plate(21)['key']}"]
    trade = by_type["plate_trade"]
    assert trade["trade"]["give_laurels"] == 5 and len(trade["objects"]) == 2
    assert trade["created_at"] == T0 + timedelta(hours=1)
    assert by_type["car_sold"]["price"]["paid"] == cars_data.all_cars()[0]["price"]


def test_backfill_skips_events_already_written_live(db):
    bf = _load_backfill()
    sale_id = _seed_old_data(db)
    live = history.build_event(history.PLATE_MARKET, [history.plate_obj(_plate(21))],
                               from_id=SELLER, to_id=BUYER, price=history.price(300, fee=15),
                               ref_coll="sales", ref_id=sale_id)
    db.history_events.docs.append({**live, "_id": ObjectId()})
    out = run(bf.backfill(db))
    assert out["sales"] == {"found": 1, "existing": 1, "to_insert": 0, "inserted": 0, "errors": 0}
    assert sum(1 for e in db.history_events.docs if e["type"] == "plate_market") == 1


def test_backfill_refuses_remote_database():
    bf = _load_backfill()
    bf._check_local("mongodb://127.0.0.1:27017", False)
    bf._check_local("mongodb://localhost", False)
    for uri in ("mongodb+srv://user:pw@cluster0.example.net/db", "mongodb://db.example.net:27017"):
        with pytest.raises(SystemExit):
            bf._check_local(uri, False)
    bf._check_local("mongodb://db.example.net:27017", True)
