"""Шаг 17: профиль игрока — лайки игроков и номеров, список номеров игрока, поля карточки
профиля, очистка лайков при удалении и сожжении номера. База в памяти — history_fakes."""
import asyncio
from datetime import datetime, timedelta, timezone

import pytest
from bson import ObjectId
from fastapi import HTTPException

import cars_data
import game_config as gc
import issuing
import plate_notes_data
import rarity as rr
from history_fakes import FakeDB
from routes import inventory as inv_route
from routes import players as players_route
from routes import top as top_route
from routes import upgrader as upgrader_route
from routes import workshop as workshop_route
from services import blocks as blocks_service
from services import history
from services import likes as likes_service
from services import score as score_service

ME, OTHER, THIRD = 101, 202, 303
T0 = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)


def run(coro):
    return asyncio.run(coro)


def _plate(n: int, owner: int = OTHER, rarity: str = "rare", country: str = "RU", **extra) -> dict:
    key = rr.normalize_text(f"A{n:03d}BC77")
    return {"_id": ObjectId(), "country": country, "key": key, "display": f"A {n:03d} BC 77",
            "region": "77", "rarity": rarity, "rarity_rank": rr.RARITY_RANK[rarity],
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
        {"_id": ObjectId(), "telegram_id": uid, "nickname": nick, "nickname_lower": nick.lower(),
         "avatar": "a1", "xp": 0, "laurels": 10_000, "score": 0, "created_at": T0 + timedelta(days=i)}
        for i, (uid, nick) in enumerate(((ME, "Me"), (OTHER, "Other"), (THIRD, "Third")))
    ]
    fake.patch(monkeypatch, issuing, history, inv_route, players_route, top_route, upgrader_route,
               workshop_route, score_service, blocks_service, likes_service)
    for mod in (inv_route, top_route, workshop_route, upgrader_route):
        monkeypatch.setattr(mod, "_rate_limit", lambda *a: None)
    monkeypatch.setattr(players_route, "_rate_limit", lambda *a: None)
    for mod in (upgrader_route, workshop_route):
        monkeypatch.setattr(mod, "safe_recalc_score", _noop)
    if not cars_data._loaded:
        cars_data.load()
    return fake


def like(kind, target, liked=True, uid=ME):
    return run(players_route.set_like(players_route.LikeIn(kind=kind, target=target, liked=liked),
                                      {"id": uid}))


def plates_of(owner, uid=ME, **kw):
    params = {"country": None, "q": None, "rarity": None, "sort": "rarity", "page": 1,
              "per_page": gc.PROFILE_PLATES_PER_PAGE}
    params.update(kw)
    return run(players_route.player_plates(owner, tg={"id": uid}, **params))


def _err(fn):
    with pytest.raises(HTTPException) as e:
        fn()
    return e.value


def _doc(db, p):
    return next((d for d in db.plates.docs if d["key"] == p["key"] and d["country"] == p["country"]),
                None)


# ---------- лайк номера ----------
def test_plate_like_unlike_and_idempotent(db):
    p = _plate(1)
    db.plates.docs.append(p)
    assert like("plate", _pid(p)) == {"kind": "plate", "target": _pid(p), "liked": True, "likes": 1}
    assert like("plate", _pid(p))["likes"] == 1                       # повтор не удваивает
    assert like("plate", _pid(p), uid=THIRD)["likes"] == 2
    assert len(db.likes.docs) == 2 and _doc(db, p)["likes"] == 2
    item = plates_of(OTHER)["items"][0]
    assert item["likes"] == 2 and item["liked_by_me"] is True
    assert like("plate", _pid(p), liked=False)["liked"] is False
    assert like("plate", _pid(p), liked=False, uid=THIRD) == {
        "kind": "plate", "target": _pid(p), "liked": False, "likes": 0}
    assert "likes" not in _doc(db, p)                                  # при нуле поле удаляется
    assert like("plate", _pid(p), liked=False)["likes"] == 0          # повторное снятие безопасно
    assert db.likes.docs == []


def test_plate_target_is_normalized(db):
    p = _plate(2)
    db.plates.docs.append(p)
    out = like("plate", "ru:а002вс77")          # кириллица и нижний регистр
    assert out["target"] == _pid(p) and out["likes"] == 1


def test_cannot_like_own_profile_or_plate(db):
    mine = _plate(3, owner=ME)
    db.plates.docs.append(mine)
    e = _err(lambda: like("plate", _pid(mine)))
    assert e.status_code == 400 and e.detail == players_route.ERR_SELF_PLATE
    e = _err(lambda: like("player", ME))
    assert e.status_code == 400 and e.detail == players_route.ERR_SELF_PLAYER
    assert db.likes.docs == []


def test_like_stays_with_plate_on_owner_change_and_can_be_removed(db):
    p = _plate(4)
    db.plates.docs.append(p)
    like("plate", _pid(p))
    like("plate", _pid(p), uid=THIRD)
    _doc(db, p)["owner_id"] = ME          # номер перешёл ко мне (рынок/обмен не трогают лайки)
    mine = plates_of(ME)["items"][0]
    assert mine["likes"] == 2 and mine["liked_by_me"] is False   # свой список: без «моих» сердец
    assert like("plate", _pid(p), liked=False)["likes"] == 1     # снять свой старый лайк можно
    e = _err(lambda: like("plate", _pid(p)))                      # поставить снова — нет
    assert e.status_code == 400


@pytest.mark.parametrize("pairs,msg", [
    ([(OTHER, ME)], players_route.ERR_BLOCKED_BY_THEM),
    ([(ME, OTHER)], players_route.ERR_BLOCKED_BY_ME),
    ([(OTHER, ME), (ME, OTHER)], players_route.ERR_BLOCKED_BY_THEM),   # взаимно — первый вариант
])
def test_new_like_forbidden_when_blocked_existing_stays(db, pairs, msg):
    p = _plate(5)
    db.plates.docs.append(p)
    like("plate", _pid(p))
    db.blocks.docs += [{"_id": ObjectId(), "blocker_id": a, "blocked_id": b} for a, b in pairs]
    e = _err(lambda: like("player", OTHER))
    assert e.status_code == 403 and e.detail == msg
    q = _plate(6)
    db.plates.docs.append(q)
    e = _err(lambda: like("plate", _pid(q)))
    assert e.status_code == 403 and e.detail == msg
    assert plates_of(OTHER)["total"] == 2                 # список номеров открывается всегда
    assert _doc(db, p)["likes"] == 1                      # поставленный раньше лайк остался
    assert like("plate", _pid(p), liked=False)["likes"] == 0   # снять можно и при блокировке


def test_like_errors(db):
    assert _err(lambda: like("plate", "RU:Z999ZZ99")).status_code == 404
    assert _err(lambda: like("player", 999)).status_code == 404
    assert _err(lambda: like("car", OTHER)).status_code == 400
    assert _err(lambda: like("plate", "nonsense")).status_code == 400
    assert _err(lambda: like("player", "abc")).status_code == 400
    db.users.docs = [u for u in db.users.docs if u["telegram_id"] != ME]
    assert _err(lambda: like("player", OTHER)).status_code == 404     # нет своего профиля


def test_like_rollback_keeps_counter_consistent(db):
    p = _plate(7)
    db.plates.docs.append(p)
    db.fail_commit = True
    with pytest.raises(RuntimeError):
        like("plate", _pid(p))
    assert db.likes.docs == [] and "likes" not in _doc(db, p)


# ---------- лайк профиля и карточка ----------
def test_player_like_and_profile_card_fields(db):
    db.garage.docs += [{"_id": ObjectId(), "user_id": OTHER, "car_id": c, "plate_id": None}
                       for c in ("a", "b")]
    card = run(top_route.top_player(OTHER, "score", {"id": ME}))
    assert (card["likes"], card["liked_by_me"], card["cars_count"]) == (0, False, 2)
    assert like("player", OTHER)["likes"] == 1
    assert like("player", str(OTHER), uid=THIRD)["likes"] == 2
    card = run(top_route.top_player(OTHER, "score", {"id": ME}))
    assert (card["likes"], card["liked_by_me"]) == (2, True)
    me = run(top_route.top_player(OTHER, "score", {"id": THIRD}))
    assert me["liked_by_me"] is True
    own = run(top_route.top_player(OTHER, "score", {"id": OTHER}))
    assert own["is_me"] is True and own["liked_by_me"] is False and own["likes"] == 2
    like("player", OTHER, liked=False)
    like("player", OTHER, liked=False, uid=THIRD)
    assert "likes" not in next(u for u in db.users.docs if u["telegram_id"] == OTHER)
    assert run(top_route.top_player(OTHER, "score", {"id": ME}))["likes"] == 0


def test_likes_do_not_change_score_or_top(db):
    p = _plate(8)
    db.plates.docs.append(p)
    before = {u["telegram_id"]: u.get("score") for u in db.users.docs}
    like("plate", _pid(p))
    like("player", OTHER)
    assert {u["telegram_id"]: u.get("score") for u in db.users.docs} == before
    assert all("score" not in d or d["score"] == 0 for d in db.likes.docs)


# ---------- список номеров игрока ----------
def test_player_plates_fields_states_and_pinned_first(db):
    free, market, car = _plate(10, rarity="common"), _plate(11, listed=True), _plate(12)
    car["installed_on"] = "bmw"
    pinned = _plate(13, rarity="common", pinned_at=T0)
    db.plates.docs += [free, market, car, pinned, _plate(14, owner=ME)]
    d = plates_of(OTHER)
    assert [i["id"] for i in d["items"]][0] == _pid(pinned)
    by = {i["id"]: i for i in d["items"]}
    assert by[_pid(free)]["state"] == "free" and by[_pid(market)]["state"] == "market"
    assert by[_pid(car)]["state"] == "car" and by[_pid(pinned)]["pinned"] is True
    item = by[_pid(free)]
    # шаг 18З: у «010» есть описание (зеркальные цифры) — поле note; у «011» описания нет
    assert set(item) == {"id", "display", "country", "rarity", "region", "region_name", "pinned",
                         "state", "likes", "liked_by_me", "note"}
    assert item["note"] == plate_notes_data.auto_text("mirror")
    assert "note" not in by[_pid(market)]
    assert item["region_name"] == "Москва" and "created_at" not in item and "owner_id" not in item
    assert d["total"] == 4 and d["counts"]["total"] == 4 and d["counts"]["rare"] == 2
    assert d["is_me"] is False and plates_of(ME)["is_me"] is True


def test_player_plates_filters_and_pages(db):
    db.plates.docs += [_plate(20 + i, rarity="rare" if i % 2 else "common") for i in range(7)]
    db.plates.docs.append(_plate(40, country="KZ"))
    assert plates_of(OTHER, rarity="rare")["total"] == 4
    assert plates_of(OTHER, country="KZ")["total"] == 1
    assert [i["display"] for i in plates_of(OTHER, q="а021")["items"]] == ["A 021 BC 77"]
    pages = [plates_of(OTHER, page=n, per_page=3) for n in (1, 2, 3)]
    ids = [i["id"] for p in pages for i in p["items"]]
    assert len(ids) == 8 and len(set(ids)) == 8 and pages[0]["pages"] == 3
    counts = plates_of(OTHER, rarity="rare")["counts"]          # счётчики без фильтров
    assert counts["total"] == 8
    for kw in ({"sort": "new"}, {"rarity": "nope"}, {"country": "XX"}):
        assert _err(lambda: plates_of(OTHER, **kw)).status_code == 400
    assert _err(lambda: plates_of(999)).status_code == 404


def test_sort_by_likes_with_plates_without_likes(db):
    """«По лайкам»: закреплённые первыми, затем больше лайков; номера без лайков (и никогда
    не лайкнутые, и потерявшие последний лайк) — одной группой в порядке «по редкости»."""
    top2 = _plate(50, rarity="common")
    one = _plate(51, rarity="common")
    lost = _plate(52, rarity="epic")                     # лайк был и снят: поле удалено
    never_m = _plate(53, rarity="mythic")
    never_c = _plate(54, rarity="common")
    pin = _plate(55, rarity="common", pinned_at=T0)
    db.plates.docs += [top2, one, lost, never_m, never_c, pin]
    like("plate", _pid(top2))
    like("plate", _pid(top2), uid=THIRD)
    like("plate", _pid(one))
    like("plate", _pid(lost))
    like("plate", _pid(lost), liked=False)
    order = [i["id"] for i in plates_of(OTHER, sort="likes")["items"]]
    assert order == [_pid(p) for p in (pin, top2, one, never_m, lost, never_c)]
    order = [i["id"] for i in plates_of(OTHER)["items"]]                 # по редкости
    assert order == [_pid(p) for p in (pin, never_m, lost, never_c, one, top2)]


# ---------- очистка лайков при удалении и сожжении ----------
def test_inventory_delete_drops_plate_likes_and_reissue_starts_clean(db):
    p, keep = _plate(60, owner=ME), _plate(61)
    db.plates.docs += [p, keep]
    like("plate", _pid(p), uid=OTHER)
    like("plate", _pid(p), uid=THIRD)
    like("plate", _pid(keep))
    like("player", OTHER)
    run(inv_route.delete_plate(inv_route.DeleteIn(id=_pid(p)), {"id": ME}))
    assert {(d["kind"], d["target"]) for d in db.likes.docs} == {
        ("plate", _pid(keep)), ("player", str(OTHER))}
    db.plates.docs.append(_plate(60, owner=OTHER))        # тот же (страна, ключ) выдан заново
    item = next(i for i in plates_of(OTHER, uid=THIRD)["items"] if i["id"] == _pid(p))
    assert item["likes"] == 0 and item["liked_by_me"] is False


def test_inventory_delete_rollback_keeps_likes(db):
    p = _plate(62, owner=ME)
    db.plates.docs.append(p)
    like("plate", _pid(p), uid=OTHER)
    db.fail_commit = True
    with pytest.raises(RuntimeError):
        run(inv_route.delete_plate(inv_route.DeleteIn(id=_pid(p)), {"id": ME}))
    assert len(db.likes.docs) == 1 and _doc(db, p)["likes"] == 1


class _Roll:
    def __init__(self, value):
        self.value = value

    def random(self):
        return self.value


@pytest.mark.parametrize("success", [True, False])
def test_upgrader_burn_drops_plate_likes(db, monkeypatch, success):
    bet, other = [_plate(70, owner=ME), _plate(71, owner=ME)], _plate(72, owner=ME)
    db.plates.docs += bet + [other]
    for p in bet + [other]:
        like("plate", _pid(p), uid=OTHER)
    monkeypatch.setattr(upgrader_route, "_rng", _Roll(0.0 if success else 0.999999))
    body = upgrader_route.RunIn(target="epic", country="RU", region=None,
                                plate_ids=[_pid(p) for p in bet])
    run(upgrader_route.upgrader_run(body, {"id": ME}))
    assert [d["target"] for d in db.likes.docs] == [_pid(other)]


def test_workshop_burn_drops_plate_likes(db, monkeypatch):
    bet = [_plate(100 + i, owner=ME) for i in range(gc.CRAFT_PLATES_COUNT)]
    keep = _plate(99, owner=ME)
    db.plates.docs += bet + [keep]
    for p in bet[:3] + [keep]:
        like("plate", _pid(p), uid=OTHER)
    monkeypatch.setattr(workshop_route, "_rng", _Roll(0.999999))
    body = workshop_route.CraftIn(recipe="rare_to_epic", country="RU",
                                  plate_ids=[_pid(p) for p in bet])
    run(workshop_route.workshop_craft(body, {"id": ME}))
    assert [d["target"] for d in db.likes.docs] == [_pid(keep)]


def test_drop_plate_likes_requires_session():
    with pytest.raises(RuntimeError):
        run(likes_service.drop_plate_likes(None, [{"country": "RU", "key": "A1"}]))


# ---------- свой профиль (шаг 17Б): закрепление со склада видно в профиле ----------
def test_own_profile_pin_order_limit_and_all_states(db):
    mine = [_plate(30 + i, owner=ME, rarity="common") for i in range(gc.INVENTORY_PIN_LIMIT + 1)]
    mine[1]["listed"] = True
    mine[2]["installed_on"] = "bmw"
    db.plates.docs += mine
    pin = lambda p, on=True: run(inv_route.pin_plate(inv_route.PinIn(id=_pid(p), pinned=on), {"id": ME}))  # noqa: E731
    pin(mine[1])                      # на рынке — закрепить можно, как на складе
    d = plates_of(ME)
    assert d["is_me"] is True and d["items"][0]["id"] == _pid(mine[1]) and d["items"][0]["state"] == "market"
    assert {i["state"] for i in d["items"]} == {"free", "market", "car"} and d["total"] == len(mine)
    for p in mine[2:gc.INVENTORY_PIN_LIMIT + 1]:
        pin(p)
    e = _err(lambda: pin(mine[0]))     # лимит — та же ошибка, что на складе
    assert e.status_code == 409 and str(gc.INVENTORY_PIN_LIMIT) in e.detail
    pin(mine[1], on=False)
    d = plates_of(ME)
    assert sum(i["pinned"] for i in d["items"]) == gc.INVENTORY_PIN_LIMIT - 1
    assert d["items"][-1]["id"] in {_pid(mine[0]), _pid(mine[1])} and not d["items"][-1]["pinned"]
    assert all(i["liked_by_me"] is False for i in d["items"])
