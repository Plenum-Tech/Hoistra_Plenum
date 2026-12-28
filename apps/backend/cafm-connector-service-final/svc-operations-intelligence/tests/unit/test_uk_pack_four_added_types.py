"""Four UK types added 28 Dec 2026: 17 saved certificates were of kinds the pack did not hold.

They are conditional: none is owed by every building or vendor, so adding them must not put a
new gap in front of anybody who holds none.
"""
from __future__ import annotations

from types import SimpleNamespace
from uuid import uuid4

import pytest

from src.engines.compliance import classify, coverage
from src.engines.compliance import verification_sources as vs
from src.engines.compliance.channels import public_apis
from src.engines.compliance.country_pack import load_pack_json
from src.engines.compliance.register_links import listed_code

FOUR = {
    "EV_CHARGER_INSPECTION": ("Building", "EV Charger Inspection"),
    "GENERATOR_LOAD_TEST": ("Building", "Generator Load Bank Test"),
    "ISO_45001": ("Vendor", "ISO 45001:2018 OH&S Management System"),
    "PROFESSIONAL_INDEMNITY": ("Vendor", "Professional Indemnity Insurance"),
}


def _rows():
    return [SimpleNamespace(**{"applies_by_default": True, **t}) for t in load_pack_json()["certificate_types"]]


def test_the_four_are_in_the_pack_conditional_and_say_when_they_apply():
    held = {t["certificate_type_code"]: t for t in load_pack_json()["certificate_types"]}
    for code, (scope, saved_name) in FOUR.items():
        t = held[code]
        assert t["certificate_scope"] == scope and t["applies_by_default"] is False and t["applies_when"]
        assert t["frequency_text"] and listed_code(saved_name, "UK") == code
    # No law fixes how often a charger or a generator is tested, so no months are claimed.
    assert held["EV_CHARGER_INSPECTION"]["frequency_months"] is None
    assert held["GENERATOR_LOAD_TEST"]["frequency_months"] is None
    # Every other UK type is still expected of everybody.
    assert {c for c, t in held.items() if t.get("applies_by_default") is False} == set(FOUR)


def test_each_has_a_verification_source():
    sql = vs.SOURCES_SQL.read_text(encoding="utf-8")
    for code, (scope, _name) in FOUR.items():
        assert f"\n('{code}'" in sql.replace("\r\n", "\n"), code
        line = next(ln for ln in sql.splitlines() if ln.startswith(f"('{code}'"))
        assert f"'{scope.lower()}'" in line


@pytest.mark.parametrize("text,code", [
    ("EV charger inspection and test report. Charge point CP-03, car park level 1.", "EV_CHARGER_INSPECTION"),
    ("Generator load bank test record. 500 kVA standby set, 100% load for 2 hours.", "GENERATOR_LOAD_TEST"),
    ("ISO 45001:2018 certificate of registration, occupational health and safety. UKAS accredited.", "ISO_45001"),
    ("Professional indemnity insurance certificate. Limit of indemnity 5,000,000 any one claim.", "PROFESSIONAL_INDEMNITY"),
    ("ISO 14001:2015 environmental management certificate", "ISO_14001"),
    ("Contractors public liability insurance certificate", "CONTRACTOR_PL_INSURANCE")])
def test_a_document_of_each_kind_lands_on_its_type(text, code):
    picked, _ = classify._heuristic_pick(_rows(), text)
    assert picked is not None and picked.certificate_type_code == code


async def test_professional_indemnity_asks_the_insurers_register(monkeypatch):
    asked = []

    async def fca(*, insurer_name):
        asked.append(insurer_name)
        return {"ok": True}

    monkeypatch.setattr(public_apis, "_fca_register", fca)
    await public_apis.run_public_api_check(certificate_type_code="PROFESSIONAL_INDEMNITY", insurer_name="Aviva Insurance Limited")
    assert asked == ["Aviva Insurance Limited"]


@pytest.mark.parametrize("trade", [None, "General"])
async def test_a_vendor_without_them_has_no_new_gap_and_one_with_them_is_credited(monkeypatch, trade):
    a, b = str(uuid4()), str(uuid4())
    row = {"trade_category": "General", "status": "Current", "country_code": "UK"}
    certs = [{**row, "vendor_id": a, "certificate_type_code": "ISO_9001"},
             {**row, "vendor_id": b, "certificate_type_code": "ISO_9001"},
             {**row, "vendor_id": b, "certificate_type_code": "ISO_45001"}]

    async def pack(session, *, country_code, scope):
        return [r for r in _rows() if r.certificate_scope == scope]

    async def vendors(session, organization_id):
        return [{"id": a, "vendor_name": "A"}, {"id": b, "vendor_name": "B"}]

    async def listed(session, **kw):
        return certs

    monkeypatch.setattr(coverage, "list_pack_types", pack)
    monkeypatch.setattr(coverage, "_vendor_rows", vendors)
    monkeypatch.setattr(coverage.cert_svc, "list_certificates", listed)
    got = {v["vendor_name"]: v for v in (await coverage.vendor_coverage(None, trade_category=trade))["vendors"]}
    for v in got.values():
        assert not {"ISO_45001", "PROFESSIONAL_INDEMNITY"} & set(v["gaps"])
    if trade is None:
        assert got["B"]["on_record"] == got["A"]["on_record"] + 1
