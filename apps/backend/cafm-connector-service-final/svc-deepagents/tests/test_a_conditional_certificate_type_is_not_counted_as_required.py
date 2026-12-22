"""A pack type that applies only to some buildings is not tallied as required of all of them.

The chat's pack counts are computed in code (compliance_facts) because the model miscounts.
They counted every pack row of a scope as required. On 22 Dec 2026 the Australian pack gained
43 conditional types (a medical gas test, a radiation licence, a cooling tower registration):
counted as before, a question about an office tower would have been answered "78 building
types required, 43 with nothing on record".
"""
from __future__ import annotations

from src.agents.compliance_facts import compute_pack_facts

TYPES = [
    {"certificate_type_code": "AU_FIRE_SAFETY_STATEMENT", "certificate_scope": "Building", "trade_category": "Fire"},
    {"certificate_type_code": "AU_LIFT_INSPECTION_AS1735", "certificate_scope": "Building", "trade_category": "Lifts",
     "applies_by_default": True},
    {"certificate_type_code": "AU_MEDICAL_GAS_SERVICE", "certificate_scope": "Building",
     "trade_category": "Hospital engineering", "applies_by_default": False},
    {"certificate_type_code": "AU_RADIATION_LICENCE", "certificate_scope": "Building",
     "trade_category": "Hospital engineering", "applies_by_default": False},
    {"certificate_type_code": "AU_PUBLIC_LIABILITY", "certificate_scope": "Vendor", "trade_category": "Insurance"},
]


def _row(code: str, scope: str = "Building") -> dict:
    return {"certificate_type_code": code, "cert_scope": scope, "country_code": "AU"}


def test_conditional_types_are_counted_apart():
    facts = compute_pack_facts(TYPES, [_row("AU_FIRE_SAFETY_STATEMENT")], "AU")
    b = facts["by_scope"]["Building"]
    assert b["required_types"] == 2 and b["conditional_types"] == 2
    assert b["codes_with_nothing_on_record"] == ["AU_LIFT_INSPECTION_AS1735"]
    assert b["types_held"] + b["types_with_nothing_on_record"] == b["required_types"]
    assert "Hospital engineering" not in b["by_trade"]
    assert facts["by_scope"]["Vendor"]["conditional_types"] == 0
    assert "Conditional" in facts["note"]


def test_a_conditional_certificate_on_file_is_named_and_still_matches_the_pack():
    rows = [_row("AU_FIRE_SAFETY_STATEMENT"), _row("AU_RADIATION_LICENCE")]
    facts = compute_pack_facts(TYPES, rows, "AU")
    assert facts["by_scope"]["Building"]["conditional_codes_held"] == ["AU_RADIATION_LICENCE"]
    # It is a pack type, so it is not reported as a row that answers to no type.
    assert facts["rows_not_matching_any_pack_type"] == []


def test_a_pack_that_does_not_say_is_counted_as_before():
    plain = [{k: v for k, v in t.items() if k != "applies_by_default"} for t in TYPES]
    b = compute_pack_facts(plain, [], "AU")["by_scope"]["Building"]
    assert b["required_types"] == 4 and b["conditional_types"] == 0
