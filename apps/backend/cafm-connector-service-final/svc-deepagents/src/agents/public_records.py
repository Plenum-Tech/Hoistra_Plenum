"""A building's public records - New York City's and Washington DC's registers, read live from their open data (4 Dec 2026).

svc-operations-intelligence keeps the latest read of each register per building
(engines/public_records/service.py, one adapter per city) and reads them again when they are a day old.
This tool is how the engines and the planner reach them: New York's violations, facade inspections,
Local Law 84, ACRIS and assessment; DC's benchmarking, BEPS, tax extract, sales and permits.
"""
from __future__ import annotations

from typing import Any

import structlog
from langchain_core.tools import tool

from ..config import settings
from ..http_client import request as _request
from .thread_scope import scope_building

log = structlog.get_logger(__name__)

_SERVICE = "operations_intelligence"
_TIMEOUT = 90.0
SOURCES = ("dob_violations", "ecb_violations", "hpd_violations", "facades", "ll84", "acris", "dof_assessment",
           "dc_benchmarking", "dc_beps", "dc_tax", "dc_sales", "dc_permits")


@tool
async def building_public_records(building_name: str | None = None, building_id: str | None = None,
                                  sources: list[str] | None = None) -> dict:
    """A building's PUBLIC RECORDS from its city's open data - New York City or Washington DC - in one call.

    USE THIS for a NEW YORK building's "building violations" (Department of Buildings, ECB/OATH, HPD), "facade
    inspection" / "Local Law 11" / "FISP", "Local Law 84" benchmarking and its deadline, "ownership chain" /
    "deeds" / "recorded mortgages" (ACRIS), "assessed / market value" (Department of Finance); and for a
    WASHINGTON DC building's "energy benchmarking", "BEPS" / "Building Energy Performance Standards" (meets or
    not, pathway), "property tax" / "assessment" / "tax balance" / "owner" (the tax extract), "sales", and
    "building permits". Also "local compliance due" for either city. `sources` narrows to some of:
    dob_violations, ecb_violations, hpd_violations, facades, ll84, acris, dof_assessment (New York);
    dc_benchmarking, dc_beps, dc_tax, dc_sales, dc_permits (DC).

    Returns `city`, per source a `summary`, the `records` behind it and when it was read, plus `answer_rules`.
    A building not linked to a city record returns identified=false: say so - an administrator links it by its
    address. DC publishes no building violations or deeds; mortgages carry lender and amount only; a city's
    market value or assessment is not a valuation.
    """
    from .energy_intelligence_agent import _resolve_building

    if not (building_name or building_id):
        building_name, building_id = scope_building()
    if not (building_name or building_id):
        return {"ok": False, "error": "Name the building whose public records to read."}
    bid, problem = await _resolve_building(building_name, building_id)
    if problem:
        return problem
    try:
        resp = await _request("GET", settings.operations_intelligence_base_url.rstrip("/"),
                              f"/api/public-records/buildings/{bid}", service=_SERVICE, timeout=_TIMEOUT,
                              params={"refresh_if_older_hours": 24})
        body: Any = resp.json()
    except Exception as exc:  # noqa: BLE001 - a tool answers, it does not raise into the agent loop
        log.error("building_public_records.failed", error=str(exc)[:300])
        return {"ok": False, "error": "The public-records read failed: " + str(exc).splitlines()[0][:300]}
    if isinstance(body, dict) and sources and isinstance(body.get("sources"), dict):
        wanted = {s for s in sources if s in SOURCES}
        if wanted:
            body["sources"] = {k: v for k, v in body["sources"].items() if k in wanted}
    if isinstance(body, dict):
        body["building"] = building_name or building_id
    return body
