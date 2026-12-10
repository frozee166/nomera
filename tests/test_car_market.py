"""Шаг 18Б: рынок машин. Фаза 2 — выставление, снятие, покупка (сервисные функции).
Покупка меняет владельца той же записи гаража (uid, лайки и история остаются); номер с машины
остаётся у продавца; закрепление, профиль и защита дуэлей продавца снимаются; событие car_market;
откат транзакции; два покупателя одного лота; покупатель с такой же моделью; своя машина;
запрет продажи магазину выставленной машины; изъятие админом закрывает лот.
Фаза 3 — эндпоинты /api/market/cars/*, фильтры списка, «мои», уведомления продавцу (WS и бот),
отметка рынка в /api/players/{id}/cars и (шаг 18В) в GET /api/garage."""
import asyncio
from datetime import datetime, timezone

import pytest
from bson import ObjectId
from fastapi import HTTPException

import cars_data
import issuing
import market_rules as mr
from history_fakes import FakeDB
from routes import admin as admin_route
from routes import car_market
from routes import cars as cars_route
from routes import garage as garage_route
from routes import history as history_route
from routes import market as market_route
from routes import players as players_route
from services import car_items, history
from services import likes as likes_service

SELLER, BUYER, THIRD = 101, 202, 303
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
    fake.users.docs = [{"_id": ObjectId(), "telegram_id": uid, "nickname": f"P{uid}",
                        "laurels": 100_000, "xp": 0} for uid in (SELLER, BUYER, THIRD)]
    fake.patch(monkeypatch, issuing, history, cars_route, admin_route, car_items, likes_service,
               car_market, history_route, market_route, players_route, garage_route)
    monkeypatch.setattr(cars_route, "_rate_limit", lambda *a: None)
    monkeypatch.setattr(history_route, "_rate_limit", lambda *a: None)
    monkeypatch.setattr(cars_route, "publish_balance", _noop)
    monkeypatch.setattr(car_market, "_rate_limit", lambda *a: None)
    monkeypatch.setattr(players_route, "_rate_limit", lambda *a: None)
    return fake


def _user(db, uid):
    return next(u for u in db.users.docs if u["telegram_id"] == uid)


def _car(db, car_id, uid):
    return next((g for g in db.garage.docs if g["user_id"] == uid and g["car_id"] == car_id), None)


def _status(fn):
    with pytest.raises(HTTPException) as e:
        fn()
    return e.value.status_code, getattr(e.value, "code", None)


def shop_buy(car_id, uid=SELLER):
    return run(cars_route.buy_car(cars_route.CarIn(car_id=car_id), {"id": uid}))


def list_car(uid_item, price=1000, uid=SELLER):
    listing, _ = run(car_market.list_car(uid, uid_item, price))
    return listing


def buy(listing_id, uid=BUYER):
    return run(car_market.buy_car_listing(uid, listing_id))


@pytest.fixture
def equipped(db, cars):
    """У продавца машина: номер на ней, в профиле, в защите дуэлей, закреплена, лайк от THIRD."""
    car_id = cars[0]["car_id"]
    shop_buy(car_id)
    g = _car(db, car_id, SELLER)
    plate = {"_id": ObjectId(), "country": "RU", "key": "A001BC77", "display": "A 001 BC 77",
             "rarity": "rare", "owner_id": SELLER, "installed_on": car_id}
    db.plates.docs.append(plate)
    g.update({"plate_id": plate["_id"], "pinned_at": T0, "likes": 1})
    _user(db, SELLER).update({"profile_car_id": car_id, "profile_car_view": "rear",
                              "duel_car_id": car_id})
    db.likes.docs.append({"_id": ObjectId(), "user_id": THIRD, "kind": "car", "target": g["uid"],
                          "created_at": T0})
    return g, plate


# ---------- Выставление и снятие ----------
def test_list_marks_car_and_creates_listing(db, equipped):
    g, _ = equipped
    listing = list_car(g["uid"], 1500)
    assert g["listing_id"] == listing["_id"]
    doc = db.car_listings.docs[0]
    assert doc["status"] == "active" and doc["price"] == 1500 and doc["uid"] == g["uid"]
    assert doc["garage_id"] == g["_id"] and doc["seller_id"] == SELLER
    assert doc["title"] == cars_data.get_car(g["car_id"])["title"]
    # профиль, номер и закрепление при выставлении не меняются
    assert g["plate_id"] is not None and g["pinned_at"] == T0
    assert _user(db, SELLER)["profile_car_id"] == g["car_id"]


def test_list_twice_and_foreign_car(db, equipped):
    g, _ = equipped
    list_car(g["uid"])
    assert _status(lambda: list_car(g["uid"])) == (409, "already_listed")
    assert _status(lambda: list_car(g["uid"], uid=BUYER))[0] == 404
    assert _status(lambda: list_car("abcdefghij"))[0] == 404
    assert len(db.car_listings.docs) == 1


def test_list_limit(db, cars, monkeypatch):
    monkeypatch.setattr(mr, "listing_limit", lambda is_vip: 1)
    shop_buy(cars[0]["car_id"])
    shop_buy(cars[1]["car_id"])
    list_car(_car(db, cars[0]["car_id"], SELLER)["uid"])
    assert _status(lambda: list_car(_car(db, cars[1]["car_id"], SELLER)["uid"]))[0] == 400
    assert "listing_id" not in _car(db, cars[1]["car_id"], SELLER)


def test_cancel_listing(db, equipped):
    g, _ = equipped
    listing = list_car(g["uid"])
    assert _status(lambda: run(car_market.cancel_car_listing(BUYER, listing["_id"])))[0] == 403
    run(car_market.cancel_car_listing(SELLER, listing["_id"]))
    doc = db.car_listings.docs[0]
    assert doc["status"] == "cancelled" and doc["close_reason"] == "seller"
    assert "listing_id" not in _car(db, g["car_id"], SELLER)   # откат 403 подменил документы
    assert _status(lambda: run(car_market.cancel_car_listing(SELLER, listing["_id"])))[0] == 409
    assert _status(lambda: run(car_market.cancel_car_listing(SELLER, ObjectId())))[0] == 404
    list_car(g["uid"])   # снова можно выставить


# ---------- Покупка ----------
def test_buy_moves_same_record_and_clears_seller_side(db, equipped):
    g, plate = equipped
    uid_item, gid, price = g["uid"], g["_id"], 2000
    seller_before = _user(db, SELLER)["laurels"]
    listing = list_car(uid_item, price)
    res = buy(listing["_id"])

    fee = mr.calc_fee(price)
    assert res["price"] == price and res["fee"] == fee and res["payout"] == price - fee
    assert len(db.garage.docs) == 1                       # та же запись, не удаление + создание
    moved = db.garage.docs[0]
    assert moved["_id"] == gid and moved["uid"] == uid_item and moved["user_id"] == BUYER
    assert moved["plate_id"] is None
    assert "pinned_at" not in moved and "listing_id" not in moved
    assert moved["likes"] == 1                            # лайки остаются у машины
    assert [lk for lk in db.likes.docs if lk["kind"] == "car" and lk["target"] == uid_item]
    # номер остался у продавца на складе
    p = next(x for x in db.plates.docs if x["_id"] == plate["_id"])
    assert p["owner_id"] == SELLER and "installed_on" not in p
    assert res["released_plate"]["key"] == plate["key"]
    # профиль и защита дуэлей продавца сброшены
    seller = _user(db, SELLER)
    assert "profile_car_id" not in seller and "profile_car_view" not in seller
    assert "duel_car_id" not in seller
    # лавры: покупатель −price, продавец +payout, комиссия сгорает
    assert _user(db, BUYER)["laurels"] == 100_000 - price
    assert seller["laurels"] == seller_before + price - fee
    # лот закрыт
    doc = db.car_listings.docs[0]
    assert doc["status"] == "sold" and doc["buyer_id"] == BUYER and doc["fee"] == fee
    # журнал операций
    types = sorted(t["type"] for t in db.transactions.docs if t["type"].startswith("car_market"))
    assert types == ["car_market_buy", "car_market_sale"]


def test_buy_does_not_change_price_paid(db, equipped):
    g, _ = equipped
    paid = g["price_paid"]
    buy(list_car(g["uid"], 100_000)["_id"])
    assert db.garage.docs[0]["price_paid"] == paid   # выкуп магазином — от первой покупки


def test_buy_writes_car_market_event(db, equipped):
    g, _ = equipped
    price = 3000
    listing = list_car(g["uid"], price)
    buy(listing["_id"])
    ev = [e for e in db.history_events.docs if e["type"] == history.CAR_MARKET]
    assert len(ev) == 1
    e = ev[0]
    assert e["from_id"] == SELLER and e["to_id"] == BUYER
    assert e["price"]["amount"] == price and e["price"]["fee"] == mr.calc_fee(price)
    assert f"car:{g['car_id']}" in e["object_keys"] and f"car-item:{g['uid']}" in e["object_keys"]
    assert e["objects"][0]["uid"] == g["uid"]
    assert e["ref"] == {"coll": "car_listings", "id": listing["_id"]}
    assert e["created_at"].tzinfo is not None


def test_buy_buyer_first_car_goes_to_profile(db, equipped):
    g, _ = equipped
    buy(list_car(g["uid"])["_id"])
    buyer = _user(db, BUYER)
    assert buyer["profile_car_id"] == g["car_id"] and buyer["profile_car_view"] == "front"


def test_buy_not_first_car_keeps_buyer_profile(db, equipped, cars):
    g, _ = equipped
    shop_buy(cars[1]["car_id"], uid=BUYER)
    _user(db, BUYER)["profile_car_id"] = cars[1]["car_id"]
    buy(list_car(g["uid"])["_id"])
    assert _user(db, BUYER)["profile_car_id"] == cars[1]["car_id"]


def test_buy_same_model_refused(db, equipped):
    g, plate = equipped
    shop_buy(g["car_id"], uid=BUYER)
    listing = list_car(g["uid"])
    laurels = _user(db, BUYER)["laurels"]
    assert _status(lambda: buy(listing["_id"])) == (409, "same_model")
    assert db.car_listings.docs[0]["status"] == "active"           # откат: лот жив
    assert _car(db, g["car_id"], SELLER)["listing_id"] == listing["_id"]
    assert _user(db, BUYER)["laurels"] == laurels


def test_buy_own_listing_refused(db, equipped):
    g, _ = equipped
    listing = list_car(g["uid"])
    assert _status(lambda: buy(listing["_id"], uid=SELLER)) == (400, "own_listing")
    assert db.car_listings.docs[0]["status"] == "active"


def test_buy_not_enough_laurels(db, equipped):
    g, _ = equipped
    listing = list_car(g["uid"], 5000)
    _user(db, BUYER)["laurels"] = 4999
    assert _status(lambda: buy(listing["_id"])) == (400, "not_enough_laurels")
    assert db.car_listings.docs[0]["status"] == "active"
    assert _car(db, g["car_id"], SELLER) is not None
    assert not [e for e in db.history_events.docs if e["type"] == history.CAR_MARKET]


def test_buy_cancelled_listing_is_gone(db, equipped):
    g, _ = equipped
    listing = list_car(g["uid"])
    run(car_market.cancel_car_listing(SELLER, listing["_id"]))
    assert _status(lambda: buy(listing["_id"])) == (409, "gone")


def test_two_buyers_one_wins(db, equipped):
    g, _ = equipped
    listing = list_car(g["uid"], 1000)

    async def both():
        return await asyncio.gather(car_market.buy_car_listing(BUYER, listing["_id"]),
                                    car_market.buy_car_listing(THIRD, listing["_id"]),
                                    return_exceptions=True)

    results = asyncio.run(both())
    ok = [r for r in results if isinstance(r, dict)]
    errs = [r for r in results if isinstance(r, HTTPException)]
    assert len(ok) == 1 and len(errs) == 1
    assert errs[0].status_code == 409 and errs[0].code == "gone"
    winner = ok[0]["listing"]["buyer_id"]
    loser = THIRD if winner == BUYER else BUYER
    assert db.garage.docs[0]["user_id"] == winner
    assert _user(db, loser)["laurels"] == 100_000
    assert len([e for e in db.history_events.docs if e["type"] == history.CAR_MARKET]) == 1


@pytest.mark.parametrize("action", ["list", "cancel", "buy"])
def test_rollback_leaves_nothing(db, equipped, action):
    g, plate = equipped
    listing = list_car(g["uid"]) if action != "list" else None
    before = {n: [dict(d) for d in c.docs] for n, c in db.colls.items()}
    db.fail_commit = True
    with pytest.raises(RuntimeError):
        if action == "list":
            list_car(g["uid"])
        elif action == "cancel":
            run(car_market.cancel_car_listing(SELLER, listing["_id"]))
        else:
            buy(listing["_id"])
    after = {n: [dict(d) for d in c.docs] for n, c in db.colls.items()}
    assert after == before


# ---------- Связь с магазином и админкой ----------
def test_shop_sell_refused_while_listed(db, equipped):
    g, _ = equipped
    listing = list_car(g["uid"])
    code, _ = _status(lambda: run(cars_route.sell_car(cars_route.CarIn(car_id=g["car_id"]),
                                                      {"id": SELLER})))
    assert code == 409
    assert _car(db, g["car_id"], SELLER) is not None
    run(car_market.cancel_car_listing(SELLER, listing["_id"]))
    run(cars_route.sell_car(cars_route.CarIn(car_id=g["car_id"]), {"id": SELLER}))
    assert _car(db, g["car_id"], SELLER) is None


def test_admin_remove_closes_listing(db, equipped, monkeypatch):
    g, _ = equipped
    listing = list_car(g["uid"])
    run(car_items_end(db, g))
    doc = db.car_listings.docs[0]
    assert doc["status"] == "cancelled" and doc["close_reason"] == "removed"
    assert _status(lambda: buy(listing["_id"])) == (409, "gone")


async def car_items_end(db, g):
    """Как изъятие админом: удаление записи и end_car в одной транзакции."""
    async def tx(session):
        doc = await db.garage.find_one_and_delete({"_id": g["_id"]}, session=session)
        await car_items.end_car(session, SELLER, doc)
    await db.run_tx(tx)


def test_bought_car_can_be_resold(db, equipped, cars):
    g, _ = equipped
    buy(list_car(g["uid"], 1000)["_id"])
    moved = db.garage.docs[0]
    listing, _ = run(car_market.list_car(BUYER, moved["uid"], 1200))
    run(car_market.buy_car_listing(THIRD, listing["_id"]))
    assert db.garage.docs[0]["user_id"] == THIRD and db.garage.docs[0]["uid"] == g["uid"]
    assert len([e for e in db.history_events.docs if e["type"] == history.CAR_MARKET]) == 2


# ---------- Периоды владения ----------
def test_owner_periods_market_kind(db, equipped):
    g, _ = equipped
    buy(list_car(g["uid"], 2500)["_id"])
    events = [e for e in db.history_events.docs if f"car-item:{g['uid']}" in e["object_keys"]]
    events.sort(key=lambda e: e["created_at"])
    periods, unknown = history.car_periods(events, db.garage.docs[0], viewer_id=SELLER, mode="all")
    assert [p["how"]["kind"] for p in periods] == ["shop", "market"]
    market = next(p for p in periods if p["how"]["kind"] == "market")
    assert market["owner_id"] == BUYER and market["how"]["price"] == 2500 and market["to"] is None
    shop = next(p for p in periods if p["how"]["kind"] == "shop")
    assert shop["owner_id"] == SELLER and shop["to"] is not None
    assert unknown is False


def test_owner_periods_old_car_without_events(db, equipped):
    g, _ = equipped
    db.history_events.docs.clear()   # старая машина: покупка в магазине без события
    buy(list_car(g["uid"])["_id"])
    events = [e for e in db.history_events.docs if f"car-item:{g['uid']}" in e["object_keys"]]
    periods, unknown = history.car_periods(events, db.garage.docs[0], viewer_id=None, mode="none")
    assert unknown is True and len(periods) == 1
    assert periods[0]["owner_id"] == BUYER
    assert periods[0]["how"] == {"kind": "market", "price": None, "giver_id": None}   # mode none


# ---------- Фаза 3: эндпоинты ----------
class _Bot:
    def __init__(self):
        self.sent = []

    async def send_message(self, chat_id, text):
        self.sent.append((chat_id, text))


class _Req:
    def __init__(self, bot):
        self.app = type("A", (), {})()
        self.app.state = type("S", (), {"bot": bot})()


@pytest.fixture
def events(monkeypatch):
    """Перехват уведомлений после коммита: WS balance, WS market_sold и фоновой задачи бота."""
    out = {"balance": [], "sold": [], "spawned": []}

    async def balance(uid, reason, laurels):
        out["balance"].append((uid, reason, laurels))

    async def sold(uid, car, price):
        out["sold"].append((uid, car, price))

    monkeypatch.setattr(car_market, "publish_balance", balance)
    monkeypatch.setattr(car_market, "publish_car_sold", sold)
    monkeypatch.setattr(car_market, "_spawn", lambda coro: out["spawned"].append(coro))
    return out


def api_list(uid_item, price, uid=SELLER):
    return run(car_market.market_cars_list(car_market.CarListIn(uid=uid_item, price=price), {"id": uid}))


def api_buy(listing_id, uid=BUYER, bot=None):
    return run(car_market.market_cars_buy(car_market.CarListingIdIn(listing_id=listing_id),
                                          _Req(bot), {"id": uid}))


def api_listings(uid=BUYER, **kw):
    params = dict(page=1, per_page=20, q=None, tier=None, car_id=None, sort="new",
                  min_price=None, max_price=None)
    params.update(kw)
    return run(car_market.market_cars_listings(**params, tg={"id": uid}))


def test_api_list_validates_and_returns_fee(db, equipped):
    g, _ = equipped
    assert _status(lambda: api_list("BAD", 100))[0] == 400
    assert _status(lambda: api_list(g["uid"], 0))[0] == 400
    assert _status(lambda: api_list(g["uid"], mr.MAX_PRICE + 1))[0] == 400
    res = api_list(g["uid"], 1000)
    assert res["fee"] == mr.calc_fee(1000) and res["payout"] == 1000 - res["fee"]
    item = res["listing"]
    assert item["uid"] == g["uid"] and item["is_mine"] is True and item["price"] == 1000
    assert item["car"]["car_id"] == g["car_id"] and item["seller_nickname"] == f"P{SELLER}"
    assert "garage_id" not in item and "plate" not in item and "price_paid" not in item


def test_api_buy_notifies_seller(db, equipped, events):
    g, _ = equipped
    lid = api_list(g["uid"], 2000)["listing"]["id"]
    bot = _Bot()
    res = api_buy(lid, bot=bot)
    fee = mr.calc_fee(2000)
    assert res["ok"] and res["price"] == 2000 and res["car"]["uid"] == g["uid"]
    assert res["laurels"] == 100_000 - 2000
    assert (BUYER, "car_market_buy", 100_000 - 2000) in events["balance"]
    assert any(b[0] == SELLER and b[1] == "car_market_sale" for b in events["balance"])
    assert events["sold"] == [(SELLER, {"uid": g["uid"], "car_id": g["car_id"],
                                        "title": cars_data.get_car(g["car_id"])["title"],
                                        "tier": cars_data.get_car(g["car_id"])["tier"]}, 2000)]
    assert len(events["spawned"]) == 1
    run(events["spawned"][0])
    chat, text = bot.sent[0]
    assert chat == SELLER and "машина" in text and "2000" in text and str(fee) in text


def test_api_buy_failure_sends_nothing(db, equipped, events):
    g, _ = equipped
    shop_buy(g["car_id"], uid=BUYER)
    lid = api_list(g["uid"], 2000)["listing"]["id"]
    assert _status(lambda: api_buy(lid, bot=_Bot())) == (409, "same_model")
    assert events == {"balance": [], "sold": [], "spawned": []}
    assert _status(lambda: api_buy("not-an-id"))[0] == 400


def test_api_cancel(db, equipped):
    g, _ = equipped
    lid = api_list(g["uid"], 500)["listing"]["id"]
    res = run(car_market.market_cars_cancel(car_market.CarListingIdIn(listing_id=lid), {"id": SELLER}))
    assert res == {"ok": True, "listing_id": lid, "uid": g["uid"]}
    assert api_listings()["total"] == 0


def test_api_listings_filters_and_sorts(db, cars):
    for i, c in enumerate(cars):
        shop_buy(c["car_id"])
        api_list(_car(db, c["car_id"], SELLER)["uid"], 1000 * (i + 1))
    res = api_listings()
    assert res["total"] == 3 and res["laurels"] == 100_000 and res["pages"] == 1
    assert [x["price"] for x in api_listings(sort="price_asc")["items"]] == [1000, 2000, 3000]
    assert [x["price"] for x in api_listings(sort="price_desc")["items"]] == [3000, 2000, 1000]
    tiers = [x["tier"] for x in api_listings(sort="tier")["items"]]
    assert tiers == sorted(tiers, reverse=True)
    assert [x["price"] for x in api_listings(min_price=1500, max_price=2500)["items"]] == [2000]
    assert api_listings(car_id=cars[0]["car_id"])["items"][0]["car_id"] == cars[0]["car_id"]
    t = cars[1]["tier"]
    assert all(x["tier"] == t for x in api_listings(tier=t)["items"])
    word = cars[2]["title"].split()[0].upper()
    found = api_listings(q=word)["items"]
    assert found and all(word.lower() in x["title"].lower() for x in found)
    assert api_listings(per_page=2)["pages"] == 2 and len(api_listings(per_page=2, page=2)["items"]) == 1
    assert _status(lambda: api_listings(sort="rarity"))[0] == 400
    assert _status(lambda: api_listings(min_price=10, max_price=5))[0] == 400


def test_api_my(db, equipped, cars, events):
    g, _ = equipped
    shop_buy(cars[1]["car_id"])
    lid = api_list(g["uid"], 2000)["listing"]["id"]
    api_list(_car(db, cars[1]["car_id"], SELLER)["uid"], 700)
    api_buy(lid)
    my = run(car_market.market_cars_my({"id": SELLER}))
    assert my["active_count"] == 1 and my["listings"][0]["price"] == 700
    assert my["listings"][0]["fee"] == mr.calc_fee(700)
    assert my["limit"] == mr.listing_limit(False)
    sale = my["sales"][0]
    assert sale["uid"] == g["uid"] and sale["price"] == 2000 and sale["fee"] == mr.calc_fee(2000)
    assert sale["buyer_id"] == BUYER and sale["buyer_nickname"] == f"P{BUYER}" and sale["sold_at"]
    bought = run(car_market.market_cars_my({"id": BUYER}))["purchases"][0]
    assert bought["uid"] == g["uid"] and bought["seller_id"] == SELLER
    assert bought["seller_nickname"] == f"P{SELLER}"


def test_player_cars_market_flag(db, equipped, cars):
    g, _ = equipped
    shop_buy(cars[1]["car_id"])
    lid = api_list(g["uid"], 1234)["listing"]["id"]
    items = {x["uid"]: x for x in run(players_route.player_cars(SELLER, {"id": BUYER}))["items"]}
    lot = items[g["uid"]]
    assert lot["on_market"] is True and lot["market_price"] == 1234 and lot["market_listing_id"] == lid
    other = items[_car(db, cars[1]["car_id"], SELLER)["uid"]]
    assert other["on_market"] is False and other["market_price"] is None
    assert other["market_listing_id"] is None
    run(car_market.market_cars_cancel(car_market.CarListingIdIn(listing_id=lid), {"id": SELLER}))
    items = {x["uid"]: x for x in run(players_route.player_cars(SELLER, {"id": BUYER}))["items"]}
    assert items[g["uid"]]["on_market"] is False


def test_error_body_has_code():
    import json

    import main
    resp = run(main.http_error_handler(None, car_market.CodedHTTPException(409, "same_model", "текст")))
    assert resp.status_code == 409
    assert json.loads(resp.body) == {"error": "текст", "code": "same_model"}
    plain = run(main.http_error_handler(None, HTTPException(404, "нет")))
    assert json.loads(plain.body) == {"error": "нет"}   # прежние ответы не меняются


def test_garage_market_flag(db, equipped, cars):
    """Шаг 18В: GET /api/garage — те же поля рынка, что и в /api/players/{id}/cars."""
    g, _ = equipped
    shop_buy(cars[1]["car_id"])
    lid = api_list(g["uid"], 900)["listing"]["id"]
    items = {x["uid"]: x for x in run(garage_route.my_garage({"id": SELLER}))["items"]}
    lot = items[g["uid"]]
    assert lot["on_market"] is True and lot["market_price"] == 900 and lot["market_listing_id"] == lid
    other = items[_car(db, cars[1]["car_id"], SELLER)["uid"]]
    assert (other["on_market"], other["market_price"], other["market_listing_id"]) == (False, None, None)
    # прежние поля на месте
    assert {"car", "plate", "price_paid", "sell_price", "bought_at", "uid", "pinned", "likes"} <= set(lot)
    run(car_market.market_cars_cancel(car_market.CarListingIdIn(listing_id=lid), {"id": SELLER}))
    items = {x["uid"]: x for x in run(garage_route.my_garage({"id": SELLER}))["items"]}
    assert items[g["uid"]]["on_market"] is False
