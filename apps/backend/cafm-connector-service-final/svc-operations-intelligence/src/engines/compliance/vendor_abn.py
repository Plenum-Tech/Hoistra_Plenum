"""A vendor's Australian Business Number (25 Dec 2026).

None of the Australian vendors had one saved, so nobody could open the business's own page on
ABN Lookup and a licence holder could only be compared by name. It is kept in the vendor
master's ``company_registration_number``: an admin's to change, own company only, refused
unless its check digits are right, and recorded in the audit log with what it was before.

A database whose vendors table has no such column answers ``not_set_up`` instead of failing.
"""
from __future__ import annotations

from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from ...shared.approvals import PLATFORM_FEATURE, write_audit
from ...shared.vendor_identity import live_vendor_sql, vendor_link_refusal
from .register_links import abn_url, clean_abn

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
    return {"ok": True, "available": True, "vendors": [
        {"vendor_id": r["vendor_id"], "abn": clean_abn(r["number"]), "url": abn_url(r["number"])}
        for r in rows if clean_abn(r["number"])]}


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
    return {"ok": True, "vendor_id": row["id"], "abn": wanted, "url": abn_url(wanted)}
