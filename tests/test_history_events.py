"""Шаг 13Б, фаза 2: запись журнала событий history_events.

Для каждого типа события: записано ровно одно событие с правильными участниками и объектами;
при откате транзакции события нет (и владелец не изменился). База — в памяти (history_fakes)."""
import asyncio
from datetime import datetime, timedelta, timezone

import pytest
from bson import ObjectId

import cars_data
import game_config as gc
import issuing
import rarity as rr
from history_fakes import FakeDB
from routes import cars as cars_route
from routes import market as market_route
from routes import spin as spin_route
from routes import trades as trades_route
from routes import upgrader as upgrader_route
from routes import workshop as workshop_route
from services import car_items, history
from services import likes as likes_service
from services.antiskip_rules import make_pending

ME, OTHER = 101, 202


def run(coro):
    return asyncio.run(coro)


def _plate(n: int, owner: int, rarity: str = "rare", **extra) -> dict:
    key = rr.normalize_text(f"A{n:03d}BC77")
    return {"_id": ObjectId(), "country": "RU", "key": key, "display": f"A {n:03d} BC 77",
            "region": "77", "rarity": rarity, "rarity_rank": rr.RARITY_RANK[rarity],
            "owner_id": owner, "listed": False, "created_at": datetime.now(timezone.utc),
            "source": "spin", **extra}


def _pid(p: dict) -> str:
    return f"{p['country']}:{p['key']}"


async def _noop(*_a, **_k):
    return None


@pytest.fixture
def db(monkeypatch):
    fake = FakeDB()
    fake.users.docs = [
        {"_id": ObjectId(), "telegram_id": ME, "nickname": "Me", "laurels": 10_000, "xp": 0},
        {"_id": ObjectId(), "telegram_id": OTHER, "nickname": "Other", "laurels": 10_000, "xp": 0},
    ]
    fake.patch(monkeypatch, issuing, history, spin_route, market_route, trades_route,
               upgrader_route, workshop_route, cars_route, likes_service, car_items)
    for mod in (spin_route, trades_route, workshop_route, cars_route):
        monkeypatch.setattr(mod, "_rate_limit", lambda *a: None)
    monkeypatch.setattr(upgrader_route, "_rate_limit", lambda *a: None)
    for mod in (trades_route, upgrader_route, workshop_route):
        monkeypatch.setattr(mod, "safe_recalc_score", _noop)
    for name in ("publish_balance", "publish_trade_update"):
        monkeypatch.setattr(trades_route, name, _noop)
    monkeypatch.setattr(cars_route, "publish_balance", _noop)
    return fake


def _events(db, etype=None):
    return [e for e in db.history_events.docs if etype is None or e["type"] == etype]


def _owner(db, plate):
    doc = next((d for d in db.plates.docs if d["key"] == plate["key"]), None)
    return doc["owner_id"] if doc else None


# ---------- хелпер ----------
def test_record_requires_session():
    with pytest.raises(ValueError):
        run(history.record(None, history.CAR_BOUGHT, [{"kind": "car", "car_id": 1}],
                           from_id=None, to_id=1, ref_coll="x", ref_id=1))


def test_build_event_shape_and_validation():
    ev = history.build_event(history.PLATE_MARKET, [history.plate_obj(_plate(1, ME))],
                             from_id=OTHER, to_id=ME, ref_coll="sales", ref_id="s1",
                             price=history.price(100, fee=5))
    assert ev["object_keys"] == ["plate:RU:" + rr.normalize_text("A001BC77")]
    assert ev["actors"] == [ME, OTHER]
    assert ev["price"] == {"amount": 100, "currency": "laurels", "fee": 5}
    assert ev["dedup_key"] == "plate_market:sales:s1"
    recv = history.build_event(history.PLATE_RECEIVED, [history.plate_obj(_plate(1, ME))],
                               from_id=None, to_id=ME, ref_coll="plates", ref_id="p1")
    assert "dedup_key" not in recv
    assert ev["backfilled"] is False
    with pytest.raises(ValueError):
        history.build_event("unknown", [{"kind": "car", "car_id": 1}], from_id=None, to_id=1,
                            ref_coll="x", ref_id=1)
    with pytest.raises(ValueError):
        history.build_event(history.CAR_SOLD, [], from_id=1, to_id=None, ref_coll="x", ref_id=1)


# ---------- крутка: claim ----------
def _setup_pending(db, monkeypatch, with_reservation=True):
    plate = {k: v for k, v in _plate(500, ME, "epic").items()
             if k in ("country", "key", "display", "region", "rarity", "rarity_rank")}
    pending = make_pending(plate, [], datetime.now(timezone.utc), "pend-1")
    db.users.docs[0]["pending_spin"] = pending
    if with_reservation:
        db.plate_reservations.docs.append({"_id": "pend-1", "country": "RU", "key": plate["key"],
                                           "owner_id": ME, "kind": "pending"})

    async def day(*_a):
        return "2026-12-09"

    async def score(*_a, **_k):
        return {"score": 1, "plates_count": 1}
    monkeypatch.setattr(spin_route.tasks, "prepare_plate_claim_day", day)
    monkeypatch.setattr(spin_route.tasks, "on_plate_claim", _noop)
    monkeypatch.setattr(spin_route, "recalc_score", score)
    return plate


def test_spin_claim_writes_one_received(db, monkeypatch):
    plate = _setup_pending(db, monkeypatch)
    out = run(spin_route.claim_pending_spin({"id": ME}))
    assert out["ok"] is True
    evs = _events(db)
    assert len(evs) == 1
    ev = evs[0]
    assert ev["type"] == history.PLATE_RECEIVED and ev["source"] == "spin"
    assert ev["from_id"] is None and ev["to_id"] == ME and ev["actors"] == [ME]
    assert ev["object_keys"] == [f"plate:RU:{plate['key']}"]
    assert ev["ref"]["coll"] == "plates" and ev["ref"]["id"] == db.plates.docs[0]["_id"]
    assert "dedup_key" not in ev     # «получен» добор не восстанавливает


def test_spin_claim_rollback_leaves_no_event(db, monkeypatch):
    _setup_pending(db, monkeypatch, with_reservation=False)   # сбой после записи события
    out = run(spin_route.claim_pending_spin({"id": ME}))
    assert out.status_code == 409
    assert _events(db) == [] and db.plates.docs == []
    assert db.users.docs[0].get("pending_spin") is not None


# ---------- рынок ----------
def _setup_listing(db):
    plate = _plate(1, OTHER, listed=True)
    db.plates.docs.append(plate)
    listing = {"_id": ObjectId(), "plate_id": plate["_id"], "seller_id": OTHER,
               "seller_nickname": "Other", "country": "RU", "display": plate["display"],
               "key": plate["key"], "region": "77", "rarity": "rare", "rarity_rank": 1,
               "price": 1000, "status": "active", "created_at": datetime.now(timezone.utc),
               "closed_at": None, "buyer_id": None}
    db.listings.docs.append(listing)
    return plate, listing


def test_market_buy_writes_one_event(db):
    plate, listing = _setup_listing(db)
    out = run(market_route.buy_listing(ME, listing["_id"]))
    evs = _events(db)
    assert len(evs) == 1
    ev = evs[0]
    assert ev["type"] == history.PLATE_MARKET
    assert ev["from_id"] == OTHER and ev["to_id"] == ME
    assert ev["price"] == {"amount": 1000, "currency": "laurels", "fee": out["fee"]}
    assert ev["object_keys"] == [f"plate:RU:{plate['key']}"]
    assert ev["ref"] == {"coll": "sales", "id": db.sales.docs[0]["_id"]}
    assert _owner(db, plate) == ME


def test_market_buy_rollback_leaves_no_event(db):
    plate, listing = _setup_listing(db)
    db.fail_commit = True
    with pytest.raises(RuntimeError):
        run(market_route.buy_listing(ME, listing["_id"]))
    assert _events(db) == [] and db.sales.docs == []
    assert _owner(db, plate) == OTHER


# ---------- обмен ----------
def _setup_trade(db, give_laurels=50, want_laurels=0):
    give, want = _plate(10, OTHER), _plate(20, ME)
    db.plates.docs += [give, want]
    now = datetime.now(timezone.utc)
    trade = {"_id": ObjectId(), "from_id": OTHER, "to_id": ME,
             "give": [_pid(give)], "want": [_pid(want)],
             "give_plates": [issuing.public_plate(give)], "want_plates": [issuing.public_plate(want)],
             "give_laurels": give_laurels, "want_laurels": want_laurels,
             "status": "pending", "created_at": now, "expires_at": now + timedelta(hours=1)}
    db.trades.docs.append(trade)
    return give, want, trade


def test_trade_accept_writes_one_event(db, monkeypatch):
    monkeypatch.setattr(trades_route.blocks, "is_blocked", _false)
    give, want, trade = _setup_trade(db)
    out = run(trades_route.trade_accept(str(trade["_id"]), {"id": ME}))
    assert out["status"] == "accepted"
    evs = _events(db)
    assert len(evs) == 1
    ev = evs[0]
    assert ev["type"] == history.PLATE_TRADE
    assert ev["from_id"] == OTHER and ev["to_id"] == ME and ev["actors"] == [ME, OTHER]
    assert set(ev["object_keys"]) == {f"plate:RU:{give['key']}", f"plate:RU:{want['key']}"}
    assert [o["key"] for o in ev["trade"]["give"]] == [give["key"]]
    assert [o["key"] for o in ev["trade"]["want"]] == [want["key"]]
    assert ev["trade"]["give_laurels"] == 50 and ev["trade"]["want_laurels"] == 0
    assert ev["trade"]["trade_id"] == trade["_id"] and ev["price"] is None
    assert _owner(db, give) == ME and _owner(db, want) == OTHER


async def _false(*_a, **_k):
    return False


def test_trade_accept_rollback_leaves_no_event(db, monkeypatch):
    monkeypatch.setattr(trades_route.blocks, "is_blocked", _false)
    give, want, trade = _setup_trade(db)
    db.fail_commit = True
    with pytest.raises(RuntimeError):
        run(trades_route.trade_accept(str(trade["_id"]), {"id": ME}))
    assert _events(db) == []
    assert _owner(db, give) == OTHER and _owner(db, want) == ME


def test_failed_trade_writes_no_event(db, monkeypatch):
    """Не хватает лавров: обмен не состоялся — события нет."""
    monkeypatch.setattr(trades_route.blocks, "is_blocked", _false)
    give, want, trade = _setup_trade(db, give_laurels=10**9)
    with pytest.raises(Exception):
        run(trades_route.trade_accept(str(trade["_id"]), {"id": ME}))
    assert _events(db) == []


# ---------- апгрейдер ----------
class _Roll:
    def __init__(self, value):
        self.value = value

    def random(self):
        return self.value


def _upgrade(db, monkeypatch, roll):
    bet = [_plate(30, ME), _plate(31, ME)]
    db.plates.docs += bet
    monkeypatch.setattr(upgrader_route, "_rng", _Roll(roll))
    body = upgrader_route.RunIn(target="epic", country="RU", region=None,
                                plate_ids=[_pid(p) for p in bet])
    return bet, body


@pytest.mark.parametrize("success", [True, False])
def test_upgrader_writes_one_burned_and_at_most_one_received(db, monkeypatch, success):
    bet, body = _upgrade(db, monkeypatch, 0.0 if success else 0.999999)
    out = run(upgrader_route.upgrader_run(body, {"id": ME}))
    assert out["success"] is success
    burned, received = _events(db, history.PLATE_BURNED), _events(db, history.PLATE_RECEIVED)
    assert len(burned) == 1 and len(received) == (1 if success else 0)
    assert len(_events(db)) == len(burned) + len(received)
    b = burned[0]
    assert b["from_id"] == ME and b["to_id"] is None and b["source"] == "upgrade"
    assert {o["key"] for o in b["objects"]} == {p["key"] for p in bet}
    assert all(o["rarity"] == "rare" and o["region"] == "77" for o in b["objects"])
    assert b["result"]["success"] is success and b["result"]["chance"] == round(out["chance"], 4)
    assert b["ref"]["coll"] == "upgrade_log"
    if success:
        r = received[0]
        new = next(d for d in db.plates.docs if d.get("source") == "upgrade")
        assert r["to_id"] == ME and r["from_id"] is None and r["source"] == "upgrade"
        assert r["object_keys"] == [f"plate:{new['country']}:{new['key']}"]
        assert b["result"]["reward"] == {"type": "plate", "plate": history.plate_obj(new)}
        assert r["ref"] == b["ref"]
        assert "dedup_key" not in r and "dedup_key" not in b
    else:
        assert b["result"]["reward"] is None


def test_upgrader_rollback_leaves_no_event(db, monkeypatch):
    bet, body = _upgrade(db, monkeypatch, 0.0)
    db.fail_commit = True
    with pytest.raises(RuntimeError):
        run(upgrader_route.upgrader_run(body, {"id": ME}))
    assert _events(db) == []
    assert all(_owner(db, p) == ME for p in bet)


# ---------- мастерская ----------
def _craft(db, monkeypatch, recipe, success):
    src = gc.CRAFT_RECIPES[recipe]["from"]
    bet = [_plate(100 + i, ME, src) for i in range(gc.CRAFT_PLATES_COUNT)]
    db.plates.docs += bet
    monkeypatch.setattr(workshop_route, "_rng", _Roll(0.0 if success else 0.999999))
    body = workshop_route.CraftIn(recipe=recipe, country="RU" if gc.CRAFT_RECIPES[recipe]["to"] else None,
                                  plate_ids=[_pid(p) for p in bet])
    return bet, body


@pytest.mark.parametrize("recipe,success,reward_type", [
    ("rare_to_epic", True, "plate"),
    ("rare_to_epic", False, None),
    ("mythic_to_vip", True, "vip"),
])
def test_workshop_writes_one_burned_and_at_most_one_received(db, monkeypatch, recipe, success,
                                                             reward_type):
    bet, body = _craft(db, monkeypatch, recipe, success)
    run(workshop_route.workshop_craft(body, {"id": ME}))
    burned, received = _events(db, history.PLATE_BURNED), _events(db, history.PLATE_RECEIVED)
    assert len(burned) == 1
    assert len(received) == (1 if reward_type == "plate" else 0)
    assert len(_events(db)) == len(burned) + len(received)
    b = burned[0]
    assert b["from_id"] == ME and b["to_id"] is None and b["source"] == "craft"
    assert len(b["objects"]) == gc.CRAFT_PLATES_COUNT
    assert {o["key"] for o in b["objects"]} == {p["key"] for p in bet}
    assert b["result"]["success"] is success and b["result"]["recipe"] == recipe
    assert b["result"]["chance"] == gc.CRAFT_SUCCESS_CHANCE
    reward = b["result"]["reward"]
    assert (reward or {}).get("type") == reward_type
    if reward_type == "vip":
        assert reward == {"type": "vip", "days": gc.CRAFT_VIP_DAYS}
    if reward_type == "plate":
        r = received[0]
        assert r["to_id"] == ME and r["source"] == "craft"
        assert r["objects"][0] == reward["plate"]


def test_workshop_rollback_leaves_no_event(db, monkeypatch):
    bet, body = _craft(db, monkeypatch, "rare_to_epic", True)
    db.fail_commit = True
    with pytest.raises(RuntimeError):
        run(workshop_route.workshop_craft(body, {"id": ME}))
    assert _events(db) == []
    assert all(_owner(db, p) == ME for p in bet)


# ---------- машины ----------
@pytest.fixture
def car():
    if not cars_data._loaded:
        cars_data.load()
    return cars_data.all_cars()[0]


def test_car_buy_writes_one_event(db, car):
    run(cars_route.buy_car(cars_route.CarIn(car_id=car["car_id"]), {"id": ME}))
    evs = _events(db)
    assert len(evs) == 1
    ev = evs[0]
    assert ev["type"] == history.CAR_BOUGHT and ev["from_id"] is None and ev["to_id"] == ME
    item = db.garage.docs[0]["uid"]   # шаг 18А: ключ модели и ключ экземпляра
    assert car_items.is_uid(item) and ev["objects"][0]["uid"] == item
    assert ev["object_keys"] == [f"car:{car['car_id']}", f"car-item:{item}"]
    assert ev["objects"][0]["title"] == car["title"]
    assert ev["price"] == {"amount": car["price"], "currency": "laurels"}
    assert ev["ref"] == {"coll": "transactions", "id": db.transactions.docs[0]["_id"]}


def test_car_sell_writes_one_event(db, car):
    db.garage.docs.append({"user_id": ME, "car_id": car["car_id"], "plate_id": None,
                           "price_paid": 1000})
    out = run(cars_route.sell_car(cars_route.CarIn(car_id=car["car_id"]), {"id": ME}))
    evs = _events(db)
    assert len(evs) == 1
    ev = evs[0]
    assert ev["type"] == history.CAR_SOLD and ev["from_id"] == ME and ev["to_id"] is None
    assert ev["price"] == {"amount": out["payout"], "currency": "laurels", "paid": 1000}


@pytest.mark.parametrize("action", ["buy", "sell"])
def test_car_rollback_leaves_no_event(db, car, action):
    if action == "sell":
        db.garage.docs.append({"user_id": ME, "car_id": car["car_id"], "plate_id": None,
                               "price_paid": 1000})
    db.fail_commit = True
    fn = cars_route.buy_car if action == "buy" else cars_route.sell_car
    with pytest.raises(RuntimeError):
        run(fn(cars_route.CarIn(car_id=car["car_id"]), {"id": ME}))
    assert _events(db) == []
    assert len(db.garage.docs) == (0 if action == "buy" else 1)


def test_dedup_key_is_unique(db):
    """Тот же источник дважды не записывается (основа идемпотентности добора)."""
    from pymongo.errors import DuplicateKeyError

    async def go():
        objs = [{"kind": "car", "car_id": 1, "title": "x", "tier": 1}]
        await history.record(object(), history.CAR_BOUGHT, objs, from_id=None, to_id=ME,
                             ref_coll="transactions", ref_id="t1")
        await history.record(object(), history.CAR_BOUGHT, objs, from_id=None, to_id=ME,
                             ref_coll="transactions", ref_id="t1")
    with pytest.raises(DuplicateKeyError):
        run(go())
    assert len(_events(db)) == 1


def test_events_without_dedup_key_do_not_conflict(db):
    """Два «получен» без dedup_key спокойно сосуществуют (частичный индекс их не касается)."""
    async def go():
        for n in (1, 2):
            await history.record(object(), history.PLATE_RECEIVED,
                                 [history.plate_obj(_plate(n, ME))], from_id=None, to_id=ME,
                                 source="spin", ref_coll="plates", ref_id=f"p{n}")
    run(go())
    assert len(_events(db)) == 2 and all("dedup_key" not in e for e in _events(db))


def test_db_creates_partial_unique_dedup_index(monkeypatch):
    """db.connect: индекс dedup_key уникальный и частичный ($type: string)."""
    import db as db_module
    calls = []

    class _Coll:
        def __init__(self, name):
            self.name = name

        async def create_index(self, keys, **opts):
            calls.append((self.name, keys, opts))

    class _DB:
        def __getattr__(self, name):
            return _Coll(name)

    class _Client:
        def __init__(self, *a, **k):
            pass

        def __getitem__(self, name):
            return _DB()

    monkeypatch.setattr(db_module, "AsyncIOMotorClient", _Client)
    monkeypatch.setattr(db_module, "_client", None)
    monkeypatch.setattr(db_module, "_db", None)
    run(db_module.connect())
    hist = [(k, o) for n, k, o in calls if n == "history_events"]
    dedup = [o for k, o in hist if k == "dedup_key"]
    assert dedup == [{"unique": True, "name": "dedup_key_unique_str",
                      "partialFilterExpression": {"dedup_key": {"$type": "string"}}}]
    assert ([("object_keys", 1), ("created_at", -1), ("_id", -1)], {}) in hist
    assert ([("actors", 1), ("created_at", -1), ("_id", -1)], {}) in hist
