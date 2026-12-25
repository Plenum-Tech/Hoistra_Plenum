"""The official register numbers of a UK vendor or building, and what each register said (25 Dec 2026).

A number is an admin's to save, in their own company, for a live vendor or a building of that
company. It is checked as it is saved, and again whenever somebody asks (channels/uk_registers.py).
The result is information for a person: it never blocks a vendor or changes a certificate.

A register that does not answer, or waits for a key, keeps the last real answer.
"""
from __future__ import annotations

import json
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from ...shared.approvals import PLATFORM_FEATURE, write_audit
from ...shared.vendor_identity import vendor_link_refusal
from .channels import uk_registers as uk

NUMBER_CHANGED = "register.number_changed"
_NO_ANSWER = ("unavailable", "needs_key")

NOT_SET_UP = {"ok": False, "reason": "not_set_up",
              "error": "Saving register numbers is not set up on this database yet."}

_COLUMNS = ("subject_kind, subject_id::text AS subject_id, register, number, status, message, checked_at")

_NAME = {
    "vendor": "SELECT to_jsonb(v)->>'vendor_name' FROM plenum_cafm.vendors v "
              "WHERE v.id::text = :sid AND to_jsonb(v)->>'organization_id' = :org LIMIT 1",
    "building": "SELECT b.name FROM plenum_cafm.buildings b "
                "WHERE b.building_id::text = :sid AND b.organization_id::text = :org LIMIT 1",
}


async def _ready(session: AsyncSession) -> bool:
    return (await session.execute(
        text("SELECT to_regclass('plenum_cafm.official_register_numbers')"))).scalar() is not None


def _row(r: Any) -> dict[str, Any]:
    out = dict(r)
    out["url"] = uk.page_url(out["register"], out["number"])
    out["checked_at"] = out["checked_at"].isoformat() if out.get("checked_at") else None
    return out


def registers() -> list[dict[str, Any]]:
    return [{"register": k, **{f: v[f] for f in ("kind", "label", "source", "hint")}}
            for k, v in uk.REGISTERS.items()]


async def list_numbers(session: AsyncSession, *, organization_id: UUID | str,
                       building_ids: tuple[UUID, ...] | None = None) -> dict[str, Any]:
    """The company's saved numbers; a caller allocated to some buildings sees those buildings' only."""
    if not await _ready(session):
        return {"ok": True, "available": False, "registers": registers(), "numbers": []}
    sql = (f"SELECT {_COLUMNS} FROM plenum_cafm.official_register_numbers "
           "WHERE organization_id = CAST(:org AS uuid)")
    params: dict[str, Any] = {"org": str(organization_id)}
    if building_ids is not None:
        sql += " AND (subject_kind <> 'building' OR subject_id::text = ANY(:mine))"
        params["mine"] = [str(b) for b in building_ids]
    rows = (await session.execute(text(sql), params)).mappings().all()
    return {"ok": True, "available": True, "registers": registers(),
            "numbers": [_row(r) for r in rows if r["register"] in uk.REGISTERS]}


async def _subject(session: AsyncSession, kind: str, sid: str, org: str) -> tuple[str | None, dict | None]:
    """(name, None) for a live vendor or a building of this company, else (None, the refusal)."""
    if kind == "vendor":
        refused = await vendor_link_refusal(session, sid, org, what="its register numbers cannot be changed")
        if refused:
            return None, refused
    name = (await session.execute(text(_NAME[kind]), {"sid": sid, "org": org})).scalar()
    if name is None:
        return None, {"ok": False, "reason": f"{kind}_not_found", "error": f"No such {kind} in your company."}
    return str(name), None


async def _held(session: AsyncSession, org: str, kind: str, sid: str, register: str) -> dict[str, Any] | None:
    r = (await session.execute(text(
        f"SELECT {_COLUMNS} FROM plenum_cafm.official_register_numbers "
        "WHERE organization_id = CAST(:org AS uuid) AND subject_kind = :kind "
        "AND subject_id = CAST(:sid AS uuid) AND register = :reg"),
        {"org": org, "kind": kind, "sid": sid, "reg": register})).mappings().first()
    return dict(r) if r else None


async def save_number(session: AsyncSession, *, organization_id: UUID | str, subject_id: UUID | str,
                      register: str, number: str | None, user_id: object | None) -> dict[str, Any]:
    """Save a number and check it, or clear it when none is given."""
    reg = uk.REGISTERS.get(register)
    if not reg:
        return {"ok": False, "reason": "no_register", "error": "No such register."}
    wanted = uk.clean_number(register, number)
    if (number or "").strip() and not wanted:
        return {"ok": False, "reason": "bad_number",
                "error": f"That is not a {reg['label'][0].lower()}{reg['label'][1:]}. {reg['hint']}."
                if register != "nhs_ods" else f"That is not an NHS code. {reg['hint']}."}
    if not await _ready(session):
        return dict(NOT_SET_UP)
    org, sid, kind = str(organization_id), str(subject_id), reg["kind"]
    name, refused = await _subject(session, kind, sid, org)
    if refused:
        return refused
    before = await _held(session, org, kind, sid, register)
    who = {"org": org, "kind": kind, "sid": sid, "reg": register}
    if wanted:
        await session.execute(text(
            "INSERT INTO plenum_cafm.official_register_numbers "
            "(id, organization_id, subject_kind, subject_id, register, number, updated_by) "
            "VALUES (CAST(:id AS uuid), CAST(:org AS uuid), :kind, CAST(:sid AS uuid), :reg, :number, :by) "
            "ON CONFLICT (organization_id, subject_kind, subject_id, register) DO UPDATE SET "
            "  status = CASE WHEN official_register_numbers.number = EXCLUDED.number THEN official_register_numbers.status END, "
            "  message = CASE WHEN official_register_numbers.number = EXCLUDED.number THEN official_register_numbers.message END, "
            "  evidence = CASE WHEN official_register_numbers.number = EXCLUDED.number THEN official_register_numbers.evidence ELSE '{}'::jsonb END, "
            "  checked_at = CASE WHEN official_register_numbers.number = EXCLUDED.number THEN official_register_numbers.checked_at END, "
            "  number = EXCLUDED.number, updated_by = EXCLUDED.updated_by, updated_at = now()"),
            {**who, "id": str(uuid4()), "number": wanted, "by": str(user_id) if user_id else None})
    elif before:
        await session.execute(text(
            "DELETE FROM plenum_cafm.official_register_numbers WHERE organization_id = CAST(:org AS uuid) "
            "AND subject_kind = :kind AND subject_id = CAST(:sid AS uuid) AND register = :reg"), who)
    old = before["number"] if before else None
    if old != wanted:
        await write_audit(session, actor=str(user_id) if user_id else "hoistra-ui",
                          action_type=NUMBER_CHANGED, source_feature=PLATFORM_FEATURE, organization_id=UUID(org),
                          detail={kind: {"id": sid, "name": name}, "register": register,
                                  "before": old, "after": wanted})
    # Saved before the register is asked, so no transaction waits on somebody else's service.
    await session.commit()
    if not wanted:
        return {"ok": True, "cleared": True, "subject_kind": kind, "subject_id": sid, "register": register}
    return await check_number(session, organization_id=org, subject_id=sid, register=register)


async def check_number(session: AsyncSession, *, organization_id: UUID | str, subject_id: UUID | str,
                       register: str) -> dict[str, Any]:
    """Ask the register about the saved number now, and keep the answer."""
    reg = uk.REGISTERS.get(register)
    if not reg:
        return {"ok": False, "reason": "no_register", "error": "No such register."}
    if not await _ready(session):
        return dict(NOT_SET_UP)
    org, sid, kind = str(organization_id), str(subject_id), reg["kind"]
    held = await _held(session, org, kind, sid, register)
    if not held:
        return {"ok": False, "reason": "no_number", "error": "No number is saved for this register."}
    name = (await session.execute(text(_NAME[kind]), {"sid": sid, "org": org})).scalar()
    await session.commit()          # nothing held open while the register answers
    got = await uk.check(register, held["number"], name=name if kind == "vendor" else None)
    if got["status"] not in _NO_ANSWER or not held.get("status"):
        # Only while the number is still the one that was asked about.
        await session.execute(text(
            "UPDATE plenum_cafm.official_register_numbers SET status = :st, message = :msg, "
            "evidence = CAST(:ev AS jsonb), checked_at = CASE WHEN :answered THEN now() ELSE checked_at END "
            "WHERE organization_id = CAST(:org AS uuid) AND subject_kind = :kind "
            "AND subject_id = CAST(:sid AS uuid) AND register = :reg AND number = :number"),
            {"st": got["status"], "msg": got["message"], "ev": json.dumps(got["evidence"]),
             "answered": got["status"] not in _NO_ANSWER,
             "org": org, "kind": kind, "sid": sid, "reg": register, "number": held["number"]})
        await session.commit()
    now = await _held(session, org, kind, sid, register)
    return {"ok": True, "answered": got["status"] not in _NO_ANSWER, "said": got["message"],
            "number": _row(now) if now else None}
