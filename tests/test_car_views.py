"""views в каталоге машин (шаг 12Б): проверка при старте и формат API."""
import ast
import json
from pathlib import Path

import pytest

import car_config
import cars_data


ROOT = Path(__file__).resolve().parents[1]
GOOD_QUAD = [[0.4, 0.6], [0.6, 0.61], [0.59, 0.66], [0.41, 0.65]]


def _webp(path: Path, width: int, height: int) -> None:
    """Заголовок расширенного WebP: проверке каталога нужен только он."""
    body = (b"VP8X" + (10).to_bytes(4, "little") + bytes(4)
            + (width - 1).to_bytes(3, "little") + (height - 1).to_bytes(3, "little"))
    path.write_bytes(b"RIFF" + (4 + len(body)).to_bytes(4, "little") + b"WEBP" + body)


def _car(views=None):
    car = {
        "car_id": 1, "slug": "demo", "title": "Demo", "image": "demo.webp", "tier": 1,
        "specs": {"power_hp": 75, "t0_100_s": 15.0, "t0_200_s": None, "mass_kg": 1000,
                  "torque_nm": 100, "cx": 0.4, "vmax_kmh": 150},
        "gearbox": {"type": "mt", "gears": 5},
        "plate": {"cx": 0.5, "cy": 0.6, "slot_w": 0.2, "slot_h": 0.05, "plate_w": 0.2,
                  "mode": "fit"},
    }
    if views is not None:
        car["views"] = views
    return car


def _view(image="demo.webp", size=(100, 80), quad=GOOD_QUAD, **extra):
    return {"image": image, "size": list(size), "quad": quad, **extra}


@pytest.fixture
def images(tmp_path):
    for name in ("demo.webp", "demo_rear.webp"):
        _webp(tmp_path / name, 100, 80)
    return tmp_path


def test_car_without_views_is_still_valid(images):
    car = cars_data.validate_catalog([_car()], images)[1]

    assert "views" not in cars_data.public_car(car)


def test_good_views_pass_and_are_published_without_service_fields(images):
    views = {"rear": _view("demo_rear.webp", manual=True), "front": _view()}
    car = cars_data.validate_catalog([_car(views)], images)[1]

    public = cars_data.public_car(car, owned=True)

    assert list(public["views"]) == ["front", "rear"]
    assert public["views"]["rear"] == {"image_url": "/static/cars/demo_rear.webp",
                                       "size": [100, 80], "quad": GOOD_QUAD}
    assert public["image_url"] == "/static/cars/demo.webp"
    assert public["plate"] == car["plate"]


@pytest.mark.parametrize("quad", [
    GOOD_QUAD[:3],                                                  # три точки
    [[0.4, 0.6], [1.2, 0.6], [1.2, 0.7], [0.4, 0.7]],               # вне [0, 1]
    [[0.4, 0.6], [0.6, 0.6], [0.45, 0.62], [0.4, 0.7]],             # вогнутый
    [[0.4, 0.6], [0.5, 0.6], [0.6, 0.6], [0.7, 0.6]],               # нулевая площадь
    [[0.4, 0.6], [0.4, 0.7], [0.6, 0.7], [0.6, 0.6]],               # обход против часовой
    [[0.6, 0.6], [0.6, 0.7], [0.4, 0.7], [0.4, 0.6]],               # начат не с левого верхнего
    [[0.6, 0.7], [0.4, 0.7], [0.4, 0.6], [0.6, 0.6]],               # перевёрнут
    [[0.4, 0.6], [0.6, "0.6"], [0.6, 0.7], [0.4, 0.7]],             # не число
])
def test_bad_quad_stops_startup(images, quad):
    with pytest.raises(cars_data.CatalogError, match="views.front"):
        cars_data.validate_catalog([_car({"front": _view(quad=quad)})], images)


@pytest.mark.parametrize("views, message", [
    ({"rear": _view("demo_rear.webp")}, "нет обязательного вида front"),
    ({"front": _view(), "side": _view()}, "неизвестные виды"),
    ({"front": _view(size=(1024, 1024))}, "не совпадает"),
    ({"front": _view(), "angle": _view("demo_angle.webp")}, "нет файла"),
    ({"front": _view("../demo.webp")}, "без пути"),
    ([], "должен быть объектом"),
])
def test_bad_views_stop_startup(images, views, message):
    with pytest.raises(cars_data.CatalogError, match=message):
        cars_data.validate_catalog([_car(views)], images)


def test_content_is_published_when_present(images):
    content = [0.1, 0.2, 0.9, 0.8]
    views = {"front": _view(content=content), "rear": _view("demo_rear.webp")}
    car = cars_data.validate_catalog([_car(views)], images)[1]

    public = cars_data.public_car(car)["views"]

    assert public["front"]["content"] == content
    assert "content" not in public["rear"]


@pytest.mark.parametrize("content", [
    [0.1, 0.2, 0.9],                 # три числа
    [0.5, 0.2, 0.4, 0.8],            # x0 > x1
    [0.1, 0.8, 0.9, 0.8],            # нулевая высота
    [-0.1, 0.2, 0.9, 0.8],           # вне картинки
    [0.1, 0.2, 1.1, 0.8],
    [0.1, 0.2, "0.9", 0.8],          # не число
    [0.1, 0.2, True, 0.8],
    {"x0": 0.1},
])
def test_bad_content_stops_startup(images, content):
    with pytest.raises(cars_data.CatalogError, match="views.front.content"):
        cars_data.validate_catalog([_car({"front": _view(content=content)})], images)


def test_real_catalog_has_content_in_every_view():
    raw = json.loads(cars_data.CATALOG_PATH.read_text(encoding="utf-8"))

    views = [v for car in raw["cars"] for v in (car.get("views") or {}).values()]

    assert views and all(cars_data.content_error(v.get("content")) is None for v in views)


def test_webp_size_reads_every_real_car_image():
    files = sorted(cars_data.IMAGES_DIR.glob("*.webp"))

    assert files
    assert all(cars_data.webp_size(path) is not None for path in files)


def test_real_catalog_passes_validation():
    raw = json.loads(cars_data.CATALOG_PATH.read_text(encoding="utf-8"))

    assert cars_data.validate_catalog(raw, cars_data.IMAGES_DIR)


@pytest.mark.parametrize("views", [None, {"front": _view(), "rear": _view("demo_rear.webp")}])
def test_preview_stand_publishes_the_same_car_format(views):
    car = {**_car(views), "price": car_config.tier_price(1)}
    path = ROOT / "tools" / "preview" / "server.py"
    tree = ast.parse(path.read_text(encoding="utf-8"))
    func = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "car_public"]
    namespace = {"CAR_TIER_PRICES": car_config.CAR_TIER_PRICES,
                 "public_views": cars_data.public_views}
    exec(compile(ast.Module(body=func, type_ignores=[]), str(path), "exec"), namespace)

    assert namespace["car_public"](car, owned=True) == cars_data.public_car(car, owned=True)
