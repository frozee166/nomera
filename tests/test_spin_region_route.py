"""Шаг 12А: проверка региона в POST /api/spin и в стенде (без базы данных)."""
import asyncio
import json
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

import pytest

from routes import spin as spin_route
from tools.preview import server as preview


@pytest.fixture
def no_db(monkeypatch):
    """Любое обращение к базе = попытка списания: тест должен упасть."""
    def forbidden(*args, **kwargs):
        raise AssertionError("база не должна использоваться")

    for name in ("get_users", "get_plates", "get_plate_reservations", "_load_user"):
        monkeypatch.setattr(spin_route, name, forbidden)
    monkeypatch.setattr(spin_route, "_rate_limit", lambda uid: None)


def _call(**body):
    return asyncio.run(spin_route.spin(spin_route.SpinIn(**body), {"id": 1}))


def test_invalid_region_is_rejected_before_any_spend(no_db):
    for country, region in (("RU", "999"), ("KZ", "2"), ("GE", "77")):
        response = _call(country=country, count=1, manual_claim=True, region=region)
        assert response.status_code == 400
        assert json.loads(response.body)["code"] == "invalid_region"


@pytest.mark.parametrize("count", [1, 10])
def test_legacy_spin_without_manual_claim_is_closed(no_db, count):
    """Шаг 13Б: старая прокрутка без manual_claim закрыта, база не трогается (ничего не списано)."""
    response = _call(country="RU", count=count)
    assert response.status_code == 410
    data = json.loads(response.body)
    assert data["code"] == "client_outdated"
    assert "Обновите приложение" in data["error"]


def test_stand_closes_legacy_spin_too(stand):
    status, data = stand("spin", {"country": "RU", "count": 10})
    assert status == 410 and data["code"] == "client_outdated"


@pytest.mark.parametrize("raw, expected", [(None, None), ("случайный", None), ("77", "77")])
def test_region_is_passed_to_manual_spin(no_db, monkeypatch, raw, expected):
    seen = []

    async def fake_manual(body, uid, region=None, t=None):   # t — замер этапов (шаг 18Г)
        seen.append(region)
        return {}

    monkeypatch.setattr(spin_route, "_spin_manual", fake_manual)
    _call(country="RU", count=1, manual_claim=True, region=raw)
    assert seen == [expected]


@pytest.fixture
def stand():
    preview.SCENARIO_STATES.clear()
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), preview.PreviewHandler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()

    def request(path, body=None):
        url = f"http://127.0.0.1:{httpd.server_address[1]}/api/{path}"
        data = None if body is None else json.dumps(body).encode("utf-8")
        try:
            with urllib.request.urlopen(urllib.request.Request(url, data=data), timeout=5) as response:
                return response.status, json.load(response)
        except urllib.error.HTTPError as error:
            return error.code, json.load(error)

    yield request
    httpd.shutdown()
    httpd.server_close()
    preview.SCENARIO_STATES.clear()


def test_stand_regions_and_invalid_region_does_not_spend(stand):
    status, data = stand("spin/regions")
    assert status == 200 and data["countries"]["GE"] == []
    assert {"code": "01", "name": "Республика Адыгея", "all_rarities": True} in data["countries"]["RU"]
    assert {"code": "77", "name": "Москва", "all_rarities": False} in data["countries"]["RU"]

    before = stand("spin/status")[1]
    status, error = stand("spin", {"country": "RU", "count": 1, "manual_claim": True, "region": "999"})
    assert status == 400 and error["code"] == "invalid_region"
    after = stand("spin/status")[1]
    assert (after["free_spins"], after["laurels"]) == (before["free_spins"], before["laurels"])


def test_stand_preview_plate_region_rule():
    for country in ("RU", "UA", "BY", "KZ"):
        for item in preview.region_rules.selectable_regions(country):
            plate = preview._preview_plate(country, 0, "epic", item["code"])
            assert plate["region"] == item["code"]
    assert preview._preview_plate("RU", 0, "common", "77")["region"] != "77"
    assert preview._preview_plate("RU", 0, "common", "52")["region"] == "52"


def test_stand_random_region_sticks_for_two_spins(stand):
    """«Случайный»: клиент выбирает регион с all_rarities и шлёт его; оба прокрута дают этот регион."""
    regions = stand("spin/regions")[1]["countries"]["RU"]
    code = next(x["code"] for x in regions if x["all_rarities"])
    got = []
    for _ in range(2):
        status, data = stand("spin", {"country": "RU", "count": 1, "manual_claim": True, "region": code})
        assert status == 200 and data["region_applied"] is True
        got.append(data["pending"]["plate"]["display"].rsplit(" ", 1)[1])
    assert got == [code, code]


def test_stand_any_region_varies():
    """Без выбора («Любой регион») стенд тоже даёт разные регионы, как боевой генератор."""
    seen = {preview._preview_plate("RU", i, "common")["region"] for i in range(10)}
    assert len(seen) > 1
