"""Three maintenance reads for the engines and the planner (4 Dec 2026).

Each is one scoped aggregate in svc-operations-intelligence (engines/maintenance_reads.py). A property
tester's questions - average work-order completion time, the share of work orders by category, the
planned maintenance schedule done vs pending, inefficient equipment against missed planned visits,
expired warranties - came back "not available" although the records held the answers: the only tools
were capped row listings and a document search. These answer them in one call each.
"""
from __future__ import annotations

from typing import Any

import structlog
from langchain_core.tools import tool

from ..config import settings
from ..http_client import request as _request
from .thread_scope import active_scope, parse_period, scope_building, scope_period_bounds

log = structlog.get_logger(__name__)

_SERVICE = "operations_intelligence"
_TIMEOUT = 60.0


async def _call(path: str, what: str, building_name: str | None, building_id: str | None,
                period: str | None, *, use_period: bool = True) -> dict:
    from .energy_intelligence_agent import _resolve_building

    if not (building_name or building_id):
        building_name, building_id = scope_building()
    params: dict[str, Any] = {}
    if building_name or building_id:
        bid, problem = await _resolve_building(building_name, building_id)
        if problem:
            return problem
        params["building_id"] = bid
    if use_period:
        # The planner writes keys ("last_90_days"); the period parser reads words ("last 90 days").
        bounds = parse_period(period.replace("_", " ")) if period else None
        if bounds:
            params["period_from"], params["period_to"] = bounds["from"], bounds["to"]
        elif not period:
            f, to = scope_period_bounds()
            if f and to:
                params["period_from"], params["period_to"] = f, to
    try:
        resp = await _request("GET", settings.operations_intelligence_base_url.rstrip("/"), path,
                              service=_SERVICE, timeout=_TIMEOUT, params=params)
        body = resp.json()
    except Exception as exc:  # noqa: BLE001 - a tool answers, it does not raise into the agent loop
        log.error("maintenance_reads.failed", read=what, error=str(exc)[:300])
        return {"ok": False, "error": f"The {what} read failed: " + str(exc).splitlines()[0][:300]}
    if isinstance(body, dict):
        body["scope"] = {"building": building_name or building_id or "all your buildings",
                         "period": period or ((active_scope.get() or {}).get("period") or {}).get("label")
                         or ("the last 12 months" if use_period else "today")}
    return body


@tool
async def work_order_turnaround(building_name: str | None = None, building_id: str | None = None,
                                period: str | None = None) -> dict:
    """How long work orders take to complete, and how they split by type and equipment category, in one read.

    USE THIS for "average work order completion time", "completion time by category / type", "how long do
    jobs take", "what percentage of work orders / open work orders is each category", "how many work orders
    are completed each day", "turnaround", "time to close". Returns `totals` (average, median and 90th
    percentile hours from reported to completed), `by_type` (reactive, planned, inspection...),
    `by_equipment_category` (HVAC, lighting, lifts...), `by_building` - each with its share of all and of
    open work orders - `completions_per_day` and `answer_rules`. Never page through list_work_orders to
    count or average.

    Name the building to narrow it (all the caller's buildings otherwise); `period` (last_month, this_year,
    last_90_days, 'September 2026') bounds when the jobs were reported - a year back by default.
    """
    return await _call("/api/work-orders/turnaround", "work-order turnaround", building_name, building_id, period)


@tool
async def ppm_schedule(building_name: str | None = None, building_id: str | None = None,
                       period: str | None = None) -> dict:
    """The planned (preventive) maintenance schedule - completed vs pending, overdue, missed, deferred - and
    inefficient equipment set against its missed visits, in one read.

    USE THIS for "preventive / preventative / planned maintenance schedule", "PPM completed vs pending",
    "which planned visits were missed or deferred", "what maintenance is due next", "PPM completion rate",
    and "is inefficient equipment linked to missed preventive maintenance". Returns `totals`, `by_building`,
    `by_month`, `due_next_30_days`, `missed_overdue_deferred`, `inefficient_vs_missed` (assets with an
    energy anomaly, their missed, deferred, overdue or late visits, and the same rate across all visited
    assets for comparison) and `answer_rules`.

    Name the building to narrow it; `period` bounds the scheduled dates (a year back to a year ahead by default).
    """
    return await _call("/api/maintenance/ppm-schedule", "planned maintenance", building_name, building_id, period)


@tool
async def warranty_schedule(building_name: str | None = None, building_id: str | None = None) -> dict:
    """Equipment warranties from the asset register: how many assets carry a warranty date, which have
    expired (with the month) and which expire within a year.

    USE THIS for "which equipment warranties have expired", "warranty expiration schedule", "what is still
    under warranty", "warranties expiring soon". Returns `coverage` (assets, with a warranty date, expired,
    expiring), `by_building`, `expired`, `expiring_within_12_months`, `by_expiry_month` and `answer_rules`.
    When no asset carries a warranty date it says so - answer that the dates are not recorded, never that
    nothing has expired. What a warranty COVERS is in its document (search_documents).
    """
    return await _call("/api/assets/warranties", "warranty", building_name, building_id, None, use_period=False)


MAINTENANCE_AGGREGATE_TOOLS = [work_order_turnaround, ppm_schedule, warranty_schedule]
