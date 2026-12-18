"""Who is asking. This service had no idea, and it reads and writes every table.

svc-udr is the Universal Database Reader: eighteen routes that list every table in
``plenum_cafm``, describe any schema, read, search, create, update and delete rows in a table
named at request time, run a caller-supplied SELECT, and drive all of it from a
natural-language agent. None of them asked for a caller, and nginx routes ``/backend/udr/``
to it from the public internet. Verified before this change: an anonymous
``GET /backend/udr/api/tables/`` returned the full table list.

Identity is not decided here. It is resolved the way cafm-connector-service,
svc-work-order-management and svc-deepagents resolve it — by asking operations-intelligence
``GET /api/auth/me`` with the caller's token. This service holds no signing secret and cannot
disagree with the source of truth about who may see what.

Two gates, because the routes are not alike:

``current_principal`` is attached to every router, so no route can be reached without a token
and none can be added later that forgets to ask.

``require_admin`` is attached to the table and agent routers. Their table is chosen by the
request, so no per-row company filter can be written for them — a predicate needs to know
which column holds the company, and that is only knowable once the table is known. The
honest boundary for "read or write any row of any table, or ask an agent to" is the role.
The saved-spaces and run-history routes are different: they have a fixed shape and a real
``organization_id``, so they are scoped to the caller's company instead of gated by role.

Deep-agents calls these routes on a user's behalf and already forwards that user's bearer
(``http_client.caller_authorization`` is set at the top of each workflow route and attached
to every downstream call), so its UDR tools keep working and now answer as the person who
asked rather than as nobody.
"""
from __future__ import annotations

import hashlib
import uuid
import re
import os
import time
from dataclasses import dataclass, replace
from typing import Any
from uuid import UUID

import httpx
from fastapi import Depends, Header, HTTPException, status

from ..core.logging import get_logger

log = get_logger(__name__)

#: The service that owns identity. Same container on the deployed app, so loopback.
OPS_BASE_URL = os.environ.get(
    "OPERATIONS_INTELLIGENCE_BASE_URL", "http://127.0.0.1:8009"
).rstrip("/")
#: How long a resolved principal is trusted before /me is asked again.
CACHE_TTL_S = float(os.environ.get("PRINCIPAL_CACHE_TTL_SECONDS", "60"))

_cache: dict[str, tuple[float, "Principal"]] = {}

ADMIN_ROLES = ("admin", "superadmin", "owner")
SUPERADMIN_ROLES = ("superadmin", "owner")
#: The access role whose chat reads every register of its buildings (engines/auth/pages.py).
CONSULTANT = "consultant"


@dataclass(frozen=True)
class Principal:
    user_id: UUID
    email: str
    organization_id: UUID | None
    role: str
    #: None = every building in the company. () = allocated to nothing.
    building_ids: tuple[UUID, ...] | None
    #: A superadmin who chose a company to act for (X-Acting-Organization-Id): organization_id
    #: is that company and the reads are scoped to it like an admin's. Found 4 Oct 2026: a
    #: superadmin "acting as Plenum Technologies" asked for outstanding work orders and the
    #: answer carried Northbridge's B-101 jobs, because a superadmin read everything.
    acting: bool = False

    #: The pages this caller may open, or None for every page (services/page_access.py).
    #: An empty set is a real answer: held to no page at all.
    pages: "frozenset[str] | None" = None
    #: The access role the identity service resolved (svc-operations-intelligence
    #: engines/auth/pages.py), or None. Only ``consultant`` changes anything here.
    access_role: "str | None" = None

    def allows_page(self, page: str) -> bool:
        return self.pages is None or page in self.pages

    @property
    def is_admin(self) -> bool:
        return (self.role or "").lower() in ADMIN_ROLES

    @property
    def is_consultant(self) -> bool:
        """A plain user whose data is every page of the buildings they hold (23 Nov 2026).

        Their chat reads through this service, so they get the read routes — scoped to their
        company and buildings like anyone's — and nothing that writes or runs free SQL."""
        return not self.is_admin and (self.access_role or "").strip().lower() == CONSULTANT

    @property
    def is_superadmin(self) -> bool:
        return (self.role or "").lower() in SUPERADMIN_ROLES

    @property
    def unrestricted(self) -> bool:
        """Reads every company: a superadmin who has NOT chosen a company to act for."""
        return self.is_superadmin and not self.acting


def _detail(error: str, reason: str, **extra: Any) -> dict:
    """Both vocabularies at once — operations-intelligence's {error, reason} and this
    service's {code, message} — so one frontend handler covers every service."""
    return {"ok": False, "error": error, "reason": reason, "code": reason,
            "message": error, **extra}


def _unauthorized(error: str, reason: str) -> HTTPException:
    return HTTPException(status_code=status.HTTP_401_UNAUTHORIZED,
                         detail=_detail(error, reason),
                         headers={"WWW-Authenticate": "Bearer"})


def _forbidden(error: str, reason: str, **extra: Any) -> HTTPException:
    return HTTPException(status_code=status.HTTP_403_FORBIDDEN,
                         detail=_detail(error, reason, **extra))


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


def _from_me(payload: dict[str, Any]) -> Principal:
    user = payload.get("user") or {}
    ids = user.get("building_ids")
    building_ids = None if ids is None else tuple(UUID(str(b)) for b in ids)
    # The scope bar's country (X-Scope-Country, forwarded to /me by resolve below) arrives
    # already resolved to buildings, and already inside the allocation: it can only narrow.
    scoped = user.get("scope_building_ids")
    if scoped is not None:
        held = tuple(UUID(str(b)) for b in scoped)
        building_ids = held if building_ids is None else tuple(b for b in held if b in building_ids)
    sel = user.get("selected_building_id")
    selected = UUID(str(sel)) if sel else None
    if selected is not None and (building_ids is None or selected in building_ids):
        building_ids = (selected,)
    return Principal(
        user_id=UUID(str(user["id"])),
        email=str(user.get("email") or ""),
        organization_id=UUID(str(user["organization_id"])) if user.get("organization_id") else None,
        role=str(user.get("platform_role") or user.get("role") or "user"),
        building_ids=building_ids,
        pages=_pages_from(user),
        access_role=str(user["access_role"]).strip().lower() if user.get("access_role") else None,
    )


#: The scope bar's country, as the client sends it. Forwarded to the identity service, which
#: resolves it to the caller's buildings there; a value that is not a country code is dropped.
SCOPE_COUNTRY_HEADER = "X-Scope-Country"
_COUNTRY_CODE = re.compile(r"^[A-Za-z]{2,3}$")


#: The scope bar's portfolio (a portfolio id), forwarded the same way: the identity service holds
#: it to the caller's company and buildings; a value that is not an id is dropped.
SCOPE_PORTFOLIO_HEADER = "X-Scope-Portfolio"


def scope_portfolio(raw: str | None) -> str | None:
    try:
        return str(uuid.UUID(str(raw or "").strip()))
    except (ValueError, TypeError, AttributeError):
        return None


def scope_country(raw: str | None) -> str | None:
    code = str(raw or "").strip()
    return code.upper() if _COUNTRY_CODE.match(code) else None


async def resolve(authorization: str | None, country: str | None = None, portfolio: str | None = None,
                  building: str | None = None, acting: str | None = None) -> Principal:
    scheme, _, token = (authorization or "").partition(" ")
    token = token.strip()
    if scheme.lower() != "bearer" or not token:
        raise _unauthorized("Send an Authorization: Bearer <token> header.", "missing_token")
    country = scope_country(country)
    portfolio = scope_portfolio(portfolio)
    # The scope bar's building, and the company a superadmin is acting for: the identity service
    # works the scope out for that company, not the superadmin's own (15 Dec 2026).
    building = scope_portfolio(building)
    acting = scope_portfolio(acting)
    # The country is part of who is asking for what: one token under two scopes is two answers.
    key = hashlib.sha256("|".join((token, country or "", portfolio or "", building or "", acting or "")).encode("utf-8")).hexdigest()
    hit = _cache.get(key)
    if hit and hit[0] > time.monotonic():
        return hit[1]
    try:
        async with httpx.AsyncClient(base_url=OPS_BASE_URL, timeout=8.0) as client:
            headers = {"Authorization": authorization}
            if country:
                headers[SCOPE_COUNTRY_HEADER] = country
            if portfolio:
                headers[SCOPE_PORTFOLIO_HEADER] = portfolio
            if building:
                headers["X-Scope-Building"] = building
            if acting:
                headers["X-Acting-Organization-Id"] = acting
            resp = await client.get("/api/auth/me", headers=headers)
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=_detail(
            "The identity service is unreachable.", "identity_unavailable",
            detail=str(exc)[:120])) from exc
    if resp.status_code == 401:
        detail = {}
        try:
            detail = (resp.json() or {}).get("detail") or {}
        except ValueError:
            pass
        raise _unauthorized(detail.get("error") or "Sign in again.",
                            detail.get("reason") or "invalid_token")
    if resp.status_code >= 400:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=_detail(
            "The identity service refused the check.", "identity_error"))
    principal = _from_me(resp.json())
    _cache[key] = (time.monotonic() + CACHE_TTL_S, principal)
    return principal


ACTING_HEADER = "X-Acting-Organization-Id"


def acting_as(principal: Principal, acting_organization_id: str | None) -> Principal:
    """The principal narrowed to the company it is acting for, when the header names one.

    A superadmin gets that company (every building in it). Anyone else may only name their own
    company; naming another is refused rather than ignored, so a stale header never reads as a
    silent widening. A malformed id is refused for the same reason.
    """
    if acting_organization_id in (None, ""):
        return principal
    try:
        wanted = UUID(str(acting_organization_id).strip())
    except (ValueError, TypeError):
        raise _forbidden("That is not a company id.", "bad_organization") from None
    if principal.is_superadmin:
        # Every building in it - unless the scope bar narrowed the reads: the identity service
        # worked that out for this company (resolve forwards the acting header), so it is kept.
        return replace(principal, organization_id=wanted, building_ids=principal.building_ids, acting=True)
    if wanted == principal.organization_id:
        return principal
    raise _forbidden(
        "You can only work within your own company.", "wrong_organization",
        your_organization_id=str(principal.organization_id) if principal.organization_id else None,
    )


async def current_principal(authorization: str | None = Header(default=None),
                            x_acting_organization_id: str | None = Header(default=None, alias=ACTING_HEADER),
                            x_scope_country: str | None = Header(default=None),
                            x_scope_portfolio: str | None = Header(default=None),
                            x_scope_building: str | None = Header(default=None)) -> Principal:
    """FastAPI dependency: the signed-in caller, or 401 - acting for the company named, if any."""
    return acting_as(await resolve(authorization, x_scope_country, x_scope_portfolio, x_scope_building,
                                   x_acting_organization_id), x_acting_organization_id)


async def require_admin(principal: Principal = Depends(current_principal)) -> Principal:
    """FastAPI dependency: the caller, if they administer the company — or 403.

    For the routes whose table is named by the request. A company filter cannot be written
    for a query whose table is not known until it arrives, so the gate is the role instead
    of a predicate.
    """
    if not principal.is_admin:
        raise _forbidden(
            "Only an administrator can read and write arbitrary tables through the "
            "Universal Database Reader.", "admin_required", your_role=principal.role,
        )
    return principal


async def require_reader(principal: Principal = Depends(current_principal)) -> Principal:
    """FastAPI dependency: an administrator, or a consultant — or 403, as require_admin.

    For the routes that only read a table the request names, and the catalogue. A consultant
    reads them so their chat can answer about every register of the buildings they hold
    (24 Nov 2026); what they get is narrowed by services/scope.py exactly as an admin's is,
    plus their buildings, and a table nothing can narrow is refused to them in
    database_service. Every other plain user is refused here as before.
    """
    if not (principal.is_admin or principal.is_consultant):
        raise _forbidden(
            "Only an administrator can read and write arbitrary tables through the "
            "Universal Database Reader.", "admin_required", your_role=principal.role,
        )
    return principal


def organization_for(principal: Principal, requested: Any = None) -> UUID | None:
    """The company a request acts in, given the one the client named — if any.

    The caller's own by default. A different one is 403 unless the caller is a superadmin,
    who gets the company they asked for. Without this, an omitted organization_id reached
    the queries as None, which they read as "the rows belonging to nobody" — and a named one
    was simply believed.
    """
    if requested in (None, ""):
        return principal.organization_id
    try:
        wanted = UUID(str(requested))
    except (ValueError, TypeError):
        raise _forbidden("That is not a company id.", "bad_organization") from None
    if wanted == principal.organization_id or principal.is_superadmin:
        return wanted
    raise _forbidden(
        "You can only work within your own company.", "wrong_organization",
        your_organization_id=str(principal.organization_id) if principal.organization_id else None,
    )
