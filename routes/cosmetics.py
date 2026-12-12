"""Косметика (шаг 20): каталог, покупка за лавры, надевание; косметика машины.

GET  /api/cosmetics                — каталог с состоянием игрока, надетое, вид
POST /api/cosmetics/buy            — купить предмет игрока за лавры {item_id}
POST /api/cosmetics/equip          — надеть или снять {type, item_id | null}
POST /api/garage/cosmetic/buy      — купить предмет на свою машину {uid, item_id}
POST /api/garage/cosmetic          — надеть или снять на машине {uid, slot, item_id | null}

Правила — services/cosmetics.py, каталог и цены — data/cosmetics.json (cosmetics_data).
Покупка — одна MongoDB-транзакция, как покупка машины (routes/cars.py): условное списание
лавров (лавры сгорают), запись в инвентарь, журнал transactions и событие history_events.
Внутри колбэка только операции с базой: колбэк может повториться. Баланс в /ws — после commit.
Ошибки правил отдаются с машинным кодом {"error", "code"} (как у рынка машин)."""
import time
from collections import deque
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError

import cars_data
import cosmetics_data as cd
import issuing as iss
from auth import get_current_user
from db import get_garage, get_transactions, get_user_cosmetics, get_users, make_transaction_doc
from routes.car_market import CodedHTTPException
from routes.garage import _item_by_car
from routes.profile import level_info
from services import car_items, cosmetics as cos, history, realtime
from services.realtime import publish_balance
from services.vip import is_vip_active

router = APIRouter(prefix="/api", tags=["cosmetics"])

ERR_NO_PROFILE = "Профиль не найден. Сначала пройдите регистрацию."
ERR_NO_CAR = "Этой машины нет в вашем гараже."
RATE_LIMIT_PER_SECOND = 4

_hits: dict[int, deque] = {}


def _rate_limit(user_id: int) -> None:
    now = time.monotonic()
    q = _hits.setdefault(user_id, deque())
    while q and now - q[0] >= 1.0:
        q.popleft()
    if len(q) >= RATE_LIMIT_PER_SECOND:
        raise HTTPException(429, "Слишком много запросов. Подождите секунду.")
    q.append(now)
    if len(_hits) > 5000:
        for uid in [u for u, d in _hits.items() if not d or now - d[-1] > 1.0]:
            _hits.pop(uid, None)


def _coded(e: cos.CosmeticError) -> CodedHTTPException:
    return CodedHTTPException(e.status, e.code, e.text)


async def _owned_ids(uid: int, session=None) -> set[str]:
    return {d["item_id"] async for d in get_user_cosmetics().find(
        {"user_id": uid}, {"item_id": 1}, session=session)}


_ME_FIELDS = {**cos.LOOK_FIELDS, "xp": 1, "laurels": 1}


async def _me(uid: int, session=None) -> dict:
    doc = await get_users().find_one({"telegram_id": uid}, _ME_FIELDS, session=session)
    if doc is None:
        raise HTTPException(404, ERR_NO_PROFILE)
    return doc


def _equipped(doc: dict) -> dict:
    """Что записано в слотах игрока (id), без проверки показа: {avatar, theme, tag, plate_anim}."""
    eq = doc.get("equipped") if isinstance(doc.get("equipped"), dict) else {}
    return {"avatar": doc.get("avatar"), **{s: eq.get(s) for s in cos.EQUIP_SLOTS}}


async def _state(uid: int) -> dict:
    """Ответ GET /api/cosmetics и действий: каталог с состоянием игрока."""
    doc = await _me(uid)
    owned = await _owned_ids(uid)
    level = level_info(doc.get("xp") or 0)["level"]
    vip = is_vip_active(doc)
    equipped = _equipped(doc)
    items = []
    for item in cd.all_items():
        out = cos.public_item(item)
        if item["type"] in cd.CAR_TYPES:
            out["for_car"] = True   # состояние — у каждой машины в гараже (garage.cosmetics)
        else:
            out["for_car"] = False
            out["owned"] = item["id"] in owned
            out["lock"] = cos.access(item, owned=item["id"] in owned, level=level, vip=vip)
            out["equipped"] = equipped.get(item["type"]) == item["id"]
        items.append(out)
    return {"items": items, "owned": sorted(owned), "equipped": equipped, "look": cos.public_look(doc),
            "level": level, "is_vip": vip, "laurels": doc.get("laurels", 0)}


@router.get("/cosmetics")
async def cosmetics_catalog(tg: dict = Depends(get_current_user)):
    return await _state(tg["id"])


class BuyIn(BaseModel):
    item_id: str


class EquipIn(BaseModel):
    type: str
    item_id: str | None = None


class CarBuyIn(BaseModel):
    uid: str
    item_id: str


class CarEquipIn(BaseModel):
    uid: str
    slot: str
    item_id: str | None = None


async def _debit(session, uid: int, price: int) -> dict:
    """Атомарное списание лавров: условие laurels >= price не даёт уйти в минус."""
    users = get_users()
    user = await users.find_one_and_update(
        {"telegram_id": uid, "laurels": {"$gte": price}}, {"$inc": {"laurels": -price}},
        projection={"laurels": 1}, return_document=ReturnDocument.AFTER, session=session)
    if user is None:
        cur = await users.find_one({"telegram_id": uid}, {"laurels": 1}, session=session)
        if cur is None:
            raise HTTPException(404, ERR_NO_PROFILE)
        raise CodedHTTPException(400, cos.NOT_ENOUGH_LAURELS,
                                 f"Не хватает лавров: нужно {price}, у вас {cur['laurels']}. Ничего не списано.")
    return user


# ---------- Предметы игрока ----------
@router.post("/cosmetics/buy")
async def buy_cosmetic(body: BuyIn, tg: dict = Depends(get_current_user)):
    uid = tg["id"]
    _rate_limit(uid)
    inv = get_user_cosmetics()
    now = datetime.now(timezone.utc)

    async def tx(session):
        have = await inv.find_one({"user_id": uid, "item_id": body.item_id}, {"_id": 1}, session=session)
        try:
            item = cos.check_buy(body.item_id, owned=have is not None, car=False)
        except cos.CosmeticError as e:
            raise _coded(e)
        price = item["price"]["amount"]   # цена из каталога, не от клиента
        user = await _debit(session, uid, price)
        await inv.insert_one({"user_id": uid, "item_id": item["id"], "acquired_at": now,
                              "source": "laurels"}, session=session)
        tx_res = await get_transactions().insert_one(
            make_transaction_doc(uid, "cosmetic_buy", -price, 0,
                                 {"item_id": item["id"], "type": item["type"], "title": item["title"],
                                  "price": price}), session=session)
        await history.record(session, history.COSMETIC_BOUGHT, [history.cosmetic_obj(item)],
                             from_id=None, to_id=uid, price=history.price(price),
                             ref_coll="transactions", ref_id=tx_res.inserted_id, created_at=now)
        return {"laurels": user["laurels"], "price": price}

    try:
        out = await iss.run_tx(tx)
    except DuplicateKeyError:   # страховка: индекс (user_id, item_id) сработал при гонке; всё откатилось
        raise CodedHTTPException(409, cos.ALREADY_OWNED, cos.ERR_TEXT[cos.ALREADY_OWNED])
    await publish_balance(uid, "cosmetic_buy", out["laurels"])
    realtime.publish_sync(uid, ("cosmetics",))   # шаг 24: «Оформление» на других устройствах
    return {"ok": True, "item_id": body.item_id, "price": out["price"], **await _state(uid)}


@router.post("/cosmetics/equip")
async def equip_cosmetic(body: EquipIn, tg: dict = Depends(get_current_user)):
    """Надеть предмет в слот типа или снять (item_id = null). Аватар снять нельзя: null ставит
    аватар по умолчанию."""
    uid = tg["id"]
    _rate_limit(uid)
    if body.type not in cd.PLAYER_TYPES:
        raise CodedHTTPException(400, cos.WRONG_TYPE, "Неизвестный тип предмета.")
    if body.item_id is None:
        if body.type == "avatar":
            upd = {"$set": {"avatar": cd.DEFAULT_AVATAR}}
        else:
            upd = {"$unset": {f"equipped.{body.type}": ""}}
        if (await get_users().update_one({"telegram_id": uid}, upd)).matched_count == 0:
            raise HTTPException(404, ERR_NO_PROFILE)
        return {"ok": True, **await _state(uid)}

    async def tx(session):
        doc = await _me(uid, session)
        try:
            item = await set_player_slot(session, uid, doc, body.type, body.item_id)
        except cos.CosmeticError as e:
            raise _coded(e)
        return item

    await iss.run_tx(tx)
    realtime.publish_sync(uid, ("cosmetics", "profile"))   # шаг 24: надетое видно в профиле
    return {"ok": True, **await _state(uid)}


async def set_player_slot(session, uid: int, doc: dict, itype: str, item_id) -> dict:
    """Проверяет доступ и пишет предмет в слот игрока (внутри транзакции).
    Общая точка для /api/cosmetics/equip и смены аватара в POST /api/profile."""
    owned = await _owned_ids(uid, session)
    item = cos.check_equip(itype, item_id, owned_ids=owned,
                           level=level_info(doc.get("xp") or 0)["level"], vip=is_vip_active(doc))
    field = "avatar" if itype == "avatar" else f"equipped.{itype}"
    await get_users().update_one({"telegram_id": uid}, {"$set": {field: item["id"]}}, session=session)
    return item


# ---------- Косметика машины ----------
async def _my_car(session, uid: int, car_uid: str) -> dict:
    if not car_items.is_uid(car_uid):
        raise HTTPException(400, "Некорректный id машины.")
    doc = await get_garage().find_one({"uid": car_uid, "user_id": uid}, session=session)
    if doc is None:
        raise HTTPException(404, ERR_NO_CAR)
    return doc


@router.post("/garage/cosmetic/buy")
async def buy_car_cosmetic(body: CarBuyIn, tg: dict = Depends(get_current_user)):
    """Купить предмет на свою машину. Купленное лежит на машине (garage.cosmetics.owned)
    и уходит с ней к новому владельцу; при продаже магазину пропадает, лавры не возвращаются."""
    uid = tg["id"]
    _rate_limit(uid)
    garage = get_garage()
    now = datetime.now(timezone.utc)

    async def tx(session):
        doc = await _my_car(session, uid, body.uid)
        try:
            if doc.get("listing_id") is not None:
                raise cos.CosmeticError(409, cos.CAR_LISTED)
            item = cos.check_buy(body.item_id, owned=body.item_id in cos.car_owned(doc), car=True)
        except cos.CosmeticError as e:
            raise _coded(e)
        price = item["price"]["amount"]
        user = await _debit(session, uid, price)
        # Условие в фильтре: машина всё ещё моя, не выставлена и предмета на ней нет
        res = await garage.update_one(
            {"_id": doc["_id"], "user_id": uid, "listing_id": None, "cosmetics.owned": {"$ne": item["id"]}},
            {"$addToSet": {"cosmetics.owned": item["id"]}}, session=session)
        if res.matched_count == 0:
            raise CodedHTTPException(409, cos.CAR_LISTED, "Машина изменилась. Обновите гараж и попробуйте снова.")
        car = cars_data.get_car(doc["car_id"]) or {"car_id": doc["car_id"]}
        tx_res = await get_transactions().insert_one(
            make_transaction_doc(uid, "car_cosmetic_buy", -price, 0,
                                 {"item_id": item["id"], "type": item["type"], "title": item["title"],
                                  "price": price, "car_id": doc["car_id"], "uid": doc.get("uid")}),
            session=session)
        await history.record(session, history.COSMETIC_BOUGHT,
                             [history.cosmetic_obj(item), history.car_obj(car, doc.get("uid"))],
                             from_id=None, to_id=uid, price=history.price(price),
                             ref_coll="transactions", ref_id=tx_res.inserted_id, created_at=now)
        return {"laurels": user["laurels"], "price": price, "car_id": doc["car_id"]}

    out = await iss.run_tx(tx)
    await publish_balance(uid, "car_cosmetic_buy", out["laurels"])
    realtime.publish_sync(uid, ("cars", "cosmetics"))   # шаг 24
    return {"ok": True, "item_id": body.item_id, "price": out["price"], "laurels": out["laurels"],
            "item": await _item_by_car(uid, out["car_id"])}


@router.post("/garage/cosmetic")
async def equip_car_cosmetic(body: CarEquipIn, tg: dict = Depends(get_current_user)):
    """Надеть предмет на свою машину или снять (item_id = null). Пока машина на рынке — нельзя."""
    uid = tg["id"]
    _rate_limit(uid)
    garage = get_garage()

    async def tx(session):
        doc = await _my_car(session, uid, body.uid)
        try:
            if body.slot not in cd.CAR_TYPES.values():
                raise cos.CosmeticError(400, cos.WRONG_TYPE, "Неизвестный слот машины.")
            if doc.get("listing_id") is not None:
                raise cos.CosmeticError(409, cos.CAR_LISTED)
            if body.item_id is not None:
                cos.check_car_equip(body.slot, body.item_id, doc)
        except cos.CosmeticError as e:
            raise _coded(e)
        field = f"cosmetics.equipped.{body.slot}"
        upd = {"$set": {field: body.item_id}} if body.item_id is not None else {"$unset": {field: ""}}
        res = await garage.update_one({"_id": doc["_id"], "user_id": uid, "listing_id": None}, upd,
                                      session=session)
        if res.matched_count == 0:
            raise CodedHTTPException(409, cos.CAR_LISTED, cos.ERR_TEXT[cos.CAR_LISTED])
        return doc["car_id"]

    car_id = await iss.run_tx(tx)
    realtime.publish_sync(uid, ("cars", "cosmetics"))   # шаг 24
    return {"ok": True, "item": await _item_by_car(uid, car_id)}
