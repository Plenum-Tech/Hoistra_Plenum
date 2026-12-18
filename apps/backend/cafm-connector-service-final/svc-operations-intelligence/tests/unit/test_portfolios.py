"""Real portfolios (15 Dec 2026): the scope bar's portfolio narrows reads only, never widens them,
and only an administrator of the company changes portfolios. SQL behaviour was checked against a
scratch Postgres; these hold the rules that do not need one."""
import asyncio
from types import SimpleNamespace
from uuid import UUID

import pytest
from fastapi import HTTPException

from src.api.routes import portfolios as routes
from src.engines import portfolios as pf
from src.engines.auth import portfolio_scope as ps

ORG = UUID(int=9)
A, B, C = UUID(int=1), UUID(int=2), UUID(int=3)
PID = "11111111-1111-1111-1111-111111111111"


def run(coro):
    return asyncio.run(coro)


def test_only_a_portfolio_id_is_a_portfolio():
    assert ps.normalise(PID) == PID
    assert ps.normalise("all") is None and ps.normalise("") is None and ps.normalise(None) is None


def test_a_portfolio_narrows_and_never_widens(monkeypatch):
    async def members(session, org, pid):
        return {str(A), str(B)}
    monkeypatch.setattr(pf, "buildings_in", members)
    ps.forget()
    assert run(ps.narrow(None, organization_id=ORG, building_ids=None, portfolio=PID)) == (A, B)
    ps.forget()
    assert run(ps.narrow(None, organization_id=ORG, building_ids=(B, C), portfolio=PID)) == (B,)
    assert run(ps.narrow(None, organization_id=ORG, building_ids=(C,), portfolio="all")) == (C,)


def test_a_portfolio_that_is_not_the_companys_is_nothing_not_everything(monkeypatch):
    async def members(session, org, pid):
        return None
    monkeypatch.setattr(pf, "buildings_in", members)
    ps.forget()
    assert run(ps.narrow(None, organization_id=ORG, building_ids=None, portfolio=PID)) == ()


def test_nothing_is_written_until_the_columns_exist(monkeypatch):
    async def no(session):
        return False
    monkeypatch.setattr(pf, "configured", no)
    with pytest.raises(pf.PortfolioError) as e:
        run(pf.create(None, organization_id=ORG, name="US Fund"))
    assert e.value.reason == "not_configured"
    out = run(pf.list_for(None, organization_id=ORG, building_ids=None, can_manage=True))
    assert out["configured"] is False and out["portfolios"] == []


def test_a_name_and_a_real_currency_are_required(monkeypatch):
    async def yes(session):
        return True
    monkeypatch.setattr(pf, "configured", yes)
    with pytest.raises(pf.PortfolioError) as e:
        run(pf.create(None, organization_id=ORG, name="   "))
    assert e.value.reason == "name_required"
    with pytest.raises(pf.PortfolioError) as e:
        run(pf.create(None, organization_id=ORG, name="US Fund", reporting_currency="dollars"))
    assert e.value.reason == "bad_currency"


def test_another_companys_building_is_refused_and_nothing_changes(monkeypatch):
    async def yes(session):
        return True

    async def own(session, org, pid):
        return UUID(PID)

    async def mine(session, org):
        return {str(A)}
    monkeypatch.setattr(pf, "configured", yes)
    monkeypatch.setattr(pf, "_own", own)
    monkeypatch.setattr(pf, "company_buildings", mine)
    with pytest.raises(pf.PortfolioError) as e:
        run(pf.set_buildings(None, organization_id=ORG, portfolio_id=PID, building_ids=[str(A), str(C)]))
    assert e.value.reason == "not_company_building"


def test_only_an_administrator_changes_portfolios(monkeypatch):
    user = SimpleNamespace(is_admin=False, organization_id=ORG, building_ids=(A,))
    monkeypatch.setattr(routes.access, "scope_for", lambda principal, org=None: user)
    for call in (lambda: routes.create_portfolio(body={"name": "X"}, organization_id=None, principal=None, session=None),
                 lambda: routes.delete_portfolio(PID, organization_id=None, principal=None, session=None),
                 lambda: routes.set_portfolio_buildings(PID, body={"building_ids": []}, organization_id=None, principal=None, session=None)):
        with pytest.raises(HTTPException) as e:
            run(call())
        assert e.value.status_code == 403


def test_the_bar_building_narrows_to_one_of_the_companys_buildings(monkeypatch):
    from src.engines.auth import scope_bar

    async def mine(session, org):
        return {str(A), str(B)}
    monkeypatch.setattr(pf, "company_buildings", mine)
    assert run(scope_bar.narrow(None, organization_id=ORG, building_ids=None, building=str(B))) == (B,)
    assert run(scope_bar.narrow(None, organization_id=ORG, building_ids=(A,), building=str(B))) == ()
    # another company's building is nothing, never everything
    assert run(scope_bar.narrow(None, organization_id=ORG, building_ids=None, building=str(C))) == ()
    assert run(scope_bar.narrow(None, organization_id=ORG, building_ids=(A,), building="all")) == (A,)
