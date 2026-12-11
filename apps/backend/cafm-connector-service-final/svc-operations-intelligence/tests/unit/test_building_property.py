"""A building's property records: what GET /api/energy/buildings/{id}/property reads.

The route serves the Buildings page's Leasing, Finance, Projects, Staff and Affordable tabs. These
pin that every statement is built from the module's own allow-list, narrowed to the one building
and the asking company, and that a table or column this database lacks is reported, not guessed.
"""
from __future__ import annotations

import re
from uuid import uuid4

import pytest

from src.engines.energy import building_property as bp

BID, ORG = str(uuid4()), str(uuid4())


class _Result:
    def __init__(self, rows):
        self._rows = rows

    def all(self):
        return self._rows

    def mappings(self):
        return self


class FakeSession:
    """Answers information_schema from `schema`; records every other statement."""

    def __init__(self, schema: dict[str, set[str]], rows: dict[str, list[dict]] | None = None):
        self.schema, self.rows, self.seen = schema, rows or {}, []

    async def execute(self, stmt, params=None):
        sql = str(stmt)
        if "information_schema.columns" in sql:
            return _Result([(t, c) for t, cols in self.schema.items() for c in cols])
        self.seen.append((sql, dict(params or {})))
        table = re.search(r"FROM plenum_cafm\.(\w+)", sql).group(1)
        return _Result(self.rows.get(table, []))


def full_schema() -> dict[str, set[str]]:
    out: dict[str, set[str]] = {}
    for specs in bp.SECTIONS.values():
        for s in specs:
            out[s.table] = set(s.columns) | {"building_id", "organization_id"}
    out["leases"] |= {"org_id"}
    return out


def run(session):
    import asyncio
    return asyncio.run(bp.building_property(session, BID, ORG))


def test_the_sections_are_the_five_tabs_and_the_snapshot():
    assert list(bp.SECTIONS) == ["leasing", "finance", "projects", "staff", "affordable", "snapshot"]
    tables = {s.table for specs in bp.SECTIONS.values() for s in specs}
    assert {"units", "leases", "floorplans", "tenant_ledger", "budget_actuals", "invoice_payments",
            "loans", "capex_projects", "employees", "staff_monthly_summaries",
            "agency_inspections", "subsidy_receivables", "building_kpi_snapshots"} <= tables


def test_every_statement_is_built_from_the_allow_list():
    s = FakeSession(full_schema())
    run(s)
    allowed = {sp.table: set(sp.columns) for specs in bp.SECTIONS.values() for sp in specs}
    assert s.seen, "no statement ran"
    for sql, params in s.seen:
        table = re.search(r"FROM plenum_cafm\.(\w+)", sql).group(1)
        assert table in allowed, table
        selected = re.search(r"SELECT (.*?) FROM", sql, re.S).group(1)
        cols = {c.strip() for c in selected.split(",")}
        assert cols <= allowed[table], (table, cols - allowed[table])
        assert set(params) == {"b", "org"} and params == {"b": BID, "org": ORG}


def test_rows_are_narrowed_to_the_building_and_company():
    s = FakeSession(full_schema())
    run(s)
    for sql, _ in s.seen:
        assert "building_id = CAST(:b AS uuid)" in sql, sql
        if "FROM plenum_cafm.leases" in sql:
            assert "COALESCE(organization_id, org_id) = CAST(:org AS uuid)" in sql
        else:
            assert "organization_id = CAST(:org AS uuid)" in sql, sql


def test_a_table_this_database_lacks_is_unavailable_not_empty():
    schema = full_schema()
    del schema["floorplans"]
    s = FakeSession(schema)
    out = run(s)
    plans = next(e for e in out["sections"]["leasing"] if e["key"] == "floorplans")
    assert plans["unavailable"] == "table not in this database"
    assert "rows" not in plans
    assert not any("plenum_cafm.floorplans" in sql for sql, _ in s.seen)


def test_a_column_this_database_lacks_is_left_out():
    schema = full_schema()
    schema["units"].discard("floorplan_id")
    out = run(FakeSession(schema))
    units = next(e for e in out["sections"]["leasing"] if e["key"] == "units")
    assert "floorplan_id" not in units["columns"]


def test_more_than_500_rows_is_marked_truncated():
    rows = [{c: None for c in full_schema()["units"]} for _ in range(501)]
    out = run(FakeSession(full_schema(), {"units": rows}))
    units = next(e for e in out["sections"]["leasing"] if e["key"] == "units")
    assert units["truncated"] is True and len(units["rows"]) == 500 and units["count"] == 500


def test_values_come_back_as_json_and_in_column_order():
    from datetime import date
    from decimal import Decimal
    spec = next(s for s in bp.SECTIONS["finance"] if s.table == "loans")
    row = {c: None for c in spec.columns}
    row.update({"loan_number": "L-002", "current_balance": Decimal("4200000"),
                "next_payment_due": date(2027, 1, 1)})
    out = run(FakeSession(full_schema(), {"loans": [row]}))
    loans = next(e for e in out["sections"]["finance"] if e["key"] == "loans")
    got = dict(zip(loans["columns"], loans["rows"][0]))
    assert got["loan_number"] == "L-002"
    assert got["current_balance"] == 4200000
    assert got["next_payment_due"] == "2027-01-01"
    assert out["ok"] is True


def test_every_identifier_passes_the_safe_pattern():
    for specs in bp.SECTIONS.values():
        for s in specs:
            for ident in [s.table, *s.columns, *re.findall(r"[a-z_]+", s.order_by)]:
                assert bp.SAFE_IDENT.match(ident), ident


@pytest.fixture
def client(monkeypatch):
    from fastapi.testclient import TestClient
    from src.api.routes import auth as auth_routes
    from src.app import app
    from src.db import get_session

    async def _session():
        yield object()
    app.dependency_overrides[get_session] = _session
    try:
        yield TestClient(app), app, auth_routes
    finally:
        app.dependency_overrides.clear()


def test_the_route_reads_the_allocated_building_for_the_callers_company(client, monkeypatch):
    from datetime import datetime, timezone
    from uuid import UUID
    from src.engines.auth.tokens import Principal
    tc, app, auth_routes = client
    org, mine = uuid4(), uuid4()
    p = Principal(user_id=uuid4(), email="x@example.com", organization_id=org, session_id=None,
                  issued_at=datetime.now(timezone.utc), password_changed_at=0, role="user",
                  can_ingest=False, building_ids=(mine,))

    async def _p():
        return p
    app.dependency_overrides[auth_routes.current_principal] = _p
    seen = {}

    async def fake(session, building_id, organization_id):
        seen.update(building_id=building_id, organization_id=organization_id)
        return {"ok": True, "sections": {}}
    monkeypatch.setattr(bp, "building_property", fake)
    r = tc.get(f"/api/energy/buildings/{mine}/property")
    assert r.status_code == 200, r.text[:300]
    assert UUID(seen["building_id"]) == mine and UUID(seen["organization_id"]) == org
