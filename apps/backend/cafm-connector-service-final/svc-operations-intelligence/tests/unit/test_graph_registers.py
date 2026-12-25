"""The Hoist Graph's other registers, and what is on each floor (25 Dec 2026).

GET /api/energy/graph/registers and GET /api/energy/buildings/{id}/floors. No database: the
SQL is built from introspected names and checked as text, the placing on floors is pure, and
a fake session answers the reads.
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from uuid import UUID, uuid4

import pytest

from src.engines.auth import pages as P
from src.engines.energy import graph_registers as G
from src.shared import page_filter as F

ORG, B1, B2 = str(uuid4()), str(uuid4()), str(uuid4())
SHAPE = {
    "buildings": {"exists": True, "key": "building_id",
                  "columns": {"building_id", "organization_id", "building_code"}},
    "assets": {"exists": True, "key": "id", "columns": {"id", "building_id", "section_id"}},
    "floors": {"exists": True, "key": "floor_id", "columns": {"floor_id", "building_id"}},
    "spaces": {"exists": True, "key": "space_id", "columns": {"space_id", "building_id"}},
}
UUIDS = {"organization_id": "uuid", "building_id": "uuid"}


# ── the list ──────────────────────────────────────────────────────────────────────────


def test_every_register_has_an_owner_a_group_and_a_parent_in_its_own_group():
    tables = {r.table: r for r in G.REGISTERS}
    assert len(tables) == len(G.REGISTERS), "a register is listed once"
    groups = {k for k, _ in G.GROUPS}
    for r in G.REGISTERS:
        assert F.BRANCH_PAGE.get(r.table) in P.PAGES, r.table
        assert r.group in groups, r.table
        if r.parent:
            assert tables[r.parent].group == r.group, r.table


def test_the_property_records_the_buildings_page_reads_are_all_on_the_graph():
    from src.engines.energy.building_property import SECTIONS
    tables = {r.table for r in G.REGISTERS}
    assert {s.table for specs in SECTIONS.values() for s in specs} <= tables


# ── how a register reaches a building ─────────────────────────────────────────────────


def test_a_register_with_its_own_building_reads_it_directly():
    assert G.road_to_building({"id", "building_id"}, SHAPE, set()) == ("", "t.building_id::text")


def test_a_row_without_a_building_is_where_its_asset_or_its_meter_is():
    joins, bid = G.road_to_building({"id", "asset_id"}, SHAPE, set())
    assert "plenum_cafm.assets a ON a.id::text = t.asset_id::text" in joins
    assert bid == "a.building_id::text"
    joins, bid = G.road_to_building({"meter_id", "asset_id"}, SHAPE, {"id", "building_id"})
    assert "energy_meters m" in joins and "assets" not in joins and bid == "m.building_id::text"


def test_a_building_code_counts_only_inside_its_own_company():
    joins, bid = G.road_to_building(
        {"building_code", "organization_id", "building_id"}, SHAPE, set())
    assert "b.organization_id::text = t.organization_id::text" in joins
    assert bid == "COALESCE(b.building_id::text, t.building_id::text)"
    # Without a company on the row, a code could be any company's: that road is not taken.
    assert G.road_to_building({"building_code"}, SHAPE, set()) is None


def test_a_register_nothing_ties_to_a_building_is_left_out():
    assert G.road_to_building({"id", "vendor_id"}, SHAPE, set()) is None
    assert G.count_sql("vendor_contracts", {"id": "uuid"}, SHAPE, set(), ORG) is None


def test_another_companys_row_is_not_counted_and_a_numbered_company_names_nobody():
    sql = G.count_sql("leases", {**UUIDS, "org_id": "uuid"}, SHAPE, set(), ORG)
    assert "COALESCE(t.organization_id::text, t.org_id::text) = :org" in sql
    assert ":org" not in G.count_sql(
        "asset_readings", {"asset_id": "varchar", "organization_id": "integer"}, SHAPE, set(), ORG)
    assert ":org" not in G.count_sql("units", UUIDS, SHAPE, set(), None), "a superadmin, all companies"


# ── counting ──────────────────────────────────────────────────────────────────────────


class Rows(list):
    def all(self):
        return self

    def mappings(self):
        return self


class Session:
    """Answers the reads by what the statement asks for; ``bad`` names tables that fail."""

    def __init__(self, columns, counts=None, *, bad=(), tables=None, buildings=(B1, B2)):
        self.columns, self.counts = columns, counts or {}
        self.bad, self.tables, self.buildings = set(bad), tables or {}, buildings
        self.seen: list[tuple[str, dict]] = []

    def begin_nested(self):
        class Nested:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *a):
                return False
        return Nested()

    async def execute(self, stmt, params=None):
        sql, params = str(stmt), params or {}
        self.seen.append((sql, params))
        for name in params:
            assert f":{name}" in sql, f"{name} is bound and never used"
        if "information_schema.columns" in sql:
            return Rows((t, c, k) for t, cols in self.columns.items() if t in params["t"]
                        for c, k in cols.items())
        if "pg_constraint" in sql:
            return Rows([("units", "id", "p", "1"), ("leases", "unit_id", "f", "2")])
        if "SET LOCAL" in sql:
            return Rows()
        if "FROM plenum_cafm.buildings b WHERE TRUE" in sql:
            ids = params.get("scope_building_ids")
            return Rows((b,) for b in self.buildings if ids is None or b in ids)
        if any(f"'{t}' AS reg" in sql or f"plenum_cafm.{t} t " in sql for t in self.bad):
            raise RuntimeError("cannot read")
        if "AS reg" in sql:
            return Rows((t, b, n) for t, per in self.counts.items() if f"'{t}' AS reg" in sql
                        for b, n in per.items() if b in params["b"])
        for table, rows in self.tables.items():
            if f"FROM plenum_cafm.{table} t " in sql:
                return Rows(rows)
        return Rows()


@pytest.fixture(autouse=True)
def _shape(monkeypatch):
    async def shape(session, **_):
        return SHAPE
    monkeypatch.setattr(G, "graph_shape", shape)


COLUMNS = {
    "units": {"id": "uuid", **UUIDS}, "leases": {"id": "uuid", "unit_id": "uuid", **UUIDS},
    "loans": {"id": "uuid", **UUIDS}, "bms_trends": {"id": "uuid", **UUIDS},
}


def counted(session, **kw):
    return asyncio.run(G.register_counts(session, organization_id=ORG, **kw))


def test_counts_are_per_building_and_only_for_registers_the_database_has():
    s = Session(COLUMNS, {"units": {B1: 12, B2: 3}, "leases": {B1: 9}})
    out = counted(s)
    assert [r["table"] for r in out["registers"]] == ["units", "leases", "bms_trends", "loans"]
    assert out["counts"] == {B1: {"units": 12, "leases": 9}, B2: {"units": 3}}
    assert out["uncounted"] == [] and out["relationships"] == 1
    by = {r["table"]: r for r in out["registers"]}
    assert by["units"]["rows"] == 15 and by["loans"]["rows"] == 0
    assert by["leases"]["parent"] == "units"
    assert {"name": "unit_id", "type": "uuid", "key": "FK"} in by["leases"]["columns"]
    assert [g["key"] for g in out["groups"]] == ["leasing", "energy", "finance"]


def test_a_child_whose_parent_this_database_lacks_hangs_on_the_branch():
    out = counted(Session({"leases": COLUMNS["leases"]}))
    assert out["registers"][0]["parent"] is None


def test_one_unreadable_register_is_named_and_the_rest_are_still_counted():
    s = Session(COLUMNS, {"units": {B1: 12}, "bms_trends": {B1: 400}}, bad=("loans",))
    out = counted(s)
    assert out["uncounted"] == ["loans"] and out["counts"][B1] == {"units": 12, "bms_trends": 400}
    assert next(r for r in out["registers"] if r["table"] == "loans")["rows"] is None


def test_the_long_registers_are_read_apart_and_under_a_time_limit():
    s = Session(COLUMNS, {})
    counted(s)
    together = next(q for q, _ in s.seen if "UNION ALL" in q)
    assert "bms_trends" not in together
    limits = [q for q, _ in s.seen if "SET LOCAL" in q]
    assert limits == ["SET LOCAL statement_timeout = 3000", "SET LOCAL statement_timeout TO DEFAULT"]


def test_meter_readings_are_counted_by_their_meter_and_nothing_is_cast_on_their_side():
    meters = {"id": "uuid", **UUIDS}
    sql = G.readings_sql({"meter_id": "uuid", "building_code": "text"}, meters, ORG, count=True)
    assert "t.meter_id = m.id" in sql and "t.meter_id::text" not in sql
    assert "m.organization_id::text = :org" in sql and "buildings b" not in sql
    assert "EXISTS" in G.readings_sql({"meter_id": "uuid"}, meters, ORG, count=False)
    assert G.readings_sql({"meter_id": "character varying"}, meters, ORG, count=True) is None


def test_too_many_readings_to_count_still_says_which_buildings_have_some(monkeypatch):
    monkeypatch.setattr(G, "_TOO_LONG", {})
    cols = {"energy_meters": {"id": "uuid", **UUIDS}, "meter_readings": {"meter_id": "uuid"}}

    class Slow(Session):
        async def execute(self, stmt, params=None):
            if "LATERAL" in str(stmt):
                self.seen.append((str(stmt), params))
                raise RuntimeError("canceling statement due to statement timeout")
            if "EXISTS (SELECT 1" in str(stmt):
                return Rows([("meter_readings", B1, 0)])
            return await super().execute(stmt, params)
    first = Slow(cols, {"energy_meters": {B1: 9}})
    out = counted(first)
    assert out["uncounted"] == ["meter_readings"] and out["present"] == {"meter_readings": [B1]}
    again = Slow(cols, {"energy_meters": {B1: 9}})
    assert counted(again)["present"] == {"meter_readings": [B1]}
    assert not any("LATERAL" in q for q, _ in again.seen), "the same limit is not waited out twice"
    assert F.graph_registers(out, frozenset({"buildings"}))["present"] == {}


def test_only_the_callers_buildings_are_counted():
    s = Session(COLUMNS, {"units": {B1: 12, B2: 3}})
    assert counted(s, building_ids=(UUID(B2),))["counts"] == {B2: {"units": 3}}
    s = Session(COLUMNS, {"units": {B1: 12}}, buildings=())
    assert counted(s, building_ids=())["counts"] == {}


# ── floors ────────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("label,level", [
    ("Floor 4", 4), ("Level 12", 12), ("L3", 3), ("4th floor", 4), ("7", 7), ("Ground", 0),
    ("B1", -1), ("Basement", -1), ("Server room", None), ("Lobby", None), ("", None), (None, None),
])
def test_the_storey_a_label_names(label, level):
    assert G.level_of(label) == level


def floors(**data):
    return G.place_on_floors(data)


FLOORS = [{"id": "f1", "name": "Lobby", "level": "1"}, {"id": "f2", "name": "Floor 2", "level": 2}]


def test_everything_is_tied_to_the_floor_it_is_on():
    out = floors(
        floors=FLOORS,
        building_sections=[{"id": "s2", "floor_id": None, "name": "Floor 2"},
                           {"id": "sx", "floor_id": None, "name": "Server room"}],
        spaces=[{"id": "p1", "floor_id": "f1"}, {"id": "p2", "floor_id": "f2"}],
        units=[{"id": "u1", "section_id": "s2", "floor_label": None},
               {"id": "u2", "section_id": None, "floor_label": "Floor 1"}],
        leases=[{"id": "l1", "unit_id": "u1", "tenant_id": "t1", "status": "active"},
                {"id": "l0", "unit_id": "u1", "tenant_id": "t0", "status": "expired"}],
        assets=[{"id": "a1", "section_id": "s2"}, {"id": "a2", "section_id": None}],
        work_orders=[{"asset_id": "a1", "n": 5}, {"asset_id": "a2", "n": 2}],
        energy_meters=[{"id": "m1", "section_id": "sx"}])
    by = {f["name"]: f["counts"] for f in out["floors"]}
    assert by["Lobby"] == {"spaces": 1, "units": 1}, "Floor 1 is the lobby: same storey"
    assert by["Floor 2"] == {"building_sections": 1, "spaces": 1, "units": 1, "leases": 2,
                             "tenants": 1, "assets": 1, "work_orders": 5}
    assert out["unplaced"] == {"building_sections": 1, "assets": 1, "work_orders": 2,
                               "energy_meters": 1}


def test_a_floor_only_the_units_name_is_drawn_and_said_to_be_unrecorded():
    out = floors(floors=[], units=[{"id": "u", "floor_label": "Floor 9"},
                                   {"id": "v", "floor_label": "floor  9"}])
    assert [(f["name"], f["recorded"], f["counts"]) for f in out["floors"]] == [
        ("Floor 9", False, {"units": 2})]
    assert out["unplaced"] == {}


def test_two_floors_of_one_name_take_nothing_by_label():
    twice = [{"id": "a", "name": "Podium", "level": None}, {"id": "b", "name": "Podium", "level": None}]
    out = floors(floors=twice, units=[{"id": "u", "floor_label": "Podium"}])
    assert out["unplaced"] == {"units": 1} and len(out["floors"]) == 2


def test_floors_are_in_storey_order():
    out = floors(floors=[{"id": str(n), "name": f"Floor {n}", "level": n} for n in (10, 2, -1)])
    assert [f["level"] for f in out["floors"]] == [-1, 2, 10]


def test_a_buildings_floors_are_read_for_the_company_that_owns_it():
    cols = {"floors": {"floor_id": "uuid", "name": "text", "level": "integer", "building_id": "uuid"},
            "units": {"id": "uuid", "floor_label": "text", **UUIDS}}
    tables = {"floors": [{"id": "f2", "name": "Floor 2", "level": "2"}],
              "units": [{"id": "u", "floor_label": "Floor 2"}]}
    out = asyncio.run(G.building_floors(Session(cols, tables=tables), B1, ORG))
    assert out["floors"][0]["counts"] == {"units": 1}
    assert [k["key"] for k in out["kinds"]] == ["units"], "kinds this database has"
    other = Session(cols, tables=tables, buildings=())
    out = asyncio.run(G.building_floors(other, B1, ORG))
    assert out["ok"] is False and out["status"] == 404
    assert not any("plenum_cafm.units" in q for q, _ in other.seen), "nothing of it was read"


# ── who sees what ─────────────────────────────────────────────────────────────────────


def test_a_caller_with_some_pages_gets_only_their_registers():
    out = counted(Session({**COLUMNS, "utility_bills": {"id": "uuid", **UUIDS}},
                          {"units": {B1: 1}, "utility_bills": {B1: 4}}))
    assert F.graph_registers(out, None) is out
    got = F.graph_registers(out, frozenset({"buildings"}))
    assert "utility_bills" not in [r["table"] for r in got["registers"]]
    assert got["counts"] == {B1: {"units": 1}} and got["relationships"] is None
    assert "energy" not in [g["key"] for g in got["groups"]]


def test_a_floor_shows_only_what_the_callers_pages_own():
    out = {"ok": True, "kinds": [{"key": k, "label": k} for k in ("units", "tenants", "assets")],
           "floors": [{"id": "f", "counts": {"units": 1, "tenants": 1, "assets": 9}}],
           "unplaced": {"assets": 3}, "unread": []}
    got = F.building_floors(out, frozenset({"buildings"}))
    assert got["floors"][0]["counts"] == {"units": 1, "tenants": 1} and got["unplaced"] == {}
    assert [k["key"] for k in got["kinds"]] == ["units", "tenants"]


@pytest.fixture
def client():
    from fastapi.testclient import TestClient
    from src.app import app
    from src.db import get_session

    async def _session():
        yield object()
    app.dependency_overrides[get_session] = _session
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.clear()


def as_(client, **kw):
    from src.api.routes import auth as auth_routes
    from src.engines.auth.tokens import Principal
    p = Principal(user_id=uuid4(), email="x@example.com", session_id=None, can_ingest=False,
                  issued_at=datetime.now(timezone.utc), password_changed_at=0,
                  **{"organization_id": UUID(ORG), "role": "user", "building_ids": (UUID(B1),), **kw})

    async def _p():
        return p
    client.app.dependency_overrides[auth_routes.current_principal] = _p


def test_the_routes_read_for_the_callers_company_and_buildings(client, monkeypatch):
    seen = {}

    async def registers(session, *, organization_id, building_ids):
        seen["registers"] = (str(organization_id), building_ids)
        return {"ok": True, "registers": [], "groups": [], "counts": {}}

    async def on_floors(session, building_id, organization_id):
        seen["floors"] = (building_id, str(organization_id))
        return {"ok": True, "floors": [], "kinds": []}
    monkeypatch.setattr(G, "register_counts", registers)
    monkeypatch.setattr(G, "building_floors", on_floors)
    as_(client)
    assert client.get("/api/energy/graph/registers").status_code == 200
    assert client.get(f"/api/energy/buildings/{B1}/floors").status_code == 200
    assert seen == {"registers": (ORG, (UUID(B1),)), "floors": (B1, ORG)}
    assert client.get(f"/api/energy/buildings/{B2}/floors").status_code == 403
    assert client.get(f"/api/energy/graph/registers?organization_id={uuid4()}").status_code == 403


def test_a_caller_with_no_company_is_refused_rather_than_counted_for_everyone(client):
    as_(client, organization_id=None, role="admin", building_ids=None)
    assert client.get("/api/energy/graph/registers").status_code in (400, 403)
