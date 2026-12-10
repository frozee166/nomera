"""Шаг 13А: машина профиля в API (POST /api/profile/car, топ, покупка/продажа, дуэли, заглушки
номера для топа). База подменяется простой коллекцией в памяти, транзакция — прямым вызовом."""
import asyncio

import pytest
from fastapi import HTTPException

import cars_data
from routes import admin as admin_route
from routes import cars as cars_route
from routes import duels as duels_route
from routes import profile as profile_route
from routes import top as top_route
from services import car_items, history
from services import likes as likes_service

_MISSING = object()


def _get(doc, key):
    return doc.get(key, _MISSING)


def _match(doc, flt):
    for key, cond in flt.items():
        val = _get(doc, key)
        if isinstance(cond, dict) and any(k.startswith("$") for k in cond):
            for op, arg in cond.items():
                if op == "$in" and (val is _MISSING or val not in arg):
                    return False
                if op == "$exists" and (val is not _MISSING) != bool(arg):
                    return False
                if op == "$gte" and (val is _MISSING or val < arg):
                    return False
                if op == "$ne" and val == arg:
                    return False
        elif cond is None:
            if val not in (_MISSING, None):     # как в MongoDB: поля нет или null
                return False
        elif val is _MISSING or val != cond:
            return False
    return True


def _project(doc, projection):
    if not projection:
        return dict(doc)
    keep = {k for k, v in projection.items() if v}
    if not keep:
        return {k: v for k, v in doc.items() if k not in projection}
    out = {k: v for k, v in doc.items() if k in keep}
    if projection.get("_id", 1) and "_id" in doc:
        out["_id"] = doc["_id"]
    return out


class _Cursor:
    def __init__(self, docs):
        self.docs = docs

    def sort(self, *_a, **_k):
        return self

    def limit(self, n):
        self.docs = self.docs[:n]
        return self

    async def to_list(self, _n=None):
        return list(self.docs)

    def __aiter__(self):
        self._it = iter(self.docs)
        return self

    async def __anext__(self):
        try:
            return next(self._it)
        except StopIteration:
            raise StopAsyncIteration


class FakeCollection:
    def __init__(self, docs=()):
        self.docs = [dict(d) for d in docs]
        self._next = 1000

    def _apply(self, doc, upd):
        for key, val in upd.get("$set", {}).items():
            doc[key] = val
        for key in upd.get("$unset", {}):
            doc.pop(key, None)
        for key, val in upd.get("$inc", {}).items():
            doc[key] = doc.get(key, 0) + val

    async def find_one(self, flt, projection=None, session=None):
        doc = next((d for d in self.docs if _match(d, flt)), None)
        return _project(doc, projection) if doc else None

    def find(self, flt=None, projection=None, session=None):
        return _Cursor([_project(d, projection) for d in self.docs if _match(d, flt or {})])

    async def update_one(self, flt, upd, session=None):
        doc = next((d for d in self.docs if _match(d, flt)), None)
        if doc:
            self._apply(doc, upd)

        class R:
            matched_count = 1 if doc else 0
        return R()

    async def update_many(self, flt, upd, session=None):
        for d in self.docs:
            if _match(d, flt):
                self._apply(d, upd)

    async def find_one_and_update(self, flt, upd, projection=None, return_document=None, session=None):
        doc = next((d for d in self.docs if _match(d, flt)), None)
        if doc is None:
            return None
        before = dict(doc)
        self._apply(doc, upd)
        return _project(doc if return_document else before, projection)

    async def find_one_and_delete(self, flt, session=None):
        doc = next((d for d in self.docs if _match(d, flt)), None)
        if doc:
            self.docs.remove(doc)
        return doc

    async def delete_many(self, flt, session=None):
        gone = [d for d in self.docs if _match(d, flt)]
        for d in gone:
            self.docs.remove(d)

        class R:
            deleted_count = len(gone)
        return R()

    async def insert_one(self, doc, session=None):
        self._next += 1
        doc.setdefault("_id", self._next)
        self.docs.append(dict(doc))

        class R:
            inserted_id = doc["_id"]
        return R()

    async def count_documents(self, flt, limit=0, session=None):
        n = sum(1 for d in self.docs if _match(d, flt))
        return min(n, limit) if limit else n


# Машины каталога: с тремя видами и (если найдётся) без вида «под углом»
def _cars():
    cars = cars_data.all_cars()
    full = next(c for c in cars if {"rear", "angle"} <= set(c.get("views") or {}))
    other = next(c for c in cars if c["car_id"] != full["car_id"])
    return full, other


UID, OTHER = 101, 202


@pytest.fixture
def db(monkeypatch):
    if not cars_data._loaded:
        cars_data.load()
    full, other = _cars()
    users = FakeCollection([
        {"telegram_id": UID, "nickname": "Me", "laurels": 10**9, "duel_car_id": full["car_id"]},
        {"telegram_id": OTHER, "nickname": "Other", "laurels": 0},
    ])
    garage = FakeCollection([
        {"_id": "g1", "user_id": UID, "car_id": full["car_id"], "uid": "aaaaaaaaa1", "plate_id": 1,
         "price_paid": 100},
        {"_id": "g2", "user_id": UID, "car_id": other["car_id"], "uid": "aaaaaaaaa2", "plate_id": None,
         "price_paid": 100},
        {"_id": "g3", "user_id": OTHER, "car_id": other["car_id"], "uid": "aaaaaaaaa3", "plate_id": None,
         "price_paid": 100},
    ])
    plates = FakeCollection([
        {"_id": 1, "owner_id": UID, "installed_on": full["car_id"], "display": "А777АА 77",
         "country": "RU", "key": "A777AA77", "rarity": "epic", "region": "77"},
    ])
    tx = FakeCollection()

    async def run_tx(cb):
        return await cb(object())   # сессия-заглушка: журнал событий требует транзакцию

    async def no_publish(*_a, **_k):
        return None

    for mod in (profile_route, top_route, cars_route, duels_route, admin_route, car_items):
        for name, coll in (("get_users", users), ("get_garage", garage), ("get_plates", plates),
                           ("get_transactions", tx)):
            if hasattr(mod, name):
                monkeypatch.setattr(mod, name, lambda c=coll: c)
    monkeypatch.setattr(profile_route.iss, "run_tx", run_tx)
    events = FakeCollection()
    monkeypatch.setattr(history, "get_history_events", lambda: events)
    monkeypatch.setattr(admin_route, "get_admin_log", lambda: FakeCollection())
    likes_coll = FakeCollection()
    monkeypatch.setattr(likes_service, "get_likes", lambda: likes_coll)
    monkeypatch.setattr(cars_route, "publish_balance", no_publish)
    monkeypatch.setattr(cars_route, "_rate_limit", lambda uid: None)
    monkeypatch.setattr(profile_route, "_car_rate_limit", lambda uid: None)
    return {"users": users, "garage": garage, "plates": plates, "full": full, "other": other,
            "events": events}


def _set(car_id, view=None, uid=UID):
    body = profile_route.ProfileCarIn(car_id=car_id, view=view)
    return asyncio.run(profile_route.set_profile_car(body, {"id": uid}))


def _user(db, uid=UID):
    return next(u for u in db["users"].docs if u["telegram_id"] == uid)


def _error(fn, *args):
    with pytest.raises(HTTPException) as exc:
        fn(*args)
    return exc.value


# ---------- POST /api/profile/car ----------
def test_set_and_unset_profile_car(db):
    full = db["full"]
    out = _set(full["car_id"], "rear")
    assert out["car"]["car_id"] == full["car_id"]
    assert out["car_plate"]["display"] == "А777АА 77"
    assert out["profile_car_view"] == "rear"
    assert _user(db)["profile_car_id"] == full["car_id"]

    # та же машина без view: ракурс сохраняется
    assert _set(full["car_id"])["profile_car_view"] == "rear"
    # другая машина без view: спереди, без номера
    other = _set(db["other"]["car_id"])
    assert other["profile_car_view"] == "front" and other["car_plate"] is None

    assert _set(None) == {"car": None, "car_plate": None, "profile_car_view": None}
    assert "profile_car_id" not in _user(db)
    assert _user(db)["duel_car_id"] == full["car_id"]   # дуэли не тронуты


def test_foreign_car_is_rejected(db):
    err = _error(_set, db["full"]["car_id"], None, OTHER)   # у OTHER этой машины нет
    assert err.status_code == 404 and err.detail == "Этой машины нет в вашем гараже."
    assert "profile_car_id" not in _user(db, OTHER)


def test_unknown_catalog_car_is_rejected(db):
    assert _error(_set, 999_999).status_code == 404


def test_view_the_car_does_not_have_is_rejected(db, monkeypatch):
    full = db["full"]
    trimmed = {**full, "views": {"front": full["views"]["front"]}}
    monkeypatch.setattr(profile_route.cars_data, "get_car",
                        lambda cid: trimmed if cid == full["car_id"] else None)
    err = _error(_set, full["car_id"], "angle")
    assert err.status_code == 400 and err.detail == "У этой машины нет вида «Под углом»."
    err = _error(_set, full["car_id"], "top")
    assert err.status_code == 400 and "Неизвестный вид" in err.detail
    assert "profile_car_id" not in _user(db)


# ---------- топ: три варианта ----------
def _top_card(uid=UID):
    card = {"_tid": uid}
    asyncio.run(top_route._attach_cars([card]))
    return card


def test_top_without_choice_shows_garage_car(db):
    # Шаг 18Г: выбора нет, машины в гараже есть — в топе машина из гаража, спереди
    card = _top_card()
    assert card["car"] is not None and card["car_auto"] is True
    assert card["profile_car_view"] == "front"
    assert "profile_car_id" not in _user(db)       # в базу ничего не пишется


def test_top_choice_wins_over_garage_car(db):
    _set(db["other"]["car_id"], "rear")
    card = _top_card()
    assert card["car"]["car_id"] == db["other"]["car_id"] and card["car_auto"] is False


def test_top_with_car_and_plate(db):
    _set(db["full"]["car_id"], "angle")
    card = _top_card()
    assert card["car"]["car_id"] == db["full"]["car_id"]
    assert card["car"]["plate"] == db["full"]["plate"]          # геометрия места номера
    assert card["car_plate"]["display"] == "А777АА 77"         # установленный номер
    assert card["profile_car_view"] == "angle"


def test_top_with_car_without_plate(db):
    _set(db["other"]["car_id"])
    card = _top_card()
    assert card["car"]["car_id"] == db["other"]["car_id"]
    assert card["car_plate"] is None and card["profile_car_view"] == "front"


def test_top_format_matches_profile_endpoint(db):
    out = _set(db["full"]["car_id"], "rear")
    card = _top_card()
    assert {k: card[k] for k in out} == out


def test_top_public_card_keeps_featured_key_as_null():
    card = top_route._card({"telegram_id": 5, "nickname": "N", "avatar": "car", "xp": 0,
                            "featured": {"display": "А001АА 77"}}, 1, "score")
    assert card["featured"] is None
    assert "_duel_car_id" not in card


# ---------- покупка и продажа ----------
def _buy(car_id, uid=UID):
    return asyncio.run(cars_route.buy_car(cars_route.CarIn(car_id=car_id), {"id": uid}))


def _sell(car_id, uid=UID):
    return asyncio.run(cars_route.sell_car(cars_route.CarIn(car_id=car_id), {"id": uid}))


def _first_unowned(db, uid):
    owned = {g["car_id"] for g in db["garage"].docs if g["user_id"] == uid}
    return next(c for c in cars_data.all_cars() if c["car_id"] not in owned)


def test_first_bought_car_goes_to_profile(db):
    db["garage"].docs = [g for g in db["garage"].docs if g["user_id"] != OTHER]
    _user(db, OTHER)["laurels"] = 10**9
    car = _first_unowned(db, OTHER)
    _buy(car["car_id"], OTHER)
    u = _user(db, OTHER)
    assert u["profile_car_id"] == car["car_id"] and u["profile_car_view"] == "front"

    second = _first_unowned(db, OTHER)
    _buy(second["car_id"], OTHER)
    assert _user(db, OTHER)["profile_car_id"] == car["car_id"]   # вторая покупка профиль не меняет


def test_buy_with_cars_but_no_choice_does_not_select(db):
    _buy(_first_unowned(db, UID)["car_id"])
    assert "profile_car_id" not in _user(db)


def test_first_buy_after_explicit_unset_selects_again(db):
    # Игрок продал всё и снял выбор (поля нет): первая машина снова встаёт в профиль
    db["garage"].docs = []
    car = _first_unowned(db, UID)
    _buy(car["car_id"])
    assert _user(db)["profile_car_id"] == car["car_id"]


def test_selling_profile_car_unsets_choice(db):
    _set(db["full"]["car_id"], "rear")
    _sell(db["other"]["car_id"])                 # другая машина: выбор остаётся
    assert _user(db)["profile_car_id"] == db["full"]["car_id"]
    _sell(db["full"]["car_id"])
    u = _user(db)
    assert "profile_car_id" not in u and "profile_car_view" not in u
    assert _top_card()["car"] is None


def test_admin_remove_unsets_profile_car(db):
    _set(db["full"]["car_id"])
    asyncio.run(admin_route.admin_car_remove(admin_route.CarsIn(car_id=db["full"]["car_id"]), UID))
    assert "profile_car_id" not in _user(db)


# ---------- дуэли ----------
def test_duel_side_has_profile_view_only_for_profile_car(db):
    full, other = db["full"], db["other"]
    user = {"profile_car_id": full["car_id"], "profile_car_view": "rear"}
    side = duels_route._side(full["car_id"], None, 0.0, user)
    assert side["profile_car_view"] == "rear"
    assert set(side) == {"car", "plate", "bonus", "bonus_pct", "profile_car_view"}
    assert duels_route._side(other["car_id"], None, 0.0, user)["profile_car_view"] is None
    assert duels_route._side(full["car_id"], None, 0.0, None)["profile_car_view"] is None


# ---------- заглушки номера для топа ----------
def test_featured_endpoints_are_stubs():
    assert asyncio.run(top_route.get_featured({"id": UID})) == {"featured": None}
    err = _error(lambda: asyncio.run(top_route.set_featured({"id": UID})))
    assert err.status_code == 410 and "больше не выбирается" in err.detail
