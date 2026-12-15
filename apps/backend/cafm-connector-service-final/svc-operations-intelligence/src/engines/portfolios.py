"""Portfolios: a company's named groups of buildings (15 Dec 2026).

A portfolio is what an owner or a managing agent reports on - "US Residential Fund", "Client A
estate". The scope bar's Portfolio field lists the caller's company's portfolios; picking one
narrows every read to its buildings (engines/auth/portfolio_scope.py), and the chat answers for it.

The records:
  plenum_cafm.portfolios   portfolio_id, name, owner_entity, reporting_currency, organization_id
  plenum_cafm.buildings    portfolio_id - the portfolio a building is in (one, or none)

Both company and building columns come from migrations/zz_portfolios_company.sql. Until both
exist nothing is listed and nothing can be written (`configured` is False): a portfolio without a
company would show to every company. A portfolio is always read and written for one company - the
caller's own, or the company a superadmin acts for - and a building is assigned to it only when
the company holds that building.

Creating, renaming, deleting and assigning are administrator actions, like allocating buildings.
"""
from __future__ import annotations

import re
import time
from typing import Any
from uuid import UUID

import structlog
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

log = structlog.get_logger(__name__)

_CURRENCY = re.compile(r"^[A-Z]{3}$")
MAX_NAME = 120

_columns: tuple[float, bool] | None = None
_COLUMNS_TTL = 60.0


async def configured(session: AsyncSession) -> bool:
    """Whether the company and building columns exist (migrations/zz_portfolios_company.sql)."""
    global _columns
    now = time.monotonic()
    if _columns and _columns[0] > now:
        return _columns[1]
    try:
        async with session.begin_nested():
            n = (await session.execute(text(
                "SELECT count(*) FROM information_schema.columns WHERE table_schema = 'plenum_cafm' AND ("
                " (table_name = 'portfolios' AND column_name = 'organization_id') OR"
                " (table_name = 'buildings' AND column_name = 'portfolio_id'))"))).scalar_one()
        ok = int(n or 0) == 2
    except Exception as exc:  # noqa: BLE001 - unknown is not configured: list nothing
        log.warning("portfolios.columns_unreadable", error=str(exc)[:200])
        ok = False
    _columns = (now + _COLUMNS_TTL, ok)
    return ok


def forget_columns() -> None:
    """Drop the cached column check (tests; a deploy that has just added them)."""
    global _columns
    _columns = None


def _uuid(raw: Any) -> UUID | None:
    try:
        return UUID(str(raw).strip())
    except (ValueError, TypeError, AttributeError):
        return None


def _name(raw: Any) -> str:
    return " ".join(str(raw or "").split())[:MAX_NAME]


def _currency(raw: Any) -> str | None:
    c = str(raw or "").strip().upper()
    return c if _CURRENCY.match(c) else None


async def company_buildings(session: AsyncSession, organization_id: UUID | None) -> set[str]:
    """The company's own buildings (plenum_cafm.buildings.organization_id). No company, no
    buildings: a portfolio is never assembled across companies."""
    if organization_id is None:
        return set()
    try:
        async with session.begin_nested():
            rows = (await session.execute(text(
                "SELECT building_id::text FROM plenum_cafm.buildings WHERE organization_id = :o"),
                {"o": str(organization_id)})).scalars().all()
    except Exception as exc:  # noqa: BLE001 - a failed lookup holds nothing, never everything
        log.warning("portfolios.company_buildings_failed", error=str(exc)[:200])
        return set()
    return {str(r) for r in rows}


async def buildings_in(session: AsyncSession, organization_id: UUID | None, portfolio_id: Any) -> set[str] | None:
    """The buildings in one of the company's portfolios, or None when it is not the company's
    (or portfolios are not set up): the caller then narrows to nothing."""
    pid = _uuid(portfolio_id)
    if pid is None or organization_id is None or not await configured(session):
        return None
    async with session.begin_nested():
        own = (await session.execute(text(
            "SELECT 1 FROM plenum_cafm.portfolios WHERE portfolio_id = :p AND organization_id = :o"),
            {"p": str(pid), "o": str(organization_id)})).first()
        if own is None:
            return None
        rows = (await session.execute(text(
            "SELECT building_id::text FROM plenum_cafm.buildings WHERE portfolio_id = :p AND organization_id = :o"),
            {"p": str(pid), "o": str(organization_id)})).scalars().all()
    return {str(r) for r in rows}


async def list_for(session: AsyncSession, *, organization_id: UUID | None,
                   building_ids: tuple[UUID, ...] | None, can_manage: bool) -> dict[str, Any]:
    """The company's portfolios, each with the buildings in it this caller may see.

    A portfolio none of whose buildings the caller holds is still listed for an administrator (they
    manage it) and left out for anyone else (it would narrow them to nothing)."""
    if organization_id is None or not await configured(session):
        return {"ok": True, "configured": False, "portfolios": [], "can_manage": False, "unassigned": None}
    held = None if building_ids is None else {str(b) for b in building_ids}
    async with session.begin_nested():
        ports = (await session.execute(text(
            "SELECT portfolio_id::text AS id, name, owner_entity, reporting_currency, created_at "
            "FROM plenum_cafm.portfolios WHERE organization_id = :o ORDER BY lower(coalesce(name, '')), created_at"),
            {"o": str(organization_id)})).mappings().all()
        links = (await session.execute(text(
            "SELECT building_id::text AS b, portfolio_id::text AS p FROM plenum_cafm.buildings "
            "WHERE organization_id = :o"), {"o": str(organization_id)})).mappings().all()
    by_port: dict[str, list[str]] = {}
    unassigned = 0
    for row in links:
        if held is not None and row["b"] not in held:
            continue
        if row["p"]:
            by_port.setdefault(row["p"], []).append(row["b"])
        else:
            unassigned += 1
    out = []
    for p in ports:
        bs = sorted(by_port.get(p["id"], []))
        if not bs and not can_manage:
            continue
        out.append({"id": p["id"], "name": p["name"] or "Unnamed portfolio", "owner_entity": p["owner_entity"],
                    "reporting_currency": (p["reporting_currency"] or "").strip() or None,
                    "building_ids": bs, "building_count": len(bs)})
    return {"ok": True, "configured": True, "portfolios": out, "can_manage": can_manage, "unassigned": unassigned}


class PortfolioError(Exception):
    def __init__(self, status: int, error: str, reason: str) -> None:
        super().__init__(error)
        self.status, self.error, self.reason = status, error, reason


async def _require(session: AsyncSession, organization_id: UUID | None) -> None:
    if organization_id is None:
        raise PortfolioError(400, "Choose a company first.", "no_company")
    if not await configured(session):
        raise PortfolioError(409, "Portfolios are not set up on this database yet: the portfolio and "
                                  "building columns have not been added.", "not_configured")


async def _own(session: AsyncSession, organization_id: UUID, portfolio_id: Any) -> UUID:
    pid = _uuid(portfolio_id)
    if pid is None:
        raise PortfolioError(404, "No such portfolio.", "not_found")
    async with session.begin_nested():
        row = (await session.execute(text(
            "SELECT 1 FROM plenum_cafm.portfolios WHERE portfolio_id = :p AND organization_id = :o"),
            {"p": str(pid), "o": str(organization_id)})).first()
    if row is None:
        raise PortfolioError(404, "No such portfolio.", "not_found")
    return pid


async def create(session: AsyncSession, *, organization_id: UUID | None, name: Any,
                 owner_entity: Any = None, reporting_currency: Any = None) -> dict[str, Any]:
    await _require(session, organization_id)
    nm = _name(name)
    if not nm:
        raise PortfolioError(400, "A portfolio needs a name.", "name_required")
    cur = _currency(reporting_currency) if reporting_currency not in (None, "") else None
    if reporting_currency not in (None, "") and cur is None:
        raise PortfolioError(400, "The reporting currency is a three-letter code, such as USD.", "bad_currency")
    async with session.begin_nested():
        dup = (await session.execute(text(
            "SELECT 1 FROM plenum_cafm.portfolios WHERE organization_id = :o AND lower(name) = lower(:n)"),
            {"o": str(organization_id), "n": nm})).first()
        if dup is not None:
            raise PortfolioError(409, f"A portfolio called {nm} already exists.", "name_taken")
        pid = (await session.execute(text(
            "INSERT INTO plenum_cafm.portfolios (name, owner_entity, reporting_currency, organization_id) "
            "VALUES (:n, :e, :c, :o) RETURNING portfolio_id::text"),
            {"n": nm, "e": _name(owner_entity) or None, "c": cur, "o": str(organization_id)})).scalar_one()
    await session.commit()
    return {"ok": True, "id": pid, "name": nm}


async def update(session: AsyncSession, *, organization_id: UUID | None, portfolio_id: Any,
                 fields: dict[str, Any]) -> dict[str, Any]:
    await _require(session, organization_id)
    pid = await _own(session, organization_id, portfolio_id)
    sets: dict[str, Any] = {}
    if "name" in fields:
        nm = _name(fields.get("name"))
        if not nm:
            raise PortfolioError(400, "A portfolio needs a name.", "name_required")
        sets["name"] = nm
    if "owner_entity" in fields:
        sets["owner_entity"] = _name(fields.get("owner_entity")) or None
    if "reporting_currency" in fields:
        raw = fields.get("reporting_currency")
        cur = _currency(raw) if raw not in (None, "") else None
        if raw not in (None, "") and cur is None:
            raise PortfolioError(400, "The reporting currency is a three-letter code, such as USD.", "bad_currency")
        sets["reporting_currency"] = cur
    if not sets:
        return {"ok": True, "id": str(pid), "changed": []}
    async with session.begin_nested():
        if "name" in sets:
            dup = (await session.execute(text(
                "SELECT 1 FROM plenum_cafm.portfolios WHERE organization_id = :o AND lower(name) = lower(:n) "
                "AND portfolio_id <> :p"), {"o": str(organization_id), "n": sets["name"], "p": str(pid)})).first()
            if dup is not None:
                raise PortfolioError(409, f"A portfolio called {sets['name']} already exists.", "name_taken")
        assignments = ", ".join(f"{k} = :{k}" for k in sets)  # keys are the fixed names above
        await session.execute(text(f"UPDATE plenum_cafm.portfolios SET {assignments} WHERE portfolio_id = :p"),
                              {**sets, "p": str(pid)})
    await session.commit()
    return {"ok": True, "id": str(pid), "changed": sorted(sets)}


async def delete(session: AsyncSession, *, organization_id: UUID | None, portfolio_id: Any) -> dict[str, Any]:
    """The portfolio goes; its buildings stay, in no portfolio."""
    await _require(session, organization_id)
    pid = await _own(session, organization_id, portfolio_id)
    async with session.begin_nested():
        freed = (await session.execute(text(
            "UPDATE plenum_cafm.buildings SET portfolio_id = NULL WHERE portfolio_id = :p AND organization_id = :o"),
            {"p": str(pid), "o": str(organization_id)})).rowcount
        await session.execute(text("DELETE FROM plenum_cafm.portfolios WHERE portfolio_id = :p AND organization_id = :o"),
                              {"p": str(pid), "o": str(organization_id)})
    await session.commit()
    return {"ok": True, "id": str(pid), "buildings_freed": int(freed or 0)}


async def set_buildings(session: AsyncSession, *, organization_id: UUID | None, portfolio_id: Any,
                        building_ids: list[Any]) -> dict[str, Any]:
    """The portfolio's buildings become exactly these. A building moves out of the portfolio it was
    in (a building is in one); one this portfolio held that is not listed is left in none. A
    building the company does not hold is refused, and nothing is changed."""
    await _require(session, organization_id)
    pid = await _own(session, organization_id, portfolio_id)
    want: list[str] = []
    for raw in building_ids or []:
        b = _uuid(raw)
        if b is None:
            raise PortfolioError(400, f"{raw} is not a building id.", "bad_building")
        if str(b) not in want:
            want.append(str(b))
    mine = await company_buildings(session, organization_id)
    foreign = [b for b in want if b not in mine]
    if foreign:
        raise PortfolioError(403, "Only your company's own buildings can be put in its portfolio.", "not_company_building")
    async with session.begin_nested():
        removed = (await session.execute(text(
            "UPDATE plenum_cafm.buildings SET portfolio_id = NULL WHERE portfolio_id = :p AND organization_id = :o "
            "AND NOT (building_id::text = ANY(:keep))"),
            {"p": str(pid), "o": str(organization_id), "keep": want})).rowcount
        added = 0
        if want:
            added = (await session.execute(text(
                "UPDATE plenum_cafm.buildings SET portfolio_id = :p WHERE organization_id = :o "
                "AND building_id::text = ANY(:keep) AND portfolio_id IS DISTINCT FROM :p"),
                {"p": str(pid), "o": str(organization_id), "keep": want})).rowcount
    await session.commit()
    return {"ok": True, "id": str(pid), "building_count": len(want), "added": int(added or 0), "removed": int(removed or 0)}
