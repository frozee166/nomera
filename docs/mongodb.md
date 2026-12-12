# MongoDB: коллекции и индексы

[← AGENTS.md](../AGENTS.md)

`db.connect()` в `db.py` создаёт используемые приложением индексы при запуске. Основные коллекции и подтверждённые индексы:

- `users`: уникальные `telegram_id` и `nickname_lower`; sparse `referrer_id`; рейтинги `(score, created_at, _id)`, `(laurels, created_at, _id)`, `(total_spins, created_at, _id)` и `(duel_wins, duel_winrate, created_at, _id)`.
- `plates`: уникальная пара `(country, key)`; складские выборки по `(owner_id, rarity, created_at)` и `(owner_id, rarity_rank, created_at, _id)`; глобальный топ по `(rarity_rank, created_at, _id)`; sparse `installed_on`. `owner_id` — Telegram ID. Публичный id — `country:key`, внутренний Mongo `_id` наружу не отдаётся.
- `plate_reservations`: уникальная пара `(country, key)` защищает выпавший pending от параллельной выдачи. Pending-резервация хранится без `expires_at` и удаляется только при claim или замене; краткоживущая резервация обычной выдачи имеет `expires_at` и TTL на этом поле.
- `transactions`: `(user_id, created_at)` для истории; общий helper документа/записи в `db.py`.
- `daily_tasks`: уникальные `(user_id, day)`.
- `pending_refs`: уникальный `telegram_id`, TTL по `created_at` на 30 дней.
- `listings`: выборки по статусу/дате, статусу/редкости/цене, статусу/цене и seller/status; частично уникальный `plate_id` только при `status="active"`.
- `sales`: по дате, продавцу/дате, покупателю/дате.
- `favorites`: уникальные `(user_id, country, key)`.
- `upgrade_log`: `(user_id, created_at)`.
- `garage`: уникальные `(user_id, car_id)` и `(user_id)`; уникальный частичный `uid` (`partialFilterExpression: {uid: {$type: "string"}}`, имя `uid_unique_str`, шаг 18А); `(user_id, pinned_at -1, bought_at -1, _id -1)` — закреплённые первыми. Поля шага 18А: `uid`, `pinned_at` (нет поля — не закреплена), `likes` (есть только при > 0). Шаг 18Б: `listing_id` — машина выставлена на рынок (нет поля — нет).
- `car_listings` (шаг 18Б): `{uid, garage_id, car_id, title, title_lower, tier, seller_id, seller_nickname, price, status: active|sold|cancelled, created_at, closed_at, buyer_id, buyer_nickname, fee, payout, close_reason: seller|removed}`; частично уникальный `uid` при `status="active"`; `(status, created_at)`, `(status, tier, price)`, `(status, price)`, `(seller_id, status, created_at)`, `(buyer_id, closed_at)`. Проданный лот и событие `car_market` — запись о сделке (отдельной коллекции продаж нет).
- `duels`: `(attacker_id, created_at)` и `(defender_id, created_at)`.
- `admin_log`: `(tg_id, created_at)`.
- `trades`: `(to_id, status, created_at)` и `(from_id, status, created_at)` для входящих/исходящих списков; `expires_at` для поиска истекающих; `(from_id, day)` для суточного лимита; частично уникальный `offer_key` только для `status="pending"`, чтобы одно активное предложение не дублировалось.
- `blocks`: уникальная пара `(blocker_id, blocked_id)`, отдельный индекс `blocked_id`.
- `dm_threads`: уникальная отсортированная пара `(user_lo, user_hi)`; индексы списков `(user_lo, last_at)` и `(user_hi, last_at)`.
- `dm_messages`: `(thread_id, created_at desc)`, `(from_id, created_at)` для sliding-window лимита и TTL по `created_at` на `dm_config.DM_TTL_DAYS` (90 дней). Шаг 21: необязательное поле `client_id` (строка от клиента) и уникальный частичный индекс `(from_id, client_id)` только для документов, где `client_id` — строка (идемпотентная отправка). В `users` — `dm_notify_at` (время последнего уведомления бота о DM, общий интервал на получателя); прежнее `dm_threads.notify_last_at` больше не пишется.
- `reports`: `(status, created_at)`, `(reporter_id, created_at)` и `(reporter_id, day)` для суточного лимита; день хранится по Москве. Жалобы создают только зарегистрированные профили. Шаг 23: у жалобы на чат (`kind=chat`) есть `message_id` (ObjectId) и частичный индекс `(reporter_id, message_id)` только для документов, где `message_id` — ObjectId (повтор на то же сообщение).
- `chat_messages` (шаг 23): `{room, from_id, text, created_at, client_id?, deleted_at?, deleted_by?, delete_reason?}`. Индексы: `(room, created_at -1, _id -1)` — лента; `(from_id, created_at -1, _id -1)` — сообщения игрока для админа; уникальный частичный `(from_id, client_id)` только для строкового `client_id` (идемпотентная отправка); TTL по `created_at` на `chat_config.CHAT_TTL_DAYS` (7 дней). Удаление модератором мягкое: запись остаётся до TTL.
- `admin_settings` (шаг 23): документы-настройки по `_id`; `_id: "chat"` — `{read_only, slow_seconds, updated_at, updated_by}`. Нет документа — значения по умолчанию (`chat_rules.normalize_settings`).
- Поля `users` шага 23 (читаются с безопасными значениями по умолчанию): `chat_muted_until` — мут только чата (`muted_until` — и чат, и DM); `chat_last_at`, `chat_last_text` — темп отправки; `chat_seen.<room> {at, id}` — последнее прочитанное в комнате.
- `likes` (шаг 17): `{user_id, kind: player|plate|car, target, created_at}`; `target` — Telegram ID строкой, «страна:ключ» или `uid` машины (шаг 18А, счётчик `garage.likes`). Уникальный `(user_id, kind, target)` и `(kind, target)`. Счётчики — `users.likes` и `plates.likes` (есть только при > 0); индекс `plates (owner_id, pinned_at -1, likes -1, rarity_rank -1, created_at -1, _id -1)` для сортировки «По лайкам».
- `history_events` (шаг 13Б): `(object_keys, created_at desc, _id desc)` — история номера/машины; `(actors, created_at desc, _id desc)` — история игрока; уникальный частичный `dedup_key` (`partialFilterExpression: {dedup_key: {$type: "string"}}`, имя `dedup_key_unique_str`) — защита добора от дублей. Поле `dedup_key` есть только у типов, которые восстанавливает добор.

Не добавляйте новые поля или индексные предположения без проверки всех чтений/записей. `db.py` — фактический список создаваемых индексов; пользовательские документы/поля описаны в соответствующих routers. Удаление номера из коллекции и его переоформление влияют на рейтинг и ссылочные состояния.
- `user_cosmetics` (шаг 20): `{user_id, item_id, acquired_at, source: laurels|admin}`, уникальная пара `(user_id, item_id)`. Надетое — `users.avatar` и `users.equipped {theme, tag, plate_anim}`; косметика машины — `garage.cosmetics {owned, equipped: {signal}}` (без индексов). Подробнее: [cosmetics.md](cosmetics.md).
