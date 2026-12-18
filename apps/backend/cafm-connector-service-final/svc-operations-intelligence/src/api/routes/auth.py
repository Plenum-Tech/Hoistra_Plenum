"""Accounts and sessions — sign-up with email OTP, sign-in, password reset.

Why these live in svc-operations-intelligence rather than cafm-connector-service, which
owns plenum_cafm.users: every flow here has to send an email, and the only working email
transport on the platform (Microsoft Graph with SMTP fallback, dry-run when neither is
configured, every message logged to ops_email_log) is in this service. Duplicating that
transport is a worse outcome than reading a table that lives in the same schema — which
is done with SQL, not a second ORM model, so there is still exactly one declaration of
what a user is.

Rate limiting is per-address and lives on the OTP rows, not in this module: it must
survive a restart and apply across replicas, and an in-process counter does neither.
"""
from __future__ import annotations

from typing import Any
from uuid import UUID

from ...engines.auth import keys

from pydantic import BaseModel, Field
from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response, status
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from ...config import settings
from ...shared.email_transport import email_transport
from ...core.logging import get_logger
from ...db import get_session
from ...engines.auth import accounts as acc
from ...engines.auth import otp as otp_engine
from ...engines.auth import access
from ...engines.auth import scope_bar
from ...engines.auth import invitations
from ...engines.auth import pages as page_engine
from ...engines.auth import roles as role_engine
from ...engines.auth import secrets_store
from ...engines.auth import tokens as token_engine
from ..schemas.auth import (
    AcceptedResponse,
    ChangePasswordRequest,
    ForgotPasswordRequest,
    RefreshRequest,
    RegisterRequest,
    ResendCodeRequest,
    ResetPasswordRequest,
    RoleChangeResponse,
    SessionResponse,
    SetRoleRequest,
    SignInRequest,
    SignOutRequest,
    SimpleResponse,
    VerifyEmailRequest,
)

log = get_logger(__name__)

router = APIRouter(prefix="/api/auth", tags=["auth"])


def _client_ip(request: Request) -> str | None:
    """The caller's address, as far as it can be trusted.

    X-Forwarded-For is set by the gateway in front of this service and can also be set by
    the caller, so it is recorded as a hint on OTP rows and never used to decide anything.
    Only the left-most entry is kept; the rest are whatever the client felt like sending.
    """
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip()[:64] or None
    return request.client.host if request.client else None


def _fail(exc: acc.AuthError) -> HTTPException:
    detail: dict[str, Any] = {"ok": False, "error": exc.message, "reason": exc.reason}
    detail.update(exc.extra)
    return HTTPException(status_code=exc.status, detail=detail)


# ── creating an account ──────────────────────────────────────────────────────────────


@router.post("/register", response_model=AcceptedResponse,
             status_code=status.HTTP_202_ACCEPTED)
async def register(
    body: RegisterRequest,
    request: Request,
    session: AsyncSession = Depends(get_session),
):
    """Create an account and email a confirmation code.

    202, not 201: the account exists but cannot be used until the address is confirmed,
    and reporting "created" invites a client to sign the person straight in.

    The response is identical for an address that is already registered. That is not an
    oversight — "email already in use" turns this endpoint into a membership oracle for
    any list of addresses. The owner of the mailbox is told instead, which is the person
    who actually needs to know.
    """
    try:
        return await acc.register(
            session,
            email=body.email, password=body.password, full_name=body.full_name,
            organization_id=body.organization_id, phone=body.phone,
            request_ip=_client_ip(request),
        )
    except acc.AuthError as exc:
        raise _fail(exc) from None


async def _with_pages(session: AsyncSession, out: Any) -> Any:
    """Add the access role and pages to a sign-in answer, so the client knows what to show the
    moment it is signed in — without them a person held to some pages is offered the instance
    picker, and their browser asks for every page's data, before it finds out.

    Never fails a sign-in: if the row cannot be read the answer goes out without them, and the
    client learns the pages from GET /api/auth/me as it always could.
    """
    try:
        user = out.get("user") if isinstance(out, dict) else None
        if isinstance(user, dict) and user.get("id"):
            role, held = await page_engine.for_user(session, user["id"], user.get("role"))
            # A consultant's screens are read from the pages ticked for them (pages.screens).
            stored = (await page_engine.stored_pages(session, user["id"])
                      if role == page_engine.CONSULTANT else None)
            user.update(page_engine.public_fields(role, held, stored))
    except Exception as exc:  # noqa: BLE001
        log.warning("auth.signin_pages_unread", error=str(exc)[:200])
    return out


@router.post("/verify-email", response_model=SessionResponse)
async def verify_email(
    body: VerifyEmailRequest,
    request: Request,
    session: AsyncSession = Depends(get_session),
    user_agent: str | None = Header(default=None, alias="user-agent"),
):
    """Confirm an address with its code, and sign the person in.

    Signing in here rather than making them type the password they set two minutes ago:
    they have just proved both the password (at registration) and the mailbox.
    """
    try:
        return await _with_pages(session, await acc.verify_email(
            session, email=body.email, code=body.code,
            user_agent=user_agent, request_ip=_client_ip(request),
        ))
    except acc.AuthError as exc:
        raise _fail(exc) from None


@router.post("/resend-code", response_model=AcceptedResponse,
             status_code=status.HTTP_202_ACCEPTED)
async def resend_code(
    body: ResendCodeRequest,
    request: Request,
    session: AsyncSession = Depends(get_session),
):
    """Send another confirmation code.

    Issuing a new code invalidates the previous one — otherwise five presses of "resend"
    leave five live codes and the five-guess limit is really twenty-five.
    """
    try:
        return await acc.resend_code(
            session, email=body.email, purpose=otp_engine.EMAIL_VERIFICATION,
            request_ip=_client_ip(request),
        )
    except acc.AuthError as exc:
        raise _fail(exc) from None


# ── sessions ─────────────────────────────────────────────────────────────────────────


@router.post("/login", response_model=SessionResponse)
async def login(
    body: SignInRequest,
    request: Request,
    session: AsyncSession = Depends(get_session),
    user_agent: str | None = Header(default=None, alias="user-agent"),
):
    """Exchange an email and password for an access token and a refresh token.

    A wrong password and an address with no account return the same 401, after the same
    amount of work — see passwords.burn_time, without which the response time answers the
    question the error message refuses to.
    """
    try:
        return await _with_pages(session, await acc.sign_in(
            session, email=body.email, password=body.password,
            user_agent=user_agent, request_ip=_client_ip(request),
        ))
    except acc.AuthError as exc:
        raise _fail(exc) from None


@router.post("/refresh", response_model=SessionResponse)
async def refresh(
    body: RefreshRequest,
    request: Request,
    session: AsyncSession = Depends(get_session),
    user_agent: str | None = Header(default=None, alias="user-agent"),
):
    """Trade a refresh token for a new pair. The old one stops working immediately.

    Presenting a token that was already exchanged ends every session on the account: the
    only ways that happens are a bug or a stolen copy, and the second is worth the
    disruption of the first.
    """
    try:
        pair = await token_engine.rotate_session(
            session, refresh_token=body.refresh_token,
            user_agent=user_agent, request_ip=_client_ip(request),
        )
        principal = await token_engine.principal_from_token(session, pair.access_token)
        await session.commit()
    except page_engine.PagesUnreadable:
        # Not committed: the rotation rolls back, so the refresh token the client holds still
        # works and the retry this asks for can succeed.
        raise _pages_unreadable() from None
    except token_engine.InvalidToken as exc:
        await session.commit()   # a replay revokes sessions; that must not roll back
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"ok": False, "error": exc.message, "reason": exc.reason},
        ) from None
    row = await acc.find_by_email(session, principal.email)
    return {
        "ok": True,
        # The pages as the principal just read them, so a refresh keeps the client current.
        "user": {**acc.public_user(row),
                 **page_engine.public_fields(principal.access_role, principal.pages,
                                             principal.screens)},
        "tokens": {
            "access_token": pair.access_token, "refresh_token": pair.refresh_token,
            "token_type": pair.token_type, "expires_in": pair.expires_in,
        },
    }


@router.post("/logout", response_model=SimpleResponse)
async def logout(
    body: SignOutRequest,
    session: AsyncSession = Depends(get_session),
    authorization: str | None = Header(default=None),
):
    """End this session, or every session on the account.

    Always reports success. A signed-out caller presenting an expired token has got what
    they asked for, and an error here would only ever be acted on by someone probing
    which tokens are live.
    """
    ended = 0
    if body.everywhere:
        try:
            principal = await _principal(session, authorization)
        except HTTPException:
            principal = None
        if principal is not None:
            ended = await token_engine.revoke_all_sessions(
                session, user_id=principal.user_id, reason="signed_out_everywhere",
            )
    elif body.refresh_token:
        ended = 1 if await token_engine.revoke_session(
            session, refresh_token=body.refresh_token,
        ) else 0
    await session.commit()
    return {"ok": True, "message": "Signed out.", "sessions_ended": ended}


# ── who am I ─────────────────────────────────────────────────────────────────────────


def _pages_unreadable() -> HTTPException:
    """Whether the caller is held to some pages could not be read: try again, not "every page"."""
    return HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail={"ok": False, "error": "Your access could not be checked just now. Try again.",
                "reason": "access_unreadable"},
    )


async def _principal(session: AsyncSession, authorization: str | None):
    scheme, _, token = (authorization or "").partition(" ")
    if scheme.lower() != "bearer" or not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"ok": False, "error": "Send an Authorization: Bearer <token> header.",
                    "reason": "missing_token"},
            headers={"WWW-Authenticate": "Bearer"},
        )
    try:
        return await token_engine.principal_from_token(session, token.strip())
    except page_engine.PagesUnreadable:
        raise _pages_unreadable() from None
    except token_engine.InvalidToken as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"ok": False, "error": exc.message, "reason": exc.reason},
            headers={"WWW-Authenticate": "Bearer"},
        ) from None


async def current_principal(
    session: AsyncSession = Depends(get_session),
    authorization: str | None = Header(default=None),
) -> token_engine.Principal:
    """FastAPI dependency: the caller, or 401.

    Other routers can depend on this to require a signed-in caller. Nothing else in this
    service does yet — every existing endpoint is still open, and wiring them up is a
    separate change with its own blast radius.
    """
    return await _principal(session, authorization)


@router.get("/me")
async def me(
    session: AsyncSession = Depends(get_session),
    principal: token_engine.Principal = Depends(current_principal),
    x_scope_country: str | None = Header(default=None),
    x_scope_portfolio: str | None = Header(default=None),
    x_scope_building: str | None = Header(default=None),
    x_acting_organization_id: str | None = Header(default=None),
):
    """The signed-in account. Used by a client to check a stored token still works."""
    row = await acc.find_by_email(session, principal.email)
    if row is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"ok": False, "error": "That account no longer exists.",
                    "reason": "no_account"},
        )
    user = acc.public_user(row)
    # What the client needs to shape itself: whether this person may ingest, and which
    # buildings they hold. None means unrestricted (admin); [] means allocated to nothing.
    user["can_ingest"] = principal.can_ingest
    user["building_ids"] = (
        None if principal.building_ids is None else [str(b) for b in principal.building_ids]
    )
    user["all_buildings"] = principal.building_ids is None
    # The pages they may open. null means every page (a normal user, an admin); a list — even
    # an empty one — means only those. The other services read this to refuse the rest, and
    # the client reads it to show only what is held.
    user["access_role"] = principal.access_role
    user["access_role_label"] = page_engine.label(principal.access_role)
    user["pages"] = (
        None if principal.pages is None
        else [p for p in page_engine.PAGES if p in principal.pages]
    )
    # The pages the client shows. The same as pages, except for a consultant: Buildings on
    # screen, every page of data (engines/auth/pages.py).
    user["screens"] = page_engine.screens(principal.access_role, principal.pages, principal.screens)
    user["access_narrowed_at"] = (
        principal.access_narrowed_at.isoformat() if principal.access_narrowed_at else None)
    # The building they are working in now, if they have chosen one. A client shows this as
    # the current selection and narrows its own views to it; the server already has.
    user["selected_building_id"] = (
        str(principal.selected_building_id) if principal.selected_building_id else None)
    # The buildings this request's READS are held to: the allocation, narrowed by the selected
    # building and by the scope bar's country, portfolio and building when the caller sent them
    # (X-Scope-Country, X-Scope-Portfolio, X-Scope-Building - engines/auth/scope_bar.py).
    # null = not narrowed at all. The other services resolve
    # their caller here and forward that header, so one answer scopes every service alike;
    # building_ids above stays the allocation, which is what a client shapes itself from.
    # For the company in view: a superadmin acting for a company (X-Acting-Organization-Id, which
    # the other services forward) is scoped to that company's buildings, never their own's.
    acting = None
    if x_acting_organization_id and role_engine.at_least(principal.role, role_engine.SUPERADMIN):
        try:
            acting = UUID(str(x_acting_organization_id).strip())
        except ValueError:
            acting = None
    in_view = access.scope_for(principal, acting)
    read_scope = in_view.building_ids
    if scope_bar.present(x_scope_country, x_scope_portfolio, x_scope_building):
        read_scope = await scope_bar.narrow(
            session, organization_id=in_view.organization_id, building_ids=read_scope,
            country=x_scope_country, portfolio=x_scope_portfolio, building=x_scope_building)
    user["scope_building_ids"] = None if read_scope is None else [str(b) for b in read_scope]
    user["scope_organization_id"] = str(in_view.organization_id) if in_view.organization_id else None
    # Which buildings to name. `building_ids is None` is unrestricted — every building in the
    # organisation — and `()` is allocated to nothing; they are different facts and both used to
    # come back as []. The client picks the building an ingest is filed against out of this list,
    # so an admin was shown an empty picker over a full database.
    if principal.building_ids:
        named = (await session.execute(
            text("""SELECT building_id::text AS id, name, building_code
                      FROM plenum_cafm.buildings
                     WHERE building_id = ANY(CAST(:b AS uuid[])) ORDER BY name"""),
            {"b": [str(b) for b in principal.building_ids]},
        )).mappings().all()
        user["buildings"] = [dict(r) for r in named]
    elif principal.building_ids is None:
        # Scoped to the organisation the caller is acting for. A superadmin viewing as a company
        # gets that company's buildings; one acting for nobody gets the estate, which is what
        # "unrestricted" means for them. buildings.organization_id is not backfilled on every
        # deployment (see building_ids_for in ratings_position.py), so an account whose own
        # organization_id is not a uuid matches nothing by CAST and is given the estate rather
        # than an empty list — the failure this fixes, one level down.
        org = principal.organization_id
        where = "WHERE organization_id = CAST(:o AS uuid)" if org else ""
        rows = (await session.execute(
            text(f"""SELECT building_id::text AS id, name, building_code
                       FROM plenum_cafm.buildings {where} ORDER BY name"""),
            {"o": str(org)} if org else {},
        )).mappings().all()
        user["buildings"] = [dict(r) for r in rows]
    else:
        # Allocated to nothing, and that is the honest answer.
        user["buildings"] = []
    return {"ok": True, "user": user,
            "session_id": str(principal.session_id) if principal.session_id else None}


class SelectBuilding(BaseModel):
    """null clears the selection — back to every building the person holds."""
    building_id: UUID | None = None


@router.patch("/me/selected-building")
async def select_building(
    body: SelectBuilding,
    session: AsyncSession = Depends(get_session),
    principal: token_engine.Principal = Depends(current_principal),
):
    """Choose the building to work in. Every scoped read then answers for that building
    alone, until it is cleared. A plain user may only choose a building they are allocated;
    an admin any building in their company — the check is the same one every route makes,
    so a selection can narrow what you see but never widen it."""
    if body.building_id is not None:
        if principal.building_ids is not None:
            if body.building_id not in principal.building_ids:
                raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail={
                    "ok": False, "error": "You are not allocated to that building.",
                    "reason": "building_not_allocated", "building_id": str(body.building_id)})
        else:
            owned = (await session.execute(text("""
                SELECT 1 FROM plenum_cafm.buildings
                 WHERE building_id = :b AND (organization_id = :o OR :o IS NULL)"""),
                {"b": body.building_id, "o": principal.organization_id})).scalar()
            if not owned:
                raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail={
                    "ok": False, "error": "That building is not in your company.",
                    "reason": "building_not_in_company", "building_id": str(body.building_id)})
    await session.execute(text("""
        UPDATE plenum_cafm.users SET selected_building_id = :b, updated_at = now() WHERE id = :i"""),
        {"b": body.building_id, "i": principal.user_id})
    await session.commit()
    return {"ok": True, "selected_building_id": str(body.building_id) if body.building_id else None}


# ── forgotten and changed passwords ──────────────────────────────────────────────────


@router.post("/password/forgot", response_model=AcceptedResponse,
             status_code=status.HTTP_202_ACCEPTED)
async def forgot_password(
    body: ForgotPasswordRequest,
    request: Request,
    session: AsyncSession = Depends(get_session),
):
    """Send a reset code to an address that has an account.

    202 and the same wording either way. "No account with that address" here is a
    membership check anyone can run against any list of addresses, at no cost.
    """
    try:
        return await acc.forgot_password(
            session, email=body.email, request_ip=_client_ip(request),
        )
    except acc.AuthError as exc:
        raise _fail(exc) from None


@router.post("/password/reset", response_model=SimpleResponse)
async def reset_password(
    body: ResetPasswordRequest,
    request: Request,
    session: AsyncSession = Depends(get_session),
):
    """Set a new password using the emailed code, and end every existing session.

    One call rather than "verify the code" then "set the password": a separate check
    step either spends the code, leaving nothing to reset with, or leaves a
    known-correct code live for whoever guessed it.
    """
    try:
        return await acc.reset_password(
            session, email=body.email, code=body.code,
            new_password=body.new_password, request_ip=_client_ip(request),
        )
    except acc.AuthError as exc:
        raise _fail(exc) from None


@router.post("/password/change", response_model=SimpleResponse)
async def change_password(
    body: ChangePasswordRequest,
    session: AsyncSession = Depends(get_session),
    principal: token_engine.Principal = Depends(current_principal),
):
    """Change a password from inside a session, using the current one.

    The current password is required even though the caller is authenticated: without it
    an unattended browser is a permanent account takeover.
    """
    try:
        return await acc.change_password(
            session, user_id=principal.user_id,
            current_password=body.current_password, new_password=body.new_password,
        )
    except acc.AuthError as exc:
        raise _fail(exc) from None


# ── operational ──────────────────────────────────────────────────────────────────────


@router.get("/config")
async def auth_config(response: Response):
    """The published rules, and whether this deployment is configured to enforce them.

    ``secrets_configured`` reports whether the two required secrets are really set. It
    reports booleans and never the values: a deployment running on a per-process
    generated key works perfectly and signs everyone out on every restart, and this is
    the only place that difference is visible without reading the logs.

    ``email_delivery`` is there for the same reason. Every flow that issues a code answers
    202 and says one is on its way; a deployment with EMAIL_DRY_RUN set, or with neither
    Graph nor SMTP configured, writes the message to ops_email_log and drops it, and answers
    202 all the same. It cannot be reported per request — the 202 is deliberately identical
    for an address with an account and one without, and whether the mail was dropped is only
    knowable where an account exists, so saying it there would leak the membership the
    generic wording exists to protect. Said about the deployment, before anyone types an
    address, it leaks nothing.
    """
    secrets_state = secrets_store.configured()
    if not all(secrets_state.values()):
        response.headers["X-Auth-Config-Warning"] = "auth secrets not set"
    transport = email_transport()
    live = bool(not settings.email_dry_run and transport != "none")
    if not live:
        response.headers["X-Auth-Config-Warning"] = (
            response.headers.get("X-Auth-Config-Warning", "") + "; codes are not delivered"
        ).lstrip("; ")
    return {
        "ok": True,
        "self_registration": bool(settings.auth_allow_self_registration),
        "password": {"min_length": int(settings.auth_password_min_length)},
        "otp": otp_engine.describe_limits(),
        "secrets_configured": secrets_state,
        # live: a code requested now would actually be sent. dry_run: the flag is set, so it
        # would not be, whatever is configured. transport: what would carry it.
        "email_delivery": {"live": live, "dry_run": bool(settings.email_dry_run),
                           "transport": transport},
    }


# ── role gating, for this router and any other ───────────────────────────────────────


def require_role(minimum: str):
    """A dependency that admits callers at or above ``minimum``.

    Ranked rather than enumerated: ``require_role(ADMIN)`` admits superadmins without
    anyone having to remember to list them. A set-membership check is one forgotten
    entry away from an endpoint a superadmin cannot reach, which is the kind of bug that
    gets fixed by widening the set until the check means nothing.
    """

    async def _dep(
        principal: token_engine.Principal = Depends(current_principal),
    ) -> token_engine.Principal:
        if not role_engine.at_least(principal.role, minimum):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={
                    "ok": False,
                    "error": f"This needs {minimum} access. Yours is {principal.role}.",
                    "reason": "forbidden",
                    "required_role": minimum,
                    "your_role": principal.role,
                },
            )
        return principal

    return _dep


require_admin = require_role(role_engine.ADMIN)
require_superadmin = require_role(role_engine.SUPERADMIN)

# The building-scope dependencies every other router uses. Bound here because access.py
# cannot import current_principal without a circular import.
scope, ingest_scope = access.bind(current_principal, get_session)
# The second boundary: which pages the caller may open. Attached where the domain routers
# are mounted (src/app.py), reading engines/auth/page_map.py.
page_gate = access.bind_page_gate(scope)


class AcceptInvitation(BaseModel):
    token: str = Field(min_length=16)
    password: str = Field(min_length=1)
    full_name: str | None = None


@router.post("/invitations/accept", response_model=None)
async def accept_invitation(
    body: AcceptInvitation,
    request: Request,
    session: AsyncSession = Depends(get_session),
):
    """Public: follow an invitation link, set a password, and confirm the address.

    No sign-in yet — the token in the link is the credential, single use and hashed at rest.
    The account is left pending a confirmation code (the same one register() sends); the
    caller verifies it next (POST /verify-email), and THAT call signs them in. Nothing is
    minted here, so an intercepted link is worth exactly one password-set, never a session.
    """
    try:
        out = await invitations.accept(
            session, token=body.token, password=body.password, full_name=body.full_name,
            request_ip=_client_ip(request),
        )
    except invitations.InvitationError as exc:
        raise HTTPException(status_code=exc.http_status,
                            detail={"ok": False, "error": exc.message, "reason": exc.reason})
    return out


@router.get("/roles")
async def list_roles():
    """The three roles, ranked, with what each one means.

    Returned rather than hard-coded in the client, so a picker cannot drift from what the
    server actually enforces.
    """
    return {"ok": True, "roles": role_engine.describe(),
            "default": role_engine.DEFAULT_ROLE,
            # The access roles an administrator can give a plain user, and the pages that
            # can be ticked for one. Keys are what the API takes; a role ticks nothing itself.
            "access_roles": [{"key": k, "label": v} for k, v in page_engine.ACCESS_ROLES.items()],
            "pages": list(page_engine.PAGES)}


@router.get("/users")
async def list_users(
    limit: int = 100,
    offset: int = 0,
    session: AsyncSession = Depends(get_session),
    principal: token_engine.Principal = Depends(require_admin),
):
    """The accounts this caller may see — their organisation, or the whole platform."""
    try:
        return await acc.list_accounts(session, actor=principal, limit=limit, offset=offset)
    except acc.AuthError as exc:
        raise _fail(exc) from None


@router.post("/users/{user_id}/role", response_model=RoleChangeResponse)
async def set_user_role(
    user_id: str,
    body: SetRoleRequest,
    request: Request,
    session: AsyncSession = Depends(get_session),
    principal: token_engine.Principal = Depends(require_admin),
):
    """Change an account's platform role.

    A superadmin may set any role. An admin may move accounts between admin and user
    within their own organisation, and may neither appoint nor demote a superadmin —
    otherwise the two roles are one role with two names, since any admin could award
    themselves the other through a colleague. Nobody may change their own.
    """
    # The engine reads the key type; this route has to as well. Parsing the path segment
    # as a UUID here meant that on an integer-keyed deployment every role change was
    # refused with "user_id must be a UUID" — a 400 that is both unarguable and wrong,
    # from the one endpoint an administrator needs in order to appoint anybody.
    shape = await keys.key_shape(session)
    if not keys.is_valid(user_id, shape.users):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"ok": False,
                    "error": f"user_id must be {keys.describe(shape.users)}.",
                    "reason": "user_id"},
        )
    target = keys.coerce(user_id, shape.users)
    try:
        return await acc.set_role(
            session, actor=principal, target_user_id=target, new_role=body.role,
            reason=body.reason, request_ip=_client_ip(request),
        )
    except acc.AuthError as exc:
        raise _fail(exc) from None
