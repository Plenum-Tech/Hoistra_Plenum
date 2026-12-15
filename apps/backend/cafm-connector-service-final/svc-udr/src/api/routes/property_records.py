"""One read route per section of the property records: ``GET /api/property-records/<section>``.

Each route runs a report the service keeps by name (services/property_reports.py), so the caller
sends a name, never SQL. Without ``report`` it lists the section's reports and the question each
answers. An administrator's, like the caller-supplied SELECT these reports were checked against.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, status

from ...core.logging import get_logger
from ...services import property_reports as reports
from ...services.database_service import DatabaseService
from .tables import _admin_svc, _http_error

router = APIRouter()
log = get_logger(__name__)


@router.get("", summary="The property-records sections and the reports each one holds")
async def list_sections() -> dict[str, Any]:
    return {"sections": [s.describe() for s in reports.SECTIONS.values()]}


def _add(section: reports.Section) -> None:
    async def read(
        report: str | None = Query(None, description="The report to run; leave out to list the section's reports."),
        building: str | None = Query(None, description="A building code or name; leave out for every building."),
        svc: DatabaseService = Depends(_admin_svc),
    ) -> dict[str, Any]:
        if not (report or "").strip():
            return section.describe()
        log.info("route.property_report", section=section.slug, report=report, building=bool(building))
        try:
            return await reports.run(svc, section, report.strip(), building)
        except reports.UnknownReport:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail={"error": "unknown_report", "message": f"{section.title} has no report named '{report}'.",
                        "reports": list(section.reports)},
            ) from None
        except Exception as exc:  # noqa: BLE001 - the same answers the SELECT route gives
            raise _http_error(exc) from exc

    router.add_api_route(f"/{section.slug}", read, methods=["GET"], name=section.tool,
                         summary=f"Property records: {section.title}")


for _section in reports.SECTIONS.values():
    _add(_section)
