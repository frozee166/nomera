"""Косметика (шаг 20): правила доступа, надевания и публичный вид игрока и машины.

Без базы: функции получают уже прочитанные документы. Каталог — cosmetics_data.

Где лежит:
  * инвентарь игрока — user_cosmetics {user_id, item_id, acquired_at, source}, уникальный
    индекс (user_id, item_id). Пишутся только купленные (source=laurels) и выданные админом
    (source=admin) предметы. Неявные (free всем, vip при активном VIP, level с уровня N)
    в инвентарь не пишутся;
  * надетое на игроке — users.avatar (слот аватара, как до шага 20) и users.equipped
    {theme, tag, plate_anim} — id предмета или нет поля;
  * косметика машины — garage.cosmetics {owned: [item_id...], equipped: {signal}}: покупается
    на конкретную машину, уходит с ней к новому владельцу (transfer_car) и исчезает вместе
    с записью гаража (end_car). В user_cosmetics не попадает: иначе предмет удвоился бы.

Надеть можно только то, к чему есть доступ (access). Показ (public_look) ещё раз проверяет
каталог, тип и VIP: убранный из каталога предмет или vip-предмет после конца VIP молча
заменяется значением по умолчанию, документы при этом не меняются. Уровень не падает, поэтому
level проверяется только при надевании."""
import cosmetics_data as cd
from services.vip import VIP_FIELDS, is_vip_active

# Поля users для public_look: все места показа игрока добавляют их в проекцию
LOOK_FIELDS = {"avatar": 1, "equipped": 1, **VIP_FIELDS}
# Слоты users.equipped (аватар хранится отдельно в users.avatar)
EQUIP_SLOTS = ("theme", "tag", "plate_anim")

# Коды ошибок для клиента ({"error", "code"}, как у рынка машин)
NOT_FOUND = "not_found"            # нет такого предмета
WRONG_TYPE = "wrong_type"          # предмет другого типа
NOT_OWNED = "not_owned"            # предмета нет у игрока
NEED_VIP = "need_vip"              # доступ только при активном VIP
NEED_LEVEL = "need_level"          # доступ с уровня N
UNAVAILABLE = "unavailable"        # предмет убран из продажи и выдачи
NOT_FOR_SALE = "not_for_sale"      # предмет не продаётся за лавры
ALREADY_OWNED = "already_owned"    # уже есть
CAR_LISTED = "car_listed"          # машина выставлена на рынок: косметику не менять
NOT_ENOUGH_LAURELS = "not_enough_laurels"   # не хватает лавров на покупку (шаг 20, фаза 3)

ERR_TEXT = {
    NOT_FOUND: "Такого предмета нет.",
    NOT_OWNED: "Этого предмета у вас нет.",
    UNAVAILABLE: "Этот предмет сейчас недоступен.",
    ALREADY_OWNED: "Этот предмет у вас уже есть.",
    CAR_LISTED: "Машина выставлена на рынок. Сначала снимите её с продажи.",
}


class CosmeticError(Exception):
    """Отказ по правилам косметики: status (HTTP), code (машинный код), text (для игрока)."""

    def __init__(self, status: int, code: str, text: str | None = None):
        super().__init__(text or ERR_TEXT.get(code, code))
        self.status, self.code, self.text = status, code, text or ERR_TEXT.get(code, code)


# ---------- Публичный вид ----------
def public_item(item: dict) -> dict:
    """Предмет каталога для клиента."""
    return {"id": item["id"], "type": item["type"], "title": item["title"], "rarity": item["rarity"],
            "price": dict(item["price"]), "available": item["available"], "params": dict(item["params"])}


def _short(item: dict) -> dict:
    """Надетый предмет в карточках игрока и машины: без цены."""
    return {"id": item["id"], "title": item["title"], "rarity": item["rarity"],
            "params": dict(item["params"])}


def _shown(item_id, itype: str, vip: bool) -> dict | None:
    """Предмет, если его можно показать в слоте типа itype (каталог, тип, VIP)."""
    item = cd.get_item(item_id)
    if item is None or item["type"] != itype:
        return None
    if item["price"]["kind"] == "vip" and not vip:
        return None
    return item


def public_look(doc: dict | None) -> dict | None:
    """Вид игрока для клиента: {avatar: id, theme, tag, plate_anim: предмет или None}.
    doc прочитан с LOOK_FIELDS. None — игрока нет."""
    if doc is None:
        return None
    vip = is_vip_active(doc)
    avatar = _shown(doc.get("avatar"), "avatar", vip)
    look = {"avatar": avatar["id"] if avatar else cd.DEFAULT_AVATAR}
    equipped = doc.get("equipped") if isinstance(doc.get("equipped"), dict) else {}
    for slot in EQUIP_SLOTS:
        item = _shown(equipped.get(slot), slot, vip)
        look[slot] = _short(item) if item else None
    return look


def look_fields(doc: dict | None) -> dict:
    """Поля игрока в DTO: avatar (id, как до шага 20) и look (полный вид)."""
    look = public_look(doc)
    return {"avatar": look["avatar"] if look else None, "look": look}


# Проекция users для player_card: ник, XP (уровень) и вид игрока
CARD_FIELDS = {"telegram_id": 1, "nickname": 1, "xp": 1, **LOOK_FIELDS}


def player_card(user: dict | None, now=None, user_id: int | None = None) -> dict:
    """Карточка игрока в ленте сообщений (личные сообщения — шаг 21, общий чат — шаг 23):
    id, ник, вид (look_fields), уровень и VIP. Прочие поля профиля не раскрываются.
    Игрока нет (удалён) — карточка с ником None и видом по умолчанию для user_id."""
    if user is None:
        return {"id": user_id, "nickname": None, "avatar": None, "look": None, "level": None, "vip": False}
    from routes.profile import level_info   # лениво: routes.profile импортирует этот модуль
    xp = max(0, int(user.get("xp", 0) or 0))
    return {"id": user["telegram_id"], "nickname": user.get("nickname"),
            **look_fields(user), "level": level_info(xp)["level"], "vip": is_vip_active(user, now)}


async def load_people(users, ids) -> dict:
    """Игроки для карточек с видом: {telegram_id: документ с ником и LOOK_FIELDS}.
    users — коллекция users (вызывающий передаёт get_users())."""
    ids = list({i for i in ids if i is not None})
    if not ids:
        return {}
    return {u["telegram_id"]: u async for u in users.find(
        {"telegram_id": {"$in": ids}}, {"telegram_id": 1, "nickname": 1, **LOOK_FIELDS})}


def seller_fields(saved_nickname: str | None, person: dict | None) -> dict:
    """Продавец в лоте рынка: актуальный ник и вид; продавца нет — ник, сохранённый в лоте."""
    if person is None:
        return {"seller_nickname": saved_nickname, "seller_look": None}
    return {"seller_nickname": person.get("nickname") or saved_nickname, "seller_look": public_look(person)}


def car_look(garage_doc: dict | None) -> dict:
    """Надетая косметика машины: {signal: предмет или None} (слоты CAR_TYPES)."""
    cos = (garage_doc or {}).get("cosmetics") or {}
    equipped = cos.get("equipped") if isinstance(cos.get("equipped"), dict) else {}
    out = {}
    for itype, slot in cd.CAR_TYPES.items():
        item = _shown(equipped.get(slot), itype, vip=False)
        out[slot] = _short(item) if item else None
    return out


def free_avatar_ids() -> tuple[str, ...]:
    """Бесплатные доступные аватары (порядок каталога): аватарки ботов в дуэлях."""
    return tuple(i["id"] for i in cd.items_of("avatar")
                 if i["price"]["kind"] == "free" and i["available"])


def car_owned(garage_doc: dict | None) -> list[str]:
    cos = (garage_doc or {}).get("cosmetics") or {}
    owned = cos.get("owned")
    return [i for i in owned if isinstance(i, str)] if isinstance(owned, list) else []


# ---------- Доступ ----------
def access(item: dict, *, owned: bool, level: int, vip: bool) -> str | None:
    """Почему предмет нельзя надеть (код ошибки) или None, если можно.
    owned — предмет есть в инвентаре (куплен или выдан); тогда он доступен всегда."""
    if owned:
        return None
    kind = item["price"]["kind"]
    if kind not in cd.IMPLICIT_KINDS:
        return NOT_OWNED
    if not item["available"]:
        return UNAVAILABLE
    if kind == "vip" and not vip:
        return NEED_VIP
    if kind == "level" and level < item["price"]["amount"]:
        return NEED_LEVEL
    return None


def _deny(code: str, item: dict) -> CosmeticError:
    if code == NEED_VIP:
        return CosmeticError(403, code, "Этот предмет доступен только с активным VIP.")
    if code == NEED_LEVEL:
        return CosmeticError(403, code, f"Этот предмет открывается с {item['price']['amount']} уровня.")
    return CosmeticError(403 if code == NOT_OWNED else 409, code)


def check_equip(itype: str, item_id, *, owned_ids, level: int, vip: bool) -> dict:
    """Проверка надевания на игрока: предмет есть в каталоге, нужного типа и доступен.
    Возвращает предмет; иначе CosmeticError. owned_ids — id из user_cosmetics игрока."""
    if itype not in cd.PLAYER_TYPES:
        raise CosmeticError(400, WRONG_TYPE, "Неизвестный тип предмета.")
    item = cd.get_item(item_id)
    if item is None:
        raise CosmeticError(404, NOT_FOUND)
    if item["type"] != itype:
        raise CosmeticError(400, WRONG_TYPE, "Этот предмет не подходит для этого слота.")
    code = access(item, owned=item["id"] in set(owned_ids), level=level, vip=vip)
    if code:
        raise _deny(code, item)
    return item


def check_car_equip(slot: str, item_id, garage_doc: dict) -> dict:
    """Проверка надевания на машину: тип слота, предмет куплен на эту машину или бесплатный,
    машина не на рынке. Возвращает предмет; иначе CosmeticError."""
    itype = next((t for t, s in cd.CAR_TYPES.items() if s == slot), None)
    if itype is None:
        raise CosmeticError(400, WRONG_TYPE, "Неизвестный слот машины.")
    if garage_doc.get("listing_id") is not None:
        raise CosmeticError(409, CAR_LISTED)
    item = cd.get_item(item_id)
    if item is None:
        raise CosmeticError(404, NOT_FOUND)
    if item["type"] != itype:
        raise CosmeticError(400, WRONG_TYPE, "Этот предмет не подходит для этого слота.")
    code = access(item, owned=item["id"] in car_owned(garage_doc), level=0, vip=False)
    if code:
        raise _deny(code, item)
    return item


def check_buy(item_id, *, owned: bool, car: bool) -> dict:
    """Проверка покупки за лавры (игроку или на машину). Возвращает предмет; цена — price.amount."""
    item = cd.get_item(item_id)
    if item is None:
        raise CosmeticError(404, NOT_FOUND)
    if (item["type"] in cd.CAR_TYPES) != car:
        raise CosmeticError(400, WRONG_TYPE, "Этот предмет покупается на машину." if not car
                            else "Этот предмет покупается для профиля, а не для машины.")
    kind = item["price"]["kind"]
    if kind != "laurels":
        text = {"free": "Этот предмет бесплатный: его можно сразу надеть.",
                "vip": "Этот предмет доступен с активным VIP, покупать не нужно.",
                "level": "Этот предмет открывается с уровнем, покупать не нужно.",
                "donate": "Покупка этого предмета пока недоступна.",
                "admin_only": "Этот предмет нельзя купить."}[kind]
        raise CosmeticError(400, NOT_FOR_SALE, text)
    if not item["available"]:
        raise CosmeticError(409, UNAVAILABLE)
    if owned:
        raise CosmeticError(409, ALREADY_OWNED)
    return item
