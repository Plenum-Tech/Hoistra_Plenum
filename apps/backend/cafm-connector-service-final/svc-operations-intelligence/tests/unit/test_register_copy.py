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
