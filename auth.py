"""Проверка Telegram initData по официальной схеме (HMAC-SHA256).

Документация: https://core.telegram.org/bots/webapps#validating-data-received-via-the-mini-app
Фронтенд шлёт заголовок:  Authorization: tma <initData>
"""
import hashlib
import hmac
import json
import time
from urllib.parse import parse_qsl

from fastapi import Header, HTTPException

import config

# initData считается устаревшей через 24 часа
MAX_AUTH_AGE_SECONDS = 24 * 60 * 60
# Допуск на рассинхрон часов, если auth_date «из будущего»
CLOCK_SKEW_SECONDS = 5 * 60


def _unauthorized(message: str) -> HTTPException:
    return HTTPException(status_code=401, detail=message)


def validate_init_data(init_data: str) -> dict:
    """Проверяет подпись и свежесть initData. Возвращает данные Telegram-пользователя."""
    if not init_data:
        raise _unauthorized("Нет данных авторизации. Откройте приложение через Telegram.")

    # 1. Разбираем строку запроса (значения автоматически декодируются)
    try:
        pairs = dict(parse_qsl(init_data, keep_blank_values=True, strict_parsing=True))
    except ValueError:
        raise _unauthorized("Некорректные данные авторизации.")

    # 2. Вынимаем hash — он не входит в проверяемую строку
    received_hash = pairs.pop("hash", None)
    if not received_hash:
        raise _unauthorized("Некорректные данные авторизации.")

    # 3. data_check_string: пары key=value, отсортированные по ключу, через \n
    data_check_string = "\n".join(f"{key}={value}" for key, value in sorted(pairs.items()))

    # 4. secret_key = HMAC_SHA256(key="WebAppData", msg=BOT_TOKEN)
    secret_key = hmac.new(b"WebAppData", config.BOT_TOKEN.encode(), hashlib.sha256).digest()
    expected_hash = hmac.new(secret_key, data_check_string.encode(), hashlib.sha256).hexdigest()

    # 5. Сравнение за постоянное время (через bytes, чтобы не падать на нелатинице)
    if not hmac.compare_digest(expected_hash.encode(), received_hash.encode()):
        raise _unauthorized("Подпись Telegram не прошла проверку.")

    # 6. Свежесть: auth_date не старше 24 часов
    try:
        auth_date = int(pairs.get("auth_date", "0"))
    except ValueError:
        raise _unauthorized("Некорректные данные авторизации.")
    age = time.time() - auth_date
    if age > MAX_AUTH_AGE_SECONDS or age < -CLOCK_SKEW_SECONDS:
        raise _unauthorized("Сессия устарела. Закройте и снова откройте приложение.")

    # 7. Достаём пользователя
    try:
        user = json.loads(pairs.get("user", ""))
    except (json.JSONDecodeError, TypeError):
        raise _unauthorized("Не удалось определить пользователя Telegram.")
    if not isinstance(user, dict) or not isinstance(user.get("id"), int):
        raise _unauthorized("Не удалось определить пользователя Telegram.")

    return user


async def get_current_user(authorization: str | None = Header(default=None)) -> dict:
    """Зависимость FastAPI: возвращает проверенные данные пользователя Telegram.

    Это именно данные из Telegram (id, username, first_name...), а не профиль из БД:
    профиля может ещё не быть — его создаёт /api/register.
    """
    if not authorization:
        raise _unauthorized("Нет данных авторизации. Откройте приложение через Telegram.")

    scheme, _, payload = authorization.partition(" ")
    init_data = payload if scheme.lower() == "tma" else authorization
    return validate_init_data(init_data.strip())
