"""Шаг 24: шаблоны событий /ws для стенда (GET /__ws/emit?name=…). Только стандартная библиотека.

Формат каждого шаблона совпадает с боевым построителем из services/realtime.py — это держит
tests/test_preview_contract.py. Поле at добавляет emit в момент отправки.
ctx: laurels — баланс стенда, plate_lot / car_lot — лоты в формате лент рынков стенда,
scopes — области sync из запроса, n — порядковый номер отправки (уникальные id лотов)."""
from __future__ import annotations

# Нападающий по умолчанию; стенд подставляет ctx["attacker"] с look из своего каталога косметики
ATTACKER = {"id": 1000000007, "nickname": "Night_Racer", "avatar": "car",
            "look": {"avatar": "car", "theme": None, "tag": None, "plate_anim": None}}
SYNC_SCOPES = ("plates", "cars", "cosmetics", "profile", "trades")


def _sync(ctx):
    scopes = [s for s in ctx.get("scopes") or SYNC_SCOPES if s in SYNC_SCOPES]
    return {"type": "sync", "scopes": sorted(set(scopes))}


def _market(market, added=(), removed=(), more=False):
    return {"type": "market_batch", "market": market, "added": list(added),
            "removed": [{"id": i, "reason": r} for i, r in removed], "more": more}


TEMPLATES = {
    "balance": lambda ctx: {"type": "balance", "laurels": ctx["laurels"], "reason": "admin_grant"},
    "balance_referral": lambda ctx: {"type": "balance", "laurels": ctx["laurels"] + 30,
                                     "reason": "referral_bonus", "gained": 30},
    "trade_incoming": lambda ctx: {"type": "trade_incoming", "trade_id": f"ws-trade-{ctx['n']}",
                                   "from": {**ctx.get("attacker", ATTACKER), "level": 14}, "incoming_total": 4},
    "trade_update": lambda ctx: {"type": "trade_update", "trade_id": "trade-in-1", "status": "accepted",
                                 "incoming_total": 2},
    "market_sold": lambda ctx: {"type": "market_sold", "plate": {"id": "RU:777-1", "display": "А777АА 77"},
                                "price": 1500, "kind": "plate"},
    "market_sold_car": lambda ctx: {"type": "market_sold", "plate": None, "price": 4200, "kind": "car",
                                    "car": {"uid": "abcdefghij", "car_id": 1, "title": "Демо-седан", "tier": 1}},
    "dm_read": lambda ctx: {"type": "dm_read", "user_id": 1000000003, "unread_threads": 1, "unread_messages": 2},
    "chat_settings": lambda ctx: {"type": "chat_settings", "read_only": False, "slow_seconds": 10},
    "sync": _sync,
    "market_plates_added": lambda ctx: _market("plates", added=[ctx["plate_lot"]]),
    "market_plates_removed": lambda ctx: _market("plates", removed=[("listing-1", "sold"), ("listing-2", "cancelled")]),
    "market_plates_more": lambda ctx: _market("plates", added=[ctx["plate_lot"]], more=True),
    "market_cars_added": lambda ctx: _market("cars", added=[ctx["car_lot"]]),
    "market_cars_removed": lambda ctx: _market("cars", removed=[(ctx["car_lot_existing"], "removed")]),
    "duel_defended_win": lambda ctx: {"type": "duel_defended", "duel_id": f"ws-duel-{ctx['n']}",
                                      "attacker": ctx.get("attacker", ATTACKER), "won": True},
    "duel_defended_lose": lambda ctx: {"type": "duel_defended", "duel_id": f"ws-duel-{ctx['n']}",
                                       "attacker": ctx.get("attacker", ATTACKER), "won": False},
}


def build(name: str, ctx: dict) -> dict | None:
    fn = TEMPLATES.get(name)
    return fn(ctx) if fn else None
