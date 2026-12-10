"""Лёгкий замер времени запроса по этапам (шаг 18Г): одна строка INFO на запрос.

    t = Stages("spin")
    ...; t.lap("load")           # время с прошлой отметки уходит в этап «load»
    t.db("load")                 # +1 обращение к базе в этапе «load»
    t.done(log, "ok")            # spin total=812ms load=95(db=1) gen=180(db=2) ... status=ok

В строке только этапы, миллисекунды, число обращений к базе и итог: без Telegram ID, номеров
и других данных игрока. Повторный done() ничего не пишет."""
import time

__all__ = ["Stages"]


class Stages:
    def __init__(self, name: str):
        self.name = name
        self.t0 = self._t = time.perf_counter()
        self.ms: dict[str, float] = {}
        self.ops: dict[str, int] = {}
        self.extra: dict[str, object] = {}
        self._done = False

    def lap(self, stage: str) -> None:
        now = time.perf_counter()
        self.ms[stage] = self.ms.get(stage, 0.0) + (now - self._t) * 1000
        self._t = now

    def db(self, stage: str, n: int = 1) -> None:
        self.ops[stage] = self.ops.get(stage, 0) + n

    def note(self, key: str, value) -> None:
        self.extra[key] = value

    def line(self, status: str) -> str:
        total = (time.perf_counter() - self.t0) * 1000
        parts = [f"{self.name} total={total:.0f}ms"]
        for stage in dict.fromkeys([*self.ms, *self.ops]):
            ms = f"{self.ms.get(stage, 0.0):.0f}"
            parts.append(f"{stage}={ms}(db={self.ops[stage]})" if stage in self.ops else f"{stage}={ms}")
        parts += [f"{k}={v}" for k, v in self.extra.items()]
        parts.append(f"status={status}")
        return " ".join(parts)

    def done(self, logger, status: str) -> None:
        if self._done:
            return
        self._done = True
        logger.info("%s", self.line(status))
