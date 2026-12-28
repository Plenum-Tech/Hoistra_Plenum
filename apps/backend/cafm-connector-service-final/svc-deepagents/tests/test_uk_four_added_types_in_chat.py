"""A document of one of the four UK types added 28 Dec 2026 keeps its own type in chat."""
from __future__ import annotations

import pytest

from src.agents.compliance_single_door import classify_compliance_certificate_doc


@pytest.mark.parametrize("name,code,scope", [
    ("EV_Charger_Inspection_CP03.pdf", "EV_CHARGER_INSPECTION", "Building"),
    ("Electric vehicle charge points test report.pdf", "EV_CHARGER_INSPECTION", "Building"),
    ("Generator_Load_Bank_Test_2026.pdf", "GENERATOR_LOAD_TEST", "Building"),
    ("ISO45001_certificate_UKAS.pdf", "ISO_45001", "Vendor"),
    ("Professional-Indemnity-Insurance.pdf", "PROFESSIONAL_INDEMNITY", "Vendor"),
    # Neighbours that must not move.
    ("ISO14001_certificate.pdf", "ISO_14001", "Vendor"),
    ("Public_Liability_Insurance.pdf", "CONTRACTOR_PL_INSURANCE", "Vendor"),
    ("EICR_car_park.pdf", "EICR", "Building"),
])
def test_the_file_name_decides(name, code, scope):
    got = classify_compliance_certificate_doc(name, source_text="Certificate.", peek_file=False)
    assert (got["certificate_type_code"], got["cert_scope"]) == (code, scope)
