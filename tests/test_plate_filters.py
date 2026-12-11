"""Шаг 19: общие фильтры номеров склада и профиля игрока (services/plate_filters.py)."""
import asyncio
import re

import rarity as rr
from services import plate_filters as pf


def test_filter_error_order_and_none():
    assert pf.filter_error(None, None) is None
    assert pf.filter_error("rare", "RU") is None
    assert pf.filter_error("nope", "XX") == pf.ERR_RARITY      # сначала редкость
    assert pf.filter_error(None, "XX") == pf.ERR_COUNTRY
    assert pf.filter_error("", None) == pf.ERR_RARITY          # профиль: пустая строка — ошибка


def test_owner_filter_fields():
    assert pf.owner_filter(7) == {"owner_id": 7}
    flt = pf.owner_filter(7, "epic", "RU", "a001")
    assert flt["owner_id"] == 7 and flt["rarity"] == "epic" and flt["country"] == "RU"
    assert flt["key"] == {"$regex": re.escape(rr.normalize_text("a001"))}
    assert "key" not in pf.owner_filter(7, q="   ")          # пустой после нормализации


def test_owner_filter_q_max():
    long_q = "А" * 40
    assert pf.owner_filter(1, q=long_q, q_max=32)["key"]["$regex"] == re.escape(rr.normalize_text(long_q[:32]))
    assert pf.owner_filter(1, q=long_q)["key"]["$regex"] == re.escape(rr.normalize_text(long_q))


class _Plates:
    def __init__(self, rows):
        self.rows = rows

    def aggregate(self, pipeline):
        assert pipeline[0] == {"$match": {"owner_id": 5}}
        rows = self.rows

        async def gen():
            for r in rows:
                yield r
        return gen()


def test_rarity_counts_total_and_unknown():
    rows = [{"_id": "rare", "n": 3}, {"_id": "epic", "n": 2}, {"_id": "ghost", "n": 9}]
    counts = asyncio.run(pf.rarity_counts(_Plates(rows), 5))
    assert counts["rare"] == 3 and counts["epic"] == 2 and counts["total"] == 5
    assert set(counts) == set(rr.RARITIES) | {"total"}
