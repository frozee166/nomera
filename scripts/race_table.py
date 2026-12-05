"""Таблица для проверки глазами: табличные и моделированные показатели всех машин.

Запуск из корня проекта: python scripts/race_table.py
Колонка «!» — отметка, если 0-100 расходится с таблицей больше чем на 2% или k вне 0.4-2.0.
Бонус номера не применяется (чистая машина). Прочерк «—» = значения нет или не достигнуто.
"""
import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import cars_data  # noqa: E402
import race_config as rc  # noqa: E402
from services import race  # noqa: E402

TOL = 0.02


def fmt(x, nd=1):
    return "—" if x is None else f"{x:.{nd}f}"


def main() -> int:
    logging.basicConfig(level=logging.WARNING, format="ПРЕДУПРЕЖДЕНИЕ: %(message)s")
    cars_data.load()
    cars = cars_data.all_cars()

    head = ("id", "Машина", "0-100 таб", "0-100 мод", "0-200 таб", "0-200 мод",
            "vmax кат", "vmax мод", "402м, с", "v фин", "k", "!")
    widths = (3, 34, 9, 9, 9, 9, 8, 8, 7, 6, 6, 2)
    line = " ".join(h.ljust(w) if i == 1 else h.rjust(w) for i, (h, w) in enumerate(zip(head, widths)))
    print(line)
    print("-" * len(line))

    flagged = 0
    for car in cars:
        cid = car["car_id"]
        s = car["specs"]
        m = race._car_model(cid)
        k = race.get_k(cid)
        pw = race._power_w(m, 0.0)

        prev = race.car_preview(cid, 0.0)
        # разгон до 100 и 200 км/ч
        r = race._simulate(m.mass, m.cx, m.area, m.vmax, pw, k,
                           speed_marks=(race.SPEED_100_MS, race.SPEED_200_MS), t_max=rc.SIM_T_MAX)
        t100, t200 = r["marks"]
        # максималка: разгоняем до установившейся скорости
        rs = race._simulate(m.mass, m.cx, m.area, m.vmax, pw, k,
                            t_max=rc.STEADY_T_MAX, stop_at_steady=True)
        vmax_sim = rs["v_end"] * 3.6

        bad = (t100 is None or abs(t100 - s["t0_100_s"]) / s["t0_100_s"] > TOL
               or not rc.K_WARN_MIN <= k <= rc.K_WARN_MAX)
        flagged += bad
        row = (str(cid), car["title"][:34], fmt(s["t0_100_s"], 2), fmt(t100, 2),
               fmt(s["t0_200_s"], 1), fmt(t200, 1), fmt(s["vmax_kmh"], 0), fmt(vmax_sim, 1),
               fmt(prev["t_dist"], 2), fmt(prev["speed_dist_kmh"], 0), fmt(k, 3), "!" if bad else "")
        print(" ".join(c.ljust(w) if i == 1 else c.rjust(w) for i, (c, w) in enumerate(zip(row, widths))))

    print(f"\nМашин: {len(cars)}, с отметкой «!»: {flagged}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
