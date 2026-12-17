"""Three maintenance reads (engines/maintenance_reads.py, 4 Dec 2026): who may call them, what they
measure from, and how they say what is not recorded."""
from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from datetime import date
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from src.app import app
from src.db import get_session
from src.engines import maintenance_reads as M
from src.engines.auth.page_map import PAGE_MAP
from test_c_report_cards import Recording


@pytest.fixture
def client():
    yield TestClient(app)
    app.dependency_overrides.clear()


ROUTES = [("GET", "/api/work-orders/turnaround"), ("GET", "/api/maintenance/ppm-schedule"), ("GET", "/api/assets/warranties")]


@pytest.mark.parametrize("method,path", ROUTES)
def test_each_read_needs_a_caller_and_belongs_to_a_page(client, method, path):
    async def _s():
        yield Recording()
    app.dependency_overrides[get_session] = _s
    r = client.request(method, path)
    assert r.status_code == 401 and r.json()["detail"]["reason"] == "missing_token"
    assert PAGE_MAP[(method, path)] == (("assets",) if "warranties" in path else ("ops",))


class Fake:
    """Answers information_schema with `cols`, aggregates with `one`, row reads with `rows`; records SQL."""
    def __init__(self, cols, one=None, rows=()):
        self.cols, self.one, self.rows, self.sql = cols, one or {}, list(rows), []

    @asynccontextmanager
    async def begin_nested(self):
        yield

    class _R:
        def __init__(self, data): self.data = data
        def scalars(self): return self
        def mappings(self): return self
        def all(self): return self.data
        def first(self): return self.data[0] if self.data else None

    async def execute(self, stmt, params=None):
        q = str(stmt)
        self.sql.append((q, params))
        if "information_schema.columns" in q:
            return self._R(list(self.cols))
        if " GROUP BY " in q or "LIMIT" in q:
            return self._R(self.rows)
        return self._R([self.one])


def test_turnaround_measures_from_the_reported_time_not_the_import_time():
    s = Fake({"reported_at", "created_at", "completed_at", "status", "wo_type", "asset_category"},
             one={"total": 10, "open": 2, "completed": 8, "avg_h": 45.71, "median_h": 32.8, "p90_h": 99.0})
    out = asyncio.run(M.read_turnaround(s, organization_id=uuid4(), building_ids=(uuid4(),), today=date(2026, 12, 4)))
    assert out["measured_from"] == "reported_at" and out["measured_to"] == "completed_at"
    assert out["totals"]["avg_completion_hours"] == 45.7 and out["totals"]["open"] == 2
    agg = next(q for q, _ in s.sql if "percentile_cont(0.5)" in q)
    assert "coalesce(w.reported_at, w.created_at)" in agg and "sv_b" in agg and "w.organization_id::text = :o" in agg


def test_turnaround_says_how_many_jobs_name_no_building():
    """15 Dec 2026: 3,606 imported jobs had no building. This total counted them, the per-building
    reports could not, and the chat spent a turn reconciling 2,075 open with 136."""
    s = Fake({"reported_at", "created_at", "completed_at", "status", "building_id"},
             one={"total": 10370, "open": 2075, "completed": 8295, "avg_h": 63.3, "median_h": 38.4, "p90_h": 139.7,
                  "no_bld": 2559, "no_bld_open": 1939})
    out = asyncio.run(M.read_turnaround(s, organization_id=uuid4(), today=date(2026, 12, 15)))
    assert out["totals"]["without_a_building"] == 2559 and out["totals"]["open_without_a_building"] == 1939
    assert any("name no building" in r and "2559" in r and "1939" in r for r in out["answer_rules"])
    agg = next(q for q, _ in s.sql if "percentile_cont(0.5)" in q)
    assert "count(*) FILTER (WHERE w.building_id IS NULL) AS no_bld" in agg
    # Nothing is said when every job has its building.
    clean = Fake({"reported_at", "completed_at", "status", "building_id"},
                 one={"total": 10, "open": 2, "completed": 8, "avg_h": 1.0, "median_h": 1.0, "p90_h": 1.0, "no_bld": 0, "no_bld_open": 0})
    out = asyncio.run(M.read_turnaround(clean, organization_id=uuid4()))
    assert "without_a_building" not in out["totals"] and not any("name no building" in r for r in out["answer_rules"])


def test_turnaround_without_a_completion_time_says_so():
    s = Fake({"created_at", "status"})
    out = asyncio.run(M.read_turnaround(s, organization_id=None))
    assert out["ok"] is False and "no raised or completed time" in out["error"]


def test_no_building_in_scope_reads_nothing():
    s = Fake({"reported_at", "completed_at", "status"}, one={"total": 0, "open": 0, "completed": 0, "avg_h": None, "median_h": None, "p90_h": None})
    asyncio.run(M.read_turnaround(s, organization_id=uuid4(), building_ids=()))
    assert all("AND FALSE" in q for q, _ in s.sql if "FROM plenum_cafm.work_orders" in q)


def test_warranties_lead_with_coverage_and_never_read_none_as_in_warranty():
    s = Fake(set(), one={"assets": 268, "dated": 0, "expired": 0, "expiring": 0, "later": 0})
    out = asyncio.run(M.read_warranties(s, organization_id=uuid4(), today=date(2026, 12, 4)))
    assert out["coverage"] == {"assets": 268, "with_warranty_date": 0, "expired": 0,
                               "expiring_within_12_months": 0, "expiring_later": 0}
    assert any("never 'no warranty has expired'" in r for r in out["answer_rules"])
    assert any("asset_warranties" in q for q, _ in s.sql), "the warranty records count too"


def test_the_ppm_states_and_the_comparison_rule():
    s = Fake(set(), one={"total": 10, "completed": 7, "completed_late": 1, "pending": 1, "overdue": 1, "missed": 1, "deferred": 0})
    out = asyncio.run(M.read_ppm_schedule(s, organization_id=uuid4(), today=date(2026, 12, 4)))
    assert out["totals"]["completion_rate_pct"] == round(100 * 7 / 9, 1), "completed / (completed + missed + overdue)"
    assert any("rate_among_all_visited_assets_pct" in r for r in out["answer_rules"])
    state = next(q for q, _ in s.sql if "count(*) AS total" in q)
    assert "p.scheduled_date < :t THEN 'overdue'" in state
