"""A date sent as text is bound as a date (11 Dec 2026).

The chat's records agent wrote `... WHERE l.end_date >= :start` with start = '2026-12-01'. Parameters
arrive as JSON, so the date was a string, asyncpg refused it for a date column ("invalid input for query
argument $2: '2026-12-01' ('str' object has no attribute 'toordinal')") and the route answered 500 - the
lease-expiry question could not be counted at all. An ISO date or timestamp string is now bound as a date
or a timestamp; if the query really wanted the text, it runs again with the strings as sent.
"""
from __future__ import annotations

import asyncio
import os
import sys
from datetime import date, datetime
from pathlib import Path
from uuid import UUID, uuid4

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
os.environ.setdefault("DB_URL", "postgresql+asyncpg://u:p@localhost/d")

from sqlalchemy.exc import DBAPIError  # noqa: E402

from src.services import principal as P  # noqa: E402
from src.services.database_service import DatabaseService, coerce_date_params  # noqa: E402

ORG = UUID("11111111-1111-1111-1111-111111111111")
SQL = "SELECT l.end_date FROM plenum_cafm.leases l WHERE l.end_date >= :start AND l.lease_ref <> :ref"


class _Rows:
    def fetchmany(self, n):
        return []


class _Nested:
    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


class _Session:
    def __init__(self, refuse_dates=False):
        self.calls: list[dict] = []
        self.refuse_dates = refuse_dates

    def begin_nested(self):
        return _Nested()

    async def execute(self, stmt, params=None):
        if str(stmt).lstrip().upper().startswith("SELECT L.END_DATE"):
            self.calls.append(dict(params or {}))
            if self.refuse_dates and any(isinstance(v, date) for v in (params or {}).values()):
                raise DBAPIError("SELECT", params, Exception("expected str, got date"))
        return _Rows()


def _service(monkeypatch, session):
    who = P.Principal(user_id=uuid4(), email="a@example.com", organization_id=ORG, role="admin", building_ids=None)

    async def views_exist(self):
        return True
    monkeypatch.setattr(DatabaseService, "_scoped_views_exist", views_exist)
    return DatabaseService(session, who)


def test_iso_dates_and_timestamps_become_dates_and_other_text_does_not():
    out = coerce_date_params({"start": "2026-12-01", "at": "2026-12-01T08:00:00Z", "ref": "B-751-101",
                              "n": 5, "year": "2026", "code": "2026-12"})
    assert out["start"] == date(2026, 12, 1)
    assert isinstance(out["at"], datetime) and out["at"].year == 2026
    assert out["ref"] == "B-751-101" and out["n"] == 5 and out["year"] == "2026" and out["code"] == "2026-12"


def test_a_date_parameter_reaches_the_database_as_a_date(monkeypatch):
    session = _Session()
    asyncio.run(_service(monkeypatch, session).execute_select(SQL, {"start": "2026-12-01", "ref": "x"}))
    assert session.calls[-1]["start"] == date(2026, 12, 1)


def test_a_query_that_wanted_the_text_runs_again_with_the_text(monkeypatch):
    session = _Session(refuse_dates=True)
    asyncio.run(_service(monkeypatch, session).execute_select(SQL, {"start": "2026-12-01", "ref": "x"}))
    assert session.calls[-1]["start"] == "2026-12-01"
    assert len(session.calls) == 2


class _Result:
    def __init__(self, keys, rows):
        self._keys, self._rows = keys, rows

    def keys(self):
        return self._keys

    def fetchmany(self, n):
        return self._rows[:n]


def test_two_columns_with_the_same_name_both_come_back(monkeypatch):
    # 11 Dec 2026: `SELECT category, sum(budget_amount), sum(actual_amount)` came back with one "sum" -
    # the row was built as a dict keyed by column name and the budget was overwritten by the actual.
    class _S(_Session):
        async def execute(self, stmt, params=None):
            if str(stmt).lstrip().upper().startswith("SELECT CATEGORY"):
                return _Result(["category", "sum", "sum", "count", "count"], [("income", 960000, 945000, 4, 3)])
            return _Rows()
    rows = asyncio.run(_service(monkeypatch, _S()).execute_select(
        "SELECT category, sum(budget_amount), sum(actual_amount), count(*), count(x) FROM t GROUP BY 1"))
    assert rows == [{"category": "income", "sum": 960000, "sum_2": 945000, "count": 4, "count_2": 3}]
