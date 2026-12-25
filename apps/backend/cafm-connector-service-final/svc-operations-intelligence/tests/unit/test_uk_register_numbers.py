"""UK register numbers of vendors and buildings, and the two keyed checks (25 Dec 2026)."""
from __future__ import annotations

from datetime import datetime, timezone
from uuid import UUID, uuid4

import httpx
import pytest
from fastapi.testclient import TestClient

from src.api.routes import auth as auth_routes
from src.api.routes import compliance as routes
from src.app import app
from src.db import get_session
from src.engines.auth.tokens import Principal
from src.engines.compliance.channels import public_apis as pa
from src.engines.compliance.channels import uk_registers as uk

ORG = UUID("11111111-1111-5111-8111-111111111111")
SID = "5c1e2d3f-0000-4000-8000-00000000abcd"

# Shapes read from the live services on 25 Dec 2026, cut down.
WASTE = {"items": [{"@id": "http://environment.data.gov.uk/x/registration/CBDU104360", "expiryDate": "2099-05-23",
                    "holder": {"name": "BIFFA WASTE SERVICES LIMITED"}}]}
WASTE_LOWER = {"items": [{"@id": "http://environment.data.gov.uk/x/registration/CBDL337751",
                          "holder": {"hasSite": {"siteAddress": {"organization_name": "PATISSERIE PATCHI LIMITED"}}}}]}
NHS = {"Organisation": {"Name": "GUY'S", "Status": "Active", "GeoLoc": {"Location": {"PostCode": "SE1 7EH"}}}}
FOOD = {"FHRSID": 1216146, "BusinessName": "Tesco", "PostCode": "PE13 3QR", "RatingValue": "5", "RatingDate": "2025-11-12T00:00:00"}


def web(status=200, body=None):
    seen = []

    def answer(request):
        seen.append(request)
        return httpx.Response(status, json=body if body is not None else {})
    client = httpx.AsyncClient(transport=httpx.MockTransport(answer))
    client.seen = seen
    return client


@pytest.mark.parametrize("register,value,want", [
    ("companies_house", "445790", "00445790"), ("companies_house", "sc 123456", "SC123456"),
    ("companies_house", "123456789", None), ("waste_carrier", "cbdu 104360", "CBDU104360"),
    ("waste_carrier", "CBDU104360/../x", None), ("nhs_ods", "rj1", "RJ1"), ("nhs_ods", "RJ1?x=1", None),
    ("food_hygiene", "1216146", "1216146"), ("food_hygiene", "0", None), ("nothing", "1", None)])
def test_only_a_number_of_the_right_shape_is_ever_looked_up(register, value, want):
    assert uk.clean_number(register, value) == want


@pytest.mark.asyncio
@pytest.mark.parametrize("register,number,body,name,status,said", [
    ("waste_carrier", "CBDU104360", WASTE, "Biffa Waste Services Ltd", "confirmed", "until 23 May 2099"),
    ("waste_carrier", "CBDU104360", WASTE, "Apex Mechanical", "name_differs", "not Apex Mechanical"),
    ("waste_carrier", "CBDL337751", WASTE_LOWER, "Patisserie Patchi", "confirmed", "PATISSERIE PATCHI"),
    ("waste_carrier", "CBDU1", WASTE, None, "unavailable", "could not be read"),
    ("nhs_ods", "RJ1", NHS, None, "listed", "SE1 7EH is active"),
    ("nhs_ods", "RJ1", {"Organisation": {"Name": "OLD", "Status": "Inactive"}}, None, "not_active", "inactive"),
    ("food_hygiene", "1216146", FOOD, None, "listed", "rated 5 out of 5, inspected 12 Nov 2025"),
    ("food_hygiene", "1216146", {**FOOD, "RatingValue": "1"}, None, "low_rating", "rated 1"),
    ("food_hygiene", "1216146", {**FOOD, "RatingValue": "AwaitingInspection"}, None, "listed", "awaiting inspection"),
    ("food_hygiene", "99", FOOD, None, "unavailable", "could not be read")])
async def test_what_each_register_says(register, number, body, name, status, said):
    got = await uk.check(register, number, name=name, client=web(200, body))
    assert got["status"] == status and said in got["message"]


@pytest.mark.asyncio
async def test_an_expired_waste_registration_is_not_confirmed():
    old = {"items": [{**WASTE["items"][0], "expiryDate": "2020-01-31"}]}
    got = await uk.check("waste_carrier", "CBDU104360", name="Biffa Waste Services", client=web(200, old))
    assert got["status"] == "not_active" and "until 31 Jan 2020" in got["message"]


@pytest.mark.asyncio
@pytest.mark.parametrize("code,status", [(404, "not_found"), (429, "unavailable"), (500, "unavailable")])
async def test_a_register_that_is_down_is_not_a_missing_number(code, status):
    assert (await uk.check("nhs_ods", "RJ1", client=web(code)))["status"] == status


@pytest.mark.asyncio
async def test_companies_house_waits_for_its_key_and_uses_it(monkeypatch):
    monkeypatch.setattr(uk.settings, "companies_house_api_key", "")
    client = web(200, {"company_name": "TESCO PLC", "company_status": "active"})
    assert (await uk.check("companies_house", "00445790", client=client))["status"] == "needs_key"
    assert client.seen == []
    monkeypatch.setattr(uk.settings, "companies_house_api_key", "k")
    assert (await uk.check("companies_house", "445790", name="Tesco", client=client))["status"] == "confirmed"
    assert client.seen[0].url.path.endswith("/00445790") and client.seen[0].headers["authorization"].startswith("Basic ")
    assert (await uk.check("companies_house", "445790", client=web(401)))["status"] == "needs_key"
    gone = await uk.check("companies_house", "445790", client=web(200, {"company_name": "X", "company_status": "dissolved"}))
    assert gone["status"] == "not_active"


# ── the certificate checks that wait for a key ─────────────────────────────────────

@pytest.fixture
def answers(monkeypatch):
    monkeypatch.setattr(pa.settings, "fca_api_key", "k")
    monkeypatch.setattr(pa.settings, "companies_house_api_key", "k")
    real = httpx.AsyncClient

    def use(status, body):
        monkeypatch.setattr(pa.httpx, "AsyncClient", lambda **k: real(
            transport=httpx.MockTransport(lambda r: httpx.Response(status, json=body))))
    return use


@pytest.mark.asyncio
@pytest.mark.parametrize("status,body,needs_key", [
    (401, {}, True), (403, {}, True), (429, {}, False), (500, {}, False),
    (200, {"Status": "FSR-API-01-01-11", "Message": "Unauthorised", "Data": None}, True)])
async def test_a_refused_key_or_a_limit_never_fails_a_certificate(answers, status, body, needs_key):
    answers(status, body)
    got = await pa._fca_register(insurer_name="Aviva Insurance Limited")
    assert got["verified"] is None and got["needs_config"] is needs_key
    if status != 200:
        got = await pa._companies_house(company_number="00445790")
        assert got["verified"] is None and got["needs_config"] is needs_key


@pytest.mark.asyncio
async def test_the_word_insurer_is_not_an_insurers_name(answers):
    answers(200, {"Status": "FSR-API-04-01-00", "Data": [{"Name": "Insurer Ltd", "Status": "Authorised"}]})
    for name in ("insurer", " Issuing register ", ""):
        got = await pa._fca_register(insurer_name=name)
        assert got["verified"] is None and got["evidence"]["reason"] == "insurer_name_required"


@pytest.mark.asyncio
async def test_only_a_firm_that_was_found_unauthorised_fails(answers):
    row = {"Name": "Aviva Insurance Limited", "Status": "Authorised"}
    answers(200, {"Status": "FSR-API-04-01-00", "Data": [row]})
    assert (await pa._fca_register(insurer_name="Aviva Insurance Limited"))["verified"] is True
    assert (await pa._fca_register(insurer_name="SafeLift Engineering"))["verified"] is None
    answers(200, {"Status": "FSR-API-04-01-00", "Data": [{**row, "Status": "No longer authorised"}]})
    assert (await pa._fca_register(insurer_name="Aviva Insurance Limited"))["verified"] is False
    answers(200, {"Status": "FSR-API-04-01-11", "Data": None})
    assert (await pa._fca_register(insurer_name="Aviva Insurance Limited"))["verified"] is None


# ── who may save and ask ───────────────────────────────────────────────────────────

@pytest.fixture
def ask(monkeypatch):
    calls = []

    def fake(what):
        async def f(session, **kw):
            calls.append((what, kw))
            return {"ok": True}
        return f
    for n in ("save_number", "check_number", "list_numbers"):
        monkeypatch.setattr(routes.numbers_svc, n, fake(n))

    async def owned(session, s, table, row_id, **kw):
        calls.append(("owned", {"table": table, **kw}))
    monkeypatch.setattr(routes.access, "assert_owned", owned)

    async def _s():
        yield object()
    app.dependency_overrides[get_session] = _s

    def go(role, method, path, **kw):
        async def _p():
            return Principal(user_id=uuid4(), email="a@example.com", organization_id=ORG, session_id=None,
                             issued_at=datetime.now(timezone.utc), password_changed_at=0, role=role,
                             can_ingest=True, building_ids=None)
        app.dependency_overrides[auth_routes.current_principal] = _p
        return TestClient(app).request(method, "/api/compliance/register-numbers" + path, **kw)
    try:
        yield go, calls
    finally:
        app.dependency_overrides.clear()


def test_only_an_admin_saves_and_a_building_must_be_theirs(ask):
    go, calls = ask
    assert go("user", "PUT", f"/nhs_ods/{SID}", json={"number": "RJ1"}).status_code == 403 and calls == []
    assert go("admin", "PUT", f"/nhs_ods/{SID}", json={"number": "RJ1"}).status_code == 200
    assert calls[0] == ("owned", {"table": "buildings", "id_column": "building_id"})
    assert calls[1][1]["organization_id"] == ORG
    calls.clear()
    assert go("user", "POST", f"/food_hygiene/{SID}/check").status_code == 200
    assert [c[0] for c in calls] == ["owned", "check_number"]


def test_the_list_is_the_callers_company(ask):
    go, calls = ask
    assert go("user", "GET", "").status_code == 200
    assert calls[0][1]["organization_id"] == ORG and "building_ids" in calls[0][1]
