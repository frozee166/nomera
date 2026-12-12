"""Шаг 24: реестр мест публикации живых событий /ws.

Каждый изменяющий маршрут (POST/DELETE в routes/*.py) либо публикует sync со своими областями
(services/realtime.publish_sync), либо стоит в EXEMPT с причиной. Новый маршрут без решения
роняет тест: нужно решить, какие экраны других устройств игрока устаревают после действия.
Публикации — только после commit: внутри колбэков транзакций (вложенных функций) их нет."""
import ast
from pathlib import Path

from services import realtime

ROOT = Path(__file__).resolve().parents[1]

# Маршрут -> области sync, которые он публикует (объединение по всем вызовам publish_sync)
KNOWN_SYNC = {
    "admin.py POST /car/grant": {"cars"},
    "admin.py POST /car/remove": {"cars", "plates", "profile"},
    "admin.py POST /cosmetic/grant": {"cosmetics", "profile", "cars"},
    "admin.py POST /cosmetic/remove": {"cosmetics", "profile", "cars"},
    "bonus.py POST /bonus/daily/claim": {"profile"},
    "bonus.py POST /snowflake/catch": {"profile"},
    "car_market.py POST /market/cars/list": {"cars"},
    "car_market.py POST /market/cars/cancel": {"cars"},
    "car_market.py POST /market/cars/buy": {"cars", "plates", "profile"},
    "cars.py POST /cars/buy": {"cars", "profile"},
    "cars.py POST /cars/sell": {"cars", "plates", "profile"},
    "cosmetics.py POST /cosmetics/buy": {"cosmetics"},
    "cosmetics.py POST /cosmetics/equip": {"cosmetics", "profile"},
    "cosmetics.py POST /garage/cosmetic/buy": {"cars", "cosmetics"},
    "cosmetics.py POST /garage/cosmetic": {"cars", "cosmetics"},
    "duels.py POST /duels/start": {"profile"},
    "garage.py POST /garage/plate": {"cars", "plates"},
    "garage.py POST /garage/plate/remove": {"cars", "plates"},
    "garage.py POST /garage/pin": {"cars"},
    "inventory.py POST /inventory/pin": {"plates"},
    "inventory.py POST /inventory/delete": {"plates", "cars"},
    "market.py POST /market/list": {"plates"},
    "market.py POST /market/cancel": {"plates"},
    "market.py POST /market/buy": {"plates"},
    "profile.py POST /profile": {"profile"},
    "profile.py POST /profile/car": {"profile", "cars"},
    "spin.py POST /spin": {"profile"},
    "spin.py POST /spin/claim": {"plates", "profile"},
    "tasks.py POST /tasks/claim": {"profile"},
    "trades.py POST /trades/create": {"trades"},
    "trades.py POST /trades/{trade_id}/accept": {"plates"},
    "upgrader.py POST /upgrader/run": {"plates"},
    "workshop.py POST /workshop/craft": {"plates", "profile"},
}

# Маршрут -> почему sync не нужен
EXEMPT = {
    "admin.py POST /laurels": "только баланс: событие balance",
    "admin.py POST /duels/reset": "служебный сброс попыток дуэлей админа (тестовая админка)",
    "blocks.py POST ": "блок: обмены закрываются trade_update, DM и чат читают блок при запросе",
    "blocks.py DELETE /{user_id}": "снятие блока ничего не меняет в своих данных на других устройствах",
    "chat.py POST /send": "живые сообщения чата: chat_batch",
    "chat.py POST /read": "курсор прочтения чата читается при открытии",
    "chat.py POST /settings": "событие chat_settings всем",
    "chat.py POST /delete": "удаление — в пачке chat_batch",
    "chat.py POST /mute": "мут проверяет сервер при отправке; плашку чат получает при запросе",
    "reports.py POST /{report_id}/resolve": "админ закрывает жалобу: у игроков ничего не меняется",
    "dm.py POST /read": "событие dm_read",
    "dm.py POST /send": "события dm_message",
    "dm.py POST /hide": "скрытие диалога — локальный вид списка, перечитывается при открытии",
    "dm.py POST /notify": "настройка уведомлений бота",
    "duels.py POST /duels/defense": "машина защиты видна только на экране дуэлей, перечитывается",
    "duels.py POST /duels/preview": "ничего не меняет",
    "market.py POST /market/favorite": "избранное: личная отметка, перечитывается с лентой",
    "players.py POST /likes": "лайки отложены (шаг 24): счётчики перечитываются",
    "profile.py POST /register": "до регистрации нет /ws hello с профилем; клиент перечитывает /me",
    "reports.py POST ": "жалоба ничего не меняет у игрока",
    "spin.py POST /antiskip/preview": "ничего не меняет",
    "spin.py POST /antiskip": "антискип читается при открытии экрана «Крутить»",
    "spin.py POST /antiskip/remove": "антискип читается при открытии экрана «Крутить»",
    "trades.py POST /trades/{trade_id}/decline": "событие trade_update обеим сторонам",
    "trades.py POST /trades/{trade_id}/cancel": "событие trade_update обеим сторонам",
    "trades.py POST /trades/notify": "настройка уведомлений бота",
    "upgrader.py POST /upgrader/preview": "ничего не меняет",
}

# Маршрут -> рынок и причины закрытия лотов, которые он публикует в market_batch
KNOWN_MARKET = {
    "market.py POST /market/list": ("plates", {"added"}),
    "market.py POST /market/cancel": ("plates", {"cancelled"}),
    "market.py POST /market/buy": ("plates", {"sold"}),
    "car_market.py POST /market/cars/list": ("cars", {"added"}),
    "car_market.py POST /market/cars/cancel": ("cars", {"cancelled"}),
    "car_market.py POST /market/cars/buy": ("cars", {"sold"}),
    "admin.py POST /car/remove": ("cars", {"removed"}),
}

# Маршрут -> reason события balance (каждое изменение лавров видно на всех устройствах)
KNOWN_BALANCE = {
    "admin.py POST /laurels", "bonus.py POST /bonus/daily/claim", "bonus.py POST /snowflake/catch",
    "car_market.py POST /market/cars/buy", "cars.py POST /cars/buy", "cars.py POST /cars/sell",
    "cosmetics.py POST /cosmetics/buy", "cosmetics.py POST /garage/cosmetic/buy",
    "duels.py POST /duels/start", "market.py POST /market/buy", "spin.py POST /spin",
    "tasks.py POST /tasks/claim", "trades.py POST /trades/{trade_id}/accept",
}

_PUBLISH = {"publish_sync", "publish_balance", "publish_market_added", "publish_market_removed",
            "publish_duel_defended", "publish_trade_incoming", "publish_trade_update",
            "publish_market_sold", "publish_car_sold", "publish"}


def _name(call: ast.Call) -> str | None:
    f = call.func
    return f.attr if isinstance(f, ast.Attribute) else getattr(f, "id", None)


def _routes():
    """(ключ маршрута, узел функции) для всех @router.post/delete в routes/*.py."""
    for path in sorted((ROOT / "routes").glob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in tree.body:
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            for deco in node.decorator_list:
                if (isinstance(deco, ast.Call) and isinstance(deco.func, ast.Attribute)
                        and deco.func.attr in {"post", "delete", "put", "patch"}
                        and isinstance(deco.args[0], ast.Constant)):
                    yield f"{path.name} {deco.func.attr.upper()} {deco.args[0].value}", node


def _calls(func, names):
    """Вызовы с этими именами в теле маршрута, кроме вложенных функций (колбэков транзакций)."""
    out = []

    def walk(node):
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
                continue
            if isinstance(child, ast.Call) and _name(child) in names:
                out.append(child)
            walk(child)

    walk(func)
    return out


def _strings(node) -> set:
    """Строки — элементы кортежей/списков областей (в том числе в условном выражении)."""
    return {e.value for n in ast.walk(node) if isinstance(n, (ast.Tuple, ast.List))
            for e in n.elts if isinstance(e, ast.Constant) and isinstance(e.value, str)}


def test_every_mutating_route_is_classified():
    found = {key for key, _ in _routes()}
    missing = found - set(KNOWN_SYNC) - set(EXEMPT)
    assert not missing, f"Новый изменяющий маршрут: решите, нужен ли sync (KNOWN_SYNC/EXEMPT): {missing}"
    stale = (set(KNOWN_SYNC) | set(EXEMPT)) - found
    assert not stale, f"Маршрута больше нет: уберите из реестра {stale}"
    assert not set(KNOWN_SYNC) & set(EXEMPT)
    assert all(EXEMPT.values())


def test_sync_scopes_match_registry():
    for key, func in _routes():
        calls = _calls(func, {"publish_sync"})
        scopes = set().union(*(_strings(c.args[1]) for c in calls)) if calls else set()
        if key in KNOWN_SYNC:
            assert scopes == KNOWN_SYNC[key], (key, scopes)
            assert scopes <= realtime.SYNC_SCOPES, key
        else:
            assert not calls, f"{key} публикует sync, но стоит в EXEMPT"


def test_market_events_match_registry():
    for key, func in _routes():
        added = _calls(func, {"publish_market_added"})
        removed = _calls(func, {"publish_market_removed"})
        if key not in KNOWN_MARKET:
            assert not added and not removed, f"{key}: событие рынка не в реестре"
            continue
        market, kinds = KNOWN_MARKET[key]
        got = {"added"} if added else set()
        got |= {c.args[2].value for c in removed}
        assert got == kinds, (key, got)
        assert {c.args[0].value for c in added + removed} == {market}, key
        assert kinds - {"added"} <= realtime.MARKET_REMOVE_REASONS


def test_balance_published_where_laurels_change():
    for key, func in _routes():
        has = bool(_calls(func, {"publish_balance"}))
        assert has == (key in KNOWN_BALANCE), key
    src = (ROOT / "referral.py").read_text(encoding="utf-8")
    assert src.count("await _publish_bonus(rid,") == 2   # оба бонуса пригласившему
    assert 'publish_balance(rid, "referral_bonus", gained=amount)' in src


def test_no_publication_inside_transaction_callbacks():
    """Колбэк with_transaction может повториться: события — только после commit."""
    for key, func in _routes():
        for node in ast.walk(func):
            if node is func or not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            inner = [n for n in ast.walk(node) if isinstance(n, ast.Call) and _name(n) in _PUBLISH]
            assert not inner, f"{key}: публикация внутри вложенной функции {node.name}"


def test_other_party_is_not_skipped():
    """own=False ставится, когда действие сделал не получатель (вторая сторона, цель админа)."""
    expected_other = {
        "market.py POST /market/buy": 1, "car_market.py POST /market/cars/buy": 1,
        "trades.py POST /trades/{trade_id}/accept": 1,
    }
    for key, func in _routes():
        n = 0
        for call in _calls(func, {"publish_sync"}):
            own = next((k.value for k in call.keywords if k.arg == "own"), None)
            if isinstance(own, ast.Constant) and own.value is False:
                n += 1
        assert n == expected_other.get(key, 0), key
