"""A building's public records (engines/public_records/service.py): New York City's and Washington DC's
registers, read live from their open data. Signed in; the building must be the caller's.

    GET  /api/public-records/buildings/{building_id}            what the registers say (refreshes when stale)
    POST /api/public-records/buildings/{building_id}/identify   link it to its city record by address (admin)
    POST /api/public-records/buildings/{building_id}/refresh    read every register again now
"""
from __future__ import annotations

from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from ...db import get_session
from ...engines.auth import access
from ...engines.auth import roles as role_engine
# Not ``as records``: the GET handler's public query parameter is named ``records``, and a parameter
# of that name hid the module, so ``records.read(...)`` was called on a bool (500 on every read).
from ...engines.public_records import service as records_service
from .auth import scope

router = APIRouter(prefix="/api/public-records", tags=["public-records"], dependencies=[Depends(scope)])


class Identify(BaseModel):
    jurisdiction: str | None = Field(None, pattern="^(nyc|dc)$", description="nyc or dc; read from the address when left out.")
    address: str | None = Field(None, max_length=300, description="The building's street address.")
    parcel_id: str | None = Field(None, max_length=30, description="NYC BBL (10 digits) or DC SSL, instead of an address.")
    bbl: str | None = Field(None, max_length=20, description="Same as parcel_id for New York City.")
    bin: str | None = Field(None, max_length=12, description="NYC building number, optional.")


async def _building(session: AsyncSession, s: access.Scope, building_id: UUID, action: str) -> None:
    access.assert_building(s, building_id, action=action)
    await access.assert_owned(session, s, "buildings", building_id, action=action, id_column="building_id")


@router.get("/buildings/{building_id}")
async def building_public_records(
    building_id: UUID,
    refresh_if_older_hours: float | None = Query(24, ge=0, le=24 * 365,
                                                 description="Read the registers again when the last read is older."),
    records: bool = Query(True, description="Include the records behind each summary."),
    session: AsyncSession = Depends(get_session),
    s: access.Scope = Depends(scope),
) -> dict[str, Any]:
    await _building(session, s, building_id, "read")
    out = await records_service.read(session, organization_id=s.organization_id, building_id=building_id,
                                     refresh_if_older_hours=refresh_if_older_hours, include_records=records)
    await session.commit()
    return out


@router.post("/buildings/{building_id}/identify")
async def identify_building(
    building_id: UUID,
    body: Identify,
    session: AsyncSession = Depends(get_session),
    s: access.Scope = Depends(scope),
) -> dict[str, Any]:
    if role_engine.RANK.get(s.role, 0) < role_engine.RANK[role_engine.ADMIN]:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN,
                            detail={"ok": False, "error": "Only an administrator can link a building to its public records.",
                                    "reason": "forbidden", "required_role": role_engine.ADMIN})
    await _building(session, s, building_id, "edit")
    try:
        out = await records_service.identify(session, organization_id=s.organization_id, building_id=building_id,
                                             jurisdiction=body.jurisdiction or ("nyc" if body.bbl else None),
                                             address=body.address, parcel_id=body.parcel_id or body.bbl,
                                             bin_=body.bin, actor=str(s.user_id))
    except records_service.PublicRecordsError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,
                            detail={"ok": False, "error": str(exc), "reason": "bad_identifier"}) from None
    if not out.get("ok"):
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=out)
    await session.commit()
    return out


@router.post("/buildings/{building_id}/refresh")
async def refresh_building(
    building_id: UUID,
    session: AsyncSession = Depends(get_session),
    s: access.Scope = Depends(scope),
) -> dict[str, Any]:
    await _building(session, s, building_id, "read")
    out = await records_service.refresh(session, organization_id=s.organization_id, building_id=building_id)
    await session.commit()
    return out
