"""Чистая физическая модель заезда (шаг 7А.1): без базы, роутов и фронтенда.

Идея (7А.3): тяговая сила F = min(mu*m*g, k(v)*P/max(v, 2)) * limiter(v), сопротивление —
воздух + качение. Коэффициент мощности зависит от скорости:
    k(v) = k_low + (k_high - k_low) * smoothstep(clamp((v - V_BLEND0)/(V_BLEND1 - V_BLEND0), 0, 1))
k_low подбирается бисекцией по табличному 0-100 км/ч (до 100 км/ч k_high не влияет).
k_high — бисекцией по табличному 0-200 км/ч, а если 0-200 нет — аналитически из условия,
что на каталожной максималке мощности хватает на сопротивление с запасом 4%.
Ограничитель максималки: limiter(v) = clamp((vmax - v)/(TAPER_FRAC*vmax), 0, 1).
Всё считается ОДИН РАЗ на машину (без бонуса номера и без реакции) и кэшируется как пара (k_low, k_high).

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
    t0_200: float | None   # табличное 0-200, с (None, если нет)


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
        t0_200=None if s.get("t0_200_s") is None else float(s["t0_200_s"]),
    )


def _power_w(model: CarModel, bonus: float) -> float:
    """Мощность в Вт с учётом бонуса номера."""
    return model.power_hp * (1.0 + max(0.0, bonus)) * rc.HP_TO_W


# ------------------------------------------------------------------ интегратор

def _simulate(mass, cx, area, vmax, power_w, k_low, k_high=None, *,
              speed_marks=(), dist_mark=None, t_max=rc.SIM_T_MAX,
              record=False, stop_at_steady=False):
    """Интегрирует разгон с места (полунеявный Эйлер, шаг rc.SIM_DT).

    k_low, k_high — коэффициенты мощности до/после зоны смешивания (k_high=None -> равен k_low);
    speed_marks — отметки скорости в м/с по возрастанию (время достижения);
    dist_mark — отметка дистанции в м (время и скорость на ней);
    record — сохранять расстояние и скорость на каждом шаге (для таймлайна);
    stop_at_steady — остановиться, когда ускорение почти нулевое (расчёт максималки).
    Остановка и без этого: как только достигнуты все запрошенные отметки.

    Возвращает словарь: marks (список времён, None если не достигнута), dist_t, dist_v,
    v_end, v_peak, x_end, t_end, rec_x, rec_v (индекс i = момент i*dt)."""
    if k_high is None:
        k_high = k_low
    dt = rc.SIM_DT
    fmax = rc.TRACTION_MU * mass * rc.GRAVITY          # предел по сцеплению
    roll = rc.ROLLING_RESISTANCE * mass * rc.GRAVITY   # сила качения
    drag_c = 0.5 * rc.AIR_DENSITY * cx * area          # воздух: drag_c * v²
    v_min = rc.V_MIN_DRIVE
    b0 = rc.V_BLEND0_KMH / 3.6
    inv_blend = 1.0 / ((rc.V_BLEND1_KMH - rc.V_BLEND0_KMH) / 3.6)
    dk = (k_high - k_low) * power_w                    # прибавка к k*P по smoothstep
    kp_low = k_low * power_w
    inv_taper = 1.0 / (rc.TAPER_FRAC * vmax)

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
        # k(v)*P: плавный переход k_low -> k_high между V_BLEND0 и V_BLEND1 (smoothstep)
        if v <= b0:
            kp = kp_low
        else:
            xs = (v - b0) * inv_blend
            if xs > 1.0:
                xs = 1.0
            kp = kp_low + dk * xs * xs * (3.0 - 2.0 * xs)
        drive = kp / (v if v > v_min else v_min)
        if drive > fmax:
            drive = fmax
        # ограничитель: линейное сужение тяги в последних TAPER_FRAC скорости
        lim = (vmax - v) * inv_taper
        if lim > 1.0:
            lim = 1.0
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


def simulate_car(model: CarModel, k_low: float, k_high: float, bonus: float = 0.0, **kw) -> dict:
    """Обёртка над _simulate для машины каталога (нужна таблице и тестам)."""
    return _simulate(model.mass, model.cx, model.area, model.vmax,
                     _power_w(model, bonus), k_low, k_high, **kw)


def steady_speed_ms(model: CarModel, k_low: float, k_high: float, bonus: float = 0.0) -> float:
    """Моделированная максималка, м/с: разгоняем до установившейся скорости."""
    r = simulate_car(model, k_low, k_high, bonus, t_max=rc.STEADY_T_MAX, stop_at_steady=True)
    return r["v_end"]


# ------------------------------------------------------------------ калибровка (k_low, k_high)

_K_CACHE: dict[int, tuple[float, float]] = {}
_K_LOCK = threading.Lock()


def _t_mark(model: CarModel, k_low: float, k_high: float, speed_ms: float) -> float:
    res = simulate_car(model, k_low, k_high, speed_marks=(speed_ms,), stop_at_steady=True)
    t = res["marks"][0]
    return math.inf if t is None else t


def _t0_100(model: CarModel, k: float, bonus: float = 0.0) -> float:
    # до 100 км/ч k_high не влияет
    res = simulate_car(model, k, k, bonus, speed_marks=(SPEED_100_MS,))
    t = res["marks"][0]
    return math.inf if t is None else t


def _calibrate_low(model: CarModel) -> float:
    """Бисекцией подбирает k_low, при котором 0-100 (без бонуса) = табличному."""
    target = model.t0_100
    lo, hi = rc.CALIB_K_LO, rc.CALIB_K_HI
    if _t0_100(model, hi) > target:
        log.warning("Машина %s: табличное 0-100 = %.2f с недостижимо даже при k_low=%.1f "
                    "(упираемся в сцепление/vmax), берём k_low=%.1f", model.car_id, target, hi, hi)
        return hi
    if _t0_100(model, lo) <= target:
        log.warning("Машина %s: даже при k_low=%.2f модель быстрее таблицы, берём k_low=%.2f",
                    model.car_id, lo, lo)
        return lo
    for _ in range(rc.CALIB_ITERATIONS):
        mid = 0.5 * (lo + hi)
        if _t0_100(model, mid) > target:   # слишком медленно -> k больше
            lo = mid
        else:
            hi = mid
    return 0.5 * (lo + hi)


def _k_high_analytic(model: CarModel, k_low: float) -> float:
    """Нет 0-200: k_high из баланса сил на каталожной максималке (запас 4%)."""
    v = model.vmax
    p_need = (0.5 * rc.AIR_DENSITY * model.cx * model.area * v ** 3
              + rc.ROLLING_RESISTANCE * model.mass * rc.GRAVITY * v)
    return max(k_low, rc.K_HIGH_ANALYTIC_MARGIN * p_need / _power_w(model, 0.0))


def _calibrate_high(model: CarModel, k_low: float) -> float:
    """k_high: по табличному 0-200 (бисекцией) или аналитически, если 0-200 нет."""
    if model.t0_200 is None:
        return _k_high_analytic(model, k_low)
    target = model.t0_200
    lo, hi = k_low, rc.K_HIGH_SEARCH_MAX
    if _t_mark(model, k_low, hi, SPEED_200_MS) > target:
        log.warning("Машина %s: табличное 0-200 = %.1f с недостижимо даже при k_high=%.1f, "
                    "берём k_high=%.1f", model.car_id, target, hi, hi)
        return hi
    if _t_mark(model, k_low, lo, SPEED_200_MS) <= target:
        log.warning("Машина %s: при k_high=k_low=%.3f модель уже быстрее таблицы 0-200, "
                    "берём k_high=k_low", model.car_id, lo)
        return lo
    for _ in range(rc.CALIB_ITERATIONS):
        mid = 0.5 * (lo + hi)
        if _t_mark(model, k_low, mid, SPEED_200_MS) > target:   # медленно -> k_high больше
            lo = mid
        else:
            hi = mid
    return 0.5 * (lo + hi)


def _calibrate(model: CarModel) -> tuple[float, float]:
    """Считает (k_low, k_high) машины и пишет предупреждения (не ошибки) в лог."""
    k_low = _calibrate_low(model)
    k_high = _calibrate_high(model, k_low)
    if not rc.K_WARN_MIN <= k_low <= rc.K_WARN_MAX:
        log.warning("Машина %s: k_low=%.3f вне диапазона %.1f-%.1f (проверьте данные каталога)",
                    model.car_id, k_low, rc.K_WARN_MIN, rc.K_WARN_MAX)
    if not rc.K_WARN_MIN <= k_high <= rc.K_WARN_MAX:
        log.warning("Машина %s: k_high=%.3f вне диапазона %.1f-%.1f (проверьте данные каталога)",
                    model.car_id, k_high, rc.K_WARN_MIN, rc.K_WARN_MAX)
    v_sim = steady_speed_ms(model, k_low, k_high)
    diff = abs(v_sim - model.vmax) / model.vmax
    if diff > rc.VMAX_WARN_TOL:
        log.warning("Машина %s: моделированная максималка %.1f км/ч отличается от каталожной "
                    "%.1f км/ч на %.1f%%", model.car_id, v_sim * 3.6, model.vmax * 3.6, diff * 100)
    return k_low, k_high


def get_ks(car_id: int) -> tuple[float, float]:
    """Откалиброванные (k_low, k_high) машины (считаются один раз, дальше из кэша)."""
    ks = _K_CACHE.get(car_id)
    if ks is not None:
        return ks
    with _K_LOCK:
        ks = _K_CACHE.get(car_id)
        if ks is None:
            ks = _calibrate(_car_model(car_id))
            _K_CACHE[car_id] = ks
    return ks


def get_k(car_id: int) -> float:
    """Совместимость со старым кодом: k_low (калиброванный по 0-100)."""
    return get_ks(car_id)[0]


def calibrate_all() -> dict[int, tuple[float, float]]:
    """Калибрует все машины каталога (можно вызвать при старте, чтобы первый заезд не ждал)."""
    return {cid: get_ks(cid) for cid in _all_car_ids()}


def _all_car_ids() -> list[int]:
    try:
        cars = cars_data.all_cars()
    except RuntimeError:
        cars_data.load()
        cars = cars_data.all_cars()
    return [c["car_id"] for c in cars]


def reset_cache() -> None:
    """Сбросить кэш (k_low, k_high) (нужно тестам, если поменяли константы или каталог)."""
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
    k_low, k_high = get_ks(car_id)
    res = _simulate(model.mass, model.cx, model.area, model.vmax,
                    _power_w(model, bonus), k_low, k_high,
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
    k_low, k_high = get_ks(car_id)
    # «удача» множит оба коэффициента
    res = _simulate(model.mass, model.cx, model.area, model.vmax,
                    _power_w(model, bonus), k_low * luck, k_high * luck,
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
