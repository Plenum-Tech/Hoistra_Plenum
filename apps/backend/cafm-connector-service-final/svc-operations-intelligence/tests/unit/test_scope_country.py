"""The scope bar's Country (X-Scope-Country, 14 Dec 2026): it narrows the caller's buildings to
one country, the way the Buildings list reads a building's country, and can do nothing else."""
from uuid import UUID

import pytest

from src.engines.auth import country_scope

UK1, US1, US2 = (UUID(int=n) for n in (1, 2, 3))
ROWS = [
    {"building_id": str(UK1), "country_code": "GB"},
    {"building_id": str(US1), "country_code": "USA"},
    {"building_id": str(US2), "country_code": None, "country": "us"},
    {"building_id": "", "country_code": "US"},
    {"building_id": str(UUID(int=9)), "country_code": None},
]


@pytest.fixture(autouse=True)
def _list(monkeypatch):
    country_scope._cache.clear()
    calls = []

    async def fake(session, *, organization_id=None, limit=500):
        calls.append(organization_id)
        return {"buildings": ROWS}

    from src.engines.energy import buildings as bld_svc
    monkeypatch.setattr(bld_svc, "list_buildings", fake)
    return calls


def test_codes_fold_the_way_the_client_folds_them():
    assert country_scope.normalise("gb") == "UK"
    assert country_scope.normalise("UAE") == "AE"
    assert country_scope.normalise(" us ") == "US"
    assert country_scope.normalise("United States") is None
    assert country_scope.normalise("") is None
    assert country_scope.normalise("U1") is None


async def test_an_unrestricted_caller_gets_the_companys_buildings_in_that_country():
    out = await country_scope.narrow(None, organization_id=None, building_ids=None, country="US")
    assert set(out) == {US1, US2}
    assert await country_scope.narrow(None, organization_id=None, building_ids=None, country="UK") == (UK1,)


async def test_an_allocation_is_only_ever_narrowed():
    out = await country_scope.narrow(None, organization_id=None, building_ids=(UK1, US1), country="US")
    assert out == (US1,)
    # Allocated to nothing stays nothing; a country they hold nothing in is nothing, not everything.
    assert await country_scope.narrow(None, organization_id=None, building_ids=(), country="US") == ()
    assert await country_scope.narrow(None, organization_id=None, building_ids=(UK1,), country="US") == ()
    assert await country_scope.narrow(None, organization_id=None, building_ids=None, country="SG") == ()


async def test_a_value_that_is_not_a_country_code_changes_nothing(_list):
    assert await country_scope.narrow(None, organization_id=None, building_ids=None, country="all") is None
    assert await country_scope.narrow(None, organization_id=None, building_ids=(UK1,), country="'; DROP") == (UK1,)
    assert _list == [], "and the buildings are never read for it"


async def test_the_buildings_are_read_once_a_minute_per_company(_list):
    org = UUID(int=77)
    await country_scope.narrow(None, organization_id=org, building_ids=None, country="US")
    await country_scope.narrow(None, organization_id=org, building_ids=None, country="UK")
    assert _list == [org]


# ── the scope bar's Period on the value summary ────────────────────────────

def test_a_period_is_a_window_ending_tomorrow_and_ytd_is_the_year_itself():
    from datetime import datetime, timezone

    from src.engines.value_ledger import period_window

    now = datetime(2026, 12, 14, 9, 30, tzinfo=timezone.utc)
    end = datetime(2026, 12, 15, tzinfo=timezone.utc)
    assert period_window("today", now) == (datetime(2026, 12, 14, tzinfo=timezone.utc), end, "today")
    assert period_window("7d", now)[0] == datetime(2026, 12, 8, tzinfo=timezone.utc)
    assert period_window("mtd", now)[0] == datetime(2026, 12, 1, tzinfo=timezone.utc)
    assert period_window("qtd", now)[0] == datetime(2026, 10, 1, tzinfo=timezone.utc)
    assert period_window("12m", now)[0] == datetime(2025, 12, 15, tzinfo=timezone.utc)
    assert period_window("ytd", now) == (None, None, None)
    assert period_window("decade", now) == (None, None, None)
