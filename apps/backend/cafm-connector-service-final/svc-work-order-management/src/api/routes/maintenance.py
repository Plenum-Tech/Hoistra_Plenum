"""The Maintenance module's endpoints: decisions owed, inspection reports, PPM health.

Three reads the shell's Maintenance screen needs and nothing served. They live here rather
than in operations-intelligence because work orders are the spine of all three and this is
the service that owns them, already narrowed to the caller's buildings on every route.

Each is building-scoped. Passing a building narrows to it and is refused if the caller is
not allocated to it — refused rather than answered empty, so "you may not see this" is never
confused with "there is nothing here".
"""
from __future__ import annotations

from typing import Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from ...core.logging import get_logger
from ...db import get_session
from ...services import ask as ask_svc
from ...services import inspection_intelligence as ii
from ...services import maintenance as mx
from ...services import period as period_svc
from ...services.page_access import refusal as page_refusal
from ...services.principal import (Principal, assert_building, current_principal,
                                   effective_organization_id, scope_building_ids)

router = APIRouter()
log = get_logger(__name__)


async def _scope(
    session: AsyncSession,
    principal: Principal,
    building_id: Optional[str],
    organization_id: Optional[str] = None,
) -> list[UUID] | None:
    """The buildings this request covers: one named building, checked, or the caller's own.

    An empty list means allocated to nothing, which the engines turn into a predicate
    matching no row. ``None`` means no predicate at all — which is every building in every
    company, so only a superadmin who has named no company gets it (see
    services/principal.scope_building_ids).
    """
    if building_id:
        # assert_building returns early for any caller whose building_ids is None — which is
        # every ADMIN, not only a superadmin — so on its own it let an admin of one company
        # read another company's rows by naming one of their buildings. It also never looked
        # at organization_id. The named building must therefore also be one the caller's
        # company actually holds.
        assert_building(principal, building_id, action="read")
        wanted = UUID(str(building_id))
        allowed = await scope_building_ids(session, principal, organization_id)
        if allowed is not None and wanted not in allowed:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={"ok": False,
                        "error": "You are not allocated to that building, so you cannot read its data.",
                        "reason": "building_not_allocated",
                        "building_id": str(building_id)},
            )
        return [wanted]
    return await scope_building_ids(session, principal, organization_id)


def _held(principal: Principal) -> dict:
    """The caller's pages, for the reads that mix other modules' decisions in — named only
    when the caller is held to some, so a caller with every page makes the call it always did."""
    pages = getattr(principal, "pages", None)
    return {"pages": pages} if pages is not None else {}


@router.get(
    "/decisions",
    summary="Decisions the property manager owes",
    description=(
        "Work orders that are blocked, awaiting approval or running past their due date, "
        "plus the orders that do not exist yet because another module says they should. "
        "The second kind has a null work_order and the state 'To raise'."
    ),
    tags=["Maintenance"],
)
async def list_decisions(
    building_id: Optional[str] = Query(None, description="Narrow to one building"),
    organization_id: Optional[str] = Query(
        None, description="Superadmin only: act as this company. Everyone else is scoped to "
                          "their own and gets 403 for any other value."),
    state: Optional[str] = Query(
        None, pattern="^(Blocked|Deviation|Awaiting approval|To raise)$",
        description="Only decisions in this state"),
    source: Optional[str] = Query(
        None, description="Only decisions from this module: Compliance, Vendors, Assets, "
                          "Energy or Maintenance"),
    group_by: Optional[str] = Query(
        None, pattern="^(state|source|building|vendor)$", alias="group_by",
        description="Cut the decisions into groups, each with its own counts and cost"),
    limit: int = Query(200, ge=1, le=500),
    period: Optional[str] = Query(
        None, pattern=period_svc.PATTERN,
        description="The scope bar's period: only records dated inside it. Omit for all."),
    session: AsyncSession = Depends(get_session),
    principal: Principal = Depends(current_principal),
):
    ids = await _scope(session, principal, building_id, organization_id)
    out = await mx.decisions(session, building_ids=ids, limit=limit, period=period,
                             state=state, source=source, group_by=group_by, **_held(principal))
    log.debug("maintenance.decisions", count=out.get("count"), building_id=building_id)
    return out


@router.get(
    "/inspections",
    summary="Inspection reports on completed work",
    description=(
        "Reports with their finding, risk level and whether a corrective action is still "
        "open. Reports carry no building of their own and reach one through the asset they "
        "are about; a report whose asset cannot be placed is not returned."
    ),
    tags=["Maintenance"],
)
async def list_inspections(
    building_id: Optional[str] = Query(None, description="Narrow to one building"),
    organization_id: Optional[str] = Query(
        None, description="Superadmin only: act as this company. Everyone else is scoped to "
                          "their own and gets 403 for any other value."),
    limit: int = Query(200, ge=1, le=500),
    period: Optional[str] = Query(
        None, pattern=period_svc.PATTERN,
        description="The scope bar's period: only records dated inside it. Omit for all."),
    session: AsyncSession = Depends(get_session),
    principal: Principal = Depends(current_principal),
):
    ids = await _scope(session, principal, building_id, organization_id)
    out = await mx.inspections(session, building_ids=ids, limit=limit, period=period)
    log.debug("maintenance.inspections", count=out.get("count"), building_id=building_id)
    return out


@router.get(
    "/ppm",
    summary="Planned maintenance health per vendor",
    description=(
        "Planned against done, missed and late, with the next visit due, derived from the "
        "work orders themselves. A planned order that is finished counts as done; one past "
        "its due date and unfinished is missed; one finished after its due date is late."
    ),
    tags=["Maintenance"],
)
async def ppm_health(
    building_id: Optional[str] = Query(None, description="Narrow to one building"),
    organization_id: Optional[str] = Query(
        None, description="Superadmin only: act as this company. Everyone else is scoped to "
                          "their own and gets 403 for any other value."),
    session: AsyncSession = Depends(get_session),
    principal: Principal = Depends(current_principal),
):
    ids = await _scope(session, principal, building_id, organization_id)
    out = await mx.ppm_health(session, building_ids=ids)
    log.debug("maintenance.ppm", contracts=len(out.get("contracts") or []), building_id=building_id)
    return out


@router.get(
    "/summary",
    summary="The Maintenance module in one call",
    description="Decisions, inspections and PPM health together, for the screen's first paint.",
    tags=["Maintenance"],
)
async def summary(
    building_id: Optional[str] = Query(None, description="Narrow to one building"),
    organization_id: Optional[str] = Query(
        None, description="Superadmin only: act as this company. Everyone else is scoped to "
                          "their own and gets 403 for any other value."),
    session: AsyncSession = Depends(get_session),
    principal: Principal = Depends(current_principal),
):
    ids = await _scope(session, principal, building_id, organization_id)
    dec = await mx.decisions(session, building_ids=ids, limit=200, **_held(principal))
    ins = await mx.inspections(session, building_ids=ids, limit=200)
    ppm = await mx.ppm_health(session, building_ids=ids)
    return {
        "ok": True,
        "building_id": building_id,
        "decisions": {"count": dec.get("count", 0), "by_state": dec.get("by_state", {})},
        "inspections": {
            "count": ins.get("count", 0),
            "recommendations_open": ins.get("recommendations_open", 0),
            "by_risk": ins.get("by_risk", {}),
        },
        "ppm": ppm.get("summary", {}),
    }


@router.get(
    "/next-ppm",
    summary="When each asset is next due a planned visit",
    description=(
        "Per asset, the next PPM date and where it came from. `confidence` is **booked** for "
        "a date on record (a maintenance plan, a schedule trigger, an uncompleted visit or an "
        "open planned work order), **projected** for an asset whose own cadence applied to its "
        "last completed visit gives a date nobody has booked yet, and **unknown** when neither "
        "exists — reported as a null date with a reason, never as a guess. `summary."
        "scheduled_anywhere` is false when nothing in scope has a booked date at all, which is "
        "the signal to render 'no PPM schedule loaded' rather than an empty list."
    ),
    tags=["Maintenance"],
)
async def next_ppm(
    building_id: Optional[str] = Query(None, description="Narrow to one building"),
    organization_id: Optional[str] = Query(
        None, description="Superadmin only: act as this company. Everyone else is scoped to "
                          "their own and gets 403 for any other value."),
    asset_id: Optional[str] = Query(None, description="Narrow to one asset"),
    only: Optional[str] = Query(
        None, pattern="^(booked|projected|unknown)$",
        description="Return only assets at this confidence"),
    limit: int = Query(500, ge=1, le=2000),
    session: AsyncSession = Depends(get_session),
    principal: Principal = Depends(current_principal),
):
    ids = await _scope(session, principal, building_id, organization_id)
    out = await mx.next_ppm(session, building_ids=ids, asset_id=asset_id,
                            only=only, limit=limit)
    log.debug("maintenance.next_ppm", building_id=building_id,
              **{k: v for k, v in out.get("summary", {}).items() if isinstance(v, int)})
    return out


# ── the inspection-intelligence panel ────────────────────────────────────────────────

@router.get(
    "/inspection-intelligence",
    summary="What the reports say once they are read together",
    description=(
        "The header and the four cards: recommendations that never became orders, open "
        "anomalies an earlier report already named, findings on parts still under warranty, "
        "and assets an inspector graded poor. A card this database cannot answer comes back "
        "with `answerable: false` and a reason, never as a zero — zero reads as 'we checked "
        "and there are none', which is a different and wrong claim."
    ),
    tags=["Maintenance"],
)
async def inspection_intelligence(
    building_id: Optional[str] = Query(None, description="Narrow to one building"),
    organization_id: Optional[str] = Query(
        None, description="Superadmin only: act as this company. Everyone else is scoped to "
                          "their own and gets 403 for any other value."),
    session: AsyncSession = Depends(get_session),
    principal: Principal = Depends(current_principal),
):
    ids = await _scope(session, principal, building_id, organization_id)
    out = await ii.panel(session, building_ids=ids, **_held(principal))
    log.debug("maintenance.inspection_intelligence",
              reports=out["corpus"]["reports"], unanswerable=len(out["unanswerable"]))
    return out


# ── PPM health by contract ───────────────────────────────────────────────────────────

@router.get(
    "/ppm/contracts",
    summary="PPM health per contract, year to date",
    description=(
        "One row per contract rather than per vendor, because the contract is the thing with "
        "a scope and a plan — one vendor can hold several and rolling them together hides the "
        "one that is behind. Each row carries visits to plan, missed, late, deferred, reports "
        "filed, when the next visit falls, and a state: behind plan, watch or to plan. A "
        "deferred visit is not counted as missed; it was agreed to move, which is a different "
        "fact about the contract."
    ),
    tags=["Maintenance"],
)
async def ppm_contracts(
    building_id: Optional[str] = Query(None, description="Narrow to one building"),
    organization_id: Optional[str] = Query(
        None, description="Superadmin only: act as this company. Everyone else is scoped to "
                          "their own and gets 403 for any other value."),
    year_to_date: bool = Query(True, description="Window to the calendar year so far"),
    limit: int = Query(200, ge=1, le=500),
    session: AsyncSession = Depends(get_session),
    principal: Principal = Depends(current_principal),
):
    ids = await _scope(session, principal, building_id, organization_id)
    out = await mx.ppm_health_by_contract(
        session, building_ids=ids, year_to_date=year_to_date, limit=limit)
    log.debug("maintenance.ppm_contracts", contracts=out.get("summary", {}).get("contracts"))
    return out


@router.get(
    "/overview",
    summary="The four cards across the top of the Maintenance screen",
    description=(
        "Decisions owed, how many of them are statutory, recommendations never converted, and "
        "PPM to plan — each with the sub-counts printed beneath it, in one call. A decision is "
        "statutory when the asset or the vendor carries a certificate that has lapsed or runs "
        "out inside 30 days; the certificate that makes it so is named on the decision itself."
    ),
    tags=["Maintenance"],
)
async def maintenance_overview(
    building_id: Optional[str] = Query(None, description="Narrow to one building"),
    organization_id: Optional[str] = Query(
        None, description="Superadmin only: act as this company. Everyone else is scoped to "
                          "their own and gets 403 for any other value."),
    period: Optional[str] = Query(
        None, pattern=period_svc.PATTERN,
        description="The scope bar's period: only records dated inside it. Omit for all."),
    session: AsyncSession = Depends(get_session),
    principal: Principal = Depends(current_principal),
):
    ids = await _scope(session, principal, building_id, organization_id)
    out = await mx.overview(session, building_ids=ids, period=period, **_held(principal))
    log.debug("maintenance.overview",
              **{k: v["value"] for k, v in out["cards"].items() if isinstance(v.get("value"), int)})
    return out


@router.post(
    "/inspection-intelligence/read",
    summary="Re-read the inspection reports and record the run",
    description=(
        "What the Re-read inspection reports button calls. The panel computes live on every "
        "read, so this is not what makes the numbers appear — it is the timestamp beside the "
        "button and the record of what this reading found, so next week's can be compared."
    ),
    tags=["Maintenance"],
)
async def read_inspection_reports(
    building_id: Optional[str] = Query(None, description="Narrow to one building"),
    organization_id: Optional[str] = Query(
        None, description="Superadmin only: act as this company. Everyone else is scoped to "
                          "their own and gets 403 for any other value."),
    session: AsyncSession = Depends(get_session),
    principal: Principal = Depends(current_principal),
):
    ids = await _scope(session, principal, building_id, organization_id)
    # The rows are scoped to the ACTING company, so the run that records reading them must be
    # stamped with the same one — last_inspection_read filters on it.
    return await mx.read_inspection_reports(
        session, building_ids=ids, organization_id=effective_organization_id(principal, organization_id))


@router.get(
    "/inspection-intelligence/last-read",
    summary="When the reports were last re-read",
    description="Null before the first read — that means no read has been recorded, not zero.",
    tags=["Maintenance"],
)
async def last_inspection_read(
    organization_id: Optional[str] = Query(
        None, description="Superadmin only: act as this company. Everyone else is scoped to "
                          "their own and gets 403 for any other value."),
    session: AsyncSession = Depends(get_session),
    principal: Principal = Depends(current_principal),
):
    # This route had no scope at all and returned the newest run in the whole table, so one
    # company's page showed another company's run stamp and counts.
    org = effective_organization_id(principal, organization_id)
    return {"ok": True, "last_read": await mx.last_inspection_read(session, organization_id=org)}


# ── the Ask bar ──────────────────────────────────────────────────────────────────────

class AskBody(BaseModel):
    """A question in words."""
    question: str = Field(..., min_length=1, max_length=500)
    page: Optional[str] = Field(
        None, description="maintenance or inspection — narrows the chips offered back")


@router.post(
    "/ask",
    summary="Ask a question about maintenance",
    description=(
        "Answers from the same records the panels show. Every answer is composed from rows a "
        "named engine function returned and `source` says which, so any figure can be checked "
        "against the screen it came from — nothing here writes SQL from the question or "
        "generates a number. Scope is inherited: the functions underneath cannot read a "
        "building you are not allocated to, so neither can this. A question it cannot place "
        "comes back with `understood: false` and the list it can answer, rather than a guess."
    ),
    tags=["Maintenance"],
)
async def ask_maintenance(
    body: AskBody,
    building_id: Optional[str] = Query(None, description="Narrow to one building"),
    organization_id: Optional[str] = Query(
        None, description="Superadmin only: act as this company. Everyone else is scoped to "
                          "their own and gets 403 for any other value."),
    session: AsyncSession = Depends(get_session),
    principal: Principal = Depends(current_principal),
):
    ids = await _scope(session, principal, building_id, organization_id)
    out = await ask_svc.ask(session, question=body.question, building_ids=ids, page=body.page,
                            **_held(principal))
    log.debug("maintenance.ask", intent=out.get("intent"),
              understood=out.get("understood"), confidence=out.get("confidence"))
    return out


@router.get(
    "/ask/suggestions",
    summary="The questions the Ask bar can answer",
    description=(
        "The chips a page shows, served rather than hard-coded in the frontend, so adding a "
        "skill does not need a frontend release. Pass `page=maintenance` or `page=inspection`."
    ),
    tags=["Maintenance"],
)
async def ask_suggestions(
    page: Optional[str] = Query(None, pattern="^(maintenance|inspection)$"),
    principal: Principal = Depends(current_principal),
):
    return {"ok": True, "suggestions": ask_svc.suggestions(page)}


@router.get(
    "/inspection-intelligence/{card}",
    summary="One card of the inspection-intelligence panel, with its full list",
    description=(
        "The same four cards, one at a time, each returning every row behind the headline "
        "rather than the first twenty: `unconverted-recommendations`, `corroborated-anomalies`, "
        "`warranted-findings`, `poorly-graded`."
    ),
    tags=["Maintenance"],
)
async def inspection_intelligence_card(
    card: str,
    building_id: Optional[str] = Query(None, description="Narrow to one building"),
    organization_id: Optional[str] = Query(
        None, description="Superadmin only: act as this company. Everyone else is scoped to "
                          "their own and gets 403 for any other value."),
    limit: int = Query(100, ge=1, le=1000),
    session: AsyncSession = Depends(get_session),
    principal: Principal = Depends(current_principal),
):
    fns = {
        "unconverted-recommendations": ii.unconverted_recommendations,
        "corroborated-anomalies": ii.corroborated_anomalies,
        "warranted-findings": ii.warranted_findings,
        "poorly-graded": ii.poorly_graded,
    }
    fn = fns.get(card)
    if fn is None:
        raise HTTPException(status_code=404, detail={
            "ok": False, "error": f"No such card. Try one of: {', '.join(sorted(fns))}."})
    # Energy anomalies are the energy page's, whichever panel they are shown on.
    pages = getattr(principal, "pages", None)
    if card == "corroborated-anomalies" and pages is not None and "energy" not in pages:
        raise page_refusal("energy")
    ids = await _scope(session, principal, building_id, organization_id)
    out = await fn(session, building_ids=ids, limit=limit)
    if card == "unconverted-recommendations":
        out = ii.held_unconverted(out, pages)
    return {"ok": True, "card": card, **out}
