"""Шаг 16, фаза 4: GET /api/history/plate/{id}/owners — периоды владения номером.

Периоды строятся по событиям текущей «жизни» номера; период продавца до первого события не
придумывается («Более ранняя история недоступна»); без событий — одна запись текущего владельца,
дата только для номеров, выданных игрой (created_at не считается датой перехода между игроками)."""
import asyncio
from datetime import datetime, timedelta, timezone

import pytest
from bson import ObjectId
from fastapi import HTTPException

import history_config as hc
import rarity as rr
from history_fakes import FakeDB
from routes import history as history_route
from services import history

A, B, C, D = 11, 22, 33, 44
T0 = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)
KEY = rr.normalize_text("A777BC77")
PID = f"RU:{KEY}"


def run(coro):
    return asyncio.run(coro)


def _plate(owner=A, source="spin", listed=False):
    return {"_id": ObjectId(), "country": "RU", "key": KEY, "display": "A 777 BC 77", "region": "77",
            "rarity": "epic", "owner_id": owner, "source": source, "listed": listed,
            "created_at": T0 - timedelta(days=30)}


@pytest.fixture
def db(monkeypatch):
    fake = FakeDB()
    fake.users.docs = [{"_id": ObjectId(), "telegram_id": uid, "nickname": f"P{uid}", "avatar": "car",
                        "xp": 0} for uid in (A, B, C, D)]
    fake.patch(monkeypatch, history, history_route)
    monkeypatch.setattr(history_route, "_rate_limit", lambda *a: None)
    return fake


def _add(db, etype, minutes, *, from_id=None, to_id=None, source=None, price=None, trade=None):
    obj = history.plate_obj(_plate())
    ev = history.build_event(etype, [obj], from_id=from_id, to_id=to_id, ref_coll="x", ref_id=ObjectId(),
                             source=source, price=price, trade=trade,
                             created_at=T0 + timedelta(minutes=minutes))
    db.history_events.docs.append({**ev, "_id": ObjectId()})


def _trade(give=True, want_other=False, gl=0, wl=0):
    me = history.plate_obj(_plate())
    other = {**me, "key": "OTHER1"}
    return {"trade_id": "t", "give": [me] if give else ([other] if want_other else []),
            "want": [] if give and not want_other else [me] if not give else [other],
            "give_laurels": gl, "want_laurels": wl}


def owners(viewer=A, limit=20, cursor=None):
    return run(history_route.plate_owners(PID, limit=limit, cursor=cursor, tg={"id": viewer}))


def test_single_owner_from_spin(db):
    db.plates.docs.append(_plate(owner=A))
    _add(db, history.PLATE_RECEIVED, 0, to_id=A, source="spin")
    out = owners()
    assert out["plate"]["id"] == PID and out["plate"]["region_name"] == "Москва"
    assert out["plate"]["note"] == "Три семёрки — во многих культурах символ удачи."   # шаг 18З
    assert out["current"]["state"] == "stash" and out["current"]["owner"]["id"] == A
    assert out["current"]["owner"]["is_me"] is True
    assert out["owners_count"] == 1 and out["periods_count"] == 1
    item = out["items"][0]
    assert item["owner"]["nickname"] == f"P{A}" and item["to"] is None
    assert item["from"] == T0.isoformat() and item["how"] == {"kind": "spin", "price": None, "giver": None}
    assert out["earlier_unknown"] is False and out["next_cursor"] is None


def test_many_owners_market_gift_trade(db, monkeypatch):
    monkeypatch.setattr(hc, "PRICE_VISIBILITY", hc.PRICE_VISIBLE_ALL)
    db.plates.docs.append(_plate(owner=A, listed=True))
    _add(db, history.PLATE_RECEIVED, 0, to_id=A, source="craft")
    _add(db, history.PLATE_MARKET, 10, from_id=A, to_id=B, price=history.price(500, fee=25))
    _add(db, history.PLATE_TRADE, 20, from_id=B, to_id=C, trade=_trade(give=True))          # подарок B -> C
    _add(db, history.PLATE_TRADE, 30, from_id=D, to_id=C, trade=_trade(give=False))         # C отдал в обмене D
    _add(db, history.PLATE_TRADE, 40, from_id=D, to_id=A, trade=_trade(give=True, gl=5))    # обмен D -> A
    out = owners(viewer=B)
    kinds = [(i["owner"]["id"], i["how"]["kind"]) for i in out["items"]]
    assert kinds == [(A, "trade"), (D, "trade"), (C, "gift"), (B, "market"), (A, "craft")]
    assert out["current"]["state"] == "market"
    assert out["owners_count"] == 4 and out["periods_count"] == 5
    gift = out["items"][2]
    assert gift["how"]["giver"]["id"] == B and gift["how"]["giver"]["nickname"] == f"P{B}"
    assert out["items"][3]["how"]["price"] == 500
    # периоды встык: конец одного = начало следующего; текущий — по настоящее время
    assert out["items"][0]["to"] is None
    assert out["items"][1]["to"] == out["items"][0]["from"]
    assert out["items"][4]["to"] == (T0 + timedelta(minutes=10)).isoformat()
    assert out["earlier_unknown"] is False
    assert "_id" not in str(out) and "actors" not in str(out)


@pytest.mark.parametrize("mode,viewer,visible", [
    (hc.PRICE_VISIBLE_NONE, A, False),
    (hc.PRICE_VISIBLE_PARTICIPANTS, C, False),
    (hc.PRICE_VISIBLE_PARTICIPANTS, B, True),
])
def test_market_price_follows_visibility(db, monkeypatch, mode, viewer, visible):
    monkeypatch.setattr(hc, "PRICE_VISIBILITY", mode)
    db.plates.docs.append(_plate(owner=B))
    _add(db, history.PLATE_RECEIVED, 0, to_id=A, source="spin")
    _add(db, history.PLATE_MARKET, 10, from_id=A, to_id=B, price=history.price(700, fee=35))
    assert owners(viewer=viewer)["items"][0]["how"]["price"] == (700 if visible else None)


def test_first_event_is_transfer_earlier_unknown(db):
    """Номер перешёл до 13Б: первое событие — продажа. Период продавца не придумываем."""
    db.plates.docs.append(_plate(owner=C))
    _add(db, history.PLATE_MARKET, 10, from_id=A, to_id=B, price=history.price(100, fee=5))
    _add(db, history.PLATE_TRADE, 20, from_id=B, to_id=C, trade=_trade(give=True))
    out = owners()
    assert [i["owner"]["id"] for i in out["items"]] == [C, B]   # продавца A нет
    assert out["owners_count"] == 2 and out["earlier_unknown"] is True


@pytest.mark.parametrize("source,dated,unknown", [
    ("spin", True, False), ("craft", True, False), ("upgrade", True, False),
    ("market", False, True), ("trade", False, True),
])
def test_no_events_fallback(db, source, dated, unknown):
    db.plates.docs.append(_plate(owner=B, source=source))
    out = owners()
    assert out["periods_count"] == 1 and out["owners_count"] == 1
    item = out["items"][0]
    assert item["owner"]["id"] == B and item["how"]["kind"] == source and item["to"] is None
    assert item["from"] == ((T0 - timedelta(days=30)).isoformat() if dated else None)
    assert out["earlier_unknown"] is unknown


def test_history_restarts_after_burn(db):
    db.plates.docs.append(_plate(owner=D))
    _add(db, history.PLATE_RECEIVED, 0, to_id=A, source="spin")
    _add(db, history.PLATE_MARKET, 5, from_id=A, to_id=B, price=history.price(1, fee=1))
    _add(db, history.PLATE_BURNED, 10, from_id=B)
    _add(db, history.PLATE_RECEIVED, 20, to_id=D, source="upgrade")
    out = owners()
    assert [(i["owner"]["id"], i["how"]["kind"]) for i in out["items"]] == [(D, "upgrade")]
    assert out["earlier_unknown"] is False


def test_pagination_cursor(db):
    db.plates.docs.append(_plate(owner=C))
    _add(db, history.PLATE_MARKET, 10, from_id=A, to_id=B, price=history.price(1, fee=1))
    _add(db, history.PLATE_MARKET, 20, from_id=B, to_id=C, price=history.price(1, fee=1))
    _add(db, history.PLATE_MARKET, 30, from_id=C, to_id=D, price=history.price(1, fee=1))
    db.plates.docs[0]["owner_id"] = D
    first = owners(limit=2)
    assert [i["owner"]["id"] for i in first["items"]] == [D, C]
    assert first["next_cursor"] and first["earlier_unknown"] is False   # строка — только в конце
    second = owners(limit=2, cursor=first["next_cursor"])
    assert [i["owner"]["id"] for i in second["items"]] == [B]
    assert second["next_cursor"] is None and second["earlier_unknown"] is True


def test_errors(db):
    with pytest.raises(HTTPException) as e:
        owners()
    assert e.value.status_code == 404
    db.plates.docs.append(_plate())
    for bad in ("x", "-1"):
        with pytest.raises(HTTPException) as e:
            owners(cursor=bad)
        assert e.value.status_code == 400
    with pytest.raises(HTTPException) as e:
        run(history_route.plate_owners("garbage", limit=20, cursor=None, tg={"id": A}))
    assert e.value.status_code == 400


# ---------- шаг 17В: точное время периодов ----------
def test_periods_have_full_timestamp_with_time_and_zone(db):
    db.plates.docs.append(_plate(owner=B))
    _add(db, history.PLATE_RECEIVED, 34, to_id=A, source="spin")            # 12:34 UTC
    _add(db, history.PLATE_MARKET, 21 * 60 + 12, from_id=A, to_id=B, price={"amount": 5, "currency": "laurels", "fee": 0})
    items = owners()["items"]
    closed, opened = items[1], items[0]
    assert closed["from"] == "2026-12-01T12:34:00+00:00" and closed["to"] == "2026-12-02T09:12:00+00:00"
    assert opened["from"] == "2026-12-02T09:12:00+00:00" and opened["to"] is None
    for value in (closed["from"], closed["to"], opened["from"]):   # не обрезанная дата
        parsed = datetime.fromisoformat(value)
        assert parsed.tzinfo is not None and (parsed.hour, parsed.minute) != (0, 0)


def test_naive_datetime_is_sent_as_utc():
    naive = datetime(2026, 12, 7, 10, 34, 5)
    assert history_route._iso(naive) == "2026-12-07T10:34:05+00:00"
    assert history_route._iso(None) is None
    msk = timezone(timedelta(hours=3))
    assert history_route._iso(datetime(2026, 12, 7, 13, 34, tzinfo=msk)) == "2026-12-07T13:34:00+03:00"
