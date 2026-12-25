"""The rest of the Hoist Graph: every other register that holds a building's records.

The graph was drawn from ten tables (building_rollup.child_counts): floors, spaces, assets,
equipment, meters, work orders, documents, certificates, contracts, invoices. Since then the
property registers arrived (leasing, finance, projects, staff, affordable housing) and the
maintenance and energy ones filled up, and none of them was on the graph: a building with
forty leases and a year of budget drew exactly like one with neither.

Two reads, both for the asking company and both read-only:

``register_counts``  how many rows each register holds, per building
``building_floors``  one building's floors, each with what is tied to it

Three rules, the same as the rest of the graph:

* **Introspected, not assumed.** Every table and column is checked against
  information_schema first. A register this database does not have is left out, not zero.
* **Counted, none, and not counted are three answers.** A register that could not be counted
  is named in ``uncounted``; a building missing from a counted register has none.
* **A row is tied to a floor by a link or by its label, never by a guess.** What cannot be
  tied is reported in ``unplaced`` with its number, so the floors never look complete when
  they are not.
"""
from __future__ import annotations

import re
import time
from dataclasses import dataclass
from typing import Any, Iterable
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from ...core.logging import get_logger
from ..auth import access
from .building_rollup import graph_shape

log = get_logger(__name__)

SCHEMA = "plenum_cafm"

#: The branches the registers hang under, in the order the graph draws them. floors, assets
#: and contracts are the graph's own branches: a register under one joins it there.
GROUPS: tuple[tuple[str, str], ...] = (
    ("floors", "Floors"), ("leasing", "Leasing"), ("assets", "Assets"), ("energy", "Energy"),
    ("contracts", "Contracts"), ("finance", "Finance"), ("projects", "Projects"),
    ("staff", "Staff"), ("affordable", "Affordable"), ("record", "Building record"),
)


@dataclass(frozen=True)
class Register:
    table: str
    label: str
    group: str
    #: The register its rows hang off, when that is not the branch itself.
    parent: str | None = None


def _r(group: str, *rows: tuple[str, ...]) -> list[Register]:
    return [Register(r[0], r[1], group, r[2] if len(r) > 2 else None) for r in rows]


#: Who may see each one is shared/page_filter.BRANCH_PAGE's to say; a test holds the two equal.
REGISTERS: tuple[Register, ...] = tuple(
    _r("floors", ("building_sections", "Sections"))
    + _r("leasing",
         ("units", "Units"), ("leases", "Leases", "units"), ("tenants", "Tenants", "leases"),
         ("tenant_ledger", "Rent ledger", "leases"), ("floorplans", "Floor plans", "units"))
    + _r("assets",
         ("asset_warranties", "Warranties"), ("maintenance_plans", "Maintenance plans"),
         ("ppm_visits", "PPM visits"), ("inspections", "Asset inspections"),
         ("asset_readings", "Asset readings"))
    + _r("energy",
         ("energy_meters", "Energy meters"), ("meter_readings", "Meter readings", "energy_meters"),
         ("energy_tariff_history", "Tariff history", "energy_meters"),
         ("usage_expectations", "Usage expectations", "energy_meters"),
         ("utility_bills", "Utility bills"), ("energy_supply_contracts", "Supply contracts"),
         ("weather_degree_days", "Degree days"), ("bms_trends", "BMS trends"),
         ("chiller_design_specs", "Chiller design figures"),
         ("chiller_performance_readings", "Chiller readings"))
    + _r("contracts", ("vendor_contracts", "Vendor contracts"))
    + _r("finance",
         ("budget_actuals", "Budget and actuals"), ("invoice_payments", "Payables"),
         ("loans", "Loans"),
         ("loan_insurance_requirements", "Lender insurance terms", "loans"),
         ("insurance_policies", "Insurance policies"),
         ("insurance_claims", "Insurance claims", "insurance_policies"),
         ("property_tax_assessments", "Property tax"), ("property_valuations", "Valuations"),
         ("ownership_transfers", "Ownership"),
         ("acquisition_assessments", "Acquisition reports"))
    + _r("projects",
         ("capex_projects", "Capital projects"),
         ("capex_project_assets", "Project assets", "capex_projects"))
    + _r("staff",
         ("employees", "Staff"), ("staff_shifts", "Shifts", "employees"),
         ("timesheets", "Timesheets", "employees"),
         ("staff_overtime_snapshots", "Overtime", "employees"),
         ("staff_monthly_summaries", "Monthly summaries"))
    + _r("affordable",
         ("affordable_programs", "Programmes"),
         ("agency_inspections", "Agency inspections", "affordable_programs"),
         ("inspection_deficiencies", "Deficiencies", "agency_inspections"),
         ("tenant_recertifications", "Recertifications", "affordable_programs"),
         ("subsidy_receivables", "Subsidy", "affordable_programs"))
    + _r("record",
         ("building_profiles", "Profile"), ("building_kpi_snapshots", "KPI snapshots"),
         ("building_violations", "Violations"), ("regulatory_filings", "Regulatory filings"))
)

#: Read on their own and under a time limit: a year of half-hourly readings must not hold up
#: the forty small registers beside it, nor the page waiting for them.
HEAVY = frozenset({"meter_readings", "bms_trends", "asset_readings",
                   "chiller_performance_readings"})
HEAVY_TIMEOUT_MS = 3000

_SAFE = re.compile(r"^[a-z_][a-z0-9_]{0,62}$")
for _reg in REGISTERS:  # fail at import, never at request time
    if not _SAFE.match(_reg.table):
        raise ValueError(f"unsafe identifier in REGISTERS: {_reg.table!r}")


# ── what this database has ─────────────────────────────────────────────────────────────


async def _columns(
    session: AsyncSession, tables: Iterable[str]
) -> dict[str, list[tuple[str, str]]]:
    """table -> its (column, type) pairs, in the table's own order."""
    rows = (await session.execute(
        text("""SELECT table_name, column_name, data_type FROM information_schema.columns
                 WHERE table_schema = 'plenum_cafm' AND table_name = ANY(CAST(:t AS text[]))
                 ORDER BY table_name, ordinal_position"""),
        {"t": sorted(tables)},
    )).all()
    have: dict[str, list[tuple[str, str]]] = {}
    for table, column, kind in rows:
        have.setdefault(str(table), []).append((str(column), str(kind)))
    return have


async def _keys(
    session: AsyncSession, tables: Iterable[str], own: set[str]
) -> tuple[dict[tuple[str, str], str], int]:
    """(table, column) -> "PK" or "FK", and how many foreign keys these tables declare beyond
    those of ``own``, the tables GET /graph/shape already counts."""
    try:
        async with session.begin_nested():
            rows = (await session.execute(
                text("""SELECT r.relname, a.attname, c.contype::text, c.oid::text
                          FROM pg_constraint c
                          JOIN pg_class r ON r.oid = c.conrelid
                          JOIN pg_namespace n ON n.oid = r.relnamespace
                          JOIN pg_attribute a ON a.attrelid = r.oid AND a.attnum = ANY(c.conkey)
                         WHERE n.nspname = 'plenum_cafm' AND c.contype IN ('p', 'f')
                           AND r.relname::text = ANY(CAST(:t AS text[]))"""),
                {"t": sorted(tables)},
            )).all()
    except Exception as exc:  # noqa: BLE001 — a key badge must not cost the counts
        log.warning("graph_registers.keys_failed", error=str(exc)[:200])
        return {}, 0
    keys: dict[tuple[str, str], str] = {}
    links = set()
    for table, column, kind, oid in rows:
        if str(kind) == "f" and str(table) not in own:
            links.add(str(oid))
        if str(kind) == "p" or (str(table), str(column)) not in keys:
            keys[(str(table), str(column))] = "PK" if str(kind) == "p" else "FK"
    return keys, len(links)


# ── how a register reaches a building ──────────────────────────────────────────────────


def road_to_building(
    columns: set[str], shape: dict[str, Any], meters: set[str]
) -> tuple[str, str] | None:
    """(joins, building expression) for a register, or None when nothing ties it to one.

    Tried in this order, the first that names a building winning row by row: the building's
    code (PPM visits are filed by it, and their own building_id is not kept), the row's own
    building_id, its meter's building, its asset's. A code is only a building's within one
    company, so that road also matches the company; a row with none recorded does not take it.

    Pure string-building over introspected names, so it is tested without a database.
    """
    joins: list[str] = []
    found: list[str] = []
    buildings, assets = shape.get("buildings") or {}, shape.get("assets") or {}
    bcols = buildings.get("columns") or set()
    if {"building_code", "organization_id"} <= columns \
            and buildings.get("exists") and {"building_code", "organization_id"} <= bcols:
        joins.append(
            f"LEFT JOIN {SCHEMA}.buildings b ON b.building_code::text = t.building_code::text "
            "AND b.organization_id::text = t.organization_id::text"
        )
        found.append(f"b.{buildings.get('key') or 'building_id'}::text")
    if "building_id" in columns:
        found.append("t.building_id::text")
    if "meter_id" in columns and "building_id" not in columns and {"id", "building_id"} <= meters:
        joins.append(f"LEFT JOIN {SCHEMA}.energy_meters m ON m.id::text = t.meter_id::text")
        found.append("m.building_id::text")
    elif "asset_id" in columns and assets.get("exists") \
            and "building_id" in (assets.get("columns") or set()):
        joins.append(f"LEFT JOIN {SCHEMA}.assets a "
                     f"ON a.{assets.get('key') or 'id'}::text = t.asset_id::text")
        found.append("a.building_id::text")
    if not found:
        return None
    return " ".join(joins), found[0] if len(found) == 1 else f"COALESCE({', '.join(found)})"


def company_filter(columns: dict[str, str], organization_id: Any) -> str:
    """A row belongs to the company its own column names; where none is recorded, to its
    building's, which the caller has already narrowed to. Some older tables number their
    companies: a number cannot name one here, so it counts as none recorded."""
    own = [f"t.{c}::text" for c in ("organization_id", "org_id")
           if c in columns and "int" not in columns[c].lower()]
    if organization_id is None or not own:
        return ""
    stamp = own[0] if len(own) == 1 else f"COALESCE({', '.join(own)})"
    return f" AND ({stamp} IS NULL OR {stamp} = :org)"


def count_sql(table: str, columns: dict[str, str], shape: dict[str, Any], meters: set[str],
              organization_id: Any) -> str | None:
    """How many rows of one register each of the asked-for buildings has."""
    road = road_to_building(set(columns), shape, meters)
    if road is None:
        return None
    joins, bid = road
    return (f"SELECT '{table}' AS reg, {bid} AS bid, count(*) AS n "
            f"FROM {SCHEMA}.{table} t {joins} WHERE {bid} = ANY(CAST(:b AS text[]))"
            f"{company_filter(columns, organization_id)} GROUP BY 2")


def readings_sql(columns: dict[str, str], meters: dict[str, str], organization_id: Any,
                 *, count: bool) -> str | None:
    """Meter readings per building, meter by meter: how many, or only whether there are any.

    Millions of rows, so nothing is joined or cast on their side: each of the company's own
    meters is looked up by the readings' meter index. A reading belongs to its meter. None when
    this database keys the two differently; the general road is taken then.
    """
    if not {"id", "building_id"} <= set(meters) or columns.get("meter_id") != meters["id"]:
        return None
    mine = company_filter(meters, organization_id).replace("t.", "m.")
    each = f"FROM {SCHEMA}.meter_readings t WHERE t.meter_id = m.id"
    if not count:
        return (f"SELECT 'meter_readings' AS reg, m.building_id::text AS bid, 0 AS n "
                f"FROM {SCHEMA}.energy_meters m WHERE m.building_id::text = ANY(CAST(:b AS text[]))"
                f"{mine} AND EXISTS (SELECT 1 {each}) GROUP BY 2")
    return (f"SELECT 'meter_readings' AS reg, m.building_id::text AS bid, sum(c.n)::bigint AS n "
            f"FROM {SCHEMA}.energy_meters m CROSS JOIN LATERAL (SELECT count(*) AS n {each}) c "
            f"WHERE m.building_id::text = ANY(CAST(:b AS text[])){mine} "
            f"GROUP BY 2 HAVING sum(c.n) > 0")


#: (company, register) -> when a long register last ran out of time. It is not tried again for
#: a while: the page would wait out the same limit on every open.
_TOO_LONG: dict[tuple[str, str], float] = {}
TOO_LONG_FOR_S = 900.0


async def _company_buildings(session: AsyncSession, shape: dict[str, Any], organization_id: Any,
                             building_ids: tuple[UUID, ...] | None) -> list[str]:
    """The buildings this caller may be counted for: the company's, less any not allocated."""
    info = shape.get("buildings") or {}
    if not info.get("exists"):
        return []
    key = info.get("key") or "building_id"
    where, params = "", {}
    if organization_id is not None and "organization_id" in info["columns"]:
        where, params = " AND b.organization_id::text = :org", {"org": str(organization_id)}
    allowed, more = access.building_predicate(building_ids, f"b.{key}")
    rows = (await session.execute(
        text(f"SELECT b.{key}::text FROM {SCHEMA}.buildings b WHERE TRUE{where}{allowed}"),
        {**params, **more},
    )).all()
    return [str(r[0]) for r in rows]


async def _count(session: AsyncSession, sql: str, params: dict[str, Any],
                 timeout_ms: int | None = None) -> list[tuple[str, str, int]] | None:
    """The rows of one count statement, or None when it could not be read."""
    try:
        async with session.begin_nested():
            if timeout_ms:
                await session.execute(text(f"SET LOCAL statement_timeout = {int(timeout_ms)}"))
            rows = (await session.execute(text(sql), params)).all()
            if timeout_ms:
                await session.execute(text("SET LOCAL statement_timeout TO DEFAULT"))
        return [(str(r[0]), str(r[1]), int(r[2])) for r in rows]
    except Exception as exc:  # noqa: BLE001 — one register must never lose the others
        log.warning("graph_registers.count_failed", error=str(exc)[:200], sql=sql[:100])
        return None


async def register_counts(session: AsyncSession, *, organization_id: Any = None,
                          building_ids: tuple[UUID, ...] | None = None) -> dict[str, Any]:
    """Every register this database has, and how many rows each building holds in it."""
    shape = await graph_shape(session)
    tables = [r.table for r in REGISTERS]
    have = await _columns(session, {*tables, "energy_meters"})
    counted_already = {t for t, info in shape.items() if info.get("exists")}
    keys, links = await _keys(session, [t for t in tables if t in have], counted_already)
    names = {t: dict(cols) for t, cols in have.items()}
    meters = set(names.get("energy_meters", {}))
    buildings = await _company_buildings(session, shape, organization_id, building_ids)
    params: dict[str, Any] = {"b": buildings}
    if organization_id is not None:
        params["org"] = str(organization_id)

    shown, light, heavy = [], {}, {}
    for reg in REGISTERS:
        if reg.table not in have:
            continue
        sql = count_sql(reg.table, names[reg.table], shape, meters, organization_id)
        if sql is None:
            continue
        shown.append(reg)
        (heavy if reg.table in HEAVY else light)[reg.table] = sql
    # A parameter no statement names is refused by the driver.
    def bound(sql: str) -> dict[str, Any]:
        return {k: v for k, v in params.items() if f":{k}" in sql}

    counts: dict[str, dict[str, int]] = {}
    uncounted: list[str] = []
    present: dict[str, list[str]] = {}

    def keep(rows: list[tuple[str, str, int]]) -> None:
        for table, bid, n in rows:
            counts.setdefault(bid, {})[table] = n

    if buildings and light:
        together = " UNION ALL ".join(light.values())
        rows = await _count(session, together, bound(together))
        if rows is not None:
            keep(rows)
        else:  # one bad register: read them one at a time and lose only that one
            for table, sql in light.items():
                rows = await _count(session, sql, bound(sql))
                uncounted.append(table) if rows is None else keep(rows)
    if buildings:
        for table, sql in heavy.items():
            probe = None
            if table == "meter_readings":
                own = (names[table], names.get("energy_meters", {}), organization_id)
                sql = readings_sql(*own, count=True) or sql
                probe = readings_sql(*own, count=False)
            slow = (str(organization_id), table)
            rows = None
            if time.monotonic() - _TOO_LONG.get(slow, float("-inf")) > TOO_LONG_FOR_S:
                rows = await _count(session, sql, bound(sql), HEAVY_TIMEOUT_MS)
                if rows is None:
                    _TOO_LONG[slow] = time.monotonic()
            if rows is not None:
                keep(rows)
                continue
            uncounted.append(table)
            # Too many to count in time is still worth saying where there are some.
            if probe:
                found = await _count(session, probe, bound(probe), HEAVY_TIMEOUT_MS)
                present[table] = sorted(bid for _, bid, _ in found or [])

    used = {r.group for r in shown}
    return {
        "ok": True,
        "groups": [{"key": k, "label": label} for k, label in GROUPS if k in used],
        "registers": [{
            "table": r.table, "label": r.label, "group": r.group,
            # A parent this database lacks leaves its child on the branch itself.
            "parent": r.parent if any(p.table == r.parent for p in shown) else None,
            "columns": [{"name": c, "type": kind, "key": keys.get((r.table, c), "")}
                        for c, kind in have[r.table]],
            "rows": (None if r.table in uncounted
                     else sum(c.get(r.table, 0) for c in counts.values())),
        } for r in shown],
        "counts": counts,
        "uncounted": uncounted,
        # The buildings known to have some of an uncounted register, where that could be asked.
        "present": present,
        "relationships": links,
    }


# ── one building's floors ──────────────────────────────────────────────────────────────

#: What a floor can hold, in the order it is drawn.
FLOOR_KINDS: tuple[tuple[str, str], ...] = (
    ("spaces", "Spaces"), ("building_sections", "Sections"), ("units", "Units"),
    ("leases", "Leases"), ("tenants", "Tenants"), ("assets", "Assets"),
    ("work_orders", "Work orders"), ("energy_meters", "Energy meters"),
)

_NUMBERED = re.compile(
    r"^(?:floor|level|lvl|flr|fl|l|f)?[\s.\-#]*(\d{1,3})(?:st|nd|rd|th)?(?:\s*(?:floor|level))?$")
_BASEMENT = re.compile(r"^(?:basement|b)[\s.\-]*(\d{1,2})?$")


def _norm(label: Any) -> str:
    return re.sub(r"\s+", " ", str(label or "").strip()).casefold()


def level_of(label: Any) -> int | None:
    """The storey a label names: "Floor 4", "Level 4", "L4", "4th floor" are 4; "Ground" is
    0; "B1" is -1. None for a label that names something else ("Server room")."""
    s = _norm(label)
    if not s:
        return None
    if s in ("ground", "ground floor", "g", "gf"):
        return 0
    m = _BASEMENT.match(s)
    if m:
        return -int(m.group(1) or 1)
    m = _NUMBERED.match(s)
    return int(m.group(1)) if m else None


def _int(v: Any) -> int | None:
    try:
        return int(float(str(v)))
    except (TypeError, ValueError):
        return None


def place_on_floors(data: dict[str, list[dict[str, Any]] | None]) -> dict[str, Any]:
    """Tie one building's rows to its floors. Pure: rows in, floors out.

    ``data`` holds a list of rows per kind, or None for a kind that could not be read. A unit
    names its floor by its section or by its label; a lease and its tenant are where the unit
    is; a work order is where its asset is. A label naming a storey no floor row records still
    makes a floor (``recorded`` False): the units say it is there.
    """
    floors: list[dict[str, Any]] = []
    by_id: dict[str, dict] = {}
    by_name: dict[str, list[dict]] = {}
    by_level: dict[int, list[dict]] = {}

    def add(fid: str, name: str, level: int | None, area: Any, recorded: bool) -> dict:
        f = {"id": fid, "name": name, "level": level,
             "area_sqft": float(area) if area is not None else None,
             "recorded": recorded, "counts": {}}
        floors.append(f)
        by_id[fid] = f
        by_name.setdefault(_norm(name), []).append(f)
        if level is not None:
            by_level.setdefault(level, []).append(f)
        return f

    for r in data.get("floors") or []:
        level = _int(r.get("level"))
        name = str(r.get("name") or (f"Floor {level}" if level is not None else "Floor"))
        add(str(r["id"]), name, level if level is not None else level_of(name),
            r.get("gross_area_sqft"), True)

    def one(hits: list[dict] | None) -> dict | None:
        return hits[0] if hits and len(hits) == 1 else None  # two floors of one name: neither

    def by_label(label: Any, *, make: bool = False) -> dict | None:
        if not _norm(label):
            return None
        hit = one(by_name.get(_norm(label)))
        level = level_of(label)
        if hit is None and level is not None:
            hit = one(by_level.get(level))
        if hit is None and make and _norm(label) not in by_name and level not in by_level:
            hit = add("label:" + _norm(label), str(label).strip(), level, None, False)
        return hit

    unplaced: dict[str, int] = {}

    def tally(kind: str, floor: dict | None, n: int = 1) -> None:
        if floor is None:
            unplaced[kind] = unplaced.get(kind, 0) + n
        else:
            floor["counts"][kind] = floor["counts"].get(kind, 0) + n

    section_floor: dict[str, dict | None] = {}
    for r in data.get("building_sections") or []:
        # A section is only a floor when its name says so: a server room is not a storey.
        name = r.get("name")
        f = by_id.get(str(r.get("floor_id"))) or by_label(name, make=level_of(name) is not None)
        section_floor[str(r["id"])] = f
        tally("building_sections", f)
    for r in data.get("spaces") or []:
        tally("spaces", by_id.get(str(r.get("floor_id"))))
    unit_floor: dict[str, dict | None] = {}
    for r in data.get("units") or []:
        f = section_floor.get(str(r.get("section_id"))) or by_label(r.get("floor_label"), make=True)
        unit_floor[str(r["id"])] = f
        tally("units", f)
    seen: set[tuple[str, str]] = set()
    for r in data.get("leases") or []:
        f = unit_floor.get(str(r.get("unit_id")))
        tally("leases", f)
        tenant = r.get("tenant_id")
        status = str(r.get("status") or "active").casefold()
        current = status not in ("expired", "terminated", "ended")
        key = (f["id"] if f else "", str(tenant))
        if tenant and current and key not in seen:
            seen.add(key)
            tally("tenants", f)
    asset_floor: dict[str, dict | None] = {}
    for r in data.get("assets") or []:
        f = (by_id.get(str(r.get("floor_id"))) or section_floor.get(str(r.get("section_id")))
             or by_label(r.get("floor_label")) or by_label(r.get("floor")))
        asset_floor[str(r["id"])] = f
        tally("assets", f)
    for r in data.get("work_orders") or []:
        tally("work_orders", asset_floor.get(str(r.get("asset_id"))), int(r.get("n") or 0))
    for r in data.get("energy_meters") or []:
        tally("energy_meters", section_floor.get(str(r.get("section_id"))))

    floors.sort(key=lambda f: (f["level"] is None, f["level"] or 0, _norm(f["name"])))
    return {"floors": floors, "unplaced": {k: n for k, n in unplaced.items() if n}}


#: kind -> the columns wanted from its table. The key column comes from graph_shape or "id".
_FLOOR_READS: dict[str, tuple[str, ...]] = {
    "floors": ("name", "level", "gross_area_sqft"),
    "building_sections": ("floor_id", "name"),
    "spaces": ("floor_id",),
    "units": ("section_id", "floor_label"),
    "leases": ("unit_id", "tenant_id", "status"),
    "assets": ("floor_id", "section_id", "floor_label", "floor"),
    "energy_meters": ("section_id",),
}
_FLOOR_KEYS = {"building_sections": "section_id"}


async def building_floors(
    session: AsyncSession, building_id: str, organization_id: Any = None
) -> dict[str, Any]:
    """One building's floors, each with how many of every kind of record is on it."""
    shape = await graph_shape(session)
    # The building is the company's own: some rows record no company, and are read as their
    # building's, so a building of another company must not get this far.
    if str(building_id) not in await _company_buildings(
            session, shape, organization_id, (UUID(str(building_id)),)):
        return {"ok": False, "error": "No building with that id.", "status": 404}
    have = await _columns(session, {*_FLOOR_READS, "work_orders"})
    names = {t: dict(cols) for t, cols in have.items()}
    params: dict[str, Any] = {"b": str(building_id)}
    if organization_id is not None:
        params["org"] = str(organization_id)

    async def read(sql: str) -> list[dict[str, Any]] | None:
        try:
            async with session.begin_nested():
                rows = (await session.execute(
                    text(sql), {k: v for k, v in params.items() if f":{k}" in sql}
                )).mappings().all()
            return [dict(r) for r in rows]
        except Exception as exc:  # noqa: BLE001 — one kind must never lose the floors
            log.warning("graph_registers.floor_read_failed", error=str(exc)[:200], sql=sql[:100])
            return None

    data: dict[str, list[dict[str, Any]] | None] = {}
    for table, wanted in _FLOOR_READS.items():
        cols = names.get(table)
        if not cols or "building_id" not in cols:
            continue
        info = shape.get(table) or {}
        key = info.get("key") or _FLOOR_KEYS.get(table, "id")
        if key not in cols:
            continue
        picked = [f"t.{key}::text AS id"] + [
            f"t.{c} AS {c}" if c == "gross_area_sqft" else f"t.{c}::text AS {c}"
            for c in wanted if c in cols]
        data[table] = await read(
            f"SELECT {', '.join(picked)} FROM {SCHEMA}.{table} t WHERE t.building_id::text = :b"
            f"{company_filter(cols, organization_id)}")
    wo = names.get("work_orders") or {}
    if {"building_id", "asset_id"} <= set(wo) and data.get("assets"):
        data["work_orders"] = await read(
            f"SELECT t.asset_id::text AS asset_id, count(*) AS n FROM {SCHEMA}.work_orders t "
            f"WHERE t.building_id::text = :b{company_filter(wo, organization_id)} GROUP BY 1")
    out = place_on_floors(data)
    unread = [k for k, v in data.items() if v is None]
    kinds = [{"key": k, "label": label} for k, label in FLOOR_KINDS
             if data.get("leases" if k == "tenants" else k) is not None]
    return {"ok": True, "building_id": str(building_id), "kinds": kinds, "unread": unread, **out}
