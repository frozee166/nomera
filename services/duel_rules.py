"""Чистая логика дуэлей (шаг 7А.2): БЕЗ базы данных, FastAPI и случайности «внутри».
Всё, что нужно роуту для решений, вынесено сюда, чтобы тестироваться отдельно.
Случайность (rng) приходит снаружи: в бою это secrets.SystemRandom()."""
from __future__ import annotations

import math
import time
import zlib
from collections import deque

import duel_config as dc


# ------------------------------------------------------------------ награды

def calc_rewards(won: bool, is_bot: bool) -> tuple[int, int]:
    """(лавры, XP) атакующему. Против бота лавры за победу умножаются на
    DUEL_BOT_REWARD_MULT (округление .5 вверх); поражение и XP от бота не зависят."""
    if won:
        laurels = dc.DUEL_WIN_LAURELS
        if is_bot:
            laurels = int(math.floor(laurels * dc.DUEL_BOT_REWARD_MULT + 0.5))
        return laurels, dc.DUEL_WIN_XP
    return dc.DUEL_LOSE_LAURELS, dc.DUEL_LOSE_XP


def calc_winrate(wins: int, losses: int) -> float:
    """Доля побед 0..1 (для рейтинга); без дуэлей 0."""
    total = (wins or 0) + (losses or 0)
    return round((wins or 0) / total, 6) if total > 0 else 0.0


# ------------------------------------------------------------------ дневной лимит

def attacks_used(user: dict | None, today: str) -> int:
    """Сколько атак сделано сегодня. Если день в профиле другой (или полей нет, как у
    старых игроков), счётчик считается нулевым: он сбросится при первой же атаке."""
    user = user or {}
    if user.get("duel_day") != today:
        return 0
    return int(user.get("duel_attacks_today") or 0)


def attacks_left(user: dict | None, today: str, limit: int = dc.DUEL_DAILY_LIMIT) -> int:
    return max(0, limit - attacks_used(user, today))


def can_attack(user: dict | None, today: str, limit: int = dc.DUEL_DAILY_LIMIT) -> bool:
    return attacks_left(user, today, limit) > 0


# ------------------------------------------------------------------ подбор

def tier_in_range(my_tier: int, other_tier: int, rng: int = dc.DUEL_TIER_RANGE) -> bool:
    return abs(my_tier - other_tier) <= rng


def filter_by_tier(my_tier: int, candidates: list[dict], rng: int = dc.DUEL_TIER_RANGE) -> list[dict]:
    """Оставляет кандидатов, у которых candidate["tier"] в пределах ±rng от my_tier."""
    return [c for c in candidates if tier_in_range(my_tier, c["tier"], rng)]


def default_defense_car(owned: list[dict]) -> int | None:
    """Машина по умолчанию: максимальная power_hp; при равенстве выше tier, затем меньший car_id.
    owned: [{"car_id", "power_hp", "tier"}, ...]."""
    if not owned:
        return None
    best = max(owned, key=lambda c: (c["power_hp"], c["tier"], -c["car_id"]))
    return best["car_id"]


def choose_defense_car(duel_car_id: int | None, owned: list[dict]) -> int | None:
    """Защитная машина: заданная игроком, если она ещё в гараже; иначе самая мощная.
    Нет машин вообще: None (игрок в подборе не участвует)."""
    if duel_car_id is not None and any(c["car_id"] == duel_car_id for c in owned):
        return duel_car_id
    return default_defense_car(owned)


def pick_bot_car(my_tier: int, cars: list[dict], rng, tier_range: int = dc.DUEL_TIER_RANGE) -> dict:
    """Случайная машина бота с tier в том же диапазоне; если таких нет, из всего каталога."""
    pool = filter_by_tier(my_tier, cars, tier_range) or list(cars)
    return rng.choice(pool)


def bot_avatar(name: str, avatars: tuple) -> str:
    """Аватарка бота: зависит только от имени, поэтому у «Лёхи» она всегда одна и та же."""
    return avatars[zlib.crc32(name.encode("utf-8")) % len(avatars)]


def bot_level(my_level: int, rng, spread: int = dc.DUEL_BOT_LEVEL_SPREAD) -> int:
    return max(1, rng.randint(my_level - spread, my_level + spread))


# ------------------------------------------------------------------ антифарм

class SlidingWindowLimiter:
    """Не более `limit` событий на ключ за `window` секунд (в памяти процесса).
    clock подменяется в тестах."""

    def __init__(self, limit: int, window: float, clock=time.monotonic):
        self.limit, self.window, self.clock = limit, window, clock
        self._hits: dict = {}

    def try_acquire(self, key) -> bool:
        now = self.clock()
        q = self._hits.setdefault(key, deque())
        while q and now - q[0] >= self.window:
            q.popleft()
        if len(q) >= self.limit:
            return False
        q.append(now)
        if len(self._hits) > 5000:   # чистим давно неактивных, чтобы словарь не рос
            for k in [k for k, d in self._hits.items() if not d or now - d[-1] >= self.window]:
                self._hits.pop(k, None)
        return True
