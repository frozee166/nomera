"""Проверяет подключение новых routers без импорта optional Telegram runtime."""
import ast
from pathlib import Path


def test_dm_block_and_report_routes_are_registered():
    root = Path(__file__).resolve().parents[1]
    for path in (root / "main.py", root / "routes" / "blocks.py",
                 root / "routes" / "dm.py", root / "routes" / "reports.py",
                 root / "routes" / "trades.py"):
        compile(path.read_text(encoding="utf-8"), str(path), "exec")
    tree = ast.parse((root / "main.py").read_text(encoding="utf-8"))
    mounted = {
        ast.unparse(node.args[0])
        for node in ast.walk(tree)
        if isinstance(node, ast.Call) and ast.unparse(node.func) == "app.include_router"
    }
    assert {"blocks.router", "dm.router", "reports.router", "reports.admin_router"} <= mounted

    route_tree = ast.parse((root / "routes" / "dm.py").read_text(encoding="utf-8"))
    names = {node.name for node in route_tree.body if isinstance(node, ast.AsyncFunctionDef)}
    assert {"list_threads", "get_dialog", "read_dialog", "send_message", "hide_dialog", "dm_summary",
            "dm_notify"} <= names
