"""The chat's document intake routes a certificate to its country's pack.

Until 17 Dec 2026 it knew the UK, the US and the UAE: an Australian certificate fell through
to "UK", was classified against UK certificate types and checked against UK registers.
"""
from __future__ import annotations

import pytest

from src.agents import semantic_classify
from src.agents.compliance_single_door import _detect_country_single_door as route

AFSS = ("Annual Fire Safety Statement. 12 Wharf Street, Sydney NSW 2000. Accredited practitioner (fire safety) "
        "FPAS F012345A, AS 1851-2012. Harbour Quay Holdings Pty Ltd ABN 12 345 678 901.")


def test_the_classifiers_own_country_wins():
    assert route("AU_NABERS_ENERGY", "", None, hint_country="AU") == "AU"


def test_an_australian_code_names_its_country():
    assert route("AU_FIRE_SAFETY_STATEMENT", "", None) == "AU"


def test_the_document_says_where_it_is_from():
    assert route(None, AFSS, "afss_2026.pdf") == "AU"
    assert route(None, "Certificate of Currency. Workers Compensation. icare NSW. Coastline Mechanical Pty Ltd ABN 98 765 432 109.",
                 "coc.pdf") == "AU"


@pytest.mark.parametrize("text,country", [
    ("ACORD Certificate of Liability Insurance. Workers Compensation. State of New York. OSHA.", "US"),
    ("Backflow assembly test report. NFPA 25. United States.", "US"),
    ("DCD Civil Defence certificate, Dubai.", "UAE"),
    ("Electrical Installation Condition Report. NICEIC. BS 7671.", "UK"),
    # One Australian-looking mark is not enough to leave the default.
    ("Gas safety record for a property owned by Smith Pty Ltd.", "UK"),
])
def test_the_other_countries_are_routed_as_before(text: str, country: str):
    assert route(None, text, "certificate.pdf") == country


def test_the_catalogue_the_classifier_reads_includes_australia():
    assert "AU" in semantic_classify.CATALOGUE_COUNTRIES
    assert semantic_classify.CATALOGUE_COUNTRIES[:3] == ("UK", "US", "UAE")


def test_the_intake_knows_every_type_the_pack_holds():
    """The intake only accepts a code it knows. Its Australian list is a copy of the pack's,
    so this fails when one is edited without the other."""
    import json
    from pathlib import Path

    from src.agents import compliance_single_door as door

    pack_file = Path(__file__).resolve().parents[2] / "svc-operations-intelligence" / "src" / "reference" / "au_compliance_pack_v1.json"
    if not pack_file.exists():
        pytest.skip("the pack lives in another service and is not checked out here")
    types = json.loads(pack_file.read_text(encoding="utf-8"))["certificate_types"]
    assert door._AU_TYPES == {t["certificate_type_code"]: t["certificate_scope"] for t in types}
    assert set(door._AU_TYPES) <= door._KNOWN_CODES
    assert door._SCOPE_BY_CODE["AU_NABERS_ENERGY"] == "Building" and door._SCOPE_BY_CODE["AU_PUBLIC_LIABILITY"] == "Vendor"
