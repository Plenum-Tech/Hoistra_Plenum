"""The 23 UK types by building use (28 Dec 2026) keep their own type in chat."""
from __future__ import annotations

import pytest

from src.agents.compliance_single_door import _UK_USE_HINTS, classify_compliance_certificate_doc

NAMES = [
    ("CQC_Registration_StMarys.pdf", "CQC_REGISTRATION"),
    ("Medical_Gas_System_Check_2026.pdf", "MEDICAL_GAS_SYSTEM"),
    ("HTM_03-01_Theatre_Ventilation_Verification.pdf", "CRITICAL_VENTILATION"),
    ("Water_Safety_Plan_HTM_04-01.pdf", "HOSPITAL_WATER_SAFETY_PLAN"),
    ("Steriliser_Validation_Unit3.pdf", "STERILISER_VALIDATION"),
    ("HTM-06-01-electrical-check.pdf", "HOSPITAL_ELECTRICAL"),
    ("Radiation_Registration_HSE.pdf", "RADIATION_REGISTRATION"),
    ("Clinical_Waste_Record_May.pdf", "HEALTHCARE_WASTE_RECORD"),
    ("CP12_Flat_4.pdf", "LANDLORD_GAS_SAFETY"),
    ("Landlord_Gas_Safety_Record.pdf", "LANDLORD_GAS_SAFETY"),
    ("Smoke_and_Carbon_Monoxide_Alarm_Check.pdf", "SMOKE_CO_ALARM"),
    ("HMO_Licence_12_High_Street.pdf", "HMO_LICENCE"),
    ("Firefighting_Lift_Monthly_Check.pdf", "FIREFIGHTING_LIFT_CHECK"),
    ("Residential_Evacuation_Plan.pdf", "RESIDENTIAL_EVACUATION_PLAN"),
    ("LEV_Thorough_Examination_Lab2.pdf", "LEV_EXAMINATION"),
    ("Food_Business_Registration.pdf", "FOOD_REGISTRATION"),
    ("Martyns_Law_Procedures.pdf", "PUBLIC_PROTECTION_DUTY"),
    ("Fire_Extinguisher_Service_2026.pdf", "FIRE_EXTINGUISHER_SERVICE"),
    ("Dry_Riser_Test_Certificate.pdf", "RISER_TEST"),
    ("Smoke_Control_System_Service.pdf", "SMOKE_CONTROL_SERVICE"),
    ("Lightning_Protection_Test.pdf", "LIGHTNING_PROTECTION_TEST"),
    ("Kitchen_Extract_Cleaning_TR19.pdf", "KITCHEN_EXTRACT_CLEANING"),
    ("DBS_Check_Record.pdf", "DBS_CHECK"),
    ("Medical_Gas_Competence_AP.pdf", "MEDICAL_GAS_COMPETENCE"),
]


def test_every_one_of_the_23_has_a_name_here():
    assert {c for _n, c in NAMES} == {c for _p, c, _s in _UK_USE_HINTS} and len(_UK_USE_HINTS) == 23


@pytest.mark.parametrize("name,code", NAMES)
def test_the_file_name_decides(name, code):
    got = classify_compliance_certificate_doc(name, source_text="Certificate.", peek_file=False)
    assert got["certificate_type_code"] == code


@pytest.mark.parametrize("name,code", [
    ("CP17_Boiler_House.pdf", "CP17"),
    ("Gas_Safety_Record_Tower.pdf", "CP17"),
    ("BAFE_SP101_Fire_Extinguisher_Service.pdf", "BAFE_SP101"),
    ("BAFE_SP105_Dry_and_Wet_Riser.pdf", "BAFE_SP105"),
    ("Fire_Alarm_Service.pdf", "FIRE_ALARM_SERVICE"),
    ("Legionella_Risk_Assessment.pdf", "L8_RISK"),
    ("EICR_car_park.pdf", "EICR"),
])
def test_their_neighbours_do_not_move(name, code):
    got = classify_compliance_certificate_doc(name, source_text="Certificate.", peek_file=False)
    assert got["certificate_type_code"] == code


def test_a_fire_risk_assessment_that_names_the_equipment_stays_one():
    text = ("Fire risk assessment. Fire extinguisher service in date, dry riser test due, kitchen "
            "extract cleaned to TR19, smoke control system not fitted, lightning protection seen.")
    got = classify_compliance_certificate_doc("scan001.pdf", source_text=text, peek_file=False)
    assert got["certificate_type_code"] == "FRA"


@pytest.mark.parametrize("name,text", [
    ("Fire_Extinguisher_Service.pdf", "Serviced to AS 1851. Firesafe Pty Ltd, ABN 11 222 333 444"),
    ("Lightning_Protection_Test.pdf", "Tested for Dubai Civil Defence, United Arab Emirates"),
    ("Fire_Extinguisher_Inspection.pdf", "Inspected to NFPA 10, OSHA 1910, United States"),
])
def test_another_countrys_document_is_not_given_a_uk_type(name, text):
    got = classify_compliance_certificate_doc(name, source_text=text, peek_file=False)
    assert got is None or got["certificate_type_code"] not in {c for _p, c, _s in _UK_USE_HINTS}
