"""Ontology question answering - a record question answered from SQL the engine writes itself.

    question --LLM--> JSON plan in business terms (concepts, states, rules)   <- never SQL
             --> names/codes resolved to keys --> SQL compiled from the ontology --> scoped read
             --> linked records per focus record --> evidence for the agent to answer from

The port of cafm_assistant.py (30 Sep 2026) into the service. What it keeps is the whole idea:
the model never writes SQL. It picks concepts, states and relations by name, the plan is
validated against the ontology (and corrected up to three times), every name or code in it is
resolved to keys, and the SQL is compiled from the ontology's joins. The ontology is built from
the schema itself: concepts from the business tables, links from foreign keys, naming
conventions checked against the data and shared codes, states from the real status values,
and the BLOCKS rule (a lapsed or blocked certificate stops open work on the same asset, else
the same building).

Why it exists: "what is the status of Lift Asset-4471" came back "not found" from the agent
tools on 30 Sep 2026, while this engine found B-301-LIFT-4471 on its first plan. Resolution
here tries each concept's code columns exactly, then its name columns loosely
("Lift Asset-4471" also matches "lift_asset 4471"), then every other concept.

What changed on the way in:

* **Scope.** The script read the whole database. Every read made for a question here - the
  lookups and the compiled queries - runs against ``plenum_scoped``, the self-filtering views
  svc-udr's custom SELECT uses, with the caller's company and buildings set for that
  transaction only. A caller allocated to no building gets nothing, and so does a call with no
  caller at all. Only building the ontology (column names, status spellings, which columns
  join) reads the base tables, and only the values of status/type/category-like columns reach
  the model - the script's "any text column with twelve values or fewer" rule would have put
  one company's vendor and building names in another company's prompt.
* **Async and parameters.** SQLAlchemy text() with named parameters instead of psycopg; every
  identifier comes from the catalogue and is checked before it is quoted.
* **No second model call.** The script summarised with the model; here the calling agent is
  already a model, so this returns the evidence and the answer rules and the agent writes it.
* **Table descriptions** come from ontology_tables.json (the table-usage workbook's purposes).

The ontology is built once per process per schema fingerprint and cached in memory and in the
temp directory. ONTOLOGY_OVERRIDES may name a JSON file merged on top (same shape).
"""
from __future__ import annotations

import asyncio
import datetime
import hashlib
import json
import os
import datetime as _dt
import re
from contextvars import ContextVar
import tempfile
from collections import defaultdict
from typing import Any

import structlog
from langchain_core.tools import tool
from sqlalchemy import text

from . import cert_expiry, name_match

log = structlog.get_logger(__name__)

# =============================================================================
# CONFIGURATION
# =============================================================================
BASE_SCHEMA = "plenum_cafm"
SCOPED_SCHEMA = "plenum_scoped"
HERE = os.path.dirname(os.path.abspath(__file__))
DESCRIPTIONS_FILE = os.path.join(HERE, "ontology_tables.json")

#: Tables the app uses day to day, per report page (hoistra_test_table_usage.xlsx, "In use").
AREAS = {
    "Buildings": ["sites", "buildings", "floors", "building_sections", "locations", "spaces", "portfolios",
                  "building_country_packs", "site_occupancy_logs"],
    "Assets": ["assets", "asset_categories", "asset_criticality", "asset_condition_rules", "asset_condition_runs",
               "asset_condition_scores", "asset_condition_verdicts", "asset_documents", "asset_failure_assessments",
               "asset_offline_log", "asset_reading_bands", "asset_readings", "asset_types", "asset_warranties",
               "equipment", "inspections", "inspection_read_runs", "maintenance_history"],
    "Maintenance": ["work_orders", "maintenance_plans", "ppm_visits", "approvals_queue_items", "spare_parts",
                    "technicians", "resource_skills", "work_order_assets", "work_order_parts"],
    "Compliance": ["compliance_certificates", "country_certificate_packs", "compliance_verification_sources",
                   "compliance_risk_snapshots", "regulation_packs", "regulatory_filings"],
    "Vendors": ["vendors", "vendor_contracts", "contract_sla_parameters", "vendor_wo_scores",
                "vendor_monthly_scorecards", "vendor_score_weight_config", "invoice_lines", "invoice_verifications",
                "cost_variance_alerts", "vendor_contacts", "contract_documents"],
    "Energy": ["energy_meters", "meter_readings", "energy_anomalies", "chiller_performance_readings",
               "chiller_design_specs", "eui_snapshots", "weather_degree_days", "building_energy_profiles",
               "energy_recommendations", "meters", "utility_bills", "energy_tariff_history",
               "usage_expectations"],
    # Property-management records (4 Dec 2026). Left off on purpose: energy_supply_contracts, whose name
    # would take `contract_id` from vendor_contracts (work orders, planned visits and SLA parameters are
    # linked through it); its terms are carried on energy_tariff_history, and it stays reachable through
    # the table catalogue. invoice_payments repeats invoice_ref: see NOT_A_SHARED_CODE.
    "Leasing": ["building_profiles", "units", "tenants", "leases", "tenant_ledger", "floorplans",
                "building_kpi_snapshots"],
    "Ownership": ["ownership_transfers", "acquisition_assessments", "property_valuations",
                  "property_tax_assessments", "building_violations", "local_law_requirements"],
    "Finance": ["gl_accounts", "budget_actuals", "invoice_payments", "insurance_policies", "insurance_claims",
                "loans", "loan_insurance_requirements", "capex_projects", "capex_project_assets"],
    "Staff": ["employees", "timesheets", "staff_shifts", "staff_overtime_snapshots",
              "staff_monthly_summaries"],
    "Affordable housing": ["affordable_programs", "agency_inspections", "inspection_deficiencies",
                           "tenant_recertifications", "subsidy_receivables", "affordable_inspection_rules"],
}
#: Columns that repeat another table's code without being what that code points at. The builder links
#: two tables through the codes they share and gives the link to one owner; invoice_payments.invoice_ref
#: repeats the invoice's reference, and with the payment record listed every invoice line was linked to
#: the payment instead of the invoice (found by building the ontology before and after, 4 Dec 2026).
#: The payment record reaches its invoice through invoice_verification_id.
NOT_A_SHARED_CODE = frozenset({("invoice_payments", "invoice_ref")})
EXCLUDE = ["users", "auth_*", "organizations", "user_buildings", "invitations", "audit_logs", "migration_*",
           "workbook_extras_runs", "canonical_registry", "report_card*", "reports", "saved_spaces",
           "platform_usage_events", "ops_email_log", "ops_audit_log", "activity_actions", "checkpoint*", "rag_*",
           "readme", "ingestion_*", "document_chunks", "rca_*", "purchase_order*", "receipt*", "wo_*", "udr_*",
           "prompt_*", "fiix_*", "schema_mapping_*", "mapping_templates", "claude_*", "alembic_version"]
SKIP_EMPTY_TABLES = True           # an empty table can only ever answer "none"

#: Places / equipment, MOST SPECIFIC FIRST. Records attached to the same one are related.
HUB_ORDER = ["assets", "equipment", "energy_meters", "spaces", "building_sections", "floors", "buildings",
             "locations", "sites", "portfolios"]

CONCEPT_NAMES = {
    "energy_meters": "Meter", "meters": "LegacyMeter", "meter_readings": "MeterReading",
    "energy_anomalies": "EnergyAnomaly", "ppm_visits": "PPMVisit", "maintenance_plans": "MaintenancePlan",
    "vendor_contracts": "VendorContract", "compliance_certificates": "ComplianceCertificate",
    "work_orders": "WorkOrder", "approvals_queue_items": "ApprovalItem", "vendor_wo_scores": "VendorWorkOrderScore",
    # not "Unit": asked for "the cost per unit of energy", the model planned against the lettable units
    "units": "LettableUnit",
}
SYNONYMS = {
    "sites": ["site", "property", "campus", "tower"],
    "buildings": ["building", "block", "tower", "podium"],
    "assets": ["asset", "equipment", "plant", "boiler", "chiller", "ahu", "lift", "pump"],
    "energy_meters": ["meter", "gas meter", "electricity meter", "sub-meter", "mpan", "mprn"],
    "meter_readings": ["reading", "readings", "consumption", "kwh", "demand", "load profile"],
    "energy_anomalies": ["anomaly", "insight", "excursion", "mismatch", "energy alert"],
    "work_orders": ["work order", "wo", "wos", "job", "ticket", "reactive work"],
    "ppm_visits": ["ppm", "last ppm", "ppm visit", "planned maintenance visit", "service visit"],
    "maintenance_plans": ["ppm plan", "ppm schedule", "maintenance plan", "preventive maintenance"],
    "compliance_certificates": ["certificate", "cert", "certs", "compliance", "statutory certificate"],
    "vendors": ["vendor", "contractor", "supplier", "subcontractor", "service provider"],
    "vendor_contracts": ["contract", "service contract", "sla contract"],
    "technicians": ["technician", "engineer", "operative"],
    "inspections": ["inspection", "load test", "condition check", "condition grade", "service report"],
    "building_profiles": ["region", "purchase price", "purchase date", "owning entity", "rentable area"],
    "units": ["lettable unit", "rentable unit", "suite", "apartment", "floorplan", "stacking plan", "occupancy",
              "vacancy", "vacant unit"],
    "tenants": ["tenant", "occupier", "resident"],
    "leases": ["lease", "tenancy", "rent roll", "renewal", "lease expiry", "move in", "move out", "trade-out"],
    "tenant_ledger": ["delinquency", "arrears", "unpaid rent", "rent charge", "receivable", "cam",
                      "percentage rent", "past due"],
    "budget_actuals": ["budget", "actual", "variance", "noi", "net operating income", "expenditure",
                       "operating expense", "budget against actual", "underbudget", "overbudget",
                       "under budget", "over budget"],
    "gl_accounts": ["budget line", "account line", "chart of accounts"],
    "invoice_payments": ["unpaid invoice", "invoice payment", "accounts payable", "overdue invoice",
                         "invoice on hold"],
    "insurance_policies": ["insurance policy", "property insurance", "insurance renewal", "coverage"],
    "insurance_claims": ["insurance claim", "claim"],
    "loans": ["loan", "mortgage", "debt", "debt service", "lender"],
    "loan_insurance_requirements": ["required coverage", "loan insurance requirement", "lender requirement"],
    "property_tax_assessments": ["property tax", "tax appeal", "tax assessment", "tax protest"],
    "ownership_transfers": ["ownership", "chain of ownership", "owner", "deed"],
    "acquisition_assessments": ["condition assessment", "environmental assessment", "land assessment",
                                "roof lifespan", "purchase report"],
    "property_valuations": ["valuation", "appraisal", "market value", "cap rate"],
    "building_violations": ["violation", "building violation", "code violation"],
    "local_law_requirements": ["local law", "local compliance requirement", "benchmarking law"],
    "capex_projects": ["capex", "capital project", "capital expenditure", "reforecast"],
    "employees": ["employee", "staff", "headcount", "turnover", "payroll"],
    "timesheets": ["timesheet", "overtime", "hours worked", "employee hours"],
    "staff_shifts": ["shift", "rota", "roster", "staff schedule"],
    "utility_bills": ["utility bill", "energy bill", "energy cost"],
    "energy_tariff_history": ["tariff", "price per kwh", "cost per unit of energy", "energy price"],
    "agency_inspections": ["agency inspection", "housing inspection"],
    "inspection_deficiencies": ["deficiency", "inspection deficiency"],
    "tenant_recertifications": ["recertification"],
    "subsidy_receivables": ["subsidy"],
    # The 10 Dec 2026 synthetic property load (B-751..B-754).
    "floorplans": ["floor plan", "floorplan type", "unit layout"],
    "building_kpi_snapshots": ["portfolio snapshot", "kpi snapshot", "noi budget", "compliance due",
                               "violations opened"],
    "usage_expectations": ["expected consumption", "expected kwh", "over-consumption"],
    "staff_overtime_snapshots": ["overtime to date", "overtime year to date"],
    "staff_monthly_summaries": ["staff turnover", "monthly overtime", "headcount by month"],
}
BLOCKED_VALUES_RE = r"block|suspend|on[\s_-]?hold|\bhold\b|\bheld\b|fail|non[\s_-]?compl|reject|revok|invalid|withdrawn|quarantin"
BUILDER_VERSION = "11-svc1"         # bump when build logic changes -> cached ontology is rebuilt
#: 8 (3 Nov 2026): "lapsed" / "expired" on a certificate table read the expiry date too.
#: 9 (3 Nov 2026): 8 dropped the "overdue" state from work orders; an ontology cached by 8 is rebuilt.
#: 10 (4 Dec 2026): a declared foreign key named like the company column (leases.tenant_id) is a link
#:    when the table it points at is a company's own record (fk_is_link); a column named in
#:    NOT_A_SHARED_CODE no longer owns a shared-code link.
ORG_COLUMN_RE = re.compile(r"^(organization|organisation|org|tenant|company|account|workspace)_id$", re.I)
STATE_COL_RE = re.compile(r"(status|stage)$|_state$", re.I)
STATE_LIKE_COL_RE = re.compile(r"(status|stage|result|outcome)$|_state$", re.I)
SCOPE_WORDS = {"asset": "assets", "equipment": "assets", "building": "buildings", "site": "sites",
               "floor": "floors", "space": "spaces", "vendor": "vendors", "contractor": "vendors",
               "supplier": "vendors"}
#: 'deleted' is a vendor deleted after doing work (Hussain, 12 Oct 2026): the row stays for its
#: history, and an "open" vendor must leave it out. Builder 6 added it, so caches rebuild.
CLOSED_VALUES_RE = r"closed|complete|cancel|done|resolved|finished|rejected|void|archived|superseded|deleted"
LAPSED_VALUES_RE = r"laps|expired|overdue|out[\s_-]?of[\s_-]?date"
BLOCKED_VALUES_RE_EXTRA = r"unsatisf|not[\s_-]?compliant|condemn|immediately[\s_-]?dangerous|at[\s_-]?risk"
CANONICAL_CLOSED = ["Closed", "Completed", "Complete", "Cancelled", "Canceled", "Resolved", "Done"]
CERT_TABLE, WORK_ORDER_TABLE = "compliance_certificates", "work_orders"
#: Tables whose rows are certificates, accreditations or licences: lapsed by status or by date.
CERT_LIKE_TABLE_RE = re.compile(r"certif|accredit|licen[cs]", re.I)

STATEMENT_TIMEOUT_MS = 15_000
MAX_FOCUS_RECORDS = 200
MAX_MATCH_KEYS = 50
DEFAULT_INCLUDE_LIMIT = 20
MAX_INCLUDE_LIMIT = 200
MAX_PATH_HOPS = 5
MAX_PLAN_ATTEMPTS = 3
#: What the calling agent reads back. The script allowed 120K for a model call of its own; here
#: the evidence joins an agent's context, so it is kept to a size that leaves room to answer.
MAX_EVIDENCE_CHARS = 40_000
MAX_CELL_CHARS = 500

SAMPLE_ROWS = 2000
MAX_CATEGORICAL = 30
MAX_ATTRIBUTES = 30
CODE_RATIO = 0.6
TEXT_TYPES = {"text", "character varying", "character"}
DATE_TYPES = {"date", "timestamp without time zone", "timestamp with time zone"}
NUMERIC_TYPES = {"integer", "bigint", "smallint", "numeric", "double precision", "real"}
SKIP_TYPES = {"json", "jsonb", "bytea", "tsvector", "ARRAY", "USER-DEFINED", "xml"}
SKIP_NAME_RE = re.compile(r"password|passwd|secret|token|hash|salt|embedding|vector|api_key", re.I)
CATEGORICAL_RE = re.compile(r"status|state|stage|type|category|priority|severity|criticality|kind|class|"
                            r"frequency|trade|outcome|result|rating|band|grade|utility|scope|level", re.I)
LABEL_ORDER = [r"^name$", r"^title$", r"_name$", r"^code$", r"_code$", r"_number$", r"^number$", r"_no$",
               r"_tag$", r"^subject$", r"^description$", r"_title$", r"_type$", r"^type$"]
EXPIRY_RE = re.compile(r"expir|valid_to|valid_until|end_date|expires|renewal_date", re.I)
DUE_RE = re.compile(r"(^|_)due", re.I)
DONE_RE = re.compile(r"complet|done|closed_at|closed_on|performed|actual_end|finished", re.I)
SORT_RE = re.compile(r"created|raised|reported|detected|reading_at|read_at|recorded|logged|timestamp|_date$|_at$", re.I)

OPS = {"eq", "ne", "in", "not_in", "lt", "lte", "gt", "gte", "between", "within", "contains", "is_null"}
IDENTIFIER_RE = re.compile(r"[A-Za-z0-9]+(?:[-_][A-Za-z0-9]+)+")
RELATIVE_DATE_RE = re.compile(r"^today(?:\s*([+-])\s*(\d+)\s*([dwmy]))?$", re.IGNORECASE)
ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,62}$")


class OntologyError(Exception):
    pass


class NotAllowed(Exception):
    """The caller may not read anything - no caller, or allocated to no building."""


# =============================================================================
# small helpers
# =============================================================================
def qi(name: str) -> str:
    """A quoted identifier. Every name here comes from the catalogue; this refuses anything else."""
    if not _IDENT_RE.match(str(name or "")):
        raise OntologyError("unsafe identifier: " + repr(name))
    return '"' + name + '"'


class Params:
    """Named bind parameters for one statement."""

    def __init__(self):
        self.d: dict[str, Any] = {}

    def add(self, value: Any, cast: str | None = None) -> str:
        name = "p" + str(len(self.d))
        self.d[name] = value
        return "CAST(:" + name + " AS " + cast + ")" if cast else ":" + name


def is_identifier(value) -> bool:
    s = str(value).strip()
    return (3 <= len(s) <= 80 and IDENTIFIER_RE.fullmatch(s) is not None
            and any(c.isdigit() for c in s) and any(c.isalpha() for c in s)
            and not re.match(r"^\d{4}-\d{2}-\d{2}", s))


def loose_pattern(text_: str) -> str:
    """'peak demand excursion' also matches 'peak_demand_excursion' (Postgres regex).

    Words are the letters and digits; whatever sits between them - spaces, underscores, a
    hyphen, an em dash - matches anything that is not a letter or digit. The script allowed only
    spaces, underscores and hyphens, so "Boiler 2 - central plant" typed with a hyphen missed the
    register's "Boiler 2 — central plant", which is written with an em dash."""
    words = re.findall(r"[^\W_]+", text_)
    return "[^[:alnum:]]*".join(re.escape(w) for w in words)


def strip_code_fences(t: str) -> str:
    t = (t or "").strip()
    t = re.sub(r"^```[a-zA-Z]*\s*", "", t)
    return re.sub(r"\s*```$", "", t).strip()


def singular(name):
    if name.endswith("ies"):
        return name[:-3] + "y"
    if name.endswith("sses"):
        return name[:-2]
    if name.endswith("s") and not name.endswith("ss"):
        return name[:-1]
    return name


def snake(camel_name):
    return re.sub(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])", "_", camel_name).lower()


def fk_is_link(column, target_columns) -> bool:
    """Whether a declared foreign key is a link between records, given the columns of the table it
    points at.

    Every foreign key is, except the company column itself (organization_id -> organizations), which
    scopes a row rather than relating it to anything. A column merely NAMED like one still links when
    its target is a company's own record: leases.tenant_id points at tenants, the building's
    occupiers, and tenants carries a company column of its own. A register of companies does not."""
    if not ORG_COLUMN_RE.match(column):
        return True
    return any(ORG_COLUMN_RE.match(c) and c != column for c in target_columns)


def matches_any(name, patterns):
    return any(name.startswith(p[:-1]) if p.endswith("*") else name == p for p in patterns)


def slug(v):
    return re.sub(r"[^a-z0-9]+", "_", str(v).lower()).strip("_") or "blank"


def col_base(col):
    return re.sub(r"_(id|uuid|code|no|number|ref|key|tag)$", "", col)


# =============================================================================
# SCHEMA DISCOVERY -> ONTOLOGY
# =============================================================================
async def _fetch(session, sql: str, params: dict | None = None) -> list[dict]:
    res = await session.execute(text(sql), params or {})
    return [dict(r) for r in res.mappings().all()]


async def load_catalog(session, schema: str) -> dict:
    cat: dict[str, dict] = {}
    for r in await _fetch(session, """
            SELECT c.table_name, c.column_name, c.data_type
            FROM information_schema.columns c
            JOIN information_schema.tables t ON t.table_schema = c.table_schema AND t.table_name = c.table_name
            WHERE c.table_schema = :s AND t.table_type = 'BASE TABLE'
            ORDER BY c.table_name, c.ordinal_position""", {"s": schema}):
        m = cat.setdefault(r["table_name"], {"columns": [], "types": {}, "pk": [], "fks": []})
        m["columns"].append(r["column_name"])
        m["types"][r["column_name"]] = r["data_type"]
    for r in await _fetch(session, """
            SELECT cl.relname AS t, a.attname AS c FROM pg_constraint con
            JOIN pg_class cl ON cl.oid = con.conrelid JOIN pg_namespace ns ON ns.oid = cl.relnamespace
            JOIN pg_attribute a ON a.attrelid = con.conrelid AND a.attnum = ANY(con.conkey)
            WHERE con.contype = 'p' AND ns.nspname = :s""", {"s": schema}):
        if r["t"] in cat:
            cat[r["t"]]["pk"].append(r["c"])
    for r in await _fetch(session, """
            SELECT cl.relname AS t, a.attname AS c, rcl.relname AS rt, ra.attname AS rc
            FROM pg_constraint con
            JOIN pg_class cl ON cl.oid = con.conrelid JOIN pg_namespace ns ON ns.oid = cl.relnamespace
            JOIN pg_class rcl ON rcl.oid = con.confrelid JOIN pg_namespace rns ON rns.oid = rcl.relnamespace
            CROSS JOIN LATERAL unnest(con.conkey, con.confkey) AS k(col, rcol)
            JOIN pg_attribute a ON a.attrelid = con.conrelid AND a.attnum = k.col
            JOIN pg_attribute ra ON ra.attrelid = con.confrelid AND ra.attnum = k.rcol
            WHERE con.contype = 'f' AND ns.nspname = :s AND rns.nspname = :s""", {"s": schema}):
        if r["t"] in cat:
            cat[r["t"]]["fks"].append((r["c"], r["rt"], r["rc"]))
    return cat


def schema_fingerprint(cat: dict) -> str:
    parts = [t + ":" + ",".join(c + "/" + m["types"][c] for c in m["columns"]) + "|" + str(sorted(m["fks"]))
             for t, m in sorted(cat.items())]
    return hashlib.sha256(("v" + BUILDER_VERSION + "\n" + "\n".join(parts)).encode()).hexdigest()[:16]


class Profiler:
    def __init__(self, session, schema):
        self.s, self.schema = session, schema
        self._unique: dict = {}

    async def q(self, sql: str, params: dict | None = None) -> list[dict]:
        try:
            async with self.s.begin_nested():
                return await _fetch(self.s, sql, params)
        except Exception as e:  # noqa: BLE001 - a profiling query that fails costs one column
            log.warning("ontology.profile_query_failed", error=str(e).splitlines()[0][:200])
            return []

    def _t(self, t):
        return qi(self.schema) + "." + qi(t)

    async def distinct_sample(self, t, c, limit=SAMPLE_ROWS):
        rows = await self.q(f"SELECT DISTINCT v FROM (SELECT {qi(c)}::text AS v FROM {self._t(t)} "
                            f"WHERE {qi(c)} IS NOT NULL LIMIT {int(limit)}) x")
        return [r["v"] for r in rows]

    async def value_counts(self, t, c):
        rows = await self.q(f"SELECT {qi(c)}::text AS v, count(*) AS n FROM {self._t(t)} WHERE {qi(c)} IS NOT NULL "
                            f"GROUP BY 1 ORDER BY n DESC LIMIT {MAX_CATEGORICAL + 1}")
        return [(r["v"], r["n"]) for r in rows]

    async def is_unique(self, t, c):
        if (t, c) not in self._unique:
            rows = await self.q(f"SELECT count({qi(c)}) = count(DISTINCT {qi(c)}) AS u FROM {self._t(t)}")
            self._unique[(t, c)] = bool(rows and rows[0]["u"])
        return self._unique[(t, c)]

    async def fill_ratio(self, t, c):
        rows = await self.q(f"SELECT count({qi(c)})::float / greatest(count(*), 1) AS r FROM {self._t(t)}")
        return round(rows[0]["r"], 3) if rows else 0.0

    async def containment(self, values, t, c):
        if not values:
            return 0.0
        rows = await self.q(f"SELECT count(DISTINCT {qi(c)}::text) AS n FROM {self._t(t)} "
                            f"WHERE {qi(c)}::text = ANY(CAST(:v AS text[]))", {"v": [str(v) for v in values]})
        return rows[0]["n"] / len(values) if rows else 0.0

    async def row_counts(self):
        rows = await self.q("SELECT c.relname AS t, c.reltuples::bigint AS est FROM pg_class c JOIN pg_namespace n "
                            "ON n.oid = c.relnamespace WHERE n.nspname = :s AND c.relkind = 'r'", {"s": self.schema})
        out = {}
        for r in rows:
            est = int(r["est"])
            if est <= 0:
                got = await self.q(f"SELECT count(*) AS n FROM {self._t(r['t'])}")
                est = got[0]["n"] if got else 0
            out[r["t"]] = est
        return out


def _table_descriptions() -> dict:
    try:
        with open(DESCRIPTIONS_FILE, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


async def build_ontology(session, schema=BASE_SCHEMA):
    """Read the schema + data and return (ontology_dict, report_lines)."""
    cat = await load_catalog(session, schema)
    prof = Profiler(session, schema)
    rows = await prof.row_counts()
    usage = _table_descriptions()
    report = defaultdict(list)

    area_of = {}
    for area, tables in AREAS.items():
        for t in tables:
            if matches_any(t, EXCLUDE):
                report["excluded"].append(t)
            elif t not in cat:
                report["missing"].append(t)
            elif SKIP_EMPTY_TABLES and rows.get(t, 0) == 0:
                report["empty (skipped)"].append(t)
            elif len(cat[t]["pk"]) != 1:
                report["no single-column primary key (skipped)"].append(t)
            else:
                area_of[t] = area
    name_of = {}
    for t in area_of:
        n = CONCEPT_NAMES.get(t) or "".join(w.capitalize() for w in singular(t).split("_"))
        while n in name_of.values():
            n += "X"
        name_of[t] = n
    table_of = {n: t for t, n in name_of.items()}
    hubs = [t for t in HUB_ORDER if t in area_of]

    ref_names = defaultdict(set)
    last_word_count = defaultdict(int)
    for t in area_of:
        last_word_count[singular(t).split("_")[-1]] += 1
    for t in area_of:
        pk = cat[t]["pk"][0]
        words = {singular(t), snake(name_of[t])}
        lw = singular(t).split("_")[-1]
        if last_word_count[lw] == 1:
            words.add(lw)
        for w in words:
            ref_names[t] |= ({w + "_id", w + "_uuid"} if pk in ("id", "uuid") else {w + "_" + pk, pk})
            ref_names[t] |= {w + "_code", w + "_tag", w + "_number", w + "_no", w + "_ref"}

    def is_reference(t, c):
        if c in {fc for fc, _, _ in cat[t]["fks"]}:
            return True
        base = col_base(c)
        own = {singular(t), snake(name_of[t]), singular(t).split("_")[-1]}
        if base in own:
            return False
        return any(c in ref_names[o] or base in (singular(o), snake(name_of[o])) for o in area_of if o != t)

    # ---- profile columns ------------------------------------------------------------------
    prof_info = {}
    for t in sorted(area_of):
        m = cat[t]
        types = m["types"]
        pk = m["pk"][0]
        usable = [c for c in m["columns"] if types[c] not in SKIP_TYPES and not SKIP_NAME_RE.search(c)
                  and _IDENT_RE.match(c)]
        identifiers, categorical, code_like = [], {}, {}
        for c in usable:
            if types[c] not in TEXT_TYPES:
                continue
            vals = await prof.distinct_sample(t, c)
            if not vals:
                continue
            code_like[c] = sum(1 for v in vals if is_identifier(v)) / len(vals) >= CODE_RATIO
            if code_like[c]:
                if not is_reference(t, c) and (len(vals) > MAX_CATEGORICAL or await prof.is_unique(t, c)):
                    identifiers.append(c)
            # Only a status/type/category-like column's values reach the model. The script also
            # took any text column with twelve values or fewer, which on a shared database puts
            # one company's names (vendors, buildings) into another company's prompt.
            elif len(vals) <= MAX_CATEGORICAL and CATEGORICAL_RE.search(c):
                counts = await prof.value_counts(t, c)
                if 0 < len(counts) <= MAX_CATEGORICAL:
                    categorical[c] = counts
        label = pk
        for pat in LABEL_ORDER:
            hit = next((c for c in usable if re.search(pat, c, re.I) and types[c] in TEXT_TYPES
                        and not is_reference(t, c)), None)
            if hit:
                label = hit
                break
        prof_info[t] = {"usable": usable, "identifiers": identifiers, "categorical": categorical,
                        "code_like": code_like, "label": label}

    # ---- links -------------------------------------------------------------------------------
    links = {}

    async def owner_rank(t, c):
        if c in cat[t]["pk"]:
            return 3
        pi = prof_info[t]
        if is_reference(t, c) or not pi["code_like"].get(c) or not await prof.is_unique(t, c):
            return 0
        if t in hubs:
            return 2
        return 1 if (c in pi["identifiers"] or c == pi["label"]) else 0

    for t in area_of:
        for c, rt, rc in cat[t]["fks"]:
            if rt in area_of and fk_is_link(c, cat[rt]["columns"]):
                links[(t, c)] = (rt, rc, "foreign key")
    for t in area_of:
        for c in cat[t]["columns"]:
            if (t, c) in links or c in cat[t]["pk"] or ORG_COLUMN_RE.match(c) or not _IDENT_RE.match(c):
                continue
            for o in area_of:
                if o == t or c not in ref_names[o]:
                    continue
                is_code_ref = re.search(r"_(code|tag|number|no|ref)$", c) is not None
                opk = next((x for x in prof_info[o]["identifiers"]), cat[o]["pk"][0]) if is_code_ref else cat[o]["pk"][0]
                vals = await prof.distinct_sample(t, c, 500)
                if vals and await prof.containment(vals, o, opk) >= 0.9:
                    links[(t, c)] = (o, opk, "naming convention, verified on data")
                    break
    code_cols = {}
    for t in area_of:
        for c, is_code in prof_info[t]["code_like"].items():
            if is_code and (t, c) not in links and not ORG_COLUMN_RE.match(c) and (t, c) not in NOT_A_SHARED_CODE:
                code_cols[(t, c)] = set(await prof.distinct_sample(t, c))
    best = {}
    keys = sorted(code_cols)
    for i, a in enumerate(keys):
        for b in keys[i + 1:]:
            if a[0] == b[0]:
                continue
            shared = len(code_cols[a] & code_cols[b])
            if shared < 2 and not (shared and min(len(code_cols[a]), len(code_cols[b])) == 1):
                continue
            if shared / max(1, min(len(code_cols[a]), len(code_cols[b]))) < 0.2:
                continue
            ra, rb = await owner_rank(*a), await owner_rank(*b)
            if ra == rb:
                continue
            ref, owner, rank = (a, b, rb) if rb > ra else (b, a, ra)
            if ref not in best or rank > best[ref][1]:
                best[ref] = (owner, rank)
    for ref, (owner, _) in best.items():
        if owner not in best and ref not in links:
            links[ref] = (owner[0], owner[1], "shared codes")

    # ---- concepts ------------------------------------------------------------------------------
    concepts = {}
    for t, name in sorted(name_of.items(), key=lambda x: x[1]):
        m, pi = cat[t], prof_info[t]
        types, pk = m["types"], m["pk"][0]
        dates = [c for c in pi["usable"] if types[c] in DATE_TYPES]
        prio = [pk, pi["label"]] + pi["identifiers"] + list(pi["categorical"]) + dates + \
               [c for c in pi["usable"] if types[c] in NUMERIC_TYPES and not c.endswith("_id")] + \
               [c for c in pi["usable"] if not (c.endswith("_id") or c.endswith("_uuid"))]
        attrs = []
        for c in prio:
            if c not in attrs:
                attrs.append(c)
        attrs = attrs[:MAX_ATTRIBUTES]

        states = {}
        for c, counts in pi["categorical"].items():
            if not STATE_COL_RE.search(c):
                continue
            values = [v for v, _ in counts]
            first = not any(s.get("attribute") == c for s in states.values())
            prefix = "" if not states else col_base(c) + "_"
            # vendors.status 'deleted' is finished whether or not the sample saw it: the
            # ontology is cached on the schema, not the values, so one built before the first
            # vendor delete would otherwise never have a closed state (12 Oct 2026).
            if t == "vendors" and c == "status" and not any(str(v).lower() == "deleted" for v in values):
                values = values + ["deleted"]
            closed = [v for v in values if re.search(CLOSED_VALUES_RE, v, re.I)]
            blocked = [v for v in values if re.search(BLOCKED_VALUES_RE, v, re.I)]
            if first and not prefix:
                if closed and len(closed) < len(values):
                    not_in = sorted(set(closed) | set(CANONICAL_CLOSED))
                    states["open"] = {"description": "not finished (" + c + " not in " + ", ".join(closed) + ")",
                                      "attribute": c, "not_in": not_in}
                    states["closed"] = {"description": "finished (" + c + " in " + ", ".join(closed) + ")",
                                        "attribute": c, "in": closed}
                if blocked:
                    states["blocked"] = {"description": "blocked / suspended / on hold (" + c + " in "
                                                        + ", ".join(blocked) + ")", "attribute": c, "in": blocked}
            for v, n in counts:
                s = prefix + slug(v)
                if s not in states:
                    states[s] = {"description": c + " = " + v + " (" + str(n) + " rows)", "attribute": c, "in": [v]}
        blocked_leaves, lapsed_leaves = [], []
        for c, counts in pi["categorical"].items():
            if not STATE_LIKE_COL_RE.search(c):
                continue
            values = [v for v, _ in counts]
            b = [v for v in values if re.search(BLOCKED_VALUES_RE, v, re.I) or re.search(BLOCKED_VALUES_RE_EXTRA, v, re.I)]
            lp = [v for v in values if re.search(LAPSED_VALUES_RE, v, re.I)]
            if b:
                blocked_leaves.append({"attribute": c, "in": b})
            if lp:
                lapsed_leaves.append({"attribute": c, "in": lp})
        if blocked_leaves:
            states["blocked"] = {"description": "blocked / suspended / failed ("
                                 + "; ".join(x["attribute"] + " in " + ", ".join(x["in"]) for x in blocked_leaves) + ")",
                                 "any": blocked_leaves}
        expiry = next((c for c in dates if EXPIRY_RE.search(c)), None)
        if expiry and (blocked_leaves or lapsed_leaves):
            states["blocking"] = {"description": "lapsed, expired or blocked - dependent work cannot proceed ("
                                  + "; ".join(x["attribute"] + " in " + ", ".join(x["in"]) for x in blocked_leaves + lapsed_leaves)
                                  + "; or " + expiry + " passed). USE THIS when the user asks which certificates block / affect work",
                                  "any": blocked_leaves + lapsed_leaves + [{"attribute": expiry, "lt": "today"}]}
        for c in dates:
            if EXPIRY_RE.search(c) and "expired" not in states:
                states["expired"] = {"description": c + " has passed", "attribute": c, "lt": "today"}
                states["expiring_soon"] = {"description": c + " within 60 days", "attribute": c,
                                           "between": ["today", "today+60d"]}
            if DUE_RE.search(c) and "overdue" not in states:
                done = next((d for d in dates if DONE_RE.search(d)), None)
                if done:
                    states["overdue"] = {"description": c + " passed and " + done + " empty",
                                         "all": [{"attribute": c, "lt": "today"}, {"attribute": done, "is_null": True}]}
        # A certificate is lapsed when its status says so, or when it is stored as in date and its
        # expiry date has passed - the lifecycle scan that moves a status on may not have run
        # (3 Nov 2026: LOLER-B-301-4471, expired 18 Oct, stored "valid", was left out of "lapsed
        # certificates"). One rule with agents/cert_expiry.py. A superseded certificate whose
        # date has passed is history, not lapsed. The in-date statuses are the shared list, not
        # the sample: the ontology is cached on the schema, not the values.
        status_col = next((c for c in pi["categorical"] if STATE_COL_RE.search(c)), None)
        if expiry and status_col and CERT_LIKE_TABLE_RE.search(t):
            stored = [x for x in lapsed_leaves if x["attribute"] == status_col]
            lapsed_values = sorted(set((stored[0]["in"] if stored else []) + ["Lapsed", "Expired"]))
            rule = {"any": [{"attribute": status_col, "in": lapsed_values},
                            {"all": [{"attribute": expiry, "lt": "today"},
                                     {"attribute": status_col, "in": sorted(cert_expiry.IN_DATE_STATUSES)}]}]}
            desc = ("lapsed / expired - " + status_col + " in " + ", ".join(lapsed_values) + ", or stored as in "
                    "date with " + expiry + " passed (the expiry date decides). USE THIS for lapsed, expired "
                    "or out-of-date certificates, never a filter on " + status_col)
            states["lapsed"] = {"description": desc, **rule}
            states["expired"] = {"description": desc, **rule}

        def state_leaves(cond):
            if "attribute" in cond:
                yield cond
            for sub in cond.get("all", []) + cond.get("any", []):
                yield from state_leaves(sub)
        for s in states.values():
            for leaf in state_leaves(s):
                if leaf["attribute"] not in attrs:
                    attrs.append(leaf["attribute"])

        u = usage.get(t, {})
        desc = str(u.get("purpose") or ("Table " + t))[:300]
        if u.get("grain"):
            desc += " One row is " + str(u["grain"])[:150] + "."
        if u.get("answers"):
            desc += " Answers: " + str(u["answers"])[:200]
        search = [pi["label"]] + [c for c in pi["identifiers"] if c != pi["label"]]
        search += [c for c in pi["usable"] if types[c] in TEXT_TYPES and not is_reference(t, c)
                   and re.search(r"name|title|description|subject|summary", c, re.I) and c not in search]
        concept = {
            "table": t, "key": pk, "label": pi["label"],
            "description": desc,
            "synonyms": sorted({singular(t).replace("_", " "), t.replace("_", " ")} | set(SYNONYMS.get(t, []))),
            "area": area_of[t],
        }
        if t in hubs:
            concept["hub"] = True
        if pi["identifiers"]:
            concept["identifiers"] = pi["identifiers"]
        concept["search"] = search[:6]
        concept["attributes"] = {c: c for c in attrs}
        vals = {c: [v for v, _ in counts] for c, counts in pi["categorical"].items() if c in attrs}
        if vals:
            concept["values"] = vals
        if states:
            concept["states"] = states
        sort_col = next((c for c in dates if SORT_RE.search(c)), dates[0] if dates else None)
        if sort_col:
            concept["default_sort"] = {"attribute": sort_col, "dir": "desc"}
        concepts[name] = concept

    # ---- relations -----------------------------------------------------------------------------
    relations = {}
    for (ft, fc), (tt, tc, kind) in sorted(links.items()):
        base = col_base(fc)
        tgt = snake(name_of[tt])
        rname = (snake(name_of[ft]) + "_" + (tgt if base in (singular(tt), tgt, tt, "id") else base)).upper()
        n, cand = 2, rname
        while cand in relations:
            cand, n = rname + "_" + str(n), n + 1
        many_to_one = tc in cat[tt]["pk"] or await prof.is_unique(tt, tc)
        relations[cand] = {"from": name_of[ft], "to": name_of[tt],
                           "cardinality": "many_to_one" if many_to_one else "many_to_many",
                           "join": ["from." + fc + " = to." + tc],
                           "fill": await prof.fill_ratio(ft, fc),
                           "description": name_of[ft] + " -> " + name_of[tt] + " (" + ft + "." + fc + " = "
                                          + tt + "." + tc + ", " + kind + ")"}

    # ---- business rules ------------------------------------------------------------------------
    derived = {}

    def up_path(start, target):
        frontier, seen = [(start, [])], {start}
        while frontier:
            nxt = []
            for c, path in frontier:
                if c == target:
                    return path
                if len(path) >= 4:
                    continue
                for rn, r in sorted(relations.items(), key=lambda x: -x[1].get("fill", 0)):
                    if r["from"] == c and r["cardinality"] == "many_to_one" and r["to"] not in seen:
                        seen.add(r["to"])
                        nxt.append((r["to"], path + [rn]))
            frontier = nxt
        return None

    cert, wo = name_of.get(CERT_TABLE), name_of.get(WORK_ORDER_TABLE)
    if cert and wo:
        ct = table_of[cert]
        scope_col, scope_map = None, {}
        for c, counts in prof_info[ct]["categorical"].items():
            mp = {}
            for v, _ in counts:
                tgt = SCOPE_WORDS.get(slug(v))
                if tgt in area_of:
                    mp.setdefault(tgt, []).append(v)
            if len(mp) >= 2:
                scope_col, scope_map = c, mp
                break
        if scope_map:
            order = [t for t in HUB_ORDER if t in scope_map] + [t for t in scope_map if t not in HUB_ORDER]
            targets = [(t, scope_map[t]) for t in order]
        else:
            targets = [(h, None) for h in hubs]

        def paths_to(start, target):
            direct = [[rn] for rn, r in sorted(relations.items(), key=lambda x: -x[1].get("fill", 0))
                      if r["from"] == start and r["to"] == target and r["cardinality"] == "many_to_one"
                      and r.get("fill", 0) > 0]
            if direct:
                return direct[:3]
            p = up_path(start, target)
            return [p] if p else []

        alternatives, first_hops = [], set()
        for tbl, values in targets:
            hc = name_of[tbl]
            p1s, p2s = paths_to(cert, hc), paths_to(wo, hc)
            if not p1s or not p2s:
                if values:
                    report["rules"].append("BLOCKS: no link from " + cert + " and " + wo + " to " + hc
                                           + " for " + str(scope_col) + " = " + "/".join(values))
                continue
            if not values and all(p1[0] in first_hops for p1 in p1s):
                continue
            what = snake(hc).replace("_", " ")
            base_label = "work orders assigned to the same " + what if tbl == "vendors" else "same " + what
            for p1 in p1s:
                first_hops.add(p1[0])
                for p2 in p2s:
                    alt = {"via": p1 + list(reversed(p2)), "label": base_label}
                    if values:
                        alt["when"] = {"attribute": scope_col, "in": values}
                        alt["label"] += " (" + scope_col + " = " + "/".join(values) + ")"
                    alternatives.append(alt)
        if alternatives:
            labels = list(dict.fromkeys(a["label"] for a in alternatives))
            desc = ("a lapsed / expired / blocked compliance certificate stops OPEN work orders: "
                    + "; ".join(labels)
                    + ". Use for 'which work orders are affected / blocked by certificates'")
            rule = {"from": cert, "to": wo, "via": alternatives[0]["via"], "alternatives": alternatives,
                    "description": desc}
            st = {}
            cert_states = concepts[cert].get("states", {})
            if "blocking" in cert_states:
                st["from"] = ["blocking"]
            elif "blocked" in cert_states:
                st["from"] = ["blocked"]
            if "open" in concepts[wo].get("states", {}):
                st["to"] = ["open"]
            if st:
                rule["states"] = st
            derived["BLOCKS"] = rule
            rel = dict(rule)
            rel.pop("states", None)
            rel["description"] = "work orders linked to a certificate (any status): " + "; ".join(labels)
            derived["CERTIFICATE_WORK"] = rel
        else:
            report["rules"].append("BLOCKS not created: no shared asset/building/vendor path between " + cert + " and " + wo)

    ontology = {"schema": schema, "fingerprint": schema_fingerprint(cat),
                "generated_at": datetime.datetime.now().isoformat(timespec="seconds"),
                "concepts": concepts, "relations": relations, "derived": derived}
    lines = ["Concepts: %d | relations: %d | rules: %s" % (len(concepts), len(relations), ", ".join(derived) or "none")]
    for k in ("empty (skipped)", "missing", "no single-column primary key (skipped)", "rules"):
        if report[k]:
            lines.append(k + ": " + ", ".join(report[k]))
    return ontology, lines


def deep_merge(base, over):
    for k, v in (over or {}).items():
        if isinstance(v, dict) and isinstance(base.get(k), dict):
            deep_merge(base[k], v)
        elif v is None:
            base.pop(k, None)
        else:
            base[k] = v
    return base


# ---------------------------------------------------------------------------
# Ontology model
# ---------------------------------------------------------------------------
class Concept:
    def __init__(self, name, d):
        self.name = name
        self.table = d["table"]
        self.key = d["key"]
        self.label = d.get("label", self.key)
        self.description = d.get("description", "")
        self.synonyms = d.get("synonyms", []) or []
        self.identifiers = d.get("identifiers", []) or []
        self.search = d.get("search", []) or [self.label]
        self.attributes = dict(d.get("attributes", {}) or {})
        self.states = d.get("states", {}) or {}
        self.default_sort = d.get("default_sort")
        self.hub = bool(d.get("hub", False))
        self.values = d.get("values", {}) or {}

    def col(self, attr):
        if attr in self.attributes:
            return self.attributes[attr]
        if attr in self.attributes.values() or attr in (self.key, self.label):
            return attr
        raise OntologyError(self.name + " has no attribute '" + str(attr) + "'. Valid: " + ", ".join(self.attributes))

    def columns_used(self):
        cols = {self.key, self.label, *self.identifiers, *self.search, *self.attributes.values()}
        return {c for c in cols if c}


class Relation:
    JOIN_RE = re.compile(r"\s*(from|to)\.(\w+)\s*=\s*(from|to)\.(\w+)\s*$")

    def __init__(self, name, d):
        self.name = name
        self.from_ = d["from"]
        self.to = d["to"]
        self.cardinality = d.get("cardinality", "many_to_one")
        self.description = d.get("description", "")
        self.fill = float(d.get("fill") or 0)          # share of rows whose link column is set
        #: Whether the share was measured. A relation written by hand carries none, and "0" for it means
        #: "not measured", never "empty": only a measured 0 is a link no row uses.
        self.fill_known = d.get("fill") is not None
        #: Other column pairs that reach the same record (see merge_links): the join is on ANY of them.
        self.also: list[list[tuple[str, str]]] = []
        self.join = []
        for j in d["join"]:
            m = self.JOIN_RE.match(j)
            if not m or {m.group(1), m.group(3)} != {"from", "to"}:
                raise OntologyError("Relation " + name + ": join must look like 'from.col = to.col', got: " + j)
            pairs = {m.group(1): m.group(2), m.group(3): m.group(4)}
            self.join.append((pairs["from"], pairs["to"]))


class Derived:
    def __init__(self, name, d):
        self.name = name
        self.from_ = d["from"]
        self.to = d["to"]
        self.alternatives = [{"via": list(a["via"]), "label": a.get("label", ""), "when": a.get("when")}
                             for a in d.get("alternatives") or []]
        self.via = list(d.get("via") or (self.alternatives[0]["via"] if self.alternatives else []))
        if not self.alternatives:
            self.alternatives = [{"via": self.via, "label": ""}]
        self.states = d.get("states", {}) or {}
        self.description = d.get("description", "")


class Ontology:
    def __init__(self, d, source="ontology"):
        self.path = source
        self.schema = d["schema"]
        self.concepts = {n: Concept(n, c) for n, c in (d.get("concepts") or {}).items()}
        self.relations = {n: Relation(n, r) for n, r in (d.get("relations") or {}).items()}
        self.derived = {n: Derived(n, r) for n, r in (d.get("derived") or {}).items()}
        #: Links read through any of several columns (merge_links). Kept apart from `relations`: the
        #: planner is never shown them and the path search never walks them - only a rule that was
        #: built on one names it.
        self.merged: dict[str, Relation] = {}
        self.col_types: dict = {}
        self._check_internal()

    def _check_internal(self):
        errors = []
        for r in self.relations.values():
            for c in (r.from_, r.to):
                if c not in self.concepts:
                    errors.append("Relation " + r.name + " uses unknown concept " + c)
        for dr in self.derived.values():
            if dr.name in self.relations:
                errors.append("Derived " + dr.name + " clashes with a relation name")
            for alt in dr.alternatives:
                try:
                    _, _, end = self.expand(dr.from_, alt["via"], allow_derived=False)
                    if end != dr.to:
                        errors.append("Derived " + dr.name + ": via chain ends at " + end + ", not " + dr.to)
                except OntologyError as e:
                    errors.append("Derived " + dr.name + ": " + str(e))
            for side, concept in (("from", dr.from_), ("to", dr.to)):
                for s in dr.states.get(side, []) or []:
                    if s not in self.concepts.get(concept, Concept("x", {"table": "x", "key": "x"})).states:
                        errors.append("Derived " + dr.name + ": unknown state " + s + " on " + concept)
        for c in self.concepts.values():
            for sname, cond in c.states.items():
                try:
                    self._walk_condition(c, cond)
                except OntologyError as e:
                    errors.append(c.name + ".states." + sname + ": " + str(e))
        if errors:
            raise OntologyError("Ontology problems in " + self.path + ":\n  - " + "\n  - ".join(errors))

    def _walk_condition(self, concept, cond):
        if "all" in cond or "any" in cond:
            for c in cond.get("all", []) + cond.get("any", []):
                self._walk_condition(concept, c)
            return
        concept.col(cond.get("attribute"))
        ops = [k for k in cond if k in OPS]
        if len(ops) != 1:
            raise OntologyError("condition needs exactly one operator from " + ", ".join(sorted(OPS)) + ": " + str(cond))

    async def bind(self, session, schema: str):
        """Keep the concepts whose columns all exist in `schema` (the scoped views), and record types.

        The views are generated from the tables by a migration; a column added since is missing
        from its view until the migration runs again, and a query naming it would fail. A
        concept like that is dropped with a log line rather than failing every question."""
        rows = await _fetch(session, "SELECT table_name, column_name, data_type FROM information_schema.columns "
                                     "WHERE table_schema = :s", {"s": schema})
        self.col_types = {(r["table_name"], r["column_name"]): r["data_type"] for r in rows}
        tables = {t for t, _ in self.col_types}
        dropped = []
        for c in list(self.concepts.values()):
            missing = [col for col in c.columns_used() if (c.table, col) not in self.col_types]
            if c.table not in tables or missing:
                dropped.append(c.name + (" (no view)" if c.table not in tables else " (missing " + ", ".join(missing) + ")"))
                del self.concepts[c.name]
        for n, r in list(self.relations.items()):
            ok = r.from_ in self.concepts and r.to in self.concepts and all(
                (self.concepts[r.from_].table, fc) in self.col_types and (self.concepts[r.to].table, tc) in self.col_types
                for fc, tc in r.join)
            if not ok:
                del self.relations[n]
        for n, d in list(self.derived.items()):
            try:
                for alt in d.alternatives:
                    self.expand(d.from_, alt["via"], allow_derived=False)
            except (OntologyError, KeyError):
                del self.derived[n]
        if dropped:
            log.warning("ontology.concepts_dropped", schema=schema, dropped=dropped)
        self.schema = schema

    # ---- paths -------------------------------------------------------------------------------
    def _traverse(self, rel, current):
        if rel.from_ == current:
            return (rel, True), rel.to
        if rel.to == current:
            return (rel, False), rel.from_
        raise OntologyError(rel.name + " connects " + rel.from_ + " -> " + rel.to + ", not " + current)

    def expand(self, start, via, allow_derived=True):
        hops, reqs, current = [], [], start
        for name in via:
            if name in self.relations or name in self.merged:
                hop, current = self._traverse(self.relations.get(name) or self.merged[name], current)
                hops.append(hop)
            elif allow_derived and name in self.derived:
                dr = self.derived[name]
                if current == dr.from_:
                    chain, s_start, s_end = dr.via, dr.states.get("from"), dr.states.get("to")
                elif current == dr.to:
                    chain, s_start, s_end = list(reversed(dr.via)), dr.states.get("to"), dr.states.get("from")
                else:
                    raise OntologyError(name + " connects " + dr.from_ + " -> " + dr.to + ", not " + current)
                start_concept = current
                if s_start:
                    reqs.append((len(hops), start_concept, list(s_start)))
                for base in chain:
                    hop, current = self._traverse(self.relations.get(base) or self.merged[base], current)
                    hops.append(hop)
                if s_end:
                    reqs.append((len(hops), current, list(s_end)))
            else:
                raise OntologyError("Unknown relation '" + str(name) + "'")
        return hops, reqs, current

    @staticmethod
    def _direction(hop):
        rel, forward = hop
        if rel.cardinality == "many_to_one":
            return "up" if forward else "down"
        if rel.cardinality == "one_to_many":
            return "down" if forward else "up"
        return "peer"

    def auto_path(self, a, b):
        """Shortest path a -> b. A sibling join (up to a parent, down to its other children) turns
        only at a hub (same site / same equipment), never at a non-hub such as a vendor."""
        if a == b:
            return [], []
        edges = defaultdict(list)
        # Fullest link first. Two relations can join the same pair - work_orders reaches vendors
        # by assigned_vendor and by vendor_id - and the search takes the first it meets, so it
        # took assigned_vendor, empty on every row, and every work-order-by-vendor question
        # answered nothing (1 Oct 2026). An empty link is used only where it is the only one.
        for r in sorted(self.relations.values(), key=lambda r: -r.fill):
            edges[r.from_].append(([r.name], r.to, [self._direction((r, True))]))
            edges[r.to].append(([r.name], r.from_, [self._direction((r, False))]))
        for dr in self.derived.values():
            if not dr.states:
                edges[dr.from_].append(([dr.name], dr.to, ["peer"]))
                edges[dr.to].append(([dr.name], dr.from_, ["peer"]))
        start = (a, False)
        prev, frontier, depth = {start: None}, [start], 0
        while frontier and depth < MAX_PATH_HOPS:
            depth += 1
            nxt = []
            for state in frontier:
                concept, went_up = state
                for names, other, dirs in edges[concept]:
                    up = went_up
                    ok = True
                    for d in dirs:
                        if d == "down" and up:
                            if not self.concepts[concept].hub:
                                ok = False
                            up = False
                        up = up or d == "up"
                    if not ok:
                        continue
                    ns = (other, up)
                    if ns in prev:
                        continue
                    prev[ns] = (state, names)
                    if other == b:
                        via, cur = [], ns
                        while prev[cur]:
                            via = prev[cur][1] + via
                            cur = prev[cur][0]
                        hops, reqs, _ = self.expand(a, via)
                        return hops, reqs
                    nxt.append(ns)
            frontier = nxt
        raise OntologyError("No automatic path from " + a + " to " + b + ". Give 'via' explicitly" + self._via_hint(a, b))

    #: How many equally short routes auto_paths returns at most: each is one EXISTS in the query.
    MAX_ALT_PATHS = 12

    def auto_paths(self, a, b):
        """Every shortest path a -> b, as [(hops, reqs)], in the order auto_path would meet them,
        so the first is auto_path's own. Same turning rule as auto_path. A path through a link that
        is empty on every row (fill 0) is left out unless no other path exists - the rule
        auto_path follows by trying the fullest link first.

        For a constraint that several routes reach (24 Nov 2026): a vendor is at a building through
        its work orders, assets, certificates, contracts, plans or planned visits, and auto_path's
        one route answered "vendors at Aire Mill Court" with the 11 that had planned visits there,
        leaving out 4 - one of them Blocked."""
        if a == b:
            return [([], [])]
        edges = defaultdict(list)
        for r in sorted(self.relations.values(), key=lambda r: -r.fill):
            edges[r.from_].append(([r.name], r.to, [self._direction((r, True))]))
            edges[r.to].append(([r.name], r.from_, [self._direction((r, False))]))
        for dr in self.derived.values():
            if not dr.states:
                edges[dr.from_].append(([dr.name], dr.to, ["peer"]))
                edges[dr.to].append(([dr.name], dr.from_, ["peer"]))
        start = (a, False)
        seen, frontier = {start}, [(start, [])]
        for _depth in range(MAX_PATH_HOPS):
            nxt, found, layer = [], [], set()
            for (concept, went_up), via in frontier:
                for names, other, dirs in edges[concept]:
                    up, ok = went_up, True
                    for d in dirs:
                        if d == "down" and up:
                            if not self.concepts[concept].hub:
                                ok = False
                            up = False
                        up = up or d == "up"
                    if not ok:
                        continue
                    ns = (other, up)
                    if ns in seen:
                        continue
                    if other == b:
                        found.append(via + names)
                    elif len(nxt) < 200:
                        layer.add(ns)
                        nxt.append((ns, via + names))
            if found:
                def empty(v):
                    return any(n in self.relations and self.relations[n].fill <= 0 for n in v)
                kept = [v for v in found if not empty(v)] or found[:1]
                out, keys = [], set()
                for v in kept:
                    if tuple(v) in keys:
                        continue
                    keys.add(tuple(v))
                    hops, reqs, _ = self.expand(a, v)
                    out.append((hops, reqs))
                    if len(out) >= self.MAX_ALT_PATHS:
                        break
                return out
            seen |= layer
            frontier = nxt
        raise OntologyError("No automatic path from " + a + " to " + b + ". Give 'via' explicitly" + self._via_hint(a, b))

    def _via_hint(self, a, b):
        hints = [n for n, d in self.derived.items() if {d.from_, d.to} == {a, b}]
        hints += [n for n, r in self.relations.items() if {r.from_, r.to} == {a, b}]
        return (", e.g. [" + "] or [".join(hints) + "]") if hints else " as a chain of relation names"

    def derived_variants(self, start, name):
        dr = self.derived[name]
        if start == dr.from_:
            s_start, s_end, rev = dr.states.get("from"), dr.states.get("to"), False
        elif start == dr.to:
            s_start, s_end, rev = dr.states.get("to"), dr.states.get("from"), True
        else:
            raise OntologyError(name + " connects " + dr.from_ + " -> " + dr.to + ", not " + start)
        out = []
        for alt in dr.alternatives:
            chain = list(reversed(alt["via"])) if rev else alt["via"]
            hops, _, end = self.expand(start, chain, allow_derived=False)
            reqs = []
            if s_start:
                reqs.append((0, start, list(s_start)))
            if s_end:
                reqs.append((len(hops), end, list(s_end)))
            when = None
            if alt.get("when"):
                when = (len(hops) if rev else 0, alt["when"])
            out.append((hops, reqs, alt["label"] or name, when))
        return out

    def resolve_path(self, a, b, via):
        if via:
            hops, reqs, end = self.expand(a, via)
            if end != b:
                raise OntologyError("via " + str(via) + " from " + a + " ends at " + end + ", not " + b)
            return hops, reqs
        return self.auto_path(a, b)

    # ---- LLM view ----------------------------------------------------------------------------
    def relevant_concepts(self, question):
        qwords = set(re.findall(r"[a-z0-9]+", question.lower()))
        hit = set()
        for c in self.concepts.values():
            for n in [c.name, c.table] + c.synonyms:
                words = set(re.findall(r"[a-z0-9]+", re.sub(r"(?<!^)(?=[A-Z])", " ", n).lower()))
                sing = {w[:-1] if w.endswith("s") else w for w in words}
                if words and (words <= qwords or sing <= {w[:-1] if w.endswith("s") else w for w in qwords}):
                    hit.add(c.name)
        keep = set(hit) | {c.name for c in self.concepts.values() if c.hub}
        for r in self.relations.values():
            if r.from_ in hit or r.to in hit:
                keep |= {r.from_, r.to}
        for d in self.derived.values():
            if d.from_ in hit or d.to in hit:
                keep |= {d.from_, d.to}
        return keep

    def describe_for_llm(self, question=None, max_full=40):
        keep = set(self.concepts)
        if question and len(self.concepts) > max_full:
            keep = self.relevant_concepts(question)
        lines = ["CONCEPTS (name: description | synonyms | attributes [known values] | states)"]
        for c in self.concepts.values():
            if c.name not in keep:
                continue
            attrs = []
            for a in c.attributes:
                v = c.values.get(a)
                attrs.append(a + (" [" + "|".join(map(str, v[:15])) + "]" if v else ""))
            states = "; ".join(s + " = " + (v.get("description") or "") for s, v in c.states.items())
            lines.append("- " + c.name + ": " + c.description
                         + " | synonyms: " + ", ".join(c.synonyms)
                         + " | attributes: " + ", ".join(attrs)
                         + (" | states: " + states if states else "")
                         + (" | codes in: " + ", ".join(c.identifiers) if c.identifiers else ""))
        others = sorted(set(self.concepts) - keep)
        if others:
            lines.append("(other concepts, ask for them by name if needed: " + ", ".join(others) + ")")
        lines.append("\nRELATIONS (name: from -> to, meaning)")
        for r in self.relations.values():
            if r.from_ in keep and r.to in keep:
                lines.append("- " + r.name + ": " + r.from_ + " -> " + r.to + ", " + r.description)
        if self.derived:
            lines.append("\nDERIVED BUSINESS RULES (usable in via like a relation)")
            for d in self.derived.values():
                if d.from_ in keep and d.to in keep:
                    st = ""
                    if d.states:
                        st = " [only " + ", ".join(k + " " + "/".join(v) for k, v in d.states.items()) + "]"
                    alts = (" | links: " + "; ".join(dict.fromkeys(a["label"] for a in d.alternatives if a["label"]))
                            if len(d.alternatives) > 1 else "")
                    lines.append("- " + d.name + ": " + d.from_ + " -> " + d.to + ", " + d.description + st + alts)
        return "\n".join(lines)

    def explain_state(self, concept, state):
        cond = self.concepts[concept].states[state]

        def fmt(c):
            if "all" in c:
                return "(" + " AND ".join(fmt(x) for x in c["all"]) + ")"
            if "any" in c:
                return "(" + " OR ".join(fmt(x) for x in c["any"]) + ")"
            op = next(k for k in c if k in OPS)
            return c["attribute"] + " " + op + " " + json.dumps(c[op], default=str)
        return concept + "." + state + " := " + fmt({k: v for k, v in cond.items() if k != "description"})


# ---------------------------------------------------------------------------
# Building and caching the ontology
# ---------------------------------------------------------------------------
_ONTOLOGY: dict[str, Ontology] = {}
_BUILD_LOCK = asyncio.Lock()


def built_ontology() -> "Ontology | None":
    """The ontology already built in this process, or None - never a build and never a wait. The
    orchestrator's planner reads it to know what records exist and how they are linked; a planning
    call must not queue behind a fifteen-minute build, so before the first build it plans as it
    always did."""
    for onto in reversed(list(_ONTOLOGY.values())):
        return onto
    return None


def _cache_path(fp: str) -> str:
    """Where the built ontology for this schema fingerprint is kept. ONTOLOGY_CACHE_DIR names a
    directory that outlives the container (a Docker volume locally): the build is one value-profile
    query per column, ~15 minutes against the Azure database, and /tmp lost it on every rebuild
    (2 Nov 2026). The fingerprint is the schema's, so a changed schema still builds afresh."""
    folder = os.environ.get("ONTOLOGY_CACHE_DIR") or tempfile.gettempdir()
    try:
        os.makedirs(folder, exist_ok=True)
    except OSError:
        folder = tempfile.gettempdir()
    return os.path.join(folder, "cafm_ontology_" + fp + ".json")


#: How long a record question waits for an ontology that is still being built before it says so.
#: The build carries on (it is shielded), so the next question finds it ready (2 Nov 2026).
#: 90 s, not 25 (25 Nov 2026): on a freshly started process the startup load (api/main.py) - the
#: cached build read back and bound against the database - outlasted 25 s, and twice on 24 Nov a
#: planned answer_from_records step gave up with "The records are still being loaded." moments
#: before the load finished. A build from scratch (~15 minutes) still answers "still loading".
ONTOLOGY_WAIT_S = float(os.environ.get("ONTOLOGY_WAIT_S", "90"))
#: The longest one build may take before it is abandoned (its connection with it) and the next
#: question starts afresh. A healthy build against the Azure database is ~15 minutes.
ONTOLOGY_BUILD_TIMEOUT_S = float(os.environ.get("ONTOLOGY_BUILD_TIMEOUT_S", "1800"))


def _session_factory():
    from ..database import _get_session_factory
    return _get_session_factory()


async def get_ontology() -> Ontology:
    """The ontology for the database this service reads, built once per schema fingerprint."""
    factory = _session_factory()
    async with factory() as s:
        async with s.begin():
            await s.execute(text("SET TRANSACTION READ ONLY"))
            cat = await load_catalog(s, BASE_SCHEMA)
    fp = schema_fingerprint(cat)
    if fp in _ONTOLOGY:
        return _ONTOLOGY[fp]
    async with _BUILD_LOCK:
        if fp in _ONTOLOGY:
            return _ONTOLOGY[fp]
        data = None
        try:
            with open(_cache_path(fp), encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError):
            data = None
        if data is None:
            async with factory() as s:
                async with s.begin():
                    await s.execute(text("SET TRANSACTION READ ONLY"))
                    await s.execute(text("SET LOCAL statement_timeout = 60000"))
                    # Bounded (2 Nov 2026): a build whose connection the server dropped mid-way
                    # waited on it for ever, holding the lock every record question queues on.
                    log.info("ontology.build_started", fingerprint=fp, limit_s=ONTOLOGY_BUILD_TIMEOUT_S)
                    data, lines = await asyncio.wait_for(
                        build_ontology(s, BASE_SCHEMA), timeout=ONTOLOGY_BUILD_TIMEOUT_S)
            log.info("ontology.built", fingerprint=fp, report=lines)
            try:
                with open(_cache_path(fp), "w", encoding="utf-8") as f:
                    json.dump(data, f, default=str)
            except OSError:
                pass
        over = os.environ.get("ONTOLOGY_OVERRIDES")
        if over and os.path.exists(over):
            with open(over, encoding="utf-8") as f:
                deep_merge(data, json.load(f))
        onto = Ontology(data, source="ontology " + fp)
        async with factory() as s:
            async with s.begin():
                await s.execute(text("SET TRANSACTION READ ONLY"))
                await onto.bind(s, SCOPED_SCHEMA)
        add_named_code_columns(onto)
        links = add_certificate_links(onto)
        log.info("ontology.certificate_links", rules=links)
        _ONTOLOGY[fp] = onto
        return onto


# ---------------------------------------------------------------------------
# SQL compilation
# ---------------------------------------------------------------------------
#: Calendar periods a filter may name: (start, end) as SQL, end exclusive. "last month" asked on
#: 1 Oct is 1 Sep 00:00 up to 1 Oct 00:00 - every timestamp in September, whatever the column type.
_M, _W, _Q, _Y = ("date_trunc('month', CURRENT_DATE)", "date_trunc('week', CURRENT_DATE)",
                  "date_trunc('quarter', CURRENT_DATE)", "date_trunc('year', CURRENT_DATE)")
PERIODS = {
    "today": ("CURRENT_DATE", "(CURRENT_DATE + INTERVAL '1 day')"),
    "yesterday": ("(CURRENT_DATE - INTERVAL '1 day')", "CURRENT_DATE"),
    "this_week": (_W, "(" + _W + " + INTERVAL '1 week')"),
    "last_week": ("(" + _W + " - INTERVAL '1 week')", _W),
    "this_month": (_M, "(" + _M + " + INTERVAL '1 month')"),
    "last_month": ("(" + _M + " - INTERVAL '1 month')", _M),
    "next_month": ("(" + _M + " + INTERVAL '1 month')", "(" + _M + " + INTERVAL '2 month')"),
    "this_quarter": (_Q, "(" + _Q + " + INTERVAL '3 month')"),
    "last_quarter": ("(" + _Q + " - INTERVAL '3 month')", _Q),
    "this_year": (_Y, "(" + _Y + " + INTERVAL '1 year')"),
    "last_year": ("(" + _Y + " - INTERVAL '1 year')", _Y),
    "last_7_days": ("(CURRENT_DATE - INTERVAL '7 day')", "(CURRENT_DATE + INTERVAL '1 day')"),
    "last_30_days": ("(CURRENT_DATE - INTERVAL '30 day')", "(CURRENT_DATE + INTERVAL '1 day')"),
    "last_90_days": ("(CURRENT_DATE - INTERVAL '90 day')", "(CURRENT_DATE + INTERVAL '1 day')"),
    "year_to_date": (_Y, "(CURRENT_DATE + INTERVAL '1 day')"),
}

#: A rolling window of any length: next_60_days, last_14_days, next_2_weeks (12 Nov 2026). Only
#: last_7/30/90_days were named, and nothing looked forward further than next_month, so "statutory
#: inspections due in the next 60 days" could not be planned at all - three attempts, then "within
#: needs a period" as the tool's answer (turn-4381e9d1938446d5). next_N counts today and the N days
#: after it; last_N the N days before today and today, as last_30_days always has.
_ROLLING = re.compile(r"^(next|last|past|previous|coming)_(\d{1,4})_(day|week|month)s?$")
_ROLLING_DAYS = {"day": 1, "week": 7, "month": 30}
MAX_ROLLING_DAYS = 3660
ROLLING_HELP = "next_<N>_days, last_<N>_days (any N, e.g. next_60_days)"


def _rolling(name: str):
    """(start, end) SQL for a rolling period name, or None. The number is an int we parsed, never text."""
    m = _ROLLING.match(name or "")
    if not m:
        return None
    days = int(m.group(2)) * _ROLLING_DAYS[m.group(3)]
    if not 1 <= days <= MAX_ROLLING_DAYS:
        return None
    if m.group(1) in ("next", "coming"):
        return ("CURRENT_DATE", "(CURRENT_DATE + INTERVAL '" + str(days + 1) + " day')")
    return ("(CURRENT_DATE - INTERVAL '" + str(days) + " day')", "(CURRENT_DATE + INTERVAL '1 day')")


def period_bounds(name: str):
    """(start, end) SQL, end exclusive, for a period `period_of` accepted."""
    return PERIODS.get(name) or _rolling(name)


def period_of(value):
    """'last_month', 'Last month', 'last-month', 'start_of_last_month', 'last_month_end' -> (name, edge).
    edge is None for the whole period, 'start' or 'end' for one of its bounds."""
    if not isinstance(value, str):
        return None
    v = re.sub(r"[\s\-]+", "_", value.strip().lower())
    edge = None
    for pre, e in (("start_of_", "start"), ("beginning_of_", "start"), ("end_of_", "end")):
        if v.startswith(pre):
            v, edge = v[len(pre):], e
    for suf, e in (("_start", "start"), ("_begin", "start"), ("_end", "end")):
        if v.endswith(suf):
            v, edge = v[: -len(suf)], e
    return (v, edge) if (v in PERIODS or _rolling(v)) else None


def date_expr(value):
    per = period_of(value)
    if per:
        start, end = period_bounds(per[0])
        # An inclusive end (lte, BETWEEN) stops just before the next period begins.
        return start if per[1] != "end" else "(" + end + " - INTERVAL '1 microsecond')"
    m = RELATIVE_DATE_RE.match(str(value).strip())
    if not m:
        return None
    if not m.group(1):
        return "CURRENT_DATE"
    n = int(m.group(2)) * {"d": 1, "w": 7, "m": 30, "y": 365}[m.group(3).lower()]
    return "(CURRENT_DATE " + ("+" if m.group(1) == "+" else "-") + " " + str(int(n)) + " * INTERVAL '1 day')"


def _as_date(value):
    """An ISO date or timestamp as the object the driver can encode, else None."""
    text = str(value).strip()
    try:
        if ISO_DATE_RE.match(text):
            return _dt.date.fromisoformat(text)
        return _dt.datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None


def value_expr(value, p: Params, col_type: str = ""):
    d = date_expr(value) if isinstance(value, str) else None
    if d is not None:
        return d
    if isinstance(value, str) and ISO_DATE_RE.match(value):
        # A real date object, not the text of one. asyncpg encodes a parameter by its DECLARED
        # type, so CAST(:p0 AS date) makes it ask the value for toordinal(); a str has none and
        # the statement dies before Postgres sees it. That emptied both steps of the October
        # hoist question on 30 Oct and read back as "the query failed".
        return p.add(_as_date(value), "date")
    if col_type in NUMERIC_TYPES:
        try:
            return p.add(str(float(value)), "numeric")
        except (TypeError, ValueError):
            raise OntologyError("not a number: " + repr(value))
    if col_type == "boolean":
        return p.add(str(value).strip().lower() in ("true", "1", "yes", "t"), "boolean")
    if col_type in DATE_TYPES:
        return p.add(_as_date(value) or str(value), "timestamptz")
    return p.add(str(value))


#: Column types a period can be compared against. An empty type means the types were not
#: loaded, which is not the same as knowing the column is text, so it is left alone.
_TEXT_TYPES = {"text", "character varying", "character"}
_DATE_OPS = {"eq", "ne", "lt", "lte", "gt", "gte", "between", "within"}


def _date_value(v) -> bool:
    """A value value_expr turns into a date whatever the column: a period, today+Nd, YYYY-MM-DD."""
    return isinstance(v, str) and (date_expr(v) is not None or bool(ISO_DATE_RE.match(v)))


def date_filter_problem(name: str, ctype: str, op: str, value) -> str | None:
    """Why a filter cannot compare a column of type `ctype` with `value`, else None.

    A period filter compiles to `col >= <timestamp>`, and Postgres has no such operator for a
    text column: it answers "operator does not exist: character varying >= timestamp with time
    zone", which tells the model nothing it can act on. Say which column and why instead, so the
    step can be replanned onto one that holds a date.

    25 Nov 2026: for ANY column whose known type is not a date - buildings.hoist_score is integer,
    and "hoist_score BETWEEN CAST(:p0 AS date) ..." died as "integer >= date" (2 Nov) - and for a
    range (gte, between) as well as a period. A date column is compared only with a date: any
    other text is bound as a str under a timestamptz cast, which the driver cannot encode.
    validate_plan asks this too, so the model is told while planning and tries again."""
    if op not in _DATE_OPS:
        return None
    per = period_of(value) if op in ("eq", "ne", "within") else None
    if op == "within" and not per:
        return "within needs a period: " + ", ".join(PERIODS) + ", " + ROLLING_HELP
    whole = bool(per) and (op == "within" or not per[1])   # eq last_month compiles as within it
    vals = value if isinstance(value, list) else [value]
    if ctype in DATE_TYPES:
        odd = [v for v in vals if not (_date_value(v) or (isinstance(v, str) and _as_date(v)))]
        if odd:
            return (name + " holds dates, and " + repr(odd[0]) + " is not one - use YYYY-MM-DD, "
                    "today+Nd / today-Nd or a period")
        return None
    if not ctype:
        return None
    if op in ("eq", "ne") and ctype in _TEXT_TYPES and not whole:
        return None                                  # compared as text, which Postgres can do
    if whole or any(_date_value(v) for v in vals):
        return (name + " is " + ctype + ", not a date column, so it cannot be filtered by "
                + repr(value) + " - choose a column that holds a date")
    return None


def compile_condition(onto, concept, alias, cond, p: Params) -> str:
    if "all" in cond or "any" in cond:
        key = "all" if "all" in cond else "any"
        parts = [compile_condition(onto, concept, alias, c, p) for c in cond[key]]
        return "(" + (" AND " if key == "all" else " OR ").join(parts) + ")"
    col = concept.col(cond["attribute"])
    op = next(k for k in cond if k in OPS)
    v = cond[op]
    if op == "eq" and period_of(v) and not period_of(v)[1]:
        op = "within"                         # "raised_at eq last_month" means within it
    e = qi(alias) + "." + qi(col)
    et = "lower(" + e + "::text)"
    ctype = onto.col_types.get((concept.table, col), "")
    numeric_or_date = ctype not in ("text", "character varying", "character", "")
    problem = date_filter_problem(col, ctype, op, v)
    if problem:
        raise OntologyError(problem)
    if op in ("in", "not_in"):
        ph = p.add([str(x).lower() for x in (v if isinstance(v, list) else [v])], "text[]")
        if op == "in":
            return et + " = ANY(" + ph + ")"
        return "(" + e + " IS NULL OR " + et + " <> ALL(" + ph + "))"
    if op in ("eq", "ne"):
        sym = "=" if op == "eq" else "<>"
        if numeric_or_date:
            return e + " " + sym + " " + value_expr(v, p, ctype)
        return et + " " + sym + " " + p.add(str(v).lower())
    if op in ("lt", "lte", "gt", "gte"):
        sym = {"lt": "<", "lte": "<=", "gt": ">", "gte": ">="}[op]
        return e + " " + sym + " " + value_expr(v, p, ctype)
    if op == "within":
        per = period_of(v)
        if not per:
            raise OntologyError("within needs a period: " + ", ".join(PERIODS) + ", " + ROLLING_HELP)
        start, end = period_bounds(per[0])
        return "(" + e + " >= " + start + " AND " + e + " < " + end + ")"
    if op == "between":
        if not isinstance(v, list) or len(v) != 2:
            raise OntologyError("between needs [low, high]")
        a, b = period_of(v[0]), period_of(v[1])
        if a and b and a[0] == b[0] and not a[1] and not b[1]:      # ["last_month", "last_month"]
            start, end = period_bounds(a[0])
            return "(" + e + " >= " + start + " AND " + e + " < " + end + ")"
        return e + " BETWEEN " + value_expr(v[0], p, ctype) + " AND " + value_expr(v[1], p, ctype)
    if op == "contains":
        return e + "::text ~* " + p.add(loose_pattern(str(v)))
    if op == "is_null":
        return e + (" IS NULL" if v in (True, "true", "True", 1) else " IS NOT NULL")
    raise OntologyError("Unsupported operator " + op)


def compile_states(onto, concept, alias, states, p):
    states = [s for s in states if s in concept.states]
    if not states:
        return None
    parts = [compile_condition(onto, concept, alias, {k: v for k, v in concept.states[s].items() if k != "description"}, p)
             for s in states]
    return parts[0] if len(parts) == 1 else "(" + " OR ".join(parts) + ")"


def compile_filter(onto, concept, alias, f, p):
    return compile_condition(onto, concept, alias, {"attribute": f["attribute"], f["op"]: f.get("value")}, p)


def _join_conds(onto, rel, fa, ta):
    ft, tt = onto.concepts[rel.from_].table, onto.concepts[rel.to].table

    def pairs(join):
        conds = []
        for fc, tc in join:
            left, right = qi(fa) + "." + qi(fc), qi(ta) + "." + qi(tc)
            if onto.col_types.get((ft, fc)) != onto.col_types.get((tt, tc)):
                left, right = left + "::text", right + "::text"
            conds.append(left + " = " + right)
        return conds

    conds = pairs(rel.join)
    if not getattr(rel, "also", None):
        return conds
    # Any of the link columns reaches the record: one join, not one query per column.
    return ["(" + " OR ".join("(" + " AND ".join(c) + ")" for c in [conds, *[pairs(j) for j in rel.also]]) + ")"]


class QueryBuilder:
    def __init__(self, onto, focus_concept):
        self.onto = onto
        self.focus = onto.concepts[focus_concept]
        self.joins: list[str] = []
        self.n = 0

    def add_path(self, hops, start_alias="f", start_concept=None):
        start_concept = start_concept or self.focus.name
        nodes = [(start_alias, self.onto.concepts[start_concept])]
        for rel, forward in hops:
            prev_alias, _ = nodes[-1]
            nxt = self.onto.concepts[rel.to if forward else rel.from_]
            self.n += 1
            alias = "j" + str(self.n)
            fa, ta = (prev_alias, alias) if forward else (alias, prev_alias)
            self.joins.append(" JOIN " + qi(self.onto.schema) + "." + qi(nxt.table) + " AS " + qi(alias)
                              + " ON " + " AND ".join(_join_conds(self.onto, rel, fa, ta)))
            nodes.append((alias, nxt))
        return nodes

    def from_clause(self):
        return " FROM " + qi(self.onto.schema) + "." + qi(self.focus.table) + " AS f" + "".join(self.joins)


def attr_select(alias, concept, prefix=""):
    return [qi(alias) + "." + qi(col) + " AS " + qi(prefix + attr) for attr, col in concept.attributes.items()]


def sort_expr(alias, concept, sort):
    sort = sort or concept.default_sort
    if not sort:
        return "NULL", "asc"
    return qi(alias) + "." + qi(concept.col(sort["attribute"])), (sort.get("dir") or "desc").lower()


def key_condition(alias, column, keys, p: Params):
    return qi(alias) + "." + qi(column) + "::text = ANY(" + p.add([str(k) for k in keys], "text[]") + ")"


def where_sql(parts):
    return (" WHERE " + " AND ".join(parts)) if parts else ""


# ---------------------------------------------------------------------------
# Planning (LLM -> JSON plan -> validated)
# ---------------------------------------------------------------------------
PLAN_SCHEMA = """{
  "question_type": "single" | "list" | "count",
  "focus":       {"concept": C, "match": "name or code or null", "states": [..], "filters": [F..]},
  "constraints": [{"concept": C, "match": "name or code or null", "via": [relation names] or [], "states": [], "filters": []}],
  "include":     [{"name": "short_label", "concept": C, "via": [..] or [], "states": [], "filters": [],
                   "sort": {"attribute": A, "dir": "asc" | "desc"} or null, "limit": N}],
  "aggregate":   null | {"count_by": [{"concept": C, "attribute": A, "by": "month" | "quarter" | "year" (a date only; optional)}],
                         "sum": [{"concept": the focus concept, "attribute": a numeric attribute of it}]}
}
F = {"attribute": A, "op": "eq|ne|in|not_in|lt|lte|gt|gte|between|within|contains|is_null", "value": V}"""

PLAN_GUIDE = """How to plan:
- focus = the records the user wants listed, counted or explained.
- constraints = records that RESTRICT the focus (the site / building / asset / meter named in the question).
  Leave "via" empty to let the engine find the path, or name relations / derived rules.
- include = related records to fetch FOR EACH focus record (vendor, last PPM, open work orders, readings,
  inspections, anomalies ...). For "last"/"latest"/"next" use sort + limit 1. Use a separate include per need.
- For the STATUS of one named asset, also include its latest inspection (sort by date, limit 1) and its open
  work orders, when those concepts exist.
- Prefer STATES (blocked, open, overdue, expired ...) over filters whenever a state expresses the condition.
  Lapsed or expired certificates are the state "lapsed" (it reads the expiry date too), never a filter on status.
  Several states on one node mean ANY of them. For "blocked certificates that affect work" use the state whose
  description says to use it (e.g. blocking) and the rule BLOCKS.
- Codes such as PT-B-301-A-BOILER-01 or WO-123 go in "match" of the concept that owns them. A name such as
  "Lift Asset-4471" goes in "match" whole.
- "match" holds the record's OWN name or code, as the user wrote it - never the kind of record around it:
  "how many floors in JASMEET BUILDING" -> Building match "JASMEET"; "the Bishopsgate site" -> match
  "Bishopsgate". Never correct the spelling. A name goes in "match", never in a filter on name.
- Dates in filters may be "today", "today+30d", "today-7d" or YYYY-MM-DD.
- For a calendar period use op "within" with a period name - never invent a date word:
  {"attribute": "raised_at", "op": "within", "value": "last_month"}. Periods: today, yesterday, this_week, last_week, this_month, last_month, next_month, this_quarter, last_quarter, this_year, last_year, last_7_days, last_30_days, last_90_days, year_to_date;
  and a rolling window of any length, counted from today: next_<N>_days or last_<N>_days
  ("due in the next 60 days" = within next_60_days; "raised in the last 14 days" = within last_14_days).
  "How many raised last month and how many are closed" = the work orders raised within last_month, counted by status.
- For a TOTAL, an amount, a value or an average of a number (rent owed, invoice value, budget, actual,
  variance, hours, pay) put the focus record's numeric attribute(s) under aggregate "sum": the engine returns
  the exact total and the record count for each count_by group, or one grand total when there is no count_by.
  Never list rows for the answer to add up. For the "highest", "largest", "smallest" or "top" of an amount,
  sum it counted by the thing being ranked (the account, the tenant, the building): the groups come back
  largest total first. Budget against actual = the budget records with sum of
  budget_amount, actual_amount and variance_amount, counted by what it is compared across (account_name,
  account_group, category, period_month, or the building's name).
- Leases, lettable units, the tenant ledger, budget lines, loans, insurance policies, staff, capital projects,
  violations, property tax and valuations are recorded per BUILDING. In a question about them a "property" is
  the Building concept (its profile holds the region) - never Site.
- The "space type" or "unit type" of something that is let is the lettable unit's unit_type, not the Space
  concept. "Per unit of energy" or "cost per unit" names a measure (kWh): it never means a lettable unit.
- To count or total by calendar month, quarter or year ("each month", "per quarter", "by year"), put the
  date attribute in count_by with "by": "month", "quarter" or "year" - never count by the bare date, which
  gives one group per day. "Renewal rate each month" = the leases counted by end_date "by": "month" and by
  renewal_status.
- "Staffing inefficiencies" = the timesheets with sum of overtime_hours (and hours_worked) counted by the
  employee or the building: the largest overtime first. Not a list of shifts.
- "Above budget", "below budget", "over" or "under budget" and "variance" are read from the budget records
  (variance_amount, variance_is_favorable), filtered by account_group or account_name - never by comparing
  two attributes of a work order with each other.
- Use only concept, attribute, state and relation names that exist in the ontology.

Illustrative examples (concept/relation names may differ - always use the names listed in the ontology above):
Q: In Bishopsgate Tower which compliance certificates are blocked and which work orders do they affect?
{"question_type":"list","focus":{"concept":"ComplianceCertificate","match":null,"states":["blocked"],"filters":[]},
 "constraints":[{"concept":"Building","match":"Bishopsgate Tower","via":[],"states":[],"filters":[]}],
 "include":[{"name":"affected_work_orders","concept":"WorkOrder","via":["BLOCKS"],"states":[],"filters":[],"sort":null,"limit":50}],
 "aggregate":null}
Q: How many open work orders does each building have?
{"question_type":"count","focus":{"concept":"WorkOrder","match":null,"states":["open"],"filters":[]},
 "constraints":[{"concept":"Building","match":null,"via":[],"states":[],"filters":[]}],"include":[],
 "aggregate":{"count_by":[{"concept":"Building","attribute":"name"}]}}
Q: List the vendors with the most work orders at Bishopsgate Tower, with the count for each.
(A ranking or a "per X" breakdown is ALWAYS an aggregate counted by X - never a list of rows to count.)
{"question_type":"count","focus":{"concept":"WorkOrder","match":null,"states":[],"filters":[]},
 "constraints":[{"concept":"Building","match":"Bishopsgate Tower","via":[],"states":[],"filters":[]},
                {"concept":"Vendor","match":null,"via":[],"states":[],"filters":[]}],"include":[],
 "aggregate":{"count_by":[{"concept":"Vendor","attribute":"name"}]}}"""


#: "vendors with the most work orders", "top 5 buildings", "how many … per vendor" - a ranking or a
#: breakdown, answered by counting in SQL, never by counting a capped list of rows.
_RANK_RE = re.compile(r"\b(most(?!\s+(?:recent\w*|latest|current|up)\b)|fewest|least(?!\s+recent\w*\b)"
                      r"|top\s+\d+|rank\w*|busiest)\b", re.I)
_GROUP_RE = re.compile(r"\b(?:per|by|for\s+each|each|every|across\s+(?:all\s+)?(?:the\s+)?)\s+([a-z][a-z ]{1,30}?)s?\b"
                       r"(?=[\s,.?!]|$)", re.I)


def _concept_words(onto) -> dict[str, str]:
    """Words a question uses for each concept: its name split ("WorkOrder" -> "work order") and synonyms."""
    out: dict[str, str] = {}
    for name, c in onto.concepts.items():
        words = [re.sub(r"(?<!^)(?=[A-Z])", " ", name).lower(),
                 *[str(s).lower() for s in (getattr(c, "synonyms", None) or [])]]
        for w in words:
            w = w.strip()
            if w:
                out.setdefault(w, name)
                out.setdefault(w + "s", name)
    return out


_PER_UNIT_RE = re.compile(r"\bper unit\b", re.IGNORECASE)

#: Records asked about that this deployment does not hold. An empty table is not a concept, so the
#: planner cannot see that it exists and is empty: it plans against whatever is nearest, and "what
#: percentage of subsidies has not been received" came back as a count of purchase reports. Each rule
#: stops applying by itself once its table has rows. (words in the question, the table, what to say)
NOT_ON_RECORD = [
    (re.compile(r"\bsubsid", re.IGNORECASE), "subsidy_receivables",
     "Not on record: no subsidy billing or receipts are held for any building you can see, because no "
     "affordable-housing program is loaded. There is nothing to work a percentage from. Say so plainly and "
     "do not answer from another kind of record."),
    (re.compile(r"\brecertification", re.IGNORECASE), "tenant_recertifications",
     "Not on record: no household recertifications are held for any building you can see, because no "
     "affordable-housing program is loaded. A certificate renewal is a different thing and is not the answer."),
    (re.compile(r"\binspection deficienc", re.IGNORECASE), "inspection_deficiencies",
     "Not on record: no agency housing inspections or their deficiencies are held for any building you can "
     "see. An asset condition inspection or a certificate defect is a different record: do not present "
     "either as a housing inspection deficiency."),
]


_UNNAMED_PLACE = re.compile(r"^\s*(?:this|the|our|my|that)\s+(?:property|properties|building|buildings|site|portfolio)\s*$",
                            re.IGNORECASE)


def drop_unnamed_places(plan) -> list[str]:
    """"This property" names no building. Matched as a name it was not found, and "What is the current
    market value of this property?" came back "Could not find 'this property'" (4 Dec 2026). With no
    building named, the answer covers every building the caller can see (a thread's building is
    carried in before this, by answer_from_records)."""
    dropped = []
    for node in [plan["focus"]] + list(plan["constraints"]):
        m = node.get("match")
        if isinstance(m, str) and _UNNAMED_PLACE.match(m):
            dropped.append(m.strip())
            node["match"] = None
    if not dropped:
        return []
    return ["No building was named ('" + "', '".join(dropped) + "'): the answer covers every building you "
            "can see. Say so, and give the figures building by building."]


def per_unit_rate(onto, plan, question: str | None):
    """A plan that reads "per unit" as a breakdown by lettable unit, made a rate.

    "How many employees per unit?" was planned as the employees restricted to the lettable units and
    counted by unit: every suite came back with the same 46 beside it (4 Dec 2026). The focus is
    counted per building instead, and the plan returned here counts the lettable units per building,
    so the answer can divide one by the other. None when the plan is not that."""
    if not _PER_UNIT_RE.search(question or "") or "Building" not in onto.concepts:
        return None
    if onto.concepts[plan["focus"]["concept"]].table == "units":
        return None
    units = [c for c in plan["constraints"] if onto.concepts.get(c["concept"]) is not None
             and onto.concepts[c["concept"]].table == "units"]
    if not units:
        return None
    unit_names = {c["concept"] for c in units}
    building = next((c for c in plan["constraints"] if c["concept"] == "Building"), None)
    plan["constraints"] = [c for c in plan["constraints"] if c["concept"] not in unit_names]
    if building is None:
        building = {"concept": "Building", "match": None, "via": [], "states": [], "filters": []}
        plan["constraints"].append(building)
    by_building = [{"concept": "Building", "attribute": onto.concepts["Building"].label}]
    agg = dict(plan.get("aggregate") or {})
    kept = [g for g in agg.get("count_by") or [] if g.get("concept") not in unit_names]
    agg["count_by"] = kept or by_building
    plan["aggregate"] = agg
    unit = next(iter(unit_names))
    return normalise_plan({
        "question_type": "count",
        "focus": {"concept": unit, "match": None, "states": [], "filters": []},
        "constraints": [{"concept": "Building", "match": building.get("match"), "via": [], "states": [], "filters": []}],
        "include": [], "aggregate": {"count_by": by_building}})


def not_on_record(onto, question: str | None) -> str | None:
    """What to say when the question is about records this deployment does not hold, else None."""
    held = {c.table for c in onto.concepts.values()}
    for words, table, said in NOT_ON_RECORD:
        if table not in held and words.search(question or ""):
            return said
    return None


def ensure_grouping(onto, plan, question: str) -> list[str]:
    """Turn a ranking or a breakdown into a count grouped by the concept it ranks.

    The planner read "List the vendors with the most work orders at Bishopsgate Tower" as a list of work
    orders with Building and Vendor constraints and no aggregate, so the answer was written from the first
    page of rows (1 Oct 2026). When the question ranks ("most", "top", "busiest") or breaks down ("per
    vendor", "by building", "for each asset") by a concept other than the focus, and the plan counts
    nothing, it counts by that concept's label - one SQL GROUP BY, exact. Returns notes for the answer."""
    if plan.get("aggregate") and plan["aggregate"].get("count_by"):
        return []
    if plan["focus"].get("match"):              # one named record is explained, not counted
        return []
    q = question or ""
    words = _concept_words(onto)
    focus = plan["focus"]["concept"]
    target = None
    for m in _GROUP_RE.finditer(q):
        phrase = m.group(1).strip().lower()
        for n in range(len(phrase.split()), 0, -1):        # the longest concept name the phrase starts with
            head = " ".join(phrase.split()[:n])
            if head in words and words[head] != focus:
                target = words[head]
                break
        if target:
            break
    rank = _RANK_RE.search(q)
    after = q[rank.end():].lower() if rank else ""
    counted = any(name == focus and re.search(r"\b" + re.escape(w) + r"\b", after) for w, name in words.items())
    if target is None and rank and counted:
        # "the vendors with the most work orders": the concept named before the ranking word,
        # ranked by how many of the focus records (named after it) each one has.
        before = q[: rank.start()].lower()
        best = -1
        for w, name in words.items():
            i = before.rfind(w)
            if name != focus and i > best and re.search(r"\b" + re.escape(w) + r"\b", before):
                best, target = i, name
    if target is None or target not in onto.concepts:
        return []
    c = onto.concepts[target]
    # "Per unit" is a rate - employees per unit, cost per unit of energy - not a breakdown by lettable
    # unit: grouped, every suite was listed with the same 46 employees beside it (4 Dec 2026).
    if c.table == "units" and _PER_UNIT_RE.search(question or ""):
        return []
    if target != focus and not any(cn["concept"] == target for cn in plan["constraints"]):
        plan["constraints"].append(normalise_node({"concept": target}))
    kept = {"sum": plan["aggregate"]["sum"]} if (plan.get("aggregate") or {}).get("sum") else {}
    plan["aggregate"] = {"count_by": [{"concept": target, "attribute": c.label}], **kept}
    plan["question_type"] = "count"
    return ["Counted " + focus + " records by " + target + " (" + c.label + "), largest first."]


def normalise_node(n, include=False):
    n = dict(n or {})
    out = {
        "concept": n.get("concept"),
        "match": n.get("match") or None,
        "states": list(n.get("states") or []),
        "filters": list(n.get("filters") or []),
        "via": list(n.get("via") or []),
    }
    if include:
        out["name"] = n.get("name") or out["concept"]
        out["sort"] = n.get("sort") or None
        try:
            out["limit"] = max(1, min(int(n.get("limit") or DEFAULT_INCLUDE_LIMIT), MAX_INCLUDE_LIMIT))
        except (TypeError, ValueError):
            out["limit"] = DEFAULT_INCLUDE_LIMIT
    return out


def normalise_plan(raw):
    return {
        "question_type": raw.get("question_type") if raw.get("question_type") in ("single", "list", "count") else "list",
        "focus": normalise_node(raw.get("focus")),
        "constraints": [normalise_node(c) for c in raw.get("constraints") or []],
        "include": [normalise_node(i, include=True) for i in raw.get("include") or []],
        "aggregate": raw.get("aggregate") or None,
    }


def validate_plan(onto, plan):
    errors = []
    focus_name = plan["focus"]["concept"]

    def check_node(n, where, path_from=None):
        c = onto.concepts.get(n["concept"])
        if not c:
            errors.append(where + ": unknown concept '" + str(n["concept"]) + "'. Valid: " + ", ".join(onto.concepts))
            return
        for s in n["states"]:
            if s not in c.states:
                errors.append(where + ": " + c.name + " has no state '" + s + "'. Valid: " + (", ".join(c.states) or "none - use filters"))
        for f in n["filters"]:
            if not isinstance(f, dict) or f.get("op") not in OPS:
                errors.append(where + ": bad filter " + json.dumps(f, default=str) + " (op must be one of " + ", ".join(sorted(OPS)) + ")")
                continue
            try:
                col = c.col(f.get("attribute"))
            except OntologyError as e:
                errors.append(where + ": " + str(e))
                continue
            # Checked here, not only when compiled, so the model is told and plans again (25 Nov 2026).
            problem = date_filter_problem(str(f.get("attribute")), (getattr(onto, "col_types", None) or {})
                                          .get((c.table, col), ""), f["op"], f.get("value"))
            if problem:
                errors.append(where + ": " + problem)
        if n.get("sort"):
            try:
                c.col(n["sort"].get("attribute"))
            except OntologyError as e:
                errors.append(where + " sort: " + str(e))
        if path_from and path_from in onto.concepts:
            try:
                onto.resolve_path(path_from, c.name, n["via"])
            except OntologyError as e:
                errors.append(where + ": " + str(e))

    check_node(plan["focus"], "focus")
    if plan["focus"]["via"]:
        errors.append("focus: 'via' is not used on the focus")
    for i, cn in enumerate(plan["constraints"]):
        check_node(cn, "constraints[" + str(i) + "]", focus_name)
    for i, inc in enumerate(plan["include"]):
        check_node(inc, "include[" + str(i) + "]", focus_name)
    agg = plan["aggregate"]
    if agg:
        allowed = {focus_name} | {c["concept"] for c in plan["constraints"]}
        for g in agg.get("count_by") or []:
            if g.get("concept") not in allowed:
                errors.append("aggregate: count_by concept " + str(g.get("concept"))
                              + " must be the focus or a constraint (add it as a constraint with match null)")
            elif g.get("concept") in onto.concepts:
                gc = onto.concepts[g["concept"]]
                try:
                    gcol = gc.col(g.get("attribute"))
                except OntologyError as e:
                    errors.append("aggregate: " + str(e))
                    continue
                if g.get("by") is not None:
                    if g["by"] not in DATE_BUCKETS:
                        errors.append("aggregate: count_by 'by' must be one of " + ", ".join(DATE_BUCKETS)
                                      + ", not " + repr(g["by"]))
                    elif (getattr(onto, "col_types", None) or {}).get((gc.table, gcol)) not in DATE_TYPES:
                        errors.append("aggregate: count_by " + gc.name + "." + str(g.get("attribute"))
                                      + " is not a date - only a date can be counted by " + str(g["by"]))
        # Only the focus record's own number is added up: each record once, whatever it joins to.
        for sm in agg.get("sum") or []:
            if sm.get("concept") != focus_name:
                errors.append("aggregate: sum concept " + str(sm.get("concept")) + " must be the focus ("
                              + str(focus_name) + "): only the focus record's own number can be added up")
            elif focus_name in onto.concepts:
                fc = onto.concepts[focus_name]
                try:
                    col = fc.col(sm.get("attribute"))
                except OntologyError as e:
                    errors.append("aggregate: " + str(e))
                    continue
                if (getattr(onto, "col_types", None) or {}).get((fc.table, col)) not in NUMERIC_TYPES:
                    errors.append("aggregate: sum attribute " + fc.name + "." + str(sm.get("attribute"))
                                  + " is not a number - only a numeric attribute can be added up")
    return errors


def includes_that_end_at_a_place(onto, plan) -> list[str]:
    """An include whose route runs on past its own records to a place (25 Nov 2026).

    "Which vendors are recorded as working at Aire Mill Court (B-304), based on its assets and
    work orders?" was planned with includes via [ASSET_VENDOR, ASSET_BUILDING] and
    [WORK_ORDER_ASSIGNED_VENDOR, WORK_ORDER_BUILDING]: routes from Vendor that end at Building, not
    at the Asset and WorkOrder they fetch. Refused on every attempt, the agent wrote its own SQL
    and the person was told "Not answered". The route says two things: the records to fetch and
    where they are. So the include keeps the route to its own records and lists only those at the
    place ("at"), and the place is a constraint - the plan's own, or one made from the name the
    include carried (an include's match is otherwise unused). A constraint with no route matches
    through any link (_any_route). With no name and no constraint for the place, nothing says
    which one: the include is left to be refused as before, not answered for every record.
    Returns a note per include changed."""
    focus = plan["focus"]["concept"]
    notes: list[str] = []
    for inc in plan["include"]:
        via = inc.get("via") or []
        if len(via) < 2 or focus not in onto.concepts or inc.get("concept") not in onto.concepts:
            continue
        try:
            ends = [onto.expand(focus, via[:k])[2] for k in range(1, len(via) + 1)]
        except OntologyError:
            continue
        place_name = ends[-1]
        if place_name == inc["concept"] or inc["concept"] not in ends:
            continue
        k = ends.index(inc["concept"]) + 1
        place = next((c for c in plan["constraints"] if c["concept"] == place_name), None)
        if place is None and inc.get("match"):
            place = normalise_node({"concept": place_name, "match": inc["match"]})
            plan["constraints"].append(place)
        if place is None:
            continue
        inc["via"], inc["match"], inc["at"] = via[:k], None, {"concept": place_name, "via": via[k:]}
        notes.append(inc["name"] + ": only the " + inc["concept"] + " records at the " + place_name
                     + " asked about.")
    return notes


async def _call_llm(messages) -> str:
    from langchain_core.messages import AIMessage, HumanMessage, SystemMessage
    from ..llm_factory import create_chat_model
    model = create_chat_model()
    lc = [SystemMessage(content=m["content"]) if m["role"] == "system"
          else AIMessage(content=m["content"]) if m["role"] == "assistant"
          else HumanMessage(content=m["content"]) for m in messages]
    res = await model.ainvoke(lc)
    content = res.content
    if isinstance(content, list):
        content = "".join(str(x.get("text", "")) if isinstance(x, dict) else str(x) for x in content)
    return str(content or "")


async def plan_question(onto, question, llm=_call_llm):
    codes = sorted({m for m in IDENTIFIER_RE.findall(question) if is_identifier(m)})
    messages = [
        {"role": "system", "content": "You convert facility-management questions into JSON query plans over an "
                                      "ontology. Output JSON only."},
        {"role": "user", "content": onto.describe_for_llm(question) + "\n\nPLAN FORMAT\n" + PLAN_SCHEMA + "\n\n" + PLAN_GUIDE
                                    + "\n\nCodes found in the question: " + (", ".join(codes) or "none")
                                    + "\n\nQuestion: " + question + "\nJSON plan:"},
    ]
    last = None
    attempts = []
    for attempt in range(1, MAX_PLAN_ATTEMPTS + 1):
        raw_text = strip_code_fences(await llm(messages))
        repaired: list[str] = []
        try:
            plan = normalise_plan(json.loads(raw_text))
            repaired = includes_that_end_at_a_place(onto, plan)
            errors = validate_plan(onto, plan)
        except (json.JSONDecodeError, AttributeError, TypeError) as e:
            plan, errors = None, ["Not valid JSON in the required format: " + str(e)]
        attempts.append({"attempt": attempt, "errors": errors, **({"repaired": repaired} if repaired else {})})
        if not errors:
            return plan, attempts
        last = errors
        messages += [{"role": "assistant", "content": raw_text},
                     {"role": "user", "content": "The plan has errors:\n- " + "\n- ".join(errors)
                                                 + "\nReturn the corrected JSON plan only."}]
    raise OntologyError("Could not build a valid plan: " + "; ".join(last or []))


# ---------------------------------------------------------------------------
# Scoped execution
# ---------------------------------------------------------------------------
def scope_settings(principal) -> list[tuple[str, str]]:
    """The settings plenum_scoped's views read - the same values svc-udr sets (scope.py)."""
    if principal is None:
        raise NotAllowed("no signed-in caller for this read")
    if principal.role == "superadmin":
        # Acting for a company (the frontend's viewAsCompany, carried in caller_organization_id)
        # reads that company and nothing else. Found 4 Oct 2026: acting as Plenum Technologies,
        # "what's outstanding?" listed Northbridge's B-101 work orders.
        from ..http_client import caller_organization_id

        acting = (caller_organization_id.get() or "").strip()
        if acting:
            # The scope bar narrows a superadmin's view of that company too (15 Dec 2026): the
            # caller was resolved for it (principal.for_company_in_view).
            held = principal.building_ids
            if held is not None and not held:
                raise NotAllowed("none of this company's buildings is in the scope chosen on the scope bar - "
                                 "choose All to read every building")
            return [("app.udr_unrestricted", "0"), ("app.udr_org", acting),
                    ("app.udr_buildings", "" if held is None else ",".join(str(b) for b in held))]
        return [("app.udr_unrestricted", "1"), ("app.udr_org", ""), ("app.udr_buildings", "")]
    if principal.building_ids is not None and not principal.building_ids:
        # Allocated to buildings, none of them in the country chosen on the scope bar: that is the
        # filter, not a missing allocation (15 Dec 2026 review).
        if getattr(principal, "read_scoped", False) and getattr(principal, "allocation", None) != ():
            raise NotAllowed("none of your buildings is in the country chosen on the scope bar - "
                             "choose All countries to read every building")
        raise NotAllowed("you are not allocated to any building")
    return [("app.udr_unrestricted", "0"),
            ("app.udr_org", str(principal.organization_id) if principal.organization_id else ""),
            ("app.udr_buildings", "" if principal.building_ids is None
             else ",".join(str(b) for b in principal.building_ids))]


class ScopedReader:
    """One read-only transaction against plenum_scoped with the caller's scope set in it."""

    def __init__(self, principal):
        self.settings = scope_settings(principal)
        self.queries: list[str] = []
        self._cm = None
        self.s = None

    async def __aenter__(self):
        self._cm = _session_factory()()
        self.s = await self._cm.__aenter__()
        await self.s.begin()
        await self.s.execute(text("SET TRANSACTION READ ONLY"))
        await self.s.execute(text("SET LOCAL statement_timeout = " + str(int(STATEMENT_TIMEOUT_MS))))
        for name, value in self.settings:
            # Transaction-local, and every one set every time: a pooled connection must never
            # carry the previous caller's company into this read.
            await self.s.execute(text("SELECT set_config(:n, :v, true)"), {"n": name, "v": value})
        await self.s.execute(text("SET LOCAL search_path TO " + SCOPED_SCHEMA + ", public"))
        return self

    async def __aexit__(self, *exc):
        try:
            await self.s.rollback()
        finally:
            await self._cm.__aexit__(*exc)

    async def fetch(self, sql: str, p: Params | dict | None, label: str = "") -> list[dict]:
        params = p.d if isinstance(p, Params) else (p or {})
        self.queries.append((label + ": " if label else "") + sql)
        # The statement and its rows go to the turn's trace too (agents/trace.py on_sql).
        import time as _time

        from . import trace as _trace

        t0 = _time.perf_counter()
        try:
            res = await self.s.execute(text(sql), params)
        except Exception as exc:
            _trace.on_sql(sql, params, None, (_time.perf_counter() - t0) * 1000, label=label, error=str(exc).splitlines()[0][:300])
            raise
        rows = [dict(r) for r in res.mappings().all()]
        _trace.on_sql(sql, params, rows, (_time.perf_counter() - t0) * 1000, label=label)
        return rows

    async def try_fetch(self, sql, p, label=""):
        try:
            async with self.s.begin_nested():
                return await self.fetch(sql, p, label)
        except Exception as e:  # noqa: BLE001 - one failed lookup must not end the read
            log.warning("ontology.lookup_failed", label=label, error=str(e).splitlines()[0][:200])
            return []


#: Dates that name the same moment under another column. On hoistra_test work_orders.raised_at and
#: closed_at are empty on every row while reported_at and completed_at carry the dates, so "raised
#: last month" counted nothing (1 Oct 2026). created_at is last: it is often the import time.
DATE_STANDINS = {
    "raised_at": ["reported_at", "requested_at", "logged_at", "created_at"],
    "reported_at": ["raised_at", "requested_at", "created_at"],
    "closed_at": ["completed_at", "resolved_at", "finished_at"],
    "completed_at": ["closed_at", "resolved_at", "finished_at"],
    "completed_date": ["completed_at", "closed_at"],
}
_FILLED: dict[tuple[str, str, str], bool] = {}


async def _filled(r: ScopedReader, onto, table: str, col: str) -> bool:
    # Per scope: a column empty for one company can be filled for another.
    key = (table, col, repr(getattr(r, "settings", None)))
    if key not in _FILLED:
        rows = await r.try_fetch("SELECT EXISTS (SELECT 1 FROM " + qi(onto.schema) + "." + qi(table) + " WHERE "
                                 + qi(col) + " IS NOT NULL) AS f", None, "filled " + table + "." + col)
        _FILLED[key] = bool(rows and rows[0].get("f"))
    return _FILLED[key]


def finished_states_note(onto, plan) -> list[str]:
    """When records are counted by status, say which statuses mean finished - the focus's "open"
    state lists them - so "how many are closed" counts Completed too, not the word Closed alone."""
    agg = plan.get("aggregate") or {}
    c = onto.concepts.get(plan["focus"]["concept"])
    if not c or not any(g.get("concept") == c.name and str(g.get("attribute")) in ("status", c.attributes.get("status", ""))
                        for g in agg.get("count_by") or []):
        return []
    done = (c.states.get("open") or {}).get("not_in")
    if not done:
        return []
    return ["Finished (closed) " + c.name + " statuses here are: " + ", ".join(done)
            + ". 'Closed' in a question means any of them."]


async def fill_date_filters(r: ScopedReader, onto, plan) -> list[str]:
    """Point a date filter at a column that holds dates: an empty one swaps for its stand-in."""
    notes = []
    nodes = [plan["focus"], *plan["constraints"], *plan["include"]]

    def walk(conds):
        for f in conds or []:
            if isinstance(f, dict) and ("all" in f or "any" in f):
                yield from walk(f.get("all") or f.get("any"))
            elif isinstance(f, dict) and f.get("attribute"):
                yield f
    for node in nodes:
        c = onto.concepts.get(node.get("concept"))
        if c is None:
            continue
        for f in walk(node.get("filters")):
            try:
                col = c.col(f["attribute"])
            except OntologyError:
                continue
            if col not in DATE_STANDINS or await _filled(r, onto, c.table, col):
                continue
            for alt in DATE_STANDINS[col]:
                attr = next((a for a, v in c.attributes.items() if v == alt), None)
                if attr and await _filled(r, onto, c.table, alt):
                    notes.append(c.name + "." + col + " is empty in these records; dated by " + alt + " instead.")
                    f["attribute"] = attr
                    break
    return notes


# ── resolving names and codes to keys ──────────────────────────────────────────────────────
# Measured 5 Oct 2026: one answer ran 116 resolve queries - every code in the question (13 of them,
# the planner's digest pasted UUIDs and asset codes in) looked up in each of 12 tables one query at a
# time, and a UUID never matched because the exact lookup read only the code columns. Now a UUID is
# matched on the key, the sweep across concepts is ONE union query, every lookup is remembered for
# the life of the read, and a question's codes are looked up together.

UUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", re.I)
#: Codes taken from one question: past this many the rest are prose, not things to resolve.
MAX_CODES = 30


def _exact_cols(concept, texts) -> list[str]:
    cols = list(concept.identifiers)
    if any(UUID_RE.match(str(t or "").strip()) for t in texts) and concept.key not in cols:
        cols.append(concept.key)
    return cols


def _memo(r) -> dict:
    m = getattr(r, "_resolve_memo", None)
    if m is None:
        m = {}
        try:
            setattr(r, "_resolve_memo", m)
        except Exception:  # noqa: BLE001 - a reader that takes no attributes just does not remember
            pass
    return m


# ── the resolution ladder (29 Oct 2026) ──────────────────────────────────────────────────────
# "HOW MANY FLOORS IN JASMEET BUILDING" found nothing: the planner's match was "JASMEET BUILDING",
# the building is "JASMEET", and both comparisons took the whole phrase in order. A name is now
# tried rung by rung, stopping at the first rung that finds a record, so a looser rung never runs
# while a stricter one has an answer (agents/name_match.py holds the pure pieces):
#   exact    a code or key, case-insensitive (lower(col) = lower(text))
#   compact  letters and digits only: B090765 = B-090765, "RT5 Crossrail" = "RT5, Crossrail"
#   search   the phrase as typed, then without the kind words and fillers ("JASMEET BUILDING" ->
#            "jasmeet"), anywhere in a searched column
#   words    every remaining word, in any order, each at the start of a word ("tower hussain")
#   fuzzy    one wrong, missing or swapped letter in a word — never in a code or number, and only
#            when one record is clearly closest
# A phrase of kind words alone ("the building") names nothing and finds nothing.
LADDER = ("exact", "compact", "search", "words", "fuzzy")
#: Candidates read for the close-spelling rung, per concept.
FUZZY_CANDIDATES = 500
#: Kind words beyond the concepts' own names and synonyms.
_GENERIC_KIND_WORDS = frozenset({"building", "buildings", "site", "sites", "property", "properties", "premises"})


#: A column named as a code: building_code, vendor_code, wo_code, contract_ref, serial_number, barcode…
_CODE_COL_RE = re.compile(r"(?:^|_)(code|ref|reference|number|no|num|barcode|tag|sku|mpan|mprn)$")
#: Prefixes that make a code column a code of the row itself, whatever the table is called.
_GENERIC_CODE_PREFIXES = frozenset({"serial", "inventory", "asset_tag", "barcode", "meter", "unique"})


def add_named_code_columns(onto) -> list[str]:
    """Code columns recognised by NAME as well as by value shape (29 Oct 2026).

    The build treats a column as a code when its values carry a hyphen or underscore, so a code
    column of "ACME01" or "BLD001" was neither compared exactly nor searched, and "vendor ACME01"
    could not resolve. A text column named as a code OF THIS ROW (vendors.vendor_code, assets.
    serial_number, work_orders.wo_code) is added to the concept's identifiers and searched columns.
    Another record's code (assets.vendor_code) is not: it would answer a vendor's code with assets.
    Applied at load, after bind, so only columns the scoped views have are used and no rebuild runs."""
    col_types = getattr(onto, "col_types", {}) or {}
    added = []
    for c in onto.concepts.values():
        tbl = str(c.table).lower()
        parts = [w for w in tbl.split("_") if w]
        # The row's own noun is the table's LAST word: asset_criticality.asset_code is the code of
        # an asset, not of the criticality row; energy_meters.meter_ref is the meter's own.
        own = {tbl, singular(tbl), parts[-1] if parts else tbl, singular(parts[-1]) if parts else tbl,
               "".join(w[0] for w in parts)}
        for col in dict.fromkeys((c.attributes or {}).values()):
            col_l = str(col).lower()
            m = _CODE_COL_RE.search(col_l)
            if not m or col_types.get((c.table, col)) not in TEXT_TYPES:
                continue
            prefix = col_l[: m.start()].rstrip("_")
            if prefix and prefix not in own and prefix not in _GENERIC_CODE_PREFIXES:
                continue
            if col not in c.identifiers:
                c.identifiers.append(col)
                added.append(c.name + "." + col)
            if col not in c.search:
                c.search.append(col)
    if added:
        log.info("ontology.code_columns_by_name", added=added)
    return added


def names_from_filters(onto, plan) -> list[str]:
    """A name the planner put in a filter instead of a match goes to the match (29 Oct 2026).

    `{"attribute": "name", "op": "eq", "value": "JASMEET BUILDING"}` was compiled to
    lower(name) = 'jasmeet building' and found nothing; as the node's match it goes through the whole
    resolution ladder. Only for a node with no match, and only one name filter per node."""
    notes = []
    for node in [plan.get("focus") or {}] + list(plan.get("constraints") or []):
        c = onto.concepts.get(node.get("concept"))
        if c is None or node.get("match"):
            continue
        name_cols = {c.label, *c.search, *c.identifiers}
        for f in list(node.get("filters") or []):
            if not isinstance(f, dict) or f.get("op") not in ("eq", "contains") or not isinstance(f.get("value"), str):
                continue
            try:
                col = c.col(f.get("attribute"))
            except OntologyError:
                continue
            if col in name_cols and f["value"].strip():
                node["match"] = f["value"].strip()
                node["filters"] = [x for x in node["filters"] if x is not f]
                notes.append("The " + c.name + " named '" + node["match"] + "' is looked up by name, not compared letter for letter.")
                break
    return notes


#: "in JASMEET", "at hussain tower", "for Bishopsgate" — a question naming its own place. Not
#: "in it", "of them", "in September", "in the building": those refer back, or name a period.
_OWN_PLACE_RE = re.compile(
    r"\b(?:at|in|for|of|on|about)\s+(?!(?:the|this|that|these|those|it|its|them|they|each|every|all|any|my|our|"
    r"their|last|next|past|today|yesterday|tomorrow|week|month|year|quarter|total|"
    r"january|february|march|april|may|june|july|august|september|october|november|december|"
    r"jan|feb|mar|apr|jun|jul|aug|sep|sept|oct|nov|dec|q[1-4]|\d{4})\b)[a-z0-9]", re.I)
_A_CODE_RE = re.compile(r"\b[A-Za-z]{1,6}-?\d{2,}\b")


def question_needs_scope_hint(question: str) -> bool:
    """Whether a follow-up names no place of its own, so the thread's building may be carried in."""
    q = question or ""
    return not (_A_CODE_RE.search(q) or _OWN_PLACE_RE.search(q))


def _kind_words(onto) -> set[str]:
    """Single words that name a KIND of record ("building", "vendors", "engineer") — never part of
    a record's own name when it is used to find one."""
    words = {w for w in _concept_words(onto) if " " not in w}
    return words | set(_GENERIC_KIND_WORDS)


def _match_cols(concept, mode, texts) -> list[str]:
    """Exact and compact compare codes AND names (an exact "Building 7" must beat "Building 70");
    the looser rungs search the searched columns."""
    if mode in ("exact", "compact"):
        return list(dict.fromkeys([*_exact_cols(concept, texts), concept.label, *concept.search]))
    return list(concept.search)


def _core(text_, kind) -> str:
    return " ".join(name_match.meaningful(text_, kind))


def _search_pattern(variant: str) -> str:
    """The phrase from the start of a word; to the end of a word when it ends in a code or number,
    so "B-1" is not B-101 and "Building 7" is not "Building 70"."""
    pat = loose_pattern(variant)
    if not pat:
        return ""
    ws = name_match.words(variant)
    return "\\m" + pat + ("\\M" if ws and name_match.exact_token(ws[-1]) else "")


def _row_text(cols) -> str:
    return "concat_ws(' ', " + ", ".join(qi(c) + "::text" for c in cols) + ")"


def _word_pattern(w: str) -> str:
    """A word at the start of a word; a code, a number or a one-/two-letter word whole."""
    return "\\m" + w + ("\\M" if (len(w) <= 2 or any(ch.isdigit() for ch in w)) else "")


def _rung_attempts(mode, text_, kind) -> list:
    """What each attempt of a rung compares, in order; [] when the rung has nothing to try."""
    core = _core(text_, kind)
    if mode in ("search", "words", "fuzzy") and not core:
        return []            # kind words alone ("the building") name only a record named exactly that
    if mode == "exact":
        # The text as typed, then its core: "JASMEET BUILDING" is exactly "JASMEET", which must be
        # preferred to "Jasmeet Heights" before any looser rung reads both.
        return [t for t in dict.fromkeys([text_, core]) if t]
    if mode == "compact":
        return [k for k in dict.fromkeys([name_match.compact(text_), name_match.compact(core)]) if k]
    if mode == "search":
        pats = [_search_pattern(v) for v in name_match.phrase_variants(text_, kind)]
        return [pat for pat in dict.fromkeys(pats) if pat]     # "grade-4" and "grade 4" are one pattern
    if mode == "words":
        ws = name_match.meaningful(text_, kind)
        return [ws] if len(ws) >= 2 else []   # one word was already searched for, anywhere, by search
    if mode == "fuzzy":
        frags = name_match.fragments(" ".join(name_match.meaningful(text_, kind)))
        return ["(" + "|".join(frags) + ")"] if frags else []
    return []


def _rung_cond(cols, mode, attempt, p) -> str | None:
    """The WHERE of one attempt over ``cols``; its parameters are added to ``p`` and nothing else."""
    if not cols:
        return None
    if mode == "exact":
        v = p.add(attempt)
        return " OR ".join("lower(" + qi(c) + "::text) = lower(" + v + ")" for c in cols)
    if mode == "compact":
        v = p.add(attempt)
        return " OR ".join("regexp_replace(lower(" + qi(c) + "::text), '[^a-z0-9]+', '', 'g') = " + v for c in cols)
    if mode == "search":
        v = p.add(attempt)
        return " OR ".join(qi(c) + "::text ~* " + v for c in cols)
    if mode == "words":
        row = _row_text(cols)
        return " AND ".join(row + " ~* " + p.add(_word_pattern(w)) for w in attempt)
    if mode == "fuzzy":
        return _row_text(cols) + " ~* " + p.add(attempt)
    return None


def _texts_col(cols) -> str:
    """The searched texts of a row as ONE text[] column, so a union over tables that search
    different numbers of columns still lines up."""
    return "ARRAY[" + ", ".join(qi(c) + "::text" for c in cols) + "]::text[] AS ts"


def _closest(text_, kind, rows) -> list[dict]:
    """The rows (fuzzy-rung candidates, with their searched texts in ``ts``) clearly closest to
    the meaningful words of ``text_``."""
    query = " ".join(name_match.meaningful(text_, kind))
    best: dict[str, tuple] = {}
    for x in rows:
        texts = [x.get("l"), *(x.get("ts") or [])]
        score = max((name_match.similarity(query, t) for t in texts if t), default=0.0)
        k = str(x.get("c", "")) + "|" + str(x["k"])
        if score >= name_match.FUZZY_MIN and (k not in best or score > best[k][0]):
            best[k] = (score, x)
    if not best:
        return []
    top = max(sc for sc, _ in best.values())
    return [x for sc, x in sorted(best.values(), key=lambda v: -v[0]) if sc >= top - name_match.FUZZY_TIE]


async def _lookup(r: ScopedReader, onto, concept, text_, mode, kind=None):
    kind = _kind_words(onto) if kind is None else kind
    cols = _match_cols(concept, mode, [text_])
    memo = _memo(r)
    mk = ("one", concept.name, mode, str(text_).lower())
    if mk in memo:
        return memo[mk]
    rows: list[dict] = []
    for i, attempt in enumerate(_rung_attempts(mode, text_, kind) if cols else []):
        p = Params()
        cond = _rung_cond(cols, mode, attempt, p)
        extra = ", " + _texts_col(cols) if mode == "fuzzy" else ""
        limit = FUZZY_CANDIDATES if mode == "fuzzy" else MAX_MATCH_KEYS
        sql = ("SELECT " + qi(concept.key) + "::text AS k, " + qi(concept.label) + "::text AS l" + extra + " FROM "
               + qi(onto.schema) + "." + qi(concept.table) + " WHERE " + cond + " LIMIT " + str(limit))
        label = "resolve " + concept.name + " (" + mode + ("" if i == 0 else " " + str(i + 1)) + ")"
        rows = await r.try_fetch(sql, p, label)
        if mode == "fuzzy":
            rows = [{"k": x["k"], "l": x["l"]} for x in _closest(text_, kind, rows)][:MAX_MATCH_KEYS]
        if rows:
            break
    memo[mk] = rows
    return rows


async def _lookup_union(r: ScopedReader, onto, concepts, texts, mode, kind=None) -> list[dict]:
    """One query across many concepts: rows {c (concept name), o (its order), v (the text it
    matched), k, l}. Exact mode takes many texts at once (= ANY); every other rung one text."""
    texts = [str(t) for t in texts if str(t or "").strip()]
    if not texts or not concepts:
        return []
    kind = _kind_words(onto) if kind is None else kind
    memo = _memo(r)
    mk = ("union", mode, tuple(c.name for c in concepts), tuple(sorted(t.lower() for t in texts)))
    if mk in memo:
        return memo[mk]
    if mode == "exact":
        p = Params()
        arr = p.add([t.lower() for t in texts], "text[]")
        parts = []
        for o, c in enumerate(concepts):
            cols = _match_cols(c, "exact", texts)
            if not cols:
                continue
            # CAST, not ::text - SQLAlchemy does not read ":p1::text" as a bind parameter.
            name = p.add(c.name, "text")
            for col in cols:
                cond, v = "lower(" + qi(col) + "::text) = ANY(" + arr + ")", "lower(" + qi(col) + "::text)"
                parts.append("(SELECT " + name + " AS c, " + str(o) + " AS o, " + v + " AS v, " + qi(c.key) + "::text AS k, "
                             + qi(c.label) + "::text AS l FROM " + qi(onto.schema) + "." + qi(c.table) + " WHERE " + cond
                             + " LIMIT " + str(MAX_MATCH_KEYS) + ")")
        rows = await r.try_fetch(" UNION ALL ".join(parts), p, "resolve " + str(len(texts)) + " across "
                                 + str(len(concepts)) + " concepts (exact)") if parts else []
        memo[mk] = rows
        return rows
    text_ = texts[0]
    rows: list[dict] = []
    # The attempts depend only on the text, not the concept: the same patterns for every table.
    for i, attempt in enumerate(_rung_attempts(mode, text_, kind)):
        p = Params()
        parts = []
        for o, c in enumerate(concepts):
            cols = _match_cols(c, mode, texts)
            cond = _rung_cond(cols, mode, attempt, p)
            if not cond:
                continue
            # CAST, not ::text - SQLAlchemy does not read ":p1::text" as a bind parameter.
            name = p.add(c.name, "text")
            extra = ", " + _texts_col(cols) if mode == "fuzzy" else ""
            limit = FUZZY_CANDIDATES if mode == "fuzzy" else MAX_MATCH_KEYS
            parts.append("(SELECT " + name + " AS c, " + str(o) + " AS o, " + p.add(text_, "text") + " AS v, "
                         + qi(c.key) + "::text AS k, " + qi(c.label) + "::text AS l" + extra + " FROM "
                         + qi(onto.schema) + "." + qi(c.table) + " WHERE " + cond + " LIMIT " + str(limit) + ")")
        if not parts:
            continue
        label = ("resolve " + str(len(texts)) + " across " + str(len(concepts)) + " concepts (" + mode
                 + ("" if i == 0 else " " + str(i + 1)) + ")")
        rows = await r.try_fetch(" UNION ALL ".join(parts), p, label)
        if mode == "fuzzy" and rows:
            rows = [{k: v for k, v in x.items() if k != "ts"} for x in _closest(text_, kind, rows)]
        if rows:
            break
    memo[mk] = rows
    return rows


def _rung_note(text_, mode, labels) -> str | None:
    """What the answer should know about how a name was matched; nothing for a plain match."""
    notes = []
    if mode == "fuzzy":
        notes.append("'" + text_ + "' is not on the register as written; the closest name is "
                     + ", ".join("'" + str(l) + "'" for l in labels[:5]) + ".")
    if len(labels) >= MAX_MATCH_KEYS:
        notes.append("'" + text_ + "' matches at least " + str(MAX_MATCH_KEYS) + " records; the first "
                     + str(MAX_MATCH_KEYS) + " were used - say so, and ask for a more exact name or a code.")
    return " ".join(notes) or None


async def resolve_match(r, onto, concept_name, text_):
    concept = onto.concepts[concept_name]
    kind = _kind_words(onto)
    for mode in LADDER:
        rows = await _lookup(r, onto, concept, text_, mode, kind)
        if rows:
            labels = [x["l"] for x in rows]
            note = _rung_note(text_, mode, labels)
            if mode not in ("exact", "compact"):
                # A loose match on the planned kind is kept - the planner read the question - but an
                # EXACT namesake of another kind is named, so the answer can say which was meant
                # (technician "Jasmeet Kaur" matched; building "JASMEET" is exactly that name).
                others = [c for c in onto.concepts.values() if c.name != concept_name]
                twins = {}
                for x in await _lookup_union(r, onto, others, [_core(text_, kind) or text_], "exact", kind):
                    twins.setdefault(x["c"], [])
                    if x["l"] not in twins[x["c"]]:
                        twins[x["c"]].append(x["l"])
                if twins:
                    note = ((note + " ") if note else "") + (
                        "'" + text_ + "' matched " + concept_name + " " + ", ".join("'" + str(l) + "'" for l in labels[:5])
                        + " by part of its name; it is EXACTLY the name of "
                        + "; ".join(n + " " + ", ".join("'" + str(l) + "'" for l in ls[:3]) for n, ls in twins.items())
                        + " - say which was read, and offer the other.")
            return concept_name, [x["k"] for x in rows], labels, note
    candidates = []
    others = [c for c in onto.concepts.values() if c.name != concept_name]
    target = name_match.clean(text_)
    core = _core(text_, kind)
    for rung, mode in enumerate(LADDER):
        hits: dict[str, list[dict]] = {}
        texts = [t for t in dict.fromkeys([text_, core]) if t] if mode == "exact" else [text_]
        for row in await _lookup_union(r, onto, others, texts, mode, kind):
            hits.setdefault(row["c"], []).append(row)
        for name, rows in hits.items():
            exact_label = any(name_match.clean(x["l"] or "") in (target, " ".join(name_match.meaningful(text_, kind)))
                              for x in rows)
            candidates.append((rung, 0 if exact_label else 1, len(rows), name, rows, mode))
        if candidates:
            break
    if not candidates:
        return concept_name, [], [], "'" + text_ + "' not found in " + concept_name + " or any other concept"
    candidates.sort(key=lambda x: x[:4])
    _, _, _, name, rows, mode = candidates[0]
    labels = [x["l"] for x in rows]
    note = "'" + text_ + "' was not a " + concept_name + "; matched " + name + " instead"
    extra = _rung_note(text_, mode, labels)
    return name, [x["k"] for x in rows], labels, note + ("; " + extra if extra else "")


async def add_missing_codes(r, onto, plan, question):
    mentioned = " ".join(str(n.get("match") or "") for n in [plan["focus"]] + plan["constraints"]).lower()
    codes = [m for m in sorted({m for m in IDENTIFIER_RE.findall(question) if is_identifier(m)}) if m.lower() not in mentioned][:MAX_CODES]
    if not codes:
        return plan
    concepts = list(onto.concepts.values())
    # Every code, every concept, one query; each code goes to the first concept (in ontology order)
    # that holds it - the order the one-at-a-time loop used.
    first: dict[str, str] = {}
    for row in sorted(await _lookup_union(r, onto, concepts, codes, "exact"), key=lambda x: x["o"]):
        first.setdefault(str(row["v"]).lower(), row["c"])
    for code in codes:
        name = first.get(code.lower())
        if not name:
            continue
        if name == plan["focus"]["concept"] and not plan["focus"]["match"]:
            plan["focus"]["match"] = code
        else:
            node = normalise_node({"concept": name, "match": code})
            try:
                onto.resolve_path(plan["focus"]["concept"], name, [])
                plan["constraints"].append(node)
            except OntologyError:
                continue
    return plan


def _names_concept(onto, question: str | None, concept_name: str) -> bool:
    """Whether the question uses a word for this concept ("technician", "work orders")."""
    q = " " + re.sub(r"[^a-z0-9]+", " ", (question or "").lower()) + " "
    return any(" " + w + " " in q for w, name in _concept_words(onto).items() if name == concept_name)


def _reachable(onto, concept: str, include: dict) -> bool:
    try:
        onto.resolve_path(concept, include.get("concept"), include.get("via") or [])
        return True
    except OntologyError:
        return False


async def stated_count_notes(r, onto, plan) -> list[str]:
    """For a count of records that a constraint also states as a figure of its own, that figure.

    "How many floors in JASMEET" counts Floor records at the building; a building added by hand
    has none, and its count is the building's own `floors` (89) — the Buildings page's "surveyed"
    figure — so the answer was "no floor records" (29 Oct 2026). The figure is read here, in the
    same scope, and goes to the answer beside the count. A figure is an attribute of the
    constraint named after the focus's table (Building.floors for Floor)."""
    agg = plan.get("aggregate") or {}
    focus = plan.get("focus") or {}
    if plan.get("question_type") != "count" or agg.get("count_by") or focus.get("match") \
            or focus.get("states") or focus.get("filters"):
        return []
    fc = onto.concepts.get(focus.get("concept"))
    if fc is None:
        return []
    notes: list[str] = []
    for node in plan.get("constraints") or []:
        c, keys = onto.concepts.get(node.get("concept")), node.get("keys") or []
        if c is None or not keys:
            continue
        try:
            col = c.col(fc.table)
        except OntologyError:
            continue
        p = Params()
        sql = ("SELECT " + qi(c.label) + "::text AS l, " + qi(col) + "::text AS v FROM " + qi(onto.schema) + "."
               + qi(c.table) + " WHERE " + qi(c.key) + "::text = ANY(" + p.add([str(k) for k in keys], "text[]")
               + ") LIMIT " + str(MAX_MATCH_KEYS))
        for row in await r.try_fetch(sql, p, "stated " + fc.table + " on " + c.name):
            if str(row.get("v") or "").strip():
                notes.append(str(row.get("l") or c.name) + ": the " + c.name + " record itself states "
                             + fc.table + " = " + str(row["v"]) + " (a figure on the record; the "
                             + fc.name + " records counted here are entered one by one, and may be none).")
    return notes


async def resolve_plan(r, onto, plan, question: str | None = None):
    notes, unresolved = [], []
    for where, node in [("focus", plan["focus"])] + [("constraint", c) for c in list(plan["constraints"])]:
        node["keys"], node["labels"] = None, []
        if not node["match"]:
            continue
        concept, keys, labels, note = await resolve_match(r, onto, node["concept"], node["match"])
        if note:
            notes.append(note)
        if not keys:
            unresolved.append(node["match"])
            continue
        if concept != node["concept"]:
            if (where == "focus" and question is not None and not node["states"] and not node["filters"]
                    and not _names_concept(onto, question, node["concept"])):
                # The name WAS the subject: "Show all recorded details for Jasmeet" was planned about a
                # Technician called Jasmeet, and Jasmeet is a building (29 Oct 2026). Kept as the
                # focus, it answered "technicians at Jasmeet: none". A question that names its own
                # records ("work orders at Bishopsgate") keeps them, below.
                notes.append("'" + node["match"] + "' is a " + concept + ", not a " + node["concept"]
                             + "; answered about that " + concept + ".")
                plan["include"] = [i for i in plan["include"] if _reachable(onto, concept, i)]
                node["concept"], node["via"] = concept, []
                node["keys"], node["labels"] = keys, labels
                continue
            if where == "focus":
                notes.append("focus kept as " + node["concept"] + "; '" + node["match"] + "' used as a constraint on " + concept)
                plan["constraints"].append(dict(normalise_node({"concept": concept, "match": node["match"]}),
                                                keys=keys, labels=labels))
                node["match"] = None
                continue
            node["concept"] = concept
            node["states"] = [s for s in node["states"] if s in onto.concepts[concept].states]
            node["filters"] = []
            node["via"] = []
        node["keys"], node["labels"] = keys, labels
    return plan, notes, unresolved


def exists_path(onto, start_alias, start_concept, hops, p, prefix, node_conds=None):
    froms, where = [], []
    prev_alias = start_alias
    nodes = [(start_alias, onto.concepts[start_concept])]
    for i, (rel, fwd) in enumerate(hops):
        nxt = onto.concepts[rel.to if fwd else rel.from_]
        alias = prefix + str(i)
        fa, ta = (prev_alias, alias) if fwd else (alias, prev_alias)
        conds = _join_conds(onto, rel, fa, ta)
        tbl = qi(onto.schema) + "." + qi(nxt.table) + " AS " + qi(alias)
        if i == 0:
            froms.append(tbl)
            where.extend(conds)
        else:
            froms.append(" JOIN " + tbl + " ON " + " AND ".join(conds))
        nodes.append((alias, nxt))
        prev_alias = alias
    if node_conds:
        for idx, (a, c) in enumerate(nodes):
            where.extend(node_conds(idx, a, c, p) or [])
    if not froms:
        return "(" + " AND ".join(where or ["TRUE"]) + ")"
    return "EXISTS (SELECT 1 FROM " + "".join(froms) + " WHERE " + " AND ".join(where or ["TRUE"]) + ")"


def choose_include_rules(onto, plan):
    focus = plan["focus"]["concept"]
    for inc in plan["include"]:
        if not inc["via"]:
            rule = next((n for n, d in onto.derived.items() if not d.states and len(d.alternatives) > 1
                         and {d.from_, d.to} == {focus, inc["concept"]}), None)
            if rule:
                inc["via"] = [rule]


def scope_through_rules(onto, plan):
    focus = plan["focus"]["concept"]
    out = {}
    for ci, c in enumerate(plan["constraints"]):
        if not onto.concepts[c["concept"]].hub or not c.get("keys"):
            continue
        for inc in plan["include"]:
            if not (len(inc["via"]) == 1 and inc["via"][0] in onto.derived
                    and len(onto.derived[inc["via"][0]].alternatives) > 1):
                continue
            try:
                p_tc, _ = onto.auto_path(inc["concept"], c["concept"])
            except OntologyError:
                continue
            variants = onto.derived_variants(focus, inc["via"][0])
            out.setdefault(ci, []).append((inc, variants, p_tc))
            inc.setdefault("_scope", []).append((c, p_tc))
    return out


def _any_route(onto, plan, focus_name, c):
    """The equally short routes from the focus to a constraint, when a record should match
    through any of them; else None and the constraint is joined along auto_path's one route.

    Only for a constraint with no route given, reached by two or more routes of two hops or more
    - a vendor at a building through its work orders, assets, certificates, contracts, plans or
    visits (24 Nov 2026). A one-hop tie is two columns joining the same two tables, where the
    fullest is the link and an empty one is noise, so it keeps auto_path's choice. A breakdown by
    the constrained concept needs it joined, so it keeps the join too."""
    if c.get("via"):
        return None
    for g in ((plan.get("aggregate") or {}).get("count_by") or []):
        if g.get("concept") == c["concept"]:
            return None
    try:
        alts = onto.auto_paths(focus_name, c["concept"])
    except OntologyError:
        return None
    if len(alts) < 2 or len(alts[0][0]) < 2:
        return None
    return alts


def build_main(onto, plan, p: Params):
    qb = QueryBuilder(onto, plan["focus"]["concept"])
    focus = qb.focus
    where = []
    node_alias = {focus.name: "f"}
    f = plan["focus"]
    if f.get("keys"):
        where.append(key_condition("f", focus.key, f["keys"], p))
    cond = compile_states(onto, focus, "f", f["states"], p)
    if cond is not None:
        where.append(cond)
    for flt in f["filters"]:
        where.append(compile_filter(onto, focus, "f", flt, p))
    paths_used = []
    scoped = scope_through_rules(onto, plan)
    for ci, c in enumerate(plan["constraints"]):
        if ci in scoped:
            concept = onto.concepts[c["concept"]]
            options = []
            hops, reqs = onto.resolve_path(focus.name, concept.name, c["via"])

            def direct_conds(idx, a, cn, prm, n_last=len(hops), c=c, concept=concept):
                if idx != n_last:
                    return []
                conds = [key_condition(a, concept.key, c["keys"], prm)]
                st = compile_states(onto, cn, a, c["states"], prm)
                return conds + ([st] if st is not None else [])
            options.append(exists_path(onto, "f", focus.name, hops, p, "d" + str(ci) + "_", direct_conds))
            txt = [concept.name + " directly (" + (" > ".join(r.name for r, _ in hops) or "same") + ")"]
            for k, (inc, variants, p_tc) in enumerate(scoped[ci]):
                for v, (vhops, vreqs, label, when) in enumerate(variants):
                    chain = list(vhops) + list(p_tc)
                    n_target, n_last = len(vhops), len(chain)

                    def rule_conds(idx, a, cn, prm, when=when, vreqs=vreqs, n_target=n_target, n_last=n_last, inc=inc,
                                   c=c, concept=concept):
                        conds = []
                        if when and when[0] == idx:
                            conds.append(compile_condition(onto, cn, a, when[1], prm))
                        if idx == n_target:
                            wanted = inc["states"] or [s for i2, _, sts in vreqs if i2 == n_target for s in sts]
                            st = compile_states(onto, cn, a, wanted, prm)
                            if st is not None:
                                conds.append(st)
                        if idx == 0 and not plan["focus"]["states"]:
                            for i2, _, sts in vreqs:
                                if i2 == 0:
                                    st = compile_states(onto, cn, a, sts, prm)
                                    if st is not None:
                                        conds.append(st)
                        if idx == n_last:
                            conds.append(key_condition(a, concept.key, c["keys"], prm))
                        return conds
                    options.append(exists_path(onto, "f", focus.name, chain, p,
                                               "r" + str(ci) + "_" + str(k) + "_" + str(v) + "_", rule_conds))
                    txt.append(inc["concept"] + " in " + concept.name + " via " + label)
            where.append("(" + " OR ".join(options) + ")")
            paths_used.append(focus.name + " restricted to " + concept.name + " = " + ", ".join(map(str, c.get("labels") or []))
                              + ": " + " OR ".join(txt))
            continue
        alts = _any_route(onto, plan, focus.name, c)
        if alts:
            # Several equally short routes reach the constraint: a record matches through any of
            # them (see _any_route). Matched with EXISTS, not joined, so no route multiplies rows.
            concept = onto.concepts[c["concept"]]
            options, labels = [], []
            for ai, (ahops, areqs) in enumerate(alts):
                def at_nodes(idx, a, cn, prm, n_last=len(ahops), areqs=areqs, c=c, concept=concept):
                    conds = []
                    if idx == n_last:
                        if c.get("keys"):
                            conds.append(key_condition(a, concept.key, c["keys"], prm))
                        st = compile_states(onto, concept, a, c["states"], prm)
                        if st is not None:
                            conds.append(st)
                        for flt in c["filters"]:
                            conds.append(compile_filter(onto, concept, a, flt, prm))
                    for i2, _cn, sts in areqs:
                        if i2 == idx:
                            st = compile_states(onto, cn, a, sts, prm)
                            if st is not None:
                                conds.append(st)
                    return conds
                options.append(exists_path(onto, "f", focus.name, ahops, p, "a" + str(ci) + "_" + str(ai) + "_", at_nodes))
                labels.append(" > ".join(r.name for r, _ in ahops))
            where.append("(" + " OR ".join(options) + ")")
            paths_used.append(focus.name + " -> " + concept.name + " via any of: " + " OR ".join(labels))
            continue
        hops, reqs = onto.resolve_path(focus.name, c["concept"], c["via"])
        nodes = qb.add_path(hops)
        alias, concept = nodes[-1]
        node_alias.setdefault(concept.name, alias)
        paths_used.append(focus.name + " -> " + concept.name + " via " + (" > ".join(r.name for r, _ in hops) or "(same)"))
        if c.get("keys"):
            where.append(key_condition(alias, concept.key, c["keys"], p))
        cond = compile_states(onto, concept, alias, c["states"], p)
        if cond is not None:
            where.append(cond)
        for flt in c["filters"]:
            where.append(compile_filter(onto, concept, alias, flt, p))
        for idx, _cname, states in reqs:
            a, cn = nodes[idx]
            cond = compile_states(onto, cn, a, states, p)
            if cond is not None:
                where.append(cond)
    return qb, where, node_alias, paths_used


#: The calendar periods a date can be counted by (4 Dec 2026).
DATE_BUCKETS = ("month", "quarter", "year")


def group_expr(onto, node_alias, g) -> tuple[str, str]:
    """The SQL for one count_by group and the name its column comes back under. A date counted "by"
    a month, quarter or year is cut to the first day of it: counted by the bare date, "renewals expiring
    each month" came back as 74 groups, one per day."""
    c = onto.concepts[g["concept"]]
    expr = qi(node_alias[c.name]) + "." + qi(c.col(g["attribute"]))
    name = c.name + "." + g["attribute"]
    if g.get("by") in DATE_BUCKETS:
        expr = "date_trunc('" + g["by"] + "', " + expr + ")::date"
        name += "_" + g["by"]
    return expr, name


async def execute_plan(r: ScopedReader, onto, plan):
    focus = onto.concepts[plan["focus"]["concept"]]
    choose_include_rules(onto, plan)
    p = Params()
    qb, where, node_alias, paths_used = build_main(onto, plan, p)

    if plan["aggregate"] and plan["aggregate"].get("sum"):
        # A total (4 Dec 2026). The inner query is each focus record once per group it falls in, so a
        # record joined to several rows of something else is neither counted nor added twice.
        groups = [group_expr(onto, node_alias, g) for g in plan["aggregate"].get("count_by") or []]
        by_date = any(g.get("by") for g in plan["aggregate"].get("count_by") or [])
        sums, seen = [], set()
        for sm in plan["aggregate"]["sum"]:
            col = focus.col(sm["attribute"])
            if col not in seen:
                seen.add(col)
                sums.append(col)
        inner = ("SELECT DISTINCT f." + qi(focus.key) + " AS __k"
                 + "".join(", " + e + " AS " + qi("g" + str(i)) for i, (e, _) in enumerate(groups))
                 + "".join(", f." + qi(col) + " AS " + qi("m" + str(i)) for i, col in enumerate(sums))
                 + qb.from_clause() + where_sql(where))
        sql = ("SELECT "
               + "".join("x." + qi("g" + str(i)) + " AS " + qi(re.sub(r"\W", "_", n)) + ", " for i, (_, n) in enumerate(groups))
               + "count(*) AS count"
               + "".join(", sum(x." + qi("m" + str(i)) + ") AS " + qi("sum_" + col) for i, col in enumerate(sums))
               + " FROM (" + inner + ") x"
               + (" GROUP BY " + ", ".join("x." + qi("g" + str(i)) for i in range(len(groups))) if groups else "")
               + (" ORDER BY 1" if by_date else " ORDER BY sum(x." + qi("m0") + ") DESC NULLS LAST") + " LIMIT 500")
        rows = await r.fetch(sql, p, "aggregate")
        return {"kind": "aggregate", "rows": rows, "paths": paths_used, "sums": sums}

    if plan["aggregate"] and plan["aggregate"].get("count_by"):
        groups = [group_expr(onto, node_alias, g) for g in plan["aggregate"]["count_by"]]
        by_date = any(g.get("by") for g in plan["aggregate"]["count_by"])
        sql = ("SELECT " + ", ".join(e + " AS " + qi(re.sub(r"\W", "_", n)) for e, n in groups)
               + ", count(DISTINCT f." + qi(focus.key) + ") AS count"
               + qb.from_clause() + where_sql(where)
               + " GROUP BY " + ", ".join(e for e, _ in groups)
               + (" ORDER BY 1" if by_date else " ORDER BY count DESC") + " LIMIT 500")
        rows = await r.fetch(sql, p, "aggregate")
        return {"kind": "aggregate", "rows": rows, "paths": paths_used}

    rows = await r.fetch("SELECT count(DISTINCT f." + qi(focus.key) + ") AS n" + qb.from_clause() + where_sql(where),
                         p, "count")
    total = rows[0]["n"]

    context_cols = []
    for cname, alias in node_alias.items():
        if cname != focus.name:
            c = onto.concepts[cname]
            context_cols.append(qi(alias) + "." + qi(c.label) + "::text AS " + qi("__ctx__" + cname))
    s_expr, s_dir = sort_expr("f", focus, None)
    sql = ("SELECT f." + qi(focus.key) + "::text AS __key, "
           + ", ".join(attr_select("f", focus) + context_cols + [s_expr + " AS __sort"])
           + qb.from_clause() + where_sql(where)
           + " ORDER BY __sort " + ("ASC" if s_dir == "asc" else "DESC") + " NULLS LAST, __key LIMIT "
           + str(MAX_FOCUS_RECORDS * 5))
    rows = await r.fetch(sql, p, "focus " + focus.name)

    records, order = {}, []
    for row in rows:
        k = row["__key"]
        if k not in records:
            if len(order) >= MAX_FOCUS_RECORDS:
                continue
            order.append(k)
            records[k] = {"key": k, "attributes": {a: row.get(a) for a in focus.attributes},
                          "context": defaultdict(set), "related": {}}
        for col, v in row.items():
            if col.startswith("__ctx__") and v is not None:
                records[k]["context"][col[7:]].add(v)

    for inc in plan["include"]:
        if not order:
            break
        target = onto.concepts[inc["concept"]]
        if not inc["via"]:
            rule = next((n for n, d in onto.derived.items() if not d.states and len(d.alternatives) > 1
                         and {d.from_, d.to} == {focus.name, target.name}), None)
            if rule:
                inc["via"] = [rule]
        if len(inc["via"]) == 1 and inc["via"][0] in onto.derived and len(onto.derived[inc["via"][0]].alternatives) > 1:
            variants = onto.derived_variants(focus.name, inc["via"][0])
        else:
            hops, reqs = onto.resolve_path(focus.name, target.name, inc["via"])
            variants = [(hops, reqs, " > ".join(rl.name for rl, _ in hops) or "(same record)", None)]
        # An include whose route ran on to a place lists only its records there, matched to the
        # place's keys as a rule's include is (includes_that_end_at_a_place, 25 Nov 2026).
        at = inc.get("at") or {}
        place = next((c for c in plan["constraints"] if c["concept"] == at.get("concept") and c.get("keys")), None)
        if place is not None and not any(sc is place for sc, _ in inc.get("_scope", [])):
            try:
                p_tc, _ = onto.resolve_path(target.name, place["concept"], at.get("via") or [])
                inc.setdefault("_scope", []).append((place, p_tc))
            except OntologyError:
                pass
        rel_key = inc["name"] + " (" + target.name + ")"
        for k in order:
            records[k]["related"].setdefault(rel_key, [])
        earlier_first_hops = []
        seen = set()
        scoped = any(v[3] for v in variants)
        for hops, reqs, link_label, when in variants:
            bq = QueryBuilder(onto, focus.name)
            nodes = bq.add_path(hops)
            t_alias = nodes[-1][0]
            bp = Params()
            bwhere = [key_condition("f", focus.key, order, bp)]
            first = hops[0] if hops else None
            if when:
                w_alias, w_concept = nodes[when[0]]
                bwhere.append(compile_condition(onto, w_concept, w_alias, when[1], bp))
            for (rel, fwd) in ([] if scoped else earlier_first_hops):
                if first and rel.name == first[0].name:
                    continue
                for fc, tc in rel.join:
                    bwhere.append("f." + qi(fc if fwd else tc) + " IS NULL")
            if first:
                earlier_first_hops.append(first)
            cond = compile_states(onto, target, t_alias, inc["states"], bp)
            if cond is not None:
                bwhere.append(cond)
            for sc, p_tc in inc.get("_scope", []):
                sconcept = onto.concepts[sc["concept"]]
                bwhere.append(exists_path(onto, t_alias, target.name, p_tc, bp, "s" + str(len(bwhere)) + "_",
                                          lambda idx, a, cn, prm, n=len(p_tc), sc=sc, sconcept=sconcept:
                                          [key_condition(a, sconcept.key, sc["keys"], prm)] if idx == n else []))
            for flt in inc["filters"]:
                bwhere.append(compile_filter(onto, target, t_alias, flt, bp))
            for idx, _cname, states in reqs:
                if idx == 0 and plan["focus"]["states"]:
                    continue
                if idx == len(hops) and inc["states"]:
                    continue
                a, cn = nodes[idx]
                cond = compile_states(onto, cn, a, states, bp)
                if cond is not None:
                    bwhere.append(cond)
            via_cols = [qi(a) + "." + qi(c.label) + "::text AS " + qi("__via__" + c.name) for a, c in nodes[1:-1]]
            s_expr, s_dir = sort_expr(t_alias, target, inc["sort"])
            inner = ("SELECT DISTINCT f." + qi(focus.key) + "::text AS __focus_key, " + qi(t_alias) + "."
                     + qi(target.key) + "::text AS __target_key, "
                     + ", ".join(attr_select(t_alias, target) + via_cols + [s_expr + " AS __sort"])
                     + bq.from_clause() + where_sql(bwhere))
            sql = ("SELECT * FROM (SELECT d.*, ROW_NUMBER() OVER (PARTITION BY d.__focus_key ORDER BY d.__sort "
                   + ("ASC" if s_dir == "asc" else "DESC") + " NULLS LAST, d.__target_key) AS __rn FROM ("
                   + inner + ") d) w WHERE w.__rn <= " + str(int(inc["limit"])) + " ORDER BY w.__focus_key, w.__rn")
            brows = await r.fetch(sql, bp, "include " + inc["name"] + " [" + link_label + "]")
            for row in brows:
                fk, tk = row["__focus_key"], row["__target_key"]
                if (fk, tk) in seen or fk not in records:
                    continue
                seen.add((fk, tk))
                item = {a: row.get(a) for a in target.attributes}
                item.update({"via " + k[7:]: v for k, v in row.items() if k.startswith("__via__") and v is not None})
                item["linked by"] = link_label
                records[fk]["related"][rel_key].append(item)

    out = []
    for k in order:
        rec = records[k]
        rec["context"] = {c: sorted(v) for c, v in rec["context"].items()}
        out.append(rec)
    return {"kind": "records", "focus": focus.name, "total": total, "records": out, "paths": paths_used}


# ---------------------------------------------------------------------------
# Evidence for the agent
# ---------------------------------------------------------------------------
def clean(v):
    if isinstance(v, (datetime.date, datetime.datetime)):
        return v.isoformat()
    if isinstance(v, (int, float, bool)) or v is None:
        return v
    s = str(v)
    return s if len(s) <= MAX_CELL_CHARS else s[:MAX_CELL_CHARS] + "..."


def strip_nulls(o):
    if isinstance(o, dict):
        return {k: strip_nulls(v) for k, v in o.items() if v is not None and v != {}}
    if isinstance(o, list):
        return [strip_nulls(x) for x in o]
    return clean(o)


def interpretation(onto, plan, notes):
    lines = []
    f = plan["focus"]
    lines.append("Focus: " + f["concept"] + (" matching '" + f["match"] + "'" if f["match"] else ""))
    for s in f["states"]:
        lines.append("  state " + onto.explain_state(f["concept"], s))
    for flt in f["filters"]:
        lines.append("  filter " + json.dumps(flt, default=str))
    for c in plan["constraints"]:
        lines.append("Restricted to " + c["concept"] + (" = " + ", ".join(map(str, c.get("labels") or [])) if c.get("labels") else "")
                     + (" via " + ", ".join(c["via"]) if c["via"] else ""))
        for s in c["states"]:
            lines.append("  state " + onto.explain_state(c["concept"], s))
    for inc in plan["include"]:
        lines.append("Related: " + inc["name"] + " = " + inc["concept"] + (" via " + ", ".join(inc["via"]) if inc["via"] else "")
                     + (" states " + ", ".join(inc["states"]) if inc["states"] else ""))
        for s in inc["states"]:
            lines.append("  state " + onto.explain_state(inc["concept"], s))
        for v in inc["via"]:
            if v in onto.derived:
                d = onto.derived[v]
                lines.append("  rule " + v + ": " + d.description + (" " + json.dumps(d.states) if d.states else ""))
    lines += ["Note: " + n for n in notes]
    return "\n".join(lines)


ANSWER_RULES = (
    "Answer as a facilities management engineer, from these records only:\n"
    "- Answer exactly what was asked first (counts, names, dates, statuses, codes), then supporting detail.\n"
    "- 'related' lists records linked to each focus record through the named path; an empty list means none "
    "exist - say so (e.g. 'no open work orders').\n"
    "- Explain business impact using the rules shown (a blocked certificate stops open work on the same equipment).\n"
    "- Order what matters as a facilities manager would: risk to life, then statutory exposure, then service to "
    "occupants; within each, blocked first, then the most money at stake, then furthest past due. Carry the money "
    "each finding costs or saves on every one (from these records only). A lookup gets the answer and at most one "
    "sentence of consequence.\n"
    "- Give recommended next actions.\n"
    "- If the interpretation notes show an assumption or a name that was not found, say so.\n"
    "- For one asset, lead with its status and anything pending (open work orders, the next PPM and its due date, "
    "open energy anomalies with their annual cost, certificates expiring), then its key fields: code, criticality, "
    "make and model, installed, design life, replacement value, condition. Say 'none' for an empty list.\n"
    "- Show codes and names, not raw ids (uuids), unless the id was asked for. Tables are welcome. When you call "
    "another tool about the same record, pass it the record's `id` from here, not its name.\n"
    "- A condition grade is quoted with its inspection's risk level and date when an inspection is given; never "
    "call a grade good or poor from the number alone.\n"
    "- Close with 'Cost-saving options' (two to four lines) for a maintenance, work-order, asset or energy answer: "
    "the open energy anomalies' annual cost and the job or fix that removes them, a predictive job and the failure "
    "it prevents (against the asset's replacement value), repeat repairs approaching replacement value. Name the "
    "work order or asset and the £; detected is not saved; never add overlapping energy findings; invent nothing."
)

#: Added when the answer carries `pending` - a question about a set of work orders.
PENDING_RULES = """
- `pending` is what is still open in the set the question asked about. After the direct answer, say what
  that open work IS - do not stop at a status table:
  * group it by trade (`open_by_trade`, e.g. "4 HVAC, 2 fire detection, 2 lifts"), naming the jobs in each
    from `open_items` (code, what it is, its vendor);
  * say what is late (`hours_past_sla`, `overdue_open`) and what is blocked and why (`blocked_open`, a title
    that says "Blocked", status Held) - a blocked job usually waits on a lapsed vendor accreditation;
  * point out patterns: one vendor holding several late jobs, predictive drafts not yet raised, a statutory
    inspection (LOLER, gas, fire) due before its certificate lapses.
- `risk_to_life` on an open item is a reason it can endanger people (fire alarm, gas / CO, lifts, Legionella,
  emergency power). When the question asks about risk to life, safety, danger or harm, lead with a
  "Risk to life" section: every flagged job, its WO number, vendor, status, SLA and the reason in plain
  words, worst first (blocked or furthest past SLA first), and say which open jobs carry no such risk.
  Otherwise mark those rows in the table with "(life safety)". It is a judgement aid: give the reason,
  do not overstate it, and never flag a job the records do not support.
- When `open_items` holds every open job (no `open_items_note`), list EVERY one in an "Open work orders"
  table, most urgent first (blocked, then most hours past SLA, then priority), one row per job:
  | WO number | What | Trade | Vendor | Status | SLA | Action |
  SLA is "N h late" from `hours_past_sla`, else "due <date>". Action is the next step for that vendor on
  that job, from its status and title: Held/blocked -> reassign to an accredited vendor or get the
  accreditation renewed; In progress and late -> chase the vendor for an attend/finish time; Draft ->
  approve and issue to the vendor; Scheduled -> confirm the booked date. When `open_items_note` says
  only some are shown, list those and say how many more are open.
- Close with "Cost-saving options" (two to four lines): predictive and energy-fix jobs in `open_items`
  (a bearing, a stuck actuator, a schedule or setback fault, a burner) and what each prevents; if a
  `get_cost_savings` read is available, its priced open jobs, repeat failures and overcharges.
- Then "Next actions by vendor": one line per vendor with open work - the vendor, its job numbers, and what
  to ask of them - most urgent vendor first. Every line names a WO number and a vendor someone can act on.
- Keep it scannable: a one-line answer, the status counts, "What is still open" by trade (one line), the
  open work orders table, then next actions by vendor. Never invent a reason the records do not give.
"""


#: Open items handed to the answer with the counts: enough to say what they are, never a dump.
PENDING_ITEMS = 25

#: Open work that can endanger people, and why - read from the job's trade and its own words.
#: A judgement aid for the answer, stated with its reason, never a verdict on its own.
LIFE_RISK_RULES: list[tuple[str, str]] = [
    (r"fire|smoke|sprinkler|alarm|detection|bafe|evacuat|refuge|dry riser|fire door",
     "fire detection / alarm - people may not be warned of a fire"),
    (r"\bco\b|carbon monoxide|flue|gas\b|combustion|burner",
     "gas / combustion - carbon monoxide or gas-escape risk"),
    (r"\blift\b|lifts|vertical transport|loler|escalator|hoist|entrap|levelling",
     "lift / lifting equipment - entrapment, trip or fall risk; LOLER is a statutory safety examination"),
    # The job, not the category: a closed-system inhibitor top-up is filed under Water Hygiene and
    # carries no Legionella or scald risk; a calorifier, TMV or outlet job does.
    (r"legionella|calorifier|\btmv\b|cooling tower|scald|hot water outlet|shower|dead.?leg",
     "water hygiene - Legionella or scalding risk"),
    (r"standby power|generator|emergency light|ups\b|life safety",
     "emergency / standby power - life-safety systems may fail in an outage"),
    (r"electric shock|exposed (live|conductor)|arc flash|\bshock\b",
     "electrical - shock risk"),
]


def life_risk(item: dict) -> str | None:
    text_ = " ".join(str(item.get(k) or "") for k in ("category", "trade", "title", "type")).lower()
    for pattern, reason in LIFE_RISK_RULES:
        if re.search(pattern, text_):
            return reason
    return None


def _trade(category: str | None) -> str:
    """'HVAC · Boilers' -> 'HVAC'; the register's categories carry the trade before the separator."""
    if not category:
        return "Unclassified"
    return re.split(r"\s+[—–·|/-]\s+|\s*:\s+", str(category), maxsplit=1)[0].strip() or "Unclassified"


async def pending_context(r: ScopedReader, onto, plan) -> dict | None:
    """What is still open within a question about a set of work orders - by trade, vendor and type,
    how much is past its SLA or blocked, and the open items themselves.

    "How many work orders were raised at Bishopsgate last month and how many are closed?" was
    answered 794 / 781 and a status table (1 Oct 2026): right, and no use to an FM, who wants to
    know that the 13 still open are four HVAC jobs, two fire jobs held on a lapsed BAFE, a lift
    LOLER... The question's own constraints and filters are kept; its status is replaced by open."""
    import copy

    wo = onto.concepts.get(plan["focus"]["concept"])
    if wo is None or wo.name != "WorkOrder" or "open" not in wo.states:
        return None
    if plan["focus"].get("match") or len(plan["focus"].get("keys") or []) == 1:
        return None
    status_col = wo.attributes.get("status")

    def variant(states=("open",), aggregate=None, include=()):
        p = copy.deepcopy(plan)
        p["focus"]["states"] = list(states)
        p["focus"]["filters"] = [f for f in p["focus"].get("filters") or []
                                 if not (isinstance(f, dict) and wo.attributes.get(f.get("attribute")) == status_col)]
        p["include"] = [normalise_node(i, include=True) for i in include]
        p["aggregate"] = aggregate
        p["question_type"] = "count" if aggregate else "list"
        return p

    async def run(p):
        try:
            async with r.s.begin_nested():
                p, _, unresolved = await resolve_plan(r, onto, p)
                if unresolved or validate_plan(onto, p):
                    return None
                return await execute_plan(r, onto, p)
        except Exception as e:  # noqa: BLE001 - the context is extra; the answer stands without it
            log.warning("ontology.pending_context_failed", error=str(e).splitlines()[0][:200])
            return None

    def counts(res, key):
        return [{"name": row.get(key) or "Unassigned", "count": row["count"]} for row in (res or {}).get("rows") or []]

    out: dict[str, Any] = {}
    items = await run(variant(include=[
        *([{"name": "vendor", "concept": "Vendor", "limit": 1}] if "Vendor" in onto.concepts else []),
        *([{"name": "trade", "concept": "AssetCategory", "limit": 1}] if "AssetCategory" in onto.concepts else [])]))
    if items is None:
        return None
    out["open_total"] = items["total"]
    if not items["total"]:
        return out
    if "AssetCategory" in onto.concepts:
        p = variant(aggregate={"count_by": [{"concept": "AssetCategory", "attribute": onto.concepts["AssetCategory"].label}]})
        p["constraints"].append(normalise_node({"concept": "AssetCategory"}))
        cats = counts(await run(p), "AssetCategory_" + onto.concepts["AssetCategory"].label)
        trades: dict[str, int] = {}
        for c in cats:
            trades[_trade(c["name"])] = trades.get(_trade(c["name"]), 0) + c["count"]
        out["open_by_trade"] = dict(sorted(trades.items(), key=lambda x: -x[1]))
        out["open_by_category"] = cats
    if "Vendor" in onto.concepts and not any(c["concept"] == "Vendor" and c.get("keys") for c in plan["constraints"]):
        p = variant(aggregate={"count_by": [{"concept": "Vendor", "attribute": onto.concepts["Vendor"].label}]})
        p["constraints"].append(normalise_node({"concept": "Vendor"}))
        out["open_by_vendor"] = counts(await run(p), "Vendor_" + onto.concepts["Vendor"].label)
    for attr in ("wo_type", "priority"):
        if attr in wo.attributes:
            out["open_by_" + attr] = counts(await run(variant(aggregate={"count_by": [{"concept": wo.name, "attribute": attr}]})),
                                            wo.name + "_" + attr)
    for state in ("overdue", "blocked"):
        if state in wo.states:
            res = await run(variant(states=[state]))
            out[state + "_open"] = (res or {}).get("total")
    now = datetime.datetime.now(datetime.timezone.utc)
    rows = []
    for rec in items["records"][:PENDING_ITEMS]:
        a = rec["attributes"]
        rel = rec["related"]
        vendor = next((x.get(onto.concepts["Vendor"].label) for k, v in rel.items() if k.startswith("vendor") for x in v), None) \
            if "Vendor" in onto.concepts else None
        cat = next((x.get(onto.concepts["AssetCategory"].label) for k, v in rel.items() if k.startswith("trade") for x in v), None) \
            if "AssetCategory" in onto.concepts else None
        due = a.get("sla_due_at")
        late = None
        if isinstance(due, datetime.datetime):
            due_utc = due if due.tzinfo else due.replace(tzinfo=datetime.timezone.utc)
            late = int((now - due_utc).total_seconds() // 3600) if due_utc < now else None
        rows.append(strip_nulls({"wo_code": a.get("wo_code"), "title": a.get("title"), "status": a.get("status"),
                                 "priority": a.get("priority"), "type": a.get("wo_type"), "trade": _trade(cat) if cat else None,
                                 "category": cat, "vendor": vendor, "reported": a.get("reported_at"),
                                 "sla_due": due, "hours_past_sla": late}))
    for x in rows:
        why = life_risk(x)
        if why:
            x["risk_to_life"] = why
    risky = [x for x in rows if x.get("risk_to_life")]
    if risky:
        out["risk_to_life_open"] = len(risky)
    # Most urgent first: blocked (held), then the longest past SLA, then priority (P1 before P2).
    rows.sort(key=lambda x: (0 if str(x.get("status", "")).lower() in ("held", "blocked")
                             or str(x.get("title", "")).lower().startswith("blocked") else 1,
                             -(x.get("hours_past_sla") or -1), str(x.get("priority") or "zz")))
    out["open_items"] = rows
    if items["total"] > len(rows):
        out["open_items_note"] = "showing " + str(len(rows)) + " of " + str(items["total"]) + " open"
    return out


SQFT_PER_M2 = 10.7639104
AREA_NOTE = ("Areas: the register stores floor area in square feet (gross_area_sqft); the *_m2 figure beside it "
             "is the same area in square metres, the unit the Buildings page shows. Give the area in m² "
             "(sq ft only if asked). An empty gross_internal_area_m2 is a separate column left unfilled, "
             "not a missing area.")


def with_area_in_m2(attrs: dict) -> "tuple[dict, bool]":
    """``attrs`` with every numeric ``<x>_sqft`` area also given as ``<x>_m2`` (29 Oct 2026).

    The Buildings form takes m² and building_create stores it converted in gross_area_sqft, so the
    page shows 8,888 m² where the record holds 95,669.64 sq ft; an answer read from the record must
    give the page's figure. An ``<x>_m2`` the record already holds is kept as it is."""
    if not isinstance(attrs, dict):
        return attrs, False
    out, converted = dict(attrs), False
    for k, v in attrs.items():
        if not (isinstance(k, str) and k.endswith("_sqft")) or isinstance(v, bool):
            continue
        try:
            sqft = float(v)
        except (TypeError, ValueError):
            continue
        m2_key = k[: -len("_sqft")] + "_m2"
        if out.get(m2_key) is None:
            out[m2_key] = round(sqft / SQFT_PER_M2, 1)
            converted = True
    return out, converted


def evidence(onto, question, plan, result, notes):
    if result["kind"] == "aggregate":
        rows = [with_area_in_m2(r) for r in result["rows"]]
        if any(c for _, c in rows):
            notes = [*notes, AREA_NOTE]
        data = json.dumps(strip_nulls([r for r, _ in rows]), default=str)
        header = "Aggregated counts (" + str(len(result["rows"])) + " groups):"
        if result.get("sums"):
            header = "Aggregated counts and totals (" + str(len(result["rows"])) + " groups):"
            notes = [*notes, "Totals are exact: each sum_<attribute> is that attribute added over every matching "
                             + str(plan["focus"]["concept"]) + " record once (" + ", ".join(result["sums"])
                             + "); count is how many records each total covers. An average is the total divided "
                               "by the count."]
    else:
        converted = False

        def _m2(attrs):
            nonlocal converted
            attrs, c = with_area_in_m2(attrs)
            converted = converted or c
            return attrs

        payload = [{result["focus"]: _m2(rec["attributes"]), "matched_context": rec["context"],
                    "related": {name: [_m2(x) for x in rows] if isinstance(rows, list) else rows
                                for name, rows in (rec["related"] or {}).items()}
                    if isinstance(rec.get("related"), dict) else rec["related"]}
                   for rec in result["records"]]
        if converted:
            notes = [*notes, AREA_NOTE]
        data = json.dumps(strip_nulls(payload), default=str)
        header = (result["focus"] + " records: " + str(result["total"]) + " match"
                  + (" (showing " + str(len(result["records"])) + ")" if result["total"] > len(result["records"]) else ""))
    truncated = len(data) > MAX_EVIDENCE_CHARS
    if truncated:
        data = data[:MAX_EVIDENCE_CHARS] + " ...(truncated)"
    return {"ok": True, "question": (question if len(question) <= 300 else question[:300] + " …"),
            "interpretation": interpretation(onto, plan, notes),
            "header": header, "records": data, "truncated": truncated,
            "total": result.get("total"), "paths": result.get("paths", []), "answer_rules": ANSWER_RULES}


#: What "the status of one asset" always includes, whatever the plan asked for. The first live
#: run (30 Sep 2026, "status of Boiler 2 and anything pending") planned the inspection and the
#: open work orders only, and the answer said "nothing pending" over a PPM due in nine days and
#: four open energy anomalies. What an asset's status covers is a rule, so it is applied here
#: rather than hoped for from the plan. (table, include name, states wanted, sort, limit) - a
#: concept or state this deployment does not have is skipped.
STATUS_BUNDLE = [
    ("inspections", "latest_inspection", [], ("inspection_date", "desc"), 2),
    ("work_orders", "open_work_orders", ["open"], None, 20),
    ("ppm_visits", "ppm_not_done", ["scheduled", "missed", "deferred", "open"], ("scheduled_date", "asc"), 5),
    ("ppm_visits", "last_ppm_done", ["completed"], ("scheduled_date", "desc"), 1),
    ("maintenance_plans", "maintenance_plan", [], ("next_due_date", "asc"), 5),
    ("energy_anomalies", "open_energy_anomalies", ["open"], None, 10),
    ("compliance_certificates", "certificates", [], ("expiry_date", "asc"), 10),
]


def ensure_status_includes(onto, plan) -> list[str]:
    """Add the status bundle when the question is about one or a few named assets."""
    focus = onto.concepts.get(plan["focus"]["concept"])
    keys = plan["focus"].get("keys") or []
    if not focus or focus.table != "assets" or not keys or len(keys) > 3 or plan.get("aggregate"):
        return []
    by_table = {c.table: c for c in onto.concepts.values()}
    have = {(i["concept"], tuple(sorted(i["states"]))) for i in plan["include"]}
    have_concepts = {i["concept"] for i in plan["include"]}
    added = []
    for table, name, states, sort, limit in STATUS_BUNDLE:
        c = by_table.get(table)
        if not c:
            continue
        st = [x for x in states if x in c.states]
        if states and not st:
            continue
        if (c.name, tuple(sorted(st))) in have or (not st and c.name in have_concepts):
            continue
        try:
            onto.resolve_path(focus.name, c.name, [])
        except OntologyError:
            continue
        srt = {"attribute": sort[0], "dir": sort[1]} if sort and sort[0] in c.attributes else None
        plan["include"].append(normalise_node({"name": name, "concept": c.name, "states": st,
                                               "sort": srt, "limit": limit}, include=True))
        have.add((c.name, tuple(sorted(st))))
        added.append(name)
    return added


# ---------------------------------------------------------------------------
# A certificate's reach: the assets it covers, their maintenance, and their energy
# ---------------------------------------------------------------------------
#: A compliance answer should say what a certificate touches, not only its own dates: a
#: vendor's lapsed gas-safe registration matters because of the boilers that vendor maintains,
#: their open work, their next PPM, and whether those boilers are raising energy anomalies.
#: These rules are derived from the ontology the schema produced, so they follow its real join
#: columns: an asset-scope certificate reaches its own asset; a vendor-scope certificate reaches
#: every asset that vendor maintains; a building-scope certificate reaches the building's open
#: energy anomalies (an EPC or DEC is about the building's energy). Each is a rule with one
#: alternative per scope, selected by the certificate's own scope column.
CERT_LINK_RULES = {
    # rule name        -> (child table reached from the asset or None for the asset itself,
    #                      also via the building for building-scope certificates)
    "CERTIFICATE_ASSETS": (None, False),
    "CERTIFICATE_ASSET_WORK": ("work_orders", False),
    "CERTIFICATE_ASSET_PPM": ("ppm_visits", False),
    "CERTIFICATE_ASSET_PLANS": ("maintenance_plans", False),
    "CERTIFICATE_ENERGY": ("energy_anomalies", True),
}

#: What a compliance answer always reads for each certificate. (rule, include name, states, sort, limit)
CERT_BUNDLE = [
    ("CERTIFICATE_ASSETS", "linked_assets", [], None, 10),
    ("CERTIFICATE_ASSET_WORK", "asset_open_work_orders", ["open"], None, 10),
    ("CERTIFICATE_ASSET_PPM", "asset_ppm_not_done", ["scheduled", "missed", "deferred", "open"], ("scheduled_date", "asc"), 10),
    ("CERTIFICATE_ASSET_PLANS", "asset_maintenance_plans", [], ("next_due_date", "asc"), 10),
    ("CERTIFICATE_ENERGY", "open_energy_anomalies", ["open"], None, 10),
]


def fuller_link(onto, name: str) -> str | None:
    """The relation to read through instead of `name`, when `name` joins on a column that is empty on
    every row and another relation joins the same two concepts on one that is filled. None otherwise."""
    r = onto.relations.get(name)
    if r is None or r.fill > 0:
        return None
    best = max((x for x in onto.relations.values()
                if x is not r and {x.from_, x.to} == {r.from_, r.to} and x.fill > 0),
               key=lambda x: x.fill, default=None)
    return best.name if best is not None else None


def swap_empty_links(onto, plan) -> list[str]:
    """A link the plan names that is empty on every row is read through its filled twin (12 Nov 2026).

    The path search already takes the fullest link (auto_path, 1 Oct 2026), but a plan that NAMES the
    link was followed as written. "Which vendors are blocked at Bishopsgate Tower, and do any of them
    have open work orders?" was planned with the open work orders "via WORK_ORDER_ASSIGNED_VENDOR" -
    work_orders.assigned_vendor, null on every row - and answered "none has linked open work orders";
    by vendor_id, Apex Mechanical had three and Pennard Fire Services one (turn-65d8787aac9741aa).
    Returns a note for each link changed, for the interpretation the answer is written from."""
    notes: list[str] = []
    for node in [*(plan.get("constraints") or []), *(plan.get("include") or [])]:
        via = node.get("via") if isinstance(node, dict) else None
        if not isinstance(via, list):
            continue
        for i, name in enumerate(via):
            alt = fuller_link(onto, name) if isinstance(name, str) else None
            if alt:
                via[i] = alt
                notes.append("Read through " + alt + ": the link the plan named, " + name
                             + ", is empty on every record.")
    if notes:
        log.info("ontology.empty_link_swapped", notes=notes)
    return notes


def _best_relation(onto, frm: str, to: str):
    """The relation from `frm` to `to` whose link column is most often filled."""
    cands = [r for r in onto.relations.values() if r.from_ == frm and r.to == to and r.cardinality == "many_to_one"]
    return max(cands, key=lambda r: r.fill, default=None)


def merge_links(onto, names: list[str], name: str) -> list[str]:
    """One link that is read through ANY of the given relations' columns, when they all join the same
    two concepts the same way round; else the names as given (12 Nov 2026).

    A certificate points at its asset by asset_id and by asset_code, and at its building by
    building_id and by building_code. Each was its own alternative, so everything a certificate
    reaches was read once per column: "linked_assets [the certificate's own asset]" twice, its work
    orders twice, its PPMs twice ... 19 queries where 10 say the same (turn-6aee3e0dcf8a4b27). A
    record reached by either column is the same record; one query with both columns finds it once."""
    rels = [onto.relations[n] for n in names if n in onto.relations]
    if len(rels) < 2 or len(rels) != len(names):
        return names
    first = rels[0]
    if any((r.from_, r.to, r.cardinality) != (first.from_, first.to, first.cardinality) for r in rels):
        return names
    merged = Relation(name, {"from": first.from_, "to": first.to, "cardinality": first.cardinality,
                             "join": ["from." + fc + " = to." + tc for fc, tc in first.join],
                             "fill": max(r.fill for r in rels),
                             "description": "any of: " + ", ".join(r.name for r in rels)})
    merged.also = [list(r.join) for r in rels[1:]]
    onto.merged[name] = merged
    return [name]


def add_certificate_links(onto) -> list[str]:
    """Derive CERT_LINK_RULES from this ontology. Returns the rule names added."""
    by_table = {c.table: c for c in onto.concepts.values()}
    cert, asset = by_table.get("compliance_certificates"), by_table.get("assets")
    vendor, building = by_table.get("vendors"), by_table.get("buildings")
    blocks = onto.derived.get("BLOCKS")
    if not cert or not asset or not blocks:
        return []
    # The certificate's scope column and its values, and its first hop per scope, as BLOCKS found them.
    first_hop: dict[str, tuple[list[str], dict]] = {}
    for alt in blocks.alternatives:
        when = alt.get("when") or {}
        if not alt["via"] or not when:
            continue
        rel = onto.relations.get(alt["via"][0])
        if not rel:
            continue
        target = rel.to if rel.from_ == cert.name else rel.from_
        hops = first_hop.setdefault(target, ([], when))[0]
        if rel.name not in hops:
            hops.append(rel.name)
    # Two columns that reach the same record are one link (merge_links), so each thing a certificate
    # reaches is read once, not once per column.
    for target, (hops, _when) in first_hop.items():
        hops[:] = merge_links(onto, list(hops), "CERTIFICATE_TO_" + re.sub(r"(?<!^)(?=[A-Z])", "_", target).upper())
    asset_vendor = _best_relation(onto, asset.name, vendor.name) if vendor else None
    added = []
    for rule, (child_table, via_building) in CERT_LINK_RULES.items():
        child = by_table.get(child_table) if child_table else None
        if child_table and not child:
            continue
        to_asset = _best_relation(onto, child.name, asset.name) if child else None
        if child and not to_asset:
            continue
        tail = [to_asset.name] if to_asset else []
        alts = []
        for hop in first_hop.get(asset.name, ([], None))[0]:
            alts.append({"via": [hop] + tail, "label": "the certificate's own asset",
                         "when": first_hop[asset.name][1]})
        if vendor and asset_vendor and vendor.name in first_hop:
            for hop in first_hop[vendor.name][0]:
                alts.append({"via": [hop, asset_vendor.name] + tail, "label": "assets the certificate's vendor maintains",
                             "when": first_hop[vendor.name][1]})
        if via_building and building and building.name in first_hop:
            to_building = _best_relation(onto, child.name, building.name)
            if to_building:
                for hop in first_hop[building.name][0]:
                    alts.append({"via": [hop, to_building.name], "label": "the certificate's building",
                                 "when": first_hop[building.name][1]})
        if not alts:
            continue
        end = child.name if child else asset.name
        d = Derived(rule, {"from": cert.name, "to": end, "alternatives": alts})
        try:
            for a in d.alternatives:
                _, _, got = onto.expand(cert.name, a["via"], allow_derived=False)
                if got != end:
                    raise OntologyError(rule + " ends at " + got)
        except OntologyError as e:
            log.warning("ontology.certificate_link_skipped", rule=rule, error=str(e))
            continue
        onto.derived[rule] = d
        added.append(rule)
    return added


def ensure_compliance_includes(onto, plan, kinds=None) -> list[str]:
    """Add each certificate's reach when the question is about certificates. `kinds`, when given,
    is the only kinds of linked record read (a caller held to some pages: agents/page_access.py)."""
    focus = onto.concepts.get(plan["focus"]["concept"])
    if not focus or focus.table != "compliance_certificates" or plan.get("aggregate"):
        return []
    have = {tuple(i["via"]) for i in plan["include"] if i["via"]}
    added = []
    for rule, name, states, sort, limit in CERT_BUNDLE:
        if kinds is not None and name not in kinds:
            continue
        d = onto.derived.get(rule)
        if not d or (rule,) in have:
            continue
        target = onto.concepts[d.to]
        st = [x for x in states if x in target.states]
        if states and not st:
            continue
        srt = {"attribute": sort[0], "dir": sort[1]} if sort and sort[0] in target.attributes else None
        plan["include"].append(normalise_node({"name": name, "concept": target.name, "via": [rule],
                                               "states": st, "sort": srt, "limit": limit}, include=True))
        added.append(name)
    return added


async def linked_for_certificates(certificate_ids: list[str], principal=None,
                                  budget: int = MAX_EVIDENCE_CHARS, kinds=None) -> dict:
    """What each certificate reaches - assets, their maintenance, energy - read in the caller's
    scope, with no model call. The compliance pipeline calls this with the certificates it has
    already fetched, so the analyst can say what a lapsed certificate puts at risk."""
    ids = [str(i) for i in certificate_ids if i][:MAX_FOCUS_RECORDS]
    if not ids:
        return {"ok": True, "certificates": 0, "records": "[]"}
    if principal is None:
        from ..services.principal import caller_principal
        principal = caller_principal.get()
    try:
        scope_settings(principal)
    except NotAllowed as e:
        return {"ok": False, "error": "Nothing can be read: " + str(e) + "."}
    onto = await get_ontology()
    cert = next((c for c in onto.concepts.values() if c.table == "compliance_certificates"), None)
    if not cert:
        return {"ok": False, "error": "No certificate concept in this deployment."}
    plan = normalise_plan({"question_type": "list", "focus": {"concept": cert.name}})
    plan["focus"]["keys"], plan["focus"]["labels"] = ids, []
    added = ensure_compliance_includes(onto, plan, kinds=kinds)
    async with ScopedReader(principal) as r:
        result = await execute_plan(r, onto, plan)
    return shape_certificate_reach(result["records"], budget=budget)


#: The fields of each linked record the analyst needs; the rest is left out. Five vendor
#: certificates reach the same ten assets, and every row carried ~20 columns: the first run
#: came to 40K characters for 44 certificates and was cut off mid-record.
_REACH_FIELDS = {
    "linked_assets": ("asset_code", "asset_name", "status", "criticality", "criticality_level", "condition_score", "is_online"),
    "asset_open_work_orders": ("wo_code", "title", "status", "priority", "sla_due_at", "vendor_name"),
    "asset_ppm_not_done": ("ppm_ref", "task", "status", "scheduled_date", "vendor_name"),
    "asset_maintenance_plans": ("sm_code", "status", "next_due_date", "frequency_type", "frequency_value", "vendor_name"),
    "open_energy_anomalies": ("anomaly_type", "status", "detected_at", "metric_pct", "financial_gbp", "currency"),
}
_CERT_FIELDS = ("certificate_number", "certificate_type_code", "status", "cert_scope", "expiry_date",
                "vendor_name", "building_name")


def _cost(line) -> float:
    """The annual cost out of an anomaly line ("... GBP 7,605/yr ...")."""
    m = re.search(r"([\d,]+)/yr", str(line))
    return float(m.group(1).replace(",", "")) if m else 0.0


def shape_certificate_reach(records: list[dict], budget: int = MAX_EVIDENCE_CHARS) -> dict:
    """Group what the certificates reach by asset: each asset once, with its open work, PPMs,
    plans and anomalies; each certificate with the assets it covers; and a building's anomalies
    under the building. Only certificates that reach something are listed."""
    assets: dict[str, dict] = {}
    building_energy: dict[str, list] = {}
    certs = []

    def slim(kind, item):
        """One linked record as one line - the analyst reads a sentence per record, not an object."""
        g = lambda k: item.get(k)  # noqa: E731
        day = lambda v: str(v)[:10] if v else ""  # noqa: E731
        if kind == "linked_assets":
            return {k: g(k) for k in _REACH_FIELDS[kind] if g(k) is not None}
        if kind == "asset_open_work_orders":
            return " ".join(x for x in [g("wo_code"), "[" + str(g("status") or "") + "]", g("priority") or "",
                                        ("due " + day(g("sla_due_at"))) if g("sla_due_at") else "",
                                        "- " + str(g("title") or "")[:90]] if x)
        if kind == "asset_ppm_not_done":
            return " ".join(x for x in [g("ppm_ref"), "[" + str(g("status") or "") + "]", day(g("scheduled_date")),
                                        g("vendor_name") or ""] if x)
        if kind == "asset_maintenance_plans":
            every = ("every " + str(g("frequency_value")) + " " + str(g("frequency_type"))) if g("frequency_value") else ""
            return " ".join(x for x in [g("sm_code"), "next due " + day(g("next_due_date")), every,
                                        g("vendor_name") or ""] if x)
        cost = float(g("financial_gbp") or 0)
        pct = float(g("metric_pct") or 0)
        return (str(g("anomaly_type")) + " " + ("+" if pct >= 0 else "") + str(round(pct)) + "%, "
                + (g("currency") or "GBP") + " " + format(round(cost), ",") + "/yr"
                + ((", detected " + day(g("detected_at"))) if g("detected_at") else ""))

    for rec in records:
        attrs = rec["attributes"]
        covered, reached, vendor = set(), False, None
        for key, items in rec["related"].items():
            kind = key.split(" (")[0]
            if kind not in _REACH_FIELDS or not items:
                continue
            reached = True
            for it in items:
                vendor = vendor or it.get("via Vendor")
                if kind == "linked_assets":
                    name = it.get("asset_name") or it.get("asset_code")
                else:
                    name = it.get("via Asset")
                if name:
                    covered.add(name)
                    a = assets.setdefault(name, {"asset": {}, "open_work_orders": [], "ppm_not_done": [],
                                                 "maintenance_plans": [], "open_energy_anomalies": []})
                    if kind == "linked_assets":
                        a["asset"] = slim(kind, it)
                    else:
                        bucket = {"asset_open_work_orders": "open_work_orders", "asset_ppm_not_done": "ppm_not_done",
                                  "asset_maintenance_plans": "maintenance_plans",
                                  "open_energy_anomalies": "open_energy_anomalies"}[kind]
                        row = slim(kind, it)
                        if row not in a[bucket]:
                            a[bucket].append(row)
                elif kind == "open_energy_anomalies":
                    b = it.get("via Building") or attrs.get("building_name") or "building"
                    row = slim(kind, it)
                    if row not in building_energy.setdefault(b, []):
                        building_energy[b].append(row)
        if reached:
            c = {k: attrs.get(k) for k in _CERT_FIELDS if attrs.get(k) is not None}
            if vendor and not c.get("vendor_name"):
                c["vendor_name"] = vendor
            c["covers_assets"] = sorted(covered)
            certs.append(c)
    for name, a in list(assets.items()):
        a["summary"] = {"open_work_orders": len(a["open_work_orders"]), "ppm_not_done": len(a["ppm_not_done"]),
                        "next_plan_due": min((m.group(1) for p in a["maintenance_plans"]
                                              for m in [re.search(r"next due (\d{4}-\d{2}-\d{2})", p)] if m),
                                             default=None),
                        "open_energy_anomalies": len(a["open_energy_anomalies"]),
                        "anomaly_cost_per_year": round(sum(_cost(x) for x in a["open_energy_anomalies"]))}
        # The counts above are whole; the lists are the first few of each. An asset with
        # nothing open is its row and summary only - "nothing pending" needs no list.
        for bucket, cap in (("open_work_orders", 5), ("ppm_not_done", 3), ("maintenance_plans", 1),
                            ("open_energy_anomalies", 5)):
            a[bucket] = a[bucket][:cap]
        if not (a["open_work_orders"] or a["ppm_not_done"] or a["open_energy_anomalies"]):
            assets[name] = {"asset": a["asset"], "summary": a["summary"]}
    for b in building_energy:
        rows = building_energy[b]
        building_energy[b] = {"open_anomalies": len(rows), "cost_per_year": round(sum(_cost(x) for x in rows)),
                              "largest": sorted(rows, key=lambda x: -_cost(x))[:5]}
    body = {"certificates": certs, "assets": assets, "building_energy": building_energy}
    data = json.dumps(strip_nulls(body), default=str)
    detail = "full"
    if len(data) > budget:
        # Over budget: every asset keeps its row and its counts, and the lists go - a count of
        # open work orders is still the fact; which ones is the detail that can be asked for.
        body["assets"] = {n: {"asset": a.get("asset", {}), "summary": a["summary"]} for n, a in assets.items()}
        data, detail = json.dumps(strip_nulls(body), default=str), "summaries"
    truncated = len(data) > budget
    return {"ok": True, "certificates_reaching_something": len(certs), "assets": len(assets),
            "buildings_with_open_anomalies": len(building_energy), "detail": detail, "truncated": truncated,
            "records": data if not truncated else data[:budget] + " ...(truncated)"}


#: Filters a reader pinned from a trace correction (agents/rerun.py), applied to the compiled plan
#: deterministically - the model's planner is not asked to honour them, the plan is edited:
#:   {"exclude_statuses": [...], "period": "last_month", "date_field": "raised_at"}
pinned_filters: ContextVar[dict | None] = ContextVar("ontology_pinned_filters", default=None)


def apply_pinned(onto, plan: dict, pinned: dict | None) -> list[str]:
    """Edit the plan's focus filters as pinned. Each pin is applied only where the focus concept has
    the attribute, so a pin never makes the plan invalid; what was applied is returned as notes."""
    if not pinned:
        return []
    notes: list[str] = []
    focus = plan.get("focus") or {}
    c = onto.concepts.get(focus.get("concept"))
    if c is None:
        return notes
    filters = focus.setdefault("filters", [])

    def has(attr: str) -> bool:
        try:
            c.col(attr)
            return True
        except OntologyError:
            return False

    ex = [str(x) for x in (pinned.get("exclude_statuses") or []) if str(x).strip()]
    if ex and has("status"):
        filters[:] = [f for f in filters if not (isinstance(f, dict) and f.get("attribute") == "status" and f.get("op") == "not_in")]
        filters.append({"attribute": "status", "op": "not_in", "value": ex, "pinned": True})
        notes.append("Pinned by the reader: exclude status " + ", ".join(ex) + ".")
    period = (pinned.get("period") or "").strip() or None
    field = (pinned.get("date_field") or "").strip() or None
    within = [f for f in filters if isinstance(f, dict) and f.get("op") == "within"]
    if field and has(field):
        for f in within:
            if f.get("attribute") != field:
                notes.append("Pinned by the reader: dated by " + field + " instead of " + str(f.get("attribute")) + ".")
                f["attribute"] = field
                f["pinned"] = True
        if not within and period:
            filters.append({"attribute": field, "op": "within", "value": period, "pinned": True})
            within = filters[-1:]
            notes.append("Pinned by the reader: " + field + " within " + period + ".")
    if period:
        for f in within:
            if f.get("value") != period:
                notes.append("Pinned by the reader: period " + period + " instead of " + str(f.get("value")) + ".")
                f["value"] = period
                f["pinned"] = True
        if not within and not field:
            for attr in ("raised_at", "reported_at", "created_at", "expiry_date", "due_date"):
                if has(attr):
                    filters.append({"attribute": attr, "op": "within", "value": period, "pinned": True})
                    notes.append("Pinned by the reader: " + attr + " within " + period + ".")
                    break
    return notes


#: Filters a reader pinned from a trace correction (agents/rerun.py), applied to the compiled plan
#: deterministically - the model's planner is not asked to honour them, the plan is edited:
#:   {"exclude_statuses": [...], "period": "last_month", "date_field": "raised_at"}
pinned_filters: ContextVar[dict | None] = ContextVar("ontology_pinned_filters", default=None)


def apply_pinned(onto, plan: dict, pinned: dict | None) -> list[str]:
    """Edit the plan's focus filters as pinned. Each pin is applied only where the focus concept has
    the attribute, so a pin never makes the plan invalid; what was applied is returned as notes."""
    if not pinned:
        return []
    notes: list[str] = []
    focus = plan.get("focus") or {}
    c = onto.concepts.get(focus.get("concept"))
    if c is None:
        return notes
    filters = focus.setdefault("filters", [])

    def has(attr: str) -> bool:
        try:
            c.col(attr)
            return True
        except OntologyError:
            return False

    ex = [str(x) for x in (pinned.get("exclude_statuses") or []) if str(x).strip()]
    if ex and has("status"):
        filters[:] = [f for f in filters if not (isinstance(f, dict) and f.get("attribute") == "status" and f.get("op") == "not_in")]
        filters.append({"attribute": "status", "op": "not_in", "value": ex, "pinned": True})
        notes.append("Pinned by the reader: exclude status " + ", ".join(ex) + ".")
    period = (pinned.get("period") or "").strip() or None
    field = (pinned.get("date_field") or "").strip() or None
    within = [f for f in filters if isinstance(f, dict) and f.get("op") == "within"]
    if field and has(field):
        for f in within:
            if f.get("attribute") != field:
                notes.append("Pinned by the reader: dated by " + field + " instead of " + str(f.get("attribute")) + ".")
                f["attribute"] = field
                f["pinned"] = True
        if not within and period:
            filters.append({"attribute": field, "op": "within", "value": period, "pinned": True})
            within = filters[-1:]
            notes.append("Pinned by the reader: " + field + " within " + period + ".")
    if period:
        for f in within:
            if f.get("value") != period:
                notes.append("Pinned by the reader: period " + period + " instead of " + str(f.get("value")) + ".")
                f["value"] = period
                f["pinned"] = True
        if not within and not field:
            for attr in ("raised_at", "reported_at", "created_at", "expiry_date", "due_date"):
                if has(attr):
                    filters.append({"attribute": attr, "op": "within", "value": period, "pinned": True})
                    notes.append("Pinned by the reader: " + attr + " within " + period + ".")
                    break
    return notes


#: A question about vendors that are gone, or about the past (12 Oct 2026).
_VENDOR_HISTORY_RE = re.compile(r"\b(delet\w*|retired?|removed|former|ex-|history|historic\w*|past|previous\w*)\b", re.I)


def pin_live_vendors(onto, plan: dict, question: str) -> list[str]:
    """Pin a Vendor focus to live vendors: status not in ['deleted'] (12 Oct 2026).

    A retired vendor keeps its row so past work still names it; 'how many vendors do we have'
    must not count it. Applied by code, like the reader's pins, because the planner is never
    told. Left off when the question is about deleted vendors or history, or the plan already
    asks for finished vendors or filters on status itself."""
    focus = plan.get("focus") or {}
    c = onto.concepts.get(focus.get("concept"))
    if c is None or c.table != "vendors":
        return []
    try:
        c.col("status")
    except OntologyError:
        return []
    if _VENDOR_HISTORY_RE.search(question or ""):
        return []
    if any(s != "open" for s in (focus.get("states") or [])):
        return []
    filters = focus.setdefault("filters", [])
    if any(isinstance(f, dict) and f.get("attribute") == "status" for f in filters):
        return []
    filters.append({"attribute": "status", "op": "not_in", "value": ["deleted"], "pinned": True})
    return ["Deleted vendors are left out."]


async def answer_question(question: str, principal=None, llm=_call_llm) -> dict:
    """The whole pipeline for one question, read inside the caller's scope."""
    if principal is None:
        from ..services.principal import caller_principal
        principal = caller_principal.get()
    try:
        scope_settings(principal)
    except NotAllowed as e:
        return {"ok": False, "error": "Nothing can be read: " + str(e) + "."}
    onto = await get_ontology()
    absent = not_on_record(onto, question)
    if absent:
        return {"ok": True, "found": False, "question": question, "answer_hint": absent, "notes": [], "queries": []}
    plan, attempts = await plan_question(onto, question, llm=llm)
    denominator = per_unit_rate(onto, plan, question)
    grouped = ensure_grouping(onto, plan, question)
    if denominator is not None:
        grouped.append("'Per unit' is a rate: the records are counted per building, and the lettable units "
                       "per building are in per_unit_denominator. Divide one by the other, building by building.")
    grouped.extend(drop_unnamed_places(plan))
    if denominator is not None:
        drop_unnamed_places(denominator)
    grouped.extend((attempts[-1] if attempts else {}).get("repaired") or [])
    grouped.extend(swap_empty_links(onto, plan))
    grouped.extend(apply_pinned(onto, plan, pinned_filters.get()))
    grouped.extend(apply_pinned(onto, plan, pinned_filters.get()))
    grouped.extend(pin_live_vendors(onto, plan, question))
    grouped.extend(names_from_filters(onto, plan))
    async with ScopedReader(principal) as r:
        plan = await add_missing_codes(r, onto, plan, question)
        plan, notes, unresolved = await resolve_plan(r, onto, plan, question=question)
        if unresolved:
            return {"ok": True, "found": False, "question": question,
                    "answer_hint": "Could not find " + ", ".join("'" + u + "'" for u in unresolved)
                                   + " in the records you can see. Ask for the exact code (asset code, work order "
                                     "number, site code) or check the spelling.",
                    "notes": notes, "queries": r.queries}
        notes.extend(grouped)
        notes.extend(await stated_count_notes(r, onto, plan))
        notes.extend(await fill_date_filters(r, onto, plan))
        notes.extend(finished_states_note(onto, plan))
        added =[] if plan.get("aggregate") else (ensure_status_includes(onto, plan)
                                                  + ensure_compliance_includes(onto, plan))
        if added:
            notes.append("Also read, as always for this kind of record: " + ", ".join(added))
        log.info("ontology.plan", focus=plan["focus"]["concept"], match=plan["focus"]["match"],
                 keys=len(plan["focus"].get("keys") or []),
                 constraints=[c["concept"] for c in plan["constraints"]],
                 include=[(i["name"], i["concept"], i["states"]) for i in plan["include"]], added=added)
        errors = validate_plan(onto, plan)
        if errors:
            raise OntologyError("Plan invalid after resolution: " + "; ".join(errors))
        result = await execute_plan(r, onto, plan)
        out = evidence(onto, question, plan, result, notes)
        if denominator is not None:
            denominator, _, missing = await resolve_plan(r, onto, denominator, question=question)
            if not missing and not validate_plan(onto, denominator):
                out["per_unit_denominator"] = (await execute_plan(r, onto, denominator)).get("rows")
        pending = await pending_context(r, onto, plan)
        if pending:
            out["pending"] = pending
            out["answer_rules"] = ANSWER_RULES + PENDING_RULES
        out["queries"] = r.queries
        out["plan_attempts"] = attempts
        return out


@tool
async def answer_from_records(question: str) -> dict:
    """Answer a question about specific records - an asset, building, work order, certificate, vendor,
    meter, PPM visit - and the records linked to them, from SQL compiled from the CAFM ontology.

    USE THIS FIRST for: the status or details of a named or coded record ("status of Lift Asset-4471",
    "what is B-301-CHILLER-101"), lists and counts of records by state ("open work orders at Bishopsgate",
    "blocked certificates and the work they affect"), and "for X, give me its vendor / last PPM / open WOs".
    Pass the user's question as asked, including the building or site they named.

    It resolves names and codes to records (codes exactly, names loosely, then every other kind of record),
    reads only what the caller may see, and returns the matched records, what they are linked to, how the
    question was interpreted, and `answer_rules` for writing the answer. Write the answer from `records`
    following `answer_rules`. If `found` is false, pass `answer_hint` on - do not guess a record.

    Not for: judgements an engine computes (compliance status against a country pack, vendor SLA scores,
    energy benchmarks and anomalies) - hand those to their agent.
    """
    try:
        from .thread_scope import scope_hint
        # A follow-up that names no building or period reads the thread's (agents/thread_scope.py).
        hint = scope_hint()
        # The thread's building is carried into a follow-up that names no place of its own, and
        # only as a fallback: "how many floors in JASMEET" after a Bishopsgate question used to
        # become "... (at Bishopsgate Tower)" and resolve neither (29 Oct 2026).
        if hint and question_needs_scope_hint(question):
            earlier = hint.strip().strip("()")
            question = (question.rstrip(" ?.") + " (earlier in this conversation: " + earlier
                        + "; apply it only if this question names no building or place of its own)")
        # Bounded (2 Nov 2026): a question after a restart waited for the whole ontology build.
        # The build is shielded, so it goes on for the next question.
        build = asyncio.ensure_future(get_ontology())
        build.add_done_callback(lambda t: t.cancelled() or t.exception())
        try:
            await asyncio.wait_for(asyncio.shield(build), timeout=ONTOLOGY_WAIT_S)
        except TimeoutError:
            log.warning("ontology.still_building", waited_s=ONTOLOGY_WAIT_S)
            return {
                "ok": False, "found": False, "still_loading": True,
                "answer_hint": (
                    "The records are still loading after an update; it takes a few minutes. Answer "
                    "from your other tools if they cover the question, and otherwise tell the person "
                    "the records will be readable again in a few minutes - in those words, without "
                    "naming any internal component. Do not guess a record."
                ),
            }
        return await answer_question(question)
    except OntologyError as e:
        return {"ok": False, "error": "Could not plan this question against the ontology: " + str(e)[:800]}
    except Exception as e:  # noqa: BLE001 - a tool must answer, not raise into the agent loop
        log.error("ontology.answer_failed", error=str(e)[:500])
        return {"ok": False, "error": "The record query failed: " + str(e).splitlines()[0][:300]}
