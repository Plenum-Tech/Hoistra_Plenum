"""Who is calling deep-agents, resolved by the service that owns identity.

deep-agents has no users table and no signing key, and should have neither: two services
that can each mint or verify a token are two places a bug can let someone in. So the caller
is resolved by forwarding their Authorization header to operations-intelligence
`GET /api/auth/me`, which reads role, ingestion right and building allocation from the
database on every call — the same answer every other route gets, from the same code.

The result is cached for a short while per token, because a single chat turn can consult
this several times and the answer does not change within a minute. It is NOT cached across
tokens or beyond that, because a company admin withdrawing someone's ingestion right expects
the next upload to be refused, not the one after the cache expires.
"""
from __future__ import annotations

import hashlib
import re
from collections.abc import Iterable
from contextvars import ContextVar
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any
from uuid import UUID

import httpx
import structlog
from fastapi import Header, HTTPException, status

from ..config import settings
from ..http_client import (SCOPE_BUILDING_HEADER, SCOPE_COUNTRY_HEADER, SCOPE_PORTFOLIO_HEADER, caller_scope_building,
                           caller_scope_country, caller_scope_portfolio)
from ..http_client import request as _request

log = structlog.get_logger(__name__)

#: Short, because the read scope rides on the caller: the building selected on the scope bar is
#: saved to the account in operations-intelligence, which deepagents does not see change. Held for a
#: minute, a question asked just after switching building was read for the old one while the page
#: showed the new one (15 Dec 2026 review). Five seconds keeps a burst of calls to one lookup.
_TTL_SECONDS = 5
_cache: dict[str, tuple[float, "Principal"]] = {}


@dataclass(frozen=True)
class Principal:
    user_id: UUID
    email: str
    organization_id: UUID | None
    role: str
    can_ingest: bool
    #: The buildings this caller's READS are held to. None = unrestricted (admin/superadmin).
    #: () = nothing. It is the allocation, narrowed by the selected building and the scope
    #: bar's country when one is set (``read_scoped``) — narrowed, never widened.
    building_ids: tuple[UUID, ...] | None
    buildings: tuple[dict[str, Any], ...] = field(default_factory=tuple)

    #: The pages this caller may open, or None for every page (services/page_access.py).
    #: An empty set is a real answer: held to no page at all.
    pages: "frozenset[str] | None" = None
    #: The access role's key, for wording only; and when the pages last got narrower —
    #: conversation turns made before it are not shown to this caller.
    access_role: "str | None" = None
    access_narrowed_at: "datetime | None" = None
    #: Set when ``building_ids`` was narrowed by the scope bar; ``allocated_ids`` then holds
    #: the allocation as it stands. What a caller may FILE against is the allocation — a view
    #: filter must not stop an administrator ingesting a document for another building.
    read_scoped: bool = False
    allocated_ids: "tuple[UUID, ...] | None" = None

    @property
    def allocation(self) -> "tuple[UUID, ...] | None":
        return self.allocated_ids if self.read_scoped else self.building_ids

    def allows_page(self, page: str) -> bool:
        return self.pages is None or page in self.pages

    @property
    def is_admin(self) -> bool:
        return self.role in ("admin", "superadmin")

    def allows_building(self, building_id: UUID | str | None) -> bool:
        if building_id is None:
            return False
        if self.allocation is None:
            return True
        try:
            return UUID(str(building_id)) in self.allocation
        except (ValueError, TypeError):
            return False


def _unauthorized(error: str, reason: str) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail={"ok": False, "error": error, "reason": reason},
        headers={"WWW-Authenticate": "Bearer"},
    )


#: The pages an administrator can tick for a user (the identity service owns the list:
#: svc-operations-intelligence engines/auth/pages.py).
_PAGES = frozenset({"buildings", "compliance", "energy", "vendors", "ops", "assets"})


def _pages_from(user: dict) -> "frozenset[str] | None":
    """The pages the identity service says this caller holds.

    Absent or null is a caller with every page — and an identity service that predates the
    field. A list is a caller held to those pages; anything in it this service does not know
    is dropped. Any other shape holds nothing: an answer that cannot be read is never read
    as "every page".
    """
    raw = user.get("pages")
    if raw is None:
        return None
    if not isinstance(raw, (list, tuple, set, frozenset)):
        return frozenset()
    return frozenset(str(p).strip().lower() for p in raw if isinstance(p, str)) & _PAGES


def _when(value: Any) -> "datetime | None":
    """An ISO timestamp from the identity service, as an aware datetime; None if unreadable."""
    if not value:
        return None
    try:
        at = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    return at if at.tzinfo else at.replace(tzinfo=timezone.utc)


def _cut(user: dict[str, Any]) -> "datetime | None":
    """When this caller's pages last got narrower. One that is sent but cannot be read is the
    end of time, for a caller held to pages: everything earlier is hidden, rather than nothing."""
    raw = user.get("access_narrowed_at")
    at = _when(raw)
    if at is None and raw and _pages_from(user) is not None:
        return datetime.max.replace(tzinfo=timezone.utc)
    return at


def _from_me(body: dict[str, Any], acting: str | None = None) -> Principal:
    u = body.get("user") or {}
    raw_ids = u.get("building_ids")
    ids: tuple[UUID, ...] | None
    if raw_ids is None:
        ids = None
    else:
        ids = tuple(UUID(str(b)) for b in raw_ids)
    # The read scope the identity service resolved: the selected building and the scope
    # bar's country (X-Scope-Country, forwarded by resolve below), already inside the
    # allocation. null = not narrowed.
    scoped = u.get("scope_building_ids")
    read_ids = ids
    # A superadmin's reads are not narrowed by the bar: the structured-query path reads a superadmin
    # unrestricted (ontology_qa.scope_settings), and one answer half narrowed, half not, mixes
    # countries (15 Dec 2026 review).
    # The exception is a superadmin acting for a company: the identity service then worked the
    # scope out for that company (resolve forwards it), and ontology_qa reads that company's
    # buildings too (15 Dec 2026: viewing a company, the bar narrowed nothing).
    if str(u.get("role") or "") == "superadmin" and not (acting and str(u.get("scope_organization_id") or "") == str(acting)):
        scoped = None
    if scoped is not None:
        held = tuple(UUID(str(b)) for b in scoped)
        read_ids = held if ids is None else tuple(b for b in held if b in ids)
    narrowed = read_ids != ids
    return Principal(
        user_id=UUID(str(u["id"])),
        email=str(u.get("email") or ""),
        organization_id=UUID(str(u["organization_id"])) if u.get("organization_id") else None,
        role=str(u.get("role") or "user"),
        can_ingest=bool(u.get("can_ingest")),
        building_ids=read_ids,
        buildings=tuple(u.get("buildings") or ()),
        pages=_pages_from(u),
        access_role=str(u["access_role"]) if u.get("access_role") else None,
        access_narrowed_at=_cut(u),
        read_scoped=narrowed,
        allocated_ids=ids if narrowed else None,
    )


_COUNTRY_CODE = re.compile(r"^[A-Za-z]{2,3}$")


def scope_portfolio(raw: Any) -> str | None:
    """The scope bar's portfolio as an id, or None for anything that is not one."""
    try:
        return str(UUID(str(raw or "").strip()))
    except (ValueError, TypeError, AttributeError):
        return None


def scope_country(raw: Any) -> str | None:
    """The scope bar's country as a code, or None for anything that is not one."""
    code = str(raw or "").strip()
    return code.upper() if _COUNTRY_CODE.match(code) else None


async def resolve(authorization: str | None, acting: str | None = None) -> Principal:
    """The caller, or 401. Never a guess. ``acting`` is the company a superadmin acts for: the scope
    bar is then worked out for that company (the identity service honours it for a superadmin only)."""
    scheme, _, token = (authorization or "").partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        raise _unauthorized("Send an Authorization: Bearer <token> header.", "missing_token")
    # The country is part of who is asking for what: one token under two scopes is two answers.
    country = scope_country(caller_scope_country.get())
    portfolio = scope_portfolio(caller_scope_portfolio.get())
    building = scope_portfolio(caller_scope_building.get())
    acting = scope_portfolio(acting)
    key = "|".join((hashlib.sha256(token.strip().encode("utf-8")).hexdigest(), country or "", portfolio or "",
                    building or "", acting or ""))
    hit = _cache.get(key)
    now = time.monotonic()
    if hit and hit[0] > now:
        return hit[1]
    try:
        resp = await _request(
            "GET", settings.operations_intelligence_base_url.rstrip("/"), "/api/auth/me",
            service="operations_intelligence", timeout=15.0,
            headers={"Authorization": f"Bearer {token.strip()}",
                     **({SCOPE_COUNTRY_HEADER: country} if country else {}),
                     **({SCOPE_PORTFOLIO_HEADER: portfolio} if portfolio else {}),
                     **({SCOPE_BUILDING_HEADER: building} if building else {}),
                     **({"X-Acting-Organization-Id": acting} if acting else {})}, max_attempts=1,
        )
        body = resp.json()
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code == 401:
            try:
                detail = exc.response.json().get("detail") or {}
            except Exception:  # noqa: BLE001
                detail = {}
            raise _unauthorized(detail.get("error") or "Sign in again.",
                                detail.get("reason") or "invalid_token") from None
        log.error("principal.resolve.upstream_error", status=exc.response.status_code)
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                            detail={"ok": False, "error": "Identity service unavailable.",
                                    "reason": "identity_unavailable"}) from None
    except Exception as exc:  # noqa: BLE001
        log.error("principal.resolve.failed", error=str(exc)[:200])
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                            detail={"ok": False, "error": "Identity service unavailable.",
                                    "reason": "identity_unavailable"}) from None
    principal = _from_me(body, acting)
    _cache[key] = (now + _TTL_SECONDS, principal)
    return principal


async def current_principal(authorization: str | None = Header(default=None)) -> Principal:
    """FastAPI dependency: the signed-in caller."""
    return await resolve(authorization)


async def for_company_in_view(principal: Principal, authorization: str | None, acting: str | None) -> Principal:
    """The caller again, for the company a superadmin is viewing, when the scope bar narrows the
    reads: the first resolve happens before the request names that company, so it was worked out
    for the superadmin's own. Anyone else, or no narrowing, is the caller as resolved."""
    bar = caller_scope_country.get() or caller_scope_portfolio.get() or caller_scope_building.get()
    if principal.role != "superadmin" or not acting or not bar:
        return principal
    return await resolve(authorization, acting=acting)


def forget(authorization: str | None) -> None:
    """Drop a cached principal — after an action that changes what the caller may do."""
    _, _, token = (authorization or "").partition(" ")
    if token.strip():
        # Every scope this token was resolved under: the key is the token's hash and a country.
        mine = hashlib.sha256(token.strip().encode("utf-8")).hexdigest() + "|"
        for key in [k for k in _cache if k.startswith(mine)]:
            _cache.pop(key, None)


# ── the same caller, arriving on a WebSocket ──────────────────────────────────────────
#
# A browser cannot put a header on a socket: the WebSocket constructor takes a URL and a
# list of subprotocols, and nothing else — a gap in the standard, not in the client. So the
# token rides in the handshake's subprotocol list behind a marker: the client offers
# [marker, token] and the server agrees to the marker alone. A query string would also
# carry it, and is where this usually ends up, but a URL is written to every proxy and
# access log on the way and the token is a credential.
#
# What comes back is shaped exactly like the header the POST routes read, so identity,
# caching and scope downstream of it are the same code answering the same way.

#: The name a browser dials with. Changing it breaks every deployed client, so it is pinned
#: by a test that spells it out rather than importing it.
WS_AUTH_SUBPROTOCOL = "hoistra.auth.bearer"


def bearer_from_subprotocols(offered: Iterable[str] | None) -> str | None:
    """The Authorization header value a browser tucked into a WebSocket handshake.

    None when the marker is absent or nothing follows it — an unauthenticated socket, which
    the route refuses rather than serving as if nobody needed to be anybody.
    """
    values = [v for v in (str(x).strip() for x in (offered or [])) if v]
    try:
        marker = values.index(WS_AUTH_SUBPROTOCOL)
    except ValueError:
        return None
    token = values[marker + 1] if marker + 1 < len(values) else ""
    return f"Bearer {token}" if token else None


#: The signed-in caller for the duration of one request, for code that runs SQL directly.
#:
#: The HTTP client already carries the caller's token to operations-intelligence, so every
#: read that goes over HTTP comes back scoped to their buildings. The reads that do NOT go
#: over HTTP — the compliance agent, the UDR agent's generic table read, two fetches in the
#: orchestrator — had no way to know who was asking, and answered for every building. This
#: is set beside caller_authorization at the top of each workflow route, and building_clause
#: below turns it into the same predicate operations-intelligence applies.
caller_principal: ContextVar["Principal | None"] = ContextVar("caller_principal", default=None)

#: Tables a building question can be narrowed on, and the column that names the building.
#: energy_meters and energy_anomalies key the building as building_id (called site_id
#: before Sep 2026; the fallback below still covers a database that has not migrated).
BUILDING_COLUMN: dict[str, str] = {
    "compliance_certificates": "building_id",
    "work_orders": "building_id",
    "assets": "building_id",
    "buildings": "building_id",
    "energy_meters": "building_id",
    "energy_anomalies": "building_id",
    "documents": "building_id",
    "meter_readings": None,           # keyed on meter_id — filtered through energy_meters
}


def building_clause(column: str, *, param: str = "scope_buildings") -> tuple[str, dict]:
    """A SQL fragment and its parameters narrowing a building-keyed query to the caller.

    ("", {}) for an admin or when no caller is set — an unscoped read stays unscoped rather
    than breaking a background job. " AND FALSE" for a user allocated to nothing: a predicate
    that matches no row, never the absence of one, which would match every row — the exact
    failure this exists to remove. The column is chosen by the caller, never by the model.
    """
    p = caller_principal.get()
    if p is None or p.building_ids is None:
        return "", {}
    if not p.building_ids:
        return " AND FALSE", {}
    return f" AND {column} = ANY(CAST(:{param} AS uuid[]))", {param: [str(b) for b in p.building_ids]}


def restrict_rows(rows: list[dict], column: str) -> list[dict]:
    """The same boundary applied after the fact, for a read that came back unfiltered."""
    p = caller_principal.get()
    if p is None or p.building_ids is None:
        return rows
    allowed = {str(b) for b in p.building_ids}
    return [r for r in rows if str(r.get(column) or "") in allowed]


#: The vendors that have any footprint on a set of buildings: a certificate filed for one,
#: a work order raised on one, an invoice verified against one. Vendor tables carry no
#: building of their own, so this is what "the vendors for my buildings" means everywhere a
#: restricted caller asks about vendors. vendor_id is uuid on all three tables.
VENDORS_ON_BUILDINGS_SQL = (
    "(SELECT c.vendor_id FROM plenum_cafm.compliance_certificates c"
    " WHERE c.vendor_id IS NOT NULL AND c.building_id = ANY(CAST(:{p} AS uuid[]))"
    " UNION SELECT w.vendor_id FROM plenum_cafm.work_orders w"
    " WHERE w.vendor_id IS NOT NULL AND w.building_id = ANY(CAST(:{p} AS uuid[]))"
    " UNION SELECT i.vendor_id FROM plenum_cafm.invoices i"
    " WHERE i.vendor_id IS NOT NULL AND i.building_id = ANY(CAST(:{p} AS uuid[])))"
)
#: A building's site key, on a portfolio where sites are keyed by text and buildings link
#: to them by site_id — plus the building id itself, for tables that key the site as the
#: building's uuid (the energy tables here).
SITES_ON_BUILDINGS_SQL = (
    "(SELECT b.site_id FROM plenum_cafm.buildings b"
    " WHERE b.site_id IS NOT NULL AND b.building_id = ANY(CAST(:{p} AS uuid[]))"
    " UNION SELECT u::text FROM unnest(CAST(:{p} AS uuid[])) AS u)"
)
ASSETS_ON_BUILDINGS_SQL = (
    "(SELECT a.id::text FROM plenum_cafm.assets a WHERE a.building_id = ANY(CAST(:{p} AS uuid[])))"
)
METERS_ON_BUILDINGS_SQL = (
    "(SELECT m.id FROM plenum_cafm.energy_meters m WHERE m.building_id = ANY(CAST(:{p} AS uuid[])))"
)

_columns_cache: dict[str, frozenset[str]] = {}
#: The same identifier rule table_customizer applies — a name that fails it never reaches SQL.
_SAFE_IDENT = re.compile(r"^[a-z_][a-z0-9_]{0,63}$")


async def table_columns(session, table_name: str) -> frozenset[str]:
    """The columns plenum_cafm.<table> actually has, from the catalogue, cached per process."""
    if not _SAFE_IDENT.match(table_name or ""):
        return frozenset()
    hit = _columns_cache.get(table_name)
    if hit is not None:
        return hit
    from sqlalchemy import text as _text
    rows = await session.execute(
        _text("SELECT column_name FROM information_schema.columns"
              " WHERE table_schema = 'plenum_cafm' AND table_name = :t"),
        {"t": table_name},
    )
    cols = frozenset(str(r[0]) for r in rows)
    if cols:
        _columns_cache[table_name] = cols
    return cols


async def table_building_clause(session, table_name: str, *, alias: str = "",
                                param: str = "scope_buildings") -> tuple[str, dict]:
    """The caller's building boundary expressed against whatever this table keys on.

    Decided from the table's real columns, never from the request: a building_id column is
    used directly; a vendor table is narrowed to the vendors with a footprint on the caller's
    buildings; sites, assets and meters through their own links; energy tables through the
    site_id that names the building here. A table with none of those carries nothing that
    belongs to a building — reference data — and is read whole. Admins and background jobs
    (no caller) get no clause at all.
    """
    p = caller_principal.get()
    if p is None or p.building_ids is None:
        return "", {}
    if not p.building_ids:
        return " AND FALSE", {}
    params = {param: [str(b) for b in p.building_ids]}
    pre = f"{alias}." if alias else ""
    cols = await table_columns(session, table_name)
    if not cols:
        # Not a table the catalogue knows: nothing can be narrowed, so nothing is read.
        return " AND FALSE", {}
    if "building_id" in cols:
        return f" AND {pre}building_id = ANY(CAST(:{param} AS uuid[]))", params
    if table_name == "vendors":
        return f" AND {pre}id::text IN (SELECT vendor_id::text FROM {VENDORS_ON_BUILDINGS_SQL.format(p=param)} v)", params
    if table_name == "sites":
        return f" AND {pre}id::text IN {SITES_ON_BUILDINGS_SQL.format(p=param)}", params
    if table_name.startswith("energy_") and "site_id" in cols:
        return f" AND {pre}site_id = ANY(CAST(:{param} AS uuid[]))", params
    if "meter_id" in cols:
        return f" AND {pre}meter_id IN {METERS_ON_BUILDINGS_SQL.format(p=param)}", params
    if "vendor_id" in cols:
        return f" AND {pre}vendor_id::text IN (SELECT vendor_id::text FROM {VENDORS_ON_BUILDINGS_SQL.format(p=param)} v)", params
    if "asset_id" in cols:
        return f" AND {pre}asset_id::text IN {ASSETS_ON_BUILDINGS_SQL.format(p=param)}", params
    if "site_id" in cols:
        return f" AND {pre}site_id::text IN {SITES_ON_BUILDINGS_SQL.format(p=param)}", params
    return "", {}


def certificate_clause(alias: str = "c", *, param: str = "scope_buildings") -> tuple[str, dict]:
    """The compliance rule, the same one operations-intelligence applies on its own list:
    a restricted caller sees certificates filed for their buildings, plus vendor
    accreditations — which name no property — and never another building's certificate."""
    p = caller_principal.get()
    if p is None or p.building_ids is None:
        return "", {}
    vendor_only = f"({alias}.building_id IS NULL AND lower({alias}.cert_scope) = 'vendor')"
    if not p.building_ids:
        return f" AND {vendor_only}", {}
    return (f" AND ({alias}.building_id = ANY(CAST(:{param} AS uuid[])) OR {vendor_only})",
            {param: [str(b) for b in p.building_ids]})


async def restrict_records(session, table_name: str, rows: list[dict]) -> tuple[list[dict], str | None]:
    """The same boundary applied to rows another service returned unfiltered.

    Rows are re-checked against the database with the table's own clause rather than
    trusted by their fields, so a table keyed on vendor or asset is narrowed correctly too.
    Returns the rows that pass and, when the whole read had to be refused, why.
    """
    p = caller_principal.get()
    if p is None or p.building_ids is None or not rows:
        return rows, None
    clause, params = await table_building_clause(session, table_name)
    if not clause:
        return rows, None
    if clause.strip() == "AND FALSE":
        return [], "Your account is not allocated to any building, so there is nothing to show."
    cols = await table_columns(session, table_name)
    if "id" not in cols or not all("id" in r for r in rows):
        if all("building_id" in r for r in rows):
            return restrict_rows(rows, "building_id"), None
        return [], f"{table_name} rows cannot be checked against your buildings; ask by building instead."
    from sqlalchemy import text as _text
    ids = [str(r["id"]) for r in rows]
    kept = await session.execute(
        _text(f"SELECT id::text FROM plenum_cafm.{table_name} WHERE id::text = ANY(:ids){clause}"),
        {"ids": ids, **params},
    )
    allowed = {str(k[0]) for k in kept}
    return [r for r in rows if str(r["id"]) in allowed], None
