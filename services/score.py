"""Очки коллекции игрока: users.score (сумма очков по ВСЕМ его номерам, включая
выставленные на рынок) и users.plates_count (сколько номеров всего).

recalc_score(user_id) считает значения заново из коллекции plates, поэтому её безопасно
вызывать сколько угодно раз: результат всегда соответствует текущему складу.
Вызывать ПОСЛЕ изменения склада и лучше ПОСЛЕ фиксации транзакции (не внутри неё):
прокрутка, покупка/продажа (оба участника), крафт, апгрейд. user_id — telegram_id,
тот же, что хранится в plates.owner_id.

Заодно функция сбрасывает «номер для топа» (users.featured), если номера больше нет
у игрока (продан или сожжён)."""
import logging

import game_config as gc
from db import get_plates, get_users

log = logging.getLogger("nomer-club.score")


def score_from_counts(counts: dict[str, int]) -> int:
    """Чистая функция: {редкость: сколько номеров} -> очки коллекции."""
    return sum(gc.SCORE_POINTS.get(r, 0) * n for r, n in counts.items())


async def _collection(user_id: int, session=None) -> tuple[int, int]:
    """(очки, количество номеров) по текущему складу."""
    counts: dict[str, int] = {}
    async for row in get_plates().aggregate(
            [{"$match": {"owner_id": user_id}},
             {"$group": {"_id": "$rarity", "n": {"$sum": 1}}}], session=session):
        counts[row["_id"]] = row["n"]
    return score_from_counts(counts), sum(counts.values())


async def recalc_score(user_id: int, session=None) -> dict | None:
    """Пересчитывает и сохраняет score и plates_count. Возвращает
    {"score", "plates_count"} или None, если профиля нет. Бросает исключения БД."""
    users, plates = get_users(), get_plates()
    result = None
    for _ in range(3):
        score, count = await _collection(user_id, session)

        user = await users.find_one({"telegram_id": user_id}, {"featured": 1}, session=session)
        if user is None:
            return None
        upd: dict = {"$set": {"score": score, "plates_count": count}}
        feat = user.get("featured")
        if feat and not await plates.find_one(
                {"owner_id": user_id, "country": feat.get("country"), "key": feat.get("key")},
                {"_id": 1}, session=session):
            upd["$unset"] = {"featured": ""}  # номер продан или сожжён
        await users.update_one({"telegram_id": user_id}, upd, session=session)
        result = {"score": score, "plates_count": count}

        # Проверка: если склад изменился во время расчёта (параллельная операция),
        # пересчитываем ещё раз, чтобы не оставить устаревшее значение
        if await _collection(user_id, session) == (score, count):
            break
    return result


async def safe_recalc_score(user_id: int) -> None:
    """Как recalc_score, но не бросает исключений (ошибка только в лог): к этому моменту
    сама операция уже выполнена, и сбой пересчёта не должен ломать ответ игроку."""
    try:
        await recalc_score(user_id)
    except Exception:
        log.exception("Не удалось пересчитать очки коллекции пользователя %s", user_id)
