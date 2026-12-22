"""Risk lines of the Value Ledger: a risk a person put a figure on, and its removal.

The ledger's "Penalties · insurance" category had one source, the LL97 penalty a rating
computes. A LOLER lapse avoided, an insurer's exposure on an expired certificate - nothing
computes those, and no pack holds a penalty figure, so the platform cannot derive the line and
does not invent it. A person records it (migrations/value_risk_lines.sql), with where the
figure comes from, and the ledger reads the record at its own status like every other line:

    detected   the risk stands
    actioned   somebody is dealing with it
    realised   it is removed - never without a note of what removed it

A removed risk takes no further decision. Every write is bounded to the caller's company (the
route resolves it and checks the building; the SQL repeats the company on every statement),
and every write is audited. Parameterised SQL only.
"""
from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from ..shared.approvals import write_audit

STAGES = ("detected", "actioned", "realised")
#: A figure nobody would believe is more likely a slipped decimal than a risk.
MAX_AMOUNT = Decimal("100000000")


def _amount(value: Any) -> Decimal | None:
    try:
        d = Decimal(str(value).replace(",", "").strip())
    except (InvalidOperation, ValueError, AttributeError):
        return None
    return d.quantize(Decimal("0.01")) if d.is_finite() else None


def _clean(value: Any, limit: int) -> str:
    return " ".join(str(value or "").split())[:limit]


def _refuse(error: str, message: str) -> dict[str, Any]:
    return {"ok": False, "error": error, "message": message}


async def record_risk_line(
    session: AsyncSession,
    *,
    organization_id: UUID,
    building_id: UUID,
    title: Any,
    amount_gbp: Any,
    basis: Any,
    evidence_ref: Any = None,
    removed: bool = False,
    outcome_note: Any = None,
    actor: str | None = None,
) -> dict[str, Any]:
    """Record one risk. ``removed`` records it as already gone, which needs the note."""
    what = _clean(title, 200)
    why = _clean(basis, 400)
    ref = _clean(evidence_ref, 80) or None
    note = _clean(outcome_note, 400) or None
    amount = _amount(amount_gbp)
    if not what:
        return _refuse("title_required", "Say what the risk is.")
    if amount is None or amount <= 0:
        return _refuse("amount_required", "Give the amount at risk, in pounds, as a number above zero.")
    if amount > MAX_AMOUNT:
        return _refuse("amount_too_large", "That amount is over £100m. Check the figure.")
    if not why:
        return _refuse("basis_required", "Say where the figure comes from. An amount with no basis is not recorded.")
    if removed and not note:
        return _refuse("note_required", "Say what removed the risk.")

    owned = (await session.execute(
        # Compared as text: the two databases disagree on these columns' types.
        text("SELECT 1 FROM plenum_cafm.buildings WHERE building_id::text = :b AND organization_id::text = :o"),
        {"b": str(building_id), "o": str(organization_id)},
    )).first()
    if not owned:
        return _refuse("building_not_found", "That building is not one of this company's.")

    now = datetime.now(timezone.utc)
    line_id = uuid4()
    await session.execute(
        text("""
            INSERT INTO plenum_cafm.value_risk_lines
                (id, organization_id, building_id, title, evidence_ref, amount_gbp, basis, status,
                 outcome_note, recorded_by, recorded_at, decided_by, decided_at, created_at, updated_at)
            VALUES (:id, :org, :bld, :title, :ref, :amount, :basis, :status,
                    :note, :actor, :now, :decided_by, :decided_at, :now, :now)
        """),
        {"id": line_id, "org": organization_id, "bld": building_id, "title": what, "ref": ref,
         "amount": amount, "basis": why, "status": "realised" if removed else "detected",
         "note": note if removed else None, "actor": actor, "now": now,
         "decided_by": actor if removed else None, "decided_at": now if removed else None},
    )
    await write_audit(
        session, actor=actor or "pm", action_type="value.risk.record", source_feature="A",
        organization_id=organization_id,
        input_payload={"line_id": str(line_id), "building_id": str(building_id), "title": what,
                       "amount_gbp": str(amount), "basis": why, "removed": bool(removed)},
    )
    await session.commit()
    return {"ok": True, "id": str(line_id), "line_id": "RSK-" + str(line_id),
            "status": "realised" if removed else "detected", "recorded_by": actor}


async def decide_risk_line(
    session: AsyncSession,
    *,
    organization_id: UUID,
    line_id: UUID,
    to: Any,
    note: Any = None,
    actor: str | None = None,
) -> dict[str, Any]:
    """Move one risk forward: to actioned, or to realised with what removed it."""
    stage = str(to or "").strip().lower()
    said = _clean(note, 400) or None
    if stage not in ("actioned", "realised"):
        return _refuse("stage_invalid", "A risk moves to actioned or to realised.")
    if stage == "realised" and not said:
        return _refuse("note_required", "Say what removed the risk.")

    row = (await session.execute(
        text("SELECT status FROM plenum_cafm.value_risk_lines WHERE id = :id AND organization_id = :org"),
        {"id": line_id, "org": organization_id},
    )).first()
    if not row:
        return _refuse("not_found", "That risk line is not one of this company's.")
    was = str(row[0] or "detected").lower()
    if was == "realised":
        return {**_refuse("already_settled", "This risk is already recorded as removed."), "status": was}
    if STAGES.index(stage) <= STAGES.index(was):
        return {**_refuse("already_there", "This risk is already " + was + "."), "status": was}

    now = datetime.now(timezone.utc)
    await session.execute(
        text("""
            UPDATE plenum_cafm.value_risk_lines
               SET status = :status, outcome_note = COALESCE(:note, outcome_note),
                   decided_by = :actor, decided_at = :now, updated_at = :now
             WHERE id = :id AND organization_id = :org
        """),
        {"status": stage, "note": said, "actor": actor, "now": now, "id": line_id, "org": organization_id},
    )
    await write_audit(
        session, actor=actor or "pm", action_type="value.risk." + stage, source_feature="A",
        organization_id=organization_id,
        input_payload={"line_id": str(line_id), "from_status": was, "note": said},
    )
    await session.commit()
    return {"ok": True, "id": str(line_id), "line_id": "RSK-" + str(line_id), "status": stage,
            "decided_by": actor}
