"""Three maintenance reads (engines/maintenance_reads.py). Signed in; narrowed to the caller's company
and buildings, like the replacement read.

    GET /api/work-orders/turnaround    completion time and category mix of work orders
    GET /api/maintenance/ppm-schedule  planned visits done vs pending, missed, and inefficient equipment
    GET /api/assets/warranties         warranty coverage, expired and expiring
"""
from __future__ import annotations

from datetime import date
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from ...db import get_session
from ...engines import maintenance_reads as svc
from ...engines.auth import access
from .auth import scope

router = APIRouter(tags=["maintenance"], dependencies=[Depends(scope)])


def _scoped(s: access.Scope, organization_id: UUID | None, building_id: UUID | None) -> UUID | None:
    org = access.organization_for(s, organization_id)
    if building_id is not None:
        access.assert_building(s, building_id, action="read")
    return org


@router.get("/api/work-orders/turnaround")
async def work_order_turnaround(
    building_id: UUID | None = Query(None),
    period_from: date | None = Query(None, description="Work orders reported from this date (default: a year back)."),
    period_to: date | None = Query(None, description="...and before this date."),
    organization_id: UUID | None = Query(None),
    session: AsyncSession = Depends(get_session),
    s: access.Scope = Depends(scope),
) -> dict[str, Any]:
    org = _scoped(s, organization_id, building_id)
    return await svc.read_turnaround(session, organization_id=org, building_ids=s.building_ids, building_id=building_id,
                                     period_from=period_from, period_to=period_to)


@router.get("/api/maintenance/ppm-schedule")
async def ppm_schedule(
    building_id: UUID | None = Query(None),
    period_from: date | None = Query(None, description="Visits scheduled from this date (default: a year back)."),
    period_to: date | None = Query(None, description="...and before this date (default: a year ahead)."),
    organization_id: UUID | None = Query(None),
    session: AsyncSession = Depends(get_session),
    s: access.Scope = Depends(scope),
) -> dict[str, Any]:
    org = _scoped(s, organization_id, building_id)
    return await svc.read_ppm_schedule(session, organization_id=org, building_ids=s.building_ids, building_id=building_id,
                                       period_from=period_from, period_to=period_to)


@router.get("/api/assets/warranties")
async def warranties(
    building_id: UUID | None = Query(None),
    organization_id: UUID | None = Query(None),
    session: AsyncSession = Depends(get_session),
    s: access.Scope = Depends(scope),
) -> dict[str, Any]:
    org = _scoped(s, organization_id, building_id)
    return await svc.read_warranties(session, organization_id=org, building_ids=s.building_ids, building_id=building_id)
