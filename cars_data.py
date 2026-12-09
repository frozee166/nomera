"""Каталог машин: загрузка data/cars_catalog.json в память и строгая проверка (шаг 6А).

Вызывается один раз при старте (main.py, lifespan): cars_data.load().
Любая ошибка в каталоге даёт CatalogError со списком ВСЕХ найденных проблем,
и сервис не запускается: лучше упасть на старте, чем отдавать игрокам битые карточки.

Цена машины берётся из tier по car_config.CAR_TIER_PRICES и кладётся в car["price"].
Необязательное поле views (шаг 12Б) — виды front/rear/angle с четырёхугольником номера;
его заполняет tools/cars_v2/build_views.py.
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
# Виды машины в порядке переключателя; front обязателен, если views вообще есть
VIEW_NAMES = ("front", "rear", "angle")


class CatalogError(RuntimeError):
    """Каталог машин не прошёл проверку."""


_CARS: dict[int, dict] = {}
_loaded = False


def _is_number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def webp_size(path: Path) -> tuple[int, int] | None:
    """Размер WebP по заголовку файла (без Pillow: в зависимостях приложения его нет)."""
    with path.open("rb") as f:
        head = f.read(30)
    if len(head) < 30 or head[:4] != b"RIFF" or head[8:12] != b"WEBP":
        return None
    chunk = head[12:16]
    if chunk == b"VP8X":
        return (int.from_bytes(head[24:27], "little") + 1,
                int.from_bytes(head[27:30], "little") + 1)
    if chunk == b"VP8L" and head[20] == 0x2F:
        bits = int.from_bytes(head[21:25], "little")
        return (bits & 0x3FFF) + 1, ((bits >> 14) & 0x3FFF) + 1
    if chunk == b"VP8 " and head[23:26] == b"\x9d\x01\x2a":
        return (int.from_bytes(head[26:28], "little") & 0x3FFF,
                int.from_bytes(head[28:30], "little") & 0x3FFF)
    return None


def quad_error(quad) -> str | None:
    """Четырёхугольник номера: 4 точки в долях картинки, выпуклый, порядок углов
    левый верхний, правый верхний, правый нижний, левый нижний. None — всё в порядке."""
    if not (isinstance(quad, list) and len(quad) == 4
            and all(isinstance(p, list) and len(p) == 2 for p in quad)):
        return "quad должен состоять из 4 точек [x, y]"
    if not all(_is_number(v) and 0 <= v <= 1 for p in quad for v in p):
        return "координаты quad должны быть числами от 0 до 1"
    # ось y вниз: при обходе по часовой стрелке все повороты положительны
    for i in range(4):
        (ax, ay), (bx, by), (cx, cy) = quad[i], quad[(i + 1) % 4], quad[(i + 2) % 4]
        if (bx - ax) * (cy - by) - (by - ay) * (cx - bx) <= 0:
            return "quad должен быть выпуклым, с ненулевой площадью и обходом по часовой стрелке"
    tl, tr, br, bl = quad
    if not (tl[0] < tr[0] and bl[0] < br[0] and tl[1] + tr[1] < bl[1] + br[1]):
        return "неверный порядок углов quad"
    return None


def content_error(box) -> str | None:
    """content: рамка машины на картинке [x0, y0, x1, y1] в долях, необязательное поле вида."""
    if not (isinstance(box, list) and len(box) == 4
            and all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in box)):
        return "должен быть [x0, y0, x1, y1] в долях картинки"
    x0, y0, x1, y1 = box
    if not (0 <= x0 < x1 <= 1 and 0 <= y0 < y1 <= 1):
        return "рамка должна лежать в пределах картинки, x0 < x1 и y0 < y1"
    return None


def _validate_views(views, name: str, images_dir: Path | None, errors: list[str]) -> None:
    if not isinstance(views, dict):
        errors.append(f"{name}: views должен быть объектом")
        return
    unknown = sorted(set(views) - set(VIEW_NAMES))
    if unknown:
        errors.append(f"{name}: неизвестные виды в views: {', '.join(unknown)}")
    if "front" not in views:
        errors.append(f"{name}: в views нет обязательного вида front")
    for view_name in VIEW_NAMES:
        if view_name not in views:
            continue
        label = f"{name}: views.{view_name}"
        view = views[view_name]
        if not isinstance(view, dict):
            errors.append(f"{label} должен быть объектом")
            continue
        size = view.get("size")
        size_ok = (isinstance(size, list) and len(size) == 2
                   and all(type(v) is int and v > 0 for v in size))
        if not size_ok:
            errors.append(f"{label}.size должен быть [ширина, высота] в пикселях")
        image = view.get("image")
        if not (isinstance(image, str) and image) or "/" in image or "\\" in image \
                or image.startswith("."):
            errors.append(f"{label}.image должен быть именем файла без пути")
        elif images_dir is not None:
            path = images_dir / image
            if not path.is_file():
                errors.append(f"{label}: нет файла картинки static/cars/{image}")
            elif size_ok:
                real = webp_size(path)
                if real != tuple(size):
                    errors.append(f"{label}.size {size} не совпадает с размером файла {real}")
        problem = quad_error(view.get("quad"))
        if problem:
            errors.append(f"{label}: {problem}")
        if "content" in view and content_error(view["content"]):
            errors.append(f"{label}.content: {content_error(view['content'])}")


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

        if "views" in src:
            _validate_views(src["views"], name, images_dir, errors)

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


def public_views(car: dict) -> dict | None:
    """Виды машины для клиента в порядке переключателя (служебное manual не отдаётся;
    content — только если есть в каталоге)."""
    views = car.get("views")
    if not views:
        return None
    out = {}
    for name in VIEW_NAMES:
        if name not in views:
            continue
        view = views[name]
        item = {"image_url": IMAGE_URL_PREFIX + view["image"], "size": view["size"], "quad": view["quad"]}
        if "content" in view:
            item["content"] = view["content"]
        out[name] = item
    return out


def public_car(car: dict, owned: bool | None = None) -> dict:
    """Карточка машины для клиента. specs и plate отдаются как есть:
    plate — положение номера на картинке в долях её размера (cx, cy — центр).
    views есть только у машин, для которых он записан в каталоге."""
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
    views = public_views(car)
    if views:
        out["views"] = views
    if owned is not None:
        out["owned"] = owned
    return out
