"""Шаг 13Б: защита полноты журнала событий.

Тест падает, если в коде появился новый вызов issue_plate или новое место, где номер
создаётся, удаляется или меняет владельца. Тогда нужно решить, пишет ли новое место
событие в history_events (services/history.py), и добавить его в список ниже."""
import ast
import re
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SKIP_DIRS = {"tests", "__pycache__", ".git", ".claude", "cars_src", "static", "data"}

# Файл -> число вызовов issue_plate. Комментарий: пишется ли событие.
KNOWN_ISSUE_PLATE = {
    "routes/upgrader.py": 1,   # «получен» source=upgrade в транзакции апгрейдера
    "routes/workshop.py": 1,   # «получен» source=craft в транзакции мастерской
}

# Файл -> число операций, которые создают/удаляют номер в plates или меняют owner_id.
KNOWN_PLATE_WRITES = {
    "issuing.py": 2,           # insert_one в issue_plate (с session и без); событие пишет вызывающий
    "routes/spin.py": 1,       # claim: insert_one (событие «получен»)
    "routes/inventory.py": 1,  # удаление номера со склада (событие plate_deleted, шаг 16)
    "routes/market.py": 1,     # buy_listing: смена owner_id (событие plate_market)
    "routes/trades.py": 1,     # trade_accept: смена owner_id (событие plate_trade)
    "routes/upgrader.py": 1,   # сжигание ставки (событие plate_burned)
    "routes/workshop.py": 1,   # сжигание 20 номеров (событие plate_burned)
    "tools/race_buy.py": 2,    # сценарий гонки на отдельной тестовой базе: истории нет
}

# Операции с plates: вставка, удаление, а также обновление, в котором меняется owner_id
_PLATES = r"(?:\bplates|get_plates\(\))"
_CREATE_DELETE = re.compile(_PLATES + r"\s*\.\s*(?:insert_one|insert_many|delete_one|delete_many|"
                            r"find_one_and_delete|replace_one|find_one_and_replace|bulk_write|drop)\b")
_OWNER_SET = re.compile(r"[\"']\$set[\"']\s*:\s*\{[^}]*[\"']owner_id[\"']")


def _py_files():
    for path in ROOT.rglob("*.py"):
        rel = path.relative_to(ROOT)
        if rel.parts[0] in SKIP_DIRS or any(p in SKIP_DIRS for p in rel.parts[:-1]):
            continue
        yield rel.as_posix(), path.read_text(encoding="utf-8")


def _issue_plate_calls(src: str) -> int:
    n = 0
    for node in ast.walk(ast.parse(src)):
        if isinstance(node, ast.Call):
            f = node.func
            name = f.attr if isinstance(f, ast.Attribute) else getattr(f, "id", None)
            if name == "issue_plate":
                n += 1
    return n


def test_issue_plate_calls_are_known():
    found = Counter()
    for rel, src in _py_files():
        if n := _issue_plate_calls(src):
            found[rel] = n
    assert dict(found) == KNOWN_ISSUE_PLATE, (
        "Изменились вызовы issue_plate. Новая выдача номера должна писать событие "
        "«получен» в history_events (services/history.py) в той же транзакции; "
        "после этого обновите KNOWN_ISSUE_PLATE.")


def test_plate_create_delete_and_owner_changes_are_known():
    found = Counter()
    for rel, src in _py_files():
        n = len(_CREATE_DELETE.findall(src)) + len(_OWNER_SET.findall(src))
        if n:
            found[rel] = n
    assert dict(found) == KNOWN_PLATE_WRITES, (
        "Изменились места, где номер создаётся, удаляется или меняет владельца. "
        "Решите, пишет ли новое место событие в history_events, и обновите KNOWN_PLATE_WRITES.")


# ---------- Шаг 17: лайки номера удаляются вместе с номером ----------
_PLATE_DELETE = re.compile(_PLATES + r"\s*\.\s*(?:delete_one|delete_many|find_one_and_delete|"
                           r"replace_one|find_one_and_replace|bulk_write|drop)\b")
_DROP_LIKES = re.compile(r"\bdrop_plate_likes\s*\(")
# Сценарий гонки рынка на отдельной тестовой базе (чистит свои тестовые номера; лайков там нет)
_NO_LIKES_FILES = {"tools/race_buy.py"}


def test_every_plate_delete_drops_its_likes():
    """Каждое место, где номер удаляется из plates (склад, апгрейдер, мастерская), обязано в той
    же транзакции удалить его лайки (services/likes.drop_plate_likes): иначе при повторной
    выдаче того же (страна, ключ) вернутся чужие лайки."""
    deletes, drops = Counter(), Counter()
    for rel, src in _py_files():
        if n := len(_PLATE_DELETE.findall(src)):
            deletes[rel] = n
        if rel != "services/likes.py" and (n := len(_DROP_LIKES.findall(src))):
            drops[rel] = n
    assert set(deletes) == {"routes/inventory.py", "routes/upgrader.py", "routes/workshop.py",
                            *_NO_LIKES_FILES}, (
        "Появилось новое место удаления номера: добавьте в его транзакцию "
        "likes.drop_plate_likes(session, номера) и обновите этот тест.")
    for rel, n in deletes.items():
        if rel not in _NO_LIKES_FILES:
            assert drops[rel] >= n, f"{rel}: удаление номера без likes.drop_plate_likes"


# ---------- Шаг 18А: машины как предметы ----------
# Файл -> число операций, которые создают/удаляют запись гаража или меняют её владельца (user_id).
KNOWN_GARAGE_WRITES = {
    "routes/cars.py": 2,    # покупка: insert_one (car_bought); продажа магазину: удаление (car_sold)
    "routes/admin.py": 2,   # выдача: insert_one (car_granted); изъятие: удаление (car_removed)
    "services/car_items.py": 1,   # transfer_car: смена user_id (рынок машин, шаг 18Б)
}
# Шаг 18Б: машина меняет владельца только через car_items.transfer_car; каждый вызов — с событием
KNOWN_CAR_TRANSFERS = {"routes/car_market.py": 1}
_TRANSFER = re.compile(r"\btransfer_car\s*\(")
_CAR_MARKET_EVENT = re.compile(r"\bhistory\.record\s*\(\s*session\s*,\s*history\.CAR_MARKET\b")
_GARAGE = r"(?:\bgarage|get_garage\(\))"
_G_CREATE = re.compile(_GARAGE + r"\s*\.\s*(?:insert_one|insert_many|replace_one|find_one_and_replace|"
                       r"bulk_write)\b")
_G_DELETE = re.compile(_GARAGE + r"\s*\.\s*(?:delete_one|delete_many|find_one_and_delete|drop)\b")
_USER_SET = re.compile(r"[\"']\$set[\"']\s*:\s*\{[^}]*[\"']user_id[\"']")
_NEW_UID = re.compile(r"\bnew_uid\s*\(")
_END_CAR = re.compile(r"\bend_car\s*\(")
_CAR_EVENT = re.compile(r"\bhistory\.record\s*\(\s*session\s*,\s*history\.CAR_[A-Z]+")


def test_garage_create_delete_and_owner_changes_are_known():
    """Новое место, где машина появляется, исчезает или меняет владельца, должно решить:
    uid (создание), событие истории с ключом экземпляра и конец «жизни» (удаление)."""
    found = Counter()
    for rel, src in _py_files():
        n = len(_G_CREATE.findall(src)) + len(_G_DELETE.findall(src)) + len(_USER_SET.findall(src))
        if n:
            found[rel] = n
    assert dict(found) == KNOWN_GARAGE_WRITES, (
        "Изменились места, где машина создаётся, удаляется или меняет владельца. Создание — "
        "car_items.new_uid() и событие; удаление — car_items.end_car() (номер на склад, профиль, "
        "защита дуэлей, лайки) и событие. Затем обновите KNOWN_GARAGE_WRITES.")


def test_every_garage_write_has_uid_end_and_event():
    for rel, src in _py_files():
        creates, deletes = len(_G_CREATE.findall(src)), len(_G_DELETE.findall(src))
        if not (creates or deletes):
            continue
        assert len(_NEW_UID.findall(src)) >= creates, f"{rel}: машина создаётся без uid"
        assert len(_END_CAR.findall(src)) >= deletes, f"{rel}: машина удаляется без end_car"
        assert len(_CAR_EVENT.findall(src)) >= creates + deletes, (
            f"{rel}: создание/удаление машины без события в history_events")


def _func_src(src: str, name: str) -> str:
    tree = ast.parse(src)
    node = next(n for n in ast.walk(tree)
                if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name == name)
    return ast.get_source_segment(src, node)


def test_car_owner_change_only_through_transfer_car_with_event():
    """Смена владельца машины (рынок, шаг 18Б) — только car_items.transfer_car, и рядом
    обязательно событие car_market."""
    found = Counter()
    for rel, src in _py_files():
        if rel == "services/car_items.py":
            continue
        n = len(_TRANSFER.findall(src))
        if n:
            found[rel] = n
            assert len(_CAR_MARKET_EVENT.findall(src)) >= n, f"{rel}: передача машины без car_market"
    assert dict(found) == KNOWN_CAR_TRANSFERS, (
        "Изменились места, где машина меняет владельца: каждое обязано писать событие "
        "car_market (или своё) в той же транзакции. Затем обновите KNOWN_CAR_TRANSFERS.")


def test_transfer_car_clears_plate_profile_duel_pin_and_listing():
    src = (ROOT / "services" / "car_items.py").read_text(encoding="utf-8")
    body = _func_src(src, "transfer_car") + _func_src(src, "_detach")
    for field in ("plate_id", "pinned_at", "listing_id", "installed_on", "profile_car_id",
                  "duel_car_id"):
        assert f'"{field}"' in body, f"transfer_car не очищает {field}"
    assert "_detach(" in _func_src(src, "transfer_car")


def test_end_car_closes_active_listing():
    body = _func_src((ROOT / "services" / "car_items.py").read_text(encoding="utf-8"), "end_car")
    assert "get_car_listings()" in body and '"cancelled"' in body, (
        "car_items.end_car обязан закрывать активный лот машины на рынке")


def test_end_car_drops_car_likes():
    src = (ROOT / "services" / "car_items.py").read_text(encoding="utf-8")
    assert re.search(r"\bdrop_car_likes\s*\(\s*session", src), (
        "car_items.end_car обязан удалять лайки машины в той же транзакции")


# ---------- Шаг 20: косметика ----------
# Файл -> число операций, которые выдают/забирают косметику: вставка/удаление в user_cosmetics
# (инвентарь игрока) и $addToSet/$pull по garage.cosmetics.owned (косметика машины).
KNOWN_COSMETIC_WRITES = {
    "routes/cosmetics.py": 2,   # покупка игроку (insert_one) и на машину ($addToSet): cosmetic_bought
    "routes/admin.py": 4,       # выдача/изъятие игроку и машине: cosmetic_granted / cosmetic_removed
}
_INV = r"(?:\binv|get_user_cosmetics\(\))"
_COS_INV_WRITE = re.compile(_INV + r"\s*\.\s*(?:insert_one|insert_many|delete_one|delete_many|"
                            r"find_one_and_delete|replace_one|update_one|update_many|bulk_write|drop)\b")
_COS_CAR_WRITE = re.compile(r"[\"']\$(?:addToSet|pull|set|unset)[\"']\s*:\s*\{\s*[\"']cosmetics\.owned[\"']")
_COS_EVENT = re.compile(r"\bhistory\.record\s*\(\s*session\s*,\s*history\.COSMETIC_[A-Z]+")


def test_cosmetic_writes_are_known_and_logged():
    """Новое место, где предмет косметики появляется или исчезает у игрока или машины, обязано
    писать событие cosmetic_* в history_events в той же транзакции; затем обновите
    KNOWN_COSMETIC_WRITES. Надевание (users.avatar/equipped, cosmetics.equipped) сюда не входит."""
    found = Counter()
    for rel, src in _py_files():
        n = len(_COS_INV_WRITE.findall(src)) + len(_COS_CAR_WRITE.findall(src))
        if n:
            found[rel] = n
            assert _COS_EVENT.search(src), f"{rel}: изменение косметики без события cosmetic_*"
    assert dict(found) == KNOWN_COSMETIC_WRITES, (
        "Изменились места, где косметика выдаётся или забирается. Запишите событие cosmetic_* "
        "(services/history.py) в той же транзакции и обновите KNOWN_COSMETIC_WRITES.")
