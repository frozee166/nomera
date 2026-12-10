"""Шаг 18Г: замер этапов POST /api/spin и записи после commit.

- Stages пишет одну строку: этапы, мс, обращения к базе, итог; повторный done() ничего не пишет.
- spin пишет одну строку INFO на запрос, без Telegram ID; при ошибке тоже.
- Уровень после прокрутки пишется в базу, только если он вырос (иначе $max ничего не менял бы).
- Задания, журнал лавров и реферальный бонус после commit вызываются, как и раньше."""
import asyncio
import logging
from datetime import datetime, timezone

import pytest
from bson import ObjectId
from fastapi import HTTPException

import issuing
import rarity as rr
from routes import spin as spin_route
from services.timing import Stages

UID = 987654321


def test_stages_line_and_single_log(caplog):
    t = Stages("spin")
    t.lap("load"); t.db("load")
    t.db("tx", 3); t.lap("tx")
    t.note("attempts", 1)
    line = t.line("ok")
    assert line.startswith("spin total=") and "load=" in line and "(db=1)" in line
    assert "tx=" in line and "(db=3)" in line and "attempts=1" in line and line.endswith("status=ok")
    log = logging.getLogger("test-timing")
    with caplog.at_level(logging.INFO, logger="test-timing"):
        t.done(log, "ok"); t.done(log, "again")
    msgs = [r.getMessage() for r in caplog.records if r.name == "test-timing"]
    assert len(msgs) == 1 and msgs[0].endswith("status=ok")


class _Users:
    def __init__(self):
        self.updates = []

    async def update_one(self, flt, upd, **_k):
        self.updates.append(upd)


@pytest.fixture
def env(monkeypatch):
    users = _Users()
    calls = {"tasks": 0, "ref": 0, "journal": 0}
    doc = {"_id": ObjectId(), "telegram_id": UID, "free_spins": 0, "laurels": 5, "xp": 10,
           "level": 1, "antiskip": [],
           "free_spins_updated_at": datetime.now(timezone.utc)}
    state = {"after": None}

    async def load_user(uid, timing=None):
        if timing is not None:
            timing.db("load")
        return dict(doc)

    async def gen(country, rarity, region=None, timing=None):
        g = issuing.generate_plate(country, rarity, None)
        return {**g, "country": country, "rarity": rarity, "rarity_rank": rr.RARITY_RANK[rarity],
                "region_applied": False}

    async def run_tx(cb):
        return dict(state["after"])

    async def on_spin(*a, **k):
        calls["tasks"] += 1

    async def bonus(after):
        calls["ref"] += 1

    async def journal(*a, **k):
        calls["journal"] += 1
        return True

    monkeypatch.setattr(spin_route, "_rate_limit", lambda *a: None)
    monkeypatch.setattr(spin_route, "_load_user", load_user)
    monkeypatch.setattr(spin_route, "generate_pending_plate", gen)
    monkeypatch.setattr(spin_route, "run_tx", run_tx)
    monkeypatch.setattr(spin_route, "get_users", lambda: users)
    monkeypatch.setattr(spin_route, "get_plate_reservations", lambda: None)
    monkeypatch.setattr(spin_route.tasks, "on_spin", on_spin)
    monkeypatch.setattr(spin_route.referral, "maybe_pay_activity_bonus", bonus)
    monkeypatch.setattr(spin_route, "log_transaction", journal)
    return users, calls, doc, state


def _spin():
    body = spin_route.SpinIn(country="RU", count=1, manual_claim=True)
    return asyncio.run(spin_route.spin(body, {"id": UID}))


def _spin_lines(caplog):
    return [r.getMessage() for r in caplog.records if r.name == "nomer-club.spin" and "spin total=" in r.getMessage()]


def test_spin_skips_level_write_when_not_raised_and_logs_one_line(env, caplog):
    users, calls, doc, state = env
    state["after"] = {**doc, "laurels": 4, "xp": 11, "level": 1, "total_spins": 1}
    with caplog.at_level(logging.INFO, logger="nomer-club.spin"):
        out = _spin()
    assert out["xp"] == 11 and out["level"] == 1
    assert users.updates == []                       # уровень не вырос — в базу не ходили
    assert calls == {"tasks": 1, "ref": 1, "journal": 1}
    lines = _spin_lines(caplog)
    assert len(lines) == 1
    line = lines[0]
    assert "status=ok" in line and "load=" in line and "gen=" in line and "tx=" in line and "post=" in line
    assert str(UID) not in line                      # без персональных данных


def test_spin_writes_level_when_raised(env, caplog):
    users, calls, doc, state = env
    state["after"] = {**doc, "laurels": 4, "xp": 100, "level": 1, "total_spins": 1}
    out = _spin()
    assert out["level"] == 2
    assert users.updates == [{"$max": {"level": 2}}]


def test_spin_error_still_logs_one_line(env, caplog):
    _users, _calls, doc, _state = env
    doc["laurels"] = 0                               # нет ни бесплатных, ни лавров — 400
    with caplog.at_level(logging.INFO, logger="nomer-club.spin"), pytest.raises(HTTPException):
        _spin()
    lines = _spin_lines(caplog)
    assert len(lines) == 1 and lines[0].endswith("status=http400")
