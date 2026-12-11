"""Интеграционные сценарии с настоящей MongoDB и транзакциями (шаг 19). Запуск — docs/preview.md.

Каждый тест — своя временная база nomera_it_*, удаляется в конце (см. _harness.py)."""
import pytest

import car_config as cc
import cars_data
import db
import market_rules as mr
from issuing import issue_plate, public_plate_id
from services import history

from ._harness import check_db_name, run

A, B = 910_000_001, 910_000_002


def _cheapest_car() -> dict:
    if not cars_data._loaded:
        cars_data.load()
    return min(cars_data.all_cars(), key=lambda c: (c["price"], c["car_id"]))


def test_db_name_guard():
    assert check_db_name("nomera_it_abc") == "nomera_it_abc"
    for bad in ("nomer_club", "nomera_it_", "prod_nomera_it_x", "", None):
        with pytest.raises(RuntimeError):
            check_db_name(bad)


def test_shop_buy_and_sell_car():
    async def body(player):
        a = player(A)
        await a.register("it_alice", 100_000)
        car = _cheapest_car()
        res = await a.call("POST", "/api/cars/buy", {"car_id": car["car_id"]})
        assert res["laurels"] == 100_000 - car["price"] == await a.laurels()
        doc = await db.get_garage().find_one({"user_id": A, "car_id": car["car_id"]})
        assert doc and doc["uid"]
        await a.call("POST", "/api/cars/buy", {"car_id": car["car_id"]}, expect=409)   # вторая копия

        res = await a.call("POST", "/api/cars/sell", {"car_id": car["car_id"]})
        assert await a.laurels() == 100_000 - car["price"] + cc.sell_payout(car["price"])
        assert await db.get_garage().count_documents({"user_id": A}) == 0
        kinds = [e["type"] async for e in db.get_history_events().find({}, {"type": 1}).sort("created_at", 1)]
        assert kinds == [history.CAR_BOUGHT, history.CAR_SOLD]
    run(body)


def test_car_market_sale_between_players():
    async def body(player):
        a, b = player(A), player(B)
        await a.register("it_seller", 100_000)
        await b.register("it_buyer", 100_000)
        car = _cheapest_car()
        await a.call("POST", "/api/cars/buy", {"car_id": car["car_id"]})
        item = await db.get_garage().find_one({"user_id": A, "car_id": car["car_id"]})
        seller_before = await a.laurels()

        price = 5_000
        listed = await a.call("POST", "/api/market/cars/list", {"uid": item["uid"], "price": price})
        lid = listed["listing"]["id"]
        await a.call("POST", "/api/cars/sell", {"car_id": car["car_id"]}, expect=409)   # выставлена — магазину нельзя
        await b.call("POST", "/api/market/cars/buy", {"listing_id": lid})

        assert await b.laurels() == 100_000 - price
        assert await a.laurels() == seller_before + price - mr.calc_fee(price)
        moved = await db.get_garage().find_one({"uid": item["uid"]})
        assert moved["user_id"] == B and "listing_id" not in moved
        await b.call("POST", "/api/market/cars/buy", {"listing_id": lid}, expect=409)   # второй раз не купить
    run(body)


def test_plate_market_buy():
    async def body(player):
        a, b = player(A), player(B)
        await a.register("it_pseller", 0)
        await b.register("it_pbuyer", 10_000)
        plate = await issue_plate("RU", "common", A, source="it")
        price = 1_000
        listed = await a.call("POST", "/api/market/list",
                              {"country": "RU", "plate_display": plate["display"], "price": price})
        lid = listed["listing"]["id"]
        await b.call("POST", "/api/market/buy", {"listing_id": lid})

        doc = await db.get_plates().find_one({"country": "RU", "key": plate["key"]})
        assert doc["owner_id"] == B and not doc.get("listed")
        assert await b.laurels() == 10_000 - price
        assert await a.laurels() == price - mr.calc_fee(price)
        await b.call("POST", "/api/market/buy", {"listing_id": lid}, expect=409)
    run(body)


def test_trade_plates_and_laurels():
    async def body(player):
        a, b = player(A), player(B)
        await a.register("it_tradera", 1_000)
        await b.register("it_traderb", 1_000)
        pa = await issue_plate("RU", "common", A, source="it")
        pb = await issue_plate("RU", "common", B, source="it")
        res = await a.call("POST", "/api/trades/create", {
            "to_id": B, "give": [public_plate_id(pa)], "want": [public_plate_id(pb)],
            "give_laurels": 100, "want_laurels": 0})
        await b.call("POST", f"/api/trades/{res['trade']['id']}/accept")

        assert (await db.get_plates().find_one({"key": pa["key"], "country": "RU"}))["owner_id"] == B
        assert (await db.get_plates().find_one({"key": pb["key"], "country": "RU"}))["owner_id"] == A
        assert await a.laurels() == 900 and await b.laurels() == 1_100
        await b.call("POST", f"/api/trades/{res['trade']['id']}/accept", expect=409)
    run(body)


def test_rollback_when_tx_fails_midway(monkeypatch):
    """Сбой внутри транзакции покупки (после списания лавров и вставки в гараж) откатывает всё."""
    async def body(player):
        a = player(A)
        await a.register("it_rollback", 100_000)
        car = _cheapest_car()

        async def boom(*args, **kwargs):
            raise RuntimeError("сбой журнала (тест отката)")
        monkeypatch.setattr(history, "record", boom)
        with pytest.raises(RuntimeError):
            await a.http.post("/api/cars/buy", json={"car_id": car["car_id"]})
        monkeypatch.undo()

        assert await a.laurels() == 100_000
        assert await db.get_garage().count_documents({"user_id": A}) == 0
        assert await db.get_transactions().count_documents({"user_id": A, "type": "car_buy"}) == 0
        assert await db.get_history_events().count_documents({}) == 0
        # после отката обычная покупка проходит
        await a.call("POST", "/api/cars/buy", {"car_id": car["car_id"]})
    run(body)
