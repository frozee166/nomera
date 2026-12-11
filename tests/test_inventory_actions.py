"""Шаг 16, фаза 2: действия с номером на складе и карточка игрока по id.

Закрепление (лимит, порядок склада, снятие при смене владельца), удаление (запреты, машина,
событие plate_deleted ровно одно, откат транзакции, история номера с момента удаления),
подарок через обмен (текст бота), GET /api/top/player/{id}. База — в памяти (history_fakes)."""
import asyncio
from datetime import datetime, timedelta, timezone

import pytest
from bson import ObjectId
from fastapi import HTTPException

import bot as bot_module
import cars_data
import game_config as gc
import issuing
import rarity as rr
from history_fakes import FakeDB
from routes import history as history_route
from routes import inventory as inv_route
from routes import market as market_route
from routes import spin as spin_route
from routes import top as top_route
from routes import trades as trades_route
from services import blocks as blocks_service
from services import history
from services import likes as likes_service
from services import score as score_service

ME, OTHER = 101, 202
T0 = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)


def run(coro):
    return asyncio.run(coro)


def _plate(n: int, owner: int = ME, rarity: str = "rare", **extra) -> dict:
    key = rr.normalize_text(f"A{n:03d}BC77")
    return {"_id": ObjectId(), "country": "RU", "key": key, "display": f"A {n:03d} BC 77",
            "region": "73", "rarity": rarity, "rarity_rank": rr.RARITY_RANK[rarity],
            "owner_id": owner, "listed": False, "source": "spin",
            "created_at": T0 + timedelta(minutes=n), **extra}


def _pid(p):
    return f"{p['country']}:{p['key']}"


async def _noop(*_a, **_k):
    return None


@pytest.fixture
def db(monkeypatch):
    fake = FakeDB()
    fake.users.docs = [
        {"_id": ObjectId(), "telegram_id": ME, "nickname": "Me", "nickname_lower": "me", "avatar": "a1", "xp": 0,
         "laurels": 10_000, "score": 0, "created_at": T0},
        {"_id": ObjectId(), "telegram_id": OTHER, "nickname": "Other", "nickname_lower": "other", "avatar": "a2", "xp": 0,
         "laurels": 10_000, "score": 0, "created_at": T0 + timedelta(days=1)},
    ]
    fake.patch(monkeypatch, issuing, history, inv_route, spin_route, market_route, trades_route,
               top_route, history_route, score_service, blocks_service, likes_service)
    for mod in (inv_route, spin_route, trades_route, top_route, history_route):
        monkeypatch.setattr(mod, "_rate_limit", lambda *a: None)
    for name in ("publish_balance", "publish_trade_update", "safe_recalc_score"):
        monkeypatch.setattr(trades_route, name, _noop)
    if not cars_data._loaded:
        cars_data.load()
    return fake


def _pin(pid, pinned=True, uid=ME):
    return run(inv_route.pin_plate(inv_route.PinIn(id=pid, pinned=pinned), {"id": uid}))


def _delete(pid, uid=ME):
    return run(inv_route.delete_plate(inv_route.DeleteIn(id=pid), {"id": uid}))


def _inventory(**kw):
    kw.setdefault("page", 1)
    kw.setdefault("per_page", 100)
    for k in ("rarity", "country", "q", "listed"):
        kw.setdefault(k, None)
    return run(spin_route.inventory(tg={"id": ME}, **kw))


# ---------- закрепление ----------
def test_pin_and_unpin(db):
    p = _plate(1)
    db.plates.docs.append(p)
    out = _pin(_pid(p))
    assert out == {"ok": True, "id": _pid(p), "pinned": True, "pinned_count": 1,
                   "pin_limit": gc.INVENTORY_PIN_LIMIT}
    assert _pin(_pid(p))["pinned_count"] == 1          # повтор не меняет ничего
    assert _pin(_pid(p), pinned=False)["pinned_count"] == 0
    assert "pinned_at" not in db.plates.docs[0]


def test_pin_limit(db):
    plates = [_plate(i) for i in range(gc.INVENTORY_PIN_LIMIT + 1)]
    db.plates.docs += plates
    for p in plates[:-1]:
        _pin(_pid(p))
    with pytest.raises(HTTPException) as e:
        _pin(_pid(plates[-1]))
    assert e.value.status_code == 409 and str(gc.INVENTORY_PIN_LIMIT) in e.value.detail
    _pin(_pid(plates[0]), pinned=False)                 # освободили место
    assert _pin(_pid(plates[-1]))["pinned_count"] == gc.INVENTORY_PIN_LIMIT


def test_pin_foreign_or_missing_plate(db):
    p = _plate(1, owner=OTHER)
    db.plates.docs.append(p)
    for pid in (_pid(p), "RU:NOPE1"):
        with pytest.raises(HTTPException) as e:
            _pin(pid)
        assert e.value.status_code == 404
    with pytest.raises(HTTPException) as e:
        _pin("garbage")
    assert e.value.status_code == 400


def test_inventory_order_pinned_first_newest_pin_on_top(db, monkeypatch):
    common_new, mythic_old, rare_a, rare_b = (_plate(9, rarity="common"), _plate(1, rarity="mythic"),
                                              _plate(2), _plate(3))
    db.plates.docs += [common_new, mythic_old, rare_a, rare_b]
    times = iter([T0 + timedelta(hours=1), T0 + timedelta(hours=2)])

    class _DT:
        @staticmethod
        def now(tz=None):
            return next(times)
    monkeypatch.setattr(inv_route, "datetime", _DT)
    _pin(_pid(common_new))       # закреплён раньше
    _pin(_pid(rare_a))           # закреплён позже -> выше
    out = _inventory()
    assert [it["id"] for it in out["items"]] == [_pid(rare_a), _pid(common_new), _pid(mythic_old),
                                                 _pid(rare_b)]
    assert [it["pinned"] for it in out["items"]] == [True, True, False, False]
    first = out["items"][0]
    assert first["source"] == "spin" and first["installed"] is False
    assert first["region_name"] == "Ульяновская область"
    assert out["counts"]["total"] == 4
    # шаг 18З: у 009, 001, 002, 003 описания нет — поля note нет
    assert all("note" not in it for it in out["items"])


def test_inventory_item_has_note_when_plate_is_interesting(db):
    nice, ladder, plain = _plate(777), _plate(123), _plate(5)
    db.plates.docs += [nice, ladder, plain]
    by = {it["id"]: it for it in _inventory()["items"]}
    assert by[_pid(nice)]["note"] == "Три семёрки — во многих культурах символ удачи."
    assert by[_pid(ladder)]["note"] == "Цифры идут по порядку."
    assert "note" not in by[_pid(plain)]


def test_ownership_change_on_market_clears_pin(db):
    p = _plate(1, owner=OTHER, listed=True, pinned_at=T0)
    db.plates.docs.append(p)
    lid = ObjectId()
    db.listings.docs.append({"_id": lid, "plate_id": p["_id"], "seller_id": OTHER, "price": 10,
                             "status": "active", "country": "RU", "display": p["display"],
                             "key": p["key"], "region": "73", "rarity": "rare"})
    run(market_route.buy_listing(ME, lid))
    doc = db.plates.docs[0]
    assert doc["owner_id"] == ME and "pinned_at" not in doc


def test_ownership_change_on_trade_clears_pin(db, monkeypatch):
    async def no(*_a, **_k):
        return False
    monkeypatch.setattr(trades_route.blocks, "is_blocked", no)
    give = _plate(1, owner=OTHER, pinned_at=T0)
    db.plates.docs.append(give)
    tid = ObjectId()
    db.trades.docs.append({"_id": tid, "from_id": OTHER, "to_id": ME, "give": [_pid(give)], "want": [],
                           "give_plates": [issuing.public_plate(give)], "want_plates": [],
                           "give_laurels": 0, "want_laurels": 0, "status": "pending",
                           "created_at": T0, "expires_at": datetime.now(timezone.utc) + timedelta(hours=1)})
    run(trades_route.trade_accept(str(tid), {"id": ME}))
    assert db.plates.docs[0]["owner_id"] == ME and "pinned_at" not in db.plates.docs[0]


# ---------- удаление ----------
def _events(db, etype=None):
    return [e for e in db.history_events.docs if etype is None or e["type"] == etype]


def test_delete_plate_writes_one_event_and_recalcs_score(db):
    keep, gone = _plate(1, rarity="epic"), _plate(2, rarity="mythic", pinned_at=T0)
    db.plates.docs += [keep, gone]
    out = _delete(_pid(gone))
    assert out["ok"] is True and out["uninstalled_car_id"] is None
    assert [d["key"] for d in db.plates.docs] == [keep["key"]]
    evs = _events(db)
    assert len(evs) == 1
    ev = evs[0]
    assert ev["type"] == history.PLATE_DELETED
    assert ev["from_id"] == ME and ev["to_id"] is None and ev["actors"] == [ME]
    assert ev["object_keys"] == [f"plate:RU:{gone['key']}"] and "dedup_key" not in ev
    assert ev["price"] is None and ev["trade"] is None
    me = db.users.docs[0]
    assert me["plates_count"] == 1 and me["score"] == gc.SCORE_POINTS["epic"]
    assert out["plates_count"] == 1 and out["score"] == gc.SCORE_POINTS["epic"]
    assert not any(t["type"] for t in db.transactions.docs)     # лавров взамен нет
    assert db.users.docs[0]["laurels"] == 10_000


def test_delete_installed_plate_frees_the_car(db):
    car = cars_data.all_cars()[0]
    p = _plate(1, installed_on=car["car_id"])
    db.plates.docs.append(p)
    db.garage.docs.append({"_id": ObjectId(), "user_id": ME, "car_id": car["car_id"],
                           "plate_id": p["_id"], "price_paid": 100})
    out = _delete(_pid(p))
    assert out["uninstalled_car_id"] == car["car_id"]
    assert db.garage.docs[0]["plate_id"] is None and db.plates.docs == []
    assert len(_events(db, history.PLATE_DELETED)) == 1


def test_delete_listed_plate_is_refused(db):
    p = _plate(1, listed=True)
    db.plates.docs.append(p)
    with pytest.raises(HTTPException) as e:
        _delete(_pid(p))
    assert e.value.status_code == 409 and "рынок" in e.value.detail
    assert len(db.plates.docs) == 1 and _events(db) == []


@pytest.mark.parametrize("side", ["give", "want"])
def test_delete_plate_in_active_trade_is_refused(db, side):
    p = _plate(1)
    db.plates.docs.append(p)
    now = datetime.now(timezone.utc)
    trade = {"_id": ObjectId(), "status": "pending", "created_at": now,
             "expires_at": now + timedelta(hours=1), "give": [], "want": []}
    if side == "give":      # я отправитель и отдаю номер (в том числе подарок)
        trade.update({"from_id": ME, "to_id": OTHER, "give": [_pid(p)]})
    else:                   # меня просят отдать номер
        trade.update({"from_id": OTHER, "to_id": ME, "want": [_pid(p)]})
    db.trades.docs.append(trade)
    with pytest.raises(HTTPException) as e:
        _delete(_pid(p))
    assert e.value.status_code == 409 and "обмен" in e.value.detail
    assert len(db.plates.docs) == 1 and _events(db) == []


def test_finished_or_expired_trades_do_not_block_delete(db):
    p = _plate(1)
    db.plates.docs.append(p)
    now = datetime.now(timezone.utc)
    db.trades.docs += [
        {"_id": ObjectId(), "from_id": ME, "to_id": OTHER, "give": [_pid(p)], "want": [],
         "status": "pending", "expires_at": now - timedelta(minutes=1)},          # просрочен
        {"_id": ObjectId(), "from_id": ME, "to_id": OTHER, "give": [_pid(p)], "want": [],
         "status": "declined", "expires_at": now + timedelta(hours=1)},
        {"_id": ObjectId(), "from_id": OTHER, "to_id": ME, "give": [_pid(p)], "want": [],
         "status": "pending", "expires_at": now + timedelta(hours=1)},            # не мой номер в give
    ]
    assert _delete(_pid(p))["ok"] is True


def test_delete_foreign_plate_is_404(db):
    p = _plate(1, owner=OTHER)
    db.plates.docs.append(p)
    with pytest.raises(HTTPException) as e:
        _delete(_pid(p))
    assert e.value.status_code == 404
    assert len(db.plates.docs) == 1


def test_delete_rollback_leaves_everything(db):
    car = cars_data.all_cars()[0]
    p = _plate(1, installed_on=car["car_id"])
    db.plates.docs.append(p)
    db.garage.docs.append({"_id": ObjectId(), "user_id": ME, "car_id": car["car_id"],
                           "plate_id": p["_id"], "price_paid": 100})
    db.fail_commit = True
    with pytest.raises(RuntimeError):
        _delete(_pid(p))
    assert len(db.plates.docs) == 1 and db.garage.docs[0]["plate_id"] == p["_id"]
    assert _events(db) == []


def test_plate_history_restarts_after_delete(db):
    p = _plate(5)
    obj = history.plate_obj(p)
    old = history.build_event(history.PLATE_RECEIVED, [obj], from_id=None, to_id=OTHER,
                              ref_coll="plates", ref_id=ObjectId(), created_at=T0)
    db.history_events.docs.append({**old, "_id": ObjectId()})
    p["owner_id"] = ME
    db.plates.docs.append(p)
    _delete(_pid(p))
    new = history.build_event(history.PLATE_RECEIVED, [obj], from_id=None, to_id=OTHER,
                              ref_coll="plates", ref_id=ObjectId(),
                              created_at=datetime.now(timezone.utc) + timedelta(minutes=1))
    db.history_events.docs.append({**new, "_id": ObjectId()})
    out = run(history_route.plate_history(_pid(p), limit=20, cursor=None, tg={"id": ME}))
    assert [i["type"] for i in out["items"]] == ["plate_received"]
    mine = run(history_route.player_history(ME, limit=20, cursor=None, tg={"id": ME}))
    assert [i["type"] for i in mine["items"]] == ["plate_deleted"]     # остаётся в истории игрока


# ---------- подарок через обмен: текст бота ----------
def test_is_gift():
    assert bot_module.is_gift(["A"], [], 0, 0)
    assert not bot_module.is_gift(["A"], [], 5, 0)
    assert not bot_module.is_gift(["A"], [], 0, 5)
    assert not bot_module.is_gift(["A"], ["B"], 0, 0)
    assert not bot_module.is_gift([], ["B"], 0, 0)


@pytest.mark.parametrize("give,want,gl,wl,expect", [
    (["A 001 BC 77"], [], 0, 0, "дарит вам номер A 001 BC 77"),
    (["A", "B"], [], 0, 0, "дарит вам номера A, B"),
    (["A"], ["B"], 0, 0, "предлагает вам обмен"),
])
def test_bot_text_for_gift(give, want, gl, wl, expect):
    sent = []

    class _Bot:
        async def send_message(self, to_id, text, reply_markup=None):
            sent.append((to_id, text, reply_markup))
    run(bot_module.notify_trade_offer(_Bot(), 7, "Санта", give, want, gl, wl))
    assert len(sent) == 1 and expect in sent[0][1]
    if "дарит" in expect:
        assert "Примите подарок в течение 48 ч." in sent[0][1]
        assert sent[0][2].inline_keyboard[0][0].text == "🎁 Открыть подарок"


def test_gift_offer_passes_trade_validation():
    """Подарок — обычное предложение обмена: номер отдаю, взамен ничего."""
    from services import trade_rules as tr
    offer = tr.validate_offer(ME, OTHER, ["RU:A001BC77"], [], 0, 0, issuing.parse_public_plate_id)
    assert offer.give == [("RU", "A001BC77")] and offer.want == []


# ---------- карточка игрока по id ----------
def test_top_player_card_matches_search_card(db):
    search = run(top_route.top_search("Oth", "score", {"id": ME}))["items"][0]
    card = run(top_route.top_player(OTHER, "score", {"id": ME}))
    # те же публичные поля, что в карточке топа, плюс два флага блокировки
    # и поля профиля шага 17 (лайки и машины)
    extra = ("blocked_by_them", "blocked_by_me", "likes", "liked_by_me", "cars_count")
    assert {k: v for k, v in card.items() if k not in extra} == search
    assert card["blocked_by_them"] is False and card["blocked_by_me"] is False
    assert card["id"] == OTHER and isinstance(card["id"], int) and card["is_me"] is False
    assert "_tid" not in card and "telegram_id" not in card


def test_top_player_unknown_and_bad_kind(db):
    with pytest.raises(HTTPException) as e:
        run(top_route.top_player(999, "score", {"id": ME}))
    assert e.value.status_code == 404
    with pytest.raises(HTTPException) as e:
        run(top_route.top_player(OTHER, "bad", {"id": ME}))
    assert e.value.status_code == 400
    me = run(top_route.top_player(ME, "score", {"id": ME}))
    assert me["is_me"] is True and me["blocked_by_them"] is False and me["blocked_by_me"] is False


@pytest.mark.parametrize("pairs,by_them,by_me", [
    ([(OTHER, ME)], True, False),                 # игрок заблокировал меня
    ([(ME, OTHER)], False, True),                 # я заблокировал игрока
    ([(OTHER, ME), (ME, OTHER)], True, True),     # взаимно
])
def test_top_player_opens_when_blocked_and_sets_flags(db, pairs, by_them, by_me):
    db.blocks.docs += [{"_id": ObjectId(), "blocker_id": a, "blocked_id": b} for a, b in pairs]
    card = run(top_route.top_player(OTHER, "score", {"id": ME}))
    assert card["id"] == OTHER and card["nickname"] == "Other"
    assert card["blocked_by_them"] is by_them and card["blocked_by_me"] is by_me
