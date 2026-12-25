"""Immutable ops audit + Approvals queue + email handoff (PRD Q1)."""
from __future__ import annotations

import hashlib
import json
import asyncio
import smtplib
from datetime import datetime, timezone
from email.message import EmailMessage
from typing import Any
from urllib.parse import quote
from uuid import UUID, uuid4

from sqlalchemy import String, and_, cast, column, exists, func, or_, select, table, text
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import settings
from ..core.logging import get_logger
from ..models import (
    ApprovalsQueueItem,
    ComplianceCertificate,
    ContractSlaParameters,
    EnergyAnomaly,
    OpsAuditLog,
    OpsEmailLog,
)
from ..models.base import SCHEMA
from . import page_filter
from .email_graph import send_via_microsoft_graph
from .email_transport import email_transport
from .vendor_identity import deleted_vendor_ids_sql, is_deleted_vendor, live_vendor_sql

log = get_logger(__name__)


# ── a deleted vendor ─────────────────────────────────────────────────────────
#
# A vendor deleted with history is RETIRED (Hussain, 12 Oct 2026): its row stays, status
# 'deleted', so the invoices and closed work it appears on still resolve. It is never scored,
# rated against, linked to new data, offered or emailed again. The two guards below are what
# the engines on this side share; the status itself is read by vendor_identity, the one
# definition of "deleted".

VENDOR_DELETED = "vendor_deleted"
VENDOR_UNREADABLE = "vendor_unreadable"


async def retired_vendor_refusal(
    session: AsyncSession, vendor_id: Any, *, what: str
) -> dict[str, Any] | None:
    """None when new data may be linked to this vendor (or no vendor is named); otherwise the
    refusal, saying what did not happen (``what``: "no contract was recorded").

    For WRITES that attach something new to a vendor. A status that cannot be read refuses
    too, with its own reason: the vendor may be the one an admin has just deleted, and a
    contract or invoice filed against it would put it back on the Vendors page."""
    if not str(vendor_id or "").strip():
        return None
    # FOR SHARE: a write racing the delete waits for it and then reads 'deleted', rather than
    # reading 'active' and landing on a vendor retired a moment later (review, 12 Oct 2026).
    if not await is_deleted_vendor(session, vendor_id, unreadable_is_deleted=True, for_share=True):
        return None
    # Asked again the read's way, which answers False when the status could not be read —
    # the only way to tell a retired vendor from an unreadable one.
    if await is_deleted_vendor(session, vendor_id, for_share=True):
        return {"ok": False, "reason": VENDOR_DELETED,
                "error": f"This vendor has been deleted, so {what}."}
    log.warning("approvals.vendor_status_unreadable", vendor_id=str(vendor_id)[:100])
    return {"ok": False, "reason": VENDOR_UNREADABLE,
            "error": f"This vendor's record could not be checked just now, so {what}. "
                     "Try again in a moment."}


def not_retired_vendor(vendor_column: Any) -> Any:
    """Rows whose vendor is not retired — for the lists, cards and scores a deleted vendor must
    leave. A row naming no vendor is kept: it was never anybody's to remove. Both sides as
    text, because vendors.id is varchar on production (legacy ids like 'V-01') and the columns
    that point at it are uuid."""
    retired = text(deleted_vendor_ids_sql()).columns(column("id", String))
    return or_(vendor_column.is_(None), cast(vendor_column, String).not_in(retired))


async def apply_pm_action_track(
    session: AsyncSession,
    *,
    related_entity_type: str | None,
    related_entity_id: UUID | None,
    email_sent_to: str | None = None,
    email_status: str | None = None,
    renewal_initiated: bool = False,
    booking_approved: bool = False,
    queue_item_id: UUID | None = None,
) -> None:
    """
    Persist PM action trail on the related ComplianceCertificate:
    - email sent to PM for action
    - renewal initiated (Lapsed acknowledge)
    """
    if related_entity_type != "compliance_certificate" or not related_entity_id:
        return
    from ..models import ComplianceCertificate

    cert = await session.get(ComplianceCertificate, related_entity_id)
    if not cert:
        return
    meta = dict(cert.raw_metadata or {})
    now = datetime.now(timezone.utc).isoformat()
    if email_sent_to:
        meta["email_sent_to_pm"] = True
        meta["email_sent_to"] = email_sent_to
        meta["email_sent_at"] = now
        if email_status:
            meta["email_sent_status"] = email_status
        if queue_item_id:
            meta["email_queue_item_id"] = str(queue_item_id)
        meta["pm_action_status"] = "Email sent to PM for action"
        track = list(meta.get("pm_action_track") or [])
        track.append(
            {
                "at": now,
                "event": "email_sent_to_pm",
                "to": email_sent_to,
                "status": email_status,
                "queue_item_id": str(queue_item_id) if queue_item_id else None,
            }
        )
        meta["pm_action_track"] = track[-20:]
    if renewal_initiated:
        meta["renewal_initiated"] = True
        meta["renewal_initiated_at"] = now
        meta["pm_action_status"] = "Renewal initiated"
        if not cert.remedial_status or cert.remedial_status in {"Closed", "None"}:
            cert.remedial_status = "In Progress"
        track = list(meta.get("pm_action_track") or [])
        track.append(
            {
                "at": now,
                "event": "renewal_initiated",
                "queue_item_id": str(queue_item_id) if queue_item_id else None,
            }
        )
        meta["pm_action_track"] = track[-20:]
    if booking_approved:
        meta["booking_approved"] = True
        meta["booking_approved_at"] = now
        if not meta.get("renewal_initiated"):
            meta["pm_action_status"] = "Booking approved — renewal in progress"
        track = list(meta.get("pm_action_track") or [])
        track.append(
            {
                "at": now,
                "event": "booking_approved",
                "queue_item_id": str(queue_item_id) if queue_item_id else None,
            }
        )
        meta["pm_action_track"] = track[-20:]
    cert.raw_metadata = meta
    cert.updated_at = datetime.now(timezone.utc)


def build_email_handoff(draft: dict[str, Any]) -> dict[str, Any]:
    """
    PRD Q1 — platform generates the draft; PM sends from their own email client.
    Returns mailto URI + copy fields. OAuth integration is a later enhancement.
    """
    to_addr = (draft.get("to") or "").strip()
    subject = draft.get("subject") or ""
    body = draft.get("body") or ""
    cc = (draft.get("cc_senior") or draft.get("cc") or "").strip() or None
    mailto = f"mailto:{quote(to_addr, safe='@.+_-')}?subject={quote(subject)}&body={quote(body)}"
    if cc:
        mailto += f"&cc={quote(cc, safe='@.+_-')}"
    return {
        "mode": "handoff",
        "to": to_addr,
        "cc": cc,
        "subject": subject,
        "body": body,
        "mailto_uri": mailto,
        "message": (
            "Open mailto_uri in the PM email client, or copy subject/body. "
            "Platform does not send vendor/PM mail directly in this phase."
        ),
    }


def _hash_payload(payload: Any) -> str:
    raw = json.dumps(payload, sort_keys=True, default=str).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


#: ops_audit_log.source_feature is CHAR(1): A/B/C are the three product features. Platform
#: administration (companies, invitations, allocation) is none of them, so it gets its own
#: letter. Anything longer than one character is rejected by the database, not stored.
PLATFORM_FEATURE = "P"


async def write_audit(
    session: AsyncSession,
    *,
    actor: str,
    action_type: str,
    source_feature: str | None = "A",
    organization_id: UUID | None = None,
    input_payload: Any = None,
    output_payload: Any = None,
    detail: dict[str, Any] | None = None,
) -> OpsAuditLog:
    row = OpsAuditLog(
        id=uuid4(),
        organization_id=organization_id,
        actor=actor,
        action_type=action_type,
        source_feature=source_feature,
        input_hash=_hash_payload(input_payload) if input_payload is not None else None,
        output_hash=_hash_payload(output_payload) if output_payload is not None else None,
        detail=detail or {},
    )
    session.add(row)
    await session.flush()
    return row


async def _pending_twin(
    session: AsyncSession,
    *,
    source_feature: str,
    item_type: str,
    summary: str,
    payload: dict[str, Any] | None,
    organization_id: UUID | None,
    related_entity_type: str | None,
    related_entity_id: UUID | None,
) -> ApprovalsQueueItem | None:
    """The item already waiting about this same thing, if there is one.

    The same thing is the same company, module, kind of item and subject, and then either the
    same certificate (the payload names it) or, where no certificate is named, the same words.
    A certificate notice changes its words every day ("-5 days remaining", "-8 days
    remaining") and is still one notice; an invoice flag's words carry the line and the
    amount, so two flags on one invoice with different words stay two. Only a pending item is
    a twin: one somebody decided is history, and the thing coming back is a new decision.

    An item whose email has gone out is not a twin either. It stays pending until it is
    decided, and it is the record of what was sent and when; a fresh draft raised after it is
    a new item beside it, as it was before (certificates.draft_renewal_email relies on this).
    """
    q = ApprovalsQueueItem
    same = [
        q.status == "pending",
        func.coalesce(q.payload["email_sent"].astext, "false") != "true",
        q.source_feature == source_feature,
        q.item_type == item_type,
        q.organization_id == organization_id if organization_id is not None
        else q.organization_id.is_(None),
        q.related_entity_type == related_entity_type if related_entity_type is not None
        else q.related_entity_type.is_(None),
        q.related_entity_id == related_entity_id if related_entity_id is not None
        else q.related_entity_id.is_(None),
    ]
    certificate = (payload or {}).get("certificate_id")
    if certificate:
        same.append(q.payload["certificate_id"].astext == str(certificate))
    else:
        same.append(q.summary == summary)
    found = await session.execute(
        select(q).where(and_(*same)).order_by(q.created_at.desc()).limit(1)
    )
    return found.scalars().first()


async def enqueue_approval(
    session: AsyncSession,
    *,
    source_feature: str,
    item_type: str,
    summary: str,
    severity: str,
    payload: dict[str, Any],
    organization_id: UUID | None = None,
    related_entity_type: str | None = None,
    related_entity_id: UUID | None = None,
    email_draft: dict[str, Any] | None = None,
) -> ApprovalsQueueItem:
    # The same thing raised again is the same item, brought up to date. Every caller here runs
    # on a schedule and re-raises whatever is still true, and until 21 Dec 2026 each run added
    # a row: one company held 2,771 pending items for about 1,100 things, "Vendor blocked —
    # SafeLift Engineering" seventy times over, and Home read 1,297 decisions owed.
    waiting = await _pending_twin(
        session, source_feature=source_feature, item_type=item_type, summary=summary,
        payload=payload, organization_id=organization_id,
        related_entity_type=related_entity_type, related_entity_id=related_entity_id,
    )
    if waiting is not None:
        escalated = str(waiting.severity or "").lower() != str(severity or "").lower()
        was = waiting.severity
        waiting.summary = summary
        waiting.severity = severity
        # What was recorded on the item since it was raised stays: the new payload is laid
        # over the old one, key by key, never in place of it.
        waiting.payload = {**(waiting.payload or {}), **(payload or {})}
        if email_draft is not None:
            waiting.email_draft = email_draft
        waiting.updated_at = datetime.now(timezone.utc)
        await session.flush()
        # A day count moving on is not an event. A change of severity is.
        if escalated:
            await write_audit(
                session,
                actor="system",
                action_type="approvals_queue.severity_changed",
                source_feature=source_feature,
                organization_id=organization_id,
                output_payload={"queue_item_id": str(waiting.id), "item_type": item_type},
                detail={"severity": severity, "was": was, "summary": summary},
            )
        return waiting
    item = ApprovalsQueueItem(
        id=uuid4(),
        organization_id=organization_id,
        source_feature=source_feature,
        item_type=item_type,
        summary=summary,
        severity=severity,
        status="pending",
        payload=payload,
        related_entity_type=related_entity_type,
        related_entity_id=related_entity_id,
        email_draft=email_draft,
    )
    session.add(item)
    await session.flush()
    await write_audit(
        session,
        actor="system",
        action_type="approvals_queue.enqueue",
        source_feature=source_feature,
        organization_id=organization_id,
        output_payload={"queue_item_id": str(item.id), "item_type": item_type},
        detail={"severity": severity, "summary": summary},
    )
    return item


#: The subjects a queue item can name that this service can look up. vendors has no model
#: here, and its id is varchar (about half are legacy non-uuid ids), so the uuid is cast.
_VENDORS = table("vendors", column("id", String), schema=SCHEMA)
_CHECKED_SUBJECTS = ("compliance_certificate", "vendor", "energy_anomaly", "contract_sla_parameters")
#: The flags list_certificates() hides a certificate for: an item about a certificate the
#: register does not show is not one anybody can open.
_HIDDEN_CERTIFICATE_FLAGS = ("archived", "superseded_duplicate", "a1_test_fixture")


def _subject_on_record() -> Any:
    """The item is decided history, names nothing this can check, or its subject is still
    there to act on.

    related_entity_id is a loose uuid, not a foreign key, and nothing that removes a subject
    closes the items about it: deleting a document takes its certificates, a data reset
    empties a company's Compliance and Contracts tables, archiving hides a certificate. Each
    left its lapse alert or vendor block pending — on 28 Sep 2026 the top bar read
    "7 Pending", all Compliance, over a register holding no certificates. Applied in SQL, so
    the LIMIT counts only items a person can act on and orphans cannot crowd live ones out.
    A site, a document or no subject at all cannot be proved gone, so those stay listed.

    A retired vendor is not on record either (Hussain, 12 Oct 2026): its row stays for history,
    but nothing about it is to be acted on. That covers the items naming it only in their
    payload — invoice flags, staleness flags, a legacy-id passport share — as well as by subject.
    """
    q, c = ApprovalsQueueItem, ComplianceCertificate
    hidden = or_(*[
        func.coalesce(c.raw_metadata[flag].astext, "").notin_(["", "false", "0"])
        for flag in _HIDDEN_CERTIFICATE_FLAGS
    ])
    payload_vendor = q.payload["vendor_id"].astext
    subject_there = or_(
        q.status != "pending",
        q.related_entity_id.is_(None),
        q.related_entity_type.is_(None),
        q.related_entity_type.notin_(_CHECKED_SUBJECTS),
        and_(q.related_entity_type == "compliance_certificate",
             exists().where(c.id == q.related_entity_id, ~hidden)),
        # Both sides as text: vendors.id is varchar on production and uuid on hoistra_test,
        # and casting only the item's side raised "uuid = character varying" there. The
        # vendors row is read unaliased, so the live test names it by its table name.
        and_(q.related_entity_type == "vendor",
             exists().where(cast(_VENDORS.c.id, String) == cast(q.related_entity_id, String),
                            text(live_vendor_sql("vendors")))),
        and_(q.related_entity_type == "energy_anomaly",
             exists().where(EnergyAnomaly.id == q.related_entity_id)),
        and_(q.related_entity_type == "contract_sla_parameters",
             exists().where(ContractSlaParameters.id == q.related_entity_id)),
    )
    payload_vendor_live = or_(
        q.status != "pending",
        payload_vendor.is_(None),
        payload_vendor.not_in(text(deleted_vendor_ids_sql()).columns(column("id", String))),
    )
    return and_(subject_there, payload_vendor_live)


#: How many of the company's newest rows a narrowed queue is cut from, when the caller holds some
#: buildings or some pages (15 Dec 2026: a company holds ~2,800 pending items; narrowing the newest
#: 500 left a portfolio's older ones out).
_SCOPED_READ = 3000


def _refuse_unheld_item(pages: Any, item: Any) -> None:
    """403 when a queue item belongs to a page the caller does not hold. Deciding an item, or
    sending the draft about it, is acting on that page's register."""
    if page_filter.approval_allowed(pages, item):
        return
    from fastapi import HTTPException  # local: this module is otherwise framework-free

    owners = page_filter.approval_pages(getattr(item, "source_feature", None),
                                        getattr(item, "related_entity_type", None))
    raise HTTPException(status_code=403,
                        detail=page_filter.refusal_detail(owners[0] if owners else None))


async def list_queue(
    session: AsyncSession,
    *,
    organization_id: UUID | None = None,
    status: str | None = "pending",
    source_feature: str | None = None,
    limit: int = 100,
    offset: int = 0,
    scope: Any | None = None,
) -> list[ApprovalsQueueItem]:
    # ``offset`` starts the page further back, so a caller can read past the newest 500 (25 Dec
    # 2026): the decision queue ranks the oldest first, and those were the ones never read.
    #
    # A caller held to some pages keeps only the rows those pages own (shared/page_filter.py).
    # The cut to `limit` is made after that, from a wider read, so held rows that sit behind
    # unheld ones are not lost. A caller with every page reads exactly what they always did.
    pages = getattr(scope, "pages", None) if scope is not None else None
    # The same for a caller narrowed to some buildings (allocation or the scope bar, 15 Dec 2026):
    # the newest `limit` rows of the whole company, narrowed afterwards, left a portfolio's older
    # items out of its own queue.
    restricted = scope is not None and getattr(scope, "restricted", False)
    # Narrowed after the read, so for those callers the page is cut here and not in the SQL.
    narrowed = restricted or pages is not None
    end = int(offset) + int(limit)
    # The id settles items raised in the same instant, so two pages never share one.
    q = (select(ApprovalsQueueItem).where(_subject_on_record())
         .order_by(ApprovalsQueueItem.created_at.desc(), ApprovalsQueueItem.id.desc())
         .limit(max(end, _SCOPED_READ) if narrowed else limit))
    if offset and not narrowed:
        q = q.offset(int(offset))
    if organization_id:
        q = q.where(ApprovalsQueueItem.organization_id == organization_id)
    if status:
        q = q.where(ApprovalsQueueItem.status == status)
    if source_feature:
        q = q.where(ApprovalsQueueItem.source_feature == source_feature)
    items = list((await session.execute(q)).scalars().all())
    if restricted:
        items = await _restrict_queue_by_building(session, items, scope)
    if pages is not None:
        items = page_filter.approvals(items, pages)
    return items[int(offset):end] if narrowed else items[:limit]


async def _restrict_queue_by_building(
    session: AsyncSession, items: list[ApprovalsQueueItem], scope: Any
) -> list[ApprovalsQueueItem]:
    """Narrows the unified queue to a building-restricted caller's allocation.

    ``related_entity_type`` names what a queue item is about, and only two of the values
    it takes are ever building- or site-specific: ``compliance_certificate`` (resolved via
    the certificate's own building_id, same rule list_certificates() applies) and
    ``energy_anomaly`` (which names its building directly — the column was called site_id
    until Sep 2026 and never held a site id, and reading it as one dropped every energy
    anomaly from a restricted queue).

    Since 15 Dec 2026 the rest are placed too (Hussain: with a portfolio picked, "I don't want to
    see any other information except the selected things" - the queue still held 338 vendor, 45
    contract and 21 invoice items from every building):
      work_order               its work order's building
      invoice                  its invoice's building (company + invoice_ref), else its vendor's
      vendor (incl. cost alerts), contract_sla_parameters
                               the vendor's footprint on the buildings in view - a certificate,
                               a work order or an invoice there (access.VENDORS_ON_BUILDINGS_SQL,
                               the rule every vendor-keyed read narrows by)
      no subject at all        a company-wide figure (maintenance KPIs): not shown narrowed
    Types this queue does not carry today (document, site, asset_criticality,
    meter_reading_gap, energy_recommendation) are left as they were.
    """
    from ..models import ComplianceCertificate, EnergyAnomaly

    cert_ids = [i.related_entity_id for i in items if i.related_entity_type == "compliance_certificate" and i.related_entity_id]
    anomaly_ids = [i.related_entity_id for i in items if i.related_entity_type == "energy_anomaly" and i.related_entity_id]

    cert_building: dict[str, str | None] = {}
    if cert_ids:
        rows = (
            await session.execute(
                select(ComplianceCertificate.id, ComplianceCertificate.building_id).where(
                    ComplianceCertificate.id.in_(cert_ids)
                )
            )
        ).all()
        cert_building = {str(cid): (str(bid) if bid else None) for cid, bid in rows}

    # An energy anomaly names its building directly. The column was called site_id until
    # Sep 2026 and never held a site id, and this code took the name at its word: it looked
    # the value up in a site-to-buildings map, matched nothing, and so dropped every energy
    # anomaly from a restricted caller's queue. The building is the answer already.
    anomaly_building: dict[str, str | None] = {}
    if anomaly_ids:
        rows = (
            await session.execute(
                select(EnergyAnomaly.id, EnergyAnomaly.building_id).where(EnergyAnomaly.id.in_(anomaly_ids))
            )
        ).all()
        anomaly_building = {str(aid): (str(bid) if bid else None) for aid, bid in rows}

    placed = await _queue_placements(session, items, scope)

    out: list[ApprovalsQueueItem] = []
    for item in items:
        verdict = placed.get(str(item.id))
        if verdict is not None:
            if verdict:
                out.append(item)
            continue
        if item.related_entity_type == "compliance_certificate":
            bid = cert_building.get(str(item.related_entity_id))
            if bid and scope.allows_building(bid):
                out.append(item)
            continue
        if item.related_entity_type == "energy_anomaly":
            bid = anomaly_building.get(str(item.related_entity_id))
            if bid and scope.allows_building(bid):
                out.append(item)
            continue
        out.append(item)
    return out


#: Queue item types placed by _queue_placements, and the vendor-keyed ones among them.
_VENDOR_KEYED = frozenset({"vendor", "contract_sla_parameters"})


async def _queue_placements(session: AsyncSession, items: list[Any], scope: Any) -> dict[str, bool]:
    """Whether each work-order, invoice, vendor, contract or subject-less item is in the buildings
    in view: {item id: shown}. Items of other types are not in the answer (the caller decides)."""
    from ..engines.auth.access import VENDORS_ON_BUILDINGS_SQL

    allowed = [str(b) for b in (getattr(scope, "building_ids", None) or ())]
    payload = lambda i: (getattr(i, "payload", None) or {})  # noqa: E731
    out: dict[str, bool] = {}

    wo_ids = [str(i.related_entity_id) for i in items if i.related_entity_type == "work_order" and i.related_entity_id]
    wo_building: dict[str, str | None] = {}
    if wo_ids:
        rows = (await session.execute(text(
            "SELECT id::text AS id, building_id::text AS b FROM plenum_cafm.work_orders WHERE id::text = ANY(CAST(:ids AS text[]))"
        ), {"ids": wo_ids})).mappings().all()
        wo_building = {r["id"]: r["b"] for r in rows}

    refs = sorted({str(payload(i).get("invoice_ref")) for i in items
                   if i.related_entity_type == "invoice" and payload(i).get("invoice_ref")})
    inv_building: dict[tuple[str, str], str | None] = {}
    if refs:
        rows = (await session.execute(text(
            "SELECT organization_id::text AS o, invoice_ref AS r, building_id::text AS b FROM plenum_cafm.invoices"
            " WHERE invoice_ref = ANY(CAST(:refs AS text[]))"
        ), {"refs": refs})).mappings().all()
        inv_building = {(r["o"] or "", r["r"]): r["b"] for r in rows}

    param_ids = [str(i.related_entity_id) for i in items if i.related_entity_type == "contract_sla_parameters" and i.related_entity_id]
    param_vendor: dict[str, str | None] = {}
    if param_ids:
        rows = (await session.execute(text(
            "SELECT id::text AS id, vendor_id::text AS v FROM plenum_cafm.contract_sla_parameters WHERE id::text = ANY(CAST(:ids AS text[]))"
        ), {"ids": param_ids})).mappings().all()
        param_vendor = {r["id"]: r["v"] for r in rows}

    footprint: set[str] = set()
    if allowed and any(i.related_entity_type in _VENDOR_KEYED or i.related_entity_type == "invoice" for i in items):
        rows = (await session.execute(text(
            "SELECT DISTINCT v.vendor_id::text AS v FROM " + VENDORS_ON_BUILDINGS_SQL.format(key="qb") + " v"
        ), {"qb": allowed})).mappings().all()
        footprint = {r["v"] for r in rows if r["v"]}

    for i in items:
        t, key, pv = i.related_entity_type, str(i.id), payload(i).get("vendor_id")
        if t == "work_order":
            b = wo_building.get(str(i.related_entity_id)) or payload(i).get("building_id")
            out[key] = bool(b) and scope.allows_building(b)
        elif t == "invoice":
            b = inv_building.get((str(i.organization_id or ""), str(payload(i).get("invoice_ref") or "")))
            out[key] = scope.allows_building(b) if b else bool(pv) and str(pv) in footprint
        elif t == "vendor":
            out[key] = str(i.related_entity_id) in footprint or (bool(pv) and str(pv) in footprint)
        elif t == "contract_sla_parameters":
            v = param_vendor.get(str(i.related_entity_id)) or pv
            out[key] = bool(v) and str(v) in footprint
        elif not t:
            out[key] = False
    return out


def _vendors_named_by(item: Any) -> list[tuple[str, str]]:
    """The vendors an item is about or would write to, each with how the refusal names it.

    By subject, and by payload, where a legacy id ("V-01") rides because related_entity_id is a
    uuid. A booking request's recommended contractors are not here: see _booking_all_retired."""
    payload = getattr(item, "payload", None) or {}
    named: list[tuple[str, str]] = []
    subject = getattr(item, "related_entity_id", None)
    if getattr(item, "related_entity_type", None) == "vendor" and subject:
        named.append((str(subject), "This vendor"))
    if payload.get("vendor_id"):
        named.append((str(payload["vendor_id"]), "This vendor"))
    out: list[tuple[str, str]] = []
    for vendor_id, who in named:
        if vendor_id.strip() and vendor_id not in {v for v, _ in out}:
            out.append((vendor_id, who))
    return out


async def _booking_all_retired(session: AsyncSession, item: Any) -> bool:
    """Whether a booking request has recommended contractors and every one has been deleted.

    The same rule booking.fulfill_booking_on_approve books by: a retired recommendation is
    passed over for the next live one. Refusing when only the TOP one was retired stopped the
    approve before that could happen (review, 12 Oct 2026). An entry naming no vendor id
    counts as live, as it does there."""
    if getattr(item, "item_type", None) != "booking_request":
        return False
    recommended = (getattr(item, "payload", None) or {}).get("recommended_vendors") or []
    if not isinstance(recommended, list) or not recommended:
        return False
    for rec in recommended:
        if not (isinstance(rec, dict) and await is_deleted_vendor(session, rec.get("vendor_id"))):
            return False
    return True


async def _retired_vendor_named_by(
    session: AsyncSession, item: Any, *, what: str
) -> dict[str, Any] | None:
    """The refusal for an item whose vendor has been deleted, before anything is sent for it.

    Pending is not enforced on these calls — a send or a decision reaches an item by id whatever
    its status, and deleting a vendor closes its items rather than removing them — so the
    vendor's own status is what stops mail to a deleted vendor. Read the way a read is: a status
    that cannot be read does not hold up a send to a vendor nobody has deleted."""
    for vendor_id, who in _vendors_named_by(item):
        if await is_deleted_vendor(session, vendor_id):
            log.info("approvals.refused_deleted_vendor", queue_item_id=str(getattr(item, "id", "")),
                     vendor_id=vendor_id[:100])
            return {"ok": False, "reason": VENDOR_DELETED,
                    "error": f"{who} has been deleted, so {what}."}
    if await _booking_all_retired(session, item):
        log.info("approvals.refused_deleted_vendor", queue_item_id=str(getattr(item, "id", "")),
                 vendor_id="recommended_vendors")
        return {"ok": False, "reason": VENDOR_DELETED,
                "error": f"The contractor this booking would go to has been deleted, so {what}."}
    return None


async def decide_queue_item(
    session: AsyncSession,
    item_id: UUID,
    *,
    decision: str,
    pm_notes: str | None = None,
    edited_payload: dict[str, Any] | None = None,
    decided_by: UUID | None = None,
    prepare_email_handoff: bool = True,
    scope: Any | None = None,
) -> dict[str, Any]:
    item = await session.get(ApprovalsQueueItem, item_id)
    if not item:
        return {"ok": False, "error": "queue item not found"}
    # Another company's item does not exist for the caller: the four decide routes arrive
    # here with an id alone. A superadmin decides any company's item, as before.
    if (scope is not None and not getattr(scope, "is_superadmin", False)
            and getattr(scope, "organization_id", None) is not None
            and str(item.organization_id or "") != str(scope.organization_id)):
        return {"ok": False, "error": "queue item not found"}
    # The four decide routes all arrive here with an item id and nothing else, so this is the
    # one place that can tell a compliance holder from deciding an energy item by its id.
    if scope is not None:
        _refuse_unheld_item(getattr(scope, "pages", None), item)

    decision_l = decision.lower()
    if decision_l not in {"approve", "edit", "dismiss"}:
        return {"ok": False, "error": "decision must be approve | edit | dismiss"}

    # Approving is what sends — the email handoff, the booking to the contractor. An item about
    # a deleted vendor can still be dismissed, which is how it leaves the queue.
    if decision_l == "approve":
        refused = await _retired_vendor_named_by(
            session, item, what="this can no longer be approved. Dismiss it instead")
        if refused:
            return refused

    # Edit = save PM corrections and KEEP pending (do not vanish from Approvals rail).
    if decision_l == "edit":
        if edited_payload:
            item.payload = {**(item.payload or {}), **edited_payload}
            if edited_payload.get("extracted") and isinstance(edited_payload["extracted"], dict):
                prev_ex = dict((item.payload or {}).get("extracted") or {})
                item.payload["extracted"] = {**prev_ex, **edited_payload["extracted"]}
            # Flatten common cert fields into payload.extracted for the rail
            ex = dict((item.payload or {}).get("extracted") or {})
            for key in (
                "certificate_number",
                "issue_date",
                "expiry_date",
                "inspector_name",
                "result",
                "defects_found",
                "remedial_actions",
            ):
                if edited_payload.get(key) is not None:
                    ex[key] = edited_payload[key]
            if ex:
                item.payload = {**(item.payload or {}), "extracted": ex}
            if edited_payload.get("email_draft"):
                item.email_draft = edited_payload["email_draft"]
        item.status = "pending"
        item.pm_notes = pm_notes or item.pm_notes
        item.updated_at = datetime.now(timezone.utc)
        # Apply field corrections to draft certificate without finalising
        if (
            item.source_feature == "A"
            and item.item_type == "certificate_confirm"
            and item.related_entity_id
            and edited_payload
        ):
            from ..models import ComplianceCertificate
            from ..engines.compliance.lifecycle import compute_certificate_status
            from datetime import date as date_cls

            cert = await session.get(ComplianceCertificate, item.related_entity_id)
            if cert:
                if edited_payload.get("certificate_number"):
                    cert.certificate_number = str(edited_payload["certificate_number"])
                    cert.certificate_ref = cert.certificate_number
                if edited_payload.get("inspector_name"):
                    cert.inspector_name = str(edited_payload["inspector_name"])
                for date_key, attr in (("issue_date", "issue_date"), ("expiry_date", "expiry_date")):
                    raw = edited_payload.get(date_key)
                    if not raw:
                        continue
                    try:
                        parsed = date_cls.fromisoformat(str(raw)[:10])
                        setattr(cert, attr, parsed)
                    except ValueError:
                        pass
                if cert.expiry_date:
                    life = compute_certificate_status(cert.expiry_date)
                    cert.status = life.status
                    cert.days_to_expiry = life.days_to_expiry
                cert.updated_at = datetime.now(timezone.utc)
        await write_audit(
            session,
            actor=f"user:{decided_by}" if decided_by else "user:pm",
            action_type="approvals_queue.edit",
            source_feature=item.source_feature,
            organization_id=item.organization_id,
            output_payload={"queue_item_id": str(item.id), "status": item.status},
            detail={"pm_notes": pm_notes, "edited_payload": edited_payload},
        )
        await session.commit()
        return {
            "ok": True,
            "queue_item_id": str(item.id),
            "status": item.status,
            "message": "Edits saved — item remains pending until Approve or Dismiss.",
        }

    if decision_l == "dismiss":
        item.status = "dismissed"
    else:
        item.status = "approved"

    item.pm_notes = pm_notes
    item.decided_by = decided_by
    item.decided_at = datetime.now(timezone.utc)
    item.updated_at = datetime.now(timezone.utc)

    # Ladder acknowledge / booking approve → PM action trail on certificate
    if decision_l == "approve" and item.source_feature == "A" and item.related_entity_id:
        ladder_status = str(
            (item.payload or {}).get("status")
            or (item.email_draft or {}).get("status")
            or ""
        )
        payload = dict(item.payload or {})
        is_lapsed = ladder_status == "Lapsed" or (
            item.item_type == "alert" and "lapsed" in (item.summary or "").lower()
        )
        if is_lapsed:
            await apply_pm_action_track(
                session,
                related_entity_type=item.related_entity_type,
                related_entity_id=item.related_entity_id,
                renewal_initiated=True,
                queue_item_id=item.id,
            )
            payload["renewal_initiated"] = True
            payload["renewal_initiated_at"] = datetime.now(timezone.utc).isoformat()
            payload["pm_action_status"] = "Renewal initiated"
            item.payload = payload
        elif ladder_status in {"Due for Renewal", "Overdue", "Critical"} or item.item_type in {
            "booking_request",
        }:
            await apply_pm_action_track(
                session,
                related_entity_type=item.related_entity_type,
                related_entity_id=item.related_entity_id,
                booking_approved=True,
                renewal_initiated=ladder_status == "Critical",
                queue_item_id=item.id,
            )
            payload["booking_approved"] = True
            if ladder_status == "Critical":
                payload["renewal_initiated"] = True
                payload["pm_action_status"] = "Renewal initiated"
            else:
                payload["pm_action_status"] = "Booking approved — renewal in progress"
            item.payload = payload
            # Send contractor booking email + ICS (communication workflow, not a WO)
            if item.item_type == "booking_request" or ladder_status in {
                "Due for Renewal",
                "Overdue",
                "Critical",
            }:
                from ..engines.compliance.booking import fulfill_booking_on_approve

                booking_result = await fulfill_booking_on_approve(session, item)
                payload = dict(item.payload or {})
                payload["booking_fulfillment"] = booking_result.get("booking")
                item.payload = payload
        else:
            item.payload = payload

    # Feature A: approving a draft extract finalises the certificate (HITL gate).
    if (
        decision_l == "approve"
        and item.source_feature == "A"
        and item.item_type == "certificate_confirm"
        and item.related_entity_id
    ):
        from ..models import ComplianceCertificate

        cert = await session.get(ComplianceCertificate, item.related_entity_id)
        if cert:
            meta = dict(cert.raw_metadata or {})
            meta["confirmed_by_pm"] = True
            meta["requires_pm_confirmation"] = False
            meta.pop("draft", None)
            if edited_payload:
                if edited_payload.get("certificate_number"):
                    cert.certificate_number = str(edited_payload["certificate_number"])
                    cert.certificate_ref = cert.certificate_number
                if edited_payload.get("inspector_name"):
                    cert.inspector_name = str(edited_payload["inspector_name"])
                if edited_payload.get("result"):
                    cert.result = str(edited_payload["result"])
                if edited_payload.get("defects_found") is not None:
                    cert.defects_found = str(edited_payload["defects_found"])
                if edited_payload.get("remedial_actions") is not None:
                    cert.remedial_actions = str(edited_payload["remedial_actions"])
                from datetime import date as date_cls
                from ..engines.compliance.lifecycle import compute_certificate_status

                for date_key, attr in (("issue_date", "issue_date"), ("expiry_date", "expiry_date")):
                    raw = edited_payload.get(date_key)
                    if not raw:
                        continue
                    try:
                        setattr(cert, attr, date_cls.fromisoformat(str(raw)[:10]))
                    except ValueError:
                        pass
                if cert.expiry_date:
                    life = compute_certificate_status(cert.expiry_date)
                    cert.status = life.status
                    cert.days_to_expiry = life.days_to_expiry
                    if not meta.get("confirmed_by_pm"):
                        pass
                    else:
                        cert.insurance_risk_flag = life.insurance_risk_flag
            cert.raw_metadata = meta
            cert.updated_at = datetime.now(timezone.utc)
            # Fail/Advisory after confirm → open remedial + queue Action Required
            result_val = cert.result
            if result_val in {"Fail", "Advisory"}:
                cert.remedial_status = "Open"
                rem = await enqueue_approval(
                    session,
                    source_feature="A",
                    item_type="remedial",
                    summary=(
                        f"Remedial action required — {cert.certificate_type_code or cert.cert_type} "
                        f"result={result_val}"
                    ),
                    severity="Action required",
                    organization_id=item.organization_id or cert.organization_id or cert.org_id,
                    related_entity_type="compliance_certificate",
                    related_entity_id=cert.id,
                    payload={
                        "certificate_id": str(cert.id),
                        "defects_found": cert.defects_found,
                        "remedial_actions": cert.remedial_actions,
                        "note": "PM manages remedial via existing FM channel — no WO auto-created.",
                    },
                )
                log.info(
                    "approvals.certificate_confirm.remedial_opened",
                    certificate_id=str(cert.id),
                    queue_item_id=str(rem.id),
                )

    email_result = None
    already_sent = bool((item.payload or {}).get("email_sent"))
    # Ladder alerts send email via Send-to-PM first; don't overwrite approved → handoff_ready
    if (
        decision_l in {"approve", "edit"}
        and prepare_email_handoff
        and item.email_draft
        and not already_sent
        and item.item_type in {
            "certificate_confirm",
            "vendor_email",
            "forgery_alert",
            "verification_human",
        }
    ):
        mode = (settings.email_delivery_mode or "handoff").lower()
        if mode == "platform_send":
            # Legacy / future ops path — not the Phase 2 product default (PRD Q1).
            email_result = await send_platform_email(
                session,
                organization_id=item.organization_id,
                queue_item_id=item.id,
                to_address=item.email_draft.get("to") or settings.default_pm_email,
                subject=item.email_draft.get("subject") or item.summary,
                body=item.email_draft.get("body") or "",
            )
            if email_result.get("ok"):
                item.status = "sent"
        else:
            email_result = build_email_handoff(item.email_draft)
            item.status = "handoff_ready"
            await session.flush()
            session.add(
                OpsEmailLog(
                    id=uuid4(),
                    organization_id=item.organization_id,
                    queue_item_id=item.id,
                    to_address=email_result.get("to") or "",
                    subject=email_result.get("subject") or "",
                    body=email_result.get("body") or "",
                    status="handoff",
                    sent_at=datetime.now(timezone.utc),
                )
            )

    await write_audit(
        session,
        actor=f"user:{decided_by}" if decided_by else "user:pm",
        action_type=f"approvals_queue.{decision_l}",
        source_feature=item.source_feature,
        organization_id=item.organization_id,
        output_payload={"queue_item_id": str(item.id), "status": item.status},
        detail={"pm_notes": pm_notes, "email": email_result},
    )
    await session.commit()
    return {
        "ok": True,
        "queue_item_id": str(item.id),
        "status": item.status,
        "email": email_result,
        "renewal_initiated": bool((item.payload or {}).get("renewal_initiated")),
        "pm_action_status": (item.payload or {}).get("pm_action_status"),
        "email_sent": bool((item.payload or {}).get("email_sent")),
    }


REMINDER_PREFIX = "Reminder: "


def base_subject(subject: str) -> str:
    """The request a subject is about, without any number of "Reminder: " in front."""
    s = (subject or "").strip()
    while s.lower().startswith(REMINDER_PREFIX.lower()):
        s = s[len(REMINDER_PREFIX):].strip()
    return s


async def sent_email_history(
    session: AsyncSession, *, subject: str, organization_id: UUID | None, limit: int = 10,
) -> dict[str, Any]:
    """The emails this company actually sent for one request - the original and its reminders,
    newest first. Only status "sent": a dry run or a handoff did not reach anyone, so it is not
    something to remind about. No company, no history (a platform-wide answer would name
    another company's recipients)."""
    base = base_subject(subject)
    out: dict[str, Any] = {"ok": True, "subject": base, "count": 0, "items": []}
    if not organization_id or not base:
        return out
    rows = (await session.execute(
        select(OpsEmailLog.to_address, OpsEmailLog.subject, OpsEmailLog.sent_at)
        .where(OpsEmailLog.organization_id == organization_id,
               OpsEmailLog.status == "sent",
               func.lower(OpsEmailLog.subject).in_([base.lower(), (REMINDER_PREFIX + base).lower()]))
        .order_by(OpsEmailLog.sent_at.desc().nullslast())
        .limit(limit))).all()
    items = [{"to": r[0], "subject": r[1], "sent_at": r[2].isoformat() if r[2] else None,
              "reminder": base_subject(r[1]) != (r[1] or "").strip()} for r in rows]
    originals = [i for i in items if not i["reminder"]]
    out.update({
        "count": len(items), "items": items,
        "reminders": sum(1 for i in items if i["reminder"]),
        "first_sent_at": (originals[-1] if originals else items[-1])["sent_at"] if items else None,
        "last_sent_at": items[0]["sent_at"] if items else None,
        "last_to": items[0]["to"] if items else None,
    })
    return out


#: A retired vendor has no address to send to: it answers like one that does not exist.
_VENDOR_ROW = (
    "SELECT v.id::text AS id, v.vendor_name, to_jsonb(v)->>'organization_id' AS organization_id"
    " FROM plenum_cafm.vendors v WHERE v.id::text = :vid AND " + live_vendor_sql("v")
    + "{scope} LIMIT 1"
)


async def vendor_contact(
    session: AsyncSession,
    *,
    vendor_id: str | None,
    organization_id: UUID | None,
    building_ids: tuple[UUID, ...] | None,
    is_superadmin: bool = False,
) -> dict[str, Any]:
    """Where a draft to this vendor may be sent — the Decision queue's drafts fill their To line
    from it, and they are sent for real.

    The address is the one ``vendor_contacts`` gives the Assets drafts: the primary contact, or
    the only one; several and none marked primary is no address and the candidates, for the
    reader to choose from. Reads only. A vendor in another company — or one whose row names no
    company, which cannot be shown to be the caller's — answers exactly like a vendor that does
    not exist, and so does one with no footprint on the buildings a restricted user may see.
    """
    from ..engines.auth import access
    from ..engines.energy import asset_intelligence as ai  # local: avoids an import cycle

    vid = str(vendor_id or "").strip()
    # No company in scope is not "every company": only a superadmin reads across companies.
    if not vid or (organization_id is None and not is_superadmin):
        return {"ok": False, "reason": "not_found"}
    scope_sql, params = access.vendor_predicate(building_ids, "v.id", prefix="vc")
    try:
        async with session.begin_nested():
            row = (await session.execute(
                text(_VENDOR_ROW.format(scope=scope_sql)), {"vid": vid, **params},
            )).mappings().first()
    except Exception as exc:  # noqa: BLE001 — a read that failed is not a vendor that is missing
        log.warning("approvals.vendor_contact_unreadable", error=str(exc)[:200])
        return {"ok": False, "reason": "unreadable"}
    if not row:
        return {"ok": False, "reason": "not_found"}
    if organization_id is not None and str(row.get("organization_id") or "") != str(organization_id):
        return {"ok": False, "reason": "not_found"}
    found = await ai.vendor_contacts(session, row["id"])
    return {
        "ok": True,
        "vendor": {"id": row["id"], "name": row.get("vendor_name")},
        "email": found["email"],
        "candidates": found["candidates"],
        "written": False,
    }


async def send_platform_email(
    session: AsyncSession,
    *,
    to_address: str,
    subject: str,
    body: str,
    organization_id: UUID | None = None,
    queue_item_id: UUID | None = None,
    cc_address: str | None = None,
    attachments: list[dict[str, str]] | None = None,
    commit: bool = True,
    log_body: str | None = None,
    html_body: str | None = None,
) -> dict[str, Any]:
    """Platform sends email — Microsoft Graph (preferred) or SMTP.

    ``log_body`` is what gets written to ops_email_log in place of the message itself.
    Every email is recorded here, which is right for an audit trail and wrong for a
    message whose entire content is a live credential: a one-time code stored in a table
    anyone with read access can query is not one-time in any useful sense, and it outlives
    the ten minutes it was supposed to exist for. Callers sending a secret pass a redacted
    stand-in, so the record still proves an email went out and no longer contains the
    thing it was carrying.

    ``html_body`` is optional: when given, ``body`` is still sent as the plain-text
    alternative (SMTP's multipart/alternative, and what ``log_body`` redacts) and
    ``html_body`` is what a client capable of rendering it shows instead. Every account
    email that used to be a bare block of plain text with a raw link — the exact shape a
    spam filter is tuned to flag — now has a real, branded HTML part.
    """
    row = OpsEmailLog(
        id=uuid4(),
        organization_id=organization_id,
        queue_item_id=queue_item_id,
        to_address=to_address,
        subject=subject,
        body=log_body if log_body is not None else body,
        status="queued",
    )
    session.add(row)
    await session.flush()

    transport = email_transport()
    use_graph, use_smtp = transport == "graph", transport == "smtp"

    async def _persist() -> None:
        if commit:
            await session.commit()
        else:
            await session.flush()

    if settings.email_dry_run or (not use_graph and not use_smtp):
        row.status = "dry_run"
        row.sent_at = datetime.now(timezone.utc)
        await _persist()
        log.info(
            "email.dry_run",
            to=to_address,
            cc=cc_address,
            subject=subject,
            email_id=str(row.id),
            transport=transport,
            email_provider=settings.email_provider,
            attachments=len(attachments or []),
        )
        return {
            "ok": True,
            "status": "dry_run",
            "email_id": str(row.id),
            "to": to_address,
            "cc": cc_address,
            "subject": subject,
            "message": (
                f"Email queued to {to_address} (dry-run — set EMAIL_DRY_RUN=false and "
                "Azure Graph or SMTP credentials for live delivery)."
            ),
        }

    try:
        if use_graph:
            result = await send_via_microsoft_graph(
                to_address=to_address,
                subject=subject,
                body=html_body if html_body else body,
                cc_address=cc_address,
                attachments=attachments,
                html=bool(html_body),
            )
            from_addr = str(result.get("from") or settings.outlook_user_mail)
        else:
            import base64 as _b64

            user = (settings.smtp_user or "").strip()
            password = settings.smtp_password or ""
            msg = EmailMessage()
            from_addr = (settings.smtp_from or settings.outlook_user_mail or user).strip()
            if from_addr.endswith(".local") or not from_addr:
                from_addr = user
            msg["From"] = from_addr
            msg["To"] = to_address
            if cc_address:
                msg["Cc"] = cc_address
            msg["Subject"] = subject
            msg.set_content(body)
            if html_body:
                msg.add_alternative(html_body, subtype="html")
            for att in attachments or []:
                raw = att.get("content_base64") or ""
                if not raw:
                    continue
                data = _b64.b64decode(raw)
                ctype = att.get("content_type") or "application/octet-stream"
                maintype, _, subtype = ctype.partition("/")
                msg.add_attachment(
                    data,
                    maintype=maintype or "application",
                    subtype=(subtype.split(";")[0] or "octet-stream"),
                    filename=att.get("name") or "attachment",
                )
            recipients = [to_address]
            if cc_address:
                recipients.extend(
                    [p.strip() for p in cc_address.split(",") if p.strip()]
                )
            use_ssl = bool(settings.smtp_use_ssl) or int(settings.smtp_port) == 465

            # smtplib is blocking: run inline it would hold the event loop — and every
            # other request on this worker — for the whole exchange, up to the 30s timeout.
            def _smtp_send() -> None:
                if use_ssl:
                    with smtplib.SMTP_SSL(
                        settings.smtp_host, settings.smtp_port, timeout=30
                    ) as smtp:
                        smtp.login(user, password)
                        smtp.send_message(msg, to_addrs=recipients)
                else:
                    with smtplib.SMTP(
                        settings.smtp_host, settings.smtp_port, timeout=30
                    ) as smtp:
                        if settings.smtp_use_tls:
                            smtp.ehlo()
                            smtp.starttls()
                            smtp.ehlo()
                        smtp.login(user, password)
                        smtp.send_message(msg, to_addrs=recipients)

            await asyncio.to_thread(_smtp_send)
            result = {"ok": True, "provider": "smtp", "from": from_addr}

        row.status = "sent"
        row.sent_at = datetime.now(timezone.utc)
        await _persist()
        provider = result.get("provider") or "email"
        return {
            "ok": True,
            "status": "sent",
            "email_id": str(row.id),
            "to": to_address,
            "cc": cc_address,
            "subject": subject,
            "provider": provider,
            "message": f"Email sent to {to_address} via {provider} (from {from_addr})",
        }
    except Exception as exc:  # noqa: BLE001
        err = str(exc)[:1000]
        hint = ""
        if "5.7.57" in err or "not authenticated" in err.lower():
            hint = (
                " | Prefer Azure Graph: AZURE_TENANT_ID / AZURE_CLIENT_ID / "
                "AZURE_CLIENT_SECRET / OUTLOOK_USER_MAIL with Mail.Send."
            )
        if "Authorization_RequestDenied" in err or "ErrorAccessDenied" in err:
            hint = (
                " | Grant Microsoft Graph application permission Mail.Send "
                "and admin consent for this app registration."
            )
        row.status = "failed"
        row.error_message = (err + hint)[:1000]
        await _persist()
        log.error("email.send_failed", error=err, email_id=str(row.id))
        return {
            "ok": False,
            "status": "failed",
            "error": err + hint,
            "email_id": str(row.id),
        }


async def send_approval_email_draft(
    session: AsyncSession,
    *,
    to_address: str,
    subject: str,
    body: str,
    cc_address: str | None = None,
    queue_item_id: UUID | None = None,
    organization_id: UUID | None = None,
    pages: frozenset[str] | None = None,
) -> dict[str, Any]:
    """Send (or dry-run) a compliance alert draft to a PM email entered in the UI."""
    to_addr = (to_address or "").strip()
    if not to_addr or "@" not in to_addr:
        return {"ok": False, "error": "Enter a valid PM email address"}
    if not (subject or "").strip():
        return {"ok": False, "error": "Subject is required"}
    if not (body or "").strip():
        return {"ok": False, "error": "Body is required"}

    org_id = organization_id
    item = None
    if queue_item_id:
        item = await session.get(ApprovalsQueueItem, queue_item_id)
        # The item is looked up by id alone, and what follows writes the recipient and the
        # "sent" marks onto it and its siblings — so an id from another company is refused
        # here, before anything is written or sent, rather than recorded against that company.
        # An item naming no company is refused to a company too: its queue lists only items
        # carrying its id, so such an item was never on its screen.
        if (item is not None and org_id is not None
                and str(item.organization_id or "") != str(org_id)):
            return {"ok": False, "error": "That queue item is not in your company."}
        if item is not None:
            _refuse_unheld_item(pages, item)
        # Before the recipient is written onto the item: a draft about a deleted vendor is not
        # sent, handed off or recorded (Hussain, 12 Oct 2026).
        if item is not None:
            refused = await _retired_vendor_named_by(session, item, what="nothing was sent")
            if refused:
                return refused
        if item:
            org_id = org_id or item.organization_id
            # Persist chosen recipient on the draft for audit
            draft = dict(item.email_draft or {})
            draft["to"] = to_addr
            if cc_address:
                draft["cc_senior"] = cc_address
            item.email_draft = draft
            item.updated_at = datetime.now(timezone.utc)

    mode = (settings.email_delivery_mode or "handoff").lower()
    if mode != "platform_send":
        # PRD Q1: the platform drafts, the PM sends from their own client. decide_queue_item()
        # has honoured that since Phase 2; this path — what the dock's "Approve & send" posts
        # to — went straight to the platform sender whatever the mode said, so a deployment
        # that had chosen handoff still sent vendor mail from the shared mailbox the moment
        # someone pressed the button. The handoff is on the record exactly as a send would
        # be: one ops_email_log row, one audit row, then the mailto for the reader's client.
        handoff = build_email_handoff({
            "to": to_addr,
            "subject": subject.strip(),
            "body": body,
            "cc": (cc_address or "").strip() or None,
        })
        if item is not None:
            # Not last_sent_at: queue_item_to_dict() reads that as email_sent_at, and the
            # Approvals rail would show a sent timestamp for mail that never left here.
            draft = dict(item.email_draft or {})
            draft["last_handoff_at"] = datetime.now(timezone.utc).isoformat()
            item.email_draft = draft
        session.add(
            OpsEmailLog(
                id=uuid4(),
                organization_id=org_id,
                queue_item_id=queue_item_id,
                to_address=to_addr,
                subject=subject.strip(),
                body=body,
                status="handoff",
                sent_at=datetime.now(timezone.utc),
            )
        )
        await write_audit(
            session,
            actor="user:pm",
            action_type="approvals_queue.email_handoff",
            source_feature=item.source_feature if item else "A",
            organization_id=org_id,
            output_payload={
                "queue_item_id": str(queue_item_id) if queue_item_id else None,
                "to": to_addr,
                "cc": cc_address,
                "status": "handoff",
            },
            detail={"subject": subject[:200]},
        )
        await session.commit()
        return {
            "ok": True,
            "status": "handoff",
            "handoff": handoff,
            "pm_action_status": None,
            "email_sent_to": None,
        }

    if item is not None:
        # Stamped on the road that sends, and only there: this is what the Approvals rail
        # shows as the sent time.
        draft = dict(item.email_draft or {})
        draft["last_sent_at"] = datetime.now(timezone.utc).isoformat()
        item.email_draft = draft

    result = await send_platform_email(
        session,
        to_address=to_addr,
        subject=subject.strip(),
        body=body,
        cc_address=(cc_address or "").strip() or None,
        organization_id=org_id,
        queue_item_id=queue_item_id,
    )
    await write_audit(
        session,
        actor="user:pm",
        action_type="approvals_queue.email_send",
        source_feature=item.source_feature if item else "A",
        organization_id=org_id,
        output_payload={
            "queue_item_id": str(queue_item_id) if queue_item_id else None,
            "to": to_addr,
            "cc": cc_address,
            "status": result.get("status"),
            "email_id": result.get("email_id"),
        },
        detail={"subject": subject[:200]},
    )
    if item and result.get("ok"):
        # Keep pending so PM can still Acknowledge in Approvals; mark payload sent
        payload = dict(item.payload or {})
        sent_at = datetime.now(timezone.utc).isoformat()
        payload["email_sent"] = True
        payload["email_sent_status"] = result.get("status")
        payload["email_sent_to"] = to_addr
        payload["email_sent_at"] = sent_at
        payload["pm_action_status"] = "Email sent to PM for action"
        payload["pm_action_track"] = list(payload.get("pm_action_track") or []) + [
            {
                "at": sent_at,
                "event": "email_sent_to_pm",
                "to": to_addr,
                "status": result.get("status"),
            }
        ]
        item.payload = payload
        await apply_pm_action_track(
            session,
            related_entity_type=item.related_entity_type,
            related_entity_id=item.related_entity_id,
            email_sent_to=to_addr,
            email_status=str(result.get("status") or ""),
            queue_item_id=item.id,
        )
        # Sync siblings (confirm + ladder) for same certificate so Bell Review state matches
        if item.related_entity_id is not None:
            # Inside the item's own company: a vendor row is not always one company's, and
            # this marks every sibling it finds as sent to this company's recipient.
            siblings = (
                await session.execute(
                    select(ApprovalsQueueItem).where(
                        ApprovalsQueueItem.status == "pending",
                        ApprovalsQueueItem.related_entity_type == item.related_entity_type,
                        ApprovalsQueueItem.related_entity_id == item.related_entity_id,
                        ApprovalsQueueItem.organization_id == item.organization_id,
                        ApprovalsQueueItem.id != item.id,
                    )
                )
            ).scalars().all()
            for sib in siblings:
                sp = dict(sib.payload or {})
                sp["email_sent"] = True
                sp["email_sent_status"] = result.get("status")
                sp["email_sent_to"] = to_addr
                sp["email_sent_at"] = sent_at
                sp["pm_action_status"] = "Email sent to PM for action"
                sib.payload = sp
                sd = dict(sib.email_draft or {})
                if sd:
                    sd["last_sent_at"] = sent_at
                    sd["to"] = to_addr
                    sib.email_draft = sd
                sib.updated_at = datetime.now(timezone.utc)
        await session.commit()
    return {
        **result,
        "pm_action_status": "Email sent to PM for action" if result.get("ok") else None,
        "email_sent_to": to_addr if result.get("ok") else None,
    }


def queue_item_to_dict(item: ApprovalsQueueItem) -> dict[str, Any]:
    payload = item.payload or {}
    return {
        "id": str(item.id),
        "organization_id": str(item.organization_id) if item.organization_id else None,
        "source_feature": item.source_feature,
        "item_type": item.item_type,
        "summary": item.summary,
        "severity": item.severity,
        "status": item.status,
        "payload": payload,
        "related_entity_type": item.related_entity_type,
        "related_entity_id": str(item.related_entity_id) if item.related_entity_id else None,
        "email_draft": item.email_draft,
        "pm_notes": item.pm_notes,
        "created_at": item.created_at.isoformat() if item.created_at else None,
        "decided_at": item.decided_at.isoformat() if item.decided_at else None,
        # Convenience for FE track strip
        "email_sent": bool(payload.get("email_sent")),
        "email_sent_to": payload.get("email_sent_to"),
        "email_sent_at": payload.get("email_sent_at")
        or (item.email_draft or {}).get("last_sent_at"),
        "email_sent_status": payload.get("email_sent_status"),
        "renewal_initiated": bool(payload.get("renewal_initiated")),
        "pm_action_status": payload.get("pm_action_status"),
    }
