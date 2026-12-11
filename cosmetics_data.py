"""Каталог косметики (шаг 20): загрузка data/cosmetics.json в память и строгая проверка.

Вызывается при старте (main.py, lifespan): cosmetics_data.load(). Ошибка в каталоге даёт
CatalogError со списком ВСЕХ проблем, и сервис не запускается (как cars_data).
Если load() ещё не вызывался (импорт в тестах, утилиты), каталог читается при первом обращении.

Предмет: id, type, title, rarity, price {kind, amount?}, available, params, sort.
  type  — PLAYER_TYPES (привязаны к игроку) или CAR_TYPES (к экземпляру машины, garage.uid);
  price — free (всем, неявно), laurels (покупка за amount лавров), vip (неявно, пока активен VIP),
          level (неявно с уровня amount), donate (оплата деньгами — не в этом шаге), admin_only
          (только выдача админом);
  available — false: нельзя купить и нельзя заново надеть неявный предмет; уже купленное
          и выданное остаётся у игрока;
  params — данные для клиента (цвета, картинки), сервер их не толкует. Исключение — params.image
          у аватара (шаг 22): аватар нарисован картинкой, а не SVG из static/js/profile.js.
Картинки (шаг 22) лежат в static/cosmetics/ и проверяются при загрузке (asset_files):
  тема — themes/<id>.webp (1280x720, шапка профиля) и themes/<id>_thumb.webp (480x270, «Оформление»);
  аватар с params.image — avatars/<id>.webp (512x512) и avatars/<id>_s.webp (160x160, списки).
Клиент строит пути к ним по id сам; заменяя картинку, давайте ей новое имя (кеш на сутки, main.py).
Цены, шансы и доступность задаёт только этот файл: клиент их не дублирует."""
import json
import logging
import re
from pathlib import Path

from rarity import RARITIES

log = logging.getLogger("nomer-club.cosmetics")

BASE_DIR = Path(__file__).parent
CATALOG_PATH = BASE_DIR / "data" / "cosmetics.json"
# Картинки косметики (шаг 22): раздаются как /static/cosmetics/...
ASSETS_DIR = BASE_DIR / "static" / "cosmetics"
THEME_FILES = ("themes/{id}.webp", "themes/{id}_thumb.webp")
AVATAR_IMAGE_FILES = ("avatars/{id}.webp", "avatars/{id}_s.webp")

# Типы, привязанные к игроку: слот в users (avatar — поле users.avatar, остальные — users.equipped)
PLAYER_TYPES = ("theme", "avatar", "tag", "plate_anim")
# Типы, привязанные к машине: тип -> слот в garage.cosmetics.equipped. car_color добавится позже
CAR_TYPES = {"car_signal": "signal"}
TYPES = PLAYER_TYPES + tuple(CAR_TYPES)

PRICE_KINDS = ("free", "laurels", "vip", "level", "donate", "admin_only")
# Доступ без записи в инвентарь: free — всем, vip — пока активен VIP, level — с уровня amount
IMPLICIT_KINDS = ("free", "vip", "level")
# У машинной косметики нет неявного доступа по VIP/уровню: машина переходит к другому игроку
CAR_PRICE_KINDS = ("free", "laurels", "donate", "admin_only")
# Предмет по умолчанию для слота аватара (без аватара профиль не бывает)
DEFAULT_AVATAR = "car"

ID_RE = re.compile(r"^[a-z0-9_]{2,40}$")
TITLE_MAX = 40
AMOUNT_MAX = 1_000_000


class CatalogError(RuntimeError):
    """Каталог косметики не прошёл проверку."""


_ITEMS: dict[str, dict] = {}
_loaded = False


def _int(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def asset_files(item: dict) -> tuple[str, ...]:
    """Пути картинок предмета относительно ASSETS_DIR (и /static/cosmetics/): у темы и у аватара
    с params.image; у остальных — пусто."""
    params = item.get("params") if isinstance(item.get("params"), dict) else {}
    if item.get("type") == "theme":
        pattern = THEME_FILES
    elif item.get("type") == "avatar" and params.get("image") is True:
        pattern = AVATAR_IMAGE_FILES
    else:
        return ()
    return tuple(p.format(id=item["id"]) for p in pattern)


def validate_catalog(raw, assets_dir: Path | None = None) -> dict[str, dict]:
    """Проверяет сырой JSON и возвращает {id: предмет} в нормальном виде.
    assets_dir — где искать картинки тем и аватаров (по умолчанию ASSETS_DIR)."""
    assets_dir = assets_dir or ASSETS_DIR
    errors: list[str] = []
    if not isinstance(raw, dict) or not isinstance(raw.get("items"), list):
        raise CatalogError("Каталог косметики: нужен объект с массивом items.")
    items: dict[str, dict] = {}
    for n, src in enumerate(raw["items"]):
        where = f"items[{n}]"
        if not isinstance(src, dict):
            errors.append(f"{where}: предмет должен быть объектом")
            continue
        item_id = src.get("id")
        if not isinstance(item_id, str) or not ID_RE.match(item_id):
            errors.append(f"{where}: id — 2–40 символов a-z, 0-9, _ (получено {item_id!r})")
            continue
        where = f"{where} ({item_id})"
        if item_id in items:
            errors.append(f"{where}: повторный id")
        unknown = set(src) - {"id", "type", "title", "rarity", "price", "available", "params", "sort"}
        if unknown:
            errors.append(f"{where}: лишние поля {sorted(unknown)}")
        itype = src.get("type")
        if itype not in TYPES:
            errors.append(f"{where}: type должен быть одним из {list(TYPES)}")
        title = src.get("title")
        if not isinstance(title, str) or not title.strip() or len(title) > TITLE_MAX:
            errors.append(f"{where}: title — непустая строка до {TITLE_MAX} символов")
        if src.get("rarity") not in RARITIES:
            errors.append(f"{where}: rarity должна быть одной из {list(RARITIES)}")
        price = src.get("price")
        kind = price.get("kind") if isinstance(price, dict) else None
        if kind not in PRICE_KINDS:
            errors.append(f"{where}: price.kind должен быть одним из {list(PRICE_KINDS)}")
        else:
            amount = price.get("amount")
            if set(price) - {"kind", "amount"}:
                errors.append(f"{where}: в price только kind и amount")
            if kind in ("laurels", "level"):
                if not _int(amount) or not 1 <= amount <= AMOUNT_MAX:
                    errors.append(f"{where}: price.amount — целое от 1 до {AMOUNT_MAX} для {kind}")
            elif kind == "donate":
                if amount is not None and (not _int(amount) or amount < 1):
                    errors.append(f"{where}: price.amount у donate — целое больше 0 или нет поля")
            elif amount is not None:
                errors.append(f"{where}: у price.kind={kind} нет amount")
            if itype in CAR_TYPES and kind not in CAR_PRICE_KINDS:
                errors.append(f"{where}: косметика машины не бывает {kind} "
                              f"(можно {list(CAR_PRICE_KINDS)})")
        if not isinstance(src.get("available"), bool):
            errors.append(f"{where}: available — true или false")
        params = src.get("params", {})
        if not isinstance(params, dict):
            errors.append(f"{where}: params — объект")
        sort = src.get("sort", 0)
        if not _int(sort):
            errors.append(f"{where}: sort — целое число")
        if itype == "avatar" and kind not in (None, "free") and item_id == DEFAULT_AVATAR:
            errors.append(f"{where}: аватар по умолчанию должен быть бесплатным")
        if isinstance(params, dict) and "image" in params:
            if itype != "avatar" or params["image"] is not True:
                errors.append(f"{where}: params.image — только true и только у аватара")
            elif item_id == DEFAULT_AVATAR:
                errors.append(f"{where}: аватар по умолчанию рисуется SVG, без params.image")
        if isinstance(params, dict):
            for rel in asset_files({"id": item_id, "type": itype, "params": params}):
                if not (assets_dir / rel).is_file():
                    errors.append(f"{where}: нет картинки static/cosmetics/{rel}")
        items[item_id] = {
            "id": item_id, "type": itype, "title": title.strip() if isinstance(title, str) else title,
            "rarity": src.get("rarity"),
            "price": {"kind": kind, **({"amount": price["amount"]}
                                       if isinstance(price, dict) and "amount" in price else {})},
            "available": src.get("available"), "params": params if isinstance(params, dict) else {},
            "sort": sort if _int(sort) else 0,
        }
    default = items.get(DEFAULT_AVATAR)
    if default is None or default["type"] != "avatar" or default["price"]["kind"] != "free":
        errors.append(f"нет бесплатного аватара по умолчанию {DEFAULT_AVATAR!r}")
    if errors:
        raise CatalogError("Каталог косметики с ошибками:\n  - " + "\n  - ".join(errors))
    return items


def load(path: Path | None = None, assets_dir: Path | None = None) -> int:
    """Читает и проверяет каталог (и картинки в assets_dir), кладёт его в память.
    Возвращает число предметов."""
    global _ITEMS, _loaded
    path = path or CATALOG_PATH
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise CatalogError(f"Не найден файл каталога косметики: {path}") from None
    except (OSError, json.JSONDecodeError) as exc:
        raise CatalogError(f"Не удалось прочитать каталог косметики {path}: {exc}") from exc
    _ITEMS = validate_catalog(raw, assets_dir)
    _loaded = True
    log.info("Каталог косметики загружен: %d шт.", len(_ITEMS))
    return len(_ITEMS)


def _ensure() -> None:
    if not _loaded:
        load()


def get_item(item_id) -> dict | None:
    _ensure()
    return _ITEMS.get(item_id) if isinstance(item_id, str) else None


def all_items() -> list[dict]:
    """Все предметы: по типу (порядок TYPES), затем sort и id."""
    _ensure()
    order = {t: i for i, t in enumerate(TYPES)}
    return sorted(_ITEMS.values(), key=lambda it: (order[it["type"]], it["sort"], it["id"]))


def items_of(itype: str) -> list[dict]:
    return [it for it in all_items() if it["type"] == itype]
