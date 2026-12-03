"""Подключение к MongoDB Atlas (motor) и доступ к коллекциям users, plates,
transactions, daily_tasks и pending_refs."""
import logging
from datetime import datetime, timezone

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

    # Журнал операций: история пользователя, новые записи первыми
    await _db.transactions.create_index([("user_id", 1), ("created_at", -1)])
    # Ежедневные задания: одна запись на пользователя в день
    await _db.daily_tasks.create_index([("user_id", 1), ("day", 1)], unique=True)
    # Рефералка: приглашение живёт до регистрации; одна запись на человека, старые удаляются сами
    await _db.pending_refs.create_index("telegram_id", unique=True)
    await _db.pending_refs.create_index("created_at", expireAfterSeconds=30 * 24 * 3600)
    # Список приглашённых пользователем (sparse: индекс только у тех, кого кто-то пригласил)
    await _db.users.create_index("referrer_id", sparse=True)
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


def get_transactions() -> AsyncIOMotorCollection:
    """Журнал операций (выдачи и списания лавров и XP)."""
    if _db is None:
        raise RuntimeError("База данных ещё не инициализирована")
    return _db.transactions


def get_daily_tasks() -> AsyncIOMotorCollection:
    """Прогресс ежедневных заданий."""
    if _db is None:
        raise RuntimeError("База данных ещё не инициализирована")
    return _db.daily_tasks


def get_pending_refs() -> AsyncIOMotorCollection:
    """Приглашения, ожидающие регистрации (telegram_id -> referrer_id)."""
    if _db is None:
        raise RuntimeError("База данных ещё не инициализирована")
    return _db.pending_refs


async def log_transaction(user_id: int, type_: str, laurels: int = 0, xp: int = 0,
                          meta: dict | None = None) -> bool:
    """Пишет запись в журнал. Не бросает исключений: к этому моменту награда уже выдана,
    и сбой журнала не должен ломать ответ игроку (ошибка попадёт в лог)."""
    try:
        await get_transactions().insert_one({
            "user_id": user_id,
            "type": type_,
            "laurels": laurels,   # может быть отрицательным (списание)
            "xp": xp,
            "meta": meta or {},
            "created_at": datetime.now(timezone.utc),
        })
        return True
    except Exception:
        log.exception("Не удалось записать операцию %s для пользователя %s", type_, user_id)
        return False


async def close() -> None:
    """Закрываем соединение при остановке сервиса."""
    if _client is not None:
        _client.close()
