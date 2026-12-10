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
