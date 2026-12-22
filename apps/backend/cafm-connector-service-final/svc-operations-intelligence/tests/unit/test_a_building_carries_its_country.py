"""The country chosen on the form is on the building's own row.

A building made through POST /api/energy/buildings recorded its country on its location (which
picks the rule book) and in its metadata, and left ``buildings.country_code`` empty - on every
building, in every country. Anything that counted a country's buildings from that column counted
none: on 21 Dec 2026 "Australian buildings on file" answered 0 with Banksia Quay Tower, and its
133 Australian certificates, on file.

These run create_building and update_building against a session that records what was written,
so they assert the INSERT and the UPDATE themselves - the producer, not a reader of it.
"""
from __future__ import annotations

from contextlib import asynccontextmanager
from typing import Any

import pytest

from src.engines.energy import building_create, building_update

LOCATION = "1eaaafba-a3d2-471b-9b0b-3ec35c17581d"
ORG = "ad88d1ed-4376-447c-8196-e4e5b81d5af6"


class _Result:
    def __init__(self, row: Any = None):
        self._row = row

    def first(self):
        return self._row

    def mappings(self):
        return self


class _Session:
    """Records every statement; answers the two reads the functions make before writing."""

    def __init__(self, existing: dict | None = None):
        self.writes: list[tuple[str, dict]] = []
        self._existing = existing

    async def execute(self, stmt, params=None):
        sql = " ".join(str(stmt).split())
        if sql.startswith(("INSERT", "UPDATE")):
            self.writes.append((sql, dict(params or {})))
            return _Result()
        if sql.startswith("SELECT name, building_code"):
            return _Result(self._existing)
        return _Result(None)  # "is this code taken?" - no

    @asynccontextmanager
    async def begin_nested(self):
        yield

    async def commit(self):
        return None

    async def rollback(self):
        return None


def _wire(monkeypatch, module, columns: set[str]):
    async def shape(_session, refresh=False):
        return {"buildings": {"exists": True, "columns": columns}, "sites": {"exists": False}}

    async def location(_session, *, country_code, region, city):
        return {"location_id": LOCATION, "pack_id": "pack", "created": False, "country_code": country_code}

    async def audit(*_a, **_k):
        return None

    async def fetched(*_a, **_k):
        return {"ok": False}

    monkeypatch.setattr(module, "graph_shape", shape)
    monkeypatch.setattr(module, "_resolve_location", location)
    monkeypatch.setattr(module, "write_audit", audit)
    monkeypatch.setattr(module, "get_building", fetched)


def _new_building(**over) -> dict:
    body = {"site_name": "Banksia Quay Tower", "country_code": "AU", "state": "New South Wales",
            "city": "Sydney", "postcode": "2009", "use_type": "Commercial", "floors": 15,
            "use_mix": [{"use": "office", "pct": 100}], "gfa_sqm": 24850,
            "metering_granularity": "sub-metered", "building_code": "B-761", "source": "hoistra-ui",
            "organization_id": ORG}
    body.update(over)
    return body


COLUMNS = {"building_id", "name", "building_code", "primary_use", "floors", "gross_area_sqft", "site_id",
           "location_id", "organization_id", "raw_metadata", "country_code", "updated_at"}


@pytest.mark.asyncio
async def test_a_new_building_is_written_with_the_country_chosen_on_the_form(monkeypatch):
    _wire(monkeypatch, building_create, COLUMNS)
    session = _Session()
    out = await building_create.create_building(session, _new_building())
    assert out["ok"], out
    (sql, params) = session.writes[0]
    assert sql.startswith("INSERT INTO plenum_cafm.buildings")
    assert "country_code" in sql and params["country_code"] == "AU"
    # ... and it is still on the location, which is what picks the rule book.
    assert params["location_id"] == LOCATION


@pytest.mark.asyncio
@pytest.mark.parametrize("sent,stored", [("GB", "UK"), ("uae", "AE"), ("au", "AU"), ("US", "US")])
async def test_the_column_holds_the_same_code_the_location_was_resolved_with(monkeypatch, sent, stored):
    _wire(monkeypatch, building_create, COLUMNS)
    seen: dict = {}

    async def location(_session, *, country_code, region, city):
        seen["cc"] = country_code
        return {"location_id": LOCATION, "pack_id": "pack", "created": False}

    monkeypatch.setattr(building_create, "_resolve_location", location)
    session = _Session()
    await building_create.create_building(session, _new_building(country_code=sent))
    assert session.writes[0][1]["country_code"] == stored == seen["cc"]


@pytest.mark.asyncio
async def test_a_table_without_the_column_is_still_written_to(monkeypatch):
    # plenum_agent's buildings table is not the same shape as hoistra_test's. Naming a column
    # that is not there would refuse every new building.
    _wire(monkeypatch, building_create, COLUMNS - {"country_code"})
    session = _Session()
    out = await building_create.create_building(session, _new_building())
    assert out["ok"], out
    sql, params = session.writes[0]
    assert "country_code" not in sql and "country_code" not in params


@pytest.mark.asyncio
async def test_a_building_with_no_country_is_refused_before_anything_is_written(monkeypatch):
    _wire(monkeypatch, building_create, COLUMNS)
    session = _Session()
    out = await building_create.create_building(session, _new_building(country_code=""))
    assert not out["ok"] and "country_code" in out["errors"]
    assert session.writes == []


@pytest.mark.asyncio
async def test_moving_a_building_to_another_country_moves_the_column_with_it(monkeypatch):
    _wire(monkeypatch, building_update, COLUMNS)
    session = _Session(existing={"name": "Banksia Quay Tower", "building_code": "B-761",
                                 "meta": {"country_code": "UK", "region": "London"}, "upd": None})
    out = await building_update.update_building(
        session, "c62e2c98-fee3-466d-ab95-f60aee28984a", {"country_code": "AU", "state": "New South Wales"})
    assert out["ok"], out
    sql, params = session.writes[0]
    assert sql.startswith("UPDATE plenum_cafm.buildings")
    assert "country_code = :country_code" in sql and params["country_code"] == "AU"
    assert params["location_id"] == LOCATION
    assert "country_code" in out["changed"]


@pytest.mark.asyncio
async def test_an_edit_that_does_not_touch_the_country_does_not_write_it(monkeypatch):
    _wire(monkeypatch, building_update, COLUMNS)
    session = _Session(existing={"name": "Banksia Quay Tower", "building_code": "B-761",
                                 "meta": {"country_code": "AU"}, "upd": None})
    out = await building_update.update_building(
        session, "c62e2c98-fee3-466d-ab95-f60aee28984a", {"floors": 16})
    assert out["ok"], out
    sql, params = session.writes[0]
    assert "country_code" not in sql and params["floors"] == 16


def test_australia_can_be_chosen_at_all():
    # The Australian certificate pack was live while this route still refused the country:
    # "Required. One of AE, SG, UK, US."
    clean, errors = building_create.validate_payload(_new_building())
    assert "country_code" not in errors and clean["country_code"] == "AU"
    assert building_create.PACK_STANDARD_FOR["AU"] == "Rolling portfolio benchmark"
