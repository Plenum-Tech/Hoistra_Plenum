"""Unified Approvals queue across Features A / B / C."""
from __future__ import annotations

from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from ...db import get_session
from ...shared import approvals as approvals_svc
from ...shared import queue_archive as archive_svc
from ...engines.auth import access
from .auth import scope
from .energy import _person_name as person_name
from ..schemas.compliance import QueueDecisionRequest

router = APIRouter(prefix="/api/approvals", tags=["approvals"],
                   # Every route here needs a signed-in caller, and a company named in
                   # the query string must be the caller's own (or the caller a
                   # superadmin). Before this, every endpoint was open and tenancy
                   # was whatever organization_id the client chose to send.
                   dependencies=[Depends(scope)])


def _refused_for_deleted_vendor(out: dict[str, Any]) -> dict[str, Any]:
    """A send or approval about a deleted vendor is a conflict with the vendor's state, not a
    success carrying ok: false — the dock shows the error a failed request carries."""
    if not out.get("ok") and out.get("reason") == approvals_svc.VENDOR_DELETED:
        raise HTTPException(status_code=409, detail=out)
    return out


class SendEmailDraftRequest(BaseModel):
    to: str = Field(..., description="PM email address")
    subject: str
    body: str
    cc: str | None = None
    queue_item_id: UUID | None = None
    organization_id: UUID | None = None


@router.get("")
async def list_all_approvals(
    status: str | None = "pending",
    source_feature: str | None = None,
    organization_id: UUID | None = None,
    limit: int = Query(150, le=500),
    offset: int = Query(0, ge=0, le=20000, description="Rows to skip, newest first: the next page."),
    session: AsyncSession = Depends(get_session),
    s: access.Scope = Depends(scope),
):
    """
    Unified Approvals rail — all Phase 2 sources (A Compliance, B Contract, C Energy)
    unless source_feature is set.
    """
    organization_id = access.organization_for(s, organization_id)
    items = await approvals_svc.list_queue(
        session,
        organization_id=organization_id,
        status=status,
        source_feature=source_feature,
        limit=limit,
        offset=offset,
        scope=s,
    )
    return {
        "ok": True,
        "count": len(items),
        "items": [approvals_svc.queue_item_to_dict(i) for i in items],
    }


# ── the caller's own archive (shared/queue_archive.py) ───────────────────────


class ArchiveRequest(BaseModel):
    #: The thing, as the queue names it - not the row's id, which changes when it is raised again.
    key: str
    priority: str
    organization_id: UUID | None = None


class RestoreRequest(BaseModel):
    key: str
    organization_id: UUID | None = None


def _archive_answer(out: dict[str, Any]) -> dict[str, Any]:
    if out.get("ok"):
        return out
    raise HTTPException(status_code=503 if out.get("error") == "not_available" else 400,
                        detail={"ok": False, "error": out.get("message"), "reason": out.get("error")})


@router.get("/archive")
async def list_archive(
    organization_id: UUID | None = None,
    session: AsyncSession = Depends(get_session),
    s: access.Scope = Depends(scope),
) -> dict[str, Any]:
    """What the caller has archived from their decision queue in this company: each item's key and
    the priority it had. ``available`` is false until the database holds the table."""
    return await archive_svc.list_archived(
        session, organization_id=access.organization_for(s, organization_id), user_id=s.user_id)


@router.post("/archive")
async def archive_queue_item(
    body: ArchiveRequest,
    session: AsyncSession = Depends(get_session),
    s: access.Scope = Depends(scope),
) -> dict[str, Any]:
    """Put an item away from the caller's own queue. It stays pending for everyone else."""
    org_id = access.organization_for(s, body.organization_id)
    return _archive_answer(await archive_svc.archive_item(
        session, organization_id=org_id, user_id=s.user_id, key=body.key, priority=body.priority,
        actor=await person_name(session, s.user_id)))


@router.post("/archive/restore")
async def restore_queue_item(
    body: RestoreRequest,
    session: AsyncSession = Depends(get_session),
    s: access.Scope = Depends(scope),
) -> dict[str, Any]:
    """Bring an archived item back to the caller's own queue."""
    org_id = access.organization_for(s, body.organization_id)
    return _archive_answer(await archive_svc.restore_item(
        session, organization_id=org_id, user_id=s.user_id, key=body.key,
        actor=await person_name(session, s.user_id)))


@router.get("/sent-emails")
async def sent_emails(
    subject: str = Query(..., min_length=3, max_length=500),
    organization_id: UUID | None = None,
    session: AsyncSession = Depends(get_session),
    s: access.Scope = Depends(scope),
) -> dict[str, Any]:
    """Whether this company already sent this request, and when - so the dock offers a
    reminder instead of a fresh copy. Matched on the subject a draft is given (and its
    "Reminder: " copies); the body is never returned - the log holds what went out."""
    org_id = access.organization_for(s, organization_id)
    return await approvals_svc.sent_email_history(session, subject=subject, organization_id=org_id)


@router.get("/vendor-contact")
async def vendor_contact(
    vendor_id: str = Query(..., min_length=1, max_length=100),
    organization_id: UUID | None = None,
    session: AsyncSession = Depends(get_session),
    s: access.Scope = Depends(scope),
) -> dict[str, Any]:
    """Where a draft to this vendor may be sent: its primary contact, or its only one. Several
    and none marked primary is no address, with the candidates for the reader to choose from -
    never a guess, because the Decision queue's drafts are sent for real. Reads only.

    404 for a vendor outside the caller's company, or one that has been deleted (or, for a user
    restricted to some buildings, one with no footprint on them); 503 when the vendor record
    could not be read just now."""
    org_id = access.organization_for(s, organization_id)
    out = await approvals_svc.vendor_contact(
        session, vendor_id=vendor_id, organization_id=org_id, building_ids=s.building_ids,
        is_superadmin=s.is_superadmin,
    )
    if not out.get("ok"):
        unreadable = out.get("reason") == "unreadable"
        raise HTTPException(status_code=503 if unreadable else 404, detail={
            "ok": False,
            "error": ("The vendor record could not be read just now." if unreadable
                      else "No such vendor in your company."),
            "reason": out.get("reason") or "not_found",
        })
    return out


@router.post("/send-email")
async def send_email_draft(
    body: SendEmailDraftRequest,
    session: AsyncSession = Depends(get_session),
    s: access.Scope = Depends(scope),
) -> dict[str, Any]:
    """Send a compliance alert draft to the PM email entered in the UI. 409 when the item is
    about a deleted vendor: nothing is sent."""
    org_id = access.organization_for(s, body.organization_id)
    return _refused_for_deleted_vendor(await approvals_svc.send_approval_email_draft(
        session,
        to_address=body.to,
        subject=body.subject,
        body=body.body,
        cc_address=body.cc,
        queue_item_id=body.queue_item_id,
        organization_id=org_id,
        pages=s.pages,
    ))


@router.post("/{item_id}/decide")
async def decide_any_approval(
    item_id: UUID,
    body: QueueDecisionRequest,
    session: AsyncSession = Depends(get_session),
    s: access.Scope = Depends(scope),
):
    """Approve | Edit | Dismiss — same contract for A/B/C. 409 when approving an item about a
    deleted vendor; it can still be dismissed."""
    return _refused_for_deleted_vendor(await approvals_svc.decide_queue_item(
        session,
        item_id,
        decision=body.decision,
        pm_notes=body.pm_notes,
        edited_payload=body.edited_payload,
        decided_by=body.decided_by,
        prepare_email_handoff=body.prepare_email_handoff,
        scope=s,
    ))
