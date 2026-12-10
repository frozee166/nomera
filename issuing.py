"""Общая выдача номеров и мелкие помощники для транзакций.
Используется прокрутками (spin.py), Мастерской и дальше Апгрейдером.

issue_plate умеет работать в двух режимах:
  * без session — как раньше в прокрутках: insert, при DuplicateKeyError повтор;
  * с session (внутри транзакции) — сначала проверяем, свободен ли ключ, потому что
    DuplicateKeyError внутри транзакции прерывает её целиком. Если гонка всё же случилась,
    ошибка уходит наверх, и вызывающий код повторяет всю транзакцию."""
import asyncio
import random
import logging
from datetime import datetime, timedelta, timezone

from pymongo.errors import DuplicateKeyError
from pymongo.read_concern import ReadConcern
from pymongo.write_concern import WriteConcern

import game_config as gc
import rarity as rr
import region_rules
from db import get_client, get_plate_reservations, get_plates, get_users

_rng = random.SystemRandom()
log = logging.getLogger("nomer-club.issuing")


# ---------- Транзакции ----------
async def run_tx(callback):
    """Выполняет callback(session) в транзакции (повторяет при временных конфликтах).
    Колбэк может быть выполнен повторно, поэтому внутри только операции с БД."""
    async with await get_client().start_session() as session:
        return await session.with_transaction(
            callback,
            read_concern=ReadConcern("snapshot"),
            write_concern=WriteConcern("majority"),
        )


# ---------- Публичный id номера ----------
def public_plate_id(doc: dict) -> str:
    """Стабильный публичный id для клиента: «страна:ключ». Внутренний _id не раскрываем."""
    return f"{doc['country']}:{doc['key']}"


def parse_public_plate_id(value) -> tuple[str, str]:
    """«RU:A777AA77» -> ("RU", "A777AA77"). Неверный формат -> ValueError."""
    if not isinstance(value, str) or ":" not in value:
        raise ValueError("Некорректный номер.")
    country, _, key = value.partition(":")
    country = country.strip().upper()
    key = rr.normalize_text(key)
    if country not in rr.COUNTRIES or not key:
        raise ValueError("Некорректный номер.")
    return country, key


def public_plate(doc: dict) -> dict:
    """Номер для клиента (без _id и owner_id)."""
    return {"id": public_plate_id(doc), "display": doc["display"], "country": doc["country"],
            "rarity": doc["rarity"], "region": doc.get("region")}


# ---------- Генерация с заданным регионом ----------
def region_supports(country: str, rarity: str, region: str) -> bool:
    """Можно ли получить номер этой редкости с этим регионом (правило в region_rules)."""
    return region_rules.region_supports(country, rarity, region)


def generate_plate(country: str, rarity: str, region: str | None = None) -> dict:
    """Как rr.generate, но с фиксированным регионом (region=None — регион случайный).
    Возвращает {"text", "key", "region", "display"}. Нельзя -> ValueError."""
    if region is None:
        return rr.generate(country, rarity)
    cls = rr._region_class(country, region)
    templates = [t for t in rr._templates(country, rarity) if t[2] == cls]
    if not templates:
        raise ValueError("Для этого региона нельзя получить номер такой редкости.")
    pools = rr._DIGIT_POOLS[rr.COUNTRIES[country]["digits"]]
    for _ in range(100):
        dcls, lcls, _rcls = _rng.choice(templates)
        digits = _rng.choice(pools[dcls])
        letters = rr._gen_letters(country, lcls)
        display, text = rr._format(country, letters, digits, region)
        if rr.classify(country, display) == rarity:  # страховка от ошибки в шаблоне
            return {"text": text, "key": rr.normalize_key(country, text),
                    "region": region, "display": display}
    raise RuntimeError(f"Не удалось сгенерировать номер {country}/{rarity}/{region}")


# ---------- Выдача ----------
async def issue_plate(country: str, rarity: str, owner_id: int, source: str = "spin",
                      region: str | None = None, session=None) -> dict:
    """Генерирует и сохраняет один номер. При коллизии: до SAME_RARITY_RETRIES попыток
    той же редкости, потом редкость понижается на ступень. Если регион задан и для сниженной
    редкости он не подходит, дальше регион выбирается случайно.
    Возвращает сохранённый документ (с _id). Реальная редкость может быть ниже запрошенной."""
    plates = get_plates()
    reservations = get_plate_reservations()
    current, cur_region = rarity, region
    while True:
        for _ in range(gc.SAME_RARITY_RETRIES):
            g = generate_plate(country, current, cur_region)
            key_filter = {"country": country, "key": g["key"]}
            if await plates.find_one(key_filter, {"_id": 1}, session=session):
                continue
            if await reservations.find_one(key_filter, {"_id": 1}, session=session):
                continue  # ключ уже занят, пробуем другой
            doc = {
                "country": country, "key": g["key"], "display": g["display"], "region": g["region"],
                "rarity": current, "rarity_rank": rr.RARITY_RANK[current],
                "owner_id": owner_id, "created_at": datetime.now(timezone.utc), "source": source,
                "listed": False,
            }
            reservation = {
                **key_filter,
                "owner_id": owner_id,
                "kind": "issue",
                "expires_at": datetime.now(timezone.utc) + timedelta(minutes=5),
            }
            try:
                await reservations.insert_one(reservation, session=session)
            except DuplicateKeyError:
                if session is not None:
                    raise  # внутри транзакции повторять нельзя: пусть повторит вызывающий
                continue
            if session is not None:
                # Резервация и вставка номера фиксируются атомарно вместе с внешней транзакцией.
                await plates.insert_one(doc, session=session)
                await reservations.delete_one({"_id": reservation["_id"]}, session=session)
                return doc
            try:
                await plates.insert_one(doc)  # добавит в doc поле _id
            except DuplicateKeyError:
                await reservations.delete_one({"_id": reservation["_id"]})
                continue
            except Exception:
                try:
                    await reservations.delete_one({"_id": reservation["_id"]})
                except Exception:
                    log.exception("Не удалось удалить временную резервацию номера %s:%s", country, g["key"])
                raise
            try:
                await reservations.delete_one({"_id": reservation["_id"]})
            except Exception:
                # Успешная выдача уже записана; TTL очистит временную резервацию после сбоя.
                log.exception("Не удалось удалить временную резервацию номера %s:%s", country, g["key"])
            return doc
        lower = rr.downgrade(current)
        if lower is None:
            raise RuntimeError(f"Не удалось выдать номер {country}/{rarity}")
        current = lower
        if cur_region is not None and not region_supports(country, lower, cur_region):
            cur_region = None


async def generate_pending_plate(country: str, rarity: str, region: str | None = None,
                                 timing=None) -> dict:
    """Готовит уникальную карточку без выдачи в склад; её ключ резервируется при сохранении pending.

    region — выбранный игроком код (вариант A, шаг 12А): редкость уже выпала и не меняется.
    Регион применяется, только если он совместим с редкостью (`region_supports`); иначе
    (например, common + столичный/красивый) номер получает случайный регион, как при region=None.
    Если при коллизии редкость понизилась и регион перестал подходить, он тоже сбрасывается.
    В результат добавлено `region_applied` — реально ли применён выбранный регион.
    timing — необязательный services.timing.Stages: считает обращения к базе (этап «gen»).
    Шаг 18Г: проверки «нет в plates» и «нет в резервациях» идут параллельно (обе только читают;
    окончательно уникальность всё равно держат уникальные индексы при записи)."""
    plates, reservations = get_plates(), get_plate_reservations()
    current = rarity
    cur_region = region if region is not None and region_supports(country, rarity, region) else None
    while True:
        for _ in range(gc.SAME_RARITY_RETRIES):
            generated = generate_plate(country, current, cur_region)
            flt = {"country": country, "key": generated["key"]}
            in_plates, reserved = await asyncio.gather(
                plates.find_one(flt, {"_id": 1}), reservations.find_one(flt, {"_id": 1}))
            if timing is not None:
                timing.db("gen", 2)
            if in_plates or reserved:
                continue
            return {
                **generated,
                "country": country,
                "rarity": current,
                "rarity_rank": rr.RARITY_RANK[current],
                "region_applied": cur_region is not None,
            }
        lower = rr.downgrade(current)
        if lower is None:
            raise RuntimeError(f"Не удалось зарезервировать номер {country}/{rarity}")
        current = lower
        if cur_region is not None and not region_supports(country, lower, cur_region):
            cur_region = None
