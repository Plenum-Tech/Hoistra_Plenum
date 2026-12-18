"""/api/portfolios - the company's portfolios, for the scope bar and the manager (15 Dec 2026).

Reading the list is every signed-in caller's: the scope bar lists the portfolios with the buildings
in each that the caller holds. Creating, renaming, deleting and assigning buildings are an
administrator's. Everything is held to one company: the caller's, or the one a superadmin acts for
(?organization_id). See engines/portfolios.py.
"""
from __future__ import annotations

from typing import Any
from uuid import UUID

from fastapi import APIRouter, Body, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession

from ...db import get_session
from ...engines import portfolios as svc
from ...engines.auth import access, portfolio_scope
from ...engines.auth import tokens as token_engine
from .auth import current_principal

router = APIRouter(prefix="/api/portfolios", tags=["portfolios"])

_ORG = Query(None, description="Superadmin only: act as this company.")


def _plain_scope(principal: token_engine.Principal, organization_id: UUID | None) -> access.Scope:
    """The caller's scope without the scope bar's narrowing: the list names every portfolio, not
    only the one picked (whose header would otherwise hide the rest)."""
    return access.scope_for(principal, organization_id)


def _raise(exc: svc.PortfolioError) -> None:
    raise HTTPException(status_code=exc.status, detail={"ok": False, "error": exc.error, "reason": exc.reason}) from exc


@router.get("")
async def list_portfolios(
    organization_id: UUID | None = _ORG,
    principal: token_engine.Principal = Depends(current_principal),
    session: AsyncSession = Depends(get_session),
) -> dict[str, Any]:
    s = _plain_scope(principal, organization_id)
    return await svc.list_for(session, organization_id=s.organization_id, building_ids=s.building_ids,
                              can_manage=s.is_admin)


@router.post("")
async def create_portfolio(
    body: dict[str, Any] = Body(...),
    organization_id: UUID | None = _ORG,
    principal: token_engine.Principal = Depends(current_principal),
    session: AsyncSession = Depends(get_session),
) -> dict[str, Any]:
    s = _plain_scope(principal, organization_id)
    access.assert_admin(s, action="create a portfolio")
    try:
        out = await svc.create(session, organization_id=s.organization_id, name=body.get("name"),
                               owner_entity=body.get("owner_entity"), reporting_currency=body.get("reporting_currency"))
    except svc.PortfolioError as exc:
        _raise(exc)
    portfolio_scope.forget(s.organization_id)
    return out


@router.patch("/{portfolio_id}")
async def update_portfolio(
    portfolio_id: str,
    body: dict[str, Any] = Body(...),
    organization_id: UUID | None = _ORG,
    principal: token_engine.Principal = Depends(current_principal),
    session: AsyncSession = Depends(get_session),
) -> dict[str, Any]:
    s = _plain_scope(principal, organization_id)
    access.assert_admin(s, action="change a portfolio")
    fields = {k: body[k] for k in ("name", "owner_entity", "reporting_currency") if k in body}
    try:
        return await svc.update(session, organization_id=s.organization_id, portfolio_id=portfolio_id, fields=fields)
    except svc.PortfolioError as exc:
        _raise(exc)


@router.delete("/{portfolio_id}")
async def delete_portfolio(
    portfolio_id: str,
    organization_id: UUID | None = _ORG,
    principal: token_engine.Principal = Depends(current_principal),
    session: AsyncSession = Depends(get_session),
) -> dict[str, Any]:
    s = _plain_scope(principal, organization_id)
    access.assert_admin(s, action="delete a portfolio")
    try:
        out = await svc.delete(session, organization_id=s.organization_id, portfolio_id=portfolio_id)
    except svc.PortfolioError as exc:
        _raise(exc)
    portfolio_scope.forget(s.organization_id)
    return out


@router.put("/{portfolio_id}/buildings")
async def set_portfolio_buildings(
    portfolio_id: str,
    body: dict[str, Any] = Body(...),
    organization_id: UUID | None = _ORG,
    principal: token_engine.Principal = Depends(current_principal),
    session: AsyncSession = Depends(get_session),
) -> dict[str, Any]:
    s = _plain_scope(principal, organization_id)
    access.assert_admin(s, action="choose a portfolio's buildings")
    ids = body.get("building_ids")
    if not isinstance(ids, list):
        raise HTTPException(status_code=400, detail={"ok": False, "error": "Send building_ids as a list.", "reason": "bad_body"})
    try:
        out = await svc.set_buildings(session, organization_id=s.organization_id, portfolio_id=portfolio_id, building_ids=ids)
    except svc.PortfolioError as exc:
        _raise(exc)
    portfolio_scope.forget(s.organization_id)
    return out
