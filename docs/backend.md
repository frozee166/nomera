# Backend: модули, auth и Telegram

[← AGENTS.md](../AGENTS.md)

Описание модулей backend, конфигов и сервисов; поток Telegram auth.

## Backend: основные модули

- `main.py` — создание FastAPI app/lifespan, формат ошибок, `/health`, проверка секрета webhook, подключение routers и раздача фронтенда.
- `config.py` — `BOT_TOKEN`, `MONGO_URI`, адреса приложения и webhook, `DB_NAME`; секрет webhook вычисляется из токена. `validate()` требует секреты/адреса и HTTPS.
- `bot.py` — aiogram bot/dispatcher, `/start`, кнопка открытия Mini App и разбор реферального аргумента.
- `auth.py` — проверка подписи Telegram `initData` по HMAC-SHA256 и её возраста; FastAPI dependency `get_current_user`.
- `db.py` — подключение/закрытие Motor, создание индексов, getters коллекций и журнал транзакций.
- `rarity.py` — страны, нормализация и классификация номеров, генерация номеров, веса редкостей и понижение редкости.
- `region_rules.py` — выбор региона перед прокруткой. Список выбора = пересечение `regions_data.REGIONS` и `rarity.COUNTRIES[...]["regions"]` (генератор знает только коды из `rarity.py`); `RU_DISPUTED`, `RU_UNVERIFIED`, `BY_UNVERIFIED` не используются. Коды — строки (у KZ ведущие нули). Коды 118, 122, 172, 193 (RU) и 8 (BY) есть в справочнике, но не выбираются, пока их нет в `rarity.py`. `resolve_region_choice` проверяет код до списания попытки. `region_name(страна, код)` — название региона для склада и истории номера (шаг 16). Здесь же `region_supports(country, rarity, code)` (совместимость региона с редкостью; `issuing.region_supports` вызывает её) и `supports_all_rarities` — флаг `all_rarities` в списке регионов.
- `issuing.py` — транзакционный helper `run_tx`, публичные идентификаторы номеров, выдача и генерация pending-карточки. `plate_reservations` временно блокирует `(country,key)` между броском, claim и обычной выдачей.
- `plate_rules.py` — единое определение свободного номера (`listed != true` и `installed_on` отсутствует/null), используемое разными функциями.
- `market_rules.py` — чистые правила комиссии, цены и лимитов рынка.
- `referral.py` — обработка приглашений, награды регистрации и активности приглашённого.
- `timeutil.py` — временные функции (в частности, календарный день по Москве).
- `game_config.py` — настройки мастерской, апгрейдера и рейтингов; склада (`INVENTORY_PIN_LIMIT = 10` — сколько номеров можно закрепить, `INVENTORY_RATE_LIMIT_PER_SECOND`); профиля игрока (шаг 17: `PROFILE_PLATES_PER_PAGE = 30`, `PROFILE_PLATES_PER_PAGE_MAX`, `PROFILE_RATE_LIMIT_PER_SECOND`, `LIKES_RATE_LIMIT_PER_SECOND`); гаража (шаг 18А: `GARAGE_PIN_LIMIT = 5` — сколько машин можно закрепить).
- `car_config.py` — цены/лимиты магазина машин и выплата за продажу.
- `cars_data.py` — загрузка и валидация `data/cars_catalog.json`; некорректный каталог прерывает запуск.
- `cosmetics_data.py` (шаг 20) — загрузка и валидация `data/cosmetics.json` при старте; типы, виды цены, аватар по умолчанию.
- `plate_notes_data.py` (шаг 18З) — загрузка и проверка `data/plate_notes.json` при старте (ручные серии RU/KZ, ручные цифры по длине 3/4, тексты автошаблонов; не длиннее 120 знаков, не больше двух предложений); ошибка в файле прерывает запуск.
- `duel_config.py`, `race_config.py` — правила подбора/лимитов/наград дуэлей и параметры физической модели.
- `trade_config.py` — лимиты и статусы предложений обмена; используйте этот модуль как источник торговых настроек.
- `dm_config.py` — авторитетные лимиты личных сообщений, блокировок, жалоб, хранения и мута.
- `chat_config.py` (шаг 23) — авторитетные настройки общего чата: комнаты и темы `/ws` (`CHAT_ROOMS`, `topic`, `CHAT_TOPICS`), хранение (`CHAT_TTL_DAYS` = 7), длина текста (300), кто может писать (`CHAT_MIN_LEVEL` = 3, `CHAT_MIN_ACCOUNT_HOURS` = 24), повтор текста (`CHAT_REPEAT_SECONDS` = 120), пауза по умолчанию и её пределы, кеш настроек, страницы, снимок жалобы, окно и размер пачки `chat_batch`.
- `history_config.py` — видимость цен в истории (`PRICE_VISIBILITY`, по умолчанию `all`) и параметры чтения истории.
- `services/history.py` — журнал событий (шаг 13Б): `record(session, тип, объекты, ...)` пишет одно событие внутри транзакции смены владельца (без session — ошибка), `plate_obj`/`car_obj`, а также чистые функции публичного вида события, видимости цен и курсора пагинации.
- `services/plate_filters.py` (шаг 19) — общие фильтры списка номеров игрока для склада (`GET /api/inventory`) и профиля (`GET /api/players/{id}/plates`): `filter_error` (редкость, затем страна), `owner_filter(owner, rarity, country, q, q_max)` (у профиля `q_max=32`, у склада без обрезки), `rarity_counts`.
- `services/plate_notes.py` (шаг 18З) — описание номера: `note_for(country, plate) -> str | None` (чистая функция, разбор через `rarity.parse`), `with_note(dto, country, plate)` добавляет поле `note`, только если описание есть. Приоритет: ручная серия > ручные цифры > автошаблон (круглое > три одинаковые цифры подряд > лесенка > зеркальное > три одинаковые буквы серии); проверки цифр общие с редкостью (`rarity.has_triple`, `is_round`, `is_ladder`, `is_mirror`).
- `services/score.py` — расчёт очков коллекции по принадлежащим номерам, обновление `users.score`/`plates_count`, (шаг 19: устаревшее поле `users.featured` и его очистка удалены).
- `services/race.py` — калибровка параметров автомобилей, моделирование разгона/заезда и бонус установленного номера.
- `services/duel_rules.py` — чистые правила подбора машин/ботов, уровней и лимитов дуэлей.
- `services/top_car.py` — чистые правила машины профиля (шаг 13А): `car_views`, `view_error`, `profile_view` (сохранённый вид, если он есть у машины, иначе front) и `choose_profile_car` (только явный `users.profile_car_id`, если машина ещё в гараже). Шаг 18Г: `top_car(user, гараж, каталог)` → `(запись гаража, auto)` — сначала выбор игрока (`auto=False`), без него машина из гаража — закреплённая (последняя закреплённая), иначе последняя купленная (`auto=True`); в базу ничего не пишется. `duel_car_id` здесь не используется.
- `services/trade_rules.py` — функции без FastAPI/БД: валидация состава предложения, нормализация и сортировка номеров, генерация стабильного `offer_key`, расчёт срока и эффективного статуса, проверка лимитов.
- `services/blocks.py` — асинхронно проверяет коллекцию `blocks`; блокировка любого направления означает запрет личных сообщений и обменов между парой игроков. `block_flags(me, other)` → `(blocked_by_them, blocked_by_me)`.
- `services/cosmetics.py` (шаг 20) — правила косметики без базы: `LOOK_FIELDS`, `public_look`/`look_fields` (вид игрока во всех карточках), `seller_fields`, `car_look`, `access`, `check_equip`, `check_car_equip`, `check_buy`; подробнее [cosmetics.md](cosmetics.md).
- `services/vip.py` (шаг 20) — `is_vip_active` и `VIP_FIELDS`: единственная проверка активного VIP (профиль, рынки, DM, дуэли, косметика).
- `services/likes.py` (шаг 17) — лайки: `set_like(session, …)` ставит/снимает лайк и меняет счётчик цели в той же транзакции (при нуле поле удаляется), `liked_set` — какие цели лайкнул игрок, `drop_plate_likes(session, номера)` — удаление лайков удаляемых номеров (без session — ошибка). Шаг 18А: `kind=car` (цель — `uid` машины, счётчик `garage.likes`), `drop_car_likes(session, uids)`.
- `services/car_items.py` (шаг 18А) — машины как предметы: `new_uid()` (10 символов base32 a–z, 2–7, генерируется до транзакции), `is_uid`, `end_car(session, владелец, запись)` — конец «жизни» машины после удаления записи: номер с машины на склад (`installed_on` снимается), машина уходит из профиля и защиты дуэлей, лайки машины удаляются, активный лот рынка закрывается (`cancelled`, `close_reason=removed`, шаг 18Б) (без session — ошибка); `transfer_car(session, garage_id, продавец, покупатель, listing_id)` (шаг 18Б) — единственная смена владельца машины: та же запись (`uid`, лайки, история), `plate_id`, `pinned_at`, `listing_id` очищаются, номер остаётся на складе продавца, у продавца машина уходит из профиля и защиты дуэлей, первая машина покупателя встаёт в его профиль (front); `fill_missing_uids()` — при запуске (`main.py` после `db.connect()`) выдаёт `uid` записям гаража без него: только им, по одной, ошибка пишется в лог и не роняет запуск, событий не создаёт.
- `services/dm_rules.py` — чистые правила сортировки пары, валидации/лимитов DM и расчёта срока мута; шаг 21: машинные коды `CODES` (код → HTTP-статус) у `DMError`, `validate_client_id`, курсор `encode_cursor`/`decode_cursor`/`before_filter`/`after_filter`, `preview_expired`, состояние диалога `dialog_state`, решение об уведомлении бота `should_notify`. Тексты ошибок модерации с кодами — `services/moderation.text_problem`. `main.http_error_handler` добавляет к `{error, code}` поля `exc.extra` (например `until` у `dm_muted`).
- `services/chat_rules.py` (шаг 23) — чистые правила чата: коды `CODES` у `ChatError`, проверка комнаты, текста (`text_problem` с префиксом `chat`), `client_id` и курсора; кто может писать `write_problem` (порядок: только чтение — кроме админов, мут — поздний из `muted_until` и `chat_muted_until`, уровень, возраст аккаунта), темп `pace_problem` (повтор текста, затем пауза), `chat_state`, проверка и нормализация настроек админа.
- `services/chat_settings.py` (шаг 23) — переключатели админа из `admin_settings` (`_id: "chat"`) с кешем 5 с в процессе; изменение админом сразу обновляет кеш этого процесса.
- `services/msg_cursor.py` (шаг 23) — общий курсор сообщений DM и чата `<мс>_<ObjectId>` и фильтры «старше/новее».
- `services/cosmetics.player_card` (шаг 23) — карточка автора `{id, nickname, avatar, look, level, vip}` для DM и чата (проекция `CARD_FIELDS`).
- `bot.notify_dm` — уведомление о личном сообщении (только ник, кнопка «Открыть»); когда его слать, решает `routes/dm.py`.
- `services/antiskip_rules.py` — строгий разбор отображаемого номера страны, нормализация RU, сопоставление антискипа, `protected`/`matched`, lock/retry_after и guards pending/claim.
- `services/moderation.py` — чистая проверка и очистка текста; стоп-слова и разрешение ссылок задаются в `config.py`.
- `services/timing.py` (шаг 18Г) — `Stages(name)`: замер этапов запроса (`lap`, `db`, `note`, `done`) одной строкой INFO без данных игрока. `POST /api/spin` пишет `spin total=… parse=… load=…(db=N) gen=…(db=N) tx=…(db=N) post=…(db=N) attempts=… tx_tries=… status=…`, `POST /api/spin/claim` — `claim total=… load day tx history score …`. В `tx` число — обращения внутри транзакции с commit и повторами.
- `services/realtime.py` — `/ws`-менеджер аутентифицированных соединений по Telegram ID, снимок `hello`, ping/pong, персональные события и (шаг 23) темы подписки `sub`/`subbed` с рассылкой `broadcast`. У каждого соединения своя очередь и писатель (переполнение — закрытие 1013), `ChatBatcher` собирает пачки `chat_batch`. Шаг 24: протокол 2 (`proto`, `conn`, `at`), `sync` своих данных (`SyncCoalescer`, `publish_sync`, `OriginConnMiddleware` и заголовок `X-WS-Conn`), пачки рынков `market_batch` (`MarketBatcher`, темы `market:plates|cars`), `duel_defended` с ограничением частоты, `balance.gained`; событие сериализуется один раз на всех получателей. Менеджер ограничивает соединения и сообщения, очищает соединения и подписки при разрыве и закрывает их при shutdown.

## Telegram Mini App, auth и API

1. `bot.py` отдаёт кнопку Mini App и может передать `ref_<telegram_id>`.
2. `static/js/api.js` получает `window.Telegram.WebApp.initData` и отправляет его как `Authorization: tma ...`.
3. `auth.get_current_user` проверяет Telegram HMAC и `auth_date`; маршруты используют dependency для извлечения доверенного Telegram ID.
4. `routes/profile.py` создаёт игровой профиль через `/api/register`; Telegram-пользователь из заголовка — источник идентичности, а не присланный клиентом ID.
5. Backend проверяет все цены, права владения, количество/редкость номеров, баланс, лимиты и шанс экономических операций самостоятельно.
6. Новые API DM, блокировок и жалоб берут числовой Telegram ID из `tg["id"]`; переданный `user_id` используется только как цель после проверки профиля и прав на диалог.

Webhook `/webhook` проверяет `X-Telegram-Bot-Api-Secret-Token` через constant-time compare. В `config.py` секрет вычисляется как префикс SHA-256 от строки `webhook:` + `BOT_TOKEN`. Не записывайте секреты в документацию или код; они передаются окружением. Текущий допустимый возраст Telegram `initData` — 24 часа (`auth.py`).
