"""Виды машин (шаг 12Б): найти номер на rear/angle, закрасить его и записать `views` в каталог.

Зависимости нужны только этой утилите (в requirements.txt приложения их нет):
    pip install pillow numpy

Запуск из корня проекта:
    python tools/cars_v2/build_views.py [--dry-run] [--car <имя>]

<имя> это имя файла front без расширения (2107, bmw_e34) или slug машины.

Источники rear/angle с пурпурным номером лежат в cars_src/, готовые картинки пишутся в
static/cars/. Если оригинала в cars_src/ ещё нет, а в static/cars картинка с пурпурным
номером, она сначала копируется в cars_src/. Читается всегда cars_src/, поэтому повторный
запуск даёт тот же результат. Файлы front не изменяются: их quad строится из старой
геометрии `plate`, только если views.front ещё нет.

В data/cars_catalog.json меняется только ключ `views`. Вид с "manual": true сохраняет свой quad.
В каждый вид пишется `content`: рамка непрозрачной части машины [x0, y0, x1, y1] в долях картинки
(альфа ≥ CONTENT_ALPHA). По ней крупные места масштабируют машину.
    python tools/cars_v2/build_views.py --content-only   # только content по готовым картинкам static/cars
Код выхода 1, если есть хотя бы один FAIL.
"""
from __future__ import annotations

import argparse
import json
import math
import shutil
import sys
from pathlib import Path

import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parents[2]
VIEW_NAMES = ("front", "rear", "angle")

NOISE_FLOOR_PX = 64          # меньшая пурпурная область считается шумом: номера на картинке нет
SECOND_REGION_SHARE = 0.25   # вторая область крупнее этой доли первой: предупреждение
MIN_REGION_SHARE = 0.0005    # номер меньше 0,05% картинки: предупреждение
MIN_FILL = 0.9               # площадь области / площадь четырёхугольника
MAX_FILL = 1.1               # заметно больше 1: область не четырёхугольник, углы неточны
ASPECT_RANGE = (2.0, 7.0)
HULL_LIMIT = 60
FRINGE_PX = 3                # кайма сглаживания вокруг номера
RING_PX = (4, 8)             # откуда берётся цвет закраски
# Пропорции самого «высокого» номера (RU с двузначным регионом): при такой высоте quad
# номера всех стран занимают на front ту же ширину plate_w, что и раньше.
FRONT_PLATE_ASPECT = 3.85
CONTENT_ALPHA = 128          # пиксель с такой альфой и выше считается машиной


def magenta_mask(rgba: np.ndarray) -> np.ndarray:
    """Пурпурные (#FF00FF с допуском на сжатие) непрозрачные пиксели."""
    r, g, b, a = (rgba[..., i].astype(np.int16) for i in range(4))
    return ((r >= 170) & (b >= 170) & (g <= 110) & (r - g >= 90) & (b - g >= 90) & (a >= 128))


def components(mask: np.ndarray) -> list[list[tuple[int, int]]]:
    """Связные области (8 соседей) как списки (y, x), от большей к меньшей."""
    left = set(zip(*(axis.tolist() for axis in np.nonzero(mask))))
    found = []
    while left:
        stack = [left.pop()]
        region = []
        while stack:
            y, x = stack.pop()
            region.append((y, x))
            for dy in (-1, 0, 1):
                for dx in (-1, 0, 1):
                    near = (y + dy, x + dx)
                    if near in left:
                        left.remove(near)
                        stack.append(near)
        found.append(region)
    found.sort(key=len, reverse=True)
    return found


def _cross(o, a, b) -> float:
    return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])


def convex_hull(points):
    """Монотонная цепь. Обход по часовой стрелке на экране (ось y вниз)."""
    pts = sorted(set(points))
    if len(pts) < 3:
        return pts

    def half(seq):
        out = []
        for p in seq:
            while len(out) >= 2 and _cross(out[-2], out[-1], p) <= 0:
                out.pop()
            out.append(p)
        return out[:-1]

    return half(pts) + half(reversed(pts))


def _simplify(hull, limit=HULL_LIMIT):
    hull = list(hull)
    while len(hull) > limit:
        n = len(hull)
        drop = min(range(n), key=lambda i: abs(_cross(hull[i - 1], hull[i], hull[(i + 1) % n])))
        hull.pop(drop)
    return hull


def max_area_quad(hull):
    """Четырёхугольник максимальной площади с вершинами на оболочке."""
    hull = _simplify(hull)
    n = len(hull)
    if n < 4:
        return None
    best, quad = 0.0, None
    for i in range(n):
        for k in range(i + 2, n):
            a, c = hull[i], hull[k]
            one = max(range(i + 1, k), key=lambda j: abs(_cross(a, hull[j], c)))
            other = [j % n for j in range(k + 1, i + n)]
            if not other:
                continue
            two = max(other, key=lambda j: abs(_cross(a, hull[j], c)))
            area = abs(_cross(a, hull[one], c)) + abs(_cross(a, hull[two], c))
            if area > best:
                best, quad = area, [a, hull[one], c, hull[two]]
    return quad


def order_corners(points):
    """Левый верхний, правый верхний, правый нижний, левый нижний."""
    by_y = sorted(points, key=lambda p: (p[1], p[0]))
    top = sorted(by_y[:2])
    bottom = sorted(by_y[2:])
    return [top[0], top[1], bottom[1], bottom[0]]


def polygon_area(points) -> float:
    n = len(points)
    return abs(sum(points[i][0] * points[(i + 1) % n][1] - points[(i + 1) % n][0] * points[i][1]
                   for i in range(n))) / 2


def fit_sides(quad, boundary: np.ndarray, dist=0.5):
    """Уточняет стороны прямыми по краевым пикселям и сдвигает их наружу на dist пикселей.

    quad — вершины из max_area_quad в порядке order_corners, boundary — центры краевых
    пикселей (x, y). Одна вершина оболочки из-за пиксельной «лесенки» может уехать вдоль
    стороны на 2 px, а прямая по всей стороне этого не замечает.
    """
    lines = []
    for i in range(4):
        start, end = np.array(quad[i]), np.array(quad[(i + 1) % 4])
        length = float(np.linalg.norm(end - start)) or 1.0
        direction = (end - start) / length
        point = start
        rel = boundary - start
        along = rel @ direction / length
        off = np.abs(rel @ np.array([direction[1], -direction[0]]))
        side = boundary[(along > 0.08) & (along < 0.92) & (off <= 2.0)]
        if len(side) >= 8:
            point = side.mean(axis=0)
            fitted = np.linalg.svd(side - point, full_matrices=False)[2][0]
            direction = fitted if fitted @ direction >= 0 else -fitted
        outward = np.array([direction[1], -direction[0]])
        lines.append((point + dist * outward, direction))
    out = []
    for i in range(4):
        (p, u), (q, v) = lines[i - 1], lines[i]
        den = u[0] * v[1] - u[1] * v[0]
        if abs(den) < 1e-9:
            out.append(quad[i])
            continue
        step = ((q[0] - p[0]) * v[1] - (q[1] - p[1]) * v[0]) / den
        out.append((float(p[0] + step * u[0]), float(p[1] + step * u[1])))
    return out


def aspect_of(quad) -> float:
    tl, tr, br, bl = quad
    width = (math.dist(tl, tr) + math.dist(bl, br)) / 2
    height = (math.dist(tl, bl) + math.dist(tr, br)) / 2
    return width / height if height else 0.0


def detect(rgba: np.ndarray) -> dict:
    """Ищет номер. status: OK, WARN, FAIL или SKIP_CLEAN (пурпурного нет)."""
    height, width = rgba.shape[:2]
    regions = components(magenta_mask(rgba))
    result = {"status": "SKIP_CLEAN", "region": None, "quad": None, "fill": None,
              "aspect": None, "notes": []}
    if not regions or len(regions[0]) < NOISE_FLOOR_PX:
        return result
    region = regions[0]
    mask = np.zeros((height, width), dtype=bool)
    rows: dict[int, list[int]] = {}
    for y, x in region:
        mask[y, x] = True
        rows.setdefault(y, []).append(x)
    result["region"] = mask

    # для оболочки достаточно крайних пикселей каждой строки (берутся их центры)
    edge = [(x + 0.5, y + 0.5) for y, xs in rows.items() for x in (min(xs), max(xs))]
    found = max_area_quad(convex_hull(edge))
    if found is None:
        result.update(status="FAIL", notes=["область не похожа на четырёхугольник"])
        return result
    pad = np.pad(mask, 1)
    interior = pad[:-2, 1:-1] & pad[2:, 1:-1] & pad[1:-1, :-2] & pad[1:-1, 2:]
    ys, xs = np.nonzero(mask & ~interior)
    boundary = np.stack([xs + 0.5, ys + 0.5], axis=1)
    quad = [(min(max(x, 0.0), float(width)), min(max(y, 0.0), float(height)))
            for x, y in fit_sides(order_corners(found), boundary)]
    fill = len(region) / (polygon_area(quad) or 1.0)
    aspect = aspect_of(quad)

    notes = []
    if len(regions) > 1 and len(regions[1]) > SECOND_REGION_SHARE * len(region):
        notes.append("есть вторая пурпурная область")
    if len(region) < MIN_REGION_SHARE * width * height:
        notes.append("слишком маленькая область")
    if fill > MAX_FILL:
        notes.append("углы могут быть неточными")
    if not ASPECT_RANGE[0] <= aspect <= ASPECT_RANGE[1]:
        notes.append("необычные пропорции")
    status = "WARN" if notes else "OK"
    if fill < MIN_FILL:
        status = "FAIL"
        notes.append("заполненность ниже 0,9")
    result.update(status=status, quad=quad, fill=fill, aspect=aspect, notes=notes)
    return result


def dilate(mask: np.ndarray, steps: int) -> np.ndarray:
    for _ in range(steps):
        p = np.pad(mask, 1)
        mask = (p[1:-1, 1:-1] | p[:-2, 1:-1] | p[2:, 1:-1] | p[1:-1, :-2] | p[1:-1, 2:]
                | p[:-2, :-2] | p[:-2, 2:] | p[2:, :-2] | p[2:, 2:])
    return mask


def clean(rgba: np.ndarray, region: np.ndarray) -> np.ndarray:
    """Закрашивает номер и кайму медианным цветом кольца вокруг."""
    inner = dilate(region, FRINGE_PX)
    ring = dilate(inner, RING_PX[1] - FRINGE_PX) & ~inner & ~magenta_mask(rgba) & (rgba[..., 3] >= 250)
    if not ring.any():
        ring = (rgba[..., 3] >= 250) & ~inner
    color = np.median(rgba[ring][:, :3], axis=0) if ring.any() else np.array([128, 128, 128])
    out = rgba.copy()
    out[inner, :3] = np.round(color).astype(np.uint8)
    out[inner, 3] = 255
    return out


def load_rgba(path: Path) -> np.ndarray:
    with Image.open(path) as im:
        return np.array(im.convert("RGBA"))


def save_webp(rgba: np.ndarray, path: Path) -> None:
    Image.fromarray(rgba, "RGBA").save(path, "WEBP", quality=90, method=6, alpha_quality=100)


def normalize(quad, width: int, height: int) -> list[list[float]]:
    return [[round(min(max(x / width, 0.0), 1.0), 4), round(min(max(y / height, 0.0), 1.0), 4)]
            for x, y in quad]


def content_box(rgba: np.ndarray) -> list[float] | None:
    """Рамка непрозрачной части [x0, y0, x1, y1] в долях картинки; None, если картинка пустая."""
    solid = rgba[..., 3] >= CONTENT_ALPHA
    cols, rows = np.flatnonzero(solid.any(axis=0)), np.flatnonzero(solid.any(axis=1))
    if not cols.size:
        return None
    height, width = solid.shape
    return [round(cols[0] / width, 4), round(rows[0] / height, 4),
            round((cols[-1] + 1) / width, 4), round((rows[-1] + 1) / height, 4)]


def front_quad(plate: dict, width: int, height: int) -> list[list[float]]:
    """Прямоугольник на front из старой геометрии: центр cx, cy и ширина plate_w."""
    w = plate["plate_w"] * width
    h = w / FRONT_PLATE_ASPECT
    x, y = plate["cx"] * width, plate["cy"] * height
    return normalize([(x - w / 2, y - h / 2), (x + w / 2, y - h / 2),
                      (x + w / 2, y + h / 2), (x - w / 2, y + h / 2)], width, height)


def _row(car: str, view: str, status: str, quad=None, fill=None, aspect=None,
         transparent=None, notes=()) -> dict:
    return {"car": car, "view": view, "status": status, "quad": quad, "fill": fill,
            "aspect": aspect, "transparent": transparent, "notes": list(notes)}


def _transparent_share(rgba: np.ndarray) -> float:
    return float((rgba[..., 3] < 128).mean())


def _set_content(view: dict, rgba: np.ndarray) -> None:
    box = content_box(rgba)
    if box:
        view["content"] = box


def _content_only(car: dict, stem: str, images: Path) -> list[dict]:
    """Только content по готовым картинкам static/cars: quad и картинки не меняются."""
    rows = []
    for name, view in (car.get("views") or {}).items():
        path = images / view["image"]
        if not path.is_file():
            rows.append(_row(stem, name, "FAIL", notes=["нет файла " + view["image"]]))
            continue
        rgba = load_rgba(path)
        _set_content(view, rgba)
        rows.append(_row(stem, name, "CONTENT", quad=view.get("quad"), transparent=_transparent_share(rgba)))
    return rows


def _build_front(car: dict, stem: str, images: Path, old: dict | None):
    path = images / car["image"]
    if not path.is_file():
        return old, _row(stem, "front", "FAIL", notes=["нет файла front"])
    rgba = load_rgba(path)
    height, width = rgba.shape[:2]
    share = _transparent_share(rgba)
    if old and old.get("quad"):
        view = {"image": car["image"], "size": [width, height], "quad": old["quad"]}
        status = "MANUAL" if old.get("manual") else "KEEP"
    else:
        view = {"image": car["image"], "size": [width, height],
                "quad": front_quad(car["plate"], width, height)}
        status = "APPROX"
    if old and old.get("manual"):
        view["manual"] = True
    _set_content(view, rgba)
    return view, _row(stem, "front", status, quad=view["quad"], transparent=share)


def _build_side(stem: str, view_name: str, root: Path, old: dict | None, dry_run: bool):
    filename = f"{stem}_{view_name}.webp"
    source = root / "cars_src" / filename
    target = root / "static" / "cars" / filename
    manual = bool(old and old.get("manual") and old.get("quad"))

    if source.is_file():
        rgba = load_rgba(source)
        found = detect(rgba)
    elif target.is_file():
        rgba = load_rgba(target)
        found = detect(rgba)
        if found["status"] != "SKIP_CLEAN" and not dry_run:
            source.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(target, source)
    else:
        return old, None   # вида нет: машина работает без него

    height, width = rgba.shape[:2]
    share = _transparent_share(rgba)
    if found["status"] == "SKIP_CLEAN":
        return old, _row(stem, view_name, "SKIP_CLEAN", transparent=share,
                         notes=["нужен оригинал в cars_src/"])
    if found["status"] == "FAIL" and not manual:
        return old, _row(stem, view_name, "FAIL", fill=found["fill"], aspect=found["aspect"],
                         transparent=share, notes=found["notes"])

    quad = old["quad"] if manual else normalize(found["quad"], width, height)
    view = {"image": filename, "size": [width, height], "quad": quad}
    if manual:
        view["manual"] = True
    _set_content(view, rgba)   # закраска номера альфу не уменьшает: рамка та же, что у готовой картинки
    if not dry_run:
        target.parent.mkdir(parents=True, exist_ok=True)
        save_webp(clean(rgba, found["region"]), target)
    return view, _row(stem, view_name, "MANUAL" if manual else found["status"], quad=quad,
                      fill=found["fill"], aspect=found["aspect"], transparent=share,
                      notes=found["notes"])


def _dump(data, newline: str, tail: str) -> str:
    return json.dumps(data, ensure_ascii=False, indent=1).replace("\n", newline) + tail


def run(root: Path = ROOT, dry_run: bool = False, only: str | None = None,
        content_only: bool = False) -> list[dict]:
    """Обрабатывает каталог проекта в root и возвращает строки отчёта."""
    catalog_path = root / "data" / "cars_catalog.json"
    text = catalog_path.read_bytes().decode("utf-8")
    newline = "\r\n" if "\r\n" in text else "\n"
    tail = newline if text.endswith(newline) else ""
    data = json.loads(text)
    if _dump(data, newline, tail) != text:
        raise SystemExit("Формат cars_catalog.json отличается от ожидаемого (indent=1): "
                         "запись изменила бы другие строки, прогон остановлен.")

    cars = data["cars"]
    if only:
        cars = [c for c in cars if only in (Path(c["image"]).stem, c.get("slug"))]
        if not cars:
            raise SystemExit(f"Машина «{only}» в каталоге не найдена.")

    rows = []
    for car in cars:
        stem = Path(car["image"]).stem
        if content_only:
            rows.extend(_content_only(car, stem, root / "static" / "cars"))
            continue
        old = car.get("views") or {}
        views = {}
        front, row = _build_front(car, stem, root / "static" / "cars", old.get("front"))
        rows.append(row)
        if front:
            views["front"] = front
        for name in VIEW_NAMES[1:]:
            view, row = _build_side(stem, name, root, old.get(name), dry_run)
            if row:
                rows.append(row)
            if view:
                views[name] = view
        if "front" in views:
            car["views"] = views

    updated = _dump(data, newline, tail)
    if not dry_run and updated != text:
        temp = catalog_path.with_suffix(".json.tmp")
        temp.write_bytes(updated.encode("utf-8"))
        temp.replace(catalog_path)
    return rows


def format_table(rows: list[dict]) -> str:
    def quad_text(q):
        return " ".join(f"({x:.3f},{y:.3f})" for x, y in q) if q else "—"

    def num(v, spec):
        return "—" if v is None else format(v, spec)

    lines = [f"{'машина':<24}{'вид':<7}{'quad':<62}{'заполн.':>8}{'пропорц.':>9}{'прозрачн.':>10}  статус"]
    for r in rows:
        note = f" ({'; '.join(r['notes'])})" if r["notes"] else ""
        lines.append(f"{r['car']:<24}{r['view']:<7}{quad_text(r['quad']):<62}"
                     f"{num(r['fill'], '.3f'):>8}{num(r['aspect'], '.2f'):>9}"
                     f"{num(r['transparent'], '.0%'):>10}  {r['status']}{note}")
    return "\n".join(lines)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Виды машин: номер на rear/angle и views в каталоге.")
    parser.add_argument("--dry-run", action="store_true", help="только посчитать, файлы не писать")
    parser.add_argument("--car", help="одна машина: имя файла front без расширения или slug")
    parser.add_argument("--content-only", action="store_true",
                        help="только рамка content по готовым картинкам static/cars, quad и картинки не трогать")
    args = parser.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    rows = run(dry_run=args.dry_run, only=args.car, content_only=args.content_only)
    print(format_table(rows))
    counts: dict[str, int] = {}
    for r in rows:
        counts[r["status"]] = counts.get(r["status"], 0) + 1
    print("\nИтого: " + ", ".join(f"{k}: {v}" for k, v in sorted(counts.items())))
    if args.dry_run:
        print("Пробный прогон: файлы не изменялись.")
    return 1 if counts.get("FAIL") else 0


if __name__ == "__main__":
    sys.exit(main())
