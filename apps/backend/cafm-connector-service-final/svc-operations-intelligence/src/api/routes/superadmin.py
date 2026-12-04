"""Super admin: onboard companies and observe them. Deliberately light.

    POST /api/superadmin/companies                       create a company (optionally invite its admin)
    GET  /api/superadmin/companies                       every company with credits this month
    GET  /api/superadmin/companies/{id}                  one company's usage card
    POST /api/superadmin/companies/{id}/invite-admin     send the administrator invitation
    GET  /api/superadmin/credits                         credit consumption across companies
    GET  /api/superadmin/migrations                      every migration file and its status here
    GET  /api/superadmin/platform-cost?month=            per company: model $ (chat, migration), credits, margin
    GET  /api/superadmin/platform-cost/{id}?month=       one company split by query type, agent, model, tool, day, run
    GET    /api/superadmin/report-cards                  every company's scheduled report cards, cadence and cost
    PATCH  /api/superadmin/report-cards/{id}             pause or resume one card ({"enabled": bool})
    DELETE /api/superadmin/report-cards/{id}             remove one card (soft: its answers stay)

Everything here requires the superadmin role. Day-to-day data management is not exposed:
the permission model would allow it, but this console onboards and observes, and giving it
buttons it does not need is how a platform operator ends up editing a tenant's records by
accident.

The one control it does have is over scheduled report cards: each refresh is a paid model run
the platform pays for, and a card only its owner could stop ran every hour for a day (1 Dec
2026). Pausing or removing a card stops the spend and never touches the card's question, its
answers or any company record; every pause, resume and removal is written to the audit log.
"""
from __future__ import annotations

import re
import secrets
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from ...db import get_session
from ...engines.auth import invitations as invite_engine
from ...engines.auth import roles as role_engine
from ...engines.auth import tokens as token_engine
from ...engines.auth import usage as usage_engine
from ...engines import platform_cost, value_ledger
from ...engines.reports import admin_cards
from ...engines.reports import cards as card_svc
from ...engines.energy.buildings import country_code_for
from ...shared.approvals import PLATFORM_FEATURE, write_audit
from .auth import require_superadmin

router = APIRouter(prefix="/api/superadmin", tags=["superadmin"])


class CreateCompany(BaseModel):
    name: str = Field(min_length=2, max_length=255)
    country_code: str | None = Field(None, description="UK | US | AE | SG or a country name")
    admin_email: EmailStr | None = Field(
        None, description="If given, the administrator is invited immediately.")
    admin_name: str | None = None
    industry: str | None = None
    timezone: str | None = None


class CardToggle(BaseModel):
    enabled: bool


class InviteAdmin(BaseModel):
    email: EmailStr
    full_name: str | None = None


_CODE_STRIP = re.compile(r"[^A-Z0-9]+")


async def _has_code_column(session: AsyncSession) -> bool:
    """plenum_agent's organizations has code (NOT NULL, UNIQUE); hoistra_test's has no such
    column, and querying it there 500'd every creation. Probed, not assumed."""
    return bool((await session.execute(text(
        "SELECT 1 FROM information_schema.columns WHERE table_schema = 'plenum_cafm' "
        "AND table_name = 'organizations' AND column_name = 'code'"))).scalar())


async def _unique_code(session: AsyncSession, name: str) -> str:
    """A short slug for organizations.code — NOT NULL and UNIQUE in the live schema, but
    the create-company form never asked for one (nor should it: existing rows are hand-picked
    slugs like TC-FMGMT, not something worth a form field). Every creation 500'd on the
    NOT NULL violation before this — the company, and with it the admin invitation and its
    email, never happened. Derived from the name, so it reads the same way the existing
    rows do; a collision (same name-prefix twice) gets a short random suffix rather than
    failing the whole creation over a cosmetic field.
    """
    base = _CODE_STRIP.sub("-", name.strip().upper()).strip("-")[:40] or "COMPANY"
    for candidate in [base] + [f"{base}-{secrets.token_hex(2).upper()}" for _ in range(5)]:
        taken = (await session.execute(
            text("SELECT 1 FROM plenum_cafm.organizations WHERE code = :c"), {"c": candidate},
        )).scalar()
        if not taken:
            return candidate
    # Astronomically unlikely past the five retries above; a fully random code always works.
    return secrets.token_hex(8).upper()


def _country(raw: str | None) -> str | None:
    if not raw:
        return None
    code = country_code_for(raw)
    if not code:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"ok": False, "error": f"Unknown country {raw!r}. Use UK, US, AE or SG.",
                    "reason": "bad_country"},
        )
    return code


@router.post("/companies", status_code=status.HTTP_201_CREATED)
async def create_company(
    body: CreateCompany,
    session: AsyncSession = Depends(get_session),
    principal: token_engine.Principal = Depends(require_superadmin),
):
    """Create the company account. With admin_email, invite its administrator in one step."""
    code = _country(body.country_code)
    dup = (await session.execute(
        text("SELECT id::text FROM plenum_cafm.organizations WHERE lower(name) = lower(:n)"),
        {"n": body.name.strip()},
    )).scalar()
    if dup:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"ok": False, "error": "A company with that name already exists.",
                    "reason": "duplicate_name", "organization_id": dup},
        )
    params = {"n": body.name.strip(), "ind": body.industry, "c": body.country_code,
              "cc": code, "tz": body.timezone, "ae": str(body.admin_email) if body.admin_email else None,
              "by": principal.user_id}
    code_col = code_val = ""
    if await _has_code_column(session):
        params["code"] = await _unique_code(session, body.name)
        code_col, code_val = " code,", " :code,"
    org_id = (await session.execute(
        # organizations.id has no default in the live schema (unlike users, invitations
        # and the ledgers), so the key is generated here rather than left to the database.
        text(f"""INSERT INTO plenum_cafm.organizations
                    (id, name,{code_col} industry, country, country_code, timezone, status, lifecycle,
                     admin_email, created_by, created_at, updated_at)
                VALUES (gen_random_uuid(), :n,{code_val} :ind, :c, :cc, :tz, 'active', 'created',
                        :ae, :by, now(), now())
                RETURNING id"""),
        params,
    )).scalar()
    await write_audit(
        session, actor=str(principal.email), action_type="superadmin.company.created",
        source_feature=PLATFORM_FEATURE, organization_id=org_id,
        input_payload={"name": body.name, "country_code": code},
        output_payload={"organization_id": str(org_id)},
    )
    await session.commit()

    invitation = None
    if body.admin_email:
        try:
            invitation = await invite_engine.create(
                session, organization_id=org_id, email=str(body.admin_email),
                full_name=body.admin_name, role=role_engine.ADMIN, can_ingest=True,
                building_ids=[], invited_by=principal.user_id, inviter_name=None,
            )
            await session.execute(
                text("UPDATE plenum_cafm.organizations SET lifecycle = 'onboarding' WHERE id = :o"),
                {"o": org_id},
            )
            await session.commit()
        except invite_engine.InvitationError as exc:
            invitation = {"ok": False, "error": exc.message, "reason": exc.reason}

    return {"ok": True, "organization_id": str(org_id), "name": body.name.strip(),
            "country_code": code, "lifecycle": "onboarding" if invitation and invitation.get("ok") else "created",
            "admin_invitation": invitation}


@router.get("/companies")
async def list_companies(
    session: AsyncSession = Depends(get_session),
    _: token_engine.Principal = Depends(require_superadmin),
):
    """Every company on the platform, with its credits this month and lifecycle."""
    rows = await usage_engine.credits_by_company(session)
    unplaced = (await session.execute(
        text("SELECT count(*) FROM plenum_cafm.buildings WHERE organization_id IS NULL"),
    )).scalar()
    return {"ok": True, "count": len(rows), "companies": rows,
            # Buildings no company owns. Reported here because they are invisible to every
            # company admin until somebody assigns them, and a superadmin is who can.
            "buildings_without_company": int(unplaced or 0)}


@router.get("/companies/{organization_id}")
async def company_detail(
    organization_id: UUID,
    session: AsyncSession = Depends(get_session),
    _: token_engine.Principal = Depends(require_superadmin),
):
    """One company's usage card: buildings, graphs, activity, UDR volume, certificates,
    countries, API requests, credits, users."""
    out = await usage_engine.company_usage(session, organization_id)
    if not out.get("ok"):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=out)
    out["pending_invitations"] = await invite_engine.pending_for(session, organization_id)
    return out


@router.post("/companies/{organization_id}/invite-admin")
async def invite_company_admin(
    organization_id: UUID,
    body: InviteAdmin,
    session: AsyncSession = Depends(get_session),
    principal: token_engine.Principal = Depends(require_superadmin),
):
    exists = (await session.execute(
        text("SELECT 1 FROM plenum_cafm.organizations WHERE id = :o"), {"o": organization_id},
    )).scalar()
    if not exists:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND,
                            detail={"ok": False, "error": "company_not_found"})
    try:
        out = await invite_engine.create(
            session, organization_id=organization_id, email=str(body.email),
            full_name=body.full_name, role=role_engine.ADMIN, can_ingest=True,
            building_ids=[], invited_by=principal.user_id,
        )
    except invite_engine.InvitationError as exc:
        raise HTTPException(status_code=exc.http_status,
                            detail={"ok": False, "error": exc.message, "reason": exc.reason})
    await session.execute(
        text("""UPDATE plenum_cafm.organizations
                   SET admin_email = :e, lifecycle = CASE WHEN lifecycle = 'created'
                                                          THEN 'onboarding' ELSE lifecycle END,
                       updated_at = now()
                 WHERE id = :o"""),
        {"e": str(body.email).lower(), "o": organization_id},
    )
    await write_audit(
        session, actor=str(principal.email), action_type="superadmin.company.admin_invited",
        source_feature=PLATFORM_FEATURE, organization_id=organization_id,
        input_payload={"email": str(body.email)}, output_payload={"user_id": out["user_id"]},
    )
    await session.commit()
    return out


@router.get("/credits")
async def credits(
    session: AsyncSession = Depends(get_session),
    _: token_engine.Principal = Depends(require_superadmin),
):
    """Credit consumption across companies this month — the bars on the console."""
    rows = await usage_engine.credits_by_company(session)
    total = sum(r["credits_this_month"] for r in rows)
    return {"ok": True, "month_total": total, "tariff": usage_engine.TARIFF,
            "companies": [{"organization_id": r["organization_id"], "name": r["name"],
                           "credits_this_month": r["credits_this_month"]} for r in rows],
            "billing_note": ("Usage-led: platform activity, API requests and credits, with no "
                             "seat limit. More users simply consume more.")}


@router.get("/migrations")
async def migrations(
    _: token_engine.Principal = Depends(require_superadmin),
):
    """Every migration file in this build and where this database stands with it: applied,
    changed, failed (with the error), pending, every-start. `will_run_next_start` is what a
    restart would execute -- empty means a restart takes no migration locks. Read-only.
    Superadmin: the schema is the platform's, not any one company's.

    This answers once the service is up. While a start is still migrating, or when a start has
    refused to serve, read plenum_cafm.ops_schema_migrations directly: each file's row is
    written as that file finishes, so last_attempt_at shows the run's progress live."""
    from ...db import migration_status
    return {"ok": True, **await migration_status()}


@router.get("/platform-cost")
async def platform_cost_by_company(
    month: str | None = Query(None, pattern=r"^(this|last|\d{4}-\d{2})$", description="this (default), last, or YYYY-MM"),
    session: AsyncSession = Depends(get_session),
    _: token_engine.Principal = Depends(require_superadmin),
):
    """What each company cost to run in the month - chat and migration model spend, its share of
    the infrastructure - against the credits it was billed (engines/platform_cost.py)."""
    return await platform_cost.read_platform_cost(session, month=month)


@router.get("/platform-cost/{organization_id}")
async def platform_cost_for_company(
    organization_id: UUID,
    month: str | None = Query(None, pattern=r"^(this|last|\d{4}-\d{2})$"),
    session: AsyncSession = Depends(get_session),
    _: token_engine.Principal = Depends(require_superadmin),
):
    """One company's month split every way: query type, source, agent, model, tool, day, the costliest
    turns, each migration run and stage, billing by kind, unit economics at the target margin."""
    return await platform_cost.read_company_cost(session, str(organization_id), month=month)


@router.get("/value")
async def platform_value(
    year: int | None = Query(None, ge=2000, le=2100, description="Calendar year; defaults to the current one."),
    session: AsyncSession = Depends(get_session),
    _: token_engine.Principal = Depends(require_superadmin),
):
    """Each company's Platform value — its ledger's total detected, the sum of the DETECTED
    column its own Home page shows — for the console's company list. None where a company has
    nothing counted or its ledger cannot be read; the console shows a dash, never £0."""
    return await value_ledger.value_by_company(session, year=year)


# ── scheduled report cards ──────────────────────────────────────────────────

def _card_not_found() -> HTTPException:
    return HTTPException(status_code=status.HTTP_404_NOT_FOUND,
                         detail={"ok": False, "error": "No report card with that id.", "reason": "card_not_found"})


@router.get("/report-cards")
async def report_cards(
    include_removed: bool = Query(False, description="Also list cards their owners removed."),
    session: AsyncSession = Depends(get_session),
    _: token_engine.Principal = Depends(require_superadmin),
):
    """Every company's scheduled report cards: owner, cadence, status, runs and model cost over
    the last 30 days, and what each will cost in the next 30 at its cadence."""
    return await admin_cards.list_all_cards(session, include_removed=include_removed)


@router.patch("/report-cards/{card_id}")
async def toggle_report_card(
    card_id: UUID,
    body: CardToggle,
    session: AsyncSession = Depends(get_session),
    principal: token_engine.Principal = Depends(require_superadmin),
):
    """Pause or resume one card, whoever owns it. Resuming schedules the next refresh from now."""
    card = await admin_cards.get_any_card(session, card_id)
    if card is None or card.removed_at is not None:
        raise _card_not_found()
    was = bool(card.enabled)
    await card_svc.update_card(session, card, owner_id=card.owner_user_id, enabled=body.enabled)
    await write_audit(
        session, actor=str(principal.email),
        action_type="superadmin.report_card." + ("resumed" if body.enabled else "paused"),
        source_feature=PLATFORM_FEATURE, organization_id=card.organization_id,
        input_payload={"card_id": str(card_id), "enabled": body.enabled},
        detail={"card_id": str(card_id), "name": card.name, "owner_user_id": str(card.owner_user_id),
                "was_enabled": was, "enabled": body.enabled},
    )
    await session.commit()
    return {"ok": True, "card": card_svc.card_to_dict(card)}


@router.delete("/report-cards/{card_id}")
async def remove_report_card(
    card_id: UUID,
    session: AsyncSession = Depends(get_session),
    principal: token_engine.Principal = Depends(require_superadmin),
):
    """Remove one card from its owner's report. Soft, as when the owner removes it: the card and
    its answers stay in the database and the scheduler skips it."""
    card = await admin_cards.get_any_card(session, card_id)
    if card is None or card.removed_at is not None:
        raise _card_not_found()
    await card_svc.remove_card(session, card)
    await write_audit(
        session, actor=str(principal.email), action_type="superadmin.report_card.removed",
        source_feature=PLATFORM_FEATURE, organization_id=card.organization_id,
        input_payload={"card_id": str(card_id)},
        detail={"card_id": str(card_id), "name": card.name, "owner_user_id": str(card.owner_user_id)},
    )
    await session.commit()
    return {"ok": True, "card_id": str(card_id), "removed": True}
