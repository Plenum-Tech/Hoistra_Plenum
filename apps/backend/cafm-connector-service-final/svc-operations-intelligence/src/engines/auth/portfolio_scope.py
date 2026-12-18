"""The scope bar's Portfolio: one of the company's portfolios narrows the caller's reads.

The client sends ``X-Scope-Portfolio`` (a portfolio id) with its reads, as it sends the country
(country_scope.py). It can only narrow: the portfolio's buildings are intersected with what the
caller already holds, a portfolio that is not their company's - or a database without portfolios -
is the empty scope (never "everything"), and a value that is not a portfolio id is ignored. It
narrows reads only; the client never sends it on a write.
"""
from __future__ import annotations

import time
from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

HEADER = "x-scope-portfolio"

_TTL_SECONDS = 30.0
_cache: dict[tuple[str, str], tuple[float, set[str] | None]] = {}


def normalise(raw: Any) -> str | None:
    """A portfolio id, or None for anything that is not one ("all" is no portfolio)."""
    try:
        return str(UUID(str(raw or "").strip()))
    except (ValueError, TypeError, AttributeError):
        return None


def forget(organization_id: UUID | None = None) -> None:
    """Drop what is cached for a company after its portfolios change (all companies when None)."""
    if organization_id is None:
        _cache.clear()
        return
    for key in [k for k in _cache if k[0] == str(organization_id)]:
        _cache.pop(key, None)


async def _members(session: AsyncSession, organization_id: UUID | None, pid: str) -> set[str] | None:
    key = (str(organization_id or ""), pid)
    hit = _cache.get(key)
    now = time.monotonic()
    if hit and hit[0] > now:
        return hit[1]
    from .. import portfolios  # local: portfolios is a domain engine

    found = await portfolios.buildings_in(session, organization_id, pid)
    _cache[key] = (now + _TTL_SECONDS, found)
    return found


async def narrow(
    session: AsyncSession, *, organization_id: UUID | None,
    building_ids: tuple[UUID, ...] | None, portfolio: Any,
) -> tuple[UUID, ...] | None:
    """``building_ids`` held to one portfolio. Unchanged when ``portfolio`` is not an id."""
    pid = normalise(portfolio)
    if pid is None:
        return building_ids
    members = await _members(session, organization_id, pid)
    if not members:
        return ()
    if building_ids is None:
        out = []
        for b in sorted(members):
            try:
                out.append(UUID(b))
            except ValueError:
                continue
        return tuple(out)
    return tuple(b for b in building_ids if str(b) in members)
