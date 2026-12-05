"""Каталог машин: загрузка data/cars_catalog.json в память и строгая проверка (шаг 6А).

Вызывается один раз при старте (main.py, lifespan): cars_data.load().
Любая ошибка в каталоге даёт CatalogError со списком ВСЕХ найденных проблем,
и сервис не запускается: лучше упасть на старте, чем отдавать игрокам битые карточки.

Цена машины берётся из tier по car_config.CAR_TIER_PRICES и кладётся в car["price"].
"""
import json
import logging
import math
from pathlib import Path

import car_config as cc

log = logging.getLogger("nomer-club.cars")

BASE_DIR = Path(__file__).parent
CATALOG_PATH = BASE_DIR / "data" / "cars_catalog.json"
IMAGES_DIR = BASE_DIR / "static" / "cars"
IMAGE_URL_PREFIX = "/static/cars/"

# Поля specs: на них потом будут дуэли. t0_200_s может быть null (машина не разгоняется до 200).
SPEC_FIELDS = ("power_hp", "t0_100_s", "t0_200_s", "mass_kg", "torque_nm", "cx", "vmax_kmh")
SPEC_NULLABLE = frozenset({"t0_200_s"})
# Положение номера на картинке: доли от размера картинки, 0..1
PLATE_RATIO_FIELDS = ("cx", "cy", "slot_w", "slot_h", "plate_w")
REQUIRED_FIELDS = ("title", "image", "tier", "specs", "gearbox", "plate")


class CatalogError(RuntimeError):
    """Каталог машин не прошёл проверку."""


_CARS: dict[int, dict] = {}
_loaded = False


def _is_number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def validate_catalog(raw, images_dir: Path | None = None) -> dict[int, dict]:
    """Проверяет каталог и возвращает {car_id: машина} (с полем price).
    raw — содержимое JSON: словарь с ключом "cars" или просто список машин.
    images_dir — папка с картинками; если None, наличие файлов не проверяется."""
    items = raw.get("cars") if isinstance(raw, dict) else raw
    if not isinstance(items, list) or not items:
        raise CatalogError("Каталог машин: ожидался непустой список машин (ключ \"cars\").")

    errors: list[str] = []
    cars: dict[int, dict] = {}
    for idx, src in enumerate(items):
        if not isinstance(src, dict):
            errors.append(f"запись №{idx + 1}: ожидался объект")
            continue
        car_id = src.get("car_id")
        name = f"машина №{idx + 1} (car_id={car_id!r})"
        if not isinstance(car_id, int) or isinstance(car_id, bool) or car_id <= 0:
            errors.append(f"{name}: car_id должен быть целым числом больше нуля")
            continue
        if car_id in cars:
            errors.append(f"{name}: повторяющийся car_id")
            continue

        n_before = len(errors)
        for field in REQUIRED_FIELDS:
            if src.get(field) in (None, "", {}):
                errors.append(f"{name}: нет обязательного поля {field}")
        title = src.get("title")
        if title is not None and not (isinstance(title, str) and title.strip()):
            errors.append(f"{name}: title должен быть непустой строкой")

        tier = src.get("tier")
        if tier is not None:
            if not isinstance(tier, int) or isinstance(tier, bool) or not 1 <= tier <= 5:
                errors.append(f"{name}: tier должен быть целым числом от 1 до 5, а не {tier!r}")
            elif tier not in cc.CAR_TIER_PRICES:
                errors.append(f"{name}: для tier={tier} нет цены в car_config.CAR_TIER_PRICES")

        image = src.get("image")
        if isinstance(image, str) and image:
            if "/" in image or "\\" in image or image.startswith("."):
                errors.append(f"{name}: image должен быть именем файла без пути, а не {image!r}")
            elif images_dir is not None and not (images_dir / image).is_file():
                errors.append(f"{name}: нет файла картинки static/cars/{image}")
        elif image is not None:
            errors.append(f"{name}: image должен быть строкой с именем файла")

        specs = src.get("specs")
        if isinstance(specs, dict):
            for f in SPEC_FIELDS:
                if f not in specs:
                    errors.append(f"{name}: нет specs.{f}")
                elif specs[f] is None:
                    if f not in SPEC_NULLABLE:
                        errors.append(f"{name}: specs.{f} не может быть null")
                elif not _is_number(specs[f]) or specs[f] <= 0:
                    errors.append(f"{name}: specs.{f} должно быть числом больше нуля, а не {specs[f]!r}")
        elif specs is not None:
            errors.append(f"{name}: specs должен быть объектом")

        gearbox = src.get("gearbox")
        if gearbox is not None and not isinstance(gearbox, dict):
            errors.append(f"{name}: gearbox должен быть объектом")

        plate = src.get("plate")
        if isinstance(plate, dict):
            for f in PLATE_RATIO_FIELDS:
                v = plate.get(f)
                if f not in plate:
                    errors.append(f"{name}: нет plate.{f}")
                elif not _is_number(v) or not 0 <= v <= 1:
                    errors.append(f"{name}: plate.{f} должно быть числом от 0 до 1, а не {v!r}")
            mode = plate.get("mode")
            if not (isinstance(mode, str) and mode.strip()):
                errors.append(f"{name}: plate.mode должен быть непустой строкой")
        elif plate is not None:
            errors.append(f"{name}: plate должен быть объектом")

        if len(errors) == n_before:
            car = dict(src)
            car["price"] = cc.tier_price(src["tier"])
            cars[car_id] = car

    if errors:
        raise CatalogError("Каталог машин не прошёл проверку:\n - " + "\n - ".join(errors))
    return cars


def load(path: Path | None = None, images_dir: Path | None = None) -> int:
    """Читает и проверяет каталог, кладёт его в память. Возвращает число машин.
    Папка картинок проверяется всегда (по умолчанию static/cars)."""
    global _CARS, _loaded
    path = path or CATALOG_PATH
    images_dir = images_dir or IMAGES_DIR
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise CatalogError(f"Не найден файл каталога машин: {path}") from None
    except (OSError, json.JSONDecodeError) as exc:
        raise CatalogError(f"Не удалось прочитать каталог машин {path}: {exc}") from exc
    _CARS = validate_catalog(raw, images_dir)
    _loaded = True
    log.info("Каталог машин загружен: %d шт.", len(_CARS))
    return len(_CARS)


def all_cars() -> list[dict]:
    """Все машины по возрастанию car_id."""
    if not _loaded:
        raise RuntimeError("Каталог машин ещё не загружен (cars_data.load())")
    return [_CARS[k] for k in sorted(_CARS)]


def get_car(car_id: int) -> dict | None:
    if not _loaded:
        raise RuntimeError("Каталог машин ещё не загружен (cars_data.load())")
    return _CARS.get(car_id)


def public_car(car: dict, owned: bool | None = None) -> dict:
    """Карточка машины для клиента. specs и plate отдаются как есть:
    plate — положение номера на картинке в долях её размера (cx, cy — центр)."""
    out = {
        "car_id": car["car_id"],
        "slug": car.get("slug"),
        "title": car["title"],
        "subtitle": car.get("subtitle"),
        "full_name": car.get("full_name") or car["title"],
        "image_url": IMAGE_URL_PREFIX + car["image"],
        "tier": car["tier"],
        "price": car["price"],
        "specs": car["specs"],
        "gearbox": car["gearbox"],
        "plate": car["plate"],
    }
    if owned is not None:
        out["owned"] = owned
    return out
