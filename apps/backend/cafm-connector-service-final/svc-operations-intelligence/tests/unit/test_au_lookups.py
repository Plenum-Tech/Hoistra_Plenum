"""NSW licences and ABN Lookup read by number (28 Dec 2026).

The answers here are laid out as the services' own published specifications write them. Only a
clean match may be a yes; a service that is down or refuses the key says nothing about a firm;
without a key nothing is asked and the certificate keeps its link.
"""
from __future__ import annotations

import json
from types import SimpleNamespace
from uuid import UUID, uuid4

import httpx
import pytest

from src.engines.compliance import ccc_verify as ccc
from src.engines.compliance import vendor_abn as va
from src.engines.compliance.channels import au_lookups as au

ATO = "51824753556"          # the Taxation Office's own ABN, printed on its site
KEY, SECRET, GUID = "test-key", "test-secret", "test-guid"
BUILD, ELEC, PLUMB = "AU_BUILDING_CONTRACTOR_LICENCE", "AU_ELECTRICAL_CONTRACTOR_LICENCE", "AU_PLUMBING_GASFITTING_LICENCE"


@pytest.fixture(autouse=True)
def keys(monkeypatch):
    monkeypatch.setattr(au.settings, "nsw_api_key", KEY)
    monkeypatch.setattr(au.settings, "nsw_api_secret", SECRET)
    monkeypatch.setattr(au.settings, "abn_lookup_guid", GUID)
    au._token.update({"for": None, "value": None, "until": 0.0})


@pytest.fixture
def no_keys(monkeypatch):
    for k in ("nsw_api_key", "nsw_api_secret", "abn_lookup_guid"):
        monkeypatch.setattr(au.settings, k, "")


def licence(**over):
    return {"licenceID": "1-ABC-1", "licenceNumber": "123456C", "status": "Current", "startDate": "01/07/2020",
            "expiryDate": "30/06/2099", "licenceType": "Contractor Licence", "licenceName": "",
            "licensee": "HARBOUR TRADES PTY LTD", "businessNames": "", "categories": "",
            "classes": "Electrician; Plumber", "address": "1 Private St", **over}


class Nsw:
    """The service: a token, then the register. Keeps what it was asked."""

    def __init__(self, rows=(), *, verify=200, token=200, details=None, first_401=False):
        self.rows, self.verify, self.token_status, self.details = rows, verify, token, details
        self.first_401, self.asked, self.tokens = first_401, [], 0
        self.client = httpx.AsyncClient(transport=httpx.MockTransport(self.answer))

    def answer(self, request):
        self.asked.append(request)
        path = request.url.path
        if path.endswith("/accesstoken"):
            self.tokens += 1
            return httpx.Response(self.token_status, json={"access_token": f"t{self.tokens}", "expires_in": "43199"})
        if path.endswith("/details"):
            return httpx.Response(200 if self.details else 500, json={"licenceDetail": self.details or {}})
        if self.first_401 and request.headers["Authorization"] == "Bearer t1":
            return httpx.Response(401, json={"message": "Invalid token"})
        return httpx.Response(self.verify, json=list(self.rows))


async def nsw(service, code=BUILD, number="123456C", name="Harbour Trades", abn=None):
    return await au.check_nsw(code=code, number=number, name=name, abn=abn, client=service.client)


# ── New South Wales ───────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_a_current_licence_held_by_our_firm_is_confirmed_as_the_service_documents_it():
    s = Nsw([licence()])
    got = await nsw(s)
    assert got["outcome"] == "confirmed"
    assert got["evidence"]["message"] == "Licence 123456C is current until 30 Jun 2099 and held by HARBOUR TRADES PTY LTD"
    token, verify = s.asked
    assert token.url.host == verify.url.host == "api.onegov.nsw.gov.au"
    assert token.url.params["grant_type"] == "client_credentials" and token.headers["Authorization"].startswith("Basic ")
    assert verify.url.path == "/tradesregister/v1/verify" and verify.url.params["licenceNumber"] == "123456C"
    assert verify.headers["apikey"] == KEY and verify.headers["Authorization"] == "Bearer t1"


@pytest.mark.asyncio
async def test_neither_the_keys_nor_the_holders_address_are_kept():
    said = json.dumps(await nsw(Nsw([licence()])))
    assert all(x not in said for x in (KEY, SECRET, "t1\"", "Private St"))


@pytest.mark.asyncio
@pytest.mark.parametrize("over,outcome", [
    ({"status": "Suspended"}, "suspended"), ({"status": "Cancelled"}, "cancelled"),
    ({"status": "Expired"}, "not_active"), ({"status": "Surrendered"}, "not_active"), ({"status": ""}, "not_active"),
    ({"expiryDate": "30/06/2020"}, "not_active"), ({"expiryDate": "2020-06-30T00:00:00"}, "not_active"),
    ({"licensee": "SOMEBODY ELSE PTY LTD"}, "name_differs"),
    ({"licensee": "BOB SMITH", "businessNames": "Harbour Trades"}, "confirmed"),
])
async def test_only_a_licence_in_force_and_ours_is_a_yes(over, outcome):
    assert (await nsw(Nsw([licence(**over)])))["outcome"] == outcome


@pytest.mark.asyncio
async def test_a_longer_number_that_contains_ours_is_never_taken_for_it():
    assert (await nsw(Nsw([licence(licenceNumber="9123456C")])))["outcome"] == "not_found"


@pytest.mark.asyncio
async def test_the_row_in_force_speaks_for_a_number_held_twice():
    assert (await nsw(Nsw([licence(status="Expired"), licence()])))["outcome"] == "confirmed"


@pytest.mark.asyncio
@pytest.mark.parametrize("code,path,what,outcome", [
    (ELEC, "tradesregister", {"classes": "Electrician"}, "confirmed"),
    (ELEC, "tradesregister", {"classes": "Plumber"}, "other_licence"),
    (PLUMB, "tradesregister", {"classes": "Gasfitter"}, "confirmed"),
    ("AU_ASBESTOS_REMOVAL_LICENCE", "asbestosregister", {"licenceType": "Demolition Licence", "classes": ""}, "other_licence"),
    ("AU_ASBESTOS_REMOVAL_LICENCE", "asbestosregister", {"licenceType": "Asbestos Removal Class A", "classes": ""}, "confirmed"),
    ("AU_SECURITY_MASTER_LICENCE", "securityregister", {"licenceType": "Master Licence", "classes": "MA"}, "confirmed"),
    ("AU_SECURITY_MASTER_LICENCE", "securityregister", {"licenceType": "Class 1 Security", "classes": "1A"}, "other_licence"),
    ("AU_SECURITY_OPERATIVE_LICENCE", "securityregister", {"licenceType": "Master Licence", "classes": "MA"}, "other_licence"),
    # A worker's licence: the vendor's name is not theirs, so a person compares it.
    ("AU_SECURITY_OPERATIVE_LICENCE", "securityregister", {"licenceType": "Class 1 Security", "classes": "1A"}, "no_name"),
    ("AU_HIGH_RISK_WORK_LICENCE", "hrwregister", {"licenceType": "High Risk Work", "classes": "WP"}, "no_name"),
])
async def test_each_type_is_asked_in_its_own_register_and_must_be_for_that_work(code, path, what, outcome):
    s = Nsw([licence(**what)])
    assert (await nsw(s, code=code))["outcome"] == outcome
    assert s.asked[-1].url.path == f"/{path}/v1/verify"


@pytest.mark.asyncio
async def test_a_register_that_gives_no_type_is_not_read_as_the_wrong_licence():
    assert (await nsw(Nsw([licence(licenceType="", classes="")]), code=ELEC))["outcome"] == "confirmed"


@pytest.mark.asyncio
@pytest.mark.parametrize("held,outcome", [
    ({"licenceeABN": "51 824 753 556"}, "confirmed"), ({"licenceeACN": "824 753 556"}, "confirmed"),
    ({"licenceeABN": "11 111 111 111"}, "name_differs"), ({}, "name_differs"), (None, "name_differs")])
async def test_the_abn_settles_a_trading_name(held, outcome):
    s = Nsw([licence()], details={**held, "licenseeBirthdate": "01/01/1970"} if held is not None else None)
    got = await nsw(s, name="Bob's Drains", abn=ATO)
    assert got["outcome"] == outcome and "1970" not in json.dumps(got)


@pytest.mark.asyncio
async def test_one_token_serves_many_checks_and_a_dead_one_is_renewed_once():
    s = Nsw([licence()])
    await nsw(s)
    await nsw(s, code=ELEC)
    assert s.tokens == 1
    au._token.update({"for": None, "value": None, "until": 0.0})
    s = Nsw([licence()], first_401=True)
    assert (await nsw(s))["outcome"] == "confirmed" and s.tokens == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("service,outcome", [
    (dict(token=401), "refused"), (dict(verify=403), "refused"), (dict(verify=401), "refused"),
    (dict(verify=500), "unavailable"), (dict(verify=429), "unavailable"), (dict(token=503), "unavailable"),
    (dict(verify=404), "not_found")])
async def test_a_refused_key_or_a_service_that_is_down_is_no_finding(service, outcome):
    assert (await nsw(Nsw([licence()], **service)))["outcome"] == outcome


@pytest.mark.parametrize("value,number", [
    ("123456C", "123456C"), ("Lic No. 123456c", "123456C"), ("NSW Licence Number: 123456C", "123456C"),
    ("AD212278", "AD212278"), ("HRW 748522", "HRW748522"), ("000 104 456", "000104456"),
    ("AU_BUILDING_CONTRACTOR_LICENCE-SY-65", None), ("REC-4471", None), ("", None), (None, None),
    ("NOTHING", None), ("12", None)])
def test_only_a_licence_number_is_looked_up(value, number):
    assert au.nsw_number(value) == number


# ── ABN Lookup ────────────────────────────────────────────────────────────────

def abr(**over):
    body = {"Abn": ATO, "AbnStatus": "Active", "AbnStatusEffectiveFrom": "2000-07-01", "Acn": "",
            "BusinessName": [], "EntityName": "AUSTRALIAN TAXATION OFFICE", "EntityTypeName": "Commonwealth Government Entity",
            "Gst": "2000-07-01", "Message": "", **over}
    return httpx.AsyncClient(transport=httpx.MockTransport(
        lambda r: httpx.Response(200, text=f"callback({json.dumps(body)})")))


@pytest.mark.asyncio
@pytest.mark.parametrize("over,name,outcome", [
    ({}, "Australian Taxation Office", "confirmed"),
    ({"BusinessName": ["Harbour Trades"]}, "Harbour Trades Pty Ltd", "confirmed"),
    ({}, "Harbour Trades", "name_differs"), ({}, None, "no_name"),
    ({"AbnStatus": "Cancelled"}, "Australian Taxation Office", "not_active"),
    ({"Abn": "", "EntityName": "", "Message": "No record found"}, "x", "not_found"),
    # What the live service says without a registered code, read on 28 Dec 2026.
    ({"Abn": "", "Message": "The GUID entered is not recognised as a Registered Party"}, "x", "refused"),
    ({"Abn": "", "Message": ""}, "x", "unavailable"), ({"Abn": "99118157869"}, "x", "unavailable"),
])
async def test_what_each_abn_answer_means(over, name, outcome):
    got = await au.check_abn(number="51 824 753 556", name=name, client=abr(**over))
    assert got["outcome"] == outcome and GUID not in json.dumps(got)


@pytest.mark.asyncio
async def test_a_failed_lookup_never_logs_or_returns_the_access_code(capsys):
    def boom(request):
        raise httpx.ConnectError(f"could not reach {request.url}")
    got = await au.check_abn(number=ATO, name="x", client=httpx.AsyncClient(transport=httpx.MockTransport(boom)))
    out = capsys.readouterr()
    assert got["outcome"] == "unavailable" and GUID not in out.out + out.err + json.dumps(got)
    assert (await au.check_abn(number="51824753557", name="x"))["outcome"] == "bad_number"


# ── which certificates, and what is stored ────────────────────────────────────

def test_it_is_offered_only_with_a_key_and_only_where_it_answers():
    assert au.reads_itself(BUILD, "AU", "NSW") and au.reads_itself(BUILD, "Australia", "New South Wales")
    assert au.reads_itself(au.ABN_TYPE, "AU", None) and au.reads_itself(BUILD, "AU", "QLD")
    for code, country, state in ((BUILD, "AU", "VIC"), (BUILD, "AU", None), ("AU_PUBLIC_LIABILITY", "AU", "NSW"),
                                 (BUILD, "UK", "NSW"), ("EPC", "UK", None)):
        assert not au.reads_itself(code, country, state)


def test_without_a_key_only_queensland_is_offered(no_keys):
    assert not au.reads_itself(BUILD, "AU", "NSW") and not au.reads_itself(au.ABN_TYPE, "AU", None)
    assert au.reads_itself(BUILD, "AU", "QLD")


@pytest.fixture
def run(monkeypatch):
    async def _run(over=None, outcome="confirmed"):
        c = SimpleNamespace(**{**dict(
            id=uuid4(), certificate_type_code=BUILD, cert_type=None, certificate_number="123456C",
            inspector_accreditation_number=None, issuer="NSW Fair Trading", country_code="AU", state="NSW",
            vendor_id=uuid4(), organization_id=uuid4(), org_id=None, raw_metadata={}, energy_rating=None,
            updated_at=None), **(over or {})})
        stored, asked = [], []

        async def persist(session, cid, result, *, enqueue_human, organization_id=None):
            stored.append((result["status"], enqueue_human))

        async def check(**kw):
            asked.append(kw)
            return {"outcome": outcome, "evidence": {"message": "m"}}

        async def held(*a):
            return "Harbour Trades", ATO

        async def none(*a, **k):
            return None

        async def link(*a, **k):
            return {"verification_url": "https://www.service.nsw.gov.au/"}

        class Session:
            async def get(self, *_a):
                return c
        for k, v in {"_persist": persist, "check_nsw": check, "check_abn": check, "_holder": held,
                     "get_verification_source": none, "build_verify_now_link": link}.items():
            monkeypatch.setattr(ccc, k, v)
        return await ccc.verify_stored_certificate(Session(), c.id), stored, asked
    return _run


@pytest.mark.asyncio
@pytest.mark.parametrize("outcome,status,verified,person", [
    ("confirmed", "verified", True, False), ("name_differs", "name_differs", None, True),
    ("no_name", "compare_name", None, True), ("other_licence", "other_licence", None, True),
    ("suspended", "licence_suspended", None, True), ("cancelled", "licence_cancelled", None, True),
    ("not_active", "not_active", None, True), ("not_found", "not_on_register", None, True)])
async def test_what_each_answer_is_stored_as(run, outcome, status, verified, person):
    got, stored, asked = await run(outcome=outcome)
    assert (got["status"], got["verified"]) == (status, verified) and stored == [(status, person)]
    assert asked[0]["name"] == "Harbour Trades" and asked[0]["abn"] == ATO


@pytest.mark.asyncio
@pytest.mark.parametrize("outcome", ["unavailable", "refused"])
async def test_no_answer_leaves_the_last_one_alone(run, outcome):
    got, stored, _ = await run(outcome=outcome)
    assert got["status"] == "unavailable" and stored == []


@pytest.mark.asyncio
async def test_a_person_who_compared_the_worker_already_is_not_asked_again(run):
    seen = {"raw_metadata": {"verification": {"status": "human_verified"}}}
    assert (await run(seen, "no_name"))[1] == []


@pytest.mark.asyncio
async def test_a_test_record_and_a_number_that_is_not_one_are_not_looked_up(run):
    got, _, asked = await run({"raw_metadata": {"synthetic": True}})
    assert got["status"] == "test_record" and asked == []
    assert (await run(outcome="bad_number"))[0]["status"] == "not_configured"


@pytest.mark.asyncio
async def test_an_abn_certificate_is_checked_in_any_state(run):
    got, _, asked = await run({"certificate_type_code": au.ABN_TYPE, "certificate_number": ATO, "state": "VIC"})
    assert got["status"] == "verified" and asked == [{"number": ATO, "name": "Harbour Trades"}]
    _, _, asked = await run({"certificate_type_code": au.ABN_TYPE, "certificate_number": "AU_ABN-SY-1",
                             "inspector_accreditation_number": "ABN 51 824 753 556"})
    assert asked[0]["number"] == "ABN 51 824 753 556"


# ── the vendor's own ABN ──────────────────────────────────────────────────────

ORG, VID = UUID("11111111-1111-5111-8111-111111111111"), "5c1e2d3f-0000-4000-8000-00000000abcd"


class Db:
    def __init__(self, number=ATO, kept=True):
        self.number, self.kept, self.rows, self.open = number, kept, [], False

    async def execute(self, stmt, params=None):
        sql, me = str(stmt), self
        self.open = True
        if "INSERT INTO" in sql:
            self.rows = [{"vendor_id": VID, "number": params["number"], "status": params["status"],
                          "message": params["message"], "checked_at": None}]

        class R:
            def scalar(self):
                return "numeric" if "information_schema" in sql else ("t" if me.kept else None)

            def mappings(self):
                return self

            def first(self):
                return {"id": VID, "name": "Australian Taxation Office", "number": me.number}

            def all(self):
                return me.rows if "register = 'abn'" in sql else [{"vendor_id": VID, "number": me.number}]
        return R()

    async def commit(self):
        self.open = False

    async def rollback(self):
        self.open = False


@pytest.fixture
def lookup(monkeypatch):
    def use(outcome, db):
        async def check(*, number, name):
            assert not db.open, "the database waits on somebody else's service"
            return {"outcome": outcome, "evidence": {"message": "said"}}
        monkeypatch.setattr(va.au_lookups, "check_abn", check)
    return use


@pytest.mark.asyncio
async def test_a_vendors_abn_is_checked_and_the_answer_kept(lookup):
    db = Db()
    lookup("confirmed", db)
    out = await va.check_vendor_abn(db, organization_id=ORG, vendor_id=VID)
    assert out["answered"] and out["check"]["status"] == "confirmed"
    held = await va.list_abns(db, organization_id=ORG)
    assert held["can_check"] and held["vendors"][0]["check"]["message"] == "said"
    db.number = "74172177893"        # changed since: the old answer is not about this number
    assert (await va.list_abns(db, organization_id=ORG))["vendors"][0]["check"] is None


@pytest.mark.asyncio
@pytest.mark.parametrize("outcome", ["unavailable", "refused"])
async def test_no_answer_about_an_abn_is_not_kept(lookup, outcome):
    db = Db()
    lookup(outcome, db)
    out = await va.check_vendor_abn(db, organization_id=ORG, vendor_id=VID)
    assert out["ok"] and not out["answered"] and db.rows == []


@pytest.mark.asyncio
async def test_without_a_code_or_an_abn_nothing_is_asked(monkeypatch, no_keys):
    assert (await va.check_vendor_abn(Db(), organization_id=ORG, vendor_id=VID))["reason"] == "needs_key"
    monkeypatch.setattr(au.settings, "abn_lookup_guid", GUID)
    assert (await va.check_vendor_abn(Db(number=None), organization_id=ORG, vendor_id=VID))["reason"] == "no_abn"
