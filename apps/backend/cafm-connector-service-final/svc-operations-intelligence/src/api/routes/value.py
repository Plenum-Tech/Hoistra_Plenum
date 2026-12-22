"""The Home page's money cards, read live — the value ledger and the P&L."""
from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from ...db import get_session
from ...engines import value_ledger as value_svc
from ...engines import value_lines as value_lines_svc
from ...engines import value_risk as risk_svc
from ...engines import value_savings as savings_svc
from ...engines.auth import access
from ...shared import page_filter
from .auth import scope
from .energy import _person_name

router = APIRouter(prefix="/api/value", tags=["value"],
                   # Signed-in callers only, own company only — the same boundary as
                   # every other domain router.
                   dependencies=[Depends(scope)])


@router.get("/summary")
async def value_summary(
    organization_id: UUID | None = Query(None),
    year: int | None = Query(None, ge=2000, le=2100,
                             description="Calendar year; defaults to the current one."),
    period: str | None = Query(None, max_length=10,
                               description="The scope bar's period: today, 7d, mtd, qtd, 12m. "
                                           "Omitted or ytd is the calendar year."),
    session: AsyncSession = Depends(get_session),
    s: access.Scope = Depends(scope),
):
    """The Platform value ledger and the P&L actuals in one read.

    Both Home cards' figures, derived from the store — anomalies, invoice lines,
    variance alerts, recommendations, meter readings — never from a constant. A module
    whose engines record no priced value says so; budgets are null until a budget
    ledger exists. Same company and building narrowing as every other read:
    engines/value_ledger.py states what each figure means and what is deliberately
    not claimed."""
    org_id = access.organization_for(s, organization_id)
    out = await value_svc.read_value_summary(
        session,
        organization_id=org_id,
        building_ids=s.building_ids,
        year=year,
        period=period,
    )
    # A caller held to some pages gets only their modules, with the totals recomputed.
    return page_filter.value_summary(out, s.pages)


@router.get("/ledger")
async def value_ledger_lines(
    organization_id: UUID | None = Query(None),
    year: int | None = Query(None, ge=2000, le=2100),
    period: str | None = Query(None, max_length=10,
                               description="The scope bar's period: today, 7d, mtd, qtd, 12m."),
    session: AsyncSession = Depends(get_session),
    s: access.Scope = Depends(scope),
):
    """The Value Ledger: every priced finding as one line with its stage, evidence and owner.

    The same records as /summary, one at a time (engines/value_lines.py). A stage is the
    record's own status — detected, actioned, realised — and nothing is verified until a
    finance system confirms it, which none does yet. Reads only; narrowed to the caller's
    company, buildings and pages like every other read."""
    org_id = access.organization_for(s, organization_id)
    out = await value_lines_svc.read_value_lines(
        session, organization_id=org_id, building_ids=s.building_ids, year=year, period=period)
    # A caller held to some pages sees only the lines of the pages they hold.
    if s.pages is not None:
        page_of = {"energy": "energy", "vendor": "vendors", "capex": "assets", "risk": "compliance"}
        out["lines"] = [x for x in out["lines"] if page_of.get(x["cat"]) in s.pages]
        if "vendors" not in s.pages:
            out["spend_by_building"] = []
    return out


class RiskLineRequest(BaseModel):
    building_id: UUID
    title: str
    amount_gbp: float | str
    #: Where the figure comes from. Required: an amount with no basis is not recorded.
    basis: str
    evidence_ref: str | None = None
    #: Record it as already removed, which needs ``outcome_note``.
    removed: bool = False
    outcome_note: str | None = None
    organization_id: UUID | None = None


class RiskDecisionRequest(BaseModel):
    to: str  # actioned | realised
    note: str | None = None
    organization_id: UUID | None = None


def _risk_company(s: access.Scope, requested: UUID | None) -> UUID:
    """The company a risk line is written in. A superadmin viewing no company has none."""
    org_id = access.organization_for(s, requested)
    if org_id is None:
        raise HTTPException(status_code=400, detail={
            "ok": False, "error": "Choose a company first.", "reason": "no_company"})
    return org_id


def _risk_answer(out: dict) -> dict:
    """A refusal the engine gave as a 400 with its sentence; ``not_found`` as a 404."""
    if out.get("ok"):
        return out
    raise HTTPException(status_code=404 if out.get("error") in ("not_found", "building_not_found") else 400,
                        detail={"ok": False, "error": out.get("message") or out.get("error"),
                                "reason": out.get("error")})


@router.post("/risk-lines")
async def record_risk_line(
    body: RiskLineRequest,
    session: AsyncSession = Depends(get_session),
    s: access.Scope = Depends(scope),
):
    """Record a risk somebody has put a figure on (engines/value_risk.py).

    Nothing computes a penalty avoided, so a person records it, with where the figure comes
    from. It is a Compliance record shown on the Value Ledger: the caller needs that page, the
    building must be one they may act on, and it is written in their own company."""
    access.assert_pages_all(s, "compliance")
    org_id = _risk_company(s, body.organization_id)
    building_id = access.assert_building(s, body.building_id, action="record a risk on")
    return _risk_answer(await risk_svc.record_risk_line(
        session, organization_id=org_id, building_id=building_id, title=body.title,
        amount_gbp=body.amount_gbp, basis=body.basis, evidence_ref=body.evidence_ref,
        removed=body.removed, outcome_note=body.outcome_note,
        actor=await _person_name(session, s.user_id)))


@router.post("/risk-lines/{line_id}/decide")
async def decide_risk_line(
    line_id: UUID,
    body: RiskDecisionRequest,
    session: AsyncSession = Depends(get_session),
    s: access.Scope = Depends(scope),
):
    """Move a risk to actioned, or to realised with what removed it. Own company, own buildings."""
    access.assert_pages_all(s, "compliance")
    org_id = _risk_company(s, body.organization_id)
    await access.assert_owned(session, s, "value_risk_lines", line_id, action="decide")
    return _risk_answer(await risk_svc.decide_risk_line(
        session, organization_id=org_id, line_id=line_id, to=body.to, note=body.note,
        actor=await _person_name(session, s.user_id)))


@router.get("/savings")
async def savings(
    organization_id: UUID | None = Query(None),
    building_id: UUID | None = Query(None, description="One building; omit for every building the caller may see."),
    period: str | None = Query(None, max_length=20,
                               description="last_month (default), this_month, this_year, last_90_days."),
    session: AsyncSession = Depends(get_session),
    s: access.Scope = Depends(scope),
):
    """Where money can be saved, and the work that captures it - the chat's cost-saving read.

    The value ledger (detected vs saved), open jobs with money at stake, repeat-failure assets
    against their replacement value, invoice overcharges, reactive vs planned spend, and the
    figures to check before quoting them. Reads only (engines/value_savings.py)."""
    # One read across work orders, energy findings, asset value and invoices. It cannot be
    # given in part, so a caller held to some pages needs every page it draws on.
    access.assert_pages_all(s, "ops", "energy", "assets", "vendors")
    org_id = access.organization_for(s, organization_id)
    ids = (access.assert_building(s, building_id, action="read"),) if building_id else s.building_ids
    return await savings_svc.read_savings(session, organization_id=org_id, building_ids=ids, period=period)
