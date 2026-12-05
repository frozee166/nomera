"""Чистая физическая модель заезда (шаг 7А.1): без базы, роутов и фронтенда.

Идея: тяговая сила F = min(mu*m*g, k*P/max(v, 2)) * limiter(v), сопротивление —
воздух + качение. Коэффициент k (КПД трансмиссии, потери, «живость» машины) подбирается
для каждой машины ОДИН РАЗ бисекцией так, чтобы моделированное 0-100 км/ч (без бонуса
номера и без реакции) совпало с табличным specs.t0_100_s. Всё остальное (разгон дальше,
время на 402 м, максималка) получается из мощности, массы, Cx и vmax.

Публичный интерфейс (имена не менять — на него опирается следующий шаг):
    plate_bonus(rarity) -> float
    car_preview(car_id, bonus) -> dict
    run_duel(car_a_id, bonus_a, car_b_id, bonus_b, seed) -> dict
"""
from __future__ import annotations

import logging
import math
import random
import threading
from typing import NamedTuple

import cars_data
import race_config as rc

log = logging.getLogger("nomer-club.race")

SPEED_100_MS = rc.CALIB_SPEED_KMH / 3.6
SPEED_200_MS = 200.0 / 3.6


class CarModel(NamedTuple):
    """Параметры машины для модели (из каталога)."""
    car_id: int
    mass: float        # кг
    cx: float
    area: float        # м²
    vmax: float        # м/с
    power_hp: float    # л.с. (без бонуса номера)
    t0_100: float      # табличное 0-100, с


# ------------------------------------------------------------------ каталог

def _get_car(car_id: int) -> dict:
    """Машина из cars_data; если каталог ещё не загружен — загружаем (один раз)."""
    try:
        car = cars_data.get_car(car_id)
    except RuntimeError:
        cars_data.load()
        car = cars_data.get_car(car_id)
    if car is None:
        raise KeyError(f"Неизвестная машина car_id={car_id!r}")
    return car


def _car_model(car_id: int) -> CarModel:
    car = _get_car(car_id)
    s = car["specs"]
    return CarModel(
        car_id=car_id,
        mass=float(s["mass_kg"]),
        cx=float(s["cx"]),
        area=float(rc.CAR_FRONTAL_AREA.get(car_id, rc.DEFAULT_FRONTAL_AREA_M2)),
        vmax=float(s["vmax_kmh"]) / 3.6,
        power_hp=float(s["power_hp"]),
        t0_100=float(s["t0_100_s"]),
    )


def _power_w(model: CarModel, bonus: float) -> float:
    """Мощность в Вт с учётом бонуса номера."""
    return model.power_hp * (1.0 + max(0.0, bonus)) * rc.HP_TO_W


# ------------------------------------------------------------------ интегратор

def _simulate(mass, cx, area, vmax, power_w, k, *,
              speed_marks=(), dist_mark=None, t_max=rc.SIM_T_MAX,
              record=False, stop_at_steady=False):
    """Интегрирует разгон с места (полунеявный Эйлер, шаг rc.SIM_DT).

    speed_marks — отметки скорости в м/с по возрастанию (время достижения);
    dist_mark — отметка дистанции в м (время и скорость на ней);
    record — сохранять расстояние и скорость на каждом шаге (для таймлайна);
    stop_at_steady — остановиться, когда ускорение почти нулевое (расчёт максималки).
    Остановка и без этого: как только достигнуты все запрошенные отметки.

    Возвращает словарь: marks (список времён, None если не достигнута), dist_t, dist_v,
    v_end, v_peak, x_end, t_end, rec_x, rec_v (индекс i = момент i*dt)."""
    dt = rc.SIM_DT
    fmax = rc.TRACTION_MU * mass * rc.GRAVITY          # предел по сцеплению
    roll = rc.ROLLING_RESISTANCE * mass * rc.GRAVITY   # сила качения
    drag_c = 0.5 * rc.AIR_DENSITY * cx * area          # воздух: drag_c * v²
    kp = k * power_w
    inv_vmax = 1.0 / vmax
    lim_pow = rc.LIMITER_POWER
    v_min = rc.V_MIN_DRIVE

    n_marks = len(speed_marks)
    marks_t = [None] * n_marks
    next_mark = 0
    dist_t = dist_v = None
    want_dist = dist_mark is not None

    v = x = v_peak = 0.0
    a = 0.0
    n = 0
    n_max = int(t_max / dt)
    rec_x = [0.0] if record else None
    rec_v = [0.0] if record else None
    do_stop_marks = n_marks > 0 or want_dist

    while n < n_max:
        drive = kp / (v if v > v_min else v_min)
        if drive > fmax:
            drive = fmax
        lim = 1.0 - (v * inv_vmax) ** lim_pow
        f = drive * lim if lim > 0.0 else 0.0
        a = (f - drag_c * v * v - roll) / mass
        v_new = v + a * dt
        if v_new < 0.0:
            v_new = 0.0
        if v_new > vmax:          # страховка от численного перелёта
            v_new = vmax
        x_new = x + v_new * dt
        t = n * dt

        while next_mark < n_marks and v < speed_marks[next_mark] <= v_new:
            frac = (speed_marks[next_mark] - v) / (v_new - v)
            marks_t[next_mark] = t + dt * frac
            next_mark += 1
        if want_dist and dist_t is None and x_new >= dist_mark:
            frac = (dist_mark - x) / (x_new - x)
            dist_t = t + dt * frac
            dist_v = v + (v_new - v) * frac

        v, x = v_new, x_new
        if v > v_peak:
            v_peak = v
        n += 1
        if record:
            rec_x.append(x)
            rec_v.append(v)

        if do_stop_marks and next_mark >= n_marks and (not want_dist or dist_t is not None):
            break
        if stop_at_steady and v > 1.0 and abs(a) < 1e-3:
            break

    return {
        "marks": marks_t, "dist_t": dist_t, "dist_v": dist_v,
        "v_end": v, "v_peak": v_peak, "x_end": x, "t_end": n * dt,
        "rec_x": rec_x, "rec_v": rec_v,
    }


# ------------------------------------------------------------------ калибровка k

_K_CACHE: dict[int, float] = {}
_K_LOCK = threading.Lock()


def _t0_100(model: CarModel, k: float, bonus: float = 0.0) -> float:
    res = _simulate(model.mass, model.cx, model.area, model.vmax,
                    _power_w(model, bonus), k, speed_marks=(SPEED_100_MS,))
    t = res["marks"][0]
    return math.inf if t is None else t


def _calibrate(model: CarModel) -> float:
    """Бисекцией подбирает k, при котором 0-100 (без бонуса) = табличному."""
    target = model.t0_100
    lo, hi = rc.CALIB_K_LO, rc.CALIB_K_HI
    if _t0_100(model, hi) > target:
        log.warning("Машина %s: табличное 0-100 = %.2f с недостижимо даже при k=%.1f "
                    "(упираемся в сцепление/vmax), берём k=%.1f", model.car_id, target, hi, hi)
        return hi
    if _t0_100(model, lo) <= target:
        log.warning("Машина %s: даже при k=%.2f модель быстрее таблицы, берём k=%.2f",
                    model.car_id, lo, lo)
        return lo
    for _ in range(rc.CALIB_ITERATIONS):
        mid = 0.5 * (lo + hi)
        if _t0_100(model, mid) > target:   # слишком медленно -> k больше
            lo = mid
        else:
            hi = mid
    k = 0.5 * (lo + hi)
    if not rc.K_WARN_MIN <= k <= rc.K_WARN_MAX:
        log.warning("Машина %s: коэффициент k=%.3f вне диапазона %.1f-%.1f "
                    "(проверьте данные каталога)", model.car_id, k, rc.K_WARN_MIN, rc.K_WARN_MAX)
    return k


def get_k(car_id: int) -> float:
    """Откалиброванный k машины (считается один раз, дальше из кэша)."""
    k = _K_CACHE.get(car_id)
    if k is not None:
        return k
    with _K_LOCK:
        k = _K_CACHE.get(car_id)
        if k is None:
            k = _calibrate(_car_model(car_id))
            _K_CACHE[car_id] = k
    return k


def calibrate_all() -> dict[int, float]:
    """Калибрует все машины каталога (можно вызвать при старте, чтобы первый заезд не ждал)."""
    cars = _all_car_ids()
    return {cid: get_k(cid) for cid in cars}


def _all_car_ids() -> list[int]:
    try:
        cars = cars_data.all_cars()
    except RuntimeError:
        cars_data.load()
        cars = cars_data.all_cars()
    return [c["car_id"] for c in cars]


def reset_cache() -> None:
    """Сбросить кэш k (нужно тестам, если поменяли константы или каталог)."""
    with _K_LOCK:
        _K_CACHE.clear()


# ------------------------------------------------------------------ публичный интерфейс

def plate_bonus(rarity) -> float:
    """Доля прибавки к мощности за номер (0.0 .. 0.07). rarity может быть None (нет номера)."""
    if rarity is None:
        return rc.PLATE_POWER_BONUS[None]
    key = str(rarity).strip().lower()
    if key in rc.PLATE_POWER_BONUS:
        return rc.PLATE_POWER_BONUS[key]
    log.warning("Неизвестная редкость номера %r, бонус 0", rarity)
    return 0.0


def car_preview(car_id: int, bonus: float = 0.0) -> dict:
    """Расчёт без случайности: {power_hp_eff, t0_100, t_dist, speed_dist_kmh}."""
    model = _car_model(car_id)
    k = get_k(car_id)
    res = _simulate(model.mass, model.cx, model.area, model.vmax,
                    _power_w(model, bonus), k,
                    speed_marks=(SPEED_100_MS,), dist_mark=rc.DUEL_DISTANCE_M)
    if res["dist_t"] is None or res["marks"][0] is None:
        raise RuntimeError(f"Машина {car_id}: модель не дошла до финиша/100 км/ч за {rc.SIM_T_MAX} с")
    return {
        "power_hp_eff": round(model.power_hp * (1.0 + max(0.0, bonus)), 1),
        "t0_100": round(res["marks"][0], 3),
        "t_dist": round(res["dist_t"], 3),
        "speed_dist_kmh": round(res["dist_v"] * 3.6, 1),
    }


def _run_car(car_id: int, bonus: float, luck: float) -> dict:
    """Один заезд на дистанцию с записью каждого шага (реакцию добавляет вызывающий)."""
    model = _car_model(car_id)
    k = get_k(car_id) * luck
    res = _simulate(model.mass, model.cx, model.area, model.vmax,
                    _power_w(model, bonus), k,
                    speed_marks=(SPEED_100_MS,), dist_mark=rc.DUEL_DISTANCE_M, record=True)
    if res["dist_t"] is None:
        raise RuntimeError(f"Машина {car_id}: модель не дошла до финиша за {rc.SIM_T_MAX} с")
    return res


def _timeline_point(res: dict, tau: float) -> tuple[float, float]:
    """(дистанция м, скорость м/с) через tau секунд после старта машины (реакция уже вычтена)."""
    if tau <= 0.0:
        return 0.0, 0.0
    if tau >= res["dist_t"]:
        return rc.DUEL_DISTANCE_M, res["dist_v"]       # финишировала: стоит на линии
    pos = tau / rc.SIM_DT
    i = int(pos)
    frac = pos - i
    rx, rv = res["rec_x"], res["rec_v"]
    d = rx[i] + (rx[i + 1] - rx[i]) * frac
    s = rv[i] + (rv[i + 1] - rv[i]) * frac
    return min(d, rc.DUEL_DISTANCE_M), s


def run_duel(car_a_id: int, bonus_a: float, car_b_id: int, bonus_b: float, seed) -> dict:
    """Дуэль двух машин. Вся случайность — только через random.Random(seed).

    Порядок выборки (зафиксирован, чтобы результат был воспроизводим):
    реакция A, реакция B, удача A, удача B.
    time — время заезда без реакции, total = reaction + time; побеждает меньший total
    (при абсолютно равном total победа у "a")."""
    rng = random.Random(seed)
    react_a = max(0.0, rng.gauss(rc.REACTION_MEAN_S, rc.REACTION_SIGMA_S))
    react_b = max(0.0, rng.gauss(rc.REACTION_MEAN_S, rc.REACTION_SIGMA_S))
    luck_a = rng.uniform(rc.LUCK_MIN, rc.LUCK_MAX)
    luck_b = rng.uniform(rc.LUCK_MIN, rc.LUCK_MAX)

    ra = _run_car(car_a_id, bonus_a, luck_a)
    rb = _run_car(car_b_id, bonus_b, luck_b)
    total_a = react_a + ra["dist_t"]
    total_b = react_b + rb["dist_t"]

    # Таймлайн: общие часы гонки, идёт до финиша самой медленной (с запасом до шага 0.1 с)
    step = rc.TIMELINE_DT
    t_end = max(total_a, total_b)
    n_pts = int(math.ceil(t_end / step - 1e-9)) + 1
    a_dist, a_speed, b_dist, b_speed = [], [], [], []
    for i in range(n_pts):
        t = i * step
        da, sa = _timeline_point(ra, t - react_a)
        db, sb = _timeline_point(rb, t - react_b)
        a_dist.append(round(da, 2))
        a_speed.append(round(sa * 3.6, 1))
        b_dist.append(round(db, 2))
        b_speed.append(round(sb * 3.6, 1))

    def side(res, react, total):
        return {
            "time": round(res["dist_t"], 3),
            "reaction": round(react, 3),
            "total": round(total, 3),
            "speed_kmh": round(res["dist_v"] * 3.6, 1),
            "t0_100": None if res["marks"][0] is None else round(res["marks"][0], 3),
        }

    return {
        "winner": "a" if total_a <= total_b else "b",
        "a": side(ra, react_a, total_a),
        "b": side(rb, react_b, total_b),
        "timeline": {"dt": step, "a_dist": a_dist, "a_speed": a_speed,
                     "b_dist": b_dist, "b_speed": b_speed},
    }
