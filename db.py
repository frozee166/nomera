"""Подключение к MongoDB Atlas (motor) и доступ к коллекциям users, plates, plate_reservations,
transactions, daily_tasks, pending_refs, listings, sales, favorites, upgrade_log, garage, duels,
trades, blocks, dm_threads, dm_messages, reports, admin_log, history_events, likes, car_listings,
chat_messages и admin_settings (шаг 23).
get_client() нужен рынку: сделки выполняются в транзакциях (client.start_session)."""
import logging
from datetime import datetime, timezone

from motor.motor_asyncio import (
    AsyncIOMotorClient,
    AsyncIOMotorCollection,
    AsyncIOMotorDatabase,
)

import chat_config as cc
import config
import dm_config as dc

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
    # Pending и выдача временно резервируют ключ, чтобы он не попал одновременно в склад.
    await _db.plate_reservations.create_index([("country", 1), ("key", 1)], unique=True)
    await _db.plate_reservations.create_index("expires_at", expireAfterSeconds=0)
    # Выборки склада с фильтром по редкости
    await _db.plates.create_index([("owner_id", 1), ("rarity", 1), ("created_at", -1)])
    # Основная сортировка склада: самые редкие первыми, затем новые
    await _db.plates.create_index(
        [("owner_id", 1), ("rarity_rank", -1), ("created_at", -1), ("_id", -1)])
    # Склад с закреплёнными номерами (шаг 16): закреплённые первыми (pinned_at, новые выше),
    # остальные в прежнем порядке. У незакреплённых поля нет: при сортировке по убыванию они ниже
    await _db.plates.create_index(
        [("owner_id", 1), ("pinned_at", -1), ("rarity_rank", -1), ("created_at", -1), ("_id", -1)])
    # Номера игрока в профиле, сортировка «По лайкам» (шаг 17): закреплённые первыми, затем
    # больше лайков. Поле likes есть только при likes > 0 (при нуле удаляется), поэтому номера
    # без лайков одинаково ниже, а внутри них — прежний порядок по редкости
    await _db.plates.create_index(
        [("owner_id", 1), ("pinned_at", -1), ("likes", -1), ("rarity_rank", -1),
         ("created_at", -1), ("_id", -1)])
    # Лайки (шаг 17): один лайк игрока на цель (уникально); очистка и проверки по цели.
    # kind: "player" (target — Telegram ID строкой) или "plate" (target — «страна:ключ»)
    await _db.likes.create_index([("user_id", 1), ("kind", 1), ("target", 1)], unique=True)
    await _db.likes.create_index([("kind", 1), ("target", 1)])

    # Журнал операций: история пользователя, новые записи первыми
    await _db.transactions.create_index([("user_id", 1), ("created_at", -1)])
    # Ежедневные задания: одна запись на пользователя в день
    await _db.daily_tasks.create_index([("user_id", 1), ("day", 1)], unique=True)
    # Рефералка: приглашение живёт до регистрации; одна запись на человека, старые удаляются сами
    await _db.pending_refs.create_index("telegram_id", unique=True)
    await _db.pending_refs.create_index("created_at", expireAfterSeconds=30 * 24 * 3600)
    # Список приглашённых пользователем (sparse: индекс только у тех, кого кто-то пригласил)
    await _db.users.create_index("referrer_id", sparse=True)

    # --- Рынок номеров ---
    # Лента объявлений: новые первыми
    await _db.listings.create_index([("status", 1), ("created_at", -1)])
    # Сортировка «по редкости» (затем дешёвые) и по цене
    await _db.listings.create_index([("status", 1), ("rarity_rank", -1), ("price", 1)])
    await _db.listings.create_index([("status", 1), ("price", 1)])
    # Мои объявления
    await _db.listings.create_index([("seller_id", 1), ("status", 1)])
    # Один номер не может быть выставлен дважды: уникальность только среди АКТИВНЫХ объявлений
    await _db.listings.create_index(
        [("plate_id", 1)], unique=True, partialFilterExpression={"status": "active"})
    # --- Рынок машин (шаг 18Б): отдельная коллекция car_listings ---
    # Одна машина (uid) не может быть выставлена дважды: уникальность среди АКТИВНЫХ лотов
    await _db.car_listings.create_index(
        [("uid", 1)], unique=True, partialFilterExpression={"status": "active"})
    await _db.car_listings.create_index([("status", 1), ("created_at", -1)])
    await _db.car_listings.create_index([("status", 1), ("tier", -1), ("price", 1)])
    await _db.car_listings.create_index([("status", 1), ("price", 1)])
    await _db.car_listings.create_index([("seller_id", 1), ("status", 1), ("created_at", -1)])
    await _db.car_listings.create_index([("buyer_id", 1), ("closed_at", -1)])
    # История продаж: общая и личные
    await _db.sales.create_index([("sold_at", -1)])
    await _db.sales.create_index([("seller_id", 1), ("sold_at", -1)])
    await _db.sales.create_index([("buyer_id", 1), ("sold_at", -1)])
    # Избранное хранится по номеру (страна + key), поэтому переживает перевыставление
    await _db.favorites.create_index(
        [("user_id", 1), ("country", 1), ("key", 1)], unique=True)
    # --- Топ ---
    # Рейтинги игроков: значение по убыванию, при равенстве раньше зарегистрировавшийся выше
    await _db.users.create_index([("score", -1), ("created_at", 1), ("_id", 1)])
    await _db.users.create_index([("laurels", -1), ("created_at", 1), ("_id", 1)])
    await _db.users.create_index([("total_spins", -1), ("created_at", 1), ("_id", 1)])
    # Топ номеров: самые редкие в игре (без owner_id, в отличие от индексов склада)
    await _db.plates.create_index([("rarity_rank", -1), ("created_at", -1), ("_id", -1)])

    # --- Апгрейдер ---
    # Лог запусков: разбор жалоб и подсчёт лимита запусков за час
    await _db.upgrade_log.create_index([("user_id", 1), ("created_at", -1)])

    # --- Машины и гараж ---
    # Одна машина каждой модели на игрока (страхует покупку при параллельных запросах)
    await _db.garage.create_index([("user_id", 1), ("car_id", 1)], unique=True)
    # Мои машины (формально покрыт индексом выше как префиксом, но индекс запрошен явно)
    await _db.garage.create_index([("user_id", 1)])
    # Публичный id экземпляра машины (шаг 18А, services/car_items). Уникален только там, где
    # поле есть (строка): старые записи без uid не конфликтуют, при запуске им выдаётся uid
    await _db.garage.create_index(
        "uid", unique=True, name="uid_unique_str", partialFilterExpression={"uid": {"$type": "string"}})
    # Машины игрока (шаг 18А): закреплённые первыми (pinned_at, новые выше), затем новые покупки.
    # У незакреплённых поля нет: при сортировке по убыванию они ниже
    await _db.garage.create_index([("user_id", 1), ("pinned_at", -1), ("bought_at", -1), ("_id", -1)])
    # Номера, стоящие на машинах. sparse: у остальных номеров поля нет. При снятии номера
    # поле удаляется ($unset), а не обнуляется, чтобы индекс не раздувался
    await _db.plates.create_index([("installed_on", 1)], sparse=True)
    # --- Дуэли ---
    # История игрока: как атакующего и как защитника, новые первыми.
    # (у дуэлей с ботами defender_id = null, они просто лежат в этом индексе под null)
    await _db.duels.create_index([("attacker_id", 1), ("created_at", -1)])
    await _db.duels.create_index([("defender_id", 1), ("created_at", -1)])
    # Топ по дуэлям: победы, затем доля побед (поле duel_winrate есть только у игравших)
    await _db.users.create_index(
        [("duel_wins", -1), ("duel_winrate", -1), ("created_at", 1), ("_id", 1)])
    # --- Тестовая админка ---
    # Журнал действий админа: кто и когда, новые первыми
    await _db.admin_log.create_index([("tg_id", 1), ("created_at", -1)])
    # --- Обмены номерами ---
    # Входящие и исходящие предложения игрока, новые первыми (фильтр по статусу)
    await _db.trades.create_index([("to_id", 1), ("status", 1), ("created_at", -1)])
    await _db.trades.create_index([("from_id", 1), ("status", 1), ("created_at", -1)])
    # Истечение срока
    await _db.trades.create_index([("expires_at", 1)])
    # Суточный лимит отправителя (day = timeutil.moscow_day на момент создания)
    await _db.trades.create_index([("from_id", 1), ("day", 1)])
    # Одинаковое предложение между теми же игроками не может быть активным дважды (защита от гонки)
    await _db.trades.create_index(
        [("offer_key", 1)], unique=True, partialFilterExpression={"status": "pending"})
    # Блокировки игроков
    await _db.blocks.create_index([("blocker_id", 1), ("blocked_id", 1)], unique=True)
    await _db.blocks.create_index([("blocked_id", 1)])
    # Личные диалоги: одна отсортированная пара пользователей
    await _db.dm_threads.create_index([("user_lo", 1), ("user_hi", 1)], unique=True)
    await _db.dm_threads.create_index([("user_lo", 1), ("last_at", -1)])
    await _db.dm_threads.create_index([("user_hi", 1), ("last_at", -1)])
    # Сообщения и автоматическое удаление через 90 дней
    await _db.dm_messages.create_index([("thread_id", 1), ("created_at", -1)])
    await _db.dm_messages.create_index([("from_id", 1), ("created_at", -1)])
    # Шаг 21: повтор отправки с тем же client_id не создаёт второе сообщение
    await _db.dm_messages.create_index(
        [("from_id", 1), ("client_id", 1)], unique=True,
        partialFilterExpression={"client_id": {"$type": "string"}})
    await _db.dm_messages.create_index(
        "created_at", expireAfterSeconds=dc.DM_TTL_DAYS * 24 * 3600)
    # Общий чат (шаг 23): лента комнаты, сообщения игрока, client_id против дублей, TTL 7 дней
    await _db.chat_messages.create_index([("room", 1), ("created_at", -1), ("_id", -1)])
    await _db.chat_messages.create_index([("from_id", 1), ("created_at", -1), ("_id", -1)])
    await _db.chat_messages.create_index(
        [("from_id", 1), ("client_id", 1)], unique=True,
        partialFilterExpression={"client_id": {"$type": "string"}})
    await _db.chat_messages.create_index(
        "created_at", expireAfterSeconds=cc.CHAT_TTL_DAYS * 24 * 3600)
    # Жалобы на сообщения чата: одна жалоба репортёра на одно сообщение
    await _db.reports.create_index([("reporter_id", 1), ("message_id", 1)],
                                   partialFilterExpression={"message_id": {"$type": "objectId"}})
    # Жалобы для очереди модерации и истории репортёра
    await _db.reports.create_index([("status", 1), ("created_at", -1)])
    await _db.reports.create_index([("reporter_id", 1), ("created_at", -1)])
    await _db.reports.create_index([("reporter_id", 1), ("day", 1)])
    # Журнал событий (шаг 13Б): история номера/машины, история игрока, ключ против дублей
    await _db.history_events.create_index([("object_keys", 1), ("created_at", -1), ("_id", -1)])
    await _db.history_events.create_index([("actors", 1), ("created_at", -1), ("_id", -1)])
    # Уникален только там, где поле есть (строка): события без dedup_key не конфликтуют
    await _db.history_events.create_index(
        "dedup_key", unique=True, name="dedup_key_unique_str",
        partialFilterExpression={"dedup_key": {"$type": "string"}})
    # Косметика (шаг 20): инвентарь игрока, один предмет — одна запись
    await _db.user_cosmetics.create_index([("user_id", 1), ("item_id", 1)], unique=True)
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


def get_plate_reservations() -> AsyncIOMotorCollection:
    """Временные уникальные резервации номера; pending резервации живут до claim/замены."""
    if _db is None:
        raise RuntimeError("База данных ещё не инициализирована")
    return _db.plate_reservations


def get_history_events() -> AsyncIOMotorCollection:
    """Журнал событий смены владельца номеров и машин (шаг 13Б, services/history.py)."""
    if _db is None:
        raise RuntimeError("База данных ещё не инициализирована")
    return _db.history_events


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


def get_client() -> AsyncIOMotorClient:
    """Клиент Mongo. Нужен для транзакций: async with await get_client().start_session()."""
    if _client is None:
        raise RuntimeError("База данных ещё не инициализирована")
    return _client


def get_listings() -> AsyncIOMotorCollection:
    """Объявления рынка."""
    if _db is None:
        raise RuntimeError("База данных ещё не инициализирована")
    return _db.listings


def get_car_listings() -> AsyncIOMotorCollection:
    """Лоты рынка машин (шаг 18Б): {uid, garage_id, car_id, title, tier, seller_id, price, status, ...}."""
    if _db is None:
        raise RuntimeError("База данных ещё не инициализирована")
    return _db.car_listings


def get_sales() -> AsyncIOMotorCollection:
    """Завершённые продажи на рынке."""
    if _db is None:
        raise RuntimeError("База данных ещё не инициализирована")
    return _db.sales


def get_favorites() -> AsyncIOMotorCollection:
    """Избранные номера игроков."""
    if _db is None:
        raise RuntimeError("База данных ещё не инициализирована")
    return _db.favorites


def get_upgrade_log() -> AsyncIOMotorCollection:
    """Журнал запусков Апгрейдера (для разбора жалоб)."""
    if _db is None:
        raise RuntimeError("База данных ещё не инициализирована")
    return _db.upgrade_log


def get_user_cosmetics() -> AsyncIOMotorCollection:
    """Инвентарь косметики (шаг 20): {user_id, item_id, acquired_at, source}."""
    if _db is None:
        raise RuntimeError("База данных ещё не инициализирована")
    return _db.user_cosmetics


def get_garage() -> AsyncIOMotorCollection:
    """Гараж: машины игроков (user_id, car_id, plate_id, price_paid, bought_at)."""
    if _db is None:
        raise RuntimeError("База данных ещё не инициализирована")
    return _db.garage


def get_duels() -> AsyncIOMotorCollection:
    """Дуэли: одна запись на заезд (атакующий, защитник или бот, результат, seed)."""
    if _db is None:
        raise RuntimeError("База данных ещё не инициализирована")
    return _db.duels


def get_trades() -> AsyncIOMotorCollection:
    """Обмены номерами между игроками (from_id, to_id, give, want, лавры, статус, срок)."""
    if _db is None:
        raise RuntimeError("База данных ещё не инициализирована")
    return _db.trades


def get_admin_log() -> AsyncIOMotorCollection:
    """Журнал действий тестовой админки (tg_id, action, payload, created_at)."""
    if _db is None:
        raise RuntimeError("База данных ещё не инициализирована")
    return _db.admin_log


def get_likes() -> AsyncIOMotorCollection:
    """Лайки игроков и номеров (шаг 17): user_id, kind, target, created_at."""
    if _db is None:
        raise RuntimeError("База данных ещё не инициализирована")
    return _db.likes


def get_blocks() -> AsyncIOMotorCollection:
    """Блокировки (blocker_id, blocked_id — Telegram ID)."""
    if _db is None:
        raise RuntimeError("База данных ещё не инициализирована")
    return _db.blocks


def get_dm_threads() -> AsyncIOMotorCollection:
    """Диалоги личных сообщений."""
    if _db is None:
        raise RuntimeError("База данных ещё не инициализирована")
    return _db.dm_threads


def get_dm_messages() -> AsyncIOMotorCollection:
    """Сообщения личных диалогов."""
    if _db is None:
        raise RuntimeError("База данных ещё не инициализирована")
    return _db.dm_messages


def get_reports() -> AsyncIOMotorCollection:
    """Жалобы игроков и снимки жалуемых диалогов."""
    if _db is None:
        raise RuntimeError("База данных ещё не инициализирована")
    return _db.reports


def get_chat_messages() -> AsyncIOMotorCollection:
    """Сообщения общего чата (шаг 23): room, from_id, text, created_at, client_id, deleted_*."""
    if _db is None:
        raise RuntimeError("База данных ещё не инициализирована")
    return _db.chat_messages


def get_admin_settings() -> AsyncIOMotorCollection:
    """Настройки, которые админ меняет без деплоя (шаг 23: документ _id="chat")."""
    if _db is None:
        raise RuntimeError("База данных ещё не инициализирована")
    return _db.admin_settings


def make_transaction_doc(user_id: int, type_: str, laurels: int = 0, xp: int = 0,
                         meta: dict | None = None) -> dict:
    """Документ журнала операций. Вынесен отдельно, чтобы рынок мог записать его
    ВНУТРИ транзакции покупки (log_transaction глотает ошибки и для этого не подходит)."""
    return {
        "user_id": user_id,
        "type": type_,
        "laurels": laurels,   # может быть отрицательным (списание)
        "xp": xp,
        "meta": meta or {},
        "created_at": datetime.now(timezone.utc),
    }


async def log_transaction(user_id: int, type_: str, laurels: int = 0, xp: int = 0,
                          meta: dict | None = None) -> bool:
    """Пишет запись в журнал. Не бросает исключений: к этому моменту награда уже выдана,
    и сбой журнала не должен ломать ответ игроку (ошибка попадёт в лог)."""
    recorded = False
    try:
        await get_transactions().insert_one(
            make_transaction_doc(user_id, type_, laurels, xp, meta))
        recorded = True
    except Exception:
        log.exception("Не удалось записать операцию %s для пользователя %s", type_, user_id)
    if laurels:
        # Эта точка покрывает награды, которые уже записываются через общий журнал.
        # Транзакционные маршруты с inline journal insert публикуют после commit отдельно.
        try:
            from services.realtime import publish_balance
            await publish_balance(user_id, type_)
        except Exception:
            log.exception("Не удалось опубликовать изменение баланса пользователя %s", user_id)
    return recorded


async def close() -> None:
    """Закрываем соединение при остановке сервиса."""
    if _client is not None:
        _client.close()
