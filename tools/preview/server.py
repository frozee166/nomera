"""Local-only UI preview server built entirely on Python's standard library."""
from __future__ import annotations

import argparse
import itertools
import json
import math
import mimetypes
import re
import sys
import traceback
import uuid
from datetime import datetime, timedelta, timezone
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import RLock
from urllib.parse import parse_qs, unquote, urlsplit

ROOT = Path(__file__).resolve().parents[2]
STATIC = ROOT / "static"
PREVIEW = Path(__file__).resolve().parent
# Pure stdlib modules with the region reference: the stand shows the same list as the real API.
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
import rarity as rr  # noqa: E402
import region_rules  # noqa: E402
import regions_data  # noqa: E402  (названия регионов для склада, чистый справочник)
from cars_data import public_views  # noqa: E402  (тот же формат views, что у боевого API)
from services import plate_notes  # noqa: E402  (шаг 18З: описание номера, чистая функция и data-файл)
sys.path.insert(0, str(Path(__file__).resolve().parent))
import dm_stand  # noqa: E402  (шаг 21: моки /api/dm, /api/blocks, /api/reports)
import chat_stand  # noqa: E402  (шаг 23: моки /api/chat, /api/admin/chat, жалобы kind=chat)
import ws_stand  # noqa: E402  (шаг 24: /ws стенда по выбору ?ws=on|drop)
import ws_templates  # noqa: E402  (шаг 24: шаблоны событий для /__ws/emit)


def with_note(row: dict) -> dict:
    """Шаг 18З: поле note, как у боевого API (склад, номера игрока, рынок, поиск, история).
    Ключи стенда синтетические, поэтому описание считается по display."""
    return plate_notes.with_note(row, row["country"], row["display"])

# Project data files read by this isolated server: car catalog and (step 20) cosmetics catalog.
CATALOG = json.loads((ROOT / "data" / "cars_catalog.json").read_text(encoding="utf-8"))["cars"]
COSMETICS = json.loads((ROOT / "data" / "cosmetics.json").read_text(encoding="utf-8"))["items"]
COSMETICS_BY_ID = {c["id"]: c for c in COSMETICS}
PLAYER_TYPES = ("theme", "avatar", "tag", "plate_anim")   # как cosmetics_data.PLAYER_TYPES
DEFAULT_AVATAR = "car"
# Шаг 20, фаза 3: варианты стенда для «Оформления» — ?cos=owned,vip,level,poor,signal,admin (через запятую):
#   owned — куплен «Водила» (надет) и выдан «Основатель»; vip — активный VIP; level — 12 уровень (тег с 10);
#   poor — 20 лавров (не хватает на покупку); signal — тестовые спецсигналы (в каталоге их нет) для окна
#   машины; admin — /api/admin/me отвечает is_admin (секция «Косметика» в админке).
#   Ошибка экрана — fail=cosmetics (общий механизм fail=).
# Шаг 22: themes — куплены все темы за лавры и аватары-картинки, надеты «Панорама» и «Гонщик»;
#   badimg — картинки /static/cosmetics/* отвечают 404 (проверка замены аватара на SVG и дефолтной
#   шапки); vip (см. выше) открывает VIP-тему «Патруль». У синтетических игроков топа, истории и
#   личных сообщений есть аватары-картинки и темы (AVATAR_CYCLE, THEME_CYCLE).
COS_VARIANTS = ("owned", "vip", "level", "poor", "signal", "admin", "themes", "badimg")
# Шаг 22: аватары и темы синтетических игроков по кругу (картинки вперемешку с SVG; None — без темы)
AVATAR_CYCLE = ("car", "keys", "gentleman", "racer", "helmet", "sedan", "crown", "limo")
THEME_CYCLE = (None, "garage", "tunnel", None, "port", "skyline", "office", "penthouse", "workshop")
TEST_SIGNALS = [
    {"id": "sig_preview", "type": "car_signal", "title": "Мигалка (стенд)", "rarity": "epic",
     "price": {"kind": "laurels", "amount": 150}, "available": True, "params": {}, "sort": 10},
    {"id": "sig_preview_free", "type": "car_signal", "title": "Крякалка (стенд)", "rarity": "common",
     "price": {"kind": "free"}, "available": True, "params": {}, "sort": 20},
]
TEST_SIGNALS_BY_ID = {c["id"]: c for c in TEST_SIGNALS}


def short_item(item: dict | None) -> dict | None:
    """Надетый предмет без цены, как services/cosmetics._short."""
    return {k: item[k] for k in ("id", "title", "rarity", "params")} if item else None


def look_of(avatar: str | None, tag: str | None = None, theme: str | None = None) -> dict:
    """Вид игрока, как services/cosmetics.public_look: {avatar, theme, tag, plate_anim}.
    VIP-предметы без VIP вызывающий не передаёт (как _shown боевого API)."""
    def shown(item_id, itype):
        item = COSMETICS_BY_ID.get(item_id) if item_id else None
        return short_item(item) if item and item["type"] == itype else None
    av = avatar if (COSMETICS_BY_ID.get(avatar) or {}).get("type") == "avatar" else DEFAULT_AVATAR
    return {"avatar": av, "theme": shown(theme, "theme"), "tag": shown(tag, "tag"), "plate_anim": None}


def synthetic_look(i: int, vip: bool = False, tag: str | None = None) -> tuple[str, dict]:
    """Шаг 22: аватар и вид синтетического игрока номер i: картинки и темы по кругу,
    у VIP-игроков каждый второй — с VIP-темой «Патруль»."""
    avatar = AVATAR_CYCLE[i % len(AVATAR_CYCLE)]
    theme = "patrol" if vip and i % 2 else THEME_CYCLE[i % len(THEME_CYCLE)]
    return avatar, look_of(avatar, tag, theme)


def own_look(avatar: str, equipped: dict | None, vip: bool) -> dict:
    """Свой вид на стенде: надетые тег и тема; VIP-предмет без VIP не показывается (запись остаётся)."""
    def slot(name):
        item_id = (equipped or {}).get(name)
        kind = ((COSMETICS_BY_ID.get(item_id) or {}).get("price") or {}).get("kind")
        return None if kind == "vip" and not vip else item_id
    return look_of(avatar, slot("tag"), slot("theme"))


def with_looks(data):
    """Шаг 20: каждой карточке игрока с avatar — look, каждому лоту с seller_nickname — seller_look
    (как look_fields/seller_fields боевого API). Уже заданные look не трогаем."""
    if isinstance(data, list):
        return [with_looks(x) for x in data]
    if not isinstance(data, dict):
        return data
    out = {k: v if k in ("look", "seller_look") else with_looks(v) for k, v in data.items()}
    if "avatar" in out and "look" not in out and (out["avatar"] is None or isinstance(out["avatar"], str)):
        out["look"] = look_of(out["avatar"]) if out["avatar"] else None
    seller_tag = out.pop("seller_tag", None)   # служебное поле стенда: тег продавца в лоте
    if "seller_nickname" in out and "seller_look" not in out:
        out["seller_look"] = look_of(out.get("seller_avatar") or DEFAULT_AVATAR, seller_tag)
    return out

PLAYER_ID = 1_000_000_001  # synthetic preview identity
_WS_SEQ = itertools.count(1)  # шаг 24: уникальные id лотов и дуэлей в шаблонах /__ws/emit
NAMES = ["Demo_Racer", "GoldDriver", "PlateHunter", "NightRoad", "AutoFan", "RoadStar"]
RARITIES = ["common", "rare", "epic", "legendary", "mythic"]
COUNTRIES = ["RU", "KZ", "BY", "UA", "GE"]   # как в боевом API (rarity.COUNTRIES)
RARITY_NAMES = dict(zip(RARITIES, ["Обычный", "Редкий", "Эпический", "Легендарный", "Мифический"]))
RARITY_WEIGHTS = [78.5, 16, 4.2, 1.1, 0.2]
SCENARIOS = {"full", "empty", "long", "error"}
# Шаг 19: в сценарии error эти запросы запуска приложения работают (данные как в full), остальные падают с 500;
# ?fail=<префикс> (например fail=market) ломает только запросы, путь которых после /api/ начинается с префикса.
ERROR_STARTUP_PATHS = {"me", "spin/regions", "info/odds", "spin/status", "bonus/daily", "tasks", "admin/me",
                       "trades/summary", "snowflake/status"}
# Ежедневный бонус и задания дня: копии routes/bonus.DAILY_REWARDS и routes/tasks.TASKS / ALL_BONUS_LAURELS
# (стенд не импортирует routes; совпадение сверяет tests/test_preview_contract.py)
DAILY_REWARDS = (1, 1, 2, 2, 3, 3, 5)
TASKS = (
    {"id": "warmup", "title": "Разогреть мотор", "text": "Сделать 20 прокруток", "goal": 20, "laurels": 2, "xp": 25},
    {"id": "route", "title": "Маршрут дня", "text": "Выбить номера из 3 разных стран", "goal": 3, "laurels": 2, "xp": 25},
    {"id": "restock", "title": "Пополнить склад", "text": "Получить 3 новых номера", "goal": 3, "laurels": 2, "xp": 25},
    {"id": "rare_find", "title": "Редкая находка", "text": "Выбить 1 номер редкости rare или выше",
     "goal": 1, "laurels": 3, "xp": 25},
    {"id": "big_spin", "title": "Десятка", "text": "Сделать одну прокрутку x10", "goal": 1, "laurels": 2, "xp": 25},
)
ALL_BONUS_LAURELS = 5
# Синтетический прогресс заданий в full/long: одно можно забрать, одно уже забрано, остальные в процессе
TASK_PROGRESS = {"warmup": 12, "route": 3, "restock": 3, "rare_find": 0, "big_spin": 1}
CAR_TIER_PRICES = {1: 300, 2: 1000, 3: 3000, 4: 10000, 5: 30000}
INITIAL_OWNED_CAR_IDS = {1, 5, 8, 12, 19, 21}
# Шаг 18В: свои машины стенда (по порядку car_id): закреплённые, лайки, на рынке, «старая» без событий,
# купленная на рынке. Номер стоит на каждой второй (1, 8, 19), без номера — 5, 12, 21.
OWN_CAR_PINNED = {1: 1, 12: 2}
OWN_CAR_LIKES = {1: 3, 8: 7, 12: 12, 21: 1}
OWN_CAR_MARKET = {21: 2400}
OWN_CAR_OLD = {5}          # uid выдан при запуске: начала владения не знаем
OWN_CAR_FROM_MARKET = {19: 3100}
GARAGE_PIN_LIMIT = 5
B32 = "abcdefghijklmnopqrstuvwxyz234567"


def b32(n: int) -> str:
    """uid машины стенда: 10 символов base32, как car_items.new_uid; число восстанавливается un_b32."""
    out = ""
    for _ in range(10):
        out = B32[n % 32] + out
        n //= 32
    return out


def un_b32(s: str) -> int | None:
    if len(s) != 10 or any(ch not in B32 for ch in s):
        return None
    n = 0
    for ch in s:
        n = n * 32 + B32.index(ch)
    return n
SCENARIO_STATES: dict[str, dict] = {}
SCENARIO_STATE_LOCK = RLock()

# Do not let the system MIME database label ES modules as application/octet-stream.
mimetypes.add_type("text/javascript", ".js")
mimetypes.add_type("text/css", ".css")
mimetypes.add_type("image/webp", ".webp")
mimetypes.add_type("image/svg+xml", ".svg")
mimetypes.add_type("application/json", ".json")


def _sample_display(country: str, i: int) -> tuple[str, str | None]:
    """Номер стенда в настоящем формате страны (как отдаёт боевой API) и его регион."""
    # Шаг 18З: номера с ручными описаниями (склад — 5 и 10, рынок — 500 и 505); у «Т512ОР»
    # самый длинный текст — двухстрочный вариант на 360
    note_samples = {5: "Т512ОР 77", 10: "А911ВС 77", 500: "О512ОО 77", 505: "А007ВС 77"}
    d3, d4 = f"{i % 999:03d}", f"{(i * 37) % 10000:04d}"
    if country == "RU":
        return note_samples.get(i, f"А{d3}ВС 77"), "77"
    if country == "KZ":
        return f"{d3} ABC 02", "02"
    if country == "BY":
        return f"{d4} AB-7", "7"
    if country == "UA":
        return f"AA {d4} BC", "AA"
    return f"AB-{d3}-CD", None


def plates(n: int = 60) -> list[dict]:
    rows = []
    for i in range(n):
        country = COUNTRIES[i % len(COUNTRIES)]
        rarity = RARITIES[(i // 3) % len(RARITIES)]
        digits = f"{i % 999:03d}"
        display, region = _sample_display(country, i)
        rows.append({"id": f"{country}:{digits}-{i}", "display": display, "country": country,
                     "key": f"{digits}-{i}", "rarity": rarity, "region": region,
                     "created_at": "2026-12-01T10:00:00+00:00", "listed": False})
    return rows


REGION_NAMES = {(c, r["code"]): r["name"] for c, rows in regions_data.REGIONS.items() for r in rows}
INV_SOURCES = ("spin", "spin", "market", "trade", "craft", "upgrade")


def inventory_rows(base: list[dict], st: dict) -> list[dict]:
    """Склад шага 16: поля id, source, pinned, installed, region_name, listed/price/listing_id;
    закреплённые первыми (новые закрепления выше), удалённые убраны."""
    installed = {entry["plate"]["id"] for entry in st["garage"].values() if entry.get("plate")}
    rows = []
    for i, plate in enumerate(base):
        if plate["id"] in st["deleted_plates"]:
            continue
        listed = i % 11 == 5
        rows.append(with_note({**plate, "source": plate.get("source") or INV_SOURCES[i % len(INV_SOURCES)],
                     "pinned": plate["id"] in st["pinned"], "installed": plate["id"] in installed,
                     "region_name": REGION_NAMES.get((plate["country"], plate.get("region"))),
                     "listed": listed, "price": 300 + i * 25 if listed else None,
                     "listing_id": f"inv-listing-{i}" if listed else None}))
    return sorted(rows, key=lambda r: -st["pinned"].get(r["id"], 0))


def plate_owner_periods(idx: int, me: dict) -> tuple[list[dict], bool]:
    """Периоды владения для стенда (шаг 16): idx % 3 == 0 — один владелец (прокрутка),
    1 — пять периодов (мастерская, рынок, подарок, обмен), 2 — ранняя история неизвестна."""
    def who(i):
        if i is None:
            return me
        # шаг 20: у части владельцев есть тег — проверка ника с тегом в истории номера;
        # шаг 22: аватары-картинки и темы по кругу
        avatar, look = synthetic_look(i + 1, tag=(None, "tag_collector", "tag_driver")[i % 3])
        return {"id": PLAYER_ID + i + 2, "nickname": NAMES[(i + 1) % len(NAMES)], "avatar": avatar,
                "level": 5 + i, "is_me": False, "look": look}
    # шаг 17В: у событий есть время (UTC), клиент показывает его в поясе устройства
    day = lambda d: f"2026-{11 if d < 30 else 12}-{(d % 30) + 1:02d}T{(d * 7) % 24:02d}:{(d * 13) % 60:02d}:00+00:00"  # noqa: E731
    none = {"price": None, "giver": None}
    if idx % 3 == 0:
        return [{"owner": who(None), "from": day(30), "to": None, "how": {"kind": "spin", **none}}], False
    if idx % 3 == 1:
        return [
            {"owner": who(None), "from": day(38), "to": None, "how": {"kind": "trade", **none}},
            {"owner": who(2), "from": day(34), "to": day(38), "how": {"kind": "gift", "price": None, "giver": who(1)}},
            {"owner": who(1), "from": day(20), "to": day(34), "how": {"kind": "market", "price": 1250, "giver": None}},
            {"owner": who(0), "from": day(12), "to": day(20), "how": {"kind": "upgrade", **none}},
            {"owner": who(0), "from": day(5), "to": day(12), "how": {"kind": "craft", **none}},
        ], False
    return [
        {"owner": who(None), "from": day(33), "to": None, "how": {"kind": "market", "price": 900, "giver": None}},
        {"owner": who(3), "from": day(25), "to": day(33), "how": {"kind": "trade", **none}},
    ], True


def player_plate_rows(pid: int, n: int, likes_state: dict) -> list[dict]:
    """Номера игрока для профиля (шаг 17): закреплённые, на рынке, на машине, лайки.
    likes_state: (kind, target) -> поставил ли лайк текущий игрок (меняет счётчик на 1)."""
    rows = []
    for i, base in enumerate(plates(n)):
        key = f"{base['key']}-{pid % 1000}"
        pid_ = f"{base['country']}:{key}"
        liked = likes_state.get(("plate", pid_), None)
        base_likes = (i * 13) % 17 if i % 4 else 0
        likes = base_likes + (1 if liked else 0)
        rows.append(with_note({**public_plate({**base, "id": pid_}),
                     "region_name": REGION_NAMES.get((base["country"], base.get("region"))),
                     "pinned": i in (4, 9), "_pin_order": {4: 2, 9: 1}.get(i, 0), "_i": i,
                     "state": "market" if i % 11 == 5 else "car" if i % 9 == 4 else "free",
                     "likes": likes, "liked_by_me": bool(liked),
                     "rarity_rank": RARITIES.index(base["rarity"]) if base["rarity"] in RARITIES else 0}))
    return rows


def public_plate(plate: dict | None) -> dict | None:
    if not plate:
        return None
    return {"id": plate["id"], "display": plate["display"], "country": plate["country"],
            "rarity": plate["rarity"], "region": plate.get("region")}


def profile(empty: bool = False) -> dict:
    return {"telegram_id": PLAYER_ID, "nickname": "Demo_Racer", "avatar": "car", "level": 8,
            "xp": 735, "xp_into_level": 35, "xp_for_next": 500, "laurels": 0 if empty else 4280,
            "free_spins": 0 if empty else 6, "free_spins_max": 10, "plates_count": 0 if empty else 60,
            "score": 38650 if not empty else 0, "total_spins": 245, "duel_wins": 14,
            "duel_losses": 5, "is_vip": False, "notify_trades": True,
            "daily_streak": 3, "can_claim_daily": not empty, "unclaimed_tasks": 0 if empty else 1}


def car_public(car: dict, owned: bool = False) -> dict:
    views = public_views(car)
    return {**({"views": views} if views else {}), "car_id": car["car_id"], "slug": car.get("slug"), "title": car["title"],
            "subtitle": car.get("subtitle"), "full_name": car.get("full_name") or car["title"],
            "image_url": "/static/cars/" + car["image"], "tier": car["tier"],
            "price": CAR_TIER_PRICES[car["tier"]],
            "specs": car["specs"], "gearbox": car["gearbox"], "plate": car["plate"], "owned": owned}


def page(items: list, query: dict, default_size: int = 20, max_size: int = 100) -> dict:
    try:
        per = min(max_size, max(1, int(query.get("per_page", [default_size])[0])))
        p = max(1, int(query.get("page", [1])[0]))
    except (TypeError, ValueError):
        per, p = default_size, 1
    total = len(items)
    return {"items": items[(p - 1) * per:p * per], "page": p, "per_page": per,
            "total": total, "pages": max(1, math.ceil(total / per))}


def preview_daily(state: dict) -> dict:
    """Ответ GET /api/bonus/daily стенда: поля как у routes/bonus (daily_state + rewards, cycle, reset_in)."""
    streak, claimed, cycle = state["daily_streak"], state["daily_claimed"], len(DAILY_REWARDS)
    if claimed:
        day, completed, can = max(1, streak), streak, False
    else:
        day, completed, can = (1 if streak >= cycle else streak + 1), (0 if streak >= cycle else streak), True
    now = datetime.now(timezone(timedelta(hours=3)))
    midnight = (now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    return {"can_claim": can, "day": day, "completed_days": completed, "reward": DAILY_REWARDS[day - 1],
            "rewards": list(DAILY_REWARDS), "cycle": cycle, "reset_in": int((midnight - now).total_seconds())}


def preview_tasks(state: dict, empty: bool) -> dict:
    """Ответ GET /api/tasks стенда: поля как у routes/tasks.build_tasks_view."""
    claimed, items = state["tasks_claimed"], []
    for t in TASKS:
        value = 0 if empty else TASK_PROGRESS[t["id"]]
        done, got = value >= t["goal"], t["id"] in claimed
        items.append({"id": t["id"], "title": t["title"], "text": t["text"], "goal": t["goal"],
                      "progress": min(value, t["goal"]), "done": done, "claimed": got, "can_claim": done and not got,
                      "reward": {"laurels": t["laurels"], "xp": t["xp"]}})
        if t["id"] == "route":
            items[-1]["countries"] = [] if empty else ["BY", "KZ", "RU"]
    bonus_got = "all_bonus" in claimed
    return {"day": datetime.now(timezone(timedelta(hours=3))).date().isoformat(), "tasks": items,
            "all_bonus": {"laurels": ALL_BONUS_LAURELS, "claimed": bonus_got,
                          "can_claim": all(i["claimed"] for i in items) and not bonus_got},
            "reset_in": preview_daily(state)["reset_in"]}


def scenario_state(scenario: str, cos: frozenset = frozenset()) -> dict:
    """Mutable preview-only economy, garage and duel counters, reset with the process.
    cos — варианты «Оформления» (COS_VARIANTS): у каждого набора своё состояние."""
    key = scenario if not cos else f"{scenario}|{','.join(sorted(cos))}"
    with SCENARIO_STATE_LOCK:
        if key not in SCENARIO_STATES:
            empty = scenario == "empty"
            garage = {}
            if not empty:
                for index, car_id in enumerate(sorted(INITIAL_OWNED_CAR_IDS)):
                    car = next((item for item in CATALOG if item["car_id"] == car_id), None)
                    if car is None:
                        continue
                    garage[car_id] = {
                        "car_id": car_id,
                        "price_paid": CAR_TIER_PRICES[car["tier"]],
                        "plate": public_plate(plates(20)[index * 2]) if index % 2 == 0 else None,
                        "bought_at": f"2026-12-01T10:{index:02d}:00+00:00",
                        "uid": b32(car_id), "pinned_at": OWN_CAR_PINNED.get(car_id),
                        "likes": OWN_CAR_LIKES.get(car_id, 0), "market_price": OWN_CAR_MARKET.get(car_id),
                    }
            SCENARIO_STATES[key] = st = {
                "laurels": 0 if empty else 4280,
                "xp": 735,
                "free_spins": 0 if empty else 6,
                "total_spins": 245,
                "score": 38650 if not empty else 0,
                "plates_count": 0 if empty else 60,
                "pending": None,
                "antiskip": [],
                "daily_streak": 3,       # ежедневный бонус (шаг 19): засчитано дней, забран ли сегодня
                "daily_claimed": empty,
                "tasks_claimed": set() if empty else {"big_spin"},
                "garage": garage,
                # Машина профиля (шаг 13А): первая из гаража, ракурс сзади, если вид есть
                "profile_car_id": None if empty else min(garage) if garage else None,
                "profile_car_view": "rear",
                "owned_plates": [],
                "pinned": {},            # склад (шаг 16): id номера -> порядковый номер закрепления
                "deleted_plates": set(),
                "likes": {},             # профиль (шаг 17): (kind, target) -> лайк текущего игрока
                "market_purchases": [],
                "car_bought_lots": set(),   # рынок машин (шаг 18В): купленные лоты, свои продажи и покупки
                "car_sales": [] if empty else [
                    {"uid": "carsold01a", "car_id": 3, "title": next((c["title"] for c in CATALOG if c["car_id"] == 3), "Машина"),
                     "tier": next((c["tier"] for c in CATALOG if c["car_id"] == 3), 1), "price": 2600, "fee": 130, "payout": 2470,
                     "sold_at": "2026-12-07T16:20:00+00:00", "buyer_id": PLAYER_ID + 5, "buyer_nickname": "Покупатель"}],
                "car_purchases": [] if empty else [
                    {"uid": b32(19), "car_id": 19, "title": next((c["title"] for c in CATALOG if c["car_id"] == 19), "Машина"),
                     "tier": next((c["tier"] for c in CATALOG if c["car_id"] == 19), 1), "price": 3100,
                     "sold_at": "2026-12-05T11:05:00+00:00", "seller_id": PLAYER_ID + 7, "seller_nickname": "Продавец"}],
                "purchased_listing_ids": set(),
                "duel_starts": 0,
                "duel_wins": 14,
                "duel_losses": 5,
                "attacks_left": 3,
            }
            if cos:   # состояние варианта создаётся отдельно и не трогает обычный сценарий
                st["cos_owned"], st["cos_equipped"] = set(), {}
                if "poor" in cos:
                    st["laurels"] = 20
                if "owned" in cos:
                    st["cos_owned"] = {"tag_driver", "tag_founder"}
                    st["cos_equipped"] = {"tag": "tag_driver"}
                    st["avatar"] = "crown"
                if "themes" in cos:   # шаг 22: все темы за лавры и аватары-картинки куплены
                    st["cos_owned"] |= {c["id"] for c in COSMETICS if c["price"]["kind"] == "laurels"
                                        and (c["type"] == "theme" or c["params"].get("image"))}
                    st["cos_equipped"] = {**st["cos_equipped"], "theme": "skyline"}
                    st["avatar"] = "racer"
                if "signal" in cos:   # на выставленной машине уже надет сигнал: видно блокировку
                    for entry in st["garage"].values():
                        if entry.get("market_price") is not None:
                            entry["cos_owned"], entry["cos_signal"] = ["sig_preview"], "sig_preview"
        return SCENARIO_STATES[key]


def garage_item(car: dict, entry: dict) -> dict:
    price_paid = entry["price_paid"]
    return {
        "car": car_public(car, owned=True),
        "plate": entry.get("plate"),
        "price_paid": price_paid,
        "sell_price": math.floor(price_paid * 0.5 + 1e-9),
        "bought_at": entry["bought_at"],
        # шаг 18А/18В: экземпляр, закрепление, лайки, рынок
        "uid": entry.get("uid"), "pinned": entry.get("pinned_at") is not None,
        "likes": entry.get("likes", 0), "on_market": entry.get("market_price") is not None,
        "market_price": entry.get("market_price"),
        "market_listing_id": f"carlot-{entry['uid']}" if entry.get("market_price") is not None else None,
        # шаг 20: косметика машины (routes/garage._garage_item)
        "cosmetics": {"owned": list(entry.get("cos_owned") or []),
                      "equipped": {"signal": short_item(TEST_SIGNALS_BY_ID.get(entry.get("cos_signal")))}},
    }


def garage_order(entries) -> list[dict]:
    """Как GET /api/garage: закреплённые первыми (позже закреплённые выше), затем новые покупки."""
    return sorted(entries, key=lambda e: (e.get("pinned_at") or 0, e["bought_at"], e["car_id"]), reverse=True)


def person(pid: int, own: dict | None = None) -> dict:
    """Игрок в истории: {id, nickname, avatar, level, is_me}."""
    if pid == PLAYER_ID and own is not None:
        return {"id": PLAYER_ID, "nickname": own["nickname"], "avatar": own["avatar"], "level": own["level"], "is_me": True,
                **({"look": own["look"]} if own.get("look") else {})}
    found = next((p for p in players(200) if p["id"] == pid), None)
    if found is None:
        return {"id": pid, "nickname": f"Driver_{pid % 1000:03d}", "avatar": "car", "level": 7, "is_me": False}
    return {"id": pid, "nickname": found["nickname"], "avatar": found["avatar"], "level": found["level"], "is_me": False,
            "look": found["look"]}


def other_cars(found: dict, likes_state: dict) -> list[dict]:
    """Машины чужого игрока (шаг 18В): первая — машина профиля, закреплены первые две, на рынке вторая и
    четвёртая, третья без номера. Число: 0 без машины профиля, иначе 5, 2 или 3."""
    if found["car"] is None:
        return []
    pid, i = found["id"], found["place"] - 1
    n = [5, 2, 3][i % 3]
    pool = plates(80)
    rows = []
    for k in range(n):
        car = found["car"] if k == 0 else car_public(CATALOG[(i * 7 + k * 5) % len(CATALOG)])
        cid = car["car_id"]
        if k and any(r["car_id"] == cid for r in rows):   # одна модель на игрока
            car = car_public(CATALOG[(cid + k) % len(CATALOG)])
            cid = car["car_id"]
        uid = b32(pid * 10 + k)
        base = (pid + k * 11) % 23
        liked = likes_state.get(("car", uid), False)
        plate = found.get("car_plate") if k == 0 else (None if k == 2 else public_plate(pool[(i + k * 9) % len(pool)]))
        lot = k in (1, 3)
        rows.append({"uid": uid, "car_id": cid, "title": car["title"], "tier": car["tier"],
                     "car": {**car, "owned": False}, "plate": plate, "pinned": k < 2 and n > 2,
                     "likes": base + (1 if liked else 0), "liked_by_me": bool(liked),
                     "in_profile": k == 0, "profile_car_view": found.get("profile_car_view") or "front" if k == 0 else None,
                     "on_market": lot, "market_price": 1500 + k * 700 + (pid % 5) * 1100 if lot else None,
                     "market_listing_id": f"carlot-{uid}" if lot else None})
    return rows


CAR_MARKET_LIMIT = 20
CAR_FEE_PERCENT, CAR_MIN_FEE, CAR_MIN_PRICE, CAR_MAX_PRICE = 5, 1, 1, 100000


def car_fee(price: int) -> int:
    """Как market_rules.calc_fee: 5 % вниз, не меньше 1."""
    return max(CAR_MIN_FEE, price * CAR_FEE_PERCENT // 100)


def car_lots(state: dict, own: dict, n_players: int) -> list[dict]:
    """Активные лоты рынка машин стенда (шаг 18В): чужие машины на рынке из other_cars и свои из гаража."""
    lots = []
    for p in players(n_players):
        if p["is_me"]:
            continue
        for r in other_cars(p, {}):
            lot_id = r["market_listing_id"]
            if not r["on_market"] or lot_id in state["car_bought_lots"]:
                continue
            lots.append({"id": lot_id, "uid": r["uid"], "car_id": r["car_id"], "title": r["title"], "tier": r["tier"],
                         "car": {k: v for k, v in r["car"].items() if k != "owned"}, "price": r["market_price"],
                         "seller_id": p["id"], "seller_nickname": p["nickname"], "is_mine": False, "status": "active",
                         "seller_tag": (p["look"].get("tag") or {}).get("id"),
                         "created_at": f"2026-12-{9 - p['place'] % 8:02d}T{p['place'] % 24:02d}:{(p['place'] * 7) % 60:02d}:00+00:00"})
    for entry in state["garage"].values():
        if entry.get("market_price") is None:
            continue
        car = next((c for c in CATALOG if c["car_id"] == entry["car_id"]), None)
        if car is None:
            continue
        lots.append({"id": f"carlot-{entry['uid']}", "uid": entry["uid"], "car_id": car["car_id"], "title": car["title"],
                     "tier": car["tier"], "car": car_public(car), "price": entry["market_price"],
                     "seller_id": PLAYER_ID, "seller_nickname": own["nickname"], "is_mine": True, "status": "active",
                     "created_at": entry.get("listed_at") or "2026-12-09T20:00:00+00:00"})
    return lots


def car_owner_periods(n: int, own: dict, state: dict) -> tuple[dict, list[dict], bool]:
    """Периоды владения машиной стенда по числу из uid. Возвращает (current, items новые сверху, earlier_unknown).
    k = 9 у чужого uid — машины больше нет (продана магазину)."""
    if n < 10 ** 6:   # своя машина: car_id
        entry = state["garage"].get(n)
        me = person(PLAYER_ID, own)
        if entry is None:
            return {"state": "gone", "owner": None}, [
                {"owner": me, "from": "2026-11-20T09:15:00+00:00", "to": "2026-12-08T18:40:00+00:00",
                 "how": {"kind": "shop", "price": 2000, "giver": None}}], False
        cur = {"state": "garage", "owner": me}
        if n in OWN_CAR_OLD:
            return cur, [{"owner": me, "from": None, "to": None, "how": {"kind": None, "price": None, "giver": None}}], True
        if n in OWN_CAR_FROM_MARKET:
            seller = person(PLAYER_ID + 3)
            return cur, [
                {"owner": me, "from": "2026-12-04T21:07:00+00:00", "to": None,
                 "how": {"kind": "market", "price": OWN_CAR_FROM_MARKET[n], "giver": None}},
                {"owner": seller, "from": "2026-11-02T08:30:00+00:00", "to": "2026-12-04T21:07:00+00:00",
                 "how": {"kind": "shop", "price": 4000, "giver": None}}], False
        return cur, [{"owner": me, "from": entry["bought_at"], "to": None,
                      "how": {"kind": "shop", "price": entry["price_paid"], "giver": None}}], False
    pid, k = divmod(n, 10)
    owner = person(pid, own)
    if k == 9:
        return {"state": "gone", "owner": None}, [
            {"owner": owner, "from": "2026-10-11T12:00:00+00:00", "to": "2026-12-07T16:20:00+00:00",
             "how": {"kind": "market", "price": 2700, "giver": None}},
            {"owner": person(PLAYER_ID + 2), "from": "2026-09-01T10:00:00+00:00", "to": "2026-10-11T12:00:00+00:00",
             "how": {"kind": "shop", "price": 4000, "giver": None}}], False
    cur = {"state": "garage", "owner": owner}
    if k == 1:
        return cur, [{"owner": owner, "from": "2026-11-28T14:02:00+00:00", "to": None,
                      "how": {"kind": "admin", "price": None, "giver": None}}], False
    if k == 2:
        a, b = person(PLAYER_ID + 2), person(PLAYER_ID, own)
        return cur, [
            {"owner": owner, "from": "2026-12-06T19:45:00+00:00", "to": None, "how": {"kind": "market", "price": 3300, "giver": None}},
            {"owner": b, "from": "2026-11-15T11:10:00+00:00", "to": "2026-12-06T19:45:00+00:00", "how": {"kind": "market", "price": 2500, "giver": None}},
            {"owner": a, "from": "2026-10-03T09:00:00+00:00", "to": "2026-11-15T11:10:00+00:00", "how": {"kind": "shop", "price": 2000, "giver": None}},
        ], False
    if k == 3:
        return cur, [{"owner": owner, "from": None, "to": None, "how": {"kind": None, "price": None, "giver": None}}], True
    return cur, [{"owner": owner, "from": "2026-11-21T07:55:00+00:00", "to": None,
                  "how": {"kind": "shop", "price": 2000 + k * 1000, "giver": None}}], False


def rarity_data() -> list[dict]:
    return [{"id": rarity, "name": RARITY_NAMES[rarity], "weight_percent": weight,
             "description": f"Демонстрационные правила редкости: {RARITY_NAMES[rarity].lower()}.", "rules": []}
            for rarity, weight in zip(RARITIES, RARITY_WEIGHTS)]


def market_plates(n: int, offset: int) -> list[dict]:
    """Use plate IDs outside the player's demo inventory for realistic market rows."""
    rows = []
    for index in range(offset, offset + n):
        country = COUNTRIES[index % len(COUNTRIES)]
        rarity = RARITIES[(index // 3) % len(RARITIES)]
        digits = f"{index % 999:03d}"
        display, region = _sample_display(country, index)
        key = f"{digits}-{index}"
        rows.append({"id": f"{country}:{key}", "display": display, "country": country,
                     "key": key, "rarity": rarity, "region": region,
                     "created_at": "2026-12-01T10:00:00+00:00", "listed": False})
    return rows


def listing_rows(n: int, mine: bool = False) -> list[dict]:
    result = []
    ps = market_plates(n, 800 if mine else 500)
    for i in range(n):
        p = ps[i]
        listing_id = f"{'my-' if mine else ''}listing-{i+1}"
        result.append(with_note({**p, "id": listing_id, "listing_id": listing_id,
                       "seller_id": PLAYER_ID if mine else PLAYER_ID + 2 + i % 5,
                       "seller_nickname": "Demo_Racer" if mine else NAMES[1 + i % 5],
                       "seller_avatar": "car", "seller_level": 5 + i % 20,
                       "seller_tag": None if mine or i % 3 else ("tag_collector", "tag_driver")[i // 3 % 2],
                        "price": 250 + (i % 30) * 125, "is_mine": mine,
                        "is_favorite": i % 4 == 0,
                       "created_at": "2026-12-05T12:00:00+00:00", "status": "active"}))
    return result


def profile_view(car: dict, view: str | None) -> str:
    """Как services/top_car.profile_view: вид, если он есть у машины, иначе спереди."""
    return view if view in (car.get("views") or {}) else "front"


def profile_car_out(state: dict) -> dict:
    """Машина профиля в форме POST /api/profile/car и /api/top/me."""
    entry = state["garage"].get(state.get("profile_car_id"))
    car = next((c for c in CATALOG if entry and c["car_id"] == entry["car_id"]), None)
    if car is None:
        return {"car": None, "car_plate": None, "profile_car_view": None, "car_auto": False}
    return {"car": car_public(car, owned=True), "car_plate": entry.get("plate"),
            "profile_car_view": profile_view(car, state.get("profile_car_view")), "car_auto": False}


def players(n: int) -> list[dict]:
    result = []
    plate_pool = plates(max(n, 80))
    for i in range(n):
        model = CATALOG[i % len(CATALOG)] if i % 4 != 2 else None
        auto = bool(model) and i % 7 == 5   # шаг 18Г: машина не выбрана, в топе — из гаража (спереди)
        # сценарий long (180 игроков): длинные ники по 16 символов — на подиуме и в строках
        nick = ("ОченьДлинныйНик7" if i in (1, 6) and n >= 180 else
                NAMES[i % len(NAMES)] if i < 6 else f"Driver_{i:03d}")
        plate = plate_pool[i] if i % 5 != 3 else None   # без номера: каждый пятый (машина «без номера»)
        # шаг 20: у части игроков надет тег; шаг 22: аватары-картинки и темы (у VIP — и «Патруль»)
        avatar, look = synthetic_look(i, vip=i % 3 == 1,
                                      tag=("tag_driver", "tag_collector", "tag_rookie")[i % 3] if i % 5 == 1 else None)
        if i == 0:   # свой вид в топе — как в профиле стенда (SVG «Машина» без темы)
            avatar, look = "car", look_of("car")
        result.append({"id": PLAYER_ID if i == 0 else PLAYER_ID + i + 1,
                       "place": i + 1, "nickname": nick,
                       "avatar": avatar, "level": 3 + i % 35,
                       "look": look,
                       "is_vip": i % 3 == 1, "is_me": i == 0, "value": 40000 - i * 113,
                       "score": 40000 - i * 113, "plates_count": max(1, 60 - i % 45),
                       "total_spins": 2000 - i * 7, "duel_wins": max(0, 40 - i), "duel_losses": i % 17,
                       "duel_winrate": round(max(0, 0.8 - i * .003) * 100, 1),
                       "car": car_public(model, owned=True) if model else None,
                       "car_plate": public_plate(plate) if model else None,
                       "profile_car_view": ("front" if auto else profile_view(model, ("front", "rear", "angle")[i % 3])) if model else None,
                       "car_auto": auto})
    return result


def trade_rows(n: int, direction: str) -> list[dict]:
    rows = []
    sample = plates(80)
    for i in range(n):
        rows.append({"id": f"trade-{direction}-{i}", "from_id": PLAYER_ID + (0 if direction == "incoming" else 2),
                     "to_id": PLAYER_ID if direction == "incoming" else PLAYER_ID + 2,
                     "from": {"id": PLAYER_ID + i + 2, "nickname": NAMES[(i + 1) % len(NAMES)], "avatar": "car", "level": 10},
                     "other": {"id": PLAYER_ID + 2 + i % 5, "nickname": NAMES[1 + i % 5], "avatar": "car", "level": 10},
                     "to": {"id": PLAYER_ID, "nickname": "Demo_Racer", "avatar": "car", "level": 8},
                     "from_player": {"nickname": NAMES[(i + 1) % len(NAMES)], "avatar": "car", "level": 10},
                     "to_player": {"nickname": "Demo_Racer", "avatar": "car", "level": 8},
                     "give_plates": [sample[i % len(sample)]], "want_plates": [sample[(i + 15) % len(sample)]],
                     "give_laurels": 20, "want_laurels": 0,
                     "status": "pending" if i % 3 == 0 else ["accepted", "declined", "failed"][i % 3 - 1],
                     "created_at": "2026-12-05T12:00:00+00:00", "expires_at": "2026-12-07T12:00:00+00:00",
                     "fail_reason": None})
    return rows


def _preview_plate(country: str, index: int, rarity: str | None = None,
                   region_choice: str | None = None) -> dict:
    rarity = rarity if rarity in RARITIES else RARITIES[index % len(RARITIES)]
    # spin_force must show a plate whose displayed combination has that rarity too.
    digits3 = {"common": "135", "rare": "112", "epic": "121",
               "legendary": "777", "mythic": "777"}[rarity]
    digits4 = {"common": "1357", "rare": "1123", "epic": "1221",
               "legendary": "7777", "mythic": "7777"}[rarity]
    if country == "RU":
        letters = "ААА" if rarity == "mythic" else "АВС"
        display, region = f"{letters[0]}{digits3}{letters[1:]} 77", "77"
    elif country == "UA":
        letters = "AA" if rarity == "mythic" else "BC"
        display, region = f"AA {digits4} {letters}", "AA"
    elif country == "BY":
        letters = "AA" if rarity == "mythic" else "AB"
        display, region = f"{digits4} {letters}-3", "3"
    elif country == "KZ":
        letters = "AAA" if rarity == "mythic" else "ABC"
        display, region = f"{digits3} {letters} 02", "02"
    else:
        letters = "AA" if rarity == "mythic" else "AB"
        display, region = f"{letters}-{digits3}-{letters}", None
    # Same variant-A rule as production: a common plate never takes a capital or "beauty" region.
    special = rr.COUNTRIES[country]["capital"] | rr.COUNTRIES[country]["beauty"]
    applied = region_choice is not None and not (rarity == "common" and region_choice in special)
    if applied:
        display = {"RU": f"{display.rsplit(' ', 1)[0]} {region_choice}",
                   "UA": f"{region_choice} {display.split(' ', 1)[-1]}",
                   "BY": f"{display.rsplit('-', 1)[0]}-{region_choice}",
                   "KZ": f"{display.rsplit(' ', 1)[0]} {region_choice}"}[country]
        region = region_choice
    elif region_choice is not None:
        plain = next(code for code in rr.COUNTRIES[country]["regions"] if code not in special)
        display, region = display.replace(region, plain), plain
    elif country != "GE":
        # «Любой регион»: как в боевом генераторе, регион меняется от прокрутки к прокрутке
        plain = [x["code"] for x in region_rules.selectable_regions(country) if x["all_rarities"]]
        other = plain[(index * 7) % len(plain)]
        swapped = {"RU": f"{display.rsplit(' ', 1)[0]} {other}", "UA": f"{other} {display.split(' ', 1)[-1]}",
                   "BY": f"{display.rsplit('-', 1)[0]}-{other}", "KZ": f"{display.rsplit(' ', 1)[0]} {other}"}[country]
        if _preview_parse_plate(country, swapped)["rarity"] == rarity:
            display, region = swapped, other
    parsed = _preview_parse_plate(country, display)
    key, rarity = parsed["key"], parsed["rarity"]
    return {"id": f"{country}:{key}", "display": display, "country": country, "key": key,
            "rarity": rarity, "rarity_rank": RARITIES.index(rarity), "region": region,
            "created_at": datetime.now(timezone.utc).isoformat(), "listed": False}


def _preview_parse_plate(country: str, text: str) -> dict:
    if not isinstance(country, str) or not isinstance(text, str):
        raise ValueError("Укажите страну и номер текстом.")
    country = country.strip().upper()
    patterns = {
        "RU": r"([АВЕКМНОРСТУХABEKMHOPCTYX])(\d{3})([АВЕКМНОРСТУХABEKMHOPCTYX]{2})\s+(\d{2,3})",
        "UA": r"([A-Z]{2})\s+(\d{4})\s+([A-Z]{2})",
        "BY": r"(\d{4})\s+([A-Z]{2})-([1-7])",
        "KZ": r"(\d{3})\s+([A-Z]{3})\s+(\d{2})",
        "GE": r"([A-Z]{2})-(\d{3})-([A-Z]{2})",
    }
    pattern = patterns.get(country)
    match = re.fullmatch(pattern, text.strip(), re.IGNORECASE) if pattern else None
    if match is None:
        raise ValueError("Номер не соответствует формату страны.")
    parts = [part.upper() for part in match.groups()]
    if country == "RU":
        first, digits, tail, region = parts
        latin_to_cyr = dict(zip("ABEKMHOPCTYX", "АВЕКМНОРСТУХ"))
        letters = "".join(latin_to_cyr.get(ch, ch) for ch in first + tail)
        if int(region) == 0:
            raise ValueError("Неизвестный регион.")
        display = f"{letters[0]}{digits}{letters[1:]} {region}"
        digit_text, letter_text = digits, letters
    elif country == "UA":
        region, digit_text, letter_text = parts
        if region not in rr.COUNTRIES["UA"]["regions"]:
            raise ValueError("Неизвестный регион.")
        display = f"{region} {digit_text} {letter_text}"
    elif country == "BY":
        digit_text, letter_text, region = parts
        display = f"{digit_text} {letter_text}-{region}"
    elif country == "KZ":
        digit_text, letter_text, region = parts
        if not 1 <= int(region) <= 20:
            raise ValueError("Неизвестный регион.")
        display = f"{digit_text} {letter_text} {region}"
    else:
        left, digit_text, right = parts
        letter_text = left + right
        display = f"{left}-{digit_text}-{right}"
    if set(digit_text) == {"0"}:
        raise ValueError("Цифры номера не могут состоять только из нулей.")
    key = re.sub(r"[^A-Z0-9]", "", display.translate(str.maketrans("АВЕКМНОРСТУХ", "ABEKMHOPCTYX")))
    rarity = "common"
    if (digit_text in {"777", "001", "007", "100", "700", "0001", "0007", "0777", "7777"}
            or digit_text[-1:] == "0" and digit_text[0] != "0"):
        rarity = "legendary"
    elif (any(digit_text[index] == digit_text[index + 1] == digit_text[index + 2]
              for index in range(len(digit_text) - 2))
          or digit_text == digit_text[::-1]
          or {int(digit_text[index + 1]) - int(digit_text[index])
              for index in range(len(digit_text) - 1)} in ({1}, {-1})):
        rarity = "epic"
    elif any(digit_text[index] == digit_text[index + 1] for index in range(len(digit_text) - 1)):
        rarity = "rare"
    if letter_text and len(set(letter_text)) == 1:
        rarity = "mythic" if rarity in {"legendary", "epic"} else "rare"
    return {"country": country, "display": display, "key": key, "rarity": rarity,
            "region": region if country != "GE" else None}


def _preview_protection(plate: dict, items: list[dict]) -> str | None:
    if plate.get("rarity") in {"legendary", "mythic"}:
        return "auto_rarity"
    if any(item.get("kind") == "rarity" and item.get("rarity") == plate.get("rarity") for item in items):
        return "antiskip_rarity"
    if any(item.get("kind") == "plate" and item.get("country") == plate.get("country")
           and item.get("key") == plate.get("key") for item in items):
        return "antiskip_plate"
    return None


def _preview_pending_view(pending: dict | None) -> dict | None:
    if pending is None:
        return None
    left = max(0, math.ceil((pending["lock_until"] - datetime.now(timezone.utc)).total_seconds())) \
        if pending.get("lock_until") else 0
    return {"plate": public_plate(pending["plate"]), "protected": pending["protected"],
            "matched": pending["matched"], "lock_seconds_left": left}


def ws_context(own: dict, state: dict, n: int, scopes: list[str]) -> dict:
    """Данные для шаблонов /__ws/emit (шаг 24): лоты в формате лент рынков стенда, без полей смотрящего."""
    now = datetime.now(timezone.utc).isoformat()
    plate = listing_rows(1)[0]
    plate_lot = with_looks({k: v for k, v in plate.items() if k not in ("is_mine", "is_favorite")}
                           | {"id": f"ws-lot-{n}", "listing_id": f"ws-lot-{n}", "created_at": now})
    # Самый новый чужой лот — первый в ленте «новые»: market_cars_removed закрывает видимую карточку
    lots = sorted((lot for lot in car_lots(state, own, 60) if not lot["is_mine"]),
                  key=lambda lot: lot["created_at"], reverse=True) or [{"id": "carlot-none"}]
    car_lot = with_looks({k: v for k, v in lots[0].items() if k != "is_mine"}
                         | {"id": f"ws-carlot-{n}", "uid": f"wscar{n:05d}", "created_at": now})
    return {"laurels": own["laurels"], "plate_lot": plate_lot, "car_lot": car_lot,
            "car_lot_existing": lots[0]["id"], "n": n, "scopes": scopes,
            "attacker": {"id": PLAYER_ID + 6, "nickname": "Night_Racer", "avatar": "crown",
                         "look": look_of("crown", "tag_driver")}}


class PreviewHandler(BaseHTTPRequestHandler):
    server_version = "NOMERA-Preview/9.0.2-stdlib"

    def log_message(self, fmt: str, *args: object) -> None:
        print("[preview] " + (fmt % args))

    def _guard(self, handler) -> None:
        """Keep handler exceptions as JSON responses instead of dropping the socket."""
        try:
            handler()
        except Exception as exc:
            traceback.print_exc()
            if getattr(self, "_response_started", False):
                return
            try:
                self._json({"error": f"Ошибка стенда: {exc}"}, 500)
            except Exception:
                traceback.print_exc()

    def _send(self, status: int, content: bytes, content_type: str) -> None:
        self._response_started = True
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(content)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(content)

    def _cosmetics(self, path: str, body: dict, state: dict, own: dict, cos: frozenset = frozenset()) -> None:
        """Шаг 20: GET /api/cosmetics, POST /api/cosmetics/buy|equip (в памяти стенда), правила — как
        services/cosmetics.access: VIP, уровень, покупка за лавры со списанием."""
        catalog = COSMETICS + (TEST_SIGNALS if "signal" in cos else [])
        vip, level = bool(own.get("is_vip")), own["level"]

        def lock_of(c: dict, mine: bool) -> str | None:
            kind = c["price"]["kind"]
            if mine: return None
            if kind == "free": return None
            if kind == "vip": return None if vip else "need_vip"
            if kind == "level": return None if level >= c["price"].get("amount", 0) else "need_level"
            return "not_owned"

        with SCENARIO_STATE_LOCK:
            owned = state.setdefault("cos_owned", set())
            equipped = state.setdefault("cos_equipped", {})
            price = None
            if path == "cosmetics/buy":
                item = COSMETICS_BY_ID.get(body.get("item_id"))
                if item is None or item["type"] not in PLAYER_TYPES:
                    return self._json({"error": "Такого предмета нет.", "code": "not_found"}, 404)
                if item["price"]["kind"] != "laurels":
                    return self._json({"error": "Этот предмет не продаётся за лавры.", "code": "not_for_sale"}, 400)
                if item["id"] in owned:
                    return self._json({"error": "Этот предмет у вас уже есть.", "code": "already_owned"}, 409)
                price = item["price"]["amount"]
                if state["laurels"] < price:
                    return self._json({"error": f"Не хватает лавров: нужно {price}, у вас {state['laurels']}. Ничего не списано.",
                                       "code": "not_enough_laurels"}, 400)
                state["laurels"] -= price
                own["laurels"] = state["laurels"]
                owned.add(item["id"])
            elif path == "cosmetics/equip":
                itype, item_id = body.get("type"), body.get("item_id")
                if itype not in PLAYER_TYPES:
                    return self._json({"error": "Неизвестный тип предмета.", "code": "wrong_type"}, 400)
                if item_id is not None:
                    item = COSMETICS_BY_ID.get(item_id)
                    if item is None or item["type"] != itype:
                        return self._json({"error": "Такого предмета нет.", "code": "not_found"}, 404)
                    code = lock_of(item, item_id in owned)
                    if code:
                        text = {"need_vip": "Этот предмет доступен только с активным VIP.",
                                "need_level": f"Этот предмет открывается с {item['price'].get('amount')} уровня.",
                                "not_owned": "Этого предмета у вас нет."}[code]
                        return self._json({"error": text, "code": code}, 403)
                if itype == "avatar":
                    state["avatar"] = item_id or DEFAULT_AVATAR
                elif item_id is None:
                    equipped.pop(itype, None)
                else:
                    equipped[itype] = item_id
            avatar = state.get("avatar") or own["avatar"]
            eq = {"avatar": avatar, **{s: equipped.get(s) for s in ("theme", "tag", "plate_anim")}}
            items = []
            for c in sorted(catalog, key=lambda c: (c["type"], c.get("sort", 0), c["id"])):
                row = {k: c[k] for k in ("id", "type", "title", "rarity", "price", "available", "params")}
                if c["type"] in PLAYER_TYPES:
                    mine = c["id"] in owned
                    row.update(for_car=False, owned=mine, lock=lock_of(c, mine), equipped=eq.get(c["type"]) == c["id"])
                else:
                    row["for_car"] = True
                items.append(row)
            look = own_look(avatar, equipped, vip)
        out = {"items": items, "owned": sorted(owned), "equipped": eq, "look": look, "level": level,
               "is_vip": vip, "laurels": state["laurels"]}
        if path == "cosmetics":
            return self._json(out)
        return self._json({"ok": True, **({"item_id": body.get("item_id"), "price": price} if price is not None else {}), **out})

    def _car_cosmetic(self, path: str, body: dict, state: dict) -> None:
        """Шаг 20: POST /api/garage/cosmetic/buy {uid, item_id}, POST /api/garage/cosmetic {uid, slot, item_id}.
        Пока машина на рынке — 409 car_listed. Сигналы стенда — TEST_SIGNALS (вариант cos=signal)."""
        with SCENARIO_STATE_LOCK:
            entry = next((e for e in state["garage"].values() if e.get("uid") == body.get("uid")), None)
            if entry is None:
                return self._json({"error": "Этой машины нет в вашем гараже."}, 404)
            if entry.get("market_price") is not None:
                return self._json({"error": "Машина выставлена на рынок. Сначала снимите её с продажи.", "code": "car_listed"}, 409)
            owned = entry.setdefault("cos_owned", [])
            item = TEST_SIGNALS_BY_ID.get(body.get("item_id")) if body.get("item_id") is not None else None
            if body.get("item_id") is not None and item is None:
                return self._json({"error": "Такого предмета нет.", "code": "not_found"}, 404)
            price = None
            if path == "garage/cosmetic/buy":
                if item["price"]["kind"] != "laurels":
                    return self._json({"error": "Этот предмет бесплатный: его можно сразу надеть.", "code": "not_for_sale"}, 400)
                if item["id"] in owned:
                    return self._json({"error": "Этот предмет у вас уже есть.", "code": "already_owned"}, 409)
                price = item["price"]["amount"]
                if state["laurels"] < price:
                    return self._json({"error": f"Не хватает лавров: нужно {price}, у вас {state['laurels']}. Ничего не списано.",
                                       "code": "not_enough_laurels"}, 400)
                state["laurels"] -= price
                owned.append(item["id"])
            else:
                if body.get("slot") != "signal":
                    return self._json({"error": "Неизвестный слот машины.", "code": "wrong_type"}, 400)
                if item is not None and item["price"]["kind"] != "free" and item["id"] not in owned:
                    return self._json({"error": "Этого предмета у вас нет.", "code": "not_owned"}, 403)
                entry["cos_signal"] = item["id"] if item else None
            car = next((c for c in CATALOG if c["car_id"] == entry["car_id"]), None)
            out = {"ok": True, "item": garage_item(car, entry)}
            if price is not None:
                out.update(item_id=item["id"], price=price, laurels=state["laurels"])
        return self._json(out)

    def _admin(self, path: str, body: dict, state: dict) -> None:
        """Шаг 20: тестовая админка стенда (вариант cos=admin). Косметика выдаётся себе по-настоящему
        (в памяти стенда), другому игроку — только ответ ok."""
        if path == "admin/laurels":
            with SCENARIO_STATE_LOCK:
                state["laurels"] = max(0, state["laurels"] + int(body.get("amount") or 0))
                return self._json({"ok": True, "laurels": state["laurels"]})
        if path in ("admin/cosmetic/grant", "admin/cosmetic/remove"):
            item = COSMETICS_BY_ID.get(body.get("item_id")) or TEST_SIGNALS_BY_ID.get(body.get("item_id"))
            if item is None:
                return self._json({"error": "Такого предмета нет."}, 404)
            if item["price"]["kind"] == "free":
                return self._json({"error": "Бесплатный предмет и так есть у всех."}, 400)
            who = body.get("user_id")
            if who not in (None, PLAYER_ID) and not any(p["id"] == who for p in players(200)):
                return self._json({"error": "Игрок с таким id не найден."}, 404)
            if who in (None, PLAYER_ID) and item["type"] in PLAYER_TYPES:
                with SCENARIO_STATE_LOCK:
                    owned = state.setdefault("cos_owned", set())
                    if path.endswith("grant"):
                        if item["id"] in owned:
                            return self._json({"error": "Этот предмет у вас уже есть."}, 409)
                        owned.add(item["id"])
                    else:
                        if item["id"] not in owned:
                            return self._json({"error": "Этого предмета у вас нет."}, 404)
                        owned.discard(item["id"])
                        eq = state.setdefault("cos_equipped", {})
                        if eq.get(item["type"]) == item["id"]: eq.pop(item["type"])
            return self._json({"ok": True, "item_id": item["id"]})
        return self._json({"error": "Не найдено (стенд)"}, 404)

    def _json(self, data: dict, status: int = 200) -> None:
        data = with_looks(data)   # шаг 20: look/seller_look, как в боевом API
        self._send(status, json.dumps(data, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")

    def _query(self) -> tuple[str, dict[str, list[str]]]:
        parsed = urlsplit(self.path)
        return unquote(parsed.path), parse_qs(parsed.query, keep_blank_values=True)

    def _cookie_scenario(self) -> str:
        cookie = SimpleCookie()
        try:
            cookie.load(self.headers.get("Cookie", ""))
            value = cookie.get("preview_scenario").value if cookie.get("preview_scenario") else "full"
        except Exception:
            value = "full"
        return value if value in SCENARIOS else "full"

    def _cookie_fail(self) -> str:
        cookie = SimpleCookie()
        try:
            cookie.load(self.headers.get("Cookie", ""))
            value = cookie.get("preview_fail").value if cookie.get("preview_fail") else ""
        except Exception:
            value = ""
        return value.strip("/") if re.fullmatch(r"[a-z0-9/_-]{1,60}", value or "") else ""

    def _cookie_dm(self) -> frozenset:
        cookie = SimpleCookie()
        try:
            cookie.load(self.headers.get("Cookie", ""))
            value = cookie.get("preview_dm").value if cookie.get("preview_dm") else ""
        except Exception:
            value = ""
        return frozenset(v for v in value.split(",") if v in dm_stand.DM_VARIANTS)

    def _cookie_chat(self) -> frozenset:
        cookie = SimpleCookie()
        try:
            cookie.load(self.headers.get("Cookie", ""))
            value = cookie.get("preview_chat").value if cookie.get("preview_chat") else ""
        except Exception:
            value = ""
        return frozenset(v for v in value.split(",") if v in chat_stand.CHAT_VARIANTS)

    def _cookie_ws(self) -> str:
        cookie = SimpleCookie()
        try:
            cookie.load(self.headers.get("Cookie", ""))
            value = cookie.get("preview_ws").value if cookie.get("preview_ws") else ""
        except Exception:
            value = ""
        return value if value in ws_stand.WS_MODES else ""

    def _ws_emit(self, query: dict[str, list[str]]) -> None:
        """GET /__ws/emit?name=…: событие из ws_templates всем соединениям /ws стенда (шаг 24)."""
        name = query.get("name", [""])[0]
        if name not in ws_templates.TEMPLATES:
            return self._json({"names": sorted(ws_templates.TEMPLATES), **ws_stand.status()},
                              200 if not name else 404)
        scenario = self._cookie_scenario()
        scenario = "full" if scenario == "error" else scenario
        cos = self._cookie_cos()
        state = scenario_state(scenario, cos)
        own = self._own_profile(scenario, cos, state)
        try:
            count = min(20, max(1, int(query.get("count", ["1"])[0])))
        except ValueError:
            count = 1
        scopes = [s for s in query.get("scopes", [""])[0].split(",") if s]
        sent = 0
        for _ in range(count):
            message = ws_templates.build(name, ws_context(own, state, next(_WS_SEQ), scopes))
            sent += ws_stand.emit({**message, "at": ws_stand.now_ms()})
        return self._json({"ok": True, "name": name, "sent": sent, **ws_stand.status()})

    def _cookie_cos(self) -> frozenset:
        cookie = SimpleCookie()
        try:
            cookie.load(self.headers.get("Cookie", ""))
            value = cookie.get("preview_cos").value if cookie.get("preview_cos") else ""
        except Exception:
            value = ""
        return frozenset(v for v in value.split(",") if v in COS_VARIANTS)

    def _cookie_spin_force(self) -> str | None:
        cookie = SimpleCookie()
        try:
            cookie.load(self.headers.get("Cookie", ""))
            value = cookie.get("preview_spin_force").value if cookie.get("preview_spin_force") else ""
        except Exception:
            value = ""
        return value if value in RARITIES else None

    def _read_json(self) -> dict:
        try:
            length = min(1_000_000, max(0, int(self.headers.get("Content-Length", "0"))))
        except ValueError:
            raise ValueError("Некорректный Content-Length") from None
        raw = self.rfile.read(length) if length else b"{}"
        if not raw:
            return {}
        try:
            value = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise ValueError("Ожидался JSON") from None
        if not isinstance(value, dict):
            raise ValueError("JSON-тело должно быть объектом")
        return value

    def do_GET(self) -> None:
        self._guard(self._handle_get)

    def _handle_get(self) -> None:
        path, query = self._query()
        if path == "/" and query.get("scenario", [""])[0] == "plates":
            self._file(PREVIEW / "plates.html")   # сравнение шрифтов и пропорций номеров (шаг 12Б.1)
        elif path == "/" and query.get("scenario", [""])[0] == "cars_quads":
            self._file(PREVIEW / "cars_quads.html")   # отладка номеров на всех видах машин
        elif path == "/":
            self._index(query)
        elif path == "/ws":   # шаг 24: только с ?ws=on|drop, иначе 404, как раньше
            ws_stand.serve(self, self._cookie_ws(), self._hello)
        elif path == "/__ws/emit":
            self._ws_emit(query)
        elif path == "/preview/tg-stub.js":
            self._file(PREVIEW / "tg-stub.js")
        elif path in {f"/preview/ref/{c}_ref.png" for c in ("ru", "ua", "by", "kz", "kz_xxx", "kz_ggg")}:
            self._file(PREVIEW / "ref" / path.rsplit("/", 1)[1])   # обрезки референсов, только для сравнения на стенде
        elif path == "/preview/check_quad.mjs":
            self._file(ROOT / "tools" / "check_quad.mjs")   # проверка quad.js без Node (?only=QUAD)
        elif path == "/preview/bounds.js":
            self._file(PREVIEW / "bounds.js")   # проверка границ глифов (?scenario=plates&only=BOUNDS)
        elif path == "/preview/stroke.js":
            self._file(PREVIEW / "stroke.js")   # замер толщины штриха номера (?scenario=plates&only=STROKE)
        elif path == "/preview/cars_quads.js":
            self._file(PREVIEW / "cars_quads.js")
        elif path == "/preview/cars_quads.json":
            # каталог перечитывается на каждый запрос: правки quad видны без перезапуска стенда
            fresh = json.loads((ROOT / "data" / "cars_catalog.json").read_text(encoding="utf-8"))["cars"]
            self._json([car_public(car) for car in fresh])
        elif path.startswith("/static/"):
            self._static(path)
        elif path.startswith("/api/"):
            self._api(path[5:], query, {})
        else:
            self._json({"error": "Не найдено (стенд)"}, 404)

    def do_HEAD(self) -> None:
        self.do_GET()

    def do_POST(self) -> None:
        self._guard(self._dispatch_write)

    def do_PUT(self) -> None:
        self._guard(self._dispatch_write)

    def do_PATCH(self) -> None:
        self._guard(self._dispatch_write)

    def do_DELETE(self) -> None:
        self._guard(self._dispatch_write)

    def _dispatch_write(self) -> None:
        path, query = self._query()
        if not path.startswith("/api/"):
            self._json({"error": "Не найдено (стенд)"}, 404)
            return
        try:
            body = self._read_json()
        except ValueError as exc:
            self._json({"error": str(exc)}, 400)
            return
        self._api(path[5:], query, body)

    def _index(self, query: dict[str, list[str]]) -> None:
        mode = query.get("scenario", ["full"])[0]
        if mode not in SCENARIOS:
            mode = "full"
        html = (STATIC / "index.html").read_text(encoding="utf-8")
        remote = '<script src="https://telegram.org/js/telegram-web-app.js"></script>'
        html = html.replace(remote, '<script src="/preview/tg-stub.js"></script>', 1)
        if remote in html:
            html = html.replace(remote, "", 1)
        content = html.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(content)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Set-Cookie", f"preview_scenario={mode}; Path=/; HttpOnly; SameSite=Lax")
        spin_force = query.get("spin_force", [""])[0]
        if spin_force in RARITIES:
            self.send_header("Set-Cookie", f"preview_spin_force={spin_force}; Path=/; HttpOnly; SameSite=Lax")
        elif "spin_force" in query:
            self.send_header("Set-Cookie", "preview_spin_force=; Path=/; Max-Age=0; HttpOnly; SameSite=Lax")
        fail = query.get("fail", [""])[0].strip("/")
        if re.fullmatch(r"[a-z0-9/_-]{1,60}", fail):
            self.send_header("Set-Cookie", f"preview_fail={fail}; Path=/; HttpOnly; SameSite=Lax")
        else:   # без fail= (или с пустым) прежний префикс сбрасывается
            self.send_header("Set-Cookie", "preview_fail=; Path=/; Max-Age=0; HttpOnly; SameSite=Lax")
        cos = ",".join(v for v in query.get("cos", [""])[0].split(",") if v in COS_VARIANTS)
        if cos:   # шаг 20: варианты «Оформления»; без cos= сбрасываются
            self.send_header("Set-Cookie", f"preview_cos={cos}; Path=/; HttpOnly; SameSite=Lax")
        else:
            self.send_header("Set-Cookie", "preview_cos=; Path=/; Max-Age=0; HttpOnly; SameSite=Lax")
        dm = ",".join(v for v in query.get("dm", [""])[0].split(",") if v in dm_stand.DM_VARIANTS)
        if dm:   # шаг 21: варианты личных сообщений (muted); без dm= сбрасываются
            self.send_header("Set-Cookie", f"preview_dm={dm}; Path=/; HttpOnly; SameSite=Lax")
        else:
            self.send_header("Set-Cookie", "preview_dm=; Path=/; Max-Age=0; HttpOnly; SameSite=Lax")
        chat = ",".join(v for v in query.get("chat", [""])[0].split(",") if v in chat_stand.CHAT_VARIANTS)
        if chat:   # шаг 23: варианты общего чата; без chat= сбрасываются
            self.send_header("Set-Cookie", f"preview_chat={chat}; Path=/; HttpOnly; SameSite=Lax")
        else:
            self.send_header("Set-Cookie", "preview_chat=; Path=/; Max-Age=0; HttpOnly; SameSite=Lax")
        ws = query.get("ws", [""])[0]
        if ws in ws_stand.WS_MODES:   # шаг 24: /ws стенда; ?ws=off (или любое другое) выключает
            self.send_header("Set-Cookie", f"preview_ws={ws}; Path=/; HttpOnly; SameSite=Lax")
        elif "ws" in query:
            self.send_header("Set-Cookie", "preview_ws=; Path=/; Max-Age=0; HttpOnly; SameSite=Lax")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(content)

    def _static(self, url_path: str) -> None:
        relative = unquote(url_path[len("/static/"):])
        if relative.startswith("cosmetics/") and "badimg" in self._cookie_cos():
            self._json({"error": "Картинка недоступна (стенд, cos=badimg)"}, 404)   # шаг 22
            return
        target = (STATIC / relative).resolve()
        try:
            target.relative_to(STATIC.resolve())
        except ValueError:
            self._json({"error": "Не найдено (стенд)"}, 404)
            return
        if not target.is_file():
            self._json({"error": "Не найдено (стенд)"}, 404)
            return
        self._file(target)

    def _file(self, path: Path) -> None:
        if not path.is_file():
            self._json({"error": "Не найдено (стенд)"}, 404)
            return
        content_type = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        if path.suffix.lower() in {".js", ".mjs"}:
            content_type = "text/javascript"   # реестр Windows может отдавать другой тип, модуль не загрузится
        if path.suffix.lower() in {".js", ".mjs", ".css", ".svg", ".json"}:
            content_type += "; charset=utf-8"
        self._send(200, path.read_bytes(), content_type)

    def _car_market(self, path: str, q: dict, body: dict, state: dict, own: dict, empty: bool, scenario: str) -> None:
        """Рынок машин стенда (шаг 18В): те же поля и коды ошибок, что routes/car_market.py."""
        n_players = 0 if empty else (200 if scenario == "long" else 60)
        coded = lambda status, code, text: self._json({"error": text, "code": code}, status)
        rules = {"fee_percent": CAR_FEE_PERCENT, "min_fee": CAR_MIN_FEE, "min_price": CAR_MIN_PRICE, "max_price": CAR_MAX_PRICE}
        with SCENARIO_STATE_LOCK:
            lots = car_lots(state, own, n_players)
            if path == "market/cars/listings":
                try:
                    page, per_page = max(1, int(q.get("page") or 1)), min(50, max(1, int(q.get("per_page") or 20)))
                    tier = int(q["tier"]) if q.get("tier") else None
                    lo = int(q["min_price"]) if q.get("min_price") else None
                    hi = int(q["max_price"]) if q.get("max_price") else None
                except ValueError:
                    return self._json({"error": "Некорректный параметр."}, 400)
                sort = q.get("sort") or "new"
                if sort not in {"new", "price_asc", "price_desc", "tier"}:
                    return self._json({"error": "Неизвестная сортировка. Доступно: new, price_asc, price_desc, tier."}, 400)
                if lo is not None and hi is not None and lo > hi:
                    return self._json({"error": "Минимальная цена больше максимальной."}, 400)
                text = (q.get("q") or "").strip().lower()[:40]
                items = [l for l in lots if (tier is None or l["tier"] == tier) and (not text or text in l["title"].lower())
                         and (lo is None or l["price"] >= lo) and (hi is None or l["price"] <= hi)]
                items.sort(key=lambda l: l["created_at"], reverse=True)
                if sort == "price_asc":
                    items.sort(key=lambda l: l["price"])
                elif sort == "price_desc":
                    items.sort(key=lambda l: -l["price"])
                elif sort == "tier":
                    items.sort(key=lambda l: (-l["tier"], l["price"]))
                total = len(items)
                return self._json({"items": items[(page - 1) * per_page: page * per_page], "page": page, "per_page": per_page,
                                   "total": total, "pages": max(1, math.ceil(total / per_page)), "laurels": state["laurels"]})
            if path == "market/cars/my":
                mine = [{**l, "fee": car_fee(l["price"]), "payout": l["price"] - car_fee(l["price"])} for l in lots if l["is_mine"]]
                return self._json({"listings": mine, "active_count": len(mine), "limit": CAR_MARKET_LIMIT,
                                   "sales": state["car_sales"], "purchases": state["car_purchases"], "rules": rules,
                                   "laurels": state["laurels"]})
            if path == "market/cars/list":
                uid, price = body.get("uid"), body.get("price")
                entry = next((e for e in state["garage"].values() if e.get("uid") == uid), None)
                if entry is None:
                    return self._json({"error": "Этой машины нет в вашем гараже."}, 404)
                if entry.get("market_price") is not None:
                    return coded(409, "already_listed", "Эта машина уже выставлена на рынок.")
                if isinstance(price, bool) or not isinstance(price, int) or not CAR_MIN_PRICE <= price <= CAR_MAX_PRICE:
                    return self._json({"error": f"Цена — целое число от {CAR_MIN_PRICE} до {CAR_MAX_PRICE} лавров."}, 400)
                if sum(1 for l in lots if l["is_mine"]) >= CAR_MARKET_LIMIT:
                    return self._json({"error": f"Достигнут лимит активных объявлений машин: {CAR_MARKET_LIMIT}."}, 400)
                entry["market_price"] = price
                entry["listed_at"] = datetime.now(timezone.utc).isoformat()
                listing = next(l for l in car_lots(state, own, 0) if l["uid"] == uid)
                return self._json({"listing": listing, "fee": car_fee(price), "payout": price - car_fee(price),
                                   "laurels": state["laurels"]})
            if path == "market/cars/cancel":
                lid = body.get("listing_id")
                entry = next((e for e in state["garage"].values() if f"carlot-{e.get('uid')}" == lid), None)
                if entry is None and not any(l["id"] == lid for l in lots):
                    return self._json({"error": "Объявление не найдено."}, 404)
                if entry is None:
                    return self._json({"error": "Это объявление не ваше."}, 403)
                if entry.get("market_price") is None:
                    return self._json({"error": "Объявление уже закрыто: машина продана или снята с продажи."}, 409)
                entry["market_price"] = None
                entry.pop("listed_at", None)
                return self._json({"ok": True, "listing_id": lid, "uid": entry["uid"]})
            # market/cars/buy
            lid = body.get("listing_id")
            lot = next((l for l in lots if l["id"] == lid), None)
            if lot is not None and lot["is_mine"]:
                return coded(400, "own_listing", "Нельзя купить свою машину.")
            if lot is None:
                return coded(409, "gone", "Эта машина уже продана или снята с продажи.")
            if lot["car_id"] in state["garage"]:
                return coded(409, "same_model", "У вас уже есть такая модель. В гараже может быть только одна машина каждой модели.")
            if state["laurels"] < lot["price"]:
                return coded(400, "not_enough_laurels",
                             f"Не хватает лавров: нужно {lot['price']}, у вас {state['laurels']}. Ничего не списано.")
            state["laurels"] -= lot["price"]
            state["car_bought_lots"].add(lid)
            car_id = lot["car_id"]
            if not state["garage"] and state["profile_car_id"] is None:
                state["profile_car_id"], state["profile_car_view"] = car_id, "front"
            now = datetime.now(timezone.utc).isoformat()
            # Стенд: uid своей машины — из car_id (история владения стенда так различает свои машины)
            state["garage"][car_id] = {"car_id": car_id, "price_paid": CAR_TIER_PRICES[lot["tier"]], "plate": None,
                                       "bought_at": now, "uid": b32(car_id), "pinned_at": None, "likes": 0, "market_price": None}
            state["car_purchases"].insert(0, {"uid": lot["uid"], "car_id": car_id, "title": lot["title"], "tier": lot["tier"],
                                              "price": lot["price"], "sold_at": now, "seller_id": lot["seller_id"],
                                              "seller_nickname": lot["seller_nickname"]})
            return self._json({"ok": True, "car": {"uid": lot["uid"], "car_id": car_id, "title": lot["title"], "tier": lot["tier"]},
                               "price": lot["price"], "laurels": state["laurels"]})

    @staticmethod
    def _own_profile(scenario: str, cos: frozenset, preview_state: dict) -> dict:
        """Свой профиль, как /api/me (и снимок hello на /ws стенда, шаг 24)."""
        own = profile(scenario == "empty")
        if "vip" in cos: own["is_vip"] = True
        if "level" in cos: own.update(level=12, xp=4100, xp_into_level=100, xp_for_next=600)
        with SCENARIO_STATE_LOCK:
            for field in ("laurels", "xp", "free_spins", "total_spins", "score", "plates_count"):
                own[field] = preview_state[field]
            for field in ("nickname", "avatar"):   # шаг 17Б: изменение профиля сохраняется до перезапуска стенда
                if preview_state.get(field):
                    own[field] = preview_state[field]
            # шаг 20: вид игрока (аватар и надетый тег), как look в /api/me
            # шаг 22: и надетая тема; VIP закончился — VIP-тег и VIP-тема не показываются
            own["look"] = own_look(own["avatar"], preview_state.get("cos_equipped"), bool(own.get("is_vip")))
        return own

    def _hello(self) -> dict:
        """Снимок hello для /ws стенда: те же поля, что realtime.build_hello (шаг 24)."""
        scenario = self._cookie_scenario()
        scenario = "full" if scenario == "error" else scenario
        cos = self._cookie_cos()
        own = self._own_profile(scenario, cos, scenario_state(scenario, cos))
        empty = scenario == "empty"
        return {"needs_registration": False, "profile": own, "incoming_pending": 0 if empty else 3,
                "notify_trades": True, "dm_unread_threads": 0 if empty else 2,
                "dm_unread_messages": 0 if empty else 5}

    def _api(self, path: str, query: dict[str, list[str]], body: dict) -> None:
        method = self.command
        scenario = self._cookie_scenario()
        fail = self._cookie_fail()
        if fail:
            broken = path.startswith(fail)
        else:
            broken = scenario == "error" and path not in ERROR_STARTUP_PATHS
        if broken:
            self._json({"error": f"Демонстрационная ошибка API: {path}"}, 500)
            return
        if scenario == "error":
            scenario = "full"   # запросы запуска (и всё, что не попало под fail=) отвечают как в full
        empty = scenario == "empty"
        normal = 180 if scenario == "long" else (0 if empty else 60)
        q = {key: values[0] for key, values in query.items()}
        cos = self._cookie_cos()
        preview_state = scenario_state(scenario, cos)
        own = self._own_profile(scenario, cos, preview_state)

        if chat_stand.is_chat_path(path, body):
            # шаг 23: состояние чата своё у сценария и набора вариантов; admin из ?cos= тоже даёт админку чата
            chat_vars = self._cookie_chat() | ({"admin"} if "admin" in cos else set())
            key = scenario if not chat_vars else f"{scenario}|{','.join(sorted(chat_vars))}"
            long_nick = {"id": PLAYER_ID + 990, "nickname": "ОченьДлинныйНик7", "avatar": "crown", "level": 41,
                         "look": look_of("crown", "tag_collector"), "is_vip": True}
            people = [long_nick, *(p for p in players(12) if not p["is_me"])]
            me_card = {"id": PLAYER_ID, "nickname": own["nickname"], "avatar": own["avatar"],
                       "look": own.get("look"), "level": own.get("level", 12), "is_vip": bool(own.get("is_vip"))}
            st = chat_stand.state_for(key, scenario, frozenset(chat_vars), people, me_card)
            status, data = chat_stand.handle(method, path, q, body, st, {"id": PLAYER_ID})
            return self._json(data, status)

        if path.split("/")[0] in ("dm", "blocks", "reports"):
            dm_vars = self._cookie_dm()   # шаг 21: состояние DM своё у сценария и набора вариантов
            key = scenario if not dm_vars else f"{scenario}|{','.join(sorted(dm_vars))}"
            st = dm_stand.state_for(key, scenario, look_of)
            target = (path[len("dm/with/"):] if path.startswith("dm/with/")
                      else (body or {}).get("to_id") if path == "dm/send" else None)
            if target is not None:   # новый диалог с игроком из топа (кнопка «Написать» в профиле)
                found = next((p for p in players(200) if str(p["id"]) == str(target) and not p["is_me"]), None)
                if found:
                    dm_stand.add_person(st, found)
            if path == "blocks" and method == "POST":   # шаг 23: блок автора из меню сообщения общего чата
                card = chat_stand.person((body or {}).get("user_id"))
                if card:
                    dm_stand.add_person(st, {**card, "is_vip": card["vip"]})
            status, data = dm_stand.handle(method, path, q, body, st, {"id": PLAYER_ID}, "muted" in dm_vars)
            if status == 200 and (path == "blocks" and method == "POST" or path.startswith("blocks/") and method == "DELETE"):
                chat_stand.set_block(data.get("user_id"), method == "POST")   # шаг 23: блок скрывает автора и в чате
            return self._json(data, status)

        get_paths = {"me", "cosmetics", "info/odds", "spin/status", "antiskip", "inventory", "market/listings", "market/my", "market/history",
                     "market/favorites", "plates/lookup", "spin/regions", "top", "top/me", "top/search", "top/plates",
                     "cars", "garage", "duels/config", "duels/state", "duels/history", "trades/config", "trades/summary",
                     "trades/incoming", "trades/outgoing", "friends", "bonus/daily", "tasks",
                     "snowflake/status", "admin/me", "market/cars/listings", "market/cars/my"}
        post_paths = {"cosmetics/buy", "cosmetics/equip", "garage/cosmetic/buy", "garage/cosmetic",
                      "admin/cosmetic/grant", "admin/cosmetic/remove", "admin/laurels", "spin", "spin/claim", "antiskip", "antiskip/preview", "antiskip/remove",
                      "profile", "register", "market/buy", "market/cancel", "market/favorite", "market/list", "cars/buy", "cars/sell",
                      "garage/plate", "garage/plate/remove", "profile/car", "duels/preview", "duels/defense", "duels/start", "trades/create",
                      "trades/notify", "bonus/daily/claim", "tasks/claim", "snowflake/catch",
                      "workshop/craft", "upgrader/preview", "upgrader/run", "inventory/pin", "inventory/delete", "likes",
                      "garage/pin", "market/cars/list", "market/cars/cancel", "market/cars/buy"}
        get_paths.update({"garage/plate-candidates", "workshop/recipes", "upgrader/config"})
        parts = path.split("/")
        car_detail_id = None
        if len(parts) == 2 and parts[0] == "cars" and parts[1].isascii() and parts[1].isdecimal():
            car_detail_id = int(parts[1])
        trade_player_plates = (len(parts) == 4 and parts[0] == "trades" and parts[1] == "player"
                               and parts[2].isascii() and parts[2].isdecimal() and parts[3] == "plates")
        owners_plate_id = None
        if len(parts) == 4 and parts[:2] == ["history", "plate"] and parts[3] == "owners":
            owners_plate_id = unquote(parts[2])
        top_player_id = None
        if len(parts) == 3 and parts[:2] == ["top", "player"] and parts[2].isascii() and parts[2].isdecimal():
            top_player_id = int(parts[2])
        profile_plates_id = None   # шаг 17: номера игрока в профиле
        if len(parts) == 3 and parts[0] == "players" and parts[2] == "plates" and parts[1].isascii() and parts[1].isdecimal():
            profile_plates_id = int(parts[1])
        player_cars_id = None      # шаг 18В: машины игрока в профиле
        if len(parts) == 3 and parts[0] == "players" and parts[2] == "cars" and parts[1].isascii() and parts[1].isdecimal():
            player_cars_id = int(parts[1])
        owners_car_uid = None      # шаг 18В: история владения машиной
        if len(parts) == 4 and parts[:2] == ["history", "car-item"] and parts[3] == "owners":
            owners_car_uid = unquote(parts[2])
        trade_action = (len(parts) == 3 and parts[0] == "trades" and bool(parts[1])
                        and parts[2] in {"accept", "decline", "cancel"})
        allowed = set()
        if (path in get_paths or car_detail_id is not None or trade_player_plates or top_player_id is not None
                or owners_plate_id is not None or profile_plates_id is not None
                or player_cars_id is not None or owners_car_uid is not None):
            allowed.add("GET")
        if path in post_paths or trade_action:
            allowed.add("POST")
        if method not in allowed:
            if not allowed:
                print(f"[preview] API не покрыт стендом: {method} /api/{path}")
                self._json({"error": "Не найдено (стенд)"}, 404)
            else:
                self._json({"error": "Метод не поддерживается (стенд)"}, 405)
            return

        if path == "admin/me":
            if "admin" in cos: return self._json({"is_admin": True})
            return self._json({"error": "Недоступно в стенде"}, 404)
        if path.startswith("admin/"):
            if "admin" not in cos: return self._json({"error": "Не найдено"}, 404)
            return self._admin(path, body, preview_state)
        if path.startswith("garage/cosmetic"):   # шаг 20: косметика машины
            return self._car_cosmetic(path, body, preview_state)
        if path.startswith("market/cars/"):   # шаг 18В: рынок машин
            return self._car_market(path, q, body, preview_state, own, empty, scenario)
        if path == "me": return self._json({"needs_registration": False, "profile": own})
        if path.startswith("cosmetics"):   # шаг 20: формат как routes/cosmetics._state
            return self._cosmetics(path, body, preview_state, own, cos)
        if path in {"profile", "register"}:
            updated = {**own, "nickname": body.get("nickname", own["nickname"]),
                       "avatar": body.get("avatar", own["avatar"])}
            updated["look"] = {**own["look"], "avatar": updated["avatar"]}
            if path == "profile":
                with SCENARIO_STATE_LOCK:
                    preview_state["nickname"], preview_state["avatar"] = updated["nickname"], updated["avatar"]
            if path == "register":
                updated.update({"laurels": 500, "xp": 0, "level": 1, "free_spins": 10,
                                "plates_count": 0, "score": 0, "total_spins": 0})
            return self._json({"needs_registration": False, "profile": updated})
        if path == "trades/summary":
            return self._json({"incoming_pending": 3 if not empty else 0, "unread": 2 if not empty else 0,
                               "notify_trades": True, "notify_dm": True})
        if path == "bonus/daily":   # формат как routes/bonus.daily_status
            with SCENARIO_STATE_LOCK:
                return self._json(preview_daily(preview_state))
        if path == "tasks":   # формат как routes/tasks.build_tasks_view
            with SCENARIO_STATE_LOCK:
                return self._json(preview_tasks(preview_state, empty))
        if path == "snowflake/status": return self._json({"available": not empty, "caught": False, "next_in": 0})
        if path == "info/odds": return self._json({"rarities": rarity_data(), "rules_note": "Демонстрационные данные.", "countries": []})
        if path == "spin/regions":
            return self._json({"countries": {code: region_rules.selectable_regions(code) for code in rr.COUNTRIES}})
        if path == "spin/status":
            with SCENARIO_STATE_LOCK:
                pending = _preview_pending_view(preview_state["pending"])
                free_spins = preview_state["free_spins"]
                laurels = preview_state["laurels"]
            return self._json({"free_spins": free_spins, "free_spins_max": 10, "next_free_in": 820,
                               "regen_seconds": 3600, "laurels": laurels, "pending": pending})
        if path == "antiskip" and method == "GET":
            with SCENARIO_STATE_LOCK:
                items = list(preview_state["antiskip"])
            return self._json({"items": items, "max": 3, "lock_seconds": 5,
                               "selectable_rarities": ["rare", "epic"],
                               "auto_protected_rarities": ["legendary", "mythic"]})
        if path == "antiskip/preview":
            try:
                parsed = _preview_parse_plate(body.get("country"), body.get("text"))
            except ValueError as exc:
                return self._json({"valid": False, "display": None, "key": None,
                                   "rarity": None, "error": str(exc)})
            return self._json({"valid": True, "display": parsed["display"],
                               "key": parsed["key"], "rarity": parsed["rarity"]})
        if path == "antiskip":
            kind = body.get("kind")
            if kind == "rarity":
                rarity = body.get("rarity")
                if rarity not in {"rare", "epic"}:
                    return self._json({"error": "Можно выбрать только rare или epic.", "code": "invalid_rarity"}, 400)
                entry = {"id": uuid.uuid4().hex, "kind": "rarity", "rarity": rarity}
                duplicate = lambda item: item.get("kind") == "rarity" and item.get("rarity") == rarity
            elif kind == "plate":
                try:
                    parsed = _preview_parse_plate(body.get("country"), body.get("text"))
                except ValueError as exc:
                    return self._json({"error": str(exc), "code": "invalid_plate"}, 400)
                entry = {"id": uuid.uuid4().hex, "kind": "plate", "country": parsed["country"],
                         "key": parsed["key"], "display": parsed["display"], "rarity": parsed["rarity"]}
                duplicate = lambda item: item.get("kind") == "plate" and item.get("country") == entry["country"] and item.get("key") == entry["key"]
            else:
                return self._json({"error": "kind должен быть rarity или plate.", "code": "invalid_kind"}, 400)
            with SCENARIO_STATE_LOCK:
                items = preview_state["antiskip"]
                if any(duplicate(item) for item in items):
                    return self._json({"error": "Такая защита уже добавлена.", "code": "duplicate_antiskip"}, 409)
                if len(items) >= 3:
                    return self._json({"error": "Достигнут лимит антискипа.", "code": "antiskip_full"}, 409)
                items.append(entry)
                result = list(items)
            return self._json({"items": result, "max": 3})
        if path == "antiskip/remove":
            item_id = body.get("id")
            with SCENARIO_STATE_LOCK:
                items = preview_state["antiskip"]
                before = len(items)
                preview_state["antiskip"] = [item for item in items if item.get("id") != item_id]
                result = list(preview_state["antiskip"])
            if len(result) == before:
                return self._json({"error": "Запись антискипа не найдена.", "code": "antiskip_not_found"}, 404)
            return self._json({"items": result, "max": 3})
        if path == "spin":
            if body.get("manual_claim") is not True:
                # Как в боевом API с шага 13Б: старая прокрутка без manual_claim закрыта
                return self._json({"error": "Обновите приложение: этот способ прокрутки больше "
                                            "не поддерживается. Ничего не списано.",
                                   "code": "client_outdated"}, 410)
            manual_claim = True
            try:
                raw_count = int(body.get("count", 1))
            except (TypeError, ValueError):
                return self._json({"error": "Ручной режим поддерживает только одну прокрутку.",
                                   "code": "manual_count_must_be_one"}, 400)
            country = body.get("country", "RU")
            region_choice = None
            if country in rr.COUNTRIES:
                try:
                    region_choice = region_rules.resolve_region_choice(country, body.get("region"))
                except ValueError as exc:
                    return self._json({"error": str(exc), "code": "invalid_region"}, 400)
            if manual_claim:
                if raw_count != 1:
                    return self._json({"error": "Ручной режим поддерживает только одну прокрутку.",
                                       "code": "manual_count_must_be_one"}, 400)
                if country not in {"RU", "UA", "BY", "KZ", "GE"}:
                    return self._json({"error": "Неизвестная страна.", "code": "invalid_country"}, 400)
                now = datetime.now(timezone.utc)
                with SCENARIO_STATE_LOCK:
                    old_pending = preview_state["pending"]
                    if old_pending and old_pending.get("lock_until"):
                        retry_after = max(0, math.ceil((old_pending["lock_until"] - now).total_seconds()))
                        if retry_after:
                            return self._json({"error": "Подождите перед следующей прокруткой.",
                                               "code": "spin_locked", "retry_after": retry_after}, 429)
                    if old_pending and old_pending.get("protected") and body.get("confirm_skip") is not True:
                        return self._json({"error": "Подтвердите удаление защищённого номера.",
                                           "code": "skip_confirm_required"}, 409)
                    if preview_state["free_spins"] + preview_state["laurels"] < 1:
                        return self._json({"error": "Нет бесплатных попыток и лавров. Ничего не списано."}, 400)
                    use_free = 1 if preview_state["free_spins"] else 0
                    use_laurels = 1 - use_free
                    rarity = self._cookie_spin_force() or RARITIES[preview_state["total_spins"] % len(RARITIES)]
                    plate = _preview_plate(country, preview_state["total_spins"], rarity, region_choice)
                    region_applied = region_choice is not None and plate["region"] == region_choice
                    matched = _preview_protection(plate, preview_state["antiskip"])
                    pending_id = uuid.uuid4().hex
                    preview_state["pending"] = {
                        "id": pending_id, "plate": plate,
                        "spun_at": now,
                        "protected": matched is not None, "matched": matched,
                        "lock_until": now + timedelta(seconds=5) if matched else None,
                    }
                    preview_state["free_spins"] -= use_free
                    preview_state["laurels"] -= use_laurels
                    preview_state["xp"] += 1
                    preview_state["total_spins"] += 1
                    pending_view = _preview_pending_view(preview_state["pending"])
                    own.update({"free_spins": preview_state["free_spins"], "laurels": preview_state["laurels"],
                                "xp": preview_state["xp"], "total_spins": preview_state["total_spins"]})
                return self._json({"pending": pending_view, "region_applied": region_applied, "spent": {"free": use_free, "laurels": use_laurels},
                                   "free_spins": own["free_spins"], "next_free_in": 820,
                                   "laurels": own["laurels"], "xp": own["xp"], "level": own["level"],
                                   "xp_into_level": own["xp_into_level"], "xp_for_next": own["xp_for_next"]})
        if path == "spin/claim":
            with SCENARIO_STATE_LOCK:
                pending = preview_state["pending"]
                if not pending:
                    return self._json({"error": "Нет выпавшего номера для сохранения.", "code": "no_pending"}, 409)
                plate = {**pending["plate"], "created_at": pending["spun_at"].isoformat(), "listed": False}
                preview_state["owned_plates"].append(plate)
                preview_state["pending"] = None
                preview_state["plates_count"] += 1
                preview_state["score"] += max(0, pending["plate"].get("rarity_rank", 0) * 10)
                result = {"plate": public_plate(plate), "score": preview_state["score"],
                          "plates_count": preview_state["plates_count"]}
            return self._json({"ok": True, **result})
        if path == "inventory":
            with SCENARIO_STATE_LOCK:
                owned_plates = list(preview_state["owned_plates"])
            owned_displays = {plate["display"] for plate in owned_plates}
            with SCENARIO_STATE_LOCK:
                all_items = inventory_rows(
                    [plate for plate in plates(normal) if plate["display"] not in owned_displays] + owned_plates,
                    preview_state)
            items = list(all_items)
            for field in ("country", "rarity"):
                if q.get(field): items = [item for item in items if item.get(field) == q[field]]
            if q.get("q"): items = [item for item in items if q["q"].lower() in item["display"].lower()]
            if q.get("listed") == "true": items = [item for item in items if item["listed"]]
            counts = {rarity: sum(item["rarity"] == rarity for item in all_items) for rarity in RARITIES}
            counts["total"] = len(all_items)
            return self._json({**page(items, query, 24), "counts": counts})
        if path == "garage/plate-candidates":
            with SCENARIO_STATE_LOCK:
                installed = {entry["plate"]["id"] for entry in preview_state["garage"].values()
                             if entry.get("plate")}
            items = [{**public_plate(plate), "created_at": plate["created_at"]}
                     for plate in plates(normal) if plate["id"] not in installed]
            if q.get("q"):
                items = [item for item in items if q["q"].casefold() in item["display"].casefold()]
            return self._json(page(items, query, 24, 60))
        if path == "market/listings":
            items = listing_rows(normal)
            with SCENARIO_STATE_LOCK:
                purchased = set(preview_state["purchased_listing_ids"])
            items = [item for item in items if item["id"] not in purchased]
            for field in ("country", "rarity"):
                if q.get(field): items = [item for item in items if item.get(field) == q[field]]
            if q.get("q"): items = [item for item in items if q["q"].lower() in item["display"].lower()]
            return self._json({**page(items, query), "laurels": own["laurels"]})
        if path == "market/my":
            items = listing_rows(0 if empty else 4, mine=True)
            if scenario == "long" and not empty: items = listing_rows(180, mine=True)
            with SCENARIO_STATE_LOCK:
                purchases = list(preview_state["market_purchases"])
            for item in items:
                item["fee"] = max(1, item["price"] * 5 // 100)
                item["payout"] = item["price"] - item["fee"]
            return self._json({"listings": items, "active_count": len(items), "limit": 20,
                               "sales": [], "purchases": purchases,
                               "rules": {"fee_percent": 5, "min_fee": 1, "min_price": 1, "max_price": 100000},
                               "laurels": own["laurels"]})
        if path == "market/history": return self._json(page([] if empty else listing_rows(normal), query))
        if path == "market/favorites": return self._json({"items": [] if empty else listing_rows(180 if scenario == "long" else 8), "total_favorites": 0 if empty else (180 if scenario == "long" else 8)})
        if path == "market/buy":
            listing_id = body.get("listing_id")
            if not isinstance(listing_id, str) or not listing_id:
                return self._json({"error": "Некорректный ID объявления."}, 400)
            listing = next((item for item in listing_rows(normal) if item["id"] == listing_id), None)
            if listing is None:
                return self._json({"error": "Объявление больше недоступно."}, 409)
            if listing["seller_id"] == PLAYER_ID:
                return self._json({"error": "Нельзя купить своё объявление."}, 400)
            price = listing["price"]
            with SCENARIO_STATE_LOCK:
                if listing_id in preview_state["purchased_listing_ids"]:
                    return self._json({"error": "Объявление больше недоступно."}, 409)
                balance = preview_state["laurels"]
                if balance < price:
                    return self._json({"error": f"Не хватает лавров: нужно {price}, у вас {balance}. Ничего не списано."}, 400)
                plate = {"id": f"{listing['country']}:{listing['key']}", "display": listing["display"],
                         "country": listing["country"], "key": listing["key"], "rarity": listing["rarity"],
                         "region": listing.get("region"), "created_at": listing["created_at"], "listed": False}
                preview_state["laurels"] -= price
                preview_state["owned_plates"].append(plate)
                preview_state["purchased_listing_ids"].add(listing_id)
                sold_at = datetime.now(timezone.utc).isoformat()
                preview_state["market_purchases"].insert(0, {
                    "display": plate["display"], "country": plate["country"], "rarity": plate["rarity"],
                    "price": price, "seller_nickname": listing["seller_nickname"], "sold_at": sold_at,
                })
                own["laurels"] = preview_state["laurels"]
            return self._json({"ok": True, "plate": public_plate(plate), "price": price,
                               "laurels": own["laurels"]})
        if path == "market/cancel": return self._json({"ok": True, "listing_id": body.get("listing_id"), "plate": plates(1)[0]})
        if path == "market/favorite": return self._json({"is_favorite": True})
        if path == "market/list": return self._json({"ok": True, "listing": listing_rows(1)[0], "price": body.get("price", 500), "fee": 25, "payout": 475})
        if path == "plates/lookup": return self._json(with_note({"exists": True, "owner_id": PLAYER_ID + 2, "owner_nickname": "GoldDriver", "owner_level": 15, **plates(366)[365]}))   # А365ВС 77: ручное описание

        if path == "top/me":
            with SCENARIO_STATE_LOCK:
                mine = profile_car_out(preview_state)
            return self._json({"kind": q.get("kind", "score"), "place": 1 if not empty else None, "value": 40000 if not empty else 0,
                               "in_top": not empty, "top_limit": 200, "score": own["score"], "plates_count": own["plates_count"],
                               "total_players": 500, **mine})
        if path == "top":
            items = players(180 if scenario == "long" else 0 if empty else 30)
            if items:   # первая строка — я: та же машина, что в профиле
                with SCENARIO_STATE_LOCK:
                    items[0].update(profile_car_out(preview_state))
            return self._json({"kind": q.get("kind", "score"), "coming_soon": False, "items": items})
        if path == "profile/car":
            raw = body.get("car_id")
            with SCENARIO_STATE_LOCK:
                if raw is None:
                    preview_state["profile_car_id"] = None
                    return self._json(profile_car_out(preview_state))
                entry = preview_state["garage"].get(raw) if isinstance(raw, int) and not isinstance(raw, bool) else None
                if entry is None:
                    return self._json({"error": "Этой машины нет в вашем гараже."}, 404)
                car = next(c for c in CATALOG if c["car_id"] == raw)
                view = body.get("view")
                labels = {"front": "Спереди", "rear": "Сзади", "angle": "Под углом"}
                if view is not None:
                    if view not in labels:
                        return self._json({"error": "Неизвестный вид машины. Доступны: спереди, сзади, под углом."}, 400)
                    if view != "front" and view not in (car.get("views") or {}):
                        return self._json({"error": f"У этой машины нет вида «{labels[view]}»."}, 400)
                elif preview_state["profile_car_id"] != raw:
                    view = "front"
                else:
                    view = preview_state["profile_car_view"]
                preview_state["profile_car_id"], preview_state["profile_car_view"] = raw, view
                return self._json(profile_car_out(preview_state))
        if path == "top/search": return self._json({"items": [] if empty else players(6)})
        if top_player_id is not None:   # шаг 16: карточка по id + флаги блокировки
            found = next((p for p in players(200) if p["id"] == top_player_id), None)
            if found is None:
                return self._json({"error": "Игрок не найден."}, 404)
            liked = preview_state["likes"].get(("player", str(top_player_id)), False)
            i = found["place"] - 1
            if found["is_me"]:   # шаг 17Б: свой профиль — данные из состояния стенда (машина профиля, гараж)
                with SCENARIO_STATE_LOCK:
                    found = {**found, **profile_car_out(preview_state), "nickname": own["nickname"], "avatar": own["avatar"],
                             "look": own["look"],
                             "level": own["level"], "score": own["score"], "value": own["score"],
                             "plates_count": own["plates_count"], "place": None if empty else found["place"]}
                    garage_n = len(preview_state["garage"])
                return self._json({**found, "blocked_by_them": False, "blocked_by_me": False,
                                   "likes": 0 if empty else 12, "liked_by_me": False, "cars_count": garage_n})
            return self._json({**found, "blocked_by_them": top_player_id == PLAYER_ID + 3,
                               "blocked_by_me": top_player_id == PLAYER_ID + 4,
                               # шаг 17: лайки профиля и число машин
                               "likes": (12 if found["is_me"] else (top_player_id * 7) % 40) + (1 if liked else 0),
                               "liked_by_me": bool(liked), "cars_count": len(other_cars(found, {}))})
        if profile_plates_id is not None:   # шаг 17: номера игрока (фильтры, сортировка, закреплённые первыми)
            found = next((p for p in players(200) if p["id"] == profile_plates_id), None)
            if found is None:
                return self._json({"error": "Игрок не найден."}, 404)
            n = 0 if empty else (180 if scenario == "long" else found["plates_count"])
            if found["is_me"]:   # шаг 17Б: свои номера — те же, что на складе (закрепление общее)
                with SCENARIO_STATE_LOCK:
                    owned_plates = list(preview_state["owned_plates"])
                    owned_displays = {plate["display"] for plate in owned_plates}
                    inv = inventory_rows([x for x in plates(normal) if x["display"] not in owned_displays] + owned_plates,
                                         preview_state)
                    pin_order = dict(preview_state["pinned"])
                rows = [{**public_plate(x), **({"note": x["note"]} if "note" in x else {}),
                         "region_name": x["region_name"], "pinned": x["pinned"],
                         "_pin_order": pin_order.get(x["id"], 0), "_i": i,
                         "state": "market" if x["listed"] else "car" if x["installed"] else "free",
                         "likes": (i * 13) % 17 if i % 4 else 0, "liked_by_me": False,
                         "rarity_rank": RARITIES.index(x["rarity"]) if x["rarity"] in RARITIES else 0}
                        for i, x in enumerate(inv)]
            else:
                rows = player_plate_rows(profile_plates_id, n, preview_state["likes"])
            counts = {r: sum(1 for x in rows if x["rarity"] == r) for r in RARITIES}
            counts["total"] = len(rows)
            if q.get("rarity"): rows = [x for x in rows if x["rarity"] == q["rarity"]]
            if q.get("country"): rows = [x for x in rows if x["country"] == q["country"]]
            if q.get("q"): rows = [x for x in rows if q["q"].lower().replace(" ", "") in x["display"].lower().replace(" ", "")]
            if q.get("sort") == "likes":
                rows.sort(key=lambda x: (-x["_pin_order"], -x["likes"], -x["rarity_rank"], x["_i"]))
            else:
                rows.sort(key=lambda x: (-x["_pin_order"], -x["rarity_rank"], x["_i"]))
            for x in rows:
                if found["is_me"]: x["liked_by_me"] = False
            out = page([{k: v for k, v in x.items() if not k.startswith("_") and k != "rarity_rank"} for x in rows], query, 30, 50)
            return self._json({**out, "counts": counts, "is_me": found["is_me"]})
        if player_cars_id is not None:   # шаг 18В: машины игрока
            found = next((p for p in players(200) if p["id"] == player_cars_id), None)
            if found is None:
                return self._json({"error": "Игрок не найден."}, 404)
            if found["is_me"]:
                with SCENARIO_STATE_LOCK:
                    pcid = preview_state["profile_car_id"]
                    items = []
                    for entry in garage_order(preview_state["garage"].values()):
                        car = next((c for c in CATALOG if c["car_id"] == entry["car_id"]), None)
                        if car is None:
                            continue
                        g = garage_item(car, entry)
                        items.append({"uid": g["uid"], "car_id": car["car_id"], "title": car["title"], "tier": car["tier"],
                                      "car": car_public(car), "plate": g["plate"], "pinned": g["pinned"], "likes": g["likes"],
                                      "liked_by_me": False, "in_profile": car["car_id"] == pcid,
                                      "profile_car_view": profile_view(car, preview_state["profile_car_view"]) if car["car_id"] == pcid else None,
                                      "on_market": g["on_market"], "market_price": g["market_price"],
                                      "market_listing_id": g["market_listing_id"]})
            else:
                items = [] if empty else other_cars(found, preview_state["likes"])
            return self._json({"items": items, "total": len(items), "is_me": found["is_me"], "pin_limit": GARAGE_PIN_LIMIT})
        if owners_car_uid is not None:   # шаг 18В: история владения машиной
            n = un_b32(owners_car_uid)
            if n is None:
                return self._json({"error": "Некорректный идентификатор машины."}, 400)
            with SCENARIO_STATE_LOCK:
                current, periods, unknown = car_owner_periods(n, own, preview_state)
                entry = preview_state["garage"].get(n) if n < 10 ** 6 else None
            car_id = n if n < 10 ** 6 else CATALOG[(n // 10 + n % 10) % len(CATALOG)]["car_id"]
            car = next((c for c in CATALOG if c["car_id"] == car_id), CATALOG[0])
            try:
                offset, limit = int(q.get("cursor") or 0), int(q.get("limit") or 20)
            except ValueError:
                return self._json({"error": "Некорректный курсор."}, 400)
            more = offset + limit < len(periods)
            return self._json({
                "car": {"uid": owners_car_uid, "car_id": car["car_id"], "title": car["title"], "tier": car["tier"]},
                "current": current, "owners_count": len({x["owner"]["id"] for x in periods}), "periods_count": len(periods),
                "items": periods[offset:offset + limit], "earlier_unknown": unknown and not more,
                "next_cursor": str(offset + limit) if more else None})
        if path == "garage/pin":   # шаг 18А: закрепить свою машину
            uid, want = body.get("uid"), bool(body.get("pinned", True))
            with SCENARIO_STATE_LOCK:
                entry = next((e for e in preview_state["garage"].values() if e.get("uid") == uid), None)
                if entry is None:
                    return self._json({"error": "Этой машины нет в гараже."}, 404)
                pinned = [e for e in preview_state["garage"].values() if e.get("pinned_at") is not None]
                if want and entry.get("pinned_at") is None:
                    if len(pinned) >= GARAGE_PIN_LIMIT:
                        return self._json({"error": f"Можно закрепить не больше {GARAGE_PIN_LIMIT} машин. "
                                                    "Открепите одну из закреплённых."}, 409)
                    entry["pinned_at"] = max((e["pinned_at"] for e in pinned), default=0) + 1
                elif not want:
                    entry["pinned_at"] = None
                count = sum(1 for e in preview_state["garage"].values() if e.get("pinned_at") is not None)
            return self._json({"ok": True, "uid": uid, "pinned": want, "pinned_count": count, "pin_limit": GARAGE_PIN_LIMIT})
        if path == "likes":   # шаг 17: лайк игроку или номеру
            kind, target, want = body.get("kind"), str(body.get("target")), bool(body.get("liked", True))
            if kind not in ("player", "plate", "car"):
                return self._json({"error": "Неизвестный тип лайка."}, 400)
            if kind == "car":   # шаг 18В: target — uid; свои машины — car_id, чужие — id игрока * 10 + k
                n = un_b32(target)
                if n is None:
                    return self._json({"error": "Некорректный идентификатор машины."}, 400)
                owner = PLAYER_ID if n < 10 ** 6 else n // 10
                if want and owner == PLAYER_ID:
                    return self._json({"error": "Свои машины лайкать нельзя."}, 400)
                if want and owner == PLAYER_ID + 3:
                    return self._json({"error": "Лайк недоступен: этот игрок вас заблокировал"}, 403)
                if want and owner == PLAYER_ID + 4:
                    return self._json({"error": "Лайк недоступен: вы заблокировали этого игрока"}, 403)
                with SCENARIO_STATE_LOCK:
                    if want: preview_state["likes"][(kind, target)] = True
                    else: preview_state["likes"].pop((kind, target), None)
                return self._json({"kind": kind, "target": target, "liked": want,
                                   "likes": (owner + n % 10 * 11) % 23 + (1 if want else 0)})
            owner = int(target) if kind == "player" else None
            if kind == "plate":
                try:
                    owner = PLAYER_ID if target.rsplit("-", 1)[-1] == str(PLAYER_ID % 1000) else \
                        next(p["id"] for p in players(200) if target.endswith(f"-{p['id'] % 1000}"))
                except StopIteration:
                    return self._json({"error": "Номер не найден."}, 404)
            if want and owner == PLAYER_ID:
                return self._json({"error": "Свои номера лайкать нельзя." if kind == "plate" else "Свой профиль лайкать нельзя."}, 400)
            if want and owner == PLAYER_ID + 3:
                return self._json({"error": "Лайк недоступен: этот игрок вас заблокировал"}, 403)
            if want and owner == PLAYER_ID + 4:
                return self._json({"error": "Лайк недоступен: вы заблокировали этого игрока"}, 403)
            with SCENARIO_STATE_LOCK:
                if want: preview_state["likes"][(kind, target)] = True
                else: preview_state["likes"].pop((kind, target), None)
            if kind == "player":
                base = (int(target) * 7) % 40
            else:
                idx = int(target.split(":", 1)[1].split("-")[1]) if "-" in target else 0
                base = (idx * 13) % 17 if idx % 4 else 0
            return self._json({"kind": kind, "target": target, "liked": want, "likes": base + (1 if want else 0)})
        if owners_plate_id is not None:   # шаг 16: история номера — периоды владения
            try:
                idx = int(owners_plate_id.split(":", 1)[1].split("-")[1])   # «страна:цифры-i[-игрок]»
            except ValueError:
                idx = 0
            me = person(PLAYER_ID, own)
            periods, unknown = plate_owner_periods(idx, me)
            try:
                offset, limit = int(q.get("cursor") or 0), int(q.get("limit") or 20)
            except ValueError:
                return self._json({"error": "Некорректный курсор."}, 400)
            more = offset + limit < len(periods)
            country, _, key = owners_plate_id.partition(":")
            note = plate_notes.note_for(country, _sample_display(country, idx)[0]) if country in rr.COUNTRIES else None
            return self._json({
                "plate": {"id": owners_plate_id, "country": country, "display": key, "rarity": "rare", "region": None,
                          "region_name": None, **({"note": note} if note else {})},
                "current": {"state": "market" if idx % 11 == 5 else "stash", "owner": me},
                "owners_count": len({p["owner"]["id"] for p in periods}), "periods_count": len(periods),
                "items": periods[offset:offset + limit], "earlier_unknown": unknown and not more,
                "next_cursor": str(offset + limit) if more else None})
        if path == "inventory/pin":
            pid = body.get("id")
            with SCENARIO_STATE_LOCK:
                pinned = preview_state["pinned"]
                if body.get("pinned", True):
                    if pid not in pinned and len(pinned) >= 10:
                        return self._json({"error": "Можно закрепить не больше 10 номеров. Открепите какой-нибудь из закреплённых."}, 409)
                    pinned.setdefault(pid, max(pinned.values(), default=0) + 1)
                else:
                    pinned.pop(pid, None)
                count = len(pinned)
            return self._json({"ok": True, "id": pid, "pinned": bool(body.get("pinned", True)),
                               "pinned_count": count, "pin_limit": 10})
        if path == "inventory/delete":
            pid = body.get("id")
            with SCENARIO_STATE_LOCK:
                preview_state["deleted_plates"].add(pid)
                preview_state["pinned"].pop(pid, None)
                preview_state["plates_count"] = max(0, preview_state["plates_count"] - 1)
                score, count = preview_state["score"], preview_state["plates_count"]
            return self._json({"ok": True, "id": pid, "uninstalled_car_id": None, "score": score,
                               "plates_count": count})
        if path == "top/plates": return self._json(page([] if empty else plates(180 if scenario == "long" else 50), query, 50))
        if path == "cars":
            with SCENARIO_STATE_LOCK:
                owned_ids = set(preview_state["garage"])
                laurels = preview_state["laurels"]
            items = [car_public(car, car["car_id"] in owned_ids) for car in CATALOG]
            if empty: items = []
            if q.get("q"):
                items = [car for car in items if q["q"].strip()[:32].casefold() in " ".join(
                    str(car.get(field) or "") for field in ("title", "subtitle", "full_name", "slug")).casefold()]
            if q.get("tier"):
                try:
                    tier = int(q["tier"])
                except ValueError:
                    return self._json({"error": "Некорректный уровень машины."}, 400)
                if tier not in CAR_TIER_PRICES:
                    return self._json({"error": "Неизвестный уровень машины. Доступно: 1-5."}, 400)
                items = [car for car in items if car["tier"] == tier]
            if q.get("owned") == "true": items = [car for car in items if car["owned"]]
            sort = q.get("sort", "price")
            if sort not in {"price", "power", "name"}:
                return self._json({"error": "Неизвестная сортировка. Доступно: price, power, name."}, 400)
            if sort == "power": items.sort(key=lambda car: (-car["specs"]["power_hp"], car["title"].casefold(), car["car_id"]))
            elif sort == "name": items.sort(key=lambda car: (car["title"].casefold(), car["car_id"]))
            else: items.sort(key=lambda car: (car["price"], car["title"].casefold(), car["car_id"]))
            if "per_page" in q:
                try:
                    per_page = min(30, max(1, int(q["per_page"])))
                except ValueError:
                    return self._json({"error": "Некорректное количество машин на странице."}, 400)
                query = {**query, "per_page": [str(per_page)]}
            if "page" in q:
                try:
                    page_num = max(1, int(q["page"]))
                except ValueError:
                    return self._json({"error": "Некорректный номер страницы."}, 400)
                query = {**query, "page": [str(page_num)]}
            return self._json({**page(items, query, 12, 30), "laurels": laurels})

        # Exact purchase/sale routes must be dispatched before /cars/{car_id}.
        if path in {"cars/buy", "cars/sell"}:
            raw_car_id = body.get("car_id")
            try:
                car_id = int(raw_car_id)
                if isinstance(raw_car_id, bool) or isinstance(raw_car_id, float) and raw_car_id != car_id:
                    raise ValueError
            except (TypeError, ValueError):
                return self._json({"error": "car_id должен быть целым числом."}, 400)
            car = next((item for item in CATALOG if item["car_id"] == car_id), None)
            if car is None:
                return self._json({"error": "Машина не найдена."}, 404)

            with SCENARIO_STATE_LOCK:
                entry = preview_state["garage"].get(car_id)
                if path == "cars/buy":
                    if entry is not None:
                        return self._json({"error": "Эта машина уже в гараже"}, 409)
                    price = CAR_TIER_PRICES[car["tier"]]
                    if preview_state["laurels"] < price:
                        message = (f"Не хватает лавров: нужно {price}, у вас {preview_state['laurels']}. "
                                   "Ничего не списано.")
                        return self._json({"error": message}, 400)
                    preview_state["laurels"] -= price
                    if not preview_state["garage"] and preview_state["profile_car_id"] is None:
                        preview_state["profile_car_id"], preview_state["profile_car_view"] = car_id, "front"
                    preview_state["garage"][car_id] = {
                        "car_id": car_id,
                        "price_paid": price,
                        "plate": None,
                        "bought_at": datetime.now(timezone.utc).isoformat(),
                        "uid": b32(car_id), "pinned_at": None, "likes": 0, "market_price": None,
                    }
                    return self._json({"ok": True, "car": car_public(car, owned=True),
                                       "price": price, "laurels": preview_state["laurels"]})

                if entry is None:
                    return self._json({"error": "Этой машины нет в гараже."}, 404)
                if entry.get("market_price") is not None:   # шаг 18Б: выставленную машину магазину не продать
                    return self._json({"error": "Машина выставлена на рынок. Сначала снимите её с продажи."}, 409)
                payout = math.floor(entry["price_paid"] * 0.5 + 1e-9)
                preview_state["laurels"] += payout
                preview_state["garage"].pop(car_id)
                if preview_state["profile_car_id"] == car_id:
                    preview_state["profile_car_id"] = None
                return self._json({"ok": True, "car_id": car_id, "payout": payout,
                                   "laurels": preview_state["laurels"],
                                   "released_plate": entry.get("plate")})

        if path == "garage/plate":
            raw_car_id = body.get("car_id")
            try:
                car_id = int(raw_car_id)
                if isinstance(raw_car_id, bool) or isinstance(raw_car_id, float) and raw_car_id != car_id:
                    raise ValueError
            except (TypeError, ValueError):
                return self._json({"error": "car_id должен быть целым числом."}, 400)
            plate_id = body.get("plate_id")
            car = next((item for item in CATALOG if item["car_id"] == car_id), None)
            with SCENARIO_STATE_LOCK:
                entry = preview_state["garage"].get(car_id)
                if entry is None or car is None:
                    return self._json({"error": "Этой машины нет в гараже."}, 404)
                plate = next((item for item in plates(normal) if item["id"] == plate_id), None)
                if plate is None:
                    return self._json({"error": "У вас нет такого номера."}, 404)
                installed_on = next((other_id for other_id, other in preview_state["garage"].items()
                                     if other.get("plate") and other["plate"].get("id") == plate_id), None)
                if installed_on == car_id:
                    return self._json({"error": "Этот номер уже стоит на этой машине."}, 409)
                if installed_on is not None:
                    return self._json({"error": "Этот номер уже стоит на другой машине. Сначала снимите его там."}, 409)
                entry["plate"] = public_plate(plate)
                return self._json({"ok": True, "item": garage_item(car, entry)})

        if path == "garage/plate/remove":
            raw_car_id = body.get("car_id")
            try:
                car_id = int(raw_car_id)
                if isinstance(raw_car_id, bool) or isinstance(raw_car_id, float) and raw_car_id != car_id:
                    raise ValueError
            except (TypeError, ValueError):
                return self._json({"error": "car_id должен быть целым числом."}, 400)
            car = next((item for item in CATALOG if item["car_id"] == car_id), None)
            with SCENARIO_STATE_LOCK:
                entry = preview_state["garage"].get(car_id)
                if entry is None or car is None:
                    return self._json({"error": "Этой машины нет в гараже."}, 404)
                if entry.get("plate") is None:
                    return self._json({"error": "На этой машине нет номера."}, 400)
                entry["plate"] = None
                return self._json({"ok": True, "item": garage_item(car, entry)})

        if car_detail_id is not None:
            car_id = car_detail_id
            car = next((car for car in CATALOG if car["car_id"] == car_id), None)
            if car is None:
                return self._json({"error": "Машина не найдена."}, 404)
            with SCENARIO_STATE_LOCK:
                owned = car_id in preview_state["garage"]
                laurels = preview_state["laurels"]
            return self._json({"car": car_public(car, owned), "laurels": laurels})
        if path == "garage":
            with SCENARIO_STATE_LOCK:
                entries = garage_order(preview_state["garage"].values())
                items = []
                for entry in entries:
                    car = next((item for item in CATALOG if item["car_id"] == entry["car_id"]), None)
                    if car is not None:
                        items.append(garage_item(car, entry))
                cars_count = len(preview_state["garage"])
                collection_value = sum(item["car"]["price"] for item in items)
                laurels = preview_state["laurels"]
                pcid = preview_state["profile_car_id"] if preview_state["profile_car_id"] in preview_state["garage"] else None
                pview = preview_state["profile_car_view"] if pcid is not None else None
            return self._json({"items": items, "cars_count": cars_count,
                               "collection_value": collection_value, "laurels": laurels,
                               "profile_car_id": pcid, "profile_car_view": pview})
        if path == "workshop/recipes":
            recipes = [
                {"id": "common_to_rare", "from": "common", "from_name": "Обычный", "to": "rare", "to_name": "Редкий", "reward_type": "plate", "vip_days": None, "need": 20, "chance": 0.65},
                {"id": "rare_to_epic", "from": "rare", "from_name": "Редкий", "to": "epic", "to_name": "Эпический", "reward_type": "plate", "vip_days": None, "need": 20, "chance": 0.65},
                {"id": "mythic_vip", "from": "mythic", "from_name": "Мифический", "to": None, "to_name": None, "reward_type": "vip", "vip_days": 7, "need": 20, "chance": 0.65},
            ]
            countries = [{"code": code, "name": name, "regions": ["77", "99"] if code == "RU" else []}
                         for code, name in zip(COUNTRIES, ["Россия", "Казахстан", "Беларусь", "Украина", "Грузия"])]
            available = {rarity: (0 if empty else (24 if rarity == "common" else 21 if rarity == "rare" else 4)) for rarity in RARITIES}
            return self._json({"recipes": recipes, "available": available, "countries": countries,
                               "success_chance": 0.65, "xp_per_craft": 25, "vip_until": None})
        if path == "workshop/craft":
            result_plate = plates(1)[0]
            reward = {"type": "plate", "plate": result_plate, "downgraded": False}
            return self._json({"success": True, "recipe": body.get("recipe", "common_to_rare"),
                               "reward": reward, "burned": [item["display"] for item in plates(20)],
                               "burned_count": 20, "gained_xp": 25, "xp": own["xp"] + 25,
                               "level": own["level"], "xp_into_level": 60, "xp_for_next": 500})
        if path == "upgrader/config":
            points = dict(zip(RARITIES, [1, 3, 8, 20, 50]))
            targets = [{"id": rarity, "name": RARITY_NAMES[rarity], "points": points[rarity],
                        "allowed_rarities": RARITIES[:index]} for index, rarity in enumerate(RARITIES[1:], 1)]
            countries = [{"code": code, "name": name, "regions": ["77", "99"] if code == "RU" else []}
                         for code, name in zip(COUNTRIES, ["Россия", "Казахстан", "Беларусь", "Украина", "Грузия"])]
            return self._json({"points": points, "targets": targets,
                               "formula": {"chance": "clamp(points / (target * divisor), min, max)", "divisor": 3, "min": 0.01, "max": 0.75},
                               "min_plates": 1, "max_plates": 20, "runs_per_hour": 5, "countries": countries})
        if path == "upgrader/preview":
            target = body.get("target", "rare")
            count = len(body.get("plate_ids", []))
            return self._json({"target": target, "count": count, "points": max(1, count * 3),
                               "target_points": 3, "chance": 0.35, "chance_percent": 35.0,
                               "can_run": count >= 1, "reason": None if count >= 1 else "Нужно минимум 1 номер."})
        if path == "upgrader/run":
            return self._json({"success": True, "target": body.get("target", "rare"), "chance": 0.35,
                               "chance_percent": 35.0, "points": 12,
                               "reward": {"type": "plate", "plate": plates(1)[0], "downgraded": False},
                               "burned": [item["display"] for item in plates(4)], "burned_count": 4})
        if path == "duels/config": return self._json({"daily_limit": 5, "tier_range": 2, "rewards": {"win": 20, "loss": 0}})
        if path == "duels/state":
            with SCENARIO_STATE_LOCK:
                wins = preview_state["duel_wins"]
                losses = preview_state["duel_losses"]
                attacks_left = preview_state["attacks_left"]
                defense_entry = preview_state["garage"].get(1)
            winrate = round(wins / (wins + losses) * 100, 1) if wins + losses else 0
            defense_car = CATALOG[0] if defense_entry else None
            defense_side = ({"car": car_public(defense_car, owned=True),
                             "plate": defense_entry.get("plate"), "bonus": 0.02 if defense_entry.get("plate") else 0.0,
                             "bonus_pct": 2.0 if defense_entry.get("plate") else 0.0}
                            if defense_entry else None)
            return self._json({"wins": wins, "losses": losses, "winrate": winrate,
                               "attacks_left": attacks_left, "daily_limit": 5,
                               "defense": {"car_id": 1 if defense_entry else None,
                                           "is_auto": defense_entry is None, "side": defense_side}})
        if path == "duels/history":
            duel_count = 0 if empty else (180 if scenario == "long" else 8)
            history = [{"id": f"duel-{i}", "role": "attacker" if i % 2 == 0 else "defender",
                        "result": "win" if i % 3 else "lose", "opponent": {"nickname": NAMES[i % len(NAMES)], "avatar": "car", "is_bot": i % 2 == 0,
                                                                             "id": None if i % 2 == 0 else PLAYER_ID + i % len(NAMES) + 1},
                        "my_car": {"car_id": 1, "title": CATALOG[0]["title"]}, "opponent_car": {"car_id": 2, "title": CATALOG[1]["title"]},
                        "my_time": 14.2, "opponent_time": 14.7, "laurels": 20, "xp": 15,
                        "created_at": "2026-12-05T12:00:00+00:00"} for i in range(duel_count)]
            return self._json(page(history, query))
        if path in {"duels/preview", "duels/start"}:
            raw_car_id = body.get("car_id")
            try:
                car_id = int(raw_car_id)
                if isinstance(raw_car_id, bool) or isinstance(raw_car_id, float) and raw_car_id != car_id:
                    raise ValueError
            except (TypeError, ValueError):
                return self._json({"error": "car_id должен быть целым числом."}, 400)
            car = next((item for item in CATALOG if item["car_id"] == car_id), None)
            with SCENARIO_STATE_LOCK:
                mine_entry = preview_state["garage"].get(car_id)
            if car is None or mine_entry is None:
                return self._json({"error": "Этой машины нет в гараже."}, 404)

            mine_plate = mine_entry.get("plate")
            bonus = 0.02 if mine_plate else 0.0
            mine_side = {"car": car_public(car, owned=True), "plate": mine_plate,
                         "bonus": bonus, "bonus_pct": round(bonus * 100, 2)}
            specs = car["specs"]
            power = specs["power_hp"] * (1 + bonus)
            t0_100 = specs.get("t0_100_s") or 12.0
            distance_time = max(11.5, 22.0 - power / 70)
            finish_speed = min(specs.get("vmax_kmh") or 160, 92 + power * 0.18)
            if path == "duels/preview":
                return self._json({"mine": mine_side,
                                    "preview": {"power_hp_eff": round(power, 1), "t0_100": round(t0_100, 3),
                                                "t_dist": round(distance_time, 3),
                                                "speed_dist_kmh": round(finish_speed, 1)},
                                    "distance_m": 402})

            opponent_car = next((item for item in CATALOG if item["car_id"] == 5), CATALOG[0])
            opponent_side = {"car": car_public(opponent_car, owned=True), "plate": None,
                             "bonus": 0.0, "bonus_pct": 0.0}
            with SCENARIO_STATE_LOCK:
                if preview_state["attacks_left"] <= 0:
                    return self._json({"error": "На сегодня атаки закончились."}, 429)
                duel_index = preview_state["duel_starts"]
                preview_state["duel_starts"] += 1
                won = duel_index % 2 == 0
                preview_state["attacks_left"] -= 1
                if won:
                    preview_state["duel_wins"] += 1
                    laurels_reward, xp_reward = 20, 15
                else:
                    preview_state["duel_losses"] += 1
                    laurels_reward, xp_reward = 0, 5
                preview_state["laurels"] += laurels_reward
                preview_state["xp"] += xp_reward
                wins = preview_state["duel_wins"]
                losses = preview_state["duel_losses"]
                attacks_left = preview_state["attacks_left"]
                laurels = preview_state["laurels"]
                xp = preview_state["xp"]

            player_time = round(distance_time, 3)
            opponent_time = round(player_time + (0.32 if won else -0.32), 3)
            player_reaction, opponent_reaction = 0.27, 0.29
            player_result = {"time": player_time, "reaction": player_reaction,
                             "total": round(player_time + player_reaction, 3),
                             "speed_kmh": round(finish_speed, 1), "t0_100": round(t0_100, 3)}
            opponent_result = {"time": opponent_time, "reaction": opponent_reaction,
                               "total": round(opponent_time + opponent_reaction, 3),
                               "speed_kmh": round(min(opponent_car["specs"].get("vmax_kmh") or 160,
                                                       92 + opponent_car["specs"]["power_hp"] * 0.18), 1),
                               "t0_100": round(opponent_car["specs"].get("t0_100_s") or 12.0, 3)}
            sample_count = 11
            attacker_dist = [round(402 * (i / (sample_count - 1)) ** 1.8, 2) for i in range(sample_count)]
            defender_dist = [round(402 * (i / (sample_count - 1)) ** 1.8, 2) for i in range(sample_count)]
            timeline = {"dt": 2.0, "a_dist": attacker_dist,
                        "a_speed": [round(finish_speed * i / 10, 1) for i in range(sample_count)],
                        "b_dist": defender_dist,
                        "b_speed": [round(opponent_result["speed_kmh"] * i / 10, 1) for i in range(sample_count)]}
            return self._json({
                "ok": True, "duel_id": f"preview-duel-{duel_index + 1}",
                "opponent": {"nickname": "RoadStar", "avatar": "car", "level": 9,
                             "is_vip": False, "is_bot": True},
                "attacker": mine_side, "defender": opponent_side,
                "result": {"winner": "attacker" if won else "defender", "won": won,
                           "attacker": player_result, "defender": opponent_result},
                "timeline": timeline, "rewards": {"laurels": laurels_reward, "xp": xp_reward},
                "laurels": laurels, "xp": xp, "level": own["level"],
                "xp_into_level": own["xp_into_level"], "xp_for_next": own["xp_for_next"],
                "duel_wins": wins, "duel_losses": losses, "attacks_left": attacks_left,
            })
        if path == "duels/defense": return self._json({"ok": True, "defense": {"car_id": body.get("car_id", 1), "is_auto": False}})

        if path == "trades/config": return self._json({"max_items_per_side": 5, "max_laurels": 1000, "ttl_hours": 48, "max_active_out": 10, "daily_limit": 20})
        if path in {"trades/incoming", "trades/outgoing"}: return self._json(page(trade_rows(0 if empty else normal, path.split("/")[1]), query))
        if path.startswith("trades/player/") and path.endswith("/plates"):
            return self._json({**page([] if empty else plates(45), query), "player": {"id": PLAYER_ID + 2, "nickname": "GoldDriver", "level": 15}})
        if path == "trades/create": return self._json({"ok": True, "trade": trade_rows(1, "outgoing")[0]})
        if path.endswith("/accept"): return self._json({"ok": True, "status": "accepted", "laurels": own["laurels"]})
        if path.endswith("/decline"): return self._json({"ok": True, "status": "declined"})
        if path.endswith("/cancel"): return self._json({"ok": True, "status": "cancelled"})
        if path == "trades/notify": return self._json({"ok": True, "notify_trades": bool(body.get("enabled", True))})
        if path == "friends":
            fr = [] if empty else [{"id": PLAYER_ID + 2 + i, "nickname": NAMES[(i + 1) % len(NAMES)], "avatar": "car",
                                    "level": 4 + i, "brought_bonus": i % 2 == 0} for i in range(3)]
            return self._json({"items": [], "friends": fr, "total": len(fr), "link": "https://t.me/demo_bot?start=ref_demo",
                               "referral_link": "https://t.me/demo_bot?start=ref_demo", "summary": {}, "paid_count": 1,
                               "max_paid": 10, "earned_laurels": 300,
                               "rewards": {"invited": 100, "signup": 100, "activity": 200, "activity_spins": 20}})
        if path == "bonus/daily/claim":   # формат как routes/bonus.daily_claim
            with SCENARIO_STATE_LOCK:
                state = preview_daily(preview_state)
                if not state["can_claim"]:
                    return self._json({"error": "Бонус за сегодня уже получен. Приходите завтра!"}, 409)
                preview_state["laurels"] += state["reward"]
                preview_state["daily_streak"], preview_state["daily_claimed"] = state["day"], True
                return self._json({"day": state["day"], "gained": {"laurels": state["reward"]},
                                   "laurels": preview_state["laurels"], "rewards": list(DAILY_REWARDS),
                                   "cycle": len(DAILY_REWARDS), "can_claim": False,
                                   "completed_days": state["day"], "reset_in": state["reset_in"]})
        if path == "tasks/claim":   # формат как routes/tasks.claim_task
            task_id = str(body.get("task_id") or "")
            with SCENARIO_STATE_LOCK:
                view = preview_tasks(preview_state, empty)
                item = next((i for i in view["tasks"] if i["id"] == task_id), None)
                if task_id == "all_bonus":
                    if view["all_bonus"]["claimed"]:
                        return self._json({"error": "Награда уже получена."}, 409)
                    if not view["all_bonus"]["can_claim"]:
                        return self._json({"error": "Сначала заберите награды за все 5 заданий."}, 400)
                    gained, xp = ALL_BONUS_LAURELS, 0
                elif item is None:
                    return self._json({"error": "Неизвестное задание."}, 400)
                elif item["claimed"]:
                    return self._json({"error": "Награда уже получена."}, 409)
                elif not item["can_claim"]:
                    return self._json({"error": "Задание ещё не выполнено."}, 400)
                else:
                    gained, xp = item["reward"]["laurels"], item["reward"]["xp"]
                preview_state["tasks_claimed"].add(task_id)
                preview_state["laurels"] += gained
                preview_state["xp"] += xp
                return self._json({"task_id": task_id, "gained": {"laurels": gained, "xp": xp}, "all_bonus_laurels": 0,
                                   "laurels": preview_state["laurels"], "xp": preview_state["xp"],
                                   "level": own["level"], "xp_into_level": own["xp_into_level"],
                                   "xp_for_next": own["xp_for_next"], **preview_tasks(preview_state, empty)})
        if path == "snowflake/catch": return self._json({"ok": True, "laurels": 4300})

        print(f"[preview] API не покрыт стендом: {method} /api/{path}")
        self._json({"error": "Не найдено (стенд)"}, 404)


class PreviewHTTPServer(ThreadingHTTPServer):
    # Avoid Windows SO_REUSEADDR choosing unpredictably between two preview instances.
    allow_reuse_address = False


def main() -> None:
    parser = argparse.ArgumentParser(description="Local-only NOMERA UI preview server")
    parser.add_argument("--port", type=int, default=8800, help="TCP port to listen on (default: 8800)")
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error("--port must be between 1 and 65535")

    server = PreviewHTTPServer(("127.0.0.1", args.port), PreviewHandler)
    print(f"NOMERA preview: http://127.0.0.1:{args.port}/ (127.0.0.1 only)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nNOMERA preview stopped")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
