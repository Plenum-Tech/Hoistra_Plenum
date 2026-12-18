"""The scope bar's three narrowings, applied in one place (15 Dec 2026).

The client sends what the bar holds with its reads: ``X-Scope-Country`` (country_scope.py),
``X-Scope-Portfolio`` (portfolio_scope.py) and ``X-Scope-Building`` (one building's id). Each can
only narrow the caller's buildings; together they intersect. A building that is not the company's,
or a portfolio that is not, narrows to nothing - never to everything.

Used by the request scope (access.bind) and by /api/auth/me, whose ``scope_building_ids`` the other
services read, so every service holds the same reads to the same buildings - including for a
superadmin viewing a company, whose scope is that company's.
"""
from __future__ import annotations

from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from . import country_scope, portfolio_scope

COUNTRY = country_scope.HEADER
PORTFOLIO = portfolio_scope.HEADER
BUILDING = "x-scope-building"


def building_id(raw: Any) -> str | None:
    try:
        return str(UUID(str(raw or "").strip()))
    except (ValueError, TypeError, AttributeError):
        return None


def present(country: Any = None, portfolio: Any = None, building: Any = None) -> bool:
    return bool(country_scope.normalise(country) or portfolio_scope.normalise(portfolio) or building_id(building))


async def narrow(
    session: AsyncSession, *, organization_id: UUID | None, building_ids: tuple[UUID, ...] | None,
    country: Any = None, portfolio: Any = None, building: Any = None,
) -> tuple[UUID, ...] | None:
    held = building_ids
    if country_scope.normalise(country) is not None:
        held = await country_scope.narrow(session, organization_id=organization_id, building_ids=held, country=country)
    if portfolio_scope.normalise(portfolio) is not None:
        held = await portfolio_scope.narrow(session, organization_id=organization_id, building_ids=held, portfolio=portfolio)
    bid = building_id(building)
    if bid is not None:
        from .. import portfolios  # local: a domain engine

        if bid not in await portfolios.company_buildings(session, organization_id):
            return ()
        held = (UUID(bid),) if held is None else tuple(b for b in held if str(b) == bid)
    return held
