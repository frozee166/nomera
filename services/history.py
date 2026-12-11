"""Журнал событий (шаг 13Б): одна запись на каждую смену владельца номера или машины.

Событие пишется функцией record() ВНУТРИ той же MongoDB-транзакции, что и смена владельца,
поэтому при откате события тоже нет. Внутри только вставка в базу: колбэк with_transaction
может выполниться повторно, документ события каждый раз строится заново.

Документ history_events:
  type         — один из EVENT_TYPES;
  objects      — [{kind:"plate", country, key, display, rarity, region}
                  | {kind:"car", car_id, title, tier, uid?}   uid — экземпляр машины (шаг 18А)
                  | {kind:"cosmetic", item_id, type, title, rarity}];   шаг 20
  object_keys  — ["plate:RU:A777AA77", "car:12", "car-item:k7m2q9x4pa", "cosmetic:tag_vip"] для
                 индекса истории номера, модели машины, экземпляра машины и предмета косметики;
  from_id, to_id — Telegram ID участников или None (система, магазин, сожжение);
  actors       — участники без None, для истории игрока;
  source       — откуда получен/где сожжён номер: spin, upgrade, craft; у car_granted/car_removed
                 и cosmetic_granted/cosmetic_removed — "admin" (иначе None);
  price        — {amount, currency, ...} или None;
  trade        — условия обмена {trade_id, give, want, give_laurels, want_laurels} или None;
  result       — итог апгрейдера/мастерской для «сожжён» или None;
  ref          — {coll, id}: исходная запись (sales, trades, transactions, upgrade_log, plates);
  dedup_key    — «тип:коллекция:id» только у типов из DEDUP_TYPES (их восстанавливает добор
                 прошлого): живая запись и добор не дублируются. У остальных поля НЕТ;
                 уникальный индекс частичный (только строки), поэтому они не конфликтуют;
  backfilled   — событие восстановлено скриптом добора;
  created_at.

Установка номера на машину, pending и LEGACY-крутка в журнал не пишутся (см. AGENTS.md).
Админские выдача и изъятие машины пишутся с шага 18А (car_granted / car_removed, source="admin");
админские операции с номерами и лаврами — по-прежнему только в admin_log."""
from datetime import datetime, timedelta, timezone

import history_config as hc
from db import get_history_events
from services import cosmetics

PLATE_RECEIVED = "plate_received"   # получен: крутка (claim), апгрейдер, мастерская
PLATE_MARKET = "plate_market"       # продан на рынке: from — продавец, to — покупатель
PLATE_TRADE = "plate_trade"         # обмен принят: from — отправитель, to — принявший
PLATE_BURNED = "plate_burned"       # сожжён в апгрейдере или мастерской
PLATE_DELETED = "plate_deleted"     # удалён владельцем со склада (шаг 16), лавров взамен нет
CAR_BOUGHT = "car_bought"           # машина куплена в магазине
CAR_SOLD = "car_sold"               # машина продана магазину
CAR_GRANTED = "car_granted"         # машина выдана админом (шаг 18А), source="admin"
CAR_REMOVED = "car_removed"         # машина изъята админом (шаг 18А), source="admin"
CAR_MARKET = "car_market"           # машина продана на рынке (шаг 18Б): from — продавец, to — покупатель
# Шаг 20, косметика. Машинная косметика: в objects ещё и машина с uid (видно в истории экземпляра)
COSMETIC_BOUGHT = "cosmetic_bought"     # куплена за лавры: to — игрок
COSMETIC_GRANTED = "cosmetic_granted"   # выдана админом, source="admin": to — игрок
COSMETIC_REMOVED = "cosmetic_removed"   # изъята админом, source="admin", лавры не возвращаются: from — игрок

EVENT_TYPES = (PLATE_RECEIVED, PLATE_MARKET, PLATE_TRADE, PLATE_BURNED, PLATE_DELETED,
               CAR_BOUGHT, CAR_SOLD, CAR_GRANTED, CAR_REMOVED, CAR_MARKET,
               COSMETIC_BOUGHT, COSMETIC_GRANTED, COSMETIC_REMOVED)
# После этих событий машины (экземпляра uid) больше нет: продана магазину или изъята
CAR_END_TYPES = (CAR_SOLD, CAR_REMOVED)
SOURCE_ADMIN = "admin"
# После этих событий у номера начинается новая «жизнь»: история номера показывается с них
PLATE_END_TYPES = (PLATE_BURNED, PLATE_DELETED)
# Типы, которые восстанавливает добор прошлого (scripts/history_backfill.py): только у них dedup_key
DEDUP_TYPES = (PLATE_MARKET, PLATE_TRADE, CAR_BOUGHT, CAR_SOLD)


# ---------- Объекты ----------
def plate_obj(doc: dict) -> dict:
    """Номер в событии: страна, ключ и описание на момент события."""
    return {"kind": "plate", "country": doc["country"], "key": doc["key"],
            "display": doc["display"], "rarity": doc["rarity"], "region": doc.get("region")}


def car_obj(car: dict, uid: str | None = None) -> dict:
    """Машина в событии: модель из каталога и (шаг 18А) uid экземпляра, если он известен."""
    obj = {"kind": "car", "car_id": car["car_id"], "title": car.get("title"),
           "tier": car.get("tier")}
    if uid:
        obj["uid"] = uid
    return obj


def cosmetic_obj(item: dict) -> dict:
    """Предмет косметики в событии (шаг 20): id и описание на момент события."""
    return {"kind": "cosmetic", "item_id": item["id"], "type": item["type"],
            "title": item.get("title"), "rarity": item.get("rarity")}


def cosmetic_key(item_id: str) -> str:
    return f"cosmetic:{item_id}"


def plate_key(country: str, key: str) -> str:
    return f"plate:{country}:{key}"


def car_key(car_id: int) -> str:
    return f"car:{car_id}"


def car_item_key(uid: str) -> str:
    """Ключ экземпляра машины (шаг 18А): история одной машины, а не модели."""
    return f"car-item:{uid}"


def object_keys(obj: dict) -> list[str]:
    """Ключи объекта для индекса истории: у машины с uid — модель и экземпляр."""
    keys = [object_key(obj)]
    if obj["kind"] == "car" and obj.get("uid"):
        keys.append(car_item_key(obj["uid"]))
    return keys


def object_key(obj: dict) -> str:
    if obj["kind"] == "plate":
        return plate_key(obj["country"], obj["key"])
    if obj["kind"] == "car":
        return car_key(obj["car_id"])
    if obj["kind"] == "cosmetic":
        return cosmetic_key(obj["item_id"])
    raise ValueError(f"Неизвестный объект события: {obj['kind']!r}")


def make_dedup_key(etype: str, ref_coll: str, ref_id) -> str:
    return f"{etype}:{ref_coll}:{ref_id}"


def price(amount: int, **extra) -> dict:
    """Цена события в лаврах; extra — например fee (комиссия рынка) или paid."""
    return {"amount": int(amount), "currency": hc.CURRENCY, **extra}


# ---------- Запись ----------
def build_event(etype: str, objects: list[dict], *, from_id: int | None, to_id: int | None,
                ref_coll: str, ref_id, source: str | None = None, price: dict | None = None,
                trade: dict | None = None, result: dict | None = None,
                created_at: datetime | None = None, backfilled: bool = False) -> dict:
    """Новый документ события (без _id). Используется record() и скриптом добора."""
    if etype not in EVENT_TYPES:
        raise ValueError(f"Неизвестный тип события: {etype!r}")
    if not objects:
        raise ValueError("Событие без объектов")
    doc = {
        "type": etype,
        "objects": [dict(o) for o in objects],
        "object_keys": [k for o in objects for k in object_keys(o)],
        "from_id": from_id,
        "to_id": to_id,
        "actors": sorted({a for a in (from_id, to_id) if a is not None}),
        "source": source,
        "price": dict(price) if price else None,
        "trade": dict(trade) if trade else None,
        "result": dict(result) if result else None,
        "ref": {"coll": ref_coll, "id": ref_id},
        "backfilled": backfilled,
        "created_at": created_at or datetime.now(timezone.utc),
    }
    if etype in DEDUP_TYPES:
        doc["dedup_key"] = make_dedup_key(etype, ref_coll, ref_id)
    return doc


async def record(session, etype: str, objects: list[dict], **fields) -> dict:
    """Пишет одно событие в транзакции session. Без session не работает: событие обязано
    фиксироваться атомарно со сменой владельца."""
    if session is None:
        raise ValueError("Событие истории пишется только внутри транзакции")
    doc = build_event(etype, objects, **fields)
    await get_history_events().insert_one(doc, session=session)
    return doc


# ---------- Чтение: публичный вид события (без базы) ----------
def public_object(obj: dict) -> dict:
    """Объект события для клиента: номер в формате issuing.public_plate, машина — модель."""
    if obj["kind"] == "plate":
        return {"kind": "plate", "id": f"{obj['country']}:{obj['key']}", "display": obj["display"],
                "country": obj["country"], "rarity": obj["rarity"], "region": obj.get("region")}
    if obj["kind"] == "cosmetic":   # шаг 20
        return {"kind": "cosmetic", "item_id": obj["item_id"], "type": obj.get("type"),
                "title": obj.get("title"), "rarity": obj.get("rarity")}
    out = {"kind": "car", "car_id": obj["car_id"], "title": obj.get("title"), "tier": obj.get("tier")}
    if obj.get("uid"):   # шаг 18А: только добавление поля
        out["uid"] = obj["uid"]
    return out


def prices_visible(event: dict, viewer_id: int | None, mode: str | None = None) -> bool:
    """Видна ли зрителю цена/условия события по режиму hc.PRICE_VISIBILITY."""
    mode = hc.PRICE_VISIBILITY if mode is None else mode
    if mode == hc.PRICE_VISIBLE_ALL:
        return True
    if mode == hc.PRICE_VISIBLE_PARTICIPANTS:
        return viewer_id is not None and viewer_id in (event.get("actors") or [])
    return False


def public_price(event: dict, viewer_id: int | None, mode: str | None = None) -> dict | None:
    """Цена для клиента. Комиссия рынка — только участникам сделки (и только если цена видна)."""
    p = event.get("price")
    if not p or not prices_visible(event, viewer_id, mode):
        return None
    out = {k: v for k, v in p.items() if k != "fee"}
    if "fee" in p and viewer_id in (event.get("actors") or []):
        out["fee"] = p["fee"]
    return out


def public_trade(event: dict, viewer_id: int | None, mode: str | None = None) -> dict | None:
    """Условия обмена: номера видны всем, лавры — как цена."""
    t = event.get("trade")
    if not t:
        return None
    show = prices_visible(event, viewer_id, mode)
    return {"give": [public_object(o) for o in t.get("give", [])],
            "want": [public_object(o) for o in t.get("want", [])],
            "give_laurels": t.get("give_laurels") if show else None,
            "want_laurels": t.get("want_laurels") if show else None}


def public_result(event: dict) -> dict | None:
    """Итог апгрейдера/мастерской для «сожжён»: шанс, успех и награда (номер, VIP или ничего)."""
    r = event.get("result")
    if not r:
        return None
    out = {k: r[k] for k in ("target", "recipe", "chance", "success") if k in r}
    reward = r.get("reward")
    if reward and reward.get("type") == "plate":
        reward = {"type": "plate", "plate": public_object(reward["plate"])}
    out["reward"] = reward
    return out


def player_card(uid: int | None, people: dict, viewer_id: int | None, level_of) -> dict | None:
    """Игрок в событии: числовой публичный id (Telegram ID), текущие ник и вид (аватар, тег —
    services.cosmetics.look_fields; people читаются с LOOK_FIELDS), уровень."""
    if uid is None:
        return None
    p = people.get(uid)
    return {"id": uid, "nickname": p.get("nickname") if p else None,
            **cosmetics.look_fields(p),
            "level": level_of(p.get("xp", 0)) if p else None,
            "is_me": uid == viewer_id}


def public_event(event: dict, viewer_id: int | None, people: dict, level_of,
                 mode: str | None = None) -> dict:
    """Событие для клиента без внутренних полей (_id, ref, dedup_key, actors, object_keys)."""
    created = event["created_at"]
    return {
        "type": event["type"],
        "source": event.get("source"),
        "objects": [public_object(o) for o in event["objects"]],
        "from": player_card(event.get("from_id"), people, viewer_id, level_of),
        "to": player_card(event.get("to_id"), people, viewer_id, level_of),
        "price": public_price(event, viewer_id, mode),
        "trade": public_trade(event, viewer_id, mode),
        "result": public_result(event),
        "created_at": created.isoformat() if created else None,
    }


# ---------- Курсор пагинации: (created_at, _id) по убыванию ----------
_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)
_MICRO = timedelta(microseconds=1)


def encode_cursor(event: dict) -> str:
    """Непрозрачный курсор «микросекунды_objectid» последнего события страницы (точно, без float)."""
    created = event["created_at"]
    if created.tzinfo is None:
        created = created.replace(tzinfo=timezone.utc)
    return f"{(created - _EPOCH) // _MICRO}_{event['_id']}"


def decode_cursor(raw: str):
    """«мкс_objectid» -> (datetime, ObjectId). Неверный курсор -> ValueError."""
    from bson import ObjectId
    if not isinstance(raw, str) or "_" not in raw:
        raise ValueError("Некорректный курсор.")
    us, _, oid = raw.partition("_")
    if not us.isdigit() or not ObjectId.is_valid(oid):
        raise ValueError("Некорректный курсор.")
    try:
        return _EPOCH + int(us) * _MICRO, ObjectId(oid)
    except OverflowError:
        raise ValueError("Некорректный курсор.") from None


def older_than(created_at, oid) -> dict:
    """Фильтр «строго раньше (created_at, _id)» для сортировки по убыванию."""
    return {"$or": [{"created_at": {"$lt": created_at}},
                    {"created_at": created_at, "_id": {"$lt": oid}}]}


def newer_than(created_at, oid) -> dict:
    """Фильтр «строго позже (created_at, _id)»: текущая «жизнь» номера после «сожжён»."""
    return {"$or": [{"created_at": {"$gt": created_at}},
                    {"created_at": created_at, "_id": {"$gt": oid}}]}


# ---------- Периоды владения номером (шаг 16, экран «История номера») ----------
# Способ получения номера: spin / craft / upgrade (выдан игрой), market, trade, gift.
GAME_SOURCES = ("spin", "craft", "upgrade")


def _same_plate(obj: dict, country: str, key: str) -> bool:
    return obj.get("country") == country and obj.get("key") == key


def plate_periods(events: list[dict], plate: dict | None, viewer_id: int | None,
                  mode: str | None = None) -> tuple[list[dict], bool]:
    """Периоды владения номером по событиям его текущей «жизни» (по возрастанию времени).

    Возвращает (периоды, ранняя_история_неизвестна). Период: {owner_id, from, to, how},
    how = {kind, price, giver_id}; from/to — datetime или None («дата неизвестна» /
    «по настоящее время»). Новые периоды — в конце списка.
    Период продавца до первого события не придумывается: если у номера нет события «получен»,
    ранняя история неизвестна. Без единого события — одна запись текущего владельца по
    plates.source; дата (plates.created_at — дата выдачи) только для номеров, выданных игрой:
    created_at никогда не считается датой перехода между игроками."""
    periods: list[dict] = []
    unknown = False
    country, key = (plate or {}).get("country"), (plate or {}).get("key")

    def start(owner_id, at, kind, price=None, giver_id=None):
        if periods and periods[-1]["to"] is None:
            periods[-1]["to"] = at
        elif not periods:
            nonlocal unknown
            unknown = kind not in GAME_SOURCES
        periods.append({"owner_id": owner_id, "from": at, "to": None,
                        "how": {"kind": kind, "price": price, "giver_id": giver_id}})

    for e in events:
        at, etype = e.get("created_at"), e.get("type")
        if etype == PLATE_RECEIVED:
            start(e.get("to_id"), at, e.get("source") or "spin")
        elif etype == PLATE_MARKET:
            amount = (e.get("price") or {}).get("amount") if prices_visible(e, viewer_id, mode) else None
            start(e.get("to_id"), at, "market", price=amount)
        elif etype == PLATE_TRADE:
            t = e.get("trade") or {}
            if any(_same_plate(o, country, key) for o in t.get("want", [])):
                start(e.get("from_id"), at, "trade")       # номер отдал принявший обмен
            else:
                gift = (not t.get("want") and not t.get("give_laurels") and not t.get("want_laurels"))
                start(e.get("to_id"), at, "gift" if gift else "trade",
                      giver_id=e.get("from_id") if gift else None)

    if not periods and plate is not None:
        source = plate.get("source")
        if source in GAME_SOURCES:
            periods.append({"owner_id": plate.get("owner_id"), "from": plate.get("created_at"),
                            "to": None, "how": {"kind": source, "price": None, "giver_id": None}})
        else:   # market / trade (или неизвестно): дата получения неизвестна
            kind = source if source in ("market", "trade") else "trade"
            periods.append({"owner_id": plate.get("owner_id"), "from": None, "to": None,
                            "how": {"kind": kind, "price": None, "giver_id": None}})
            unknown = True
    return periods, unknown


# ---------- Шаг 18А: периоды владения машиной (экземпляр uid) ----------
CAR_SHOP = "shop"     # куплена в магазине
CAR_ADMIN = "admin"   # выдана админом
CAR_MARKET_KIND = "market"   # куплена у игрока на рынке (шаг 18Б)


def car_periods(events: list[dict], doc: dict | None, viewer_id: int | None,
                mode: str | None = None) -> tuple[list[dict], bool]:
    """Периоды владения машиной по событиям её экземпляра (car-item:uid), по возрастанию времени.

    Возвращает (периоды, ранняя_история_неизвестна). Период: {owner_id, from, to, how},
    how = {kind, price, giver_id}; kind — shop | admin | market (рынок, шаг 18Б).
    Продажа магазину и изъятие админом закрывают последний период. Машина без события
    начала (старая запись, uid выдан при запуске) — одна запись текущего владельца без даты
    и способа (kind = None) и ранняя история неизвестна: даты из garage не придумываются."""
    periods: list[dict] = []
    unknown = False

    def start(owner_id, at, kind, price=None):
        if periods and periods[-1]["to"] is None:
            periods[-1]["to"] = at
        periods.append({"owner_id": owner_id, "from": at, "to": None,
                        "how": {"kind": kind, "price": price, "giver_id": None}})

    for e in events:
        at, etype = e.get("created_at"), e.get("type")
        if etype == CAR_BOUGHT:
            amount = (e.get("price") or {}).get("amount") if prices_visible(e, viewer_id, mode) else None
            start(e.get("to_id"), at, CAR_SHOP, price=amount)
        elif etype == CAR_GRANTED:
            start(e.get("to_id"), at, CAR_ADMIN)
        elif etype == CAR_MARKET:
            if not periods:   # период продавца до первого события не придумываем
                unknown = True
            amount = (e.get("price") or {}).get("amount") if prices_visible(e, viewer_id, mode) else None
            start(e.get("to_id"), at, CAR_MARKET_KIND, price=amount)
        elif etype in CAR_END_TYPES:
            if periods and periods[-1]["to"] is None:
                periods[-1]["to"] = at
            elif not periods:   # конец без известного начала
                periods.append({"owner_id": e.get("from_id"), "from": None, "to": at,
                                "how": {"kind": None, "price": None, "giver_id": None}})
                unknown = True

    if not periods and doc is not None:
        periods.append({"owner_id": doc.get("user_id"), "from": None, "to": None,
                        "how": {"kind": None, "price": None, "giver_id": None}})
        unknown = True
    return periods, unknown
