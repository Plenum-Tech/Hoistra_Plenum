"""One route per section of the property records, running a report kept by name (14 Dec 2026).

The records agent used to write these queries and send them to the SELECT route. They are now in
services/property_reports.json; a caller sends a section and a report name. These hold the
catalogue to what the SELECT route would accept, the route to the stored SQL, and a named building
to a bind parameter.
"""
from __future__ import annotations

import os
import re
from uuid import uuid4

os.environ.setdefault("DB_URL", "postgresql+asyncpg://u:p@localhost/db")

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from src.api.routes import tables  # noqa: E402
from src.app import app  # noqa: E402
from src.services import principal as P  # noqa: E402
from src.services import property_reports as R  # noqa: E402

ALL = [(s, r) for s in R.SECTIONS.values() for r in s.reports.values()]


class FakeSvc:
    """Stands where DatabaseService does: records what it was asked to run."""

    def __init__(self, rows=None):
        self.ran: list[tuple[str, dict]] = []
        self.rows = rows if rows is not None else [{"building_code": "B-1", "building": "One", "n": 1},
                                                   {"building_code": "B-2", "building": "Two", "n": 2}]

    async def execute_select(self, sql, params=None):
        self.ran.append((sql, dict(params or {})))
        return list(self.rows)


@pytest.fixture
def served():
    svc = FakeSvc()
    admin = P.Principal(user_id=uuid4(), email="a@example.com", organization_id=uuid4(), role="admin",
                        building_ids=None)
    app.dependency_overrides[P.require_admin] = lambda: admin
    app.dependency_overrides[tables._admin_svc] = lambda: svc
    try:
        yield TestClient(app, raise_server_exceptions=False), svc
    finally:
        app.dependency_overrides.clear()


# ── the catalogue ───────────────────────────────────────────────────────────

def test_fourteen_sections_and_eighty_five_reports():
    assert len(R.SECTIONS) == 14 and len(ALL) == 85
    assert len({r.id for _, r in ALL}) == 85
    for s in R.SECTIONS.values():
        assert s.tool == "property_" + s.slug.replace("-", "_") and s.api == "/api/property-records/" + s.slug
        assert re.fullmatch(r"[a-z]+(-[a-z]+)*", s.slug)


@pytest.mark.parametrize("section, report", ALL, ids=[r.id for _, r in ALL])
def test_a_report_is_one_read_the_select_route_accepts(section, report):
    sql = report.sql
    assert sql.upper().startswith(("SELECT", "WITH")) and ";" not in sql
    assert not re.search(r"\b(INSERT|UPDATE|DELETE|DROP|ALTER|TRUNCATE|GRANT)\b", sql, flags=re.I)
    assert report.building_filter in R.FILTERS
    assert R._BUILDINGS in sql, "every report reads the company's buildings, which is what bounds it"
    assert not re.search(r"(?<!:):[a-z_]+", sql.replace("'HH24:MI'", "")), "no bind parameter of its own"
    assert ("building_code" in sql) == (report.building_filter != "none")


def test_naming_a_building_binds_it_and_never_writes_it_into_the_sql():
    hostile = "B-1'; DROP TABLE plenum_cafm.buildings; --"
    for _, report in ALL:
        sql, params = report.statement(hostile)
        assert hostile not in sql and "DROP" not in sql
        if report.building_filter == "join":
            assert params == {"building": hostile} and ":building" in sql and R._BUILDINGS not in sql
        else:
            assert (sql, params) == (report.sql, {})
        assert report.statement(None) == (report.sql, {})


# ── the routes ──────────────────────────────────────────────────────────────

def test_every_section_has_its_route(served):
    client, _ = served
    index = client.get("/api/property-records").json()["sections"]
    assert [s["section"] for s in index] == list(R.SECTIONS)
    for s in R.SECTIONS.values():
        listing = client.get(s.api)
        assert listing.status_code == 200 and listing.json()["tool"] == s.tool
        assert [r["report"] for r in listing.json()["reports"]] == list(s.reports)


def test_a_report_runs_the_stored_sql_and_returns_its_rows(served):
    client, svc = served
    for section, report in ALL:
        svc.ran.clear()
        body = client.get(section.api, params={"report": report.name}).json()
        assert svc.ran == [(report.sql, {})], report.id
        assert body["rows"] == svc.rows and body["count"] == 2 and body["id"] == report.id
        assert body["answer_must_say"] == report.answer_must_say and body["building"] is None


def test_a_named_building_narrows_each_kind_of_report(served):
    client, svc = served
    by = {r.building_filter: (s, r) for s, r in ALL}
    s, r = by["join"]
    body = client.get(s.api, params={"report": r.name, "building": "B-2"}).json()
    assert svc.ran[-1][1] == {"building": "B-2"} and ":building" in svc.ran[-1][0] and body["note"] is None
    s, r = by["rows"]
    body = client.get(s.api, params={"report": r.name, "building": "two"}).json()
    assert svc.ran[-1] == (r.sql, {}) and [x["building_code"] for x in body["rows"]] == ["B-2"] and body["count"] == 1
    s, r = by["none"]
    body = client.get(s.api, params={"report": r.name, "building": "B-2"}).json()
    assert svc.ran[-1] == (r.sql, {}) and body["count"] == 2 and body["note"] == R.NOT_PER_BUILDING


def test_an_unknown_report_or_section_is_not_found(served):
    client, svc = served
    assert client.get("/api/property-records/leasing", params={"report": "no_such"}).status_code == 404
    assert client.get("/api/property-records/no-such-section").status_code == 404
    assert svc.ran == []


@pytest.mark.parametrize("role", ["user", "consultant"])
def test_only_an_administrator_reads_them(role):
    caller = P.Principal(user_id=uuid4(), email="u@example.com", organization_id=uuid4(), role="user",
                         building_ids=None, access_role="consultant" if role == "consultant" else None)

    async def _dep():
        return caller
    app.dependency_overrides[P.current_principal] = _dep
    try:
        client = TestClient(app, raise_server_exceptions=False)
        assert client.get("/api/property-records").status_code == 403
        assert client.get("/api/property-records/leasing", params={"report": "stacking_plan"}).status_code == 403
    finally:
        app.dependency_overrides.clear()


def test_signed_out_is_refused():
    client = TestClient(app, raise_server_exceptions=False)
    assert client.get("/api/property-records/leasing").status_code == 401


# ── 15 Dec 2026: the reports read the field that holds the data ──────────────────────────────────
# Asked in the live chat, three work-order questions came back "category not recorded" for 7,687 of
# 7,813 jobs, trade-out had "unit type not recorded" outside one building, and energy by category
# covered one building of twelve. The data was there: a job's trade is its asset's category, every
# unit has a unit_type, and a sub-meter's description names what it feeds.

def _report(section: str, name: str):
    return R.SECTIONS[section].reports[name]


@pytest.mark.parametrize("name", ["completion_time_by_category", "category_share_all", "category_share_open"])
def test_a_work_orders_category_is_its_assets_trade(name):
    sql = _report("work-orders-and-planned-maintenance", name).sql
    assert "w.maintenance_type AS category" not in sql
    assert "LEFT JOIN plenum_cafm.assets a ON a.id = w.asset_id" in sql
    assert "LEFT JOIN plenum_cafm.asset_categories ac ON ac.id = a.category_id" in sql
    assert "split_part(COALESCE(a.category, ac.name), ' · ', 1)" in sql
    # A job type is not a category, and a job with neither is named as such, never dropped.
    assert "'reactive'" in sql and "'Not recorded'" in sql
    # Still narrowed by the building join, and still one read with no bind name hidden in it.
    assert R._BUILDINGS in sql
    assert not re.search(r"(?<!:):[a-z_]", sql.replace("::", ""))


def test_trade_out_falls_back_to_the_units_own_type():
    sql = _report("leasing", "trade_out_by_unit_type").sql
    assert "COALESCE(f.floorplan_code, u.unit_type) AS unit_type" in sql


def test_energy_by_category_reads_every_sub_meter_not_four_names():
    report = _report("energy", "usage_by_category")
    sql = report.sql
    assert "em.description IN ('HVAC', 'Lighting', 'Pumps', 'Other') AND" not in sql   # the old filter
    assert "WHERE em.is_sub_meter" in sql
    for label in ("'HVAC'", "'Pumps'", "'Lifts'", "'Lighting'", "'Floor and tenant supply'", "'Not described'", "'Other'"):
        assert label in sql
    # No "(?:" group: SQLAlchemy would read ":ahu" as a bind name.
    assert "(?:" not in sql and not re.search(r"(?<!:):[a-z_]", sql.replace("::", ""))
    assert "last_read" in sql and "part-read" in report.answer_must_say
