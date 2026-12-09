"""Утилита tools/cars_v2/build_views.py на синтетических картинках.

Нужны Pillow и numpy (pip install pillow numpy); без них тесты пропускаются.
"""
import json

import pytest

np = pytest.importorskip("numpy")
pytest.importorskip("PIL")
from PIL import Image, ImageDraw  # noqa: E402

import cars_data  # noqa: E402
from tools.cars_v2 import build_views as bv  # noqa: E402


SIZE = (400, 300)
RECT = [(150.0, 180.0), (250.0, 180.0), (250.0, 206.0), (150.0, 206.0)]
TRAPEZOID = [(120.0, 170.0), (230.0, 182.0), (228.0, 212.0), (118.0, 194.0)]


def _picture(*quads, noise=True):
    """Прозрачный фон, серый «кузов», пурпурные фигуры со сглаживанием и шумом."""
    k = 4
    im = Image.new("RGBA", (SIZE[0] * k, SIZE[1] * k), (0, 0, 0, 0))
    draw = ImageDraw.Draw(im)
    draw.rectangle([60 * k, 90 * k, 340 * k, 250 * k], fill=(120, 124, 130, 255))
    for quad in quads:
        draw.polygon([(x * k, y * k) for x, y in quad], fill=(255, 0, 255, 255))
    rgba = np.array(im.resize(SIZE, Image.Resampling.BOX))
    if noise:
        jitter = np.random.default_rng(1).integers(-8, 9, rgba[..., :3].shape)
        rgba[..., :3] = np.clip(rgba[..., :3].astype(int) + jitter, 0, 255)
    return rgba


@pytest.mark.parametrize("quad", [RECT, TRAPEZOID], ids=["rectangle", "trapezoid"])
def test_corners_are_found_within_tolerance(quad):
    found = bv.detect(_picture(quad))

    assert found["status"] == "OK"
    assert found["fill"] >= bv.MIN_FILL
    for got, want in zip(found["quad"], quad):
        assert abs(got[0] - want[0]) <= 1.5 and abs(got[1] - want[1]) <= 1.5


@pytest.mark.parametrize("quad", [RECT, TRAPEZOID], ids=["rectangle", "trapezoid"])
def test_cleaning_removes_magenta_and_keeps_the_rest(quad):
    source = _picture(quad)
    region = bv.detect(source)["region"]

    result = bv.clean(source, region)

    assert result.shape == source.shape
    assert not bv.magenta_mask(result).any()
    outside = ~bv.dilate(region, bv.FRINGE_PX)
    assert np.array_equal(result[outside], source[outside])
    assert (result[~outside][:, 3] == 255).all()


def test_second_large_region_is_a_warning():
    found = bv.detect(_picture(RECT, [(80, 100), (150, 100), (150, 120), (80, 120)]))

    assert found["status"] == "WARN"
    assert "есть вторая пурпурная область" in found["notes"]


def test_picture_without_magenta_is_skipped():
    assert bv.detect(_picture())["status"] == "SKIP_CLEAN"


def test_not_a_quadrilateral_fails():
    corner = [(100, 100), (200, 100), (200, 120), (130, 120), (130, 180), (100, 180)]

    assert bv.detect(_picture(corner))["status"] == "FAIL"


def _project(tmp_path):
    cars = tmp_path / "static" / "cars"
    cars.mkdir(parents=True)
    (tmp_path / "data").mkdir()
    bv.save_webp(_picture(), cars / "demo.webp")
    bv.save_webp(_picture(RECT), cars / "demo_rear.webp")
    bv.save_webp(_picture(TRAPEZOID), cars / "demo_angle.webp")
    catalog = {"version": 1, "note": "тест", "cars": [{
        "car_id": 1, "slug": "demo", "title": "Демо", "image": "demo.webp",
        "specs": {"t0_100_s": 15.0, "t0_200_s": None},
        "plate": {"cx": 0.5, "cy": 0.6, "slot_w": 0.2, "slot_h": 0.05, "plate_w": 0.2,
                  "mode": "fit"},
    }]}
    path = tmp_path / "data" / "cars_catalog.json"
    path.write_bytes(json.dumps(catalog, ensure_ascii=False, indent=1).encode("utf-8"))
    return path, cars


def _snapshot(root):
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in root.rglob("*") if p.is_file()}


def _statuses(rows):
    return {r["view"]: r["status"] for r in rows}


def test_dry_run_writes_nothing(tmp_path):
    _project(tmp_path)
    before = _snapshot(tmp_path)

    rows = bv.run(tmp_path, dry_run=True)

    assert _statuses(rows) == {"front": "APPROX", "rear": "OK", "angle": "OK"}
    assert _snapshot(tmp_path) == before


def test_run_keeps_originals_and_is_idempotent(tmp_path):
    path, cars = _project(tmp_path)
    original = (cars / "demo_rear.webp").read_bytes()
    front = (cars / "demo.webp").read_bytes()
    old_car = json.loads(path.read_text(encoding="utf-8"))["cars"][0]

    bv.run(tmp_path)
    first = _snapshot(tmp_path)
    bv.run(tmp_path)

    assert _snapshot(tmp_path) == first
    assert (tmp_path / "cars_src" / "demo_rear.webp").read_bytes() == original
    assert (cars / "demo.webp").read_bytes() == front
    assert not bv.magenta_mask(bv.load_rgba(cars / "demo_rear.webp")).any()
    car = json.loads(path.read_text(encoding="utf-8"))["cars"][0]
    views = car.pop("views")
    assert car == old_car
    assert list(views) == ["front", "rear", "angle"]
    assert views["rear"]["size"] == list(SIZE)
    assert all(cars_data.quad_error(v["quad"]) is None for v in views.values())
    assert all(cars_data.webp_size(cars / v["image"]) == SIZE for v in views.values())


def test_clean_picture_without_original_is_skipped(tmp_path):
    path, cars = _project(tmp_path)
    bv.save_webp(_picture(), cars / "demo_rear.webp")
    (cars / "demo_angle.webp").unlink()

    rows = bv.run(tmp_path)

    assert _statuses(rows) == {"front": "APPROX", "rear": "SKIP_CLEAN"}
    assert not (tmp_path / "cars_src" / "demo_rear.webp").exists()
    assert list(json.loads(path.read_text(encoding="utf-8"))["cars"][0]["views"]) == ["front"]


def test_manual_quad_is_never_overwritten(tmp_path):
    path, _ = _project(tmp_path)
    bv.run(tmp_path)
    data = json.loads(path.read_text(encoding="utf-8"))
    manual = [[0.1, 0.1], [0.3, 0.1], [0.3, 0.2], [0.1, 0.2]]
    for name in ("front", "rear"):
        data["cars"][0]["views"][name].update(quad=manual, manual=True)
    path.write_bytes(json.dumps(data, ensure_ascii=False, indent=1).encode("utf-8"))

    rows = bv.run(tmp_path)

    assert _statuses(rows) == {"front": "MANUAL", "rear": "MANUAL", "angle": "OK"}
    views = json.loads(path.read_text(encoding="utf-8"))["cars"][0]["views"]
    assert views["front"]["quad"] == views["rear"]["quad"] == manual
    assert views["front"]["manual"] is True and views["rear"]["manual"] is True


BODY = [60 / SIZE[0], 90 / SIZE[1], 340 / SIZE[0], 250 / SIZE[1]]   # серый «кузов» из _picture


def test_content_box_is_the_opaque_part_of_the_picture():
    box = bv.content_box(_picture(RECT))

    assert box == pytest.approx(BODY, abs=1.5 / SIZE[0])
    assert bv.content_box(np.zeros((10, 10, 4), dtype=np.uint8)) is None


def test_run_writes_content_into_every_view(tmp_path):
    path, _ = _project(tmp_path)

    bv.run(tmp_path)

    views = json.loads(path.read_text(encoding="utf-8"))["cars"][0]["views"]
    for view in views.values():
        assert cars_data.content_error(view["content"]) is None
        assert view["content"] == pytest.approx(BODY, abs=1.5 / SIZE[0])


def test_content_only_changes_nothing_but_content(tmp_path):
    path, cars = _project(tmp_path)
    bv.run(tmp_path)
    data = json.loads(path.read_text(encoding="utf-8"))
    manual = [[0.1, 0.1], [0.3, 0.1], [0.3, 0.2], [0.1, 0.2]]
    data["cars"][0]["views"]["rear"].update(quad=manual, manual=True)
    for view in data["cars"][0]["views"].values():
        del view["content"]
    path.write_bytes(json.dumps(data, ensure_ascii=False, indent=1).encode("utf-8"))
    images = {p.name: p.read_bytes() for p in cars.iterdir()}

    rows = bv.run(tmp_path, content_only=True)

    assert set(_statuses(rows).values()) == {"CONTENT"}
    after = json.loads(path.read_text(encoding="utf-8"))
    for name, view in after["cars"][0]["views"].items():
        content = view.pop("content")
        assert content == pytest.approx(BODY, abs=1.5 / SIZE[0])
        assert view == data["cars"][0]["views"][name]
    assert {p.name: p.read_bytes() for p in cars.iterdir()} == images
