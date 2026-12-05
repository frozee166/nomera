"""Таблица для проверки глазами: табличные и моделированные показатели всех машин.

Запуск из корня проекта: python scripts/race_table.py
Колонка «метка»: «!» — 0-100 расходится с таблицей больше чем на 2% или 0-200 (где есть) больше чем на 3%;
«~» — моделированная максималка расходится с каталожной больше чем на 5%.
Бонус номера не применяется (чистая машина). Прочерк «—» = значения нет или не достигнуто.
"""
import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import cars_data  # noqa: E402
import race_config as rc  # noqa: E402
from services import race  # noqa: E402


def fmt(x, nd=1):
    return "—" if x is None else f"{x:.{nd}f}"


def _off(sim, table, tol) -> bool:
    """Расхождение больше допуска (или значение не получено)."""
    return sim is None or abs(sim - table) / table > tol


def main() -> int:
    logging.basicConfig(level=logging.WARNING, format="ПРЕДУПРЕЖДЕНИЕ: %(message)s")
    cars_data.load()
    cars = cars_data.all_cars()

    head = ("id", "Машина", "0-100 таб", "0-100 мод", "0-200 таб", "0-200 мод",
            "vmax кат", "vmax мод", "402м, с", "v фин", "k_low", "k_high", "метка")
    widths = (3, 34, 9, 9, 9, 9, 8, 8, 7, 6, 6, 6, 5)
    line = " ".join(h.ljust(w) if i == 1 else h.rjust(w) for i, (h, w) in enumerate(zip(head, widths)))
    print(line)
    print("-" * len(line))

    n_bad = n_vmax = 0
    for car in cars:
        cid = car["car_id"]
        s = car["specs"]
        m = race._car_model(cid)
        k_low, k_high = race.get_ks(cid)

        prev = race.car_preview(cid, 0.0)
        # разгон до 100 и 200 км/ч (без бонуса; до 200 считаем только если машина доезжает)
        r = race.simulate_car(m, k_low, k_high, speed_marks=(race.SPEED_100_MS, race.SPEED_200_MS),
                              t_max=rc.STEADY_T_MAX, stop_at_steady=True)
        t100, t200 = r["marks"]
        vmax_sim = race.steady_speed_ms(m, k_low, k_high) * 3.6

        bad = _off(t100, s["t0_100_s"], rc.TOL_0_100)
        if s["t0_200_s"] is not None:
            bad = bad or _off(t200, s["t0_200_s"], rc.TOL_0_200)
        low_vmax = abs(vmax_sim - s["vmax_kmh"]) / s["vmax_kmh"] > rc.VMAX_WARN_TOL
        n_bad += bad
        n_vmax += low_vmax
        mark = ("!" if bad else "") + ("~" if low_vmax else "")
        row = (str(cid), car["title"][:34], fmt(s["t0_100_s"], 2), fmt(t100, 2),
               fmt(s["t0_200_s"], 1), fmt(t200, 1), fmt(s["vmax_kmh"], 0), fmt(vmax_sim, 1),
               fmt(prev["t_dist"], 2), fmt(prev["speed_dist_kmh"], 0),
               fmt(k_low, 3), fmt(k_high, 3), mark)
        print(" ".join(c.ljust(w) if i == 1 else c.rjust(w) for i, (c, w) in enumerate(zip(row, widths))))

    print(f"\nМашин: {len(cars)}, с «!» (0-100/0-200 мимо таблицы): {n_bad}, "
          f"с «~» (максималка мимо каталога >5%): {n_vmax}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
