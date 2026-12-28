"""The 23 UK types a hospital, a home or a shop can owe (28 Dec 2026).

All are conditional until a building's use decides what it is asked for, so adding them must not
put a gap in front of anybody.
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from src.engines.compliance import classify
from src.engines.compliance import verification_sources as vs
from src.engines.compliance.country_pack import load_pack_json
from src.engines.compliance.register_links import link_for

BY_HAND = {
    "CQC_REGISTRATION", "HEALTHCARE_WASTE_RECORD", "LANDLORD_GAS_SAFETY", "HMO_LICENCE",
    "FOOD_REGISTRATION", "FIRE_EXTINGUISHER_SERVICE", "RISER_TEST", "KITCHEN_EXTRACT_CLEANING",
    "DBS_CHECK",
}
NO_CHECK = {
    "MEDICAL_GAS_SYSTEM", "CRITICAL_VENTILATION", "HOSPITAL_WATER_SAFETY_PLAN",
    "STERILISER_VALIDATION", "HOSPITAL_ELECTRICAL", "RADIATION_REGISTRATION", "SMOKE_CO_ALARM",
    "FIREFIGHTING_LIFT_CHECK", "RESIDENTIAL_EVACUATION_PLAN", "LEV_EXAMINATION",
    "PUBLIC_PROTECTION_DUTY", "SMOKE_CONTROL_SERVICE", "LIGHTNING_PROTECTION_TEST",
    "MEDICAL_GAS_COMPETENCE",
}
ADDED = BY_HAND | NO_CHECK
EARLIER = {"EV_CHARGER_INSPECTION", "GENERATOR_LOAD_TEST", "ISO_45001", "PROFESSIONAL_INDEMNITY"}
PACK = load_pack_json()
HELD = {t["certificate_type_code"]: t for t in PACK["certificate_types"]}


def _rows():
    return [SimpleNamespace(**{"applies_by_default": True, **t}) for t in PACK["certificate_types"]]


def test_the_uk_pack_holds_82_types_and_only_the_added_ones_are_conditional():
    assert len(ADDED) == 23 and len(HELD) == len(PACK["certificate_types"]) == 82
    assert PACK["type_counts"] == {"building": 50, "vendor": 32, "total": 82}
    assert {c for c, t in HELD.items() if t.get("applies_by_default") is False} == ADDED | EARLIER
    for code in ADDED:
        assert HELD[code]["applies_when"] and HELD[code]["frequency_text"], code


def test_a_law_not_yet_in_force_says_so():
    law = HELD["PUBLIC_PROTECTION_DUTY"]
    assert "Not in force yet" in law["frequency_text"] and law["frequency_months"] is None


@pytest.mark.parametrize("code", sorted(ADDED))
def test_each_says_where_to_check_it_or_that_nobody_can(code):
    link = link_for(code, "UK")
    assert link and link["shows"]
    assert bool(link["url"]) == (code in BY_HAND) and (link["proves"] == "none") == (code in NO_CHECK)
    line = next(ln for ln in vs.SOURCES_SQL.read_text(encoding="utf-8").splitlines()
                if ln.startswith(f"('{code}'"))
    assert f"'{HELD[code]['certificate_scope'].lower()}'" in line
    assert (link["url"] or "NULL") in line


@pytest.mark.parametrize("code", sorted(ADDED))
def test_a_document_with_the_types_own_title_lands_on_it(code):
    picked, _ = classify._heuristic_pick(_rows(), HELD[code]["certificate_type_name"])
    assert picked.certificate_type_code == code


@pytest.mark.parametrize("text,code", [
    ("Fire risk assessment. Significant findings. Extinguisher service in date, riser test due, "
     "kitchen extract cleaned to TR19, lightning protection seen.", "FRA"),
    ("BAFE SP101 certificate of registration. Portable fire extinguishers, BS 5306.", "BAFE_SP101"),
    ("BAFE SP105 service and maintenance of dry and wet riser, falling installations", "BAFE_SP105"),
    ("Commercial gas safety certificate CP17, plant room boilers", "CP17"),
    ("Fire alarm system service certificate, BS 5839", "FIRE_ALARM_SERVICE"),
    ("Legionella risk assessment, ACOP L8", "L8_RISK")])
def test_the_types_beside_them_keep_their_documents(text, code):
    picked, _ = classify._heuristic_pick(_rows(), text)
    assert picked.certificate_type_code == code
