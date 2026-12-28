"""A vendor's Australian Business Number (25 Dec 2026).

None of the Australian vendors had one saved, so nobody could open the business's own page on
ABN Lookup and a licence holder could only be compared by name. It is kept in the vendor
master's ``company_registration_number``: an admin's to change, own company only, refused
unless its check digits are right, and recorded in the audit log with what it was before.

With the free ABN Lookup access code set (channels/au_lookups.py) the number is looked up as it
is saved, and again whenever somebody asks. What it said is kept beside the UK register numbers,
as register ``abn``; it is for a person to read and changes nothing else.

A database whose vendors table has no such column answers ``not_set_up`` instead of failing.
"""
from __future__ import annotations

import json
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from ...core.logging import get_logger
from ...shared.approvals import PLATFORM_FEATURE, write_audit
from ...shared.vendor_identity import live_vendor_sql, vendor_link_refusal
from .channels import au_lookups
from .register_links import abn_url, clean_abn

log = get_logger(__name__)

ABN_CHANGED = "vendor.abn_changed"

NOT_SET_UP = {"ok": False, "reason": "not_set_up",
              "error": "Saving an ABN is not set up on this database yet."}

_COLUMN = """
    SELECT data_type FROM information_schema.columns
     WHERE table_schema = 'plenum_cafm' AND table_name = 'vendors'
       AND column_name = 'company_registration_number'"""

_LIST = f"""
    SELECT v.id::text AS vendor_id, to_jsonb(v)->>'company_registration_number' AS number
      FROM plenum_cafm.vendors v
     WHERE to_jsonb(v)->>'organization_id' = :org AND {live_vendor_sql('v')}
       AND to_jsonb(v)->>'company_registration_number' IS NOT NULL"""

_READ = """
    SELECT v.id::text AS id, to_jsonb(v)->>'vendor_name' AS name,
           to_jsonb(v)->>'company_registration_number' AS number
      FROM plenum_cafm.vendors v
     WHERE lower(v.id::text) = lower(:vid) AND to_jsonb(v)->>'organization_id' = :org
     LIMIT 1"""

#: Bound as text and cast, so the driver never asks for a Decimal. The column is numeric on one
#: database and may be text on another; an ABN is 11 digits with no leading zero, so it reads
#: back the same from either.
_SAVE = {
    kind: f"""
    UPDATE plenum_cafm.vendors SET company_registration_number = CAST(CAST(:number AS text) AS {kind}),
           updated_at = now()
     WHERE id::text = :vid"""
    for kind in ("numeric", "text")
}


#: What ABN Lookup last said, in the words the UK register numbers use for the same thing.
_SAID = {"confirmed": "confirmed", "name_differs": "name_differs", "no_name": "listed",
         "not_active": "not_active", "not_found": "not_found"}

_ANSWERS = """
    SELECT subject_id::text AS vendor_id, number, status, message, checked_at
      FROM plenum_cafm.official_register_numbers
     WHERE organization_id = CAST(:org AS uuid) AND subject_kind = 'vendor' AND register = 'abn'"""

_KEEP = """
    INSERT INTO plenum_cafm.official_register_numbers
        (id, organization_id, subject_kind, subject_id, register, number, status, message, evidence, checked_at)
    SELECT CAST(:id AS uuid), CAST(:org AS uuid), 'vendor', CAST(CAST(:vid AS text) AS uuid), 'abn',
           CAST(:number AS text), CAST(:status AS text), CAST(:message AS text), CAST(:evidence AS jsonb), now()
     WHERE EXISTS (SELECT 1 FROM plenum_cafm.vendors v WHERE v.id::text = CAST(:vid AS text)
                      AND to_jsonb(v)->>'company_registration_number' = CAST(:number AS text))
    ON CONFLICT (organization_id, subject_kind, subject_id, register) DO UPDATE SET
        number = EXCLUDED.number, status = EXCLUDED.status, message = EXCLUDED.message,
        evidence = EXCLUDED.evidence, checked_at = now(), updated_at = now()"""


async def _answers_kept(session: AsyncSession) -> bool:
    return (await session.execute(
        text("SELECT to_regclass('plenum_cafm.official_register_numbers')"))).scalar() is not None


def _said(row: Any) -> dict[str, Any]:
    at = row.get("checked_at")
    return {"status": row["status"], "message": row["message"],
            "checked_at": at.isoformat() if hasattr(at, "isoformat") else at}


async def _column_kind(session: AsyncSession) -> str | None:
    kind = (await session.execute(text(_COLUMN))).scalar()
    if kind is None:
        return None
    return "text" if "char" in kind or kind == "text" else "numeric"


async def list_abns(session: AsyncSession, *, organization_id: UUID | str) -> dict[str, Any]:
    """The company's vendors that hold a valid ABN. A number that is not one (a UK company
    number, say) is left out: this list is what ABN Lookup can open."""
    if await _column_kind(session) is None:
        return {"ok": True, "available": False, "vendors": []}
    rows = (await session.execute(text(_LIST), {"org": str(organization_id)})).mappings().all()
    said: dict[tuple[str, str], dict[str, Any]] = {}
    if rows and await _answers_kept(session):
        said = {(r["vendor_id"].lower(), r["number"]): _said(r) for r in (
            await session.execute(text(_ANSWERS), {"org": str(organization_id)})).mappings().all()}
    # An answer about the number that was saved before says nothing about this one.
    return {"ok": True, "available": True, "can_check": au_lookups.abn_ready(), "vendors": [
        {"vendor_id": r["vendor_id"], "abn": clean_abn(r["number"]), "url": abn_url(r["number"]),
         "check": said.get((r["vendor_id"].lower(), clean_abn(r["number"])))}
        for r in rows if clean_abn(r["number"])]}


async def check_vendor_abn(session: AsyncSession, *, organization_id: UUID | str,
                           vendor_id: str) -> dict[str, Any]:
    """Ask ABN Lookup about the vendor's saved ABN now, and keep the answer."""
    if not au_lookups.abn_ready():
        return {"ok": False, "reason": "needs_key",
                "error": "The automatic ABN check is waiting for a free access code."}
    if await _column_kind(session) is None:
        return dict(NOT_SET_UP)
    org = str(organization_id)
    row = (await session.execute(text(_READ), {"vid": str(vendor_id), "org": org})).mappings().first()
    abn = clean_abn(row["number"]) if row else None
    if not row:
        return {"ok": False, "reason": "vendor_not_found", "error": "No such vendor in your company."}
    if not abn:
        return {"ok": False, "reason": "no_abn", "error": "No ABN is saved for this vendor."}
    await session.commit()          # nothing held open while the service answers
    got = await au_lookups.check_abn(number=abn, name=row["name"])
    status, message = _SAID.get(got["outcome"]), got["evidence"]["message"]
    out = {"ok": True, "vendor_id": row["id"], "abn": abn, "url": abn_url(abn),
           "answered": status is not None, "said": message}
    if status and await _answers_kept(session):
        await session.execute(text(_KEEP), {
            "id": str(uuid4()), "org": org, "vid": row["id"], "number": abn, "status": status,
            "message": message, "evidence": json.dumps(got["evidence"])})
        await session.commit()
        held = [r for r in (await session.execute(text(_ANSWERS), {"org": org})).mappings().all()
                if r["vendor_id"].lower() == row["id"].lower() and r["number"] == abn]
        out["check"] = _said(held[0]) if held else None
    return out


async def save_abn(session: AsyncSession, *, organization_id: UUID | str, vendor_id: str,
                   abn: str | None, user_id: object | None) -> dict[str, Any]:
    """Saves the vendor's ABN, or clears it when none is given."""
    wanted = clean_abn(abn)
    if (abn or "").strip() and not wanted:
        return {"ok": False, "reason": "bad_abn",
                "error": "That is not a valid ABN. An ABN has 11 digits; check each one."}
    kind = await _column_kind(session)
    if kind is None:
        return dict(NOT_SET_UP)
    org = str(organization_id)
    refused = await vendor_link_refusal(session, vendor_id, org, what="its ABN cannot be changed")
    if refused:
        return refused
    row = (await session.execute(text(_READ), {"vid": str(vendor_id), "org": org})).mappings().first()
    if not row:
        return {"ok": False, "reason": "vendor_not_found", "error": "No such vendor in your company."}
    before = row["number"]
    # The column can hold another country's company number. That is not this screen's to wipe.
    if before and not clean_abn(before):
        return {"ok": False, "reason": "other_number",
                "error": "This vendor already has a different company number saved, so nothing was changed."}
    if clean_abn(before) != wanted:
        await session.execute(text(_SAVE[kind]), {"number": wanted, "vid": row["id"]})
        await write_audit(session, actor=str(user_id) if user_id else "hoistra-ui",
                          action_type=ABN_CHANGED, source_feature=PLATFORM_FEATURE,
                          organization_id=UUID(org),
                          detail={"vendor": {"id": row["id"], "name": row["name"]},
                                  "before": clean_abn(before), "after": wanted})
    await session.commit()
    if wanted and au_lookups.abn_ready():
        # Saved already: a lookup that goes wrong must not read as a save that did.
        try:
            checked = await check_vendor_abn(session, organization_id=org, vendor_id=row["id"])
            if checked.get("ok"):
                return checked
        except Exception as exc:  # noqa: BLE001
            log.warning("vendor_abn.not_checked", error=type(exc).__name__)
            await session.rollback()
    return {"ok": True, "vendor_id": row["id"], "abn": wanted, "url": abn_url(wanted)}
