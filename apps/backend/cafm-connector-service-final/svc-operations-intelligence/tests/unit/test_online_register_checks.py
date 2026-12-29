"""Checking a certificate online (25 Dec 2026): the right page for its state, Queensland's
licence register read by number, and what each answer may and may not say.

Each Australian type had one address for the whole country, so a Victoria certificate opened a
New South Wales page. No answer here may reject a certificate: only a clean match is a yes, and
everything else is for a person to look at.
"""
from __future__ import annotations

import json
from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest

from src.engines.compliance import ccc_verify as ccc
from src.engines.compliance.channels import au_registers as qld
from src.engines.compliance.country_pack import PACK_PATHS, load_pack_json
from src.engines.compliance.human_verification import certificate_verify_link
from src.engines.compliance.register_links import _links, abn_url, clean_abn, is_test_record, link_for

# The Australian Taxation Office's own ABN, printed on its site as a public example.
ATO = "51824753556"


# ── the page for its state ─────────────────────────────────────────────────────

def test_every_type_in_the_uk_and_australian_packs_has_an_answer():
    for cc in ("UK", "AU"):
        for t in load_pack_json(PACK_PATHS[cc])["certificate_types"]:
            assert link_for(t["certificate_type_code"], cc, None) is not None, t["certificate_type_code"]


def test_no_address_that_no_longer_opens_is_left():
    dead = ("refcom.org.uk/find-a-company", "napit.org.uk/find-an-installer", "nsi.org.uk/find-a-company",
            "www.jas-anz.org", "licensing-check.aspx", "acs-rosta.aspx", "prsext?regulatory=")
    held = json.dumps(_links()) + "".join(json.dumps(load_pack_json(PACK_PATHS[c])) for c in ("UK", "AU"))
    assert [d for d in dead if d in held] == []


@pytest.mark.parametrize("state", ["VIC", "Victoria", "victoria", "QLD", "Queensland", "SA", "Tasmania", "WA"])
def test_another_states_certificate_never_opens_a_new_south_wales_page(state):
    for code in _links()["AU"]:
        url = (link_for(code, "AU", state) or {}).get("url") or ""
        # wwccemployer is New South Wales' too; health.nsw is the list of approved auditors.
        assert "nsw.gov.au" not in url and "nswepa" not in url, (code, state, url)


def test_both_spellings_of_a_state_open_the_same_page():
    short = link_for("AU_BUILDING_CONTRACTOR_LICENCE", "AU", "QLD")
    assert short == link_for("AU_BUILDING_CONTRACTOR_LICENCE", "Australia", "Queensland")
    assert "qbcc" in short["url"] and short["proves"] == "certificate"


def test_a_certificate_with_no_state_is_not_sent_to_a_guess():
    link = link_for("AU_BUILDING_CONTRACTOR_LICENCE", "AU", None)
    assert link["url"] is None and "no state saved" in link["shows"]
    # One page for the country needs no state.
    assert link_for("AU_NABERS_ENERGY", "AU", None)["url"]


def test_scotland_has_its_own_epc_register():
    assert "scottishepcregister" in link_for("EPC", "UK", "Scotland")["url"]
    assert "find-energy-certificate" in link_for("EPC", "UK", "England")["url"]


def test_the_row_says_what_to_type_and_what_a_match_proves():
    eicr = certificate_verify_link(register_url=None, certificate_type_code="EICR", country_code="UK")
    assert eicr["proves"] == "firm" and eicr["note"].startswith("Type in:")
    nothing = certificate_verify_link(register_url="https://www.service.nsw.gov.au/x", country_code="AU",
                                      certificate_type_code="AU_SPRINKLER_AS1851", state="VIC")
    assert nothing["url"] is None and nothing["proves"] == "none" and nothing["note"]


def test_a_uk_energy_certificate_still_opens_its_own_page():
    link = certificate_verify_link(register_url=None, certificate_type_code="TM44", country_code="UK",
                                   certificate_number="8835-5966-2832-1595-3906")
    assert link["direct"] and link["url"].endswith("/energy-certificate/8835-5966-2832-1595-3906")


def test_a_type_of_another_country_is_left_to_its_pack():
    link = certificate_verify_link(register_url="https://sam.gov/", certificate_type_code="COI", country_code="US")
    assert link["url"].startswith("https://sam.gov/")


# ── the ABN ───────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("value", [ATO, "51 824 753 556", "ABN 51 824 753 556", " 51-824-753-556 "])
def test_a_real_abn_is_read_however_it_is_spaced(value):
    assert clean_abn(value) == ATO and abn_url(value).endswith("abn=" + ATO)


@pytest.mark.parametrize("value", ["51824753557", "5182475355", "00000000000", "", None,
                                   "AU_ABN_REGISTRATION-SY-ANZF-48", "ABN 51 824 753 556 x"])
def test_a_number_that_is_not_an_abn_is_refused(value):
    assert clean_abn(value) is None and abn_url(value) is None


# ── Queensland's register ─────────────────────────────────────────────────────

FIRM = {"Licence Number": 1091096, "Licensee Name": "FITENI CONTRACTORS PTY LTD", "ACN": "118 157 869",
        "ABN": None, "Licence Class Type": "Plumbing and Drainage"}


def register(licensed=(), suspended=(), cancelled=(), fail=None):
    held = {qld.QBCC_LISTS["licensed"]: licensed, qld.QBCC_LISTS["suspended"]: suspended,
            qld.QBCC_LISTS["cancelled"]: cancelled}

    def answer(request: httpx.Request) -> httpx.Response:
        rid = request.url.params["resource_id"]
        if fail and rid == qld.QBCC_LISTS[fail]:
            return httpx.Response(503)
        return httpx.Response(200, json={"success": True, "result": {"records": list(held[rid])}})
    return httpx.AsyncClient(transport=httpx.MockTransport(answer))


async def ask(client, number="1091096", name="Fiteni Contractors", abn=None):
    return await qld.check_qbcc(number=number, name=name, abn=abn, client=client)


@pytest.mark.asyncio
async def test_a_current_licence_held_by_our_firm_is_confirmed():
    got = await ask(register([FIRM]))
    assert got["outcome"] == "confirmed" and got["evidence"]["register_name"] == FIRM["Licensee Name"]
    # A suspension from before 1 July is on neither event list, so "in force today" is never said.
    assert "No suspension or cancellation recorded since 1 July" in got["evidence"]["message"]
    assert "current" not in got["evidence"]["message"]


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["suspended", "cancelled"])
async def test_a_licence_still_in_the_main_list_but_suspended_or_cancelled_is_not_confirmed(kind):
    # Seen live on 25 Dec 2026: 15061780 is in the main list and in the cancelled one.
    row = {**FIRM, "Licence Number": "1091096", "Status Type": kind, "Status Date": "2026-11-29T00:00:00"}
    got = await ask(register([FIRM], **{kind: [row]}))
    said = got["evidence"]["message"]
    assert got["outcome"] == kind and "on 29 Nov 2026" in said
    # The event lists keep a licence after it is reinstated: recorded, not "is suspended".
    assert "recorded a" in said and "It is still on the register" in said
    assert "no longer on the current register" in (
        await ask(register([], **{kind: [row]})))["evidence"]["message"]


@pytest.mark.asyncio
@pytest.mark.parametrize("fail", ["licensed", "suspended", "cancelled"])
async def test_if_any_list_cannot_be_read_there_is_no_answer(fail):
    assert (await ask(register([FIRM], fail=fail)))["outcome"] == "unavailable"


@pytest.mark.asyncio
async def test_another_firms_licence_needs_a_person():
    got = await ask(register([FIRM]), name="Harbour Plumbing Pty Ltd")
    assert got["outcome"] == "name_differs" and "not Harbour Plumbing" in got["evidence"]["message"]


@pytest.mark.asyncio
async def test_the_abn_settles_it_when_the_trading_name_differs():
    # A company's ABN ends in its ACN.
    assert (await ask(register([FIRM]), name="Bob's Drains", abn="99118157869"))["outcome"] == "confirmed"


@pytest.mark.asyncio
async def test_a_licence_for_somebody_else_is_never_taken_for_ours():
    other = {**FIRM, "Licence Number": 1091097}
    assert (await ask(register([other])))["outcome"] == "not_found"


@pytest.mark.parametrize("value,number", [("1091096", "1091096"), ("QBCC Lic No. 1091096", "1091096"),
                                          ("QBCC1091096", "1091096"), ("REC-4471", None), ("", None),
                                          ("AU_PLUMBING_GASFITTING_LICENCE-SY-BLMP-65", None)])
def test_only_a_licence_number_is_looked_up(value, number):
    assert qld.licence_number(value) == number


# ── what is stored ────────────────────────────────────────────────────────────

def cert(**over):
    base = dict(id=uuid4(), certificate_type_code="AU_BUILDING_CONTRACTOR_LICENCE", cert_type=None,
                certificate_number="1091096", inspector_accreditation_number=None, issuer="QBCC",
                country_code="AU", state="QLD", vendor_id=uuid4(), organization_id=uuid4(), org_id=None,
                raw_metadata={}, energy_rating=None, updated_at=None)
    return SimpleNamespace(**{**base, **over})


@pytest.fixture
def run(monkeypatch):
    async def _run(c, outcome=None, holder=("Fiteni Contractors", None)):
        stored, asked = [], []

        async def persist(session, cid, result, *, enqueue_human, organization_id=None):
            stored.append((result["status"], enqueue_human))

        async def check(**kw):
            asked.append(kw)
            return {"outcome": outcome, "evidence": {"message": "m", "source_url": qld.QBCC_SEARCH}}

        async def none(*a, **k):
            return None

        async def held(*a):
            return holder

        async def link(*a, **k):
            return {"verification_url": "https://my.qbcc.qld.gov.au/"}

        class Session:
            async def get(self, *_a):
                return c
        monkeypatch.setattr(ccc, "_persist", persist)
        monkeypatch.setattr(ccc, "check_qbcc", check)
        monkeypatch.setattr(ccc, "_holder", held)
        monkeypatch.setattr(ccc, "get_verification_source", none)
        monkeypatch.setattr(ccc, "build_verify_now_link", link)
        return await ccc.verify_stored_certificate(Session(), c.id), stored, asked
    return _run


@pytest.mark.asyncio
@pytest.mark.parametrize("outcome,status,verified,person", [
    ("confirmed", "verified", True, False),
    ("name_differs", "name_differs", None, True),
    ("suspended", "licence_suspended", None, True),
    ("cancelled", "licence_cancelled", None, True),
    ("not_found", "not_on_register", None, True),
])
async def test_what_each_answer_is_stored_as(run, outcome, status, verified, person):
    got, stored, _ = await run(cert(), outcome)
    assert (got["status"], got["verified"]) == (status, verified)
    assert stored == [(status, person)]


@pytest.mark.asyncio
async def test_a_register_that_is_down_leaves_the_last_answer_alone(run):
    got, stored, _ = await run(cert(), "unavailable")
    assert got["status"] == "unavailable" and stored == []


@pytest.mark.asyncio
async def test_a_person_who_already_compared_the_names_is_not_asked_again(run):
    seen = cert(raw_metadata={"verification": {"status": "human_verified", "verified": True}})
    assert (await run(seen, "name_differs"))[1] == []
    assert (await run(seen, "cancelled"))[1] == [("licence_cancelled", True)]


@pytest.mark.asyncio
async def test_a_plumber_missing_from_the_contractor_list_is_not_called_missing(run):
    got, stored, _ = await run(cert(certificate_type_code="AU_PLUMBING_GASFITTING_LICENCE"), "not_found")
    assert got["status"] == "not_configured" and got["verified"] is None


@pytest.mark.asyncio
async def test_the_regulator_is_never_taken_for_the_licence_holder(run):
    _, _, asked = await run(cert(), "no_name", holder=(None, None))
    assert asked[0]["name"] is None


@pytest.mark.asyncio
async def test_a_victoria_licence_is_not_looked_up_in_queensland(run):
    _, _, asked = await run(cert(state="VIC"), "confirmed")
    assert asked == []


@pytest.mark.asyncio
@pytest.mark.parametrize("mark", [{"synthetic": True}, {"synthetic": "true"}, {"issuer_is_fictional": True}])
async def test_a_test_record_is_said_to_be_one_and_never_looked_up(run, mark):
    got, stored, asked = await run(cert(raw_metadata=dict(mark)), "not_found")
    assert got["status"] == "test_record" and got["verified"] is None
    assert asked == [] and stored == [("test_record", False)]


@pytest.mark.asyncio
async def test_what_a_person_recorded_on_a_test_record_stands(run):
    c = cert(raw_metadata={"synthetic": True, "verification": {"status": "human_verified"}})
    assert (await run(c))[1] == []


def test_a_record_without_the_mark_is_a_real_one():
    assert not is_test_record({}) and not is_test_record(None) and not is_test_record({"synthetic": False})
