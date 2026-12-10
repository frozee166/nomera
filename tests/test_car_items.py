"""Шаг 18А: машины как предметы.
Фаза 2 — uid экземпляра, события с ключом экземпляра, конец «жизни» при продаже магазину и
изъятии админом (номер на склад, профиль и защита дуэлей сброшены, лайки машины удалены),
откат транзакции, выдача uid старым записям при запуске.
Фаза 3 — лайк машины, закрепление в гараже, машины игрока, история экземпляра и периоды владения."""
import asyncio
from datetime import datetime, timezone

import pytest
from bson import ObjectId
from fastapi import HTTPException

import cars_data
import game_config as gc
import history_config as hc
import issuing
from history_fakes import FakeDB
from routes import admin as admin_route
from routes import cars as cars_route
from routes import garage as garage_route
from routes import history as history_route
from routes import players as players_route
from services import blocks as blocks_service
from services import car_items, history
from services import likes as likes_service

ME, OTHER = 101, 202
T0 = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)


def run(coro):
    return asyncio.run(coro)


async def _noop(*_a, **_k):
    return None


@pytest.fixture
def cars():
    if not cars_data._loaded:
        cars_data.load()
    return cars_data.all_cars()[:3]


@pytest.fixture
def db(monkeypatch, cars):
    fake = FakeDB()
    fake.users.docs = [{"_id": ObjectId(), "telegram_id": uid, "nickname": f"P{uid}", "laurels": 10**9,
                        "xp": 0} for uid in (ME, OTHER)]
    fake.patch(monkeypatch, issuing, history, cars_route, admin_route, car_items, likes_service,
               garage_route, history_route, players_route, blocks_service)
    for mod in (cars_route, garage_route, history_route, players_route):
        monkeypatch.setattr(mod, "_rate_limit", lambda *a: None)
    monkeypatch.setattr(cars_route, "publish_balance", _noop)
    return fake


def buy(car_id, uid=ME):
    return run(cars_route.buy_car(cars_route.CarIn(car_id=car_id), {"id": uid}))


def sell(car_id, uid=ME):
    return run(cars_route.sell_car(cars_route.CarIn(car_id=car_id), {"id": uid}))


def _car(db, car_id, uid=ME):
    return next((g for g in db.garage.docs if g["user_id"] == uid and g["car_id"] == car_id), None)


def _events(db, etype=None):
    return [e for e in db.history_events.docs if etype is None or e["type"] == etype]


def _equip(db, car_id, uid=ME):
    """Номер на машине, машина в профиле и в защите дуэлей, лайк машины от другого игрока."""
    g = _car(db, car_id, uid)
    plate = {"_id": ObjectId(), "country": "RU", "key": f"A{car_id:03d}BC77", "display": "A 001 BC 77",
             "rarity": "rare", "owner_id": uid, "installed_on": car_id}
    db.plates.docs.append(plate)
    g["plate_id"] = plate["_id"]
    g["likes"] = 1
    user = next(u for u in db.users.docs if u["telegram_id"] == uid)
    user.update({"profile_car_id": car_id, "profile_car_view": "rear", "duel_car_id": car_id})
    db.likes.docs.append({"_id": ObjectId(), "user_id": OTHER, "kind": "car", "target": g["uid"],
                          "created_at": T0})
    return plate, user


def _assert_ended(db, car_id, plate, user, uid_item):
    assert _car(db, car_id) is None
    p = next(x for x in db.plates.docs if x["_id"] == plate["_id"])
    assert "installed_on" not in p and p["owner_id"] == ME            # номер на складе владельца
    assert "profile_car_id" not in user and "profile_car_view" not in user
    assert "duel_car_id" not in user
    assert not [lk for lk in db.likes.docs if lk["kind"] == "car" and lk["target"] == uid_item]


# ---------- uid ----------
def test_uid_format():
    uids = {car_items.new_uid() for _ in range(200)}
    assert len(uids) == 200 and all(car_items.is_uid(u) for u in uids)
    assert not car_items.is_uid("ABCDEFGHIJ") and not car_items.is_uid("abc") and not car_items.is_uid(None)
    assert not car_items.is_uid("abcdefgh18")   # 1 и 8 не входят в base32


def test_buy_gives_uid_and_event_has_item_key(db, cars):
    car = cars[0]
    buy(car["car_id"])
    g = _car(db, car["car_id"])
    assert car_items.is_uid(g["uid"])
    ev = _events(db, history.CAR_BOUGHT)[0]
    assert ev["objects"][0]["uid"] == g["uid"]
    assert ev["object_keys"] == [history.car_key(car["car_id"]), history.car_item_key(g["uid"])]
    assert db.transactions.docs[0]["meta"]["uid"] == g["uid"]


def test_rebuy_after_sell_is_a_new_car(db, cars):
    car_id = cars[0]["car_id"]
    buy(car_id)
    first = _car(db, car_id)["uid"]
    sell(car_id)
    buy(car_id)
    second = _car(db, car_id)["uid"]
    assert first != second
    sold = _events(db, history.CAR_SOLD)[0]
    assert history.car_item_key(first) in sold["object_keys"]
    assert history.car_item_key(second) not in sold["object_keys"]


# ---------- продажа магазину ----------
def test_sell_ends_car_life(db, cars):
    car_id = cars[0]["car_id"]
    buy(car_id)
    uid_item = _car(db, car_id)["uid"]
    plate, user = _equip(db, car_id)
    out = sell(car_id)
    assert out["released_plate"]["id"] == f"RU:{plate['key']}"
    _assert_ended(db, car_id, plate, user, uid_item)
    ev = _events(db, history.CAR_SOLD)[0]
    assert ev["objects"][0]["uid"] == uid_item and ev["from_id"] == ME and ev["to_id"] is None


def test_sell_keeps_other_cars_likes(db, cars):
    a, b = cars[0]["car_id"], cars[1]["car_id"]
    buy(a), buy(b)
    keep = _car(db, b)["uid"]
    _equip(db, a)
    db.likes.docs.append({"_id": ObjectId(), "user_id": OTHER, "kind": "car", "target": keep, "created_at": T0})
    sell(a)
    assert [lk["target"] for lk in db.likes.docs if lk["kind"] == "car"] == [keep]


def test_old_car_without_uid_still_sells(db, cars):
    car_id = cars[0]["car_id"]
    db.garage.docs.append({"_id": ObjectId(), "user_id": ME, "car_id": car_id, "plate_id": None,
                           "price_paid": 100})
    sell(car_id)
    ev = _events(db, history.CAR_SOLD)[0]
    assert "uid" not in ev["objects"][0] and ev["object_keys"] == [history.car_key(car_id)]


# ---------- админ ----------
def test_admin_grant_gives_uids_and_events(db, cars):
    run(admin_route.admin_car_grant(admin_route.CarsIn(car_id="all"), ME))
    mine = [g for g in db.garage.docs if g["user_id"] == ME]
    assert len(mine) == len(cars_data.all_cars())
    assert len({g["uid"] for g in mine}) == len(mine) and all(car_items.is_uid(g["uid"]) for g in mine)
    evs = _events(db, history.CAR_GRANTED)
    assert len(evs) == len(mine)
    assert all(e["source"] == "admin" and e["from_id"] is None and e["to_id"] == ME for e in evs)
    by_uid = {g["uid"]: g for g in mine}
    for e in evs:
        g = by_uid[e["objects"][0]["uid"]]
        assert e["ref"] == {"coll": "garage", "id": g["_id"]}
        assert history.car_item_key(g["uid"]) in e["object_keys"]
    # повтор: уже имеющиеся пропускаются, новых событий нет
    run(admin_route.admin_car_grant(admin_route.CarsIn(car_id="all"), ME))
    assert len(_events(db, history.CAR_GRANTED)) == len(mine)


def test_admin_remove_behaves_like_sell(db, cars):
    car_id = cars[0]["car_id"]
    run(admin_route.admin_car_grant(admin_route.CarsIn(car_id=car_id), ME))
    uid_item = _car(db, car_id)["uid"]
    plate, user = _equip(db, car_id)
    laurels = user["laurels"]
    out = run(admin_route.admin_car_remove(admin_route.CarsIn(car_id=car_id), ME))
    assert out["removed"] == 1
    _assert_ended(db, car_id, plate, user, uid_item)
    assert user["laurels"] == laurels                                   # лавры не начисляются
    ev = _events(db, history.CAR_REMOVED)[0]
    assert ev["source"] == "admin" and ev["from_id"] == ME and ev["to_id"] is None
    assert ev["objects"][0]["uid"] == uid_item and history.car_item_key(uid_item) in ev["object_keys"]


def test_admin_remove_all(db, cars):
    for c in cars:
        buy(c["car_id"])
    uids = {_car(db, c["car_id"])["uid"] for c in cars}
    for u in uids:
        db.likes.docs.append({"_id": ObjectId(), "user_id": OTHER, "kind": "car", "target": u, "created_at": T0})
    buy(cars[0]["car_id"], uid=OTHER)
    out = run(admin_route.admin_car_remove(admin_route.CarsIn(car_id="all"), ME))
    assert out["removed"] == len(cars)
    assert [g["user_id"] for g in db.garage.docs] == [OTHER]           # чужая машина цела
    assert {e["objects"][0]["uid"] for e in _events(db, history.CAR_REMOVED)} == uids
    assert not [lk for lk in db.likes.docs if lk["target"] in uids]


# ---------- откат транзакции ----------
@pytest.mark.parametrize("action", ["buy", "sell", "grant", "remove"])
def test_rollback_leaves_nothing(db, cars, action):
    car_id = cars[0]["car_id"]
    if action in ("sell", "remove"):
        buy(car_id)
        _equip(db, car_id)
    before = {n: [dict(d) for d in c.docs] for n, c in db.colls.items()}
    db.fail_commit = True
    with pytest.raises(RuntimeError):
        if action == "buy":
            buy(car_id)
        elif action == "sell":
            sell(car_id)
        elif action == "grant":
            run(admin_route.admin_car_grant(admin_route.CarsIn(car_id=car_id), ME))
        else:
            run(admin_route.admin_car_remove(admin_route.CarsIn(car_id=car_id), ME))
    after = {n: [dict(d) for d in c.docs] for n, c in db.colls.items()}
    assert after == before


# ---------- служебное ----------
def test_end_car_and_drop_likes_require_session():
    with pytest.raises(RuntimeError):
        run(car_items.end_car(None, ME, {"car_id": 1}))
    with pytest.raises(RuntimeError):
        run(likes_service.drop_car_likes(None, ["abcdefghij"]))


def test_fill_missing_uids_idempotent_and_survives_errors(db, monkeypatch):
    keep = "abcdefghij"
    db.garage.docs = [
        {"_id": ObjectId(), "user_id": ME, "car_id": 1},
        {"_id": ObjectId(), "user_id": ME, "car_id": 2, "uid": keep},
        {"_id": ObjectId(), "user_id": OTHER, "car_id": 1},
        {"_id": ObjectId(), "user_id": OTHER, "car_id": 2},
    ]
    bad = db.garage.docs[2]["_id"]
    orig = db.garage.update_one

    async def flaky(flt, upd, session=None, upsert=False):
        if flt.get("_id") == bad:
            raise RuntimeError("сбой записи (тест)")
        return await orig(flt, upd, session=session)

    monkeypatch.setattr(db.garage, "update_one", flaky)
    assert run(car_items.fill_missing_uids()) == 2          # сбой одной записи не мешает остальным
    assert db.garage.docs[1]["uid"] == keep
    assert car_items.is_uid(db.garage.docs[0]["uid"]) and car_items.is_uid(db.garage.docs[3]["uid"])
    assert "uid" not in db.garage.docs[2]
    monkeypatch.setattr(db.garage, "update_one", orig)
    first = db.garage.docs[0]["uid"]
    assert run(car_items.fill_missing_uids()) == 1          # повтор: только оставшаяся без uid
    assert db.garage.docs[0]["uid"] == first and car_items.is_uid(db.garage.docs[2]["uid"])
    assert run(car_items.fill_missing_uids()) == 0
    assert not db.history_events.docs                        # событий для старых машин нет


# ================= Фаза 3 =================
def like(target, liked=True, uid=OTHER):
    return run(players_route.set_like(players_route.LikeIn(kind="car", target=target, liked=liked),
                                      {"id": uid}))


def pin(item_uid, pinned=True, uid=ME):
    return run(garage_route.pin_car(garage_route.CarPinIn(uid=item_uid, pinned=pinned), {"id": uid}))


def cars_of(owner, uid=OTHER):
    return run(players_route.player_cars(owner, {"id": uid}))


def owners(item_uid, uid=ME, cursor=None, limit=20):
    return run(history_route.car_item_owners(item_uid, limit=limit, cursor=cursor, tg={"id": uid}))


def _status(fn):
    with pytest.raises(HTTPException) as e:
        fn()
    return e.value.status_code, e.value.detail


# ---------- лайки ----------
def test_like_car_set_unset_and_errors(db, cars):
    car_id = cars[0]["car_id"]
    buy(car_id)
    item = _car(db, car_id)["uid"]
    assert like(item) == {"kind": "car", "target": item, "liked": True, "likes": 1}
    assert like(item)["likes"] == 1                                       # повтор безопасен
    assert _car(db, car_id)["likes"] == 1
    assert like(item, liked=False) == {"kind": "car", "target": item, "liked": False, "likes": 0}
    assert "likes" not in _car(db, car_id)                                # при нуле поле удаляется
    assert _status(lambda: like(item, uid=ME)) == (400, players_route.ERR_SELF_CAR)
    assert _status(lambda: like("not-a-uid"))[0] == 400
    assert _status(lambda: like("abcdefghij")) == (404, players_route.ERR_CAR)


def test_like_car_blocked_both_ways(db, cars):
    car_id = cars[0]["car_id"]
    buy(car_id)
    item = _car(db, car_id)["uid"]
    like(item)
    db.blocks.docs.append({"_id": ObjectId(), "blocker_id": ME, "blocked_id": OTHER})
    assert like(item, liked=False)["liked"] is False                    # снять можно всегда
    assert _status(lambda: like(item)) == (403, players_route.ERR_BLOCKED_BY_THEM)
    db.blocks.docs = [{"_id": ObjectId(), "blocker_id": OTHER, "blocked_id": ME}]
    assert _status(lambda: like(item)) == (403, players_route.ERR_BLOCKED_BY_ME)


# ---------- закрепление ----------
def test_pin_order_limit_and_errors(db):
    all_cars = cars_data.all_cars()[:gc.GARAGE_PIN_LIMIT + 2]
    for i, c in enumerate(all_cars):
        buy(c["car_id"])
        _car(db, c["car_id"])["bought_at"] = T0.replace(day=1 + i)        # старые ниже
    uids = [_car(db, c["car_id"])["uid"] for c in all_cars]
    out = pin(uids[0])
    assert out == {"ok": True, "uid": uids[0], "pinned": True, "pinned_count": 1,
                   "pin_limit": gc.GARAGE_PIN_LIMIT}
    garage = run(garage_route.my_garage({"id": ME}))
    assert garage["items"][0]["uid"] == uids[0] and garage["items"][0]["pinned"] is True
    assert [it["uid"] for it in garage["items"][1:]] == list(reversed(uids[1:]))
    assert all({"uid", "pinned", "likes", "car", "plate", "price_paid"} <= set(it) for it in garage["items"])
    for u in uids[1:gc.GARAGE_PIN_LIMIT]:
        pin(u)
    code, detail = _status(lambda: pin(uids[-1]))
    assert code == 409 and str(gc.GARAGE_PIN_LIMIT) in detail
    assert pin(uids[0])["pinned_count"] == gc.GARAGE_PIN_LIMIT            # повтор не считается
    assert pin(uids[0], pinned=False)["pinned_count"] == gc.GARAGE_PIN_LIMIT - 1
    assert pin(uids[-1])["pinned_count"] == gc.GARAGE_PIN_LIMIT
    assert _status(lambda: pin(uids[0], uid=OTHER))[0] == 404             # чужая машина


def test_sold_pinned_car_frees_pin_slot(db, cars):
    buy(cars[0]["car_id"])
    pin(_car(db, cars[0]["car_id"])["uid"])
    sell(cars[0]["car_id"])
    buy(cars[0]["car_id"])
    assert _car(db, cars[0]["car_id"]).get("pinned_at") is None           # новая машина не закреплена


# ---------- машины игрока ----------
def test_player_cars_fields_and_order(db, cars):
    a, b, c = (x["car_id"] for x in cars)
    for i, car_id in enumerate((a, b, c)):
        buy(car_id)
        _car(db, car_id)["bought_at"] = T0.replace(day=1 + i)
    plate, user = _equip(db, b)                     # номер на b, b в профиле, лайк от OTHER
    pin(_car(db, a)["uid"])
    out = cars_of(ME)
    assert out["is_me"] is False and out["total"] == 3 and out["pin_limit"] == gc.GARAGE_PIN_LIMIT
    assert [it["car_id"] for it in out["items"]] == [a, c, b]             # закреплённая первой
    first, _, with_plate = out["items"]
    assert first["pinned"] is True and first["plate"] is None and first["in_profile"] is False
    assert first["profile_car_view"] is None
    assert with_plate["plate"]["id"] == f"RU:{plate['key']}"
    assert with_plate["in_profile"] is True and with_plate["profile_car_view"] == "rear"
    assert with_plate["likes"] == 1 and with_plate["liked_by_me"] is True
    assert with_plate["car"]["car_id"] == b and with_plate["title"] == cars[1]["title"]
    assert set(with_plate) == {"uid", "car_id", "title", "tier", "car", "plate", "pinned", "likes",
                               "liked_by_me", "in_profile", "profile_car_view",
                               "on_market", "market_price", "market_listing_id"}   # шаг 18Б
    mine = cars_of(ME, uid=ME)
    assert mine["is_me"] is True and not any(it["liked_by_me"] for it in mine["items"])
    assert _status(lambda: cars_of(999))[0] == 404
    assert cars_of(OTHER)["items"] == []


# ---------- история экземпляра ----------
def test_car_item_events_and_model_history(db, cars):
    car_id = cars[0]["car_id"]
    buy(car_id)
    item = _car(db, car_id)["uid"]
    sell(car_id)
    buy(car_id)                                                          # новая машина той же модели
    ev = run(history_route.car_item_history(item, limit=20, cursor=None, tg={"id": ME}))
    assert [e["type"] for e in ev["items"]] == [history.CAR_SOLD, history.CAR_BOUGHT]
    assert all(e["objects"][0]["uid"] == item for e in ev["items"])
    model = run(history_route.car_history(car_id, limit=20, cursor=None, tg={"id": ME}))
    assert len(model["items"]) == 3                                      # модель: обе машины
    assert _status(lambda: run(history_route.car_item_history("bad", limit=20, cursor=None,
                                                              tg={"id": ME})))[0] == 400
    assert _status(lambda: run(history_route.car_item_history("abcdefghij", limit=20, cursor=None,
                                                              tg={"id": ME})))[0] == 404


def test_owners_shop_then_sold(db, cars):
    car = cars[0]
    buy(car["car_id"])
    item = _car(db, car["car_id"])["uid"]
    live = owners(item, uid=OTHER)
    assert live["car"] == {"uid": item, "car_id": car["car_id"], "title": car["title"], "tier": car["tier"]}
    assert live["current"]["state"] == "garage" and live["current"]["owner"]["id"] == ME
    assert live["owners_count"] == 1 and live["periods_count"] == 1 and live["earlier_unknown"] is False
    p = live["items"][0]
    assert p["owner"]["id"] == ME and p["to"] is None
    assert p["how"] == {"kind": "shop", "price": car["price"], "giver": None}
    assert "T" in p["from"] and p["from"].endswith("+00:00")              # полный момент с поясом
    sell(car["car_id"])
    gone = owners(item)
    assert gone["current"] == {"state": "gone", "owner": None}
    assert gone["items"][0]["to"] is not None and gone["car"]["title"] == car["title"]


def test_owners_admin_grant_and_remove(db, cars):
    car_id = cars[0]["car_id"]
    run(admin_route.admin_car_grant(admin_route.CarsIn(car_id=car_id), ME))
    item = _car(db, car_id)["uid"]
    assert owners(item)["items"][0]["how"]["kind"] == "admin"
    run(admin_route.admin_car_remove(admin_route.CarsIn(car_id=car_id), ME))
    out = owners(item)
    assert out["current"]["state"] == "gone" and out["items"][0]["to"] is not None


def test_owners_price_visibility(db, cars, monkeypatch):
    buy(cars[0]["car_id"])
    item = _car(db, cars[0]["car_id"])["uid"]
    monkeypatch.setattr(hc, "PRICE_VISIBILITY", hc.PRICE_VISIBLE_PARTICIPANTS)
    assert owners(item, uid=ME)["items"][0]["how"]["price"] == cars[0]["price"]
    assert owners(item, uid=OTHER)["items"][0]["how"]["price"] is None
    monkeypatch.setattr(hc, "PRICE_VISIBILITY", hc.PRICE_VISIBLE_NONE)
    assert owners(item, uid=ME)["items"][0]["how"]["price"] is None


def test_owners_old_car_without_events(db, cars):
    db.garage.docs.append({"_id": ObjectId(), "user_id": ME, "car_id": cars[0]["car_id"], "plate_id": None,
                           "price_paid": 100, "bought_at": T0})
    run(car_items.fill_missing_uids())
    item = db.garage.docs[0]["uid"]
    out = owners(item)
    assert out["earlier_unknown"] is True and out["periods_count"] == 1
    assert out["items"][0] == {"owner": out["items"][0]["owner"], "from": None, "to": None,
                               "how": {"kind": None, "price": None, "giver": None}}
    assert out["items"][0]["owner"]["id"] == ME
    assert _status(lambda: owners(item, cursor="-1"))[0] == 400
