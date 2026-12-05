"""Контракт GET /api/trades/config без импорта Mongo-зависимостей приложения."""
import ast
import asyncio
from pathlib import Path

import trade_config as tc


def test_trades_config_response_matches_trade_config():
    source_path = Path(__file__).resolve().parents[1] / "routes" / "trades.py"
    tree = ast.parse(source_path.read_text(encoding="utf-8"))
    node = next(n for n in tree.body if isinstance(n, ast.AsyncFunctionDef)
                and n.name == "trades_config")
    route = node.decorator_list[0]
    assert isinstance(route, ast.Call)
    assert ast.unparse(route.func) == "router.get"
    assert ast.literal_eval(route.args[0]) == "/trades/config"

    # Исполняем сам handler без декоратора FastAPI: импорт routes.trades требует
    # Mongo-драйвер, который не нужен для проверки чистого ответа конфигурации.
    node.decorator_list = []
    namespace = {"tc": tc, "Depends": lambda _: None, "get_current_user": object()}
    exec(compile(ast.Module(body=[node], type_ignores=[]), str(source_path), "exec"), namespace)
    response = asyncio.run(namespace["trades_config"]())

    assert response == {
        "max_items_per_side": tc.TRADE_MAX_PLATES,
        "max_laurels": tc.TRADE_MAX_LAURELS,
        "ttl_hours": tc.TRADE_TTL_HOURS,
        "max_active_out": tc.TRADE_MAX_ACTIVE_OUT,
        "daily_limit": tc.TRADE_DAILY_LIMIT,
    }
