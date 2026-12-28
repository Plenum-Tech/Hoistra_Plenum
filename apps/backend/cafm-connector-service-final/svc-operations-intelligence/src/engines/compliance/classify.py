"""CCC §3 — classify an uploaded compliance PDF onto a CountryPack certificate type.

`/extract` needs a `certificate_type_code` up front. When the UDR chat uploads a raw
PDF without one (the common case for the 5-file batch — §3.1), this resolves it against
the seeded UK pack: caller-supplied code first, then Claude over the document text/PDF,
then a keyword heuristic. Returns the pack's own `certificate_type_code` (the code
`get_pack_type` / `extract` / `upsert_certificate` accept) plus its `cert_scope`.
"""
from __future__ import annotations

import json
import re
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from ...config import settings
from ...core.logging import get_logger
from .country_pack import get_pack_type, list_pack_types
from .verification_sources import canonicalize_type_code

log = get_logger(__name__)

#: Passes over the same document, and how many must agree. The architecture asks for three
#: on compliance certificates; two of three is the majority that makes an answer usable
#: while still refusing a three-way split.
_CLASSIFY_PASSES = 3
_CLASSIFY_QUORUM = 2

# Brand / regulation keywords that rarely appear in the pack type NAME but strongly
# imply a type. Maps a lowercase keyword → the canonical CCC code (matched against the
# pack via canonicalize on both sides, so pack-code or CCC-code seeding both resolve).
_KEYWORD_HINTS: dict[str, str] = {
    "cp17": "GAS_CP17",
    "gas safe": "GASSAFE_COMPANY",
    "gassafe": "GASSAFE_COMPANY",
    "acs": "ACS_GAS_CARD",
    "niceic": "NICEIC_CONTRACTOR",
    "napit": "NAPIT_REG",
    "eicr": "EICR",
    "18th edition": "CG_2382",
    "2382": "CG_2382",
    "emergency lighting": "EMERGENCY_LIGHTING",
    "bs 5266": "EMERGENCY_LIGHTING",
    "fire alarm": "FIRE_ALARM_SVC",
    "bs 5839": "FIRE_ALARM_SVC",
    "sprinkler": "SPRINKLER_TEST",
    "bs en 12845": "SPRINKLER_TEST",
    "fire door": "FIRE_DOOR",
    "fire risk assessment": "FRA",
    "bafe sp203": "BAFE_SP203",
    "bafe sp101": "BAFE_SP101",
    "nsi gold": "NSI_GOLD_FIRE",
    "legionella": "LEGIONELLA_RA",
    "acop l8": "LEGIONELLA_RA",
    "hsg274": "LEGIONELLA_RA",
    "cold water": "CWST_INSPECTION",
    "loler": "LOLER_LIFT",
    "leia": "LEIA_MEMBER",
    "pressure system": "WSE_PRESSURE",
    "written scheme": "WSE_PRESSURE",
    "asbestos survey": "ASBESTOS_SURVEY",
    "asbestos register": "ASBESTOS_REGISTER",
    "asbestos licence": "ASBESTOS_LICENCE",
    "hse licen": "ASBESTOS_LICENCE",
    "ukas": "UKAS_ASBESTOS",
    "p402": "BOHS_P40x",
    "p403": "BOHS_P40x",
    "p404": "BOHS_P40x",
    "lca": "LCA_REG",
    "epc": "EPC",
    "energy performance": "EPC",
    "display energy": "DEC",
    "tm44": "TM44",
    "air conditioning inspection": "TM44",
    "esos": "ESOS",
    "f-gas": "FGAS_LEAK",
    "f gas": "FGAS_LEAK",
    "refcom": "REFCOM_COMPANY",
    "2079": "CG_2079",
    "pat": "PAT",
    "portable appliance": "PAT",
    "boiler service": "BOILER_SVC",
    "health & safety policy": "HS_POLICY",
    "health and safety policy": "HS_POLICY",
    "risk assessment register": "RISK_REGISTER",
    "employers' liability": "EL_INSURANCE",
    "employers liability": "EL_INSURANCE",
    "public liability": "CONTRACTOR_PL",
    "higher-risk building": "HRB_REGISTRATION",
    "building safety case": "SAFETY_CASE",
    "chas": "CHAS_SSIP",
    "ssip": "CHAS_SSIP",
    "iso 9001": "ISO_9001",
    "iso 14001": "ISO_14001",
    "iso 45001": "ISO_45001",
    "professional indemnity": "PROFESSIONAL_INDEMNITY",
    "ev charg": "EV_CHARGER_INSPECTION",
    "electric vehicle charg": "EV_CHARGER_INSPECTION",
    "load bank": "GENERATOR_LOAD_TEST",
    "sia acs": "SIA_ACS",
    "approved contractor scheme": "SIA_ACS",
    "sia licen": "SIA_LICENCE",
    "bpca": "BPCA_MEMBER",
    "pest control": "BPCA_MEMBER",
    "basis prompt": "PESTICIDE_PAx",
    "pa1": "PESTICIDE_PAx",
    "pa6": "PESTICIDE_PAx",
}

# The 23 UK types by building use (28 Dec 2026), apart because a type here scores one hint however
# many of its words are found: a fire risk assessment names extinguishers, risers and kitchen
# extract, each with its standard, without being any of their certificates.
_UK_USE_KEYWORD_HINTS: dict[str, str] = {
    "care quality commission": "CQC_REGISTRATION",
    "cqc registration": "CQC_REGISTRATION",
    "htm 02-01": "MEDICAL_GAS_SYSTEM",
    "medical gas system": "MEDICAL_GAS_SYSTEM",
    "htm 03-01": "CRITICAL_VENTILATION",
    "critical ventilation": "CRITICAL_VENTILATION",
    "htm 04-01": "HOSPITAL_WATER_SAFETY_PLAN",
    "water safety plan": "HOSPITAL_WATER_SAFETY_PLAN",
    "htm 01-01": "STERILISER_VALIDATION",
    "washer disinfector": "STERILISER_VALIDATION",
    "steriliser validation": "STERILISER_VALIDATION",
    "htm 06-01": "HOSPITAL_ELECTRICAL",
    "ionising radiation": "RADIATION_REGISTRATION",
    "htm 07-01": "HEALTHCARE_WASTE_RECORD",
    "healthcare waste": "HEALTHCARE_WASTE_RECORD",
    "clinical waste": "HEALTHCARE_WASTE_RECORD",
    "cp12": "LANDLORD_GAS_SAFETY",
    "landlord gas safety": "LANDLORD_GAS_SAFETY",
    "smoke and carbon monoxide": "SMOKE_CO_ALARM",
    "multiple occupation": "HMO_LICENCE",
    "hmo licen": "HMO_LICENCE",
    "firefighting lift": "FIREFIGHTING_LIFT_CHECK",
    "residential evacuation plan": "RESIDENTIAL_EVACUATION_PLAN",
    "local exhaust ventilation": "LEV_EXAMINATION",
    "lev examination": "LEV_EXAMINATION",
    "food business registration": "FOOD_REGISTRATION",
    "martyn's law": "PUBLIC_PROTECTION_DUTY",
    "protection of premises": "PUBLIC_PROTECTION_DUTY",
    "extinguisher service": "FIRE_EXTINGUISHER_SERVICE",
    "bs 5306": "FIRE_EXTINGUISHER_SERVICE",
    "riser test": "RISER_TEST",
    "bs 9990": "RISER_TEST",
    "smoke control system": "SMOKE_CONTROL_SERVICE",
    "lightning protection": "LIGHTNING_PROTECTION_TEST",
    "62305": "LIGHTNING_PROTECTION_TEST",
    "kitchen extract": "KITCHEN_EXTRACT_CLEANING",
    "tr19": "KITCHEN_EXTRACT_CLEANING",
    "dbs check": "DBS_CHECK",
    "disclosure and barring": "DBS_CHECK",
    "medical gas competen": "MEDICAL_GAS_COMPETENCE",
}

# Name tokens too generic to carry signal on their own.
# Australia, kept apart because several of its keywords ("public liability", "sprinkler") are
# also UK hints and one keyword holds one code. A hint only scores inside the pack that
# holds its code, so these never pull a UK or US document.
_AU_KEYWORD_HINTS: dict[str, str] = {
    "sprinkler": "AU_SPRINKLER_AS1851",
    "fire alarm": "AU_FIRE_DETECTION_AS1851",
    "hydrant": "AU_HYDRANT_AS1851",
    "hose reel": "AU_HOSE_REEL_AS1851",
    "extinguisher": "AU_EXTINGUISHER_AS1851",
    "emergency lighting": "AU_EMERGENCY_LIGHTING_AS2293",
    "backflow": "AU_BACKFLOW_AS2845",
    "annual fire safety statement": "AU_FIRE_SAFETY_STATEMENT",
    "afss": "AU_FIRE_SAFETY_STATEMENT",
    "essential safety measures": "AU_FIRE_SAFETY_STATEMENT",
    "aesmr": "AU_FIRE_SAFETY_STATEMENT",
    "occupier's statement": "AU_FIRE_SAFETY_STATEMENT",
    "as 1670": "AU_FIRE_DETECTION_AS1851",
    "as 2118": "AU_SPRINKLER_AS1851",
    "as 2419": "AU_HYDRANT_AS1851",
    "as 2441": "AU_HOSE_REEL_AS1851",
    "as 2444": "AU_EXTINGUISHER_AS1851",
    "2293": "AU_EMERGENCY_LIGHTING_AS2293",
    "as 1905": "AU_FIRE_DOORS_AS1851",
    "as 3745": "AU_EMERGENCY_PLAN_AS3745",
    "evacuation diagram": "AU_EMERGENCY_PLAN_AS3745",
    "safety switch": "AU_RCD_TEST_AS3760",
    "rcd": "AU_RCD_TEST_AS3760",
    "test and tag": "AU_TEST_TAG_AS3760",
    "thermograph": "AU_SWITCHBOARD_THERMOGRAPHY",
    "as 1768": "AU_LIGHTNING_PROTECTION_AS1768",
    "plant item registration": "AU_LIFT_REGISTRATION",
    "as 1735": "AU_LIFT_INSPECTION_AS1735",
    "3788": "AU_PRESSURE_EQUIPMENT_AS3788",
    "1891.4": "AU_HEIGHT_SAFETY_AS1891",
    "anchor point": "AU_HEIGHT_SAFETY_AS1891",
    "building maintenance unit": "AU_BMU_INSPECTION",
    "cooling water system audit": "AU_COOLING_TOWER_AUDIT",
    "risk management plan": "AU_COOLING_TOWER_RMP",
    "2845": "AU_BACKFLOW_AS2845",
    "thermostatic mixing": "AU_TMV_AS4032",
    "4032.3": "AU_TMV_AS4032",
    "5601": "AU_GAS_APPLIANCE_SERVICE",
    "asbestos register": "AU_ASBESTOS_REGISTER",
    "asbestos management plan": "AU_ASBESTOS_REGISTER",
    "nabers energy": "AU_NABERS_ENERGY",
    "building energy efficiency certificate": "AU_BEEC",
    "beec": "AU_BEEC",
    "tenancy lighting assessment": "AU_TENANCY_LIGHTING_ASSESSMENT",
    "public liability": "AU_PUBLIC_LIABILITY",
    "workers compensation": "AU_WORKERS_COMPENSATION",
    "professional indemnity": "AU_PROFESSIONAL_INDEMNITY",
    "abn lookup": "AU_ABN_REGISTRATION",
    "australian business number": "AU_ABN_REGISTRATION",
    "labour hire": "AU_LABOUR_HIRE_LICENCE",
    "working with children": "AU_WORKING_WITH_CHILDREN_CHECK",
    "refrigerant trading authorisation": "AU_REFRIGERANT_TRADING_AUTHORISATION",
    "refrigerant handling licence": "AU_REFRIGERANT_HANDLING_LICENCE",
    "fpas": "AU_FIRE_PROTECTION_ACCREDITATION",
    "asbestos removal licence": "AU_ASBESTOS_REMOVAL_LICENCE",
    "high risk work": "AU_HIGH_RISK_WORK_LICENCE",
    "white card": "AU_CONSTRUCTION_INDUCTION_CARD",
    "master licence": "AU_SECURITY_MASTER_LICENCE",
    "safe work method statement": "AU_SWMS",
    "swms": "AU_SWMS",
    # Seven types that had no words of their own (21 Dec 2026). With the model silent each
    # landed on a neighbour that shares its standard or its subject: a kitchen exhaust clean
    # and a generator test read as fire detection (all three cite AS 1851), a lift
    # contractor's licence as the lift's inspection, an auditor's approval as the audit.
    "emergency warning and intercom": "AU_EWIS_AS1851",
    "ewis": "AU_EWIS_AS1851",
    "kitchen exhaust": "AU_KITCHEN_EXHAUST_AS1851",
    "generator": "AU_GENERATOR_SERVICE",
    "individual security licence": "AU_SECURITY_OPERATIVE_LICENCE",
    "security operative": "AU_SECURITY_OPERATIVE_LICENCE",
    "security licence": "AU_SECURITY_OPERATIVE_LICENCE",
    "security business licence": "AU_SECURITY_MASTER_LICENCE",
    # A rating certificate and a BEEC both name the "accredited assessor" who produced them, so
    # those two words say nothing about which document this is; "assessor accreditation" does.
    "assessor accreditation": "AU_NABERS_ASSESSOR",
    "accreditation as a nabers assessor": "AU_NABERS_ASSESSOR",
    "lift contractor": "AU_LIFT_CONTRACTOR_COMPETENCY",
    # An audit certificate is written on the auditor's letterhead, which says "approved cooling
    # water system auditor" - so that phrase is on both documents. It counts once for the
    # approval; the audit's own words count for the audit, and outvote it on an audit.
    "approved cooling water system auditor": "AU_COOLING_WATER_AUDITOR_APPROVAL",
    "audit certificate": "AU_COOLING_TOWER_AUDIT",
    "certificate of audit": "AU_COOLING_TOWER_AUDIT",
    "annual audit": "AU_COOLING_TOWER_AUDIT",
    # The conditional types (22 Dec 2026): building approvals, registrations, and hospital
    # engineering. Each is named by the words its own document carries; a standard number is
    # written with its prefix ("as 5369") because a bare four digits is also a phone number.
    "occupancy permit": "AU_OCCUPANCY_APPROVAL",
    "occupation certificate": "AU_OCCUPANCY_APPROVAL",
    "certificate of occupancy": "AU_OCCUPANCY_APPROVAL",
    "building permit": "AU_APPROVED_PLANS_PERMIT",
    "approved plans": "AU_APPROVED_PLANS_PERMIT",
    "performance solution": "AU_PERFORMANCE_SOLUTION",
    "fire engineering report": "AU_PERFORMANCE_SOLUTION",
    "fire safety schedule": "AU_FIRE_SAFETY_SCHEDULE",
    "essential safety measure schedule": "AU_FIRE_SAFETY_SCHEDULE",
    "access audit": "AU_ACCESS_AUDIT",
    "premises standards": "AU_ACCESS_AUDIT",
    "supplementary fire safety statement": "AU_SUPPLEMENTARY_FIRE_STATEMENT",
    "cause and effect": "AU_FIRE_INTERFACE_TEST",
    "cause-and-effect": "AU_FIRE_INTERFACE_TEST",
    "interface test": "AU_FIRE_INTERFACE_TEST",
    "certificate of compliance for electrical work": "AU_ELECTRICAL_COMPLIANCE_CERT",
    "electrical certificate of compliance": "AU_ELECTRICAL_COMPLIANCE_CERT",
    "certificate of electrical safety": "AU_ELECTRICAL_COMPLIANCE_CERT",
    "ccew": "AU_ELECTRICAL_COMPLIANCE_CERT",
    "fixed electrical installation": "AU_FIXED_ELECTRICAL_INSPECTION",
    "electrical safety assessment": "AU_FIXED_ELECTRICAL_INSPECTION",
    "high-voltage": "AU_HV_MAINTENANCE",
    "high voltage": "AU_HV_MAINTENANCE",
    "hv switching": "AU_HV_MAINTENANCE",
    "uninterruptible power": "AU_UPS_BATTERY_TEST",
    "ups and batter": "AU_UPS_BATTERY_TEST",
    "autonomy test": "AU_UPS_BATTERY_TEST",
    "hvac commissioning": "AU_HVAC_COMMISSIONING",
    "as 1668": "AU_HVAC_COMMISSIONING",
    "refrigerant service": "AU_REFRIGERANT_SERVICE_RECORD",
    "refrigerant recovery": "AU_REFRIGERANT_SERVICE_RECORD",
    "leak and recovery": "AU_REFRIGERANT_SERVICE_RECORD",
    "cooling water system registration": "AU_COOLING_TOWER_REGISTRATION",
    "cooling tower registration": "AU_COOLING_TOWER_REGISTRATION",
    "heterotrophic colony count": "AU_COOLING_TOWER_SAMPLING",
    "colony count": "AU_COOLING_TOWER_SAMPLING",
    "water risk management plan": "AU_WATER_RISK_MANAGEMENT_PLAN",
    "wrmp": "AU_WATER_RISK_MANAGEMENT_PLAN",
    "potable": "AU_WATER_SAMPLING",
    "water sampling": "AU_WATER_SAMPLING",
    "plumbing compliance certificate": "AU_PLUMBING_COMPLIANCE_CERT",
    # Not "plumbing and drainage" alone: that is the name of the Act a plumber's licence cites.
    "plumbing and drainage compliance": "AU_PLUMBING_COMPLIANCE_CERT",
    "certificate of compliance for plumbing": "AU_PLUMBING_COMPLIANCE_CERT",
    "trade waste": "AU_TRADE_WASTE_CONSENT",
    "plant design registration": "AU_PLANT_DESIGN_REGISTRATION",
    "pressure vessel design": "AU_PRESSURE_EQUIPMENT_REGISTRATION",
    "pressure equipment registration": "AU_PRESSURE_EQUIPMENT_REGISTRATION",
    "crane": "AU_LIFTING_PLANT_REGISTRATION",
    "clearance certificate": "AU_ASBESTOS_CLEARANCE",
    "clearance inspection": "AU_ASBESTOS_CLEARANCE",
    "dangerous goods": "AU_DANGEROUS_GOODS_LICENCE",
    "confined space": "AU_CONFINED_SPACE_PERMIT",
    "medical gas pipeline": "AU_MEDICAL_GAS_COMMISSIONING",
    "medical gas installation": "AU_MEDICAL_GAS_COMMISSIONING",
    "medical gas contractor": "AU_MEDICAL_GAS_LICENCE",
    "medical gas licen": "AU_MEDICAL_GAS_LICENCE",
    "medical gas supply": "AU_MEDICAL_GAS_SERVICE",
    "medical gas alarm": "AU_MEDICAL_GAS_SERVICE",
    "as/nzs 3003": "AU_PATIENT_AREA_ELECTRICAL_AS3003",
    "patient area": "AU_PATIENT_AREA_ELECTRICAL_AS3003",
    "body-protected": "AU_PATIENT_AREA_ELECTRICAL_AS3003",
    "cardiac-protected": "AU_PATIENT_AREA_ELECTRICAL_AS3003",
    "operating theatre": "AU_THEATRE_HVAC_VALIDATION",
    "air change": "AU_THEATRE_HVAC_VALIDATION",
    "isolation room": "AU_ISOLATION_ROOM_VERIFICATION",
    "pressure differential": "AU_ISOLATION_ROOM_VERIFICATION",
    "hepa": "AU_HEPA_INTEGRITY_TEST",
    "as 5369": "AU_STERILISER_VALIDATION_AS5369",
    "sterilis": "AU_STERILISER_VALIDATION_AS5369",
    "radiation management licence": "AU_RADIATION_LICENCE",
    "radiation licence": "AU_RADIATION_LICENCE",
    "possession licence": "AU_RADIATION_LICENCE",
    "shielding": "AU_RADIATION_SHIELDING_TEST",
    "private health facility": "AU_HEALTH_FACILITY_LICENCE",
    "health facility licen": "AU_HEALTH_FACILITY_LICENCE",
    "nsqhs standards accreditation": "AU_NSQHS_ACCREDITATION",
    "nsqhs accreditation": "AU_NSQHS_ACCREDITATION",
    "utility outage": "AU_UTILITY_OUTAGE_EXERCISE",
    "clinical continuity": "AU_UTILITY_OUTAGE_EXERCISE",
    "clinical waste": "AU_CLINICAL_WASTE_RECORD",
    "security of critical infrastructure": "AU_SOCI_REGISTRATION",
    "soci act": "AU_SOCI_REGISTRATION",
    "green star": "AU_VOLUNTARY_SUSTAINABILITY_RATING",
    "building management system": "AU_BMS_ALARM_TEST",
    "bms": "AU_BMS_ALARM_TEST",
    "compliance schedule": "AU_ASSET_COMPLIANCE_SCHEDULE",
}

_STOP_TOKENS = {
    "certificate",
    "report",
    "record",
    "inspection",
    "registration",
    "individual",
    "company",
    "test",
    "scheme",
    "annual",
    "membership",
    "competency",
    "card",
    "and",
    "the",
    "of",
    "for",
    "&",
}


def _tokens(text: str) -> list[str]:
    return [t for t in re.split(r"[^a-z0-9]+", (text or "").lower()) if t]


# Country signals for auto-routing an ingested document to the right CountryPack. Matched on a
# lowercased haystack (filename + extracted text). Order is priority only for ties.
_COUNTRY_SIGNALS: dict[str, tuple[str, ...]] = {
    "AU": (
        "as 1851", "as/nzs", "annual fire safety statement", "essential safety measures",
        "safework", "worksafe", "workcover", "icare", "nabers", "arctick", "fpas", "qbcc",
        "fair trading", "certificate of currency", "pty ltd", "abn ", "abn:", "australia",
        "new south wales", " nsw", "queensland", "whs regulation",
    ),
    "US": (
        "nfpa", "asme", "epa ", "osha", "ansi", "ashrae", "ul listed", "section 608",
        "niosh", "united states", "u.s.", "acord", "certificate of liability", "backflow",
        "nicet", "national board", "40 cfr", "state of ", "workers compensation",
    ),
    "UAE": (
        "dcd", "dewa", "esma", "civil defence", "civil defense", "dubai", "abu dhabi",
        "oshad", "trakhees", "united arab emirates", " uae", "municipality", "sharjah",
    ),
    "UK": (
        "gas safe", "niceic", "bafe", "napit", "bs 5839", "bs7671", "bs 7671",
        "united kingdom", "hse", "ukas", "fire risk assessment", "landlord", "sia acs",
        "electrical installation condition report",
    ),
}


# How many signals a country needs before a document is routed to it. Australia needs two:
# its list holds words a UK or US document also carries ("Pty Ltd" as an owner, "fair
# trading", "Queensland" in an address), and one of them must not move a document off the
# country it was uploaded under.
_MIN_SIGNALS: dict[str, int] = {"AU": 2}


async def _seeded_countries(session: AsyncSession) -> set[str]:
    try:
        rows = (
            await session.execute(
                text(
                    "SELECT DISTINCT country_code FROM plenum_cafm.country_certificate_packs"
                )
            )
        ).scalars().all()
        return {str(r).upper() for r in rows if r}
    except Exception:  # noqa: BLE001
        return {"UK"}


async def _detect_country(session: AsyncSession, haystack: str, *, fallback: str) -> str:
    """Pick the country whose pack the document most likely belongs to, among seeded packs."""
    seeded = await _seeded_countries(session)
    text_l = (haystack or "").lower()
    best, best_score = fallback, 0
    for country, sigs in _COUNTRY_SIGNALS.items():
        if country not in seeded:
            continue
        score = sum(1 for s in sigs if s in text_l)
        if score < _MIN_SIGNALS.get(country, 1):
            continue
        if score > best_score:
            best, best_score = country, score
    if best_score > 0:
        return best
    return fallback if fallback.upper() in seeded else (next(iter(seeded)) if seeded else "UK")


async def classify_certificate_type(
    session: AsyncSession,
    *,
    source_text: str | None = None,
    file_name: str | None = None,
    pdf_base64: str | None = None,
    country_code: str = "UK",
    certificate_type_code: str | None = None,
    cert_scope: str | None = None,
) -> dict[str, Any]:
    """Resolve a pack certificate type for one document.

    Returns ``{ok, certificate_type_code, certificate_type_name, cert_scope,
    confidence, method}``. ``certificate_type_code`` is the pack's own code so it feeds
    straight into ``extract_certificate_fields`` / ``upsert_certificate``.
    """
    haystack = f"{file_name or ''}\n{(source_text or '')[:8000]}"
    # Country routing: an explicit non-UK hint wins; otherwise auto-detect the country from the
    # document so a US/UAE certificate is classified + verified against ITS country's pack.
    hint = (country_code or "UK").strip().upper()
    effective_country = (
        hint if hint and hint != "UK"
        else await _detect_country(session, haystack, fallback=hint or "UK")
    )

    # 1) Caller already knows the type — just resolve the pack row (raw then canonical).
    if certificate_type_code and str(certificate_type_code).strip():
        pack = await _resolve_pack(session, certificate_type_code, effective_country)
        if pack:
            return _hit(pack, cert_scope, "high", "provided", effective_country)

    packs = await list_pack_types(session, country_code=effective_country)
    if not packs:
        return {
            "ok": False,
            "error": f"No {effective_country} country pack seeded.",
            "certificate_type_code": None,
            "cert_scope": cert_scope,
            "country_code": effective_country,
        }

    # 2) Claude classifier when a key is set and we have text or a PDF to read.
    if settings.anthropic_api_key and (
        (source_text and source_text.strip()) or pdf_base64
    ):
        picked = await _claude_classify(
            packs=packs,
            source_text=source_text or "",
            file_name=file_name,
            pdf_base64=pdf_base64 if not (source_text and source_text.strip()) else None,
        )
        if picked:
            pack = await _resolve_pack(session, picked, effective_country)
            if pack:
                return _hit(pack, cert_scope, "high", "claude", effective_country)

    # 3) Keyword heuristic fallback (works for scanned certs with an OCR text layer).
    pack, confidence = _heuristic_pick(packs, haystack)
    if pack:
        return _hit(pack, cert_scope, confidence, "heuristic", effective_country)

    return {
        "ok": False,
        "error": "Could not classify certificate type — confirm the type manually",
        "certificate_type_code": None,
        "cert_scope": cert_scope,
        "method": "unresolved",
        "country_code": effective_country,
    }


async def _resolve_pack(
    session: AsyncSession, code: str, country_code: str
) -> Any | None:
    """Match a pack row by the raw code, then by the canonicalised code."""
    pack = await get_pack_type(session, code, country_code=country_code)
    if pack:
        return pack
    canon = canonicalize_type_code(code)
    if canon and canon != code:
        pack = await get_pack_type(session, canon, country_code=country_code)
    return pack


def _hit(
    pack: Any,
    cert_scope: str | None,
    confidence: str,
    method: str,
    country_code: str | None = None,
) -> dict[str, Any]:
    scope = _norm_scope(cert_scope) or pack.certificate_scope
    return {
        "ok": True,
        "certificate_type_code": pack.certificate_type_code,
        "certificate_type_name": pack.certificate_type_name,
        "cert_scope": scope,
        "confidence": confidence,
        "method": method,
        "country_code": country_code or getattr(pack, "country_code", None),
    }


def _norm_scope(scope: str | None) -> str | None:
    if not scope:
        return None
    s = str(scope).strip().lower()
    if s.startswith("build"):
        return "Building"
    if s.startswith("vend") or s.startswith("contract"):
        return "Vendor"
    return None


def _heuristic_pick(packs: list[Any], haystack: str) -> tuple[Any | None, str]:
    hay = haystack.lower()
    by_canon: dict[str, Any] = {}
    for p in packs:
        canon = canonicalize_type_code(p.certificate_type_code) or p.certificate_type_code
        by_canon.setdefault(canon.upper(), p)

    scores: dict[int, float] = {}
    # Keyword hints — strong signal.
    for kw, canon in (*_KEYWORD_HINTS.items(), *_AU_KEYWORD_HINTS.items()):
        if kw in hay:
            target = by_canon.get(canon.upper())
            if target is not None:
                scores[id(target)] = scores.get(id(target), 0.0) + 3.0

    for canon in dict.fromkeys(c for kw, c in _UK_USE_KEYWORD_HINTS.items() if kw in hay):
        target = by_canon.get(canon.upper())
        if target is not None:
            scores[id(target)] = scores.get(id(target), 0.0) + 3.0

    # Name-token overlap — softer signal.
    for p in packs:
        name_tokens = [t for t in _tokens(p.certificate_type_name) if t not in _STOP_TOKENS]
        hits = sum(1 for t in set(name_tokens) if len(t) > 2 and t in hay)
        if hits:
            scores[id(p)] = scores.get(id(p), 0.0) + hits

    if not scores:
        return None, "low"

    best_id = max(scores, key=lambda k: scores[k])
    best = next((p for p in packs if id(p) == best_id), None)
    top = scores[best_id]
    ordered = sorted(scores.values(), reverse=True)
    gap = top - (ordered[1] if len(ordered) > 1 else 0.0)
    confidence = "medium" if top >= 3.0 and gap >= 1.0 else "low"
    return best, confidence


async def _claude_classify(
    *,
    packs: list[Any],
    source_text: str,
    file_name: str | None,
    pdf_base64: str | None,
) -> str | None:
    """Three passes over the document; the answer at least two of them agree on.

    Temperature is zero, so the passes should agree trivially — and where they do not, the
    document is genuinely ambiguous to the model and a single sample was never a safe way to
    resolve it. Returning None then is the useful answer: the keyword heuristic downstream is
    deterministic, and on a document it recognises it is right by construction.
    """
    import asyncio

    votes = await asyncio.gather(
        *(
            _claude_classify_once(
                packs=packs, source_text=source_text, file_name=file_name,
                pdf_base64=pdf_base64,
            )
            for _ in range(_CLASSIFY_PASSES)
        ),
        return_exceptions=True,
    )
    cast = [v for v in votes if isinstance(v, str) and v]
    if not cast:
        return None

    tally: dict[str, int] = {}
    for v in cast:
        tally[v] = tally.get(v, 0) + 1
    winner, count = max(tally.items(), key=lambda kv: (kv[1], kv[0]))

    if count < _CLASSIFY_QUORUM:
        # A split decision on the field that selects the regulation pack. Say so and stand
        # aside rather than passing off one of three guesses as the answer.
        log.warning("classify.claude_no_majority", votes=tally, file_name=file_name)
        return None
    if len(tally) > 1:
        log.info("classify.claude_split_vote", votes=tally, chose=winner,
                 file_name=file_name)
    return winner


async def _claude_classify_once(
    *,
    packs: list[Any],
    source_text: str,
    file_name: str | None,
    pdf_base64: str | None,
) -> str | None:
    try:
        import anthropic

        client = anthropic.AsyncAnthropic(api_key=settings.anthropic_api_key)
        catalogue = "\n".join(
            f"- {p.certificate_type_code} | {p.certificate_type_name} "
            f"| {p.certificate_scope}"
            for p in packs
        )
        prompt = (
            "You are classifying a UK facilities-management compliance document.\n\n"
            "Read the scheme name and its reference first. These documents print what they "
            "are in large type near the top or in the title — a scheme name and number such "
            "as BAFE SP101, BAFE SP203-1, CP12, EICR, ISO 9001, NICEIC — and that is the "
            "single most reliable signal. Match it against the catalogue before considering "
            "anything else. Do not settle for a code from the same subject area: BAFE SP101 "
            "(servicing fire extinguishers) and a fire alarm service certificate are both "
            "about fire and are different documents.\n\n"
            "Then decide who the certificate is about, which decides its scope:\n"
            "  vendor   — it certifies a COMPANY: 'this is to certify that <company> has "
            "complied with', a registration or competency scheme, a contractor "
            "accreditation. It names no property.\n"
            "  building — it certifies a PROPERTY or the work done at one: an address, a "
            "site, an installation, an inspection of premises.\n\n"
            "Catalogue (code | name | scope):\n"
            f"{catalogue}\n\n"
            'Return ONLY JSON: {"certificate_type_code": "<code>", '
            '"scope": "building|vendor", "confidence": "high|medium|low"}. '
            'Use a code exactly as listed, or "UNKNOWN" if none fit — a wrong code is worse '
            "than none, because it files the certificate under a regulation it is not "
            "subject to."
        )
        if file_name:
            prompt += f"\n\nFile name: {file_name}"

        content: list[dict[str, Any]] = []
        if pdf_base64 and len(pdf_base64) < 28_000_000:
            content.append(
                {
                    "type": "document",
                    "source": {
                        "type": "base64",
                        "media_type": "application/pdf",
                        "data": pdf_base64,
                    },
                }
            )
            model = "claude-haiku-4-5-20251001"
        else:
            if source_text.strip():
                prompt += f"\n\nDocument text (may be partial/OCR):\n{source_text[:9000]}"
            model = "claude-haiku-4-5-20251001"
        content.append({"type": "text", "text": prompt})

        resp = await client.messages.create(
            model=model,
            max_tokens=200,
            # Zero, not the SDK's default of 1.0. This picks one entry from a supplied
            # catalogue; there is no part of that task that sampling improves, and at 1.0
            # the same certificate came back as three different types on three uploads.
            temperature=0,
            messages=[{"role": "user", "content": content}],
        )
        raw = resp.content[0].text if resp.content else "{}"
        raw = re.sub(r"^```json\s*|\s*```$", "", raw.strip(), flags=re.I | re.M)
        data = json.loads(raw)
        code = str(data.get("certificate_type_code") or "").strip()
        if not code or code.upper() == "UNKNOWN":
            return None
        said_scope = str(data.get("scope") or "").strip().lower()
        if said_scope:
            implied = next(
                (str(p.certificate_scope).strip().lower()
                 for p in packs if str(p.certificate_type_code) == code),
                "",
            )
            if implied and said_scope != implied:
                # It read the document as one kind and chose a code that is the other. On
                # the certificate that prompted this work it read "vendor accreditation"
                # correctly and still picked a Building-scope code.
                log.warning("classify.scope_disagrees_with_code", code=code,
                            model_scope=said_scope, code_scope=implied,
                            file_name=file_name)
        return code
    except Exception as exc:  # noqa: BLE001 — classification is best-effort
        log.warning("classify.claude_failed", error=str(exc)[:200])
        return None
