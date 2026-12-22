"""The Australian compliance pack.

Until 17 Dec 2026 Hoistra knew three countries. "AU", "AUS" and "Australia" each matched no
pack: the live pack route answered "No pack types for AU", an Australian certificate uploaded
without a country was read against the UK certificate types, and a building in Australia
showed nothing as missing because nothing was required of it.

The pack is national standards and model WHS law. Where the states differ (the annual fire
statement is the AFSS in NSW, the AESMR in Victoria, the Occupier's Statement in Queensland)
it is ONE certificate type whose wording names the state forms, because a type per state
would show every building two false gaps.
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from src.engines.compliance import classify
from src.engines.compliance.certificates import _normalize_state
from src.engines.compliance.country_pack import PACK_PATHS, load_pack_json
from src.engines.compliance.verification_sources import canonicalize_type_code, normalize_country
from src.engines.energy.buildings import country_code_for
from src.models import CountryCertificatePack


def _pack() -> dict:
    return load_pack_json(PACK_PATHS["AU"])


def _rows() -> list[SimpleNamespace]:
    return [SimpleNamespace(**t) for t in _pack()["certificate_types"]]


def test_the_pack_is_bundled_and_says_what_it_is():
    pack = _pack()
    assert pack["country_code"] == "AU" and pack["pack_id"] == "AU-COMPLIANCE-v1.0"
    types = pack["certificate_types"]
    building = [t for t in types if t["certificate_scope"] == "Building"]
    vendor = [t for t in types if t["certificate_scope"] == "Vendor"]
    assert pack["type_counts"] == {"building": len(building), "vendor": len(vendor), "total": len(types)}
    assert len(building) + len(vendor) == len(types), "a type has a scope that is neither Building nor Vendor"
    assert len(building) >= 30 and len(vendor) >= 25
    # The types expected of every building, apart from the conditional ones (see the end of
    # this file). A conditional vendor type does not exist: applicability is a building's.
    assert sum(1 for t in building if t.get("applies_by_default", True)) == 35
    assert all(t.get("applies_by_default", True) for t in vendor)


def test_no_type_is_listed_twice_and_every_code_is_australian():
    types = _pack()["certificate_types"]
    codes = [t["certificate_type_code"] for t in types]
    names = [t["certificate_type_name"] for t in types]
    assert len(codes) == len(set(codes))
    assert len(names) == len(set(names))
    # The chat's intake routes a winning type to its country by this prefix.
    assert all(c.startswith("AU_") for c in codes)
    assert all(t["country_code"] == "AU" and t["pack_version"] == "1.0" for t in types)


def test_every_type_fits_the_table_it_is_loaded_into():
    limits = {c.name: c.type.length for c in CountryCertificatePack.__table__.columns if getattr(c.type, "length", None)}
    for t in _pack()["certificate_types"]:
        for col, limit in limits.items():
            value = t.get(col)
            assert value is None or len(str(value)) <= limit, (t["certificate_type_code"], col, len(str(value)))
        assert t["frequency_months"] is None or t["frequency_months"] > 0
        assert t["regulation_reference"], t["certificate_type_code"]
        assert set(t["key_fields_schema"]) == {"required", "optional"}


def test_a_state_form_is_one_type_not_one_per_state():
    types = {t["certificate_type_code"]: t for t in _pack()["certificate_types"]}
    statement = types["AU_FIRE_SAFETY_STATEMENT"]
    for state_form in ("NSW", "VIC", "QLD"):
        assert state_form in statement["regulation_reference"]
    fire_statements = [c for c in types if "FIRE_SAFETY_STATEMENT" in c or "AESMR" in c or "OCCUPIER" in c]
    assert fire_statements == ["AU_FIRE_SAFETY_STATEMENT"]


@pytest.mark.parametrize("spelling", ["AU", "au", " Australia ", "AUS", "Commonwealth of Australia"])
def test_every_spelling_of_the_country_reaches_the_pack(spelling: str):
    assert normalize_country(spelling) == "AU"
    assert normalize_country(spelling) in PACK_PATHS


def test_a_building_in_australia_resolves_to_the_same_code():
    for name in ("Australia", "AUS", "AU", "New South Wales", "Queensland", "NSW", "Tasmania"):
        assert country_code_for(name) == "AU", name
    # "WA" and "SA" are also Washington and South Africa: a bare code stays itself. Victoria is
    # also a city in Canada: a name that could mean two places resolves to nothing.
    assert country_code_for("WA") == "WA"
    assert country_code_for("Victoria") is None


def test_the_other_countries_resolve_as_before():
    assert normalize_country("GB") == "UK" and normalize_country("USA") == "US" and normalize_country("AE") == "UAE"
    assert normalize_country(None) == "UK"


def test_states_are_spelled_out():
    assert _normalize_state("nsw", "AU") == "New South Wales"
    assert _normalize_state("VIC", "AU") == "Victoria"
    assert _normalize_state("Queensland", "AUS") == "Queensland"
    assert _normalize_state("Jervis Bay", "AU") == "Jervis Bay", "an unmapped place is kept as written"


def test_an_australian_code_is_not_rewritten_to_a_uk_scheme():
    # CODE_ALIASES maps onto UK scheme codes and applies to the UK only.
    assert canonicalize_type_code("AU_PUBLIC_LIABILITY", "AU") == "AU_PUBLIC_LIABILITY"
    assert canonicalize_type_code("AU_PUBLIC_LIABILITY") == "AU_PUBLIC_LIABILITY"


class _Seeded:
    """Stands in for the session: only the seeded-countries query is asked of it."""

    def __init__(self, countries):
        self._countries = countries

    async def execute(self, *_a, **_k):
        return SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: list(self._countries)))


AFSS = ("Annual Fire Safety Statement. Harbour Quay Tower, 12 Wharf Street, Sydney NSW 2000. "
        "Assessed by an accredited practitioner (fire safety) FPAS F012345A under AS 1851-2012. "
        "Owner: Harbour Quay Holdings Pty Ltd ABN 12 345 678 901.")
CURRENCY = ("Certificate of Currency. Workers Compensation. icare NSW. Employer: Coastline Mechanical Pty Ltd "
            "ABN 98 765 432 109. Period of insurance 30 June 2026 to 30 June 2027.")
UK_EICR = "Electrical Installation Condition Report. NICEIC approved contractor. BS 7671. 14 King Street, Manchester, United Kingdom."
US_COI = "ACORD Certificate of Liability Insurance. Workers Compensation and Employers' Liability. State of New York. OSHA."


@pytest.mark.asyncio
@pytest.mark.parametrize("text,country", [(AFSS, "AU"), (CURRENCY, "AU"), (UK_EICR, "UK"), (US_COI, "US")])
async def test_a_document_is_routed_to_its_own_country(text: str, country: str):
    session = _Seeded(["UK", "US", "UAE", "AU"])
    assert await classify._detect_country(session, text.lower(), fallback="UK") == country


@pytest.mark.asyncio
async def test_before_the_pack_is_seeded_nothing_is_routed_to_it():
    # A country whose pack is not in the database is never the answer: the document would
    # be classified against no types at all.
    session = _Seeded(["UK", "US", "UAE"])
    assert await classify._detect_country(session, AFSS.lower(), fallback="UK") != "AU"


@pytest.mark.parametrize("text,code", [
    (AFSS, "AU_FIRE_SAFETY_STATEMENT"),
    (CURRENCY, "AU_WORKERS_COMPENSATION"),
    ("Certificate of Currency - Public and Products Liability. Limit of indemnity AUD 20,000,000.", "AU_PUBLIC_LIABILITY"),
    ("Backflow prevention device test report to AS/NZS 2845.3. RPZD serial 44120. Pass.", "AU_BACKFLOW_AS2845"),
    ("Cooling water system audit certificate. Approved auditor. Public Health Regulation 2022.", "AU_COOLING_TOWER_AUDIT"),
    ("NABERS Energy rating certificate. 5.5 stars. Base building. Valid to 14 March 2027.", "AU_NABERS_ENERGY"),
    ("ARCtick Refrigerant Trading Authorisation AU12345. Australian Refrigeration Council.", "AU_REFRIGERANT_TRADING_AUTHORISATION"),
    ("Asbestos register and asbestos management plan, reviewed under WHS Regulation Part 8.3.", "AU_ASBESTOS_REGISTER"),
    ("Emergency lighting and exit sign six-monthly discharge test to AS/NZS 2293.2.", "AU_EMERGENCY_LIGHTING_AS2293"),
    ("Thermostatic mixing valve annual service report AS 4032.3. Outlet 43.5 deg C.", "AU_TMV_AS4032"),
])
def test_the_commonest_documents_land_on_their_type(text: str, code: str):
    picked, _confidence = classify._heuristic_pick(_rows(), text)
    assert picked is not None and picked.certificate_type_code == code


def test_an_australian_hint_never_scores_inside_another_countrys_pack():
    uk = [SimpleNamespace(**t) for t in load_pack_json(PACK_PATHS["UK"])["certificate_types"]]
    picked, _ = classify._heuristic_pick(uk, "Annual fire safety statement AFSS for a building in Sydney")
    assert picked is None or not picked.certificate_type_code.startswith("AU_")
    # And every hint names a type the pack really holds.
    codes = {t["certificate_type_code"] for t in _pack()["certificate_types"]}
    assert set(classify._AU_KEYWORD_HINTS.values()) <= codes


def test_the_register_table_names_real_types():
    pack = _pack()
    codes = {t["certificate_type_code"] for t in pack["certificate_types"]}
    for reg in pack["verification_registers"]:
        assert reg["verification_url"].startswith("https://")
        named = {a for a in reg["aliases"] if a.startswith("AU_")}
        assert named <= codes, (reg["register"], named - codes)


def test_every_type_has_a_verification_source_and_the_seed_runs_in_order():
    """A pack type with no row in compliance_verification_sources strands every "verify" on it
    at not_configured. The seed is generated from the pack; this fails if one is edited alone."""
    import re

    from src.engines.compliance import verification_sources as vs

    name = "compliance_verification_sources_country_au.sql"
    assert name in vs.COUNTRY_SQL_FILES
    sql = (vs.SOURCES_SQL.parent / name).read_text(encoding="utf-8")
    seeded = re.findall(r"^\('(AU_[A-Z0-9_]+)','AU','(building|vendor)','[^']+','(website|self_produced)'", sql, re.M)
    by_code = {code: scope for code, scope, _channel in seeded}
    types = _pack()["certificate_types"]
    assert set(by_code) == {t["certificate_type_code"] for t in types}
    assert all(by_code[t["certificate_type_code"]] == t["certificate_scope"].lower() for t in types)
    # No register here has a connected API, and the file must not claim one.
    assert "'yes'" not in sql and "public_api" not in sql
    # The migration runner applies files in name order: the column this file writes is added
    # by ..._country.sql, which must sort first.
    names = sorted(p.name for p in vs.SOURCES_SQL.parent.glob("compliance_verification_sources*.sql"))
    assert names.index("compliance_verification_sources_country.sql") < names.index(name)


@pytest.mark.asyncio
@pytest.mark.parametrize("text", [
    "Gas safety record CP12 for a flat owned by Smith Holdings Pty Ltd.",
    "Certificate issued following an Office of Fair Trading approved code inspection.",
    "Contractor's head office: 4 Albert Street, Queensland Road, London.",
])
async def test_one_australian_looking_word_does_not_move_a_document(text: str):
    session = _Seeded(["UK", "US", "UAE", "AU"])
    assert await classify._detect_country(session, text.lower(), fallback="UK") == "UK"


# ── every type lands on itself with the model silent (21 Dec 2026) ───────────────
#
# The model reads a document first; the keyword picker is what answers when it does not.
# Run over all 63 types, 7 landed on a neighbour: a kitchen exhaust clean and a generator test
# on fire detection (all three cite AS 1851), a lift contractor's licence on the lift's
# inspection, an auditor's approval on the audit. The ten "commonest documents" above did not
# include any of them.

_FOOT = " Issued for premises at 12 Wharf Street, Sydney NSW 2000, Australia. ABN 12 345 678 901. Pty Ltd."


def _a_document_naming(t: dict) -> str:
    return (f"{t['certificate_type_name']}. {t.get('issuing_body') or ''}. "
            f"{t.get('regulation_reference') or ''}." + _FOOT)


@pytest.mark.parametrize("t", _pack()["certificate_types"], ids=lambda t: t["certificate_type_code"])
def test_a_document_that_names_a_type_lands_on_that_type(t: dict):
    picked, _confidence = classify._heuristic_pick(_rows(), _a_document_naming(t))
    assert picked is not None and picked.certificate_type_code == t["certificate_type_code"]


@pytest.mark.asyncio
async def test_every_type_is_routed_to_australia():
    session = _Seeded(["UK", "US", "UAE", "AU"])
    for t in _pack()["certificate_types"]:
        got = await classify._detect_country(session, _a_document_naming(t).lower(), fallback="UK")
        assert got == "AU", t["certificate_type_code"]


@pytest.mark.parametrize("text,code", [
    ("EWIS annual service record. Occupant warning system tested to AS 1851-2012. Warden intercom points operational.", "AU_EWIS_AS1851"),
    ("Kitchen exhaust hood, duct and fan cleaned and inspected. Grease filters replaced. Before and after photographs attached.", "AU_KITCHEN_EXHAUST_AS1851"),
    ("Standby diesel generator six-monthly service. Load bank test 2 hours at 80%. Fuel polished.", "AU_GENERATOR_SERVICE"),
    ("Security licence Class 1A, 1C. NSW Police Security Licensing and Enforcement Directorate. Licensee: J. Citizen.", "AU_SECURITY_OPERATIVE_LICENCE"),
    ("Master licence 000102030. Security Industry Act 1997 (NSW). Coastline Security Pty Ltd.", "AU_SECURITY_MASTER_LICENCE"),
    ("NABERS Accredited Assessor certificate of accreditation, Energy for Offices. Assessor number 4411.", "AU_NABERS_ASSESSOR"),
    ("Lift contractor electrical contractor licence 123456C. Technicians hold restricted lift mechanic certificates.", "AU_LIFT_CONTRACTOR_COMPETENCY"),
    ("Approved cooling water system auditor. Approval under the Public Health Regulation 2022, issued by NSW Health.", "AU_COOLING_WATER_AUDITOR_APPROVAL"),
    # The neighbours keep their own documents.
    ("Cooling water system audit certificate. Approved auditor. Public Health Regulation 2022.", "AU_COOLING_TOWER_AUDIT"),
    ("Fire detection and alarm system annual service to AS 1851. Fire indicator panel, detectors and sounders tested.", "AU_FIRE_DETECTION_AS1851"),
    ("Lift annual safety inspection to AS 1735. Car, landing doors, governor and buffers examined.", "AU_LIFT_INSPECTION_AS1735"),
    ("Building Energy Efficiency Certificate BEEC B1234-2026/1. NABERS Energy 4.5 stars. Tenancy lighting assessment attached.", "AU_BEEC"),
])
def test_the_seven_that_had_no_words_of_their_own_and_their_neighbours(text: str, code: str):
    picked, _confidence = classify._heuristic_pick(_rows(), text)
    assert picked is not None and picked.certificate_type_code == code


# ── what the first real Australian documents showed (21 Dec 2026) ────────────────
#
# 133 PDFs were built for Banksia Quay Tower's certificates and read back with this code. Two
# things failed that the single-sentence documents above could not show.

def test_an_audit_certificate_on_the_auditors_letterhead_is_still_the_audit():
    # The auditor's letterhead says what the auditor is. With two hints on those words the
    # approval outvoted the audit on every audit certificate that auditor issued.
    text = ("Hydra Compliance Auditors | NSW Health approved cooling water system auditor #CWA-0412 | "
            "9 Wattle Street, Ultimo NSW 2007, Australia\n"
            "Cooling Water System Annual Audit Certificate (Legionella)\n"
            "Banksia Quay Tower, 88 Banksia Quay Road, Pyrmont, Sydney NSW 2009. "
            "Risk management plan audited; cooling towers CT-01 and CT-02 comply.")
    picked, _ = classify._heuristic_pick(_rows(), text)
    assert picked.certificate_type_code == "AU_COOLING_TOWER_AUDIT"


def test_a_rating_that_names_its_accredited_assessor_is_still_the_rating():
    text = ("NABERS Energy rating certificate. Banksia Quay Tower, Sydney NSW. 5.0 stars, base building. "
            "Rating prepared by a NABERS Accredited Assessor. Valid to 08/07/2027.")
    picked, _ = classify._heuristic_pick(_rows(), text)
    assert picked.certificate_type_code == "AU_NABERS_ENERGY"


def test_a_certificate_number_with_an_underscore_is_read_whole():
    # The engine's own labelled line. The pattern stopped at the first underscore, matched
    # nothing, and the number was then taken from a contractor licence in the letterhead: the
    # same number for every document that contractor issued, which on ingest is one certificate.
    from src.engines.compliance.extract import _heuristic_extract

    text = ("Harbourline Mechanical Services Pty Ltd | NSW contractor licence 318452C | Alexandria NSW 2015\n"
            "Air-Handling and Water System Microbial Control Maintenance (AS/NZS 3666.2)\n"
            "Compliance Engine - canonical fields\n"
            "certificate_number: AU_AIR_WATER_SYSTEMS_AS3666-B-761-2026\n"
            "issue_date: 03/11/2026\nexpiry_date: 03/11/2027\n")
    fields, _conf = _heuristic_extract(text, ["certificate_number", "issue_date", "expiry_date"])
    assert fields["certificate_number"] == "AU_AIR_WATER_SYSTEMS_AS3666-B-761-2026"
    assert (fields["issue_date"], fields["expiry_date"]) == ("2026-11-03", "2027-11-03")


# ── conditional types (22 Dec 2026) ──────────────────────────────────────────────
#
# The first Australian portfolio's own compliance matrix held 82 kinds of evidence; 43 of them
# were types the pack did not have: building approvals, plant registrations, hospital
# engineering. They are in the pack so a document of that kind is filed under its own name,
# and marked conditional so no building is measured against a steriliser validation unless
# its own record says it has a steriliser (tests for that: test_coverage_follows_a_buildings_
# own_record.py).

def test_a_conditional_type_says_what_it_depends_on_and_claims_no_interval_it_was_not_given():
    conditional = [t for t in _pack()["certificate_types"] if t.get("applies_by_default") is False]
    assert len(conditional) == 43
    for t in conditional:
        assert t["certificate_scope"] == "Building"
        assert set(t["applies_when"]) == {"hospital", "office"} and all(t["applies_when"].values())
        assert t["regulation_url"].startswith("https://") and t["issuing_body"] and t["frequency_text"]
        # A one-off document (an occupancy permit) has no expiry to demand.
        assert t["key_fields_schema"]["required"][:2] == ["certificate_number", "issue_date"]
    # The source gave an interval in words for all but one of these. Months are written only
    # where it gave a number: monthly cooling water sampling.
    with_months = {t["certificate_type_code"]: t["frequency_months"] for t in conditional if t["frequency_months"]}
    assert with_months == {"AU_COOLING_TOWER_SAMPLING": 1}


@pytest.mark.parametrize("text,code", [
    ("Occupancy permit or occupation certificate. Class 9a, 10 levels. Issued 15 August 2013 by the building certifier.", "AU_OCCUPANCY_APPROVAL"),
    ("Integrated cause-and-effect test record. Fire system interfaces: lifts, HVAC shutdown, door release.", "AU_FIRE_INTERFACE_TEST"),
    ("HV maintenance, protection and switching records. 11 kV high-voltage transformer TX-01.", "AU_HV_MAINTENANCE"),
    ("UPS and batteries: capacity, autonomy and fault test report. 30 minute autonomy test passed.", "AU_UPS_BATTERY_TEST"),
    ("Legionella and heterotrophic colony count results, cooling tower CT-01, monthly sample.", "AU_COOLING_TOWER_SAMPLING"),
    ("Water risk management plan (WRMP) for a prescribed facility. Reviewed by the water safety team.", "AU_WATER_RISK_MANAGEMENT_PLAN"),
    ("Trade waste consent and monitoring returns. Grease arrestor discharge to sewer.", "AU_TRADE_WASTE_CONSENT"),
    ("Asbestos removal: clearance inspection and clearance certificate before reoccupation, by an independent licensed assessor.", "AU_ASBESTOS_CLEARANCE"),
    ("Confined space entry permit and risk assessment. Tank T-2. Standby person named.", "AU_CONFINED_SPACE_PERMIT"),
    ("Medical gas pipeline installation and commissioning test evidence to AS 2896. Oxygen, medical air, suction.", "AU_MEDICAL_GAS_COMMISSIONING"),
    ("Medical gas supply and alarms: servicing, alarm, reserve and functional test report.", "AU_MEDICAL_GAS_SERVICE"),
    ("Patient area electrical verification to AS/NZS 3003. Body-protected and cardiac-protected areas, RCD and LIM tests.", "AU_PATIENT_AREA_ELECTRICAL_AS3003"),
    ("Operating theatre HVAC validation: pressure, filtration and air change report. 20 air changes per hour.", "AU_THEATRE_HVAC_VALIDATION"),
    ("HEPA filter integrity and replacement validation report. DOP scan test passed.", "AU_HEPA_INTEGRITY_TEST"),
    ("Steriliser validation, qualification and monitoring evidence under AS 5369:2023.", "AU_STERILISER_VALIDATION_AS5369"),
    ("Radiation management licence and equipment registration. CT scanner, fixed X-ray.", "AU_RADIATION_LICENCE"),
    ("Clinical waste storage assessment and disposal records. Consignment notes attached.", "AU_CLINICAL_WASTE_RECORD"),
    # The neighbours keep their own documents.
    ("Cooling water system risk management plan, reviewed every five years. Cooling towers CT-01 and CT-02.", "AU_COOLING_TOWER_RMP"),
    ("Annual Fire Safety Statement (AFSS). Each measure in the fire safety schedule was assessed by an accredited practitioner.", "AU_FIRE_SAFETY_STATEMENT"),
    ("Asbestos register and asbestos management plan, reviewed under WHS Regulation Part 8.3.", "AU_ASBESTOS_REGISTER"),
    ("Pressure equipment in-service inspection to AS/NZS 3788. Air receiver, relief valve tested.", "AU_PRESSURE_EQUIPMENT_AS3788"),
    ("NABERS Energy rating certificate. 5.5 stars. Base building. Valid to 14 March 2027.", "AU_NABERS_ENERGY"),
])
def test_a_conditional_types_own_document_lands_on_it_and_its_neighbours_keep_theirs(text: str, code: str):
    picked, _confidence = classify._heuristic_pick(_rows(), text)
    assert picked is not None and picked.certificate_type_code == code
