"""Шаг 20: косметика — каталог и его проверка, доступ и надевание, публичный вид игрока,
покупка за лавры (транзакция, откат, повтор), косметика машины (покупка, надевание, запрет
на рынке, переход к покупателю), выдача и изъятие админом, события истории, смена аватара."""
import asyncio
import json
from datetime import datetime, timedelta, timezone

import pytest
from bson import ObjectId
from fastapi import HTTPException

import cars_data
import cosmetics_data as cd
import issuing
from history_fakes import FakeDB
from routes import admin as admin_route
from routes import car_market
from routes import cars as cars_route
from routes import cosmetics as cos_route
from routes import garage as garage_route
from routes import profile as profile_route
from services import car_items, cosmetics, history
from services import likes as likes_service

ME, OTHER = 101, 202
NOW = datetime.now(timezone.utc)


def run(coro):
    return asyncio.run(coro)


async def _noop(*_a, **_k):
    return None


def _raw_catalog():
    return json.loads(cd.CATALOG_PATH.read_text(encoding="utf-8"))


# Тестовый каталог: боевой + сигналы машины (в боевом каталоге их пока нет)
SIGNALS = [
    {"id": "sig_free", "type": "car_signal", "title": "Гудок", "rarity": "common",
     "price": {"kind": "free"}, "available": True, "params": {}, "sort": 10},
    {"id": "sig_horn", "type": "car_signal", "title": "Сирена", "rarity": "rare",
     "price": {"kind": "laurels", "amount": 30}, "available": True, "params": {"sound": "siren"}, "sort": 20},
]


@pytest.fixture
def catalog(tmp_path):
    raw = _raw_catalog()
    raw["items"] += SIGNALS
    path = tmp_path / "cosmetics.json"
    path.write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")
    cd.load(path)
    yield
    cd.load()   # вернуть боевой каталог для остальных тестов


@pytest.fixture
def db(monkeypatch, catalog):
    if not cars_data._loaded:
        cars_data.load()
    fake = FakeDB()
    fake.users.docs = [{"_id": ObjectId(), "telegram_id": uid, "nickname": f"P{uid}", "avatar": "car",
                        "laurels": 1000, "xp": 0} for uid in (ME, OTHER)]
    fake.patch(monkeypatch, issuing, history, cos_route, garage_route, admin_route, profile_route,
               cars_route, car_market, car_items, likes_service)
    for mod in (cos_route, cars_route, car_market):
        monkeypatch.setattr(mod, "_rate_limit", lambda *a: None)
        if hasattr(mod, "publish_balance"):
            monkeypatch.setattr(mod, "publish_balance", _noop)
    monkeypatch.setenv("ADMIN_TG_IDS", str(ME))
    return fake


def _user(db, uid=ME):
    return next(u for u in db.users.docs if u["telegram_id"] == uid)


def _err(fn):
    with pytest.raises(HTTPException) as e:
        fn()
    return e.value.status_code, getattr(e.value, "code", None)


def buy(item_id, uid=ME):
    return run(cos_route.buy_cosmetic(cos_route.BuyIn(item_id=item_id), {"id": uid}))


def equip(itype, item_id, uid=ME):
    return run(cos_route.equip_cosmetic(cos_route.EquipIn(type=itype, item_id=item_id), {"id": uid}))


def _events(db, etype=None):
    return [e for e in db.history_events.docs if etype is None or e["type"] == etype]


# ---------- Каталог ----------
def test_real_catalog_loads_and_keeps_old_avatar_ids():
    cd.load()
    ids = [i["id"] for i in cd.items_of("avatar")]
    svg = ["car", "gentleman", "helmet", "crown", "plate", "key", "wheel", "trophy"]
    assert ids[:8] == svg   # шаг 22: картинки добавляются после 8 прежних SVG
    assert all(i["price"]["kind"] == "free" for i in cd.items_of("avatar") if i["id"] in svg)
    kinds = {i["price"]["kind"] for i in cd.items_of("tag")}
    assert {"free", "laurels", "vip", "level"} <= kinds
    assert "car_color" not in cd.TYPES   # цвет машины отложен (шаг 20)
    assert cosmetics.free_avatar_ids()[0] == "car"


@pytest.mark.parametrize("patch, needle", [
    ({"type": "car_color"}, "type"),
    ({"rarity": "gold"}, "rarity"),
    ({"price": {"kind": "laurels"}}, "price.amount"),
    ({"price": {"kind": "free", "amount": 5}}, "нет amount"),
    ({"price": {"kind": "gems"}}, "price.kind"),
    ({"available": "yes"}, "available"),
    ({"params": []}, "params"),
    ({"sort": 1.5}, "sort"),
    ({"extra": 1}, "лишние поля"),
    ({"id": "Bad-Id"}, "id"),
    ({"title": ""}, "title"),
])
def test_validate_catalog_reports_errors(patch, needle):
    raw = _raw_catalog()
    raw["items"][-1] = {**raw["items"][-1], **patch}
    with pytest.raises(cd.CatalogError) as e:
        cd.validate_catalog(raw)
    assert needle in str(e.value)


def test_validate_catalog_rejects_duplicates_vip_car_items_and_missing_default():
    raw = _raw_catalog()
    raw["items"].append(dict(raw["items"][-1]))
    with pytest.raises(cd.CatalogError, match="повторный id"):
        cd.validate_catalog(raw)
    raw = _raw_catalog()
    raw["items"].append({**SIGNALS[0], "id": "sig_vip", "price": {"kind": "vip"}})
    with pytest.raises(cd.CatalogError, match="косметика машины"):
        cd.validate_catalog(raw)
    raw = _raw_catalog()
    raw["items"] = [i for i in raw["items"] if i["id"] != cd.DEFAULT_AVATAR]
    with pytest.raises(cd.CatalogError, match="по умолчанию"):
        cd.validate_catalog(raw)


# ---------- Шаг 22: темы и аватары-картинки ----------
# Шкала редкости шага 22: бесплатно — common, до 300 — rare, до 600 — epic, от 1200 и VIP — legendary
def _rarity_for(price: dict) -> str:
    if price["kind"] == "free":
        return "common"
    if price["kind"] == "vip":
        return "legendary"
    amount = price["amount"]
    return "rare" if amount <= 300 else "epic" if amount <= 600 else "legendary"


def test_real_catalog_themes_and_image_avatars():
    cd.load()
    themes = {i["id"]: i for i in cd.items_of("theme")}
    assert list(themes) == ["garage", "workshop", "tunnel", "office", "port", "skyline", "penthouse", "patrol"]
    assert {k for k, v in themes.items() if v["price"]["kind"] == "free"} == {"garage", "workshop"}
    assert themes["patrol"]["price"] == {"kind": "vip"}
    images = [i for i in cd.items_of("avatar") if i["params"].get("image")]
    assert [i["id"] for i in images] == ["keys", "sedan", "racer", "limo"]
    assert all(i["price"]["kind"] == "laurels" for i in images)
    for item in list(themes.values()) + images:
        assert item["rarity"] == _rarity_for(item["price"]), item["id"]
        files = cd.asset_files(item)
        assert len(files) == 2 and all((cd.ASSETS_DIR / f).is_file() for f in files)
    assert cd.asset_files(cd.get_item("car")) == () and cd.asset_files(cd.get_item("tag_vip")) == ()


def test_every_svg_avatar_is_drawn_in_profile_js():
    """Аватар без params.image рисуется SVG из static/js/profile.js (клиент строит путь к картинке
    для всех остальных id): каждому такому аватару нужен свой SVG, картинкам — нет."""
    import re
    src = (cd.BASE_DIR / "static" / "js" / "profile.js").read_text(encoding="utf-8")
    block = re.search(r"const AVATARS = \{(.*?)\n\};", src, re.S)
    assert block, "в profile.js не найден словарь AVATARS"
    drawn = set(re.findall(r"^\s*([a-z0-9_]+):", block.group(1), re.M))
    cd.load()
    svg = {i["id"] for i in cd.items_of("avatar") if not i["params"].get("image")}
    images = {i["id"] for i in cd.items_of("avatar") if i["params"].get("image")}
    assert svg <= drawn, f"нет SVG для {sorted(svg - drawn)}"
    assert not images & drawn, "аватар-картинка не должна перекрываться SVG с тем же id"


def _assets(tmp_path, skip=()):
    """Копия картинок боевого каталога во временной папке без файлов из skip."""
    import shutil
    for item in cd.all_items():
        for rel in cd.asset_files(item):
            if rel in skip:
                continue
            (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(cd.ASSETS_DIR / rel, tmp_path / rel)
    return tmp_path


@pytest.mark.parametrize("missing", ["themes/port_thumb.webp", "themes/patrol.webp",
                                     "avatars/limo_s.webp", "avatars/keys.webp"])
def test_missing_image_stops_catalog(tmp_path, missing):
    cd.load()
    assets = _assets(tmp_path, skip={missing})
    with pytest.raises(cd.CatalogError) as e:
        cd.validate_catalog(_raw_catalog(), assets)
    assert f"нет картинки static/cosmetics/{missing}" in str(e.value)
    cd.validate_catalog(_raw_catalog(), _assets(tmp_path))   # все файлы на месте — ошибок нет


@pytest.mark.parametrize("patch, needle", [
    ({"id": "car", "params": {"image": True}}, "по умолчанию"),
    ({"id": "crown", "params": {"image": "yes"}}, "params.image"),
    ({"id": "tag_vip", "params": {"image": True}}, "params.image"),
])
def test_validate_image_flag(patch, needle):
    raw = _raw_catalog()
    for n, item in enumerate(raw["items"]):
        if item["id"] == patch["id"]:
            raw["items"][n] = {**item, **patch}
    with pytest.raises(cd.CatalogError, match=needle):
        cd.validate_catalog(raw)


def test_theme_equip_rules(db):
    equip("theme", "garage")   # бесплатная тема — без покупки
    assert _user(db)["equipped"] == {"theme": "garage"}
    assert _err(lambda: equip("theme", "penthouse"))[1] == cosmetics.NOT_OWNED
    assert _err(lambda: equip("theme", "patrol"))[1] == cosmetics.NEED_VIP
    assert _err(lambda: equip("theme", "keys"))[1] == cosmetics.WRONG_TYPE
    assert _err(lambda: equip("avatar", "garage"))[1] == cosmetics.WRONG_TYPE
    out = buy("tunnel")
    assert out["laurels"] == 1000 - 300
    out = equip("theme", "tunnel")
    assert out["look"]["theme"] == {"id": "tunnel", "title": "Тоннель", "rarity": "rare", "params": {}}
    equip("theme", None)
    assert _user(db)["equipped"] == {} and equip("theme", None)["look"]["theme"] is None


def test_vip_theme_hidden_after_vip_ends(db):
    _user(db)["vip_until"] = NOW + timedelta(days=1)
    equip("theme", "patrol")
    assert cosmetics.public_look(_user(db))["theme"]["id"] == "patrol"
    _user(db)["vip_until"] = NOW - timedelta(seconds=1)
    assert cosmetics.public_look(_user(db))["theme"] is None   # дефолтный вид, запись не трогаем
    assert _user(db)["equipped"] == {"theme": "patrol"}


def test_image_avatar_bought_and_equipped(db):
    assert _err(lambda: equip("avatar", "limo"))[1] == cosmetics.NOT_OWNED
    with pytest.raises(HTTPException):   # при регистрации — только бесплатные
        profile_route.check_avatar("keys")
    buy("keys")
    out = equip("avatar", "keys")
    assert _user(db)["avatar"] == "keys" and out["look"]["avatar"] == "keys"
    assert cosmetics.look_fields(_user(db))["avatar"] == "keys"
    assert "keys" not in cosmetics.free_avatar_ids()   # боты дуэлей — только бесплатные SVG


def test_cosmetic_images_are_served_with_cache():
    from fastapi.testclient import TestClient

    import main
    client = TestClient(main.app)   # без lifespan: база не нужна
    resp = client.get("/static/cosmetics/themes/garage_thumb.webp")
    assert resp.status_code == 200 and resp.headers["content-type"] == "image/webp"
    assert resp.headers["cache-control"] == "public, max-age=86400"
    assert resp.content == (cd.ASSETS_DIR / "themes" / "garage_thumb.webp").read_bytes()
    resp = client.get("/static/cosmetics/avatars/keys_s.webp")
    assert resp.status_code == 200 and resp.headers["content-type"] == "image/webp"
    assert client.get("/static/cosmetics/avatars/nope.webp").status_code == 404
    assert client.get("/static/style.css").headers["cache-control"] == "no-cache"   # остальное — как было


# ---------- Доступ и вид ----------
def test_access_rules(catalog):
    item = cd.get_item
    assert cosmetics.access(item("tag_rookie"), owned=False, level=1, vip=False) is None
    assert cosmetics.access(item("tag_driver"), owned=False, level=1, vip=False) == cosmetics.NOT_OWNED
    assert cosmetics.access(item("tag_driver"), owned=True, level=1, vip=False) is None
    assert cosmetics.access(item("tag_vip"), owned=False, level=1, vip=False) == cosmetics.NEED_VIP
    assert cosmetics.access(item("tag_vip"), owned=False, level=1, vip=True) is None
    assert cosmetics.access(item("tag_veteran"), owned=False, level=9, vip=False) == cosmetics.NEED_LEVEL
    assert cosmetics.access(item("tag_veteran"), owned=False, level=10, vip=False) is None
    assert cosmetics.access(item("tag_founder"), owned=False, level=99, vip=True) == cosmetics.NOT_OWNED


def test_check_equip_errors(catalog):
    def code(*a, **kw):
        with pytest.raises(cosmetics.CosmeticError) as e:
            cosmetics.check_equip(*a, **kw)
        return e.value.status, e.value.code
    base = {"owned_ids": set(), "level": 1, "vip": False}
    assert code("tag", "nope", **base) == (404, cosmetics.NOT_FOUND)
    assert code("tag", "crown", **base) == (400, cosmetics.WRONG_TYPE)
    assert code("car_signal", "sig_free", **base) == (400, cosmetics.WRONG_TYPE)
    assert code("tag", "tag_vip", **base) == (403, cosmetics.NEED_VIP)
    assert code("tag", "tag_veteran", **base) == (403, cosmetics.NEED_LEVEL)
    assert code("tag", "tag_driver", **base) == (403, cosmetics.NOT_OWNED)
    assert cosmetics.check_equip("tag", "tag_driver", owned_ids={"tag_driver"}, level=1, vip=False)


def test_public_look_hides_expired_vip_and_removed_items(catalog):
    doc = {"avatar": "crown", "equipped": {"tag": "tag_vip"},
           "vip_until": NOW + timedelta(days=1)}
    look = cosmetics.public_look(doc)
    assert look["avatar"] == "crown" and look["tag"]["id"] == "tag_vip"
    assert set(look["tag"]) == {"id", "title", "rarity", "params"}   # без цены
    # VIP закончился: тег молча не показывается, документ не меняется
    doc["vip_until"] = NOW - timedelta(seconds=1)
    assert cosmetics.public_look(doc)["tag"] is None
    assert doc["equipped"] == {"tag": "tag_vip"}
    # VIP продлён: надетое возвращается
    doc["vip_until"] = NOW + timedelta(days=30)
    assert cosmetics.public_look(doc)["tag"]["id"] == "tag_vip"
    # Убранный из каталога предмет и чужой тип в слоте — значение по умолчанию
    assert cosmetics.public_look({"avatar": "gone", "equipped": {"tag": "crown"}}) == {
        "avatar": cd.DEFAULT_AVATAR, "theme": None, "tag": None, "plate_anim": None}
    assert cosmetics.public_look(None) is None
    assert cosmetics.look_fields(None) == {"avatar": None, "look": None}


def test_seller_fields_prefers_current_nickname():
    assert cosmetics.seller_fields("Old", None) == {"seller_nickname": "Old", "seller_look": None}
    out = cosmetics.seller_fields("Old", {"nickname": "New", "avatar": "key"})
    assert out["seller_nickname"] == "New" and out["seller_look"]["avatar"] == "key"


# ---------- Покупка и надевание ----------
def test_state_lists_items_with_locks(db):
    state = run(cos_route.cosmetics_catalog({"id": ME}))
    by_id = {i["id"]: i for i in state["items"]}
    assert by_id["tag_rookie"]["lock"] is None
    assert by_id["tag_driver"]["lock"] == cosmetics.NOT_OWNED
    assert by_id["tag_vip"]["lock"] == cosmetics.NEED_VIP
    assert by_id["sig_horn"]["for_car"] is True and "lock" not in by_id["sig_horn"]
    assert state["equipped"]["avatar"] == "car" and state["laurels"] == 1000


def test_buy_debits_writes_inventory_transaction_and_event(db):
    out = buy("tag_driver")
    assert out["price"] == 50 and out["laurels"] == 950 and _user(db)["laurels"] == 950
    assert [(d["user_id"], d["item_id"], d["source"]) for d in db.user_cosmetics.docs] == [
        (ME, "tag_driver", "laurels")]
    tx = db.transactions.docs[-1]
    assert tx["type"] == "cosmetic_buy" and tx["laurels"] == -50
    ev = _events(db, history.COSMETIC_BOUGHT)
    assert len(ev) == 1 and ev[0]["to_id"] == ME and ev[0]["objects"][0]["kind"] == "cosmetic"
    assert ev[0]["objects"][0]["item_id"] == "tag_driver"
    # повтор — 409 already_owned, лавры не списаны
    assert _err(lambda: buy("tag_driver")) == (409, cosmetics.ALREADY_OWNED)
    assert _user(db)["laurels"] == 950 and len(db.user_cosmetics.docs) == 1


@pytest.mark.parametrize("item_id, code", [
    ("tag_rookie", cosmetics.NOT_FOR_SALE), ("tag_vip", cosmetics.NOT_FOR_SALE),
    ("tag_veteran", cosmetics.NOT_FOR_SALE), ("tag_founder", cosmetics.NOT_FOR_SALE),
    ("nope", cosmetics.NOT_FOUND), ("sig_horn", cosmetics.WRONG_TYPE),
])
def test_buy_refuses_non_laurel_items(db, item_id, code):
    status, got = _err(lambda: buy(item_id))
    assert got == code
    assert _user(db)["laurels"] == 1000 and not db.user_cosmetics.docs and not _events(db)


def test_buy_without_laurels_and_rollback(db):
    _user(db)["laurels"] = 10
    assert _err(lambda: buy("tag_driver"))[:2] == (400, "not_enough_laurels")   # машинный код для клиента
    assert _user(db)["laurels"] == 10 and not db.user_cosmetics.docs
    _user(db)["laurels"] = 1000
    db.fail_commit = True
    with pytest.raises(RuntimeError):
        buy("tag_driver")
    assert _user(db)["laurels"] == 1000 and not db.user_cosmetics.docs
    assert not db.transactions.docs and not _events(db)


def test_equip_and_unequip(db):
    assert _err(lambda: equip("tag", "tag_driver"))[1] == cosmetics.NOT_OWNED
    buy("tag_driver")
    out = equip("tag", "tag_driver")
    assert _user(db)["equipped"] == {"tag": "tag_driver"} and out["look"]["tag"]["id"] == "tag_driver"
    equip("tag", None)
    assert _user(db)["equipped"] == {}
    equip("avatar", "trophy")
    assert _user(db)["avatar"] == "trophy"
    equip("avatar", None)
    assert _user(db)["avatar"] == cd.DEFAULT_AVATAR
    assert _err(lambda: equip("car_signal", "sig_free"))[1] == cosmetics.WRONG_TYPE
    assert _err(lambda: equip("tag", "tag_veteran"))[1] == cosmetics.NEED_LEVEL
    assert _err(lambda: equip("tag", "tag_vip"))[1] == cosmetics.NEED_VIP
    _user(db)["vip_until"] = NOW + timedelta(days=1)
    equip("tag", "tag_vip")
    assert _user(db)["equipped"]["tag"] == "tag_vip"
    assert not db.user_cosmetics.docs or {d["item_id"] for d in db.user_cosmetics.docs} == {"tag_driver"}


def test_level_item_unlocks_by_xp(db):
    xp = 0
    while profile_route.level_info(xp)["level"] < 10:
        xp += 50
    _user(db)["xp"] = xp
    equip("tag", "tag_veteran")
    assert _user(db)["equipped"]["tag"] == "tag_veteran"


def test_profile_avatar_change_uses_catalog(db):
    run(profile_route.update_profile(profile_route.ProfileIn(avatar="helmet"), {"id": ME}))
    assert _user(db)["avatar"] == "helmet"
    with pytest.raises(HTTPException) as e:
        run(profile_route.update_profile(profile_route.ProfileIn(avatar="tag_rookie"), {"id": ME}))
    assert e.value.status_code == 400
    assert profile_route.check_avatar("crown") == "crown"


# ---------- Косметика машины ----------
def _my_car(db, uid=ME):
    car = cars_data.all_cars()[0]
    run(cars_route.buy_car(cars_route.CarIn(car_id=car["car_id"]), {"id": uid}))
    return next(g for g in db.garage.docs if g["user_id"] == uid)


def _g(db, car_uid):
    """Свежая запись гаража: откат транзакции в FakeDB заменяет документы копиями."""
    return next(x for x in db.garage.docs if x["uid"] == car_uid)


def car_buy(car_uid, item_id, uid=ME):
    return run(cos_route.buy_car_cosmetic(cos_route.CarBuyIn(uid=car_uid, item_id=item_id), {"id": uid}))


def car_equip(car_uid, item_id, uid=ME, slot="signal"):
    return run(cos_route.equip_car_cosmetic(
        cos_route.CarEquipIn(uid=car_uid, slot=slot, item_id=item_id), {"id": uid}))


def test_car_cosmetic_buy_equip_and_event(db):
    g = _my_car(db)
    before = _user(db)["laurels"]
    out = car_buy(g["uid"], "sig_horn")
    assert out["laurels"] == before - 30
    assert g["cosmetics"]["owned"] == ["sig_horn"]
    assert out["item"]["cosmetics"]["owned"] == ["sig_horn"]
    assert not db.user_cosmetics.docs   # в инвентарь игрока не попадает
    ev = _events(db, history.COSMETIC_BOUGHT)[-1]
    assert [o["kind"] for o in ev["objects"]] == ["cosmetic", "car"]
    assert db.transactions.docs[-1]["type"] == "car_cosmetic_buy"
    assert _err(lambda: car_buy(g["uid"], "sig_horn"))[1] == cosmetics.ALREADY_OWNED
    assert _err(lambda: car_buy(g["uid"], "tag_driver"))[1] == cosmetics.WRONG_TYPE
    assert _err(lambda: car_buy(g["uid"], "sig_free"))[1] == cosmetics.NOT_FOR_SALE
    out = car_equip(g["uid"], "sig_horn")
    assert out["item"]["cosmetics"]["equipped"]["signal"]["id"] == "sig_horn"
    car_equip(g["uid"], "sig_free")   # бесплатный — без покупки
    assert _g(db, g["uid"])["cosmetics"]["equipped"] == {"signal": "sig_free"}
    car_equip(g["uid"], None)
    assert _g(db, g["uid"])["cosmetics"]["equipped"] == {}
    assert _err(lambda: car_equip(g["uid"], "sig_horn", slot="color"))[1] == cosmetics.WRONG_TYPE
    assert _err(lambda: car_buy(g["uid"], "sig_horn", uid=OTHER))[0] == 404   # чужая машина


def test_car_cosmetic_blocked_while_listed_and_goes_with_car(db):
    g = _my_car(db)
    car_buy(g["uid"], "sig_horn")
    car_equip(g["uid"], "sig_horn")
    run(car_market.list_car(ME, g["uid"], 500))
    laurels = _user(db)["laurels"]
    assert _err(lambda: car_equip(g["uid"], None)) == (409, cosmetics.CAR_LISTED)
    assert _err(lambda: car_equip(g["uid"], "sig_free")) == (409, cosmetics.CAR_LISTED)
    with pytest.raises(cosmetics.CosmeticError):
        cosmetics.check_car_equip("signal", "sig_free", _g(db, g["uid"]))
    assert _err(lambda: car_buy(g["uid"], "sig_horn"))[1] == cosmetics.CAR_LISTED
    assert _user(db)["laurels"] == laurels
    # Покупатель получает машину вместе с косметикой
    lot = db.car_listings.docs[-1]
    run(car_market.buy_car_listing(OTHER, lot["_id"]))
    g2 = _g(db, g["uid"])
    assert g2["user_id"] == OTHER and g2["cosmetics"]["owned"] == ["sig_horn"]
    assert cosmetics.car_look(g2)["signal"]["id"] == "sig_horn"


def test_car_cosmetic_rollback(db):
    g = _my_car(db)
    laurels = _user(db)["laurels"]
    db.fail_commit = True
    with pytest.raises(RuntimeError):
        car_buy(g["uid"], "sig_horn")
    g = next(x for x in db.garage.docs if x["uid"] == g["uid"])
    assert _user(db)["laurels"] == laurels and not (g.get("cosmetics") or {}).get("owned")
    assert not _events(db, history.COSMETIC_BOUGHT)


# ---------- Админ ----------
def grant(item_id, car_uid=None, user_id=None):
    return run(admin_route.admin_cosmetic_grant(
        admin_route.CosmeticAdminIn(item_id=item_id, uid=car_uid, user_id=user_id), ME))


def remove(item_id, car_uid=None, user_id=None):
    return run(admin_route.admin_cosmetic_remove(
        admin_route.CosmeticAdminIn(item_id=item_id, uid=car_uid, user_id=user_id), ME))


def test_admin_grant_and_remove_for_other_player(db):
    """Фаза 3: админ выдаёт и забирает предмет у игрока по id; события — на игрока, в журнале — оба id."""
    grant("tag_founder", user_id=OTHER)
    assert [(d["user_id"], d["item_id"]) for d in db.user_cosmetics.docs] == [(OTHER, "tag_founder")]
    assert _events(db, history.COSMETIC_GRANTED)[-1]["to_id"] == OTHER
    equip("tag", "tag_founder", uid=OTHER)
    remove("tag_founder", user_id=OTHER)
    assert not db.user_cosmetics.docs and "tag" not in _user(db, OTHER).get("equipped", {})
    assert _events(db, history.COSMETIC_REMOVED)[-1]["from_id"] == OTHER
    assert [(a["action"], a["payload"]["user_id"]) for a in db.admin_log.docs][-2:] == [
        ("cosmetic_grant", OTHER), ("cosmetic_remove", OTHER)]
    assert _err(lambda: grant("tag_founder", user_id=999))[0] == 404     # нет такого игрока
    assert not db.user_cosmetics.docs


def test_admin_grant_and_remove_player_item(db):
    grant("tag_founder")
    assert [(d["item_id"], d["source"]) for d in db.user_cosmetics.docs] == [("tag_founder", "admin")]
    ev = _events(db, history.COSMETIC_GRANTED)[-1]
    assert ev["source"] == history.SOURCE_ADMIN and ev["to_id"] == ME
    assert _err(lambda: grant("tag_founder"))[0] == 409
    assert _err(lambda: grant("tag_rookie"))[0] == 400     # бесплатное и так у всех
    equip("tag", "tag_founder")
    laurels = _user(db)["laurels"]
    remove("tag_founder")
    assert not db.user_cosmetics.docs and _user(db)["equipped"] == {}
    assert _user(db)["laurels"] == laurels                 # лавры не возвращаются
    ev = _events(db, history.COSMETIC_REMOVED)[-1]
    assert ev["source"] == history.SOURCE_ADMIN and ev["from_id"] == ME
    assert _err(lambda: remove("tag_founder"))[0] == 404
    assert {a["action"] for a in db.admin_log.docs} >= {"cosmetic_grant", "cosmetic_remove"}


def test_admin_remove_bought_item_keeps_laurels_spent(db):
    buy("tag_collector")
    equip("tag", "tag_collector")
    remove("tag_collector")
    assert _user(db)["laurels"] == 800 and "tag" not in _user(db)["equipped"]


def test_admin_car_item(db):
    g = _my_car(db)
    assert _err(lambda: grant("sig_horn"))[0] == 400        # нужен uid машины
    grant("sig_horn", g["uid"])
    assert _g(db, g["uid"])["cosmetics"]["owned"] == ["sig_horn"]
    car_equip(g["uid"], "sig_horn")
    remove("sig_horn", g["uid"])
    assert _g(db, g["uid"])["cosmetics"] == {"owned": [], "equipped": {}}
    assert [o["kind"] for o in _events(db, history.COSMETIC_REMOVED)[-1]["objects"]] == ["cosmetic", "car"]


def test_history_public_object_for_cosmetic(catalog):
    obj = history.cosmetic_obj(cd.get_item("tag_driver"))
    assert history.object_key(obj) == history.cosmetic_key("tag_driver")
    pub = history.public_object(obj)
    assert pub["kind"] == "cosmetic" and pub["item_id"] == "tag_driver" and pub["title"] == "Водила"
