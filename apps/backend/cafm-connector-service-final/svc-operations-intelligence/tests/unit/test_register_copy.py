"""What is put on the clipboard for a register's search box (28 Dec 2026)."""
from __future__ import annotations

import pytest

from src.config import Settings
from src.engines.compliance.human_verification import certificate_verify_link
from src.engines.compliance.register_links import COPY_KIND, _links, copy_for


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


def test_our_own_reference_is_never_offered_as_a_licence_number():
    kw = {"country": "AU", "state": "NSW", "vendor_name": "Redfern Electrical"}
    ours = "AU_ELECTRICAL_CONTRACTOR_LICENCE-SY-RDFE-45"
    assert _copy("AU_ELECTRICAL_CONTRACTOR_LICENCE", certificate_number=ours, **kw) == {
        "kind": "firm", "text": "Redfern Electrical"}
    assert _copy("AU_ELECTRICAL_CONTRACTOR_LICENCE", certificate_number="123456C", **kw)["text"] == "123456C"
    # The licence is a person's: the employer's name would find nobody.
    assert _copy("AU_HIGH_RISK_WORK_LICENCE", certificate_number="AU_HRW-SY-1", **kw) is None


def test_a_page_that_opens_at_the_certificate_needs_no_copy():
    assert _copy("TM44", certificate_number="8835-5966-2832-1595-3906") is None


def test_a_page_that_asks_for_a_person_offers_nothing():
    assert copy_for("Name, birth date and WWC number", firm="Any Firm", number="1") is None


def test_the_register_bots_are_off_unless_switched_on():
    assert Settings.model_fields["register_bot_enabled"].default is False


@pytest.mark.parametrize("number,firm,opens", [
    ("300204", "Chubb Fire", "?registration=300204"), ("BAFE 300204", "Chubb Fire", "?registration=300204"),
    ("BAFE Reg No. 3421", None, "?registration=3421"), ("NSI00561", "x", "?registration=NSI00561"),
    # A fire engineer's own membership number is not the firm's BAFE number.
    ("IFE 90417", "Guardian Fire & Sons", "?name=Guardian+Fire+%26+Sons"), (None, "Chubb Fire", "?name=Chubb+Fire"),
    ("IFE 90417", None, ""), (None, None, "")])
def test_the_bafe_register_opens_at_the_firm(number, firm, opens):
    """Its page searches from `registration` or `name`; the form's own box names opened it empty."""
    got = certificate_verify_link(register_url=None, certificate_type_code="BAFE_SP203_1", country_code="UK",
                                  accreditation_number=number, vendor_name=firm)
    assert got["url"].endswith("/wbCompanyVerify" + opens)
    assert ("filled in" in got["note"]) is bool(opens)


def test_a_licence_number_saved_beside_our_reference_is_the_one_offered():
    ours = "AU_ELECTRICAL_CONTRACTOR_LICENCE-SY-ULTE-34"
    for code, held in (("AU_ELECTRICAL_CONTRACTOR_LICENCE", "254619C"), ("AU_SECURITY_OPERATIVE_LICENCE", "SEC347840")):
        got = _copy(code, certificate_number=ours, accreditation_number=held, vendor_name="Ultra", country="AU", state="NSW")
        assert got == {"kind": "number", "text": held}
    # Beside a building's document it is the inspector's own number, which is not looked up.
    assert _copy("AU_LIFT_REGISTRATION", certificate_number="AU_X-1", accreditation_number="4402", country="AU",
                 state="NSW") is None


def test_an_abn_saved_beside_our_reference_opens_the_business():
    got = certificate_verify_link(register_url=None, certificate_type_code="AU_ABN_REGISTRATION", country_code="AU",
                                  certificate_number="AU_ABN_REGISTRATION-SY-HYDA-68", accreditation_number="ABN 51 824 753 556")
    assert got["direct"] and got["url"].endswith("51824753556")
