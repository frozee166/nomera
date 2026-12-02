"""Подключение к MongoDB Atlas (motor) и доступ к коллекциям users и plates."""
import logging

from motor.motor_asyncio import (
    AsyncIOMotorClient,
    AsyncIOMotorCollection,
    AsyncIOMotorDatabase,
)

import config

log = logging.getLogger("nomer-club.db")

_client: AsyncIOMotorClient | None = None
_db: AsyncIOMotorDatabase | None = None


async def connect() -> None:
    """Открываем соединение и создаём индексы (безопасно вызывать при каждом старте)."""
    global _client, _db
    # tz_aware=True — даты из Mongo приходят с часовым поясом UTC
    _client = AsyncIOMotorClient(
        config.MONGO_URI,
        tz_aware=True,
        serverSelectionTimeoutMS=10_000,
    )
    _db = _client[config.DB_NAME]

    # Один Telegram-аккаунт — один профиль
    await _db.users.create_index("telegram_id", unique=True)
    # Уникальность ника без учёта регистра: храним нижний регистр в отдельном поле
    await _db.users.create_index("nickname_lower", unique=True)

    # Номера: один номер страны существует в единственном экземпляре (у одного владельца)
    await _db.plates.create_index([("country", 1), ("key", 1)], unique=True)
    # Выборки склада с фильтром по редкости
    await _db.plates.create_index([("owner_id", 1), ("rarity", 1), ("created_at", -1)])
    # Основная сортировка склада: самые редкие первыми, затем новые
    await _db.plates.create_index(
        [("owner_id", 1), ("rarity_rank", -1), ("created_at", -1), ("_id", -1)])
    log.info("MongoDB подключена, индексы готовы")


def get_users() -> AsyncIOMotorCollection:
    """Коллекция пользователей."""
    if _db is None:
        raise RuntimeError("База данных ещё не инициализирована")
    return _db.users


def get_plates() -> AsyncIOMotorCollection:
    """Коллекция номеров."""
    if _db is None:
        raise RuntimeError("База данных ещё не инициализирована")
    return _db.plates


async def close() -> None:
    """Закрываем соединение при остановке сервиса."""
    if _client is not None:
        _client.close()
