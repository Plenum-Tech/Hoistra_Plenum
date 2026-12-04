"""New York City's public registers for a building (engines/public_records/nyc_open_data.py, 4 Dec 2026)."""
from __future__ import annotations

import asyncio
from datetime import date
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient

from src.app import app
from src.db import get_session
from src.engines.auth.page_map import PAGE_MAP
from src.engines.public_records import nyc_open_data as N
from test_c_report_cards import Recording


@pytest.fixture
def client():
    yield TestClient(app)
    app.dependency_overrides.clear()


@pytest.mark.parametrize("method,path", [("GET", "/api/public-records/buildings/{building_id}"),
                                         ("POST", "/api/public-records/buildings/{building_id}/identify"),
                                         ("POST", "/api/public-records/buildings/{building_id}/refresh")])
def test_every_route_needs_a_caller_and_the_buildings_page(client, method, path):
    async def _s():
        yield Recording()
    app.dependency_overrides[get_session] = _s
    r = client.request(method, path.replace("{building_id}", str(uuid4())), json={})
    assert r.status_code == 401
    assert PAGE_MAP[(method, path)] == ("buildings",)


def test_a_bbl_splits_the_way_acris_keeps_it():
    assert N.split_bbl("1008350041") == ("1", "835", "41")
    with pytest.raises(N.PublicRecordsError):
        N.split_bbl("12345")


@pytest.mark.parametrize("today,latest,due,filed,nxt", [
    (date(2026, 12, 4), 2025, 2025, True, "2027-05-01"),
    (date(2026, 3, 1), 2024, 2024, True, "2026-05-01"),
    (date(2026, 6, 1), 2024, 2025, False, "2027-05-01"),
    (date(2026, 6, 1), None, 2025, False, "2027-05-01"),
])
def test_ll84_is_due_on_the_first_of_may_for_the_year_before(today, latest, due, filed, nxt):
    d = N.ll84_due(today, latest)
    assert (d["year_now_due"], d["filed_for_due_year"], d["next_deadline"]) == (due, filed, nxt)


def _transport(routes):
    def handler(request: httpx.Request) -> httpx.Response:
        for key, body in routes.items():
            if key in str(request.url):
                return httpx.Response(200, json=body)
        return httpx.Response(200, json=[])
    return httpx.MockTransport(handler)


def test_open_ecb_violations_and_balance_ignore_credits():
    rows = [{"ecb_violation_status": "RESOLVE", "penality_imposed": "500", "balance_due": "-60"},
            {"ecb_violation_status": "ACTIVE", "penality_imposed": "1250", "balance_due": "1250", "issue_date": "20260105"}]

    async def run():
        async with httpx.AsyncClient(transport=_transport({"6bgk-3dad": rows})) as c:
            return await N.fetch_ecb(c, bin_="1015862")
    out = asyncio.run(run())
    assert out["summary"] == {"total": 2, "open": 1, "resolved": 1, "penalties_imposed_usd": 1750.0, "balance_due_usd": 1250.0}
    assert out["records"][0]["issued"] == "2026-01-05"


def test_acris_reads_deeds_and_mortgages_and_keeps_agreements_out():
    legals = [{"document_id": "D1"}, {"document_id": "M1"}, {"document_id": "A1"}]
    master = [{"document_id": "D1", "doc_type": "DEED", "document_date": "2013-10-07T00:00:00.000", "document_amt": "111045119"},
              {"document_id": "M1", "doc_type": "MTGE", "document_date": "2013-08-26T00:00:00.000", "document_amt": "31000000"},
              {"document_id": "A1", "doc_type": "AGMT", "document_date": "2024-05-30T00:00:00.000", "document_amt": "0"}]
    parties = [{"document_id": "D1", "party_type": "1", "name": "SELLER LLC"}, {"document_id": "D1", "party_type": "2", "name": "BUYER LLC"},
               {"document_id": "M1", "party_type": "1", "name": "BUYER LLC"}, {"document_id": "M1", "party_type": "2", "name": "HSBC"}]

    async def run():
        async with httpx.AsyncClient(transport=_transport({"8h5j-fqxa": legals, "bnx9-e6tj": master, "636b-3b5g": parties})) as c:
            return await N.fetch_acris(c, bbl="1008350041")
    out = asyncio.run(run())
    s = out["summary"]
    assert (s["deeds"], s["mortgages"], s["agreements"]) == (1, 1, 1)
    assert s["latest_deed"]["from"] == ["SELLER LLC"] and s["latest_deed"]["to"] == ["BUYER LLC"]
    assert s["latest_mortgage"]["lender"] == ["HSBC"] and s["latest_mortgage"]["amount_usd"] == 31000000.0
    assert all(m["type"] != "AGMT" for m in out["records"]["mortgages"])


def test_no_bin_skips_the_bin_registers_instead_of_failing():
    async def run():
        async with httpx.AsyncClient(transport=_transport({})) as c:
            return await N.fetch_dob(c, bin_=None), await N.fetch_facades(c, bin_=None)
    assert asyncio.run(run()) == ({"skipped": "no BIN"}, {"skipped": "no BIN"})


# ── Washington DC (engines/public_records/dc_open_data.py) and the city switch (service.py) ──

from src.engines.public_records import dc_open_data as D  # noqa: E402
from src.engines.public_records import service as S  # noqa: E402


@pytest.mark.parametrize("address,city", [
    ("1001 Pennsylvania Ave NW, Washington, DC 20004", "dc"), ("1600 Pennsylvania Avenue NW", "dc"),
    ("350 Fifth Avenue, New York, NY 10118", "nyc"), ("338 5th Ave, Manhattan", "nyc"), ("Bishopsgate Tower, London", None),
])
def test_the_city_is_read_from_the_address(address, city):
    assert S.guess_jurisdiction(address) == city


def test_a_dc_ssl_is_matched_however_it_is_spaced():
    assert D.ssl_parts("0348    0834") == ("0348", "", "0834") and D.ssl_parts("5047N 0012") == ("5047", "N", "0012")
    assert D.holds_ssl("0348 0832; 0348 0834", "0348    0834") and not D.holds_ssl("0348 0832", "0348 0834")
    assert D.ssl_where("0348 0834") == "SSL LIKE '%0348%0834%'"
    with pytest.raises(D.PublicRecordsError):
        D.ssl_parts("not an ssl")


def test_a_dc_address_is_written_the_way_the_address_register_writes_it():
    assert D.normalise_address("1001 Pennsylvania Ave. NW, Washington, DC 20004") == "1001 PENNSYLVANIA AVENUE NW"
    assert D.normalise_address("1220 19th St NW Suite 200") == "1220 19TH STREET NW"


def test_beps_reads_does_not_meet_as_not_meeting():
    rows = {"features": [{"attributes": {"SSL": "0348 0832; 0348 0834", "BEPS": "71", "PROPERTY_BEPS_METRIC": "67",
                                         "MEETS_BEPS": "Does Not Meet BEPS", "BEPS_METRIC_TYPE": "ENERGYSTARSCORE"}},
                         {"attributes": {"SSL": "0348 0899", "MEETS_BEPS": "Meets BEPS"}}]}

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(200, json=rows))) as c:
            return await D.fetch_beps(c, ssl="0348    0834")
    out = asyncio.run(run())
    assert out["summary"]["meets"] is False and len(out["records"]) == 1, "the other lot's row is not this building's"
    assert out["summary"]["result"]["standard"] == 71.0 and out["summary"]["result"]["building_metric"] == 67.0


def test_dc_rules_say_violations_are_not_published():
    assert any("never 'no violations'" in r for r in D.ANSWER_RULES)
    assert set(D.SOURCES) == set(D.FETCH) and set(S.ADAPTERS) == {"nyc", "dc"}
