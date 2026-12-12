# NOMERA CLUB — карта проекта

Telegram Mini App с игровыми номерными знаками (RU, UA, BY, KZ, GE). Игрок регистрирует профиль, получает номера в прокрутках, собирает их, использует в заданиях, мастерской, апгрейдере, рынке, обменах и гараже; машины покупает в магазине и у игроков, гоняет в дуэлях. Backend — FastAPI, бот/webhook — aiogram, база — MongoDB (Motor/PyMongo). Frontend — статические HTML/CSS/ES modules, их раздаёт тот же FastAPI-процесс.

Источник истины — код. Этот файл — компактная карта; подробности вынесены в `docs/`, ссылки «подробнее: docs/…» стоят в разделах.

## Документация `docs/`

| Файл | О чём |
|---|---|
| [docs/project-files.md](docs/project-files.md) | Полная таблица файлов, каталогов, тестов и утилит |
| [docs/backend.md](docs/backend.md) | Модули backend, конфиги, сервисы, Telegram auth |
| [docs/api.md](docs/api.md) | Все routers `routes/`, форматы ответов, WebSocket `/ws` |
| [docs/frontend.md](docs/frontend.md) | Модули `static/js/`, экран «Крутить», `renderCar`/`renderPlate`, звуки |
| [docs/mongodb.md](docs/mongodb.md) | Коллекции, поля и индексы MongoDB |
| [docs/economy.md](docs/economy.md) | Экономика: баланс, номера, рынок номеров, мастерская, апгрейдер, обмены, DM, жалобы, склад |
| [docs/spin.md](docs/spin.md) | Прокрутки, pending/claim, антискип, выбор региона |
| [docs/cars.md](docs/cars.md) | Магазин машин, гараж, машины как предметы (`uid`), рынок машин |
| [docs/history.md](docs/history.md) | Журнал `history_events`, история и периоды владения, добор |
| [docs/top.md](docs/top.md) | Топ, машина профиля, удалённый `users.featured` |
| [docs/likes.md](docs/likes.md) | Лайки игроков, номеров и машин |
| [docs/cosmetics.md](docs/cosmetics.md) | Косметика: каталог, владение, надевание, вид игрока `look`, косметика машины |
| [docs/car-views.md](docs/car-views.md) | Виды машин `views` и утилита `build_views.py` |
| [docs/preview.md](docs/preview.md) | Стенд `tools/preview`, сценарии, проверочные скрипты |
| [docs/audits.md](docs/audits.md) | Результаты прошлых аудитов |

## Карта проекта

```text
main.py, bot.py, auth.py, config.py   запуск FastAPI, webhook/бот, конфигурация, auth
db.py, issuing.py, rarity.py          MongoDB, выдача номеров, редкость и генерация
routes/                               API endpoints и прикладная логика (без __init__.py)
services/                             общие расчёты и чистые правила
*_config.py, *_rules.py               игровые настройки и чистые правила
data/cars_catalog.json                каталог машин (виды, характеристики, разметка номера)
data/cosmetics.json, cosmetics_data.py  каталог косметики и его проверка при старте (шаг 20)
data/plate_notes.json, plate_notes_data.py  описания номеров и их проверка при старте (шаг 18З)
static/index.html, static/js/, *.css  Mini App: оболочка, ES modules, стили
static/cars/, cars_src/               картинки машин; исходники rear/angle для утилиты
static/cosmetics/                     картинки косметики: темы и аватары (WebP, шаг 22)
tests/                                pytest (pytest.ini: testpaths=tests)
scripts/, tools/                      таблица заездов, добор истории, стенд, проверки, утилиты
docs/                                 подробная документация
```

```mermaid
flowchart LR
  TG[Telegram Mini App] --> HTML[static/index.html]
  HTML --> JS[static/js ES modules]
  JS -->|HTTP API + initData| API[main.py / FastAPI]
  API --> AUTH[auth.py]
  API --> ROUTES[routes/*.py]
  ROUTES --> SERVICES[services/*.py, *_rules.py]
  ROUTES --> DB[db.py / Motor] --> M[(MongoDB)]
  TG -->|Webhook + secret| MAIN[main.py] --> BOT[bot.py] --> REF[referral.py] --> DB
```

Старт `main.py`: проверка окружения, каталогов машин и косметики, описаний номеров, подключение MongoDB (`db.connect()` создаёт индексы), `car_items.fill_missing_uids()`, фоновая калибровка физики, webhook; затем routers, `/static/cars`, `/static/cosmetics` (кеш на сутки), `/static`; главная — `static/index.html`.

## Backend

Подробнее: docs/backend.md, docs/api.md.

Верхний уровень:
- `main.py` — app/lifespan, формат ошибок, `/health`, `/webhook` (секрет, constant-time), `/ws`, routers и статика.
- `config.py` — `BOT_TOKEN`, `MONGO_URI`, `DB_NAME`, адреса, секрет webhook из токена, `validate()`, константы антискипа, `STOP_WORDS`/`ALLOW_LINKS`.
- `bot.py` — `/start`, кнопка Mini App, `ref_<id>`, уведомления (обмен, подарок `is_gift`, продажа на рынке).
- `auth.py` — HMAC-проверка Telegram `initData` (возраст до 24 ч), dependency `get_current_user`.
- `db.py` — Motor-клиент, индексы, getters коллекций, журнал `transactions`.
- `issuing.py` — `run_tx`, публичные id номеров, выдача, pending-карточка, `plate_reservations`.
- `rarity.py` — страны, классификация и генерация номеров, веса редкостей.
- `region_rules.py`, `regions_data.py`, `regions_table.md` — выбор региона прокрутки, справочник кодов, `region_name`.
- `plate_rules.py` — единое условие свободного номера (не на рынке, не на машине).
- `referral.py`, `timeutil.py` (день по Москве).
- Конфиги: `game_config.py` (мастерская, апгрейдер, топ, склад, профиль, гараж), `market_rules.py`, `car_config.py`, `cars_data.py` (загрузка и проверка каталога), `duel_config.py`, `race_config.py`, `trade_config.py`, `dm_config.py`, `chat_config.py` (общий чат, шаг 23), `history_config.py` (видимость цен в истории).

`services/`: `cosmetics.py` (вид игрока `public_look`/`LOOK_FIELDS`, карточка автора `player_card`, доступ и надевание косметики), `chat_rules.py`, `chat_settings.py` (правила чата и переключатели админа с кешем, шаг 23), `msg_cursor.py` (курсор сообщений DM и чата), `vip.py` (`is_vip_active` — единая проверка VIP), `score.py` (очки коллекции), `race.py` (физика), `duel_rules.py`, `trade_rules.py`, `antiskip_rules.py`, `dm_rules.py`, `moderation.py`, `blocks.py` (`is_blocked`, `block_flags`), `likes.py`, `history.py` (`record` внутри транзакции, периоды владения), `car_items.py` (`uid`, `end_car`, `transfer_car`, `fill_missing_uids`), `top_car.py` (машина профиля/топа), `plate_filters.py` (фильтры склада и профиля, шаг 19), `plate_notes.py` (`note_for` — описание номера, шаг 18З), `timing.py` (замер этапов spin/claim), `realtime.py` (`/ws` в памяти одного процесса).

`routes/` (префикс `/api`):

| Модуль | Назначение |
|---|---|
| `profile.py` | `/me`, регистрация, ник/аватар, уровни, `POST /api/profile/car` |
| `indicators.py` | Флаги бонусов/заданий для `/me` |
| `spin.py` | `GET /api/spin/status`, `POST /api/spin`, `POST /api/spin/claim`, `GET /api/spin/regions`, антискип `/api/antiskip*`, склад `GET /api/inventory` |
| `inventory.py` | `POST /api/inventory/pin`, `POST /api/inventory/delete` |
| `tasks.py`, `bonus.py` | Задания; ежедневный бонус `/api/bonus/daily` и снежинка |
| `friends.py` | Рефералы, `id` друзей |
| `market.py` | Рынок номеров: list/cancel/buy, избранное, история, `plates/lookup` |
| `car_market.py` | Рынок машин `/api/market/cars/*` (коды ошибок `code`) |
| `workshop.py`, `upgrader.py` | Мастерская и апгрейдер (транзакции, сжигание номеров) |
| `cars.py`, `garage.py` | Магазин машин; гараж, номер на машине, `POST /api/garage/pin` |
| `duels.py` | Дуэли (физика — `services/race.py`) |
| `trades.py`, `blocks.py`, `dm.py`, `reports.py` | Обмены (и подарки), блокировки, личные сообщения, жалобы (+ admin; шаг 23 — `kind=chat`) |
| `chat.py` | Общий чат (шаг 23): `GET /api/chat`, `POST /api/chat/send`, `/read`; админ `/api/admin/chat/*` (settings, delete, mute, user/{id}) |
| `history.py` | `/api/history/plate|car|car-item|player/…` и `/owners` |
| `players.py` | `GET /api/players/{id}/plates|cars`, `POST /api/likes` |
| `cosmetics.py` | Косметика: `GET /api/cosmetics`, `POST /api/cosmetics/buy`, `/equip`, `POST /api/garage/cosmetic/buy`, `POST /api/garage/cosmetic` |
| `top.py` | Топ, `/api/top/me`, `/api/top/search`, `/api/top/player/{id}`, `/api/top/plates` |
| `info.py`, `admin.py` | Правила и шансы; тестовая админка (`ADMIN_TG_IDS`, не-админу 404) |

WebSocket `/ws`: auth первым сообщением `{"type":"auth","init_data":…}`, затем `hello`; события `balance`, `trade_incoming`, `trade_update`, `market_sold`, `dm_message`, `dm_read` (шаг 21; в `hello` — `dm_unread_*`); шаг 23 — подписка на темы `{"type":"sub","topics":["chat:global"]}` → `subbed`, пачки `chat_batch` подписчикам и `chat_settings` всем; у каждого соединения своя очередь (переполнение — 1013); шаг 24 — протокол 2 (`proto`, `conn`, `at`), `sync {scopes}` своих данных на другие устройства (без соединения из заголовка `X-WS-Conn`), `market_batch` подписчикам `market:plates|cars`, `duel_defended`, `balance.gained` (реферальный бонус). Уведомления — только после commit; менеджер в памяти одного процесса (при нескольких worker нужен Redis pub/sub). Подробнее: docs/api.md.

## Frontend

Подробнее: docs/frontend.md. `static/index.html` подключает Telegram SDK, CSS (версии `?v=` поднимаются при каждом изменении) и `app.js` (навигация, BackButton, общий обработчик ник-ссылок).

- `api.js` — `api()` с `Authorization: tma <initData>`, `esc`, `toast`, `haptic`, `laurel()`, `nickLink`. Доверенные значения в HTML — только через `esc`.
- `profile.js`, `profile-car.js` — профиль, шапка, карточка «Мой профиль», машина профиля на «Ещё».
- `spin.js`, `region.js`, `select-row.js`, `antiskip.js`, `festive.js`, `snowflake.js` — «Крутить» (барабан на rAF, раскладка без сдвигов), регион, строка-селектор, антискип, украшения.
- `inventory.js`, `plate-history.js`, `plate-picker.js` — склад-лента, история номера, общий выбор номеров.
- `player-profile.js`, `likes.js`, `top.js`, `odds.js` — профиль игрока (свой и чужой), лайки и `infoDialog`, топ, правила/шансы.
- `looks.js` — экран «Оформление» (косметика: аватар, тема, тег); тег у ника — `tagChip(look)`, тема — `applyTheme`/`themeAttrs`, картинка темы `themeImg` (баннер `.pp-banner` в шапке профиля) и свой мягкий фон `applySoftTheme` из `api.js` (шаг 22). Аватар — `avatarSvg(id, size)` из `profile.js`: SVG или картинка `.ava-img` (битая → SVG «car»).
- `market.js`, `market-sell.js`, `lookup.js`, `car-market.js`, `car-item.js` — рынок номеров и машин, карточка и окно машины.
- `cars-shop.js`, `garage.js`, `car-view.js` (`renderCar`, `renderCarViewer`, `openModal`, `openStacked`), `quad.js` — машины и окна.
- `plate.js`, `plate-svg.js` — `renderPlate` (SVG-модель знака в мм), размеры `lg`/`md`/`sm`, `compact`, `rolling`; `plateNote` — описание номера `.pl-note`.
- `dm.js` (шаг 21) — «Сообщения»: список диалогов и диалог в одном экране (назад: диалог → список → закрыть), бейдж `#dm-badge` из `hello` и `dm_message`/`dm_read`, оптимистичная отправка с `client_id`, плашки блокировки/мута/ожидания ответа, меню (профиль, блок, жалоба, скрыть); стили `dm.css`. Вход: `#messages-btn`, плитка «Сообщения» в «Ещё» (`profile.js` `setDmCount`), «Написать» в профиле игрока.
- `chat.js` (шаг 23) — общий чат: полноэкранный слой `.ch-layer` (плитка «Чат» в «Ещё», иконка `#i-chats`, без значка), лента с подгрузкой вверх и догрузкой `after`, разделитель «Непрочитанные сообщения» по `read_cursor` и `POST /api/chat/read`, оптимистичная отправка с `client_id`, пауза с отсчётом, плашки (`chat_read_only`, мут, уровень, новый аккаунт), меню (профиль, жалоба, блок; у админа — удалить, мут, сообщения игрока); `realtime.js` `setWsTopics`/`wsSubscribed` — тема `chat:global` только пока чат открыт, опрос раз в 10 с без подписки; стили `chat.css`. Админка — карточка «Чат» в `admin.js`.
- `trades.js`, `friends.js`, `bonuses.js`, `workshop.js`, `upgrader.js`, `duels.js`, `duel-result.js`, `admin.js`, `realtime.js`, `sound.js` (`sfx.play`, `?sfxdebug=1`).
- Шаг 24 — живой клиент `/ws`:
  - `realtime.js`: `hello` с `conn` → заголовок `X-WS-Conn` в `api.js`; ping 25 с и pong 5 с; повтор с джиттером 0–3 с; темы `setWsTopics(owner, list)`; тосты `duel_defended` и «Бонус за друга».
  - `live.js`: `onSync(scopes, fn)` — экраны перечитываются по `sync` без сброса прокрутки и не во время ввода.
  - `market-live.js`: `market_batch` — мягкая вставка сверху или кнопка «Новые объявления ↑ (N)» / «Обновить (N)», закрытые лоты помечаются на месте.
  - Значок обменов опрашивается только без `/ws`.
  - Контракт с сервером — `tests/test_ws_client.py`.

Стили: `style.css` (общая тема, `.tag-chip`) и по экранам `market`, `cars`, `duels`, `workshop`, `upgrader`, `top`, `odds`, `plate-picker`, `stash`, `profile` (и «Оформление» `.lk-*`), `trades`, `antiskip`, `festive`, `admin`, `dm`, `chat`.

## Данные и механики (кратко)

- MongoDB: основные коллекции `users`, `plates`, `plate_reservations`, `transactions`, `listings`, `sales`, `favorites`, `garage`, `car_listings`, `trades`, `blocks`, `dm_threads`, `dm_messages`, `chat_messages`, `admin_settings`, `reports`, `likes`, `history_events`, `user_cosmetics`, `daily_tasks`, `pending_refs`, `duels`, `upgrade_log`, `admin_log`. Фактический список индексов — `db.py`. Подробнее: docs/mongodb.md.
- Номер: уникален по `(country, key)`, публичный id `страна:ключ`, `owner_id` — Telegram ID; `source`, `listed`, `installed_on`, `pinned_at`, `likes`. Прокрутка кладёт pending в `users.pending_spin`, в склад номер попадает только через claim. Подробнее: docs/spin.md, docs/economy.md.
- Описание номера (шаг 18З): поле `note` считает сервер на лету (`services/plate_notes.note_for`, тексты — только `data/plate_notes.json`) и кладёт только в склад, номера игрока, рынок номеров, поиск номера и историю номера; в выборе номеров и компактных видах его нет. Клиент показывает его через `plateNote` (`plate.js`, класс `.pl-note`): на карточках — до 2 строк, в окне покупки, истории и поиске — целиком. Подробнее: docs/economy.md, docs/frontend.md.
- Машина: запись `garage` с постоянным `uid`; одна модель на игрока; смена владельца — только `car_items.transfer_car`, конец «жизни» — `car_items.end_car`. Подробнее: docs/cars.md.
- Журнал: каждая выдача/сжигание/удаление/передача номера или машины пишет одно событие `history_events` в той же транзакции. Подробнее: docs/history.md.
- Топ и профиль: машина профиля `users.profile_car_id`/`profile_car_view`, номер в топе — номер на этой машине (`car_plate`). Подробнее: docs/top.md, docs/likes.md.
- Косметика (шаг 20): каталог `data/cosmetics.json`; купленное и выданное — `user_cosmetics`, надетое — `users.avatar`/`users.equipped`, у машины — `garage.cosmetics` (уходит с машиной). Подробнее: docs/cosmetics.md.
- Экономику, цены, комиссии, шансы и лимиты задают только серверные конфиги; клиент их не дублирует, `routes/info.py` отдаёт объяснения.

## Telegram Mini App и auth

1. `bot.py` даёт кнопку Mini App и может передать `ref_<telegram_id>`.
2. Клиент шлёт `window.Telegram.WebApp.initData` в `Authorization: tma …`; `/ws` — первым сообщением.
3. `auth.get_current_user` проверяет HMAC и `auth_date` (до 24 ч); идентичность — только Telegram ID из initData, присланный клиентом `user_id` — лишь цель после проверки прав.
4. Backend сам проверяет цены, владение, редкость, баланс, лимиты и шансы.
5. `/webhook` сверяет `X-Telegram-Bot-Api-Secret-Token`; секрет — префикс SHA-256 от `webhook:` + `BOT_TOKEN`. Секреты — только из окружения.

## Критические взаимосвязи при изменениях

- Любой способ выдать/сжечь/удалить/передать номер или машину пишет событие `services/history.record` в той же транзакции; удаление номера вызывает `likes.drop_plate_likes`; создание машины — `car_items.new_uid` и событие `CAR_*`, удаление — `car_items.end_car`. Списки мест держит `tests/test_history_coverage.py`. Сверяйте также `issuing.py`, индекс `plates(country,key)`, `plate_rules.py`, `services/score.py`, рынок и гараж.
- Операции с несколькими документами/балансами — в существующей транзакционной модели. Callback `with_transaction` может повторяться: внутри нет уведомлений и новых случайных решений; случайные значения считаются до транзакции.
- Игрок в любом ответе показывается через `services/cosmetics.look_fields` (`avatar` + `look`), проекция — `cosmetics.LOOK_FIELDS`; новые места показа игрока делают так же. Выдача/изъятие косметики пишет событие `cosmetic_*` в той же транзакции (`KNOWN_COSMETIC_WRITES`); косметику машины нельзя менять, пока машина на рынке (`car_listed`). VIP — только `services/vip.is_vip_active`.
- Свободный номер нельзя одновременно выставить, установить на машину или сжечь; общее правило — `plate_rules.free_plate_filter()`; при снятии номера удаляется поле `installed_on` (sparse-индекс).
- Связь `garage.plate_id` ↔ `plates.installed_on` меняется одновременно (`routes/garage.py`, `car_items`).
- Не дублируйте цены, шансы, комиссии и лимиты в UI; меняйте авторитетные конфиги и проверяйте `routes/info.py`.
- Схемы `users`, `plates`, `garage`, `transactions` затрагивают несколько экранов и рейтинги: проверяйте публичные DTO, индексы и все чтения/записи. Продажа/сжигание/передача номера требует пересчёта score (после commit).
- Профиль, referrals, tasks, spin и indicators связаны: при изменении `routes/indicators.py`, `routes/profile.py`, `routes/tasks.py` следите за циклическими импортами.
- Каталог машин участвует в магазине, рендере, гараже и физике дуэлей: меняйте JSON вместе с проверками `cars_data.py`.
- Обмен не резервирует номера и лавры до принятия; не вводите резервацию без согласования market, garage, workshop, upgrader и всех мест с `free_plate_filter()`.
- Блокировки проверяются в обе стороны для DM, обменов и лайков; accept обмена перепроверяет блок внутри транзакции.
- `dm_messages` и `chat_messages` (7 дней) истекают по TTL; новые поля `users` читаются с безопасными значениями по умолчанию.
- Чат (шаг 23): блокировка скрывает сообщения только у того, кто заблокировал (фильтр на сервере); мут `chat_muted_until` — только чат, `muted_until` — чат и DM; темп и «только чтение» — только сервер (`services/chat_rules.py`, `admin_settings`); живые события чата — после commit, пачками.
- Снимок жалобы на диалог — приватный текст: только через скрытый admin API.
- Обмены: API `routes/trades.py`, UI `static/js/trades.js`; при изменениях согласуйте `api.js`, `plate-picker.js`, профиль и ошибки.
- `/ws` рассчитан на один процесс; источник истины — MongoDB, `hello` даёт снимок при переподключении.
- Шаг 24: каждый изменяющий маршрут либо публикует `realtime.publish_sync` (после commit, с областями), либо стоит в исключениях с причиной — реестр `tests/test_sync_coverage.py` (там же `balance` и пачки рынков). Новый маршрут, новое изменение лавров или закрытие лота — решите, что публиковать; для второй стороны — `own=False`.

## Правила разработки и тестирования

1. До изменений изучите router, сервисы, конфиг, frontend и тесты затронутой механики; проследите все чтения/записи полей.
2. При неоднозначных требованиях сначала уточните поведение; не меняйте бизнес-логику, пока не ясны связи с балансом, номерами, журналом, рейтингами и UI.
3. Чистые правила и настройки — в `*_rules.py` / `*_config.py` / `services/`; не создавайте параллельный источник значений.
4. После изменений запускайте релевантные тесты из `tests/` (`python -m pytest -q`); интеграционные с настоящей MongoDB (`tests/integration/`, только вручную с `NOMERA_TEST_MONGO_URI`, базы `nomera_it_*`) — docs/preview.md; для пользовательского поведения проверяйте API и клиентские потоки. Не заявляйте проверку, которая не выполнялась.
5. В транзакциях учитывайте повтор callback, атомарность, индексы и гонки; случайные результаты — с учётом retry.
6. Не помещайте токены, Mongo URI, секреты webhook и пользовательские данные в код, отчёты и коммиты.
7. При изменении CSS/JS поднимайте версии `?v=` в `static/index.html`.

## Безопасная работа с Git

- Репозиторий, ветка `main`. Push — только после явного разрешения пользователя.
- Перед Git-командой проверьте `git rev-parse --show-toplevel`, `git status --short --branch`, `git remote -v` и понимайте все незакоммиченные изменения.
- Без прямого указания — никаких `reset --hard`, `clean`, rebase, force push, массового удаления; не стирайте чужие изменения.
- Перед коммитом просмотрите diff и запустите проверку; без секретов и сгенерированных/посторонних файлов (`.claude/`, `CLAUDE.md` не коммитятся).
- Перед `git push` покажите пользователю diff/коммит и получите явное разрешение.

## Визуальная проверка

Подробнее: docs/preview.md.

- После изменений интерфейса: `python tools/preview/server.py`, встроенный браузер `http://127.0.0.1:8800/?scenario=full`.
- Ширины 390×844 и 360×740; сценарии `full`, `empty`, `long`, ошибки — `error`. Скриншоты сравнивайте с `design_refs/hochu*` при наличии, иначе с задачей. Плотность телефона — headless Edge с DPR 2,77 (`tools/preview/reel_ghost_check.py`, `tools/preview/spin_layout_check.py`).
- Нет браузера или стенда — прямо скажите, что визуально не проверено.
- Стенд — только стандартная библиотека, синтетические данные и `tools/preview/tg-stub.js`; боевое приложение его не импортирует, секретов нет. Скриншоты — `tools/preview/ref/` (в git не попадают).
