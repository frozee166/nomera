# Косметика (шаг 20)

[← AGENTS.md](../AGENTS.md)

Внешний вид игрока и машины: аватар, тема, тег у ника, анимация номера; у машины — сигнал. Шаг 20, фаза 2 — фундамент: каталог, владение, надевание, публичный вид и журнал. Фаза 3 — фронтенд: экран «Оформление» (аватар и тег), тег у ника, блок «Спецсигнал» в окне машины, выдача и изъятие в админке; тема и анимация номера — только заготовка (см. «Фронтенд»).

## Файлы

| Файл | Что делает |
|---|---|
| `data/cosmetics.json` | Каталог: `{id, type, title, rarity, price {kind, amount?}, available, params {}, sort}`. Цены-заглушки тегов меняются здесь |
| `cosmetics_data.py` | Загрузка и проверка каталога (`validate_catalog` собирает все ошибки), `get_item`, `all_items`, `items_of`; типы `PLAYER_TYPES` (`theme`, `avatar`, `tag`, `plate_anim`) и `CAR_TYPES` (`car_signal` → слот `signal`), виды цены, `DEFAULT_AVATAR = "car"`. Проверяется при старте `main.py` (ошибка — сервис не стартует) |
| `services/cosmetics.py` | Правила без базы: `LOOK_FIELDS`, `public_look`, `look_fields`, `seller_fields`, `load_people`, `car_look`, `car_owned`, `access`, `check_equip`, `check_car_equip`, `check_buy`, коды ошибок, `free_avatar_ids` (аватарки ботов дуэлей) |
| `services/vip.py` | `is_vip_active(doc)` по `vip_until`/`is_vip` и `VIP_FIELDS` — общая проверка VIP (профиль, рынок, DM, косметика) |
| `routes/cosmetics.py` | API игрока и машины |
| `routes/admin.py` | `POST /api/admin/cosmetic/grant` и `/cosmetic/remove {item_id, user_id?, uid?}`: игроку `user_id` (по умолчанию — себе), неизвестный id — 404; `admin_log.payload.user_id` |

## Темы и аватары-картинки (шаг 22)

Фаза 2 — каталог, файлы, раздача, стенд; фаза 3 — интерфейс (ниже, «Фронтенд шага 22»).

- Каталог: 8 тем `type: theme` — `garage`, `workshop` (бесплатно), `tunnel`, `office` (300), `port`, `skyline` (600), `penthouse` (1200), `patrol` (`vip`); 4 аватара-картинки `params.image: true` — `keys`, `sedan` (150), `racer` (250), `limo` (400), после 8 бесплатных SVG. Цены — заглушки в `data/cosmetics.json`. Редкость по шкале: бесплатно — common, до 300 — rare, до 600 — epic, от 1200 и VIP — legendary (держит тест).
- Тема по умолчанию — нет темы (`look.theme: null`, нынешний градиент). Бесплатные темы надеваются как обычные предметы; VIP-тема без VIP — `need_vip`, после конца VIP `public_look` её не показывает (запись остаётся).
- Аватары-картинки выдаются только покупкой в «Оформлении»; регистрация и «Изменить профиль» — бесплатные SVG (`check_avatar` без покупок их не пропустит). Боты дуэлей — только бесплатные (`free_avatar_ids`).
- Картинки — `static/cosmetics/` (`README.txt`): тема — `themes/<id>.webp` (1280×720) и `themes/<id>_thumb.webp` (480×270); аватар с `params.image` — `avatars/<id>.webp` (512×512) и `avatars/<id>_s.webp` (160×160). `cosmetics_data.asset_files(item)` даёт пути; `validate_catalog` проверяет наличие (нет файла — `CatalogError`, сервис не стартует). `params.image` — только `true` и только у аватара, не у `car`.
- Клиент строит пути сам по id: аватар, которого нет в SVG-словаре `AVATARS` (`profile.js`), — картинка. Тест сверяет: у каждого аватара без `params.image` есть SVG, у картинок — нет.
- Раздача: `/static/cosmetics` смонтирован в `main.py` раньше общего `/static`, `Cache-Control: public, max-age=86400` (как `/static/cars`); `mimetypes.add_type("image/webp", ".webp")`. Заменяя картинку, давайте ей новое имя.
- Вес: темы 63–118 КБ, миниатюры 12–19 КБ, аватары 46–56 КБ и 5–7 КБ (`_s`).

Цвет машины (`car_color`) отложен: типа в каталоге нет; `garage.cosmetics = {owned, equipped: {...}}` расширяется новым слотом без миграции.

## Виды цены `price.kind`

| kind | Как получить | В `user_cosmetics` |
|---|---|---|
| `free` | Есть у всех | нет |
| `laurels` | Покупка за `amount` лавров (лавры сгорают) | да, `source: "laurels"` |
| `vip` | Доступен, пока VIP активен (`vip_until` в будущем) | нет |
| `level` | Доступен с уровня `amount` (`level_info(xp)`, не `users.level`); проверяется только при надевании | нет |
| `donate` | Зарезервирован; не продаётся | — |
| `admin_only` | Только выдача админом | да, `source: "admin"` |

Косметика машины: только `free`, `laurels`, `donate`, `admin_only`. Предметы нельзя продать или подарить отдельно.

## Хранение

- `user_cosmetics {user_id, item_id, acquired_at, source}` — уникальный индекс `(user_id, item_id)`; только купленное и выданное.
- `users.avatar` — слот аватара (как раньше), `users.equipped {theme, tag, plate_anim}` — id предмета или нет поля.
- `garage.cosmetics {owned: [item_id], equipped: {signal}}` — косметика конкретной машины: уходит с машиной к покупателю (`car_items.transfer_car` переносит запись целиком) и исчезает с записью гаража (`end_car`). В `user_cosmetics` не пишется.

## Публичный вид

`public_look(doc)` → `{avatar: id, theme, tag, plate_anim}`, где слоты — `{id, title, rarity, params}` или `null`. Показ ещё раз проверяет каталог, тип и VIP: убранный предмет или vip-предмет после конца VIP молча заменяется значением по умолчанию (документ не меняется; продлённый VIP возвращает надетое). `look_fields(doc)` даёт в DTO `avatar` (id, как до шага 20) и `look`. Все серверные места показа игрока читают `LOOK_FIELDS`: профиль (`public_profile`), топ (карточки, `top/plates` owner), история (`player_card`), обмены, друзья, блокировки, DM, дуэли (у бота `look: null`). Рынки номеров и машин отдают `seller_nickname` (текущий ник продавца, если продавец найден, иначе сохранённый в лоте) и `seller_look`. Карточка машины гаража — `cosmetics {owned, equipped: {signal}}`.

## API

| Метод | Тело | Ответ |
|---|---|---|
| `GET /api/cosmetics` | — | `{items, owned, equipped, look, level, is_vip, laurels}`; предмет игрока: `for_car: false, owned, lock (код или null), equipped`; предмет машины: `for_car: true` |
| `POST /api/cosmetics/buy` | `{item_id}` | `{ok, item_id, price, ...состояние}`; только `laurels`; баланс в `/ws` после commit |
| `POST /api/cosmetics/equip` | `{type, item_id \| null}` | `{ok, ...состояние}`; `null` снимает (аватар — на `car`) |
| `POST /api/garage/cosmetic/buy` | `{uid, item_id}` | `{ok, item_id, price, laurels, item}` (карточка машины) |
| `POST /api/garage/cosmetic` | `{uid, slot, item_id \| null}` | `{ok, item}` |
| `POST /api/profile` | `{avatar}` | Смена аватара проверяется по каталогу и доступу (`check_equip`) |

Ошибки — `{"error", "code"}`: `not_found` 404, `wrong_type` 400, `not_owned` 403, `need_vip` 403, `need_level` 403, `unavailable` 409, `not_for_sale` 400, `already_owned` 409, `not_enough_laurels` 400 (фаза 3; ничего не списано), `car_listed` 409 (машина на рынке: косметику не купить, не надеть и не снять, как номер на выставленной машине). Лимит — 4 запроса в секунду.

## Транзакции и журнал

Покупка — одна транзакция: проверка, условное списание лавров, запись в `user_cosmetics` (или `$addToSet` в `garage.cosmetics.owned` с условием «машина моя, не на рынке, предмета нет»), `transactions` (`cosmetic_buy` / `car_cosmetic_buy`) и событие `cosmetic_bought`. Гонка двух покупок — уникальный индекс → 409 `already_owned`, всё откатывается. События `cosmetic_granted` / `cosmetic_removed` (`source: "admin"`) пишет админка; при изъятии надетый предмет снимается в той же транзакции, лавры не возвращаются. Объект события — `{kind: "cosmetic", item_id, type, title, rarity}`, ключ `cosmetic:<id>`; у косметики машины вторым объектом идёт машина (`car_obj` с `uid`). Места записи держит `tests/test_history_coverage.py::KNOWN_COSMETIC_WRITES`.

## Фронтенд (фаза 3)

- Вход — плитка «Оформление» на «Ещё» (`profile.js`, `COLLECTION_SECTIONS`), экран — `static/js/looks.js` (`openLooks`/`closeLooks`, экран `looks` в `app.js`). Вкладки по типам: показываются только типы, где у игрока есть видимые предметы (сейчас «Аватар», «Тема» и «Тег»; анимация номера не показывается). Видимость: предметы машины — никогда; купленное, выданное и надетое — всегда; остальное — если `available` и цена `free`/`laurels`/`vip`/`level` (`admin_only` и `donate` — только если уже есть).
- Карточка: название, редкость, состояние («Надето», «Куплено», «Выдано»), цена с `laurel()`, «Для VIP», «С N уровня». Цены, условия и `lock` — только из ответа сервера. Покупка — диалог подтверждения без таймеров (при нехватке лавров кнопка выключена, «Не хватает N»), тост, ошибки — по `code`. После покупки или надевания `applyLook(r)` обновляет шапку (`#hdr-ava`), карточку «Мой профиль», баланс и тему корня.
- Тег у ника — `tagChip(look)` из `api.js` (`.tag-chip` в `style.css`: не переносится, длинный тег обрезается): профиль игрока (своей строкой под ником), топ (подиум — строкой под ником, строки и поиск — рядом), продавец на рынках номеров и машин (`seller_look`), история номера (владельцы и «Сейчас…»). Другие экраны тег не показывают.
- Тема — тонкий слой: `applyTheme(el, look)` ставит `data-theme` (id или `default`) и `--th-accent` из `params.accent`; корень документа — свой вид (`renderHeader`), `pp-hero` — чужой (`themeAttrs`). Картинка темы — шаг 22 (ниже). `renderPlate` и «Крутить» косметику не читают.

### Фронтенд шага 22 (темы и аватары-картинки)

- `avatarSvg(id, size)` (`profile.js`): id из словаря `AVATARS` — SVG; иначе `<img class="ava-img">` из `static/cosmetics/avatars`: `_s.webp` (160) — списки, шапка приложения, «Оформление» (`loading="lazy"`); `size 'l'` — `.webp` (512) для `.pp-ava` в шапке профиля и `.big` в «Мой профиль». `?v=` — из `params.v`, если он есть (`setAvatarVersions` по ответу `GET /api/cosmetics`). Круглая маска — одно правило `.ava-img` в `style.css` (`:has(>img.ava-img)` снимает отступ рамки места; `.tr-selected-player` — строка, у картинки там свой размер). Битая картинка — обработчик `error` в фазе захвата (`profile.js`) ставит SVG «car», рамка места того же размера.
- Регистрация и «Изменить профиль» — только бесплатные SVG (`Object.keys(AVATARS)`), как раньше; аватар-картинка надевается в «Оформлении».
- «Оформление», вкладка «Тема» (`looks.js`): сверху предпросмотр `.lk-thpv` (16:9) — полная картинка выбранной темы с вашим аватаром и ником на подложке; выбранная — нажатая карточка (`data-pick`, рамка `.sel`), иначе надетая, иначе «Без темы — стандартный фон». Карточки — миниатюра `_thumb` 16:9 (`.lk-th`, `loading="lazy"`, `decoding="async"`, место задано заранее), состояния и цены как у тегов («Надето» с «Снять», «Куплено», «Бесплатно», цена с «Купить», «Для VIP» / «Нужен VIP»). Окно покупки показывает миниатюру. После первого показа экрана миниатюры видимых тем догружаются в `requestIdleCallback` (`warmThumbs`).
- Шапка профиля (`player-profile.js`, свой и чужой — тема из `look.theme`): класс `has-banner`, слой `<img class="pp-banner th-fade">` 16:9 сверху, проявляется после `load` (`.on`), затемнение `.pp-shade` снизу и по краям, подложка под ник/тег/уровень/место (`.pp-who`), отступ сверху 30 % ширины. Без темы или при ошибке картинки (`error` в `api.js` снимает `has-banner`) — нынешний градиент.
- Свой мягкий фон `--th-img` (`applySoftTheme` из `api.js`, класс `.th-soft` в `profile.css`): только экран «Оформление» (контейнер экрана; снимается в `closeLooks`) и экран своего профиля; сильно приглушён. Плитка «Мой профиль» на «Ещё» — без фона.
- `themeImg(theme, thumb)` (`api.js`) — путь картинки темы по id и `params.v`. Скриншоты фазы 3 — `tools/preview/ref/step22/`.
- Окно своей машины (`car-item.js`): секция «Спецсигнал» (`[data-cos]`) появляется, только если в каталоге есть предметы `car_signal` (сейчас нет — секция скрыта). Покупка — диалог, надевание/снятие — `POST /api/garage/cosmetic`. Машина на рынке — кнопки приглушены, нажатие объясняет `infoDialog`, сервер отвечает `car_listed`.
- Админка (`admin.js`, карточка «Косметика»): id игрока (пусто — себе), предмет (платные предметы каталога), `uid` машины — для предметов машины; «Изъять» спрашивает подтверждение.
- Стенд: `?cos=owned|vip|level|poor|signal|admin|themes|badimg` (через запятую) — docs/preview.md.

## Тесты

`tests/test_cosmetics.py` (каталог, доступ, вид, покупка/надевание, откат, машина, рынок, админ; шаг 22 — темы и аватары-картинки, файлы, SVG в `profile.js`, раздача с кешем), `tests/test_preview_contract.py` (стенд), `tests/integration/test_it_flows.py` (параллельная покупка, машина на рынке и переход к покупателю — запуск вручную, docs/preview.md).
