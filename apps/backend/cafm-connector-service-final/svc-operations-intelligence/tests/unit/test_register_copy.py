"""What is put on the clipboard for a register's search box (28 Dec 2026)."""
from __future__ import annotations

import pytest

from src.config import Settings
from src.engines.compliance.human_verification import certificate_verify_link
from src.engines.compliance.register_links import _UK_NAMES, COPY_KIND, _links, copy_for, link_for


def _copy(code, country="UK", state=None, **kw):
    link = certificate_verify_link(register_url=None, certificate_type_code=code, country_code=country,
                                   state=state, **kw)
    return (link or {}).get("copy")


def test_every_copy_rule_is_for_words_the_links_file_uses():
    asked = {r["enter"] for cc in ("UK", "AU") for rows in _links()[cc].values() for r in rows}
    assert set(COPY_KIND) <= asked


def test_a_pest_firm_is_copied_and_the_member_page_opens():
    link = certificate_verify_link(register_url=None, certificate_type_code="BPCA", country_code="UK",
                                   vendor_name="  Capital  Pest Solutions Ltd ", certificate_number="BPCA-1")
    assert link["url"].endswith("/check-a-member")
    assert link["copy"] == {"kind": "firm", "text": "Capital Pest Solutions Ltd"}


def test_a_real_insurer_is_copied():
    assert _copy("CONTRACTOR_PL_INSURANCE", vendor_name="SafeLift Engineering",
                 insurer_name="Aviva Insurance Limited") == {"kind": "insurer", "text": "Aviva Insurance Limited"}


@pytest.mark.parametrize("insurer", [
    None, "", "insurer", "Insurer \u2014 certificate of currency", "SafeLift Engineering", "safelift  engineering"])
def test_a_stand_in_or_the_insured_firm_is_not_the_insurer(insurer):
    got = _copy("CONTRACTOR_PL_INSURANCE", vendor_name="SafeLift Engineering", insurer_name=insurer)
    assert got["text"] is None and "insurer" in got["missing"]


@pytest.mark.parametrize("value", ["559120", "Gas Safe No. 559120", "gas safe: 559120"])
def test_a_gas_safe_number_is_copied_as_digits(value):
    assert _copy("CP17", accreditation_number=value)["text"] == "559120"


def test_only_the_registration_itself_reads_its_certificate_number():
    assert _copy("GAS_SAFE", certificate_number="559120")["text"] == "559120"
    assert _copy("CP17", certificate_number="559120")["text"] is None
    assert "Gas Safe" in _copy("GAS_SAFE", certificate_number="GAS_SAFE-APXM-01")["missing"]


def _nsw(code, state="NSW", **kw):
    return certificate_verify_link(register_url=None, certificate_type_code=code, country_code="AU", state=state, **kw)


def test_our_own_reference_is_never_searched_as_a_licence_number():
    ours = "AU_ELECTRICAL_CONTRACTOR_LICENCE-SY-RDFE-45"
    got = _nsw("AU_ELECTRICAL_CONTRACTOR_LICENCE", certificate_number=ours, vendor_name="Redfern Electrical")
    assert got["url"].endswith("&search=Redfern%20Electrical&isAdvancedSearch=true")
    # The licence is a person's: the employer's name would find nobody, so the page just opens.
    for code, page in (("AU_HIGH_RISK_WORK_LICENCE", "HRW"), ("AU_SECURITY_OPERATIVE_LICENCE", "Security")):
        got = _nsw(code, certificate_number="AU_X-SY-1", vendor_name="Redfern Electrical")
        assert got["url"].endswith("/home/" + page) and got["copy"] is None and got["note"].startswith("Type in:")


@pytest.mark.parametrize("code,number,group", [
    ("AU_ELECTRICAL_CONTRACTOR_LICENCE", "EC32861", "Trades"), ("AU_PLUMBING_GASFITTING_LICENCE", "Lic No. 460732C", "Trades"),
    ("AU_BUILDING_CONTRACTOR_LICENCE", "116610C", "Trades"), ("AU_LIFT_CONTRACTOR_COMPETENCY", "286104C", "Trades"),
    ("AU_ASBESTOS_REMOVAL_LICENCE", "AD213065", "ADL"), ("AU_SECURITY_MASTER_LICENCE", "410462152", "Security"),
    ("AU_SECURITY_OPERATIVE_LICENCE", "SEC347840", "Security"), ("AU_HIGH_RISK_WORK_LICENCE", "HRW4748329", "HRW")])
def test_a_nsw_licence_opens_on_its_own_result(code, number, group):
    """The addresses Verify NSW itself builds; read on the live site, 28 Dec 2026."""
    want = (f"https://verify.licence.nsw.gov.au/home/{group}/results?licenceGroupCode={group}"
            f"&search={number.removeprefix('Lic No. ')}&isAdvancedSearch=true")
    for held in ({"certificate_number": number}, {"certificate_number": "AU_X-SY-1", "accreditation_number": number}):
        got = _nsw(code, vendor_name="Any Firm", **held)
        assert got["url"] == want and "filled in" in got["note"]
        assert got["copy"] is None and got["enter"] is None and not got["direct"]


@pytest.mark.parametrize("name,searched", [
    ("Peak Plumbing & Gas Fitting Pty Limited", "Peak%20Plumbing%20Gas%20Fitting"),
    ("Hutchinson Constructions Builders and Designers Pty. Ltd.", "Hutchinson%20Constructions%20Builders%20Designers"),
    ("Anderson Limitedge", "Anderson%20Limitedge")])
def test_a_nsw_firm_is_searched_without_the_words_registers_spell_differently(name, searched):
    assert f"&search={searched}&" in _nsw("AU_BUILDING_CONTRACTOR_LICENCE", vendor_name=name)["url"]


def test_a_nsw_page_with_nothing_to_search_for_just_opens():
    for name in (None, "Pty Ltd"):
        assert _nsw("AU_BUILDING_CONTRACTOR_LICENCE", vendor_name=name)["url"].endswith("/home/Trades")
    # A reference that is not shaped like a licence number would only find nothing.
    assert _nsw("AU_HIGH_RISK_WORK_LICENCE", certificate_number="O-S-AU-061")["url"].endswith("/home/HRW")
    # The plant and dangerous goods pages are not on Verify NSW and stay as they were.
    assert _nsw("AU_DANGEROUS_GOODS_LICENCE", certificate_number="123456")["url"].startswith("https://www.service.nsw")


def test_a_queensland_plumbing_firm_is_looked_up_on_the_main_register():
    """The plumbers and drainers register lists people: a firm's licence was not found there."""
    got = _nsw("AU_PLUMBING_GASFITTING_LICENCE", state="QLD", certificate_number="1153357")
    assert got["url"].endswith("/qbcc-licensee-register") and got["copy"]["text"] == "1153357"
    assert "plumber" in got["shows"]


def test_a_page_that_opens_at_the_certificate_needs_no_copy():
    assert _copy("TM44", certificate_number="8835-5966-2832-1595-3906") is None


def test_a_page_that_asks_for_a_person_offers_nothing():
    assert copy_for("Name, birth date and WWC number", firm="Any Firm", number="1") is None


def test_the_register_bots_are_off_unless_switched_on():
    assert Settings.model_fields["register_bot_enabled"].default is False


@pytest.mark.parametrize("number,firm,opens", [
    ("300204", "Chubb Fire", "?registration=300204"), ("BAFE 300204", "Chubb Fire", "?registration=300204"),
    ("BAFE Reg No. 3421", None, "?registration=3421"), ("NSI00561", "ProudCastle Solutions Ltd", "?name=ProudCastle+Solutions+Ltd"),
    ("NSI00561", None, "?registration=NSI00561"),
    # A fire engineer's own membership number is not the firm's BAFE number.
    ("IFE 90417", "Guardian Fire & Sons", "?name=Guardian+Fire+%26+Sons"), (None, "Chubb Fire", "?name=Chubb+Fire"),
    ("IFE 90417", None, ""), (None, None, "")])
def test_the_bafe_register_opens_at_the_firm(number, firm, opens):
    """Its page searches from `registration` or `name`; the form's own box names opened it empty."""
    got = certificate_verify_link(register_url=None, certificate_type_code="BAFE_SP203_1", country_code="UK",
                                  accreditation_number=number, vendor_name=firm)
    assert got["url"].endswith("/wbCompanyVerify" + opens)
    assert ("filled in" in got["note"]) is bool(opens)


def test_an_inspectors_number_on_a_buildings_document_is_not_looked_up():
    assert _copy("AU_LIFT_REGISTRATION", certificate_number="AU_X-1", accreditation_number="4402", country="AU",
                 state="NSW") is None


def test_an_abn_saved_beside_our_reference_opens_the_business():
    got = certificate_verify_link(register_url=None, certificate_type_code="AU_ABN_REGISTRATION", country_code="AU",
                                  certificate_number="AU_ABN_REGISTRATION-SY-HYDA-68", accreditation_number="ABN 51 824 753 556")
    assert got["direct"] and got["url"].endswith("51824753556")


def test_every_plain_uk_name_leads_to_a_type_in_the_links_file():
    assert set(_UK_NAMES.values()) <= set(_links()["UK"])
    assert all(n == n.lower() for n in _UK_NAMES)


@pytest.mark.parametrize("name,host", [
    ("Gas Safety Record", "gassaferegister.co.uk"), ("Employers\u2019 Liability  Insurance", "register.fca.org.uk"),
    ("ISO 9001:2015 Quality Management System", "certcheck.ukas.com"),
    ("ISO 45001:2018 OH&S Management System", "certcheck.ukas.com"),
    ("Professional Indemnity Insurance", "register.fca.org.uk"), ("EV Charger Inspection", "napit.org.uk"),
    ("Health & Safety Contractor Accreditation", "ssipportal.org.uk")])
def test_a_uk_certificate_saved_under_a_plain_name_has_its_register(name, host):
    link = certificate_verify_link(register_url=None, certificate_type_code=name, country_code="UK", vendor_name="Any Firm Ltd")
    assert host in link["url"] and link["shows"]


def test_a_plain_name_with_no_public_page_or_no_type_says_so():
    pat = certificate_verify_link(register_url=None, certificate_type_code="PAT Certificate", country_code="UK")
    assert pat["url"] is None and pat["shows"]
    generator = certificate_verify_link(register_url=None, certificate_type_code="Generator Load Bank Test", country_code="UK")
    assert generator["url"] is None and generator["shows"]
    assert certificate_verify_link(register_url=None, certificate_type_code="Fire Risk Assessments", country_code="UK") is None
    # The names are UK ones: another country's certificate is not sent to a UK register.
    assert link_for("Gas Safety Record", "AU") is None


def test_a_plain_named_gas_registration_offers_its_own_number():
    assert _copy("Commercial Gas Work Registration", certificate_number="Gas Safe 123456") == {
        "kind": "number", "text": "123456"}


def test_a_niceic_electrician_is_looked_up_with_niceic():
    for code in ("EICR", "EIC", "EMERGENCY_LIGHTING", "Emergency Lighting Annual Test"):
        got = certificate_verify_link(register_url=None, certificate_type_code=code, country_code="UK",
                                      accreditation_number="NICEIC 021874", vendor_name="Brightline Electrical")
        assert "niceic.com" in got["url"] and got["proves"] == "firm"
        assert got["copy"] == {"kind": "firm", "text": "Brightline Electrical"}
    for code, held in (("EICR", "NAPIT 12345"), ("EICR", None), ("NAPIT", "NICEIC 1")):
        got = certificate_verify_link(register_url=None, certificate_type_code=code, country_code="UK",
                                      accreditation_number=held, vendor_name="Any")
        assert "napit.org.uk" in got["url"]
