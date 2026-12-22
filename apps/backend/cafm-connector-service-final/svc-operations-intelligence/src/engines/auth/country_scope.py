"""The scope bar's Country: which of a company's buildings are in one country.

The client's scope bar (Home restructure, 14 Dec 2026) sends ``X-Scope-Country`` with a
request, and the caller's reads narrow to their buildings in that country. The header can only
narrow: the answer here is intersected with what the caller already holds, a country they have
no building in is the empty scope (never "everything"), and a header that is not a country code
is ignored.

A building's country is read exactly the way the Buildings list reads it
(``energy.buildings.list_buildings``, the row's ``country_code`` and then ``country``), because
that list is what the bar counted its "United States · 6 buildings" from. Resolving it a second
way here would let the bar and the pages disagree about one building. The list is the heavy
read of this service, so the map is kept per company for a minute.
"""
from __future__ import annotations

import re
import time
from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

#: The header a client sends. Lower-case here; HTTP header names are case-blind.
HEADER = "x-scope-country"

_CODE = re.compile(r"^[A-Za-z]{2,3}$")
#: The same folding the client applies (complianceLive.js normCountry), so "UK" on the bar
#: matches a row stored as GB, and "AE" one stored as UAE.
_FOLD = {"GB": "UK", "GBR": "UK", "UAE": "AE", "ARE": "AE", "USA": "US", "SGP": "SG", "AUS": "AU"}

_TTL_SECONDS = 60.0
_cache: dict[str, tuple[float, dict[str, str]]] = {}


def normalise(raw: Any) -> str | None:
    """A country code as the scope bar spells it, or None for anything that is not one."""
    code = str(raw or "").strip()
    if not _CODE.match(code):
        return None
    code = code.upper()
    # The bar's "All countries" is the absence of a country, whoever sends it.
    if code == "ALL":
        return None
    return _FOLD.get(code, code)


def country_of(row: dict[str, Any]) -> str | None:
    return normalise(row.get("country_code")) or normalise(row.get("country"))


async def _countries(session: AsyncSession, organization_id: UUID | None) -> dict[str, str]:
    key = str(organization_id or "")
    hit = _cache.get(key)
    now = time.monotonic()
    if hit and hit[0] > now:
        return hit[1]
    from ..energy import buildings as bld_svc  # local: energy imports the auth package

    out = await bld_svc.list_buildings(session, organization_id=organization_id, limit=5000)
    found: dict[str, str] = {}
    for row in out.get("buildings") or []:
        bid, cc = str(row.get("building_id") or "").strip(), country_of(row)
        if bid and cc:
            found[bid] = cc
    _cache[key] = (now + _TTL_SECONDS, found)
    return found


async def narrow(
    session: AsyncSession, *, organization_id: UUID | None,
    building_ids: tuple[UUID, ...] | None, country: Any,
) -> tuple[UUID, ...] | None:
    """``building_ids`` held to one country. Unchanged when ``country`` is not a code.

    ``None`` in (unrestricted within the company) comes back as the company's buildings in
    that country; a tuple comes back as the part of it in that country. Either can be empty.
    """
    code = normalise(country)
    if code is None:
        return building_ids
    by_building = await _countries(session, organization_id)
    there = {b for b, cc in by_building.items() if cc == code}
    if building_ids is None:
        out = []
        for b in sorted(there):
            try:
                out.append(UUID(b))
            except ValueError:
                continue
        return tuple(out)
    return tuple(b for b in building_ids if str(b) in there)
