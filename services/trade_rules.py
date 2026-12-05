"""Чистые правила обменов номерами (шаг 8А): без базы и FastAPI, поэтому легко тестируются
(tests/test_trade_rules.py). Все числа берутся из trade_config.

Номера в предложении хранятся в КАНОНИЧЕСКОМ порядке (сортировка пар (страна, ключ)):
так два одинаковых предложения всегда дают один и тот же offer_key."""
from datetime import datetime, timedelta, timezone
from typing import Callable, NamedTuple

import trade_config as tc

STATUS_RU = {
    "pending": "ожидает ответа", "accepted": "принято", "declined": "отклонено",
    "cancelled": "отозвано", "expired": "просрочено", "failed": "не состоялось",
}


class TradeError(ValueError):
    """Предложение не прошло проверку; текст понятен игроку."""


class Offer(NamedTuple):
    give: list          # [(страна, ключ)] номера отправителя, отсортированы
    want: list          # [(страна, ключ)] номера получателя, отсортированы
    give_laurels: int
    want_laurels: int


def plate_pid(pair: tuple) -> str:
    """Пара (страна, ключ) -> публичный id «страна:ключ»."""
    return f"{pair[0]}:{pair[1]}"


def parse_laurels(value, label: str) -> int:
    """Лавры из запроса: целое от 0 до TRADE_MAX_LAURELS. None = 0. bool, строки, дроби отклоняем."""
    err = TradeError(f"{label}: целое число от 0 до {tc.TRADE_MAX_LAURELS} лавров.")
    if value is None:
        return 0
    if isinstance(value, bool):
        raise err
    if isinstance(value, float):
        if not value.is_integer():
            raise err
        value = int(value)
    if not isinstance(value, int) or not 0 <= value <= tc.TRADE_MAX_LAURELS:
        raise err
    return value


def parse_plate_list(ids, label: str, parse: Callable) -> list:
    """Список публичных id -> отсортированные пары. parse = issuing.parse_public_plate_id
    (бросает ValueError). Дубликаты и превышение лимита -> TradeError."""
    if ids is None:
        ids = []
    if not isinstance(ids, (list, tuple)):
        raise TradeError(f"{label}: ожидался список номеров.")
    if len(ids) > tc.TRADE_MAX_PLATES:
        raise TradeError(f"{label}: не больше {tc.TRADE_MAX_PLATES} номеров.")
    pairs = []
    for pid in ids:
        try:
            pairs.append(tuple(parse(pid)))
        except ValueError:
            raise TradeError(f"{label}: некорректный номер.")
    if len(set(pairs)) != len(pairs):
        raise TradeError(f"{label}: каждый номер можно указать только один раз.")
    return sorted(pairs)


def validate_offer(from_id: int, to_id: int, give, want, give_laurels, want_laurels,
                   parse: Callable) -> Offer:
    """Полная проверка предложения (без базы). Возвращает Offer или бросает TradeError."""
    if from_id == to_id:
        raise TradeError("Нельзя предложить обмен самому себе.")
    g = parse_plate_list(give, "Ваши номера", parse)
    w = parse_plate_list(want, "Номера соперника", parse)
    gl = parse_laurels(give_laurels, "Ваши лавры")
    wl = parse_laurels(want_laurels, "Лавры соперника")
    if set(g) & set(w):
        raise TradeError("Один и тот же номер нельзя указать с обеих сторон.")
    if not g and not w:
        # пусто или лавры за лавры: хотя бы с одной стороны должен быть номер
        raise TradeError("В обмене должен быть хотя бы один номер. Лавры за лавры обменивать нельзя.")
    return Offer(g, w, gl, wl)


def offer_key(from_id: int, to_id: int, offer: Offer) -> str:
    """Отпечаток предложения: одинаковые предложения между теми же игроками дают один ключ."""
    return "|".join((
        f"{from_id}>{to_id}",
        ",".join(plate_pid(p) for p in offer.give), str(offer.give_laurels),
        ",".join(plate_pid(p) for p in offer.want), str(offer.want_laurels),
    ))


def calc_expires_at(now: datetime) -> datetime:
    return now + timedelta(hours=tc.TRADE_TTL_HOURS)


def _aware(dt: datetime) -> datetime:
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt


def is_expired(expires_at: datetime, now: datetime) -> bool:
    """Срок вышел, как только now достиг expires_at."""
    return _aware(now) >= _aware(expires_at)


def effective_status(status: str, expires_at: datetime, now: datetime) -> str:
    """Статус для клиента: просроченное pending показываем как expired."""
    if status == tc.STATUS_PENDING and is_expired(expires_at, now):
        return "expired"
    return status


def check_limits(active_out: int, created_today: int) -> None:
    """Лимиты отправителя: активные исходящие и созданные за сутки."""
    if active_out >= tc.TRADE_MAX_ACTIVE_OUT:
        raise TradeError(f"Слишком много активных предложений (максимум {tc.TRADE_MAX_ACTIVE_OUT}). "
                         f"Отзовите лишние или дождитесь ответа.")
    if created_today >= tc.TRADE_DAILY_LIMIT:
        raise TradeError(f"Суточный лимит предложений исчерпан (максимум {tc.TRADE_DAILY_LIMIT}).")
