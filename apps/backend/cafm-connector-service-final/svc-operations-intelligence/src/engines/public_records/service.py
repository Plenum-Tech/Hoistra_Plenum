"""A building's public records, whichever city holds them (4 Dec 2026).

Each jurisdiction is an adapter with the same shape - `find` (address or parcel -> identifiers),
`fetch_all` (identifiers -> one result per register), SOURCES, SOURCE_LABELS, ANSWER_RULES:

    nyc   New York City   nyc_open_data.py   BBL + BIN   NYC Open Data (Socrata)
    dc    Washington DC   dc_open_data.py    SSL         Open Data DC (ArcGIS)

This module stores the identifiers (plenum_cafm.building_public_ids), keeps the latest good read of each
register (plenum_cafm.building_public_records) and reads them back, refreshing what is older than the
caller allows. A register that fails keeps its last good read and says it could not be refreshed.
"""
from __future__ import annotations

import json
import re
from datetime import date, datetime, timezone
from typing import Any
from uuid import UUID

import httpx
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from . import dc_open_data as dc
from . import nyc_open_data as nyc

ADAPTERS = {"nyc": nyc, "dc": dc}
NAMES = {"nyc": "New York City", "dc": "Washington DC"}
_TIMEOUT = 45.0


class PublicRecordsError(Exception):
    pass


def guess_jurisdiction(address: str | None) -> str | None:
    """From an address: DC addresses name Washington or DC, or end in a quadrant (NW, NE, SW, SE)."""
    a = f" {str(address or '').upper()} "
    if re.search(r"\b(WASHINGTON|D\.?C\.?)\b", a) or re.search(r"\s(NW|NE|SW|SE)\s*(,|$|\s)", a):
        if not re.search(r"\b(NEW YORK|NY|BROOKLYN|BRONX|QUEENS|STATEN ISLAND|MANHATTAN)\b", a):
            return "dc"
    if re.search(r"\b(NEW YORK|NY|NYC|BROOKLYN|BRONX|QUEENS|STATEN ISLAND|MANHATTAN)\b", a):
        return "nyc"
    return None


async def _ids(session: AsyncSession, building_id: UUID) -> dict[str, Any] | None:
    row = (await session.execute(text(
        "SELECT jurisdiction, parcel_id, bbl, bin, address, borough, matched_label, updated_at "
        "FROM plenum_cafm.building_public_ids WHERE building_id = :b"), {"b": building_id})).mappings().first()
    return dict(row) if row else None


async def identify(session: AsyncSession, *, organization_id: UUID | None, building_id: UUID,
                   jurisdiction: str | None = None, address: str | None = None, parcel_id: str | None = None,
                   bin_: str | None = None, actor: str | None = None) -> dict[str, Any]:
    """Link a building to its city record: by address, or by parcel number (NYC BBL, DC SSL)."""
    j = (jurisdiction or guess_jurisdiction(address) or ("nyc" if parcel_id and parcel_id.isdigit() else None) or "").lower()
    if j not in ADAPTERS:
        return {"ok": False, "reason": "no_jurisdiction",
                "error": "Say which city the building is in (New York City or Washington DC), or give its full address."}
    if not (address or parcel_id):
        return {"ok": False, "reason": "no_address", "error": "Give the building's address, or its parcel number."}
    async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
        try:
            if j == "nyc":
                found = await nyc.find(client, address=None if parcel_id else address, bbl=parcel_id, bin_=bin_)
            else:
                found = await dc.find(client, address=None if parcel_id else address, ssl=parcel_id)
        except (nyc.PublicRecordsError, dc.PublicRecordsError) as exc:
            raise PublicRecordsError(str(exc)) from None
    if not found or not found.get("parcel_id"):
        return {"ok": False, "reason": "no_match",
                "error": f"{NAMES[j]}'s address register found no lot for {address or parcel_id!r}."}
    await session.execute(text("""
        INSERT INTO plenum_cafm.building_public_ids
               (building_id, organization_id, jurisdiction, parcel_id, bbl, bin, address, borough, latitude, longitude,
                matched_from, matched_label, updated_by)
        VALUES (:b, CAST(:o AS uuid), :j, :pid, :bbl, :bin, :addr, :boro, :lat, :lon, :mf, :ml, :by)
        ON CONFLICT (building_id) DO UPDATE SET
               jurisdiction = EXCLUDED.jurisdiction, parcel_id = EXCLUDED.parcel_id, bbl = EXCLUDED.bbl,
               bin = EXCLUDED.bin, address = EXCLUDED.address, borough = EXCLUDED.borough,
               latitude = EXCLUDED.latitude, longitude = EXCLUDED.longitude, matched_from = EXCLUDED.matched_from,
               matched_label = EXCLUDED.matched_label, updated_by = EXCLUDED.updated_by, updated_at = now()"""),
        {"b": building_id, "o": str(organization_id) if organization_id else None, "j": j,
         "pid": found["parcel_id"], "bbl": found.get("bbl"), "bin": found.get("bin"),
         "addr": address or found.get("label"), "boro": found.get("borough") or found.get("ward"),
         "lat": found.get("latitude"), "lon": found.get("longitude"), "mf": found.get("matched_from"),
         "ml": found.get("label"), "by": actor})
    # A building that moved city keeps nothing of the old one's registers.
    await session.execute(text(
        "DELETE FROM plenum_cafm.building_public_records WHERE building_id = :b AND NOT (source = ANY(:keep))"),
        {"b": building_id, "keep": list(ADAPTERS[j].SOURCES)})
    return {"ok": True, "jurisdiction": j, "city": NAMES[j], "parcel_id": found["parcel_id"], "bin": found.get("bin"),
            "matched": found.get("label"), "matched_from": found.get("matched_from")}


async def refresh(session: AsyncSession, *, organization_id: UUID | None, building_id: UUID,
                  today: date | None = None) -> dict[str, Any]:
    ids = await _ids(session, building_id)
    if not ids or not (ids.get("parcel_id") or ids.get("bbl")):
        return {"ok": False, "reason": "not_identified",
                "error": "This building is not linked to a city record yet: identify it by its address first."}
    j = ids.get("jurisdiction") or "nyc"
    adapter = ADAPTERS[j]
    ids = {**ids, "parcel_id": ids.get("parcel_id") or ids.get("bbl"), "bbl": ids.get("bbl") or ids.get("parcel_id")}
    results = await adapter.fetch_all(ids, today or date.today())
    out = {}
    for src, body, err in results:
        await session.execute(text("""
            INSERT INTO plenum_cafm.building_public_records (building_id, source, organization_id, ok, error, summary, records, fetched_at)
            VALUES (:b, :s, CAST(:o AS uuid), :ok, :err, CAST(:sum AS jsonb), CAST(:rec AS jsonb), now())
            ON CONFLICT (building_id, source) DO UPDATE SET ok = EXCLUDED.ok, error = EXCLUDED.error,
                   summary = CASE WHEN EXCLUDED.ok THEN EXCLUDED.summary ELSE plenum_cafm.building_public_records.summary END,
                   records = CASE WHEN EXCLUDED.ok THEN EXCLUDED.records ELSE plenum_cafm.building_public_records.records END,
                   fetched_at = CASE WHEN EXCLUDED.ok THEN now() ELSE plenum_cafm.building_public_records.fetched_at END,
                   organization_id = EXCLUDED.organization_id"""),
            {"b": building_id, "s": src, "o": str(organization_id) if organization_id else None, "ok": err is None,
             "err": err, "sum": json.dumps((body or {}).get("summary") or {k: v for k, v in (body or {}).items() if k != "records"}, default=str),
             "rec": json.dumps((body or {}).get("records") or [], default=str)})
        out[src] = "ok" if err is None else "failed: " + err
    return {"ok": True, "jurisdiction": j, "parcel_id": ids["parcel_id"], "sources": out}


async def read(session: AsyncSession, *, organization_id: UUID | None, building_id: UUID,
               refresh_if_older_hours: float | None = None, include_records: bool = True) -> dict[str, Any]:
    ids = await _ids(session, building_id)
    if not ids:
        return {"ok": True, "identified": False, "building_id": str(building_id),
                "answer_rules": ["This building is not linked to a city record (New York City or Washington DC are "
                                 "supported), so no public register can be read for it. Say so, and that an "
                                 "administrator can link it by its address."]}
    j = ids.get("jurisdiction") or "nyc"
    adapter = ADAPTERS[j]

    async def rows() -> list[dict[str, Any]]:
        return [dict(r) for r in (await session.execute(text(
            "SELECT source, ok, error, summary, records, fetched_at FROM plenum_cafm.building_public_records "
            "WHERE building_id = :b"), {"b": building_id})).mappings().all() if r["source"] in adapter.SOURCES]

    got = await rows()
    now = datetime.now(timezone.utc)
    stale = refresh_if_older_hours is not None and (
        len(got) < len(adapter.SOURCES)
        or any((now - r["fetched_at"]).total_seconds() > refresh_if_older_hours * 3600 for r in got))
    refreshed = None
    if stale:
        refreshed = await refresh(session, organization_id=organization_id, building_id=building_id)
        got = await rows()
    sources = {r["source"]: {"label": adapter.SOURCE_LABELS.get(r["source"], r["source"]), "ok": r["ok"],
                             "error": r["error"], "read_at": r["fetched_at"].isoformat() if r["fetched_at"] else None,
                             "summary": r["summary"], **({"records": r["records"]} if include_records else {})}
               for r in got}
    return {"ok": True, "identified": True, "building_id": str(building_id), "jurisdiction": j, "city": NAMES[j],
            "parcel_id": ids.get("parcel_id") or ids.get("bbl"), "bbl": ids.get("bbl"), "bin": ids.get("bin"),
            "borough_or_ward": ids.get("borough"), "address": ids.get("matched_label") or ids.get("address"),
            "refreshed_now": bool(refreshed and refreshed.get("ok")), "sources": sources,
            "answer_rules": [*adapter.ANSWER_RULES,
                             "A source that failed keeps its last good read; say it could not be refreshed."]}
