"""An owner's property records, uploaded for one building, land linked - in both writers (11 Dec 2026).

Before this, an upload resolved codes to ids for assets, vendors, contracts and parts only. A rent
ledger naming unit "101" and lease "L-101" was written with no unit and no lease, and where the column
is required (tenant_ledger.unit_id, staff_shifts.employee_id, loan_insurance_requirements.loan_id,
capex_project_assets.project_id) every row was refused. And every building has a unit 101: looked up
across the company, two matches link neither.

The workbook here is one register per sheet, headed with the register's own columns plus the codes
it names (unit_code, tenant_code, employee_code, loan_number, ...). It is uploaded for B-101 while
B-102 already has a unit 101 and an employee S1, and uploaded twice: the second run adds nothing.
A ledger's balance and a budget line's variance are computed by the database and are never sent; a
rota's "07:00" is a time of day.
Python's writer and the engine must write the same rows (test_write_parity._parity).
"""
from __future__ import annotations

import asyncpg
import pytest

from src.engine import client

from .conftest import DSN
from .test_write_parity import B101, ORG, SEED_B101, _parity

pytestmark = pytest.mark.skipif(not client.engine_available(),
                                reason="hoist-engine not built (engine/scripts/dev.sh build-linux)")

B102 = "00000000-0000-4000-8000-0000000b0102"
OTHER_UNIT = "00000000-0000-4000-8000-0000000c0101"
OTHER_EMPLOYEE = "00000000-0000-4000-8000-0000000e0001"
ASSET = "00000000-0000-4000-8000-0000000a0001"

SEED = [
    SEED_B101,
    f"INSERT INTO plenum_cafm.buildings (building_id, organization_id, name, building_code) "
    f"VALUES ('{B102}', '{ORG}', 'Ashgrove Court', 'B-102')",
    # B-102's own unit 101 and employee S1: a company-wide lookup would find two of each.
    f"INSERT INTO plenum_cafm.units (id, organization_id, building_id, unit_code, unit_name, unit_type, status, "
    f"area_sqft) VALUES ('{OTHER_UNIT}', '{ORG}', '{B102}', '101', 'Flat 101', 'residential', 'occupied', 700)",
    f"INSERT INTO plenum_cafm.employees (id, organization_id, building_id, employee_code, job_title, "
    f"staff_category, employment_status) VALUES ('{OTHER_EMPLOYEE}', '{ORG}', '{B102}', 'S1', 'Porter', "
    f"'Janitorial', 'active')",
    f"INSERT INTO plenum_cafm.assets (id, organization_id, building_id, asset_name, asset_code) "
    f"VALUES ('{ASSET}', '{ORG}', '{B101}', 'Roof', 'A-1')",
    "INSERT INTO plenum_cafm.gl_accounts (account_code, account_name, category, counts_toward_noi) "
    "VALUES ('SP-01', 'Base rent', 'income', true)",
]

ROUTING = {
    "Floorplans": "floorplans", "Units": "units", "Tenants": "tenants", "Leases": "leases",
    "Tenant Ledger": "tenant_ledger", "Employees": "employees", "Staff Shifts": "staff_shifts",
    "Loans": "loans", "Insurance Policies": "insurance_policies",
    "Loan Insurance Requirements": "loan_insurance_requirements", "Capex Projects": "capex_projects",
    "Capex Project Assets": "capex_project_assets", "Budget Actuals": "budget_actuals",
}

# Children before parents on purpose: the write order puts each register after what it names.
TABLES = {
    "Tenant Ledger": [
        {"charge_ref": "C-1", "unit": "101", "lease_ref": "L-101", "tenant_code": "T-1", "charge_type": "base rent",
         "amount": "2000", "amount_paid": "0", "balance": "2000", "status": "unpaid"},
        {"charge_ref": "C-2", "unit": "102", "lease_ref": None, "tenant_code": None, "charge_type": "CAM",
         "amount": "150", "amount_paid": "50", "balance": "100", "status": "partial"},
    ],
    "Leases": [
        {"lease_ref": "L-101", "unit_code": "101", "tenant_code": "T-1", "start_date": "2026-02-01",
         "end_date": "2027-01-31", "rent_amount": "2000", "prior_rent_amount": "1900",
         "renewal_status": "renewal offered"},
    ],
    "Units": [
        {"unit_code": "101", "unit_name": "Apt 101", "unit_type": "residential", "status": "occupied",
         "area_sqft": "750", "floorplan_code": "A1"},
        {"unit_code": "102", "unit_name": "Apt 102", "unit_type": "residential", "status": "vacant",
         "area_sqft": "1100", "floorplan_code": "B1"},
    ],
    "Floorplans": [
        {"floorplan_code": "A1", "interior_area_sqft": "750", "has_balcony": "false"},
        {"floorplan_code": "B1", "interior_area_sqft": "1100", "has_balcony": "true"},
    ],
    "Tenants": [{"tenant_code": "T-1", "tenant_name": "Acme Retail"}],
    "Staff Shifts": [
        {"employee_code": "S1", "shift_date": "2026-12-07", "start_time": "07:00", "end_time": "15:00",
         "scheduled_hours": "8"},
    ],
    "Employees": [
        {"employee_code": "S1", "job_title": "Engineer", "staff_category": "Engineering",
         "employment_status": "active"},
    ],
    "Loan Insurance Requirements": [
        {"loan_number": "LN-1", "policy_number": "POL-1", "coverage_type": "property", "compliance_status": "met",
         "status_as_of": "2026-12-01"},
    ],
    "Loans": [
        {"loan_number": "LN-1", "current_balance": "100000", "interest_rate_pct": "5.0", "monthly_payment": "1000",
         "annual_debt_service": "12000", "next_payment_due": "2027-01-01", "balance_as_of": "2026-12-01"},
    ],
    "Insurance Policies": [
        {"policy_number": "POL-1", "coverage_type": "property", "expiration_date": "2027-03-01", "status": "active"},
    ],
    "Capex Project Assets": [{"project_code": "P-1", "asset_code": "A-1"}],
    "Capex Projects": [
        {"project_code": "P-1", "project_name": "Roof", "budget_amount": "100000", "forecast_at_completion": "110000",
         "planned_completion": "2027-03-31", "forecast_completion": "2027-04-30"},
    ],
    "Budget Actuals": [
        {"account_code": "SP-01", "account_name": "Base rent", "category": "income", "fiscal_year": "2026",
         "period_month": "2026-01-01", "budget_amount": "1000", "actual_amount": "900"},
        # The company's own chart of accounts: a code no other company's list holds still lands
        # (migrations/property_records_codes_per_building.sql dropped the link to gl_accounts).
        {"account_code": "OWN-4000", "account_name": "Repairs", "category": "operating expense",
         "fiscal_year": "2026", "period_month": "2026-01-01", "budget_amount": "500", "actual_amount": "650",
         "variance_amount": "150"},
    ],
}


async def _fetch(sql: str) -> list:
    conn = await asyncpg.connect(DSN)
    try:
        return [tuple(r) for r in await conn.fetch(sql)]
    finally:
        await conn.close()


async def test_property_records_land_linked_within_their_building(parity_db, monkeypatch, tmp_path):
    sc = {"seed": SEED, "routing": ROUTING, "tables": TABLES, "building": B101}
    # Uploaded twice: the second run finds every row already on file and adds nothing.
    py, _go = await _parity(sc, monkeypatch, tmp_path, runs=2)
    assert not py[0]["row_errors"], py[0]["row_errors"]

    q = "plenum_cafm"
    # Each register once - the re-upload doubled nothing.
    for table, n in (("floorplans", 2), ("tenants", 1), ("leases", 1), ("tenant_ledger", 2), ("loans", 1),
                     ("insurance_policies", 1), ("loan_insurance_requirements", 1), ("capex_projects", 1),
                     ("capex_project_assets", 1), ("budget_actuals", 2), ("staff_shifts", 1)):
        rows = await _fetch(f"SELECT count(*) FROM {q}.{table}")
        assert rows[0][0] == n, f"{table}: {rows[0][0]} rows, expected {n}"
    assert (await _fetch(f"SELECT count(*) FROM {q}.units WHERE building_id = '{B101}'"))[0][0] == 2
    assert (await _fetch(f"SELECT count(*) FROM {q}.employees WHERE building_id = '{B101}'"))[0][0] == 1

    # Every row is the selected building's and the company's.
    for table in ("floorplans", "units", "tenants", "leases", "tenant_ledger", "employees", "staff_shifts", "loans",
                  "insurance_policies", "loan_insurance_requirements", "capex_projects", "capex_project_assets",
                  "budget_actuals"):
        stray = await _fetch(f"SELECT count(*) FROM {q}.{table} WHERE building_id IS DISTINCT FROM '{B101}' "
                             f"AND building_id IS DISTINCT FROM '{B102}' OR organization_id IS DISTINCT FROM '{ORG}'")
        assert stray[0][0] == 0, table

    # The links, each to B-101's own record - never B-102's unit 101 or employee S1.
    unit101 = (await _fetch(f"SELECT id FROM {q}.units WHERE building_id = '{B101}' AND unit_code = '101'"))[0][0]
    assert str(unit101) != OTHER_UNIT
    lease = await _fetch(f"SELECT l.unit_id, t.tenant_code FROM {q}.leases l JOIN {q}.tenants t ON t.id = l.tenant_id")
    assert lease == [(unit101, "T-1")]
    ledger = await _fetch(f"SELECT g.charge_ref, u.unit_code, u.building_id::text, l.lease_ref FROM {q}.tenant_ledger g "
                          f"JOIN {q}.units u ON u.id = g.unit_id LEFT JOIN {q}.leases l ON l.id = g.lease_id ORDER BY 1")
    assert ledger == [("C-1", "101", B101, "L-101"), ("C-2", "102", B101, None)]
    plans = await _fetch(f"SELECT u.unit_code, f.floorplan_code FROM {q}.units u JOIN {q}.floorplans f "
                         f"ON f.id = u.floorplan_id ORDER BY 1")
    assert plans == [("101", "A1"), ("102", "B1")]
    shift = await _fetch(f"SELECT e.building_id::text, e.job_title FROM {q}.staff_shifts s "
                         f"JOIN {q}.employees e ON e.id = s.employee_id")
    assert shift == [(B101, "Engineer")]
    req = await _fetch(f"SELECT l.loan_number, p.policy_number FROM {q}.loan_insurance_requirements r "
                       f"JOIN {q}.loans l ON l.id = r.loan_id JOIN {q}.insurance_policies p ON p.id = r.policy_id")
    assert req == [("LN-1", "POL-1")]
    cpa = await _fetch(f"SELECT p.project_code, a.asset_code FROM {q}.capex_project_assets x "
                       f"JOIN {q}.capex_projects p ON p.id = x.project_id JOIN {q}.assets a ON a.id = x.asset_id")
    assert cpa == [("P-1", "A-1")]

    # A sheet's code columns are what its links were resolved from, not new columns of the register.
    added = await _fetch("SELECT table_name, column_name FROM information_schema.columns WHERE table_schema = "
                         "'plenum_cafm' AND table_name IN ('leases', 'tenant_ledger', 'units', 'staff_shifts', "
                         "'loan_insurance_requirements', 'capex_project_assets') AND column_name IN ('unit', "
                         "'tenant_code', 'floorplan_code', 'employee_code', 'loan_number', 'policy_number', "
                         "'project_code', 'lease_ref_1')")
    assert added == [], added


async def test_a_same_named_column_elsewhere_is_not_taken_for_a_property_link(parity_db, monkeypatch, tmp_path):
    # work_orders.project_id is not a capital project: a work order naming "project P-1" keeps no link to it.
    seed = SEED + [f"INSERT INTO plenum_cafm.capex_projects (id, organization_id, building_id, project_code, "
                   f"project_name, budget_amount, forecast_at_completion, planned_completion, forecast_completion) "
                   f"VALUES ('00000000-0000-4000-8000-0000000d0001', '{ORG}', '{B101}', 'P-1', 'Roof', 1, 1, "
                   f"'2027-01-01', '2027-01-01')"]
    sc = {"seed": seed, "routing": {"WOs": "work_orders"}, "building": B101,
          "tables": {"WOs": [{"wo_code": "W-1", "description": "Patch roof", "project_code": "P-1", "site": "B-101"}]}}
    await _parity(sc, monkeypatch, tmp_path)
    cols = {r[0] for r in await _fetch("SELECT column_name FROM information_schema.columns WHERE table_schema = "
                                       "'plenum_cafm' AND table_name = 'work_orders'")}
    if "project_id" in cols:
        assert await _fetch("SELECT project_id FROM plenum_cafm.work_orders") == [(None,)]


async def test_computed_values_are_the_databases_and_times_are_times(parity_db, monkeypatch, tmp_path):
    sc = {"seed": SEED, "routing": ROUTING, "tables": TABLES, "building": B101}
    await _parity(sc, monkeypatch, tmp_path)
    assert await _fetch("SELECT charge_ref, balance::text FROM plenum_cafm.tenant_ledger ORDER BY 1") == [
        ("C-1", "2000.00"), ("C-2", "100.00")]
    assert await _fetch("SELECT account_code, variance_amount::text FROM plenum_cafm.budget_actuals "
                        "ORDER BY 1") == [("OWN-4000", "150.00"), ("SP-01", "-100.00")]
    assert await _fetch("SELECT start_time::text, end_time::text FROM plenum_cafm.staff_shifts") == [
        ("07:00:00", "15:00:00")]


# ── every other register (one row each), linked the same way ─────────────────────────────

METER = "00000000-0000-4000-8000-0000000e0e01"
REST_SEED = SEED + [
    f"INSERT INTO plenum_cafm.energy_meters (id, organization_id, building_id, meter_type, mpan, description) "
    f"VALUES ('{METER}', '{ORG}', '{B101}', 'electricity', 'M-1', 'Whole building')",
]
REST_ROUTING = {
    **ROUTING,
    "Affordable Programs": "affordable_programs", "Agency Inspections": "agency_inspections",
    "Inspection Deficiencies": "inspection_deficiencies", "Tenant Recertifications": "tenant_recertifications",
    "Subsidy Receivables": "subsidy_receivables", "Timesheets": "timesheets",
    "Staff Overtime Snapshots": "staff_overtime_snapshots", "Staff Monthly Summaries": "staff_monthly_summaries",
    "Building KPI Snapshots": "building_kpi_snapshots", "Property Tax Assessments": "property_tax_assessments",
    "Property Valuations": "property_valuations", "Ownership Transfers": "ownership_transfers",
    "Acquisition Assessments": "acquisition_assessments", "Building Violations": "building_violations",
    "Insurance Claims": "insurance_claims", "Invoice Payments": "invoice_payments",
    "Energy Tariff History": "energy_tariff_history", "Usage Expectations": "usage_expectations",
}
REST_TABLES = {
    **TABLES,
    "Affordable Programs": [{"program": "LIHTC", "agency": "State HFA", "restricted_units": "2"}],
    "Agency Inspections": [{"program": "LIHTC", "inspection_category": "REAC", "next_inspection_due": "2027-05-01"}],
    "Inspection Deficiencies": [{"unit_code": "101", "category": "electrical", "description": "Outlet cover",
                                 "status": "outstanding", "correction_due": "2027-01-15"}],
    "Tenant Recertifications": [{"unit_code": "101", "lease_ref": "L-101", "program": "LIHTC",
                                 "due_date": "2026-12-31", "status": "pending"}],
    "Subsidy Receivables": [{"program": "LIHTC", "period_month": "2026-11-01", "amount_billed": "5000",
                             "amount_received": "3000", "balance": "2000"}],
    "Timesheets": [{"employee_code": "S1", "week_start": "2026-11-30", "week_ending": "2026-12-06",
                    "regular_hours": "40", "overtime_hours": "4"}],
    "Staff Overtime Snapshots": [{"employee_code": "S1", "as_of": "2026-12-09", "ot_week": "4", "ot_ytd": "60"}],
    "Staff Monthly Summaries": [{"month": "2026-11-01", "regular_hours": "320", "overtime_hours": "12"}],
    "Building KPI Snapshots": [{"as_of": "2026-12-09", "capacity": "2", "occupied": "1", "capacity_unit": "units"}],
    "Property Tax Assessments": [{"tax_year": "2027", "deadline_basis": "internal", "appeal_status": "not filed",
                                  "appeal_deadline": "2027-03-01"}],
    "Property Valuations": [{"valuation_date": "2026-06-30", "valuation_type": "income", "market_value": "4200000"}],
    "Ownership Transfers": [{"sequence_no": "1", "transfer_date": "2015-05-01", "transfer_type": "sale",
                             "to_entity": "Owner LLC"}],
    "Acquisition Assessments": [{"assessment_type": "Phase I ESA", "subject": "Environmental",
                                 "finding": "No recognized environmental conditions"}],
    "Building Violations": [{"violation_number": "V-1", "status": "open", "issued_date": "2026-10-01",
                             "description": "Blocked exit", "severity": "major", "category": "fire", "agency": "FDNY"}],
    "Insurance Claims": [{"claim_number": "CL-1", "policy_number": "POL-1", "topic": "Water damage",
                          "description": "Burst pipe", "status": "open", "amount_requested": "25000"}],
    "Invoice Payments": [{"invoice_ref": "INV-1", "vendor_name": "Nobody", "amount": "1200",
                          "payment_status": "unpaid", "gl_account_name": "Repairs"}],
    "Energy Tariff History": [{"mpan": "M-1", "utility": "electricity", "effective_from": "2026-01-01",
                               "rate_per_kwh": "0.21"}],
    "Usage Expectations": [{"meter": "Whole building", "period_month": "2026-11-01", "expected_kwh": "1000",
                            "actual_kwh": "1100"}],
}


async def test_every_property_register_lands_linked(parity_db, monkeypatch, tmp_path):
    sc = {"seed": REST_SEED, "routing": REST_ROUTING, "tables": REST_TABLES, "building": B101}
    py, _go = await _parity(sc, monkeypatch, tmp_path, runs=2)
    assert not py[0]["row_errors"], py[0]["row_errors"]
    q = "plenum_cafm"
    for table in sorted(set(REST_ROUTING.values())):
        rows = REST_TABLES[next(k for k, v in REST_ROUTING.items() if v == table)]
        n = (await _fetch(f"SELECT count(*) FROM {q}.{table} WHERE building_id = '{B101}'"))[0][0]
        # Every row once, though the workbook was uploaded twice.
        assert n == (2 if table == "units" else len(rows)), f"{table}: {n} rows for {len(rows)} in the sheet"
    links = {
        "agency_inspections.program_id": "SELECT count(*) FROM plenum_cafm.agency_inspections WHERE program_id IS NOT NULL",
        "inspection_deficiencies.unit_id": "SELECT count(*) FROM plenum_cafm.inspection_deficiencies WHERE unit_id IS NOT NULL",
        "tenant_recertifications.*": "SELECT count(*) FROM plenum_cafm.tenant_recertifications WHERE unit_id IS NOT NULL "
                                     "AND lease_id IS NOT NULL AND program_id IS NOT NULL",
        "subsidy_receivables.program_id": "SELECT count(*) FROM plenum_cafm.subsidy_receivables WHERE program_id IS NOT NULL",
        "timesheets.employee_id": "SELECT count(*) FROM plenum_cafm.timesheets WHERE employee_id IS NOT NULL",
        "staff_overtime_snapshots.employee_id": "SELECT count(*) FROM plenum_cafm.staff_overtime_snapshots "
                                                "WHERE employee_id IS NOT NULL",
        "insurance_claims.policy_id": "SELECT count(*) FROM plenum_cafm.insurance_claims WHERE policy_id IS NOT NULL",
        "energy_tariff_history.meter_id": f"SELECT count(*) FROM plenum_cafm.energy_tariff_history WHERE meter_id = '{METER}'",
        "usage_expectations.meter_id": f"SELECT count(*) FROM plenum_cafm.usage_expectations WHERE meter_id = '{METER}'",
    }
    for name, sql in links.items():
        assert (await _fetch(sql))[0][0] == 1, name
    # Computed by the database, not sent: billed 5000 - received 3000.
    assert (await _fetch("SELECT balance::text FROM plenum_cafm.subsidy_receivables"))[0][0] == "2000.00"


async def test_warranties_link_to_their_asset_and_are_not_added_twice(parity_db, monkeypatch, tmp_path):
    # 11 Dec 2026: an Asset Warranties sheet uploaded twice doubled the Maintenance page's warranty
    # schedule, and its asset_code became a column of asset_warranties.
    sc = {"seed": SEED, "routing": {"Asset Warranties": "asset_warranties"}, "building": B101,
          "tables": {"Asset Warranties": [
              {"asset_code": "A-1", "warranty_type": "manufacturer", "provider": "RoofCo",
               "start_date": "2020-01-01", "expiry_date": "2030-01-01"},
              {"asset_code": "A-1", "warranty_type": "extended", "provider": "RoofCo",
               "start_date": "2030-01-02", "expiry_date": "2032-01-01"},
          ]}}
    py, _go = await _parity(sc, monkeypatch, tmp_path, runs=2)
    assert not py[0]["row_errors"], py[0]["row_errors"]
    rows = await _fetch(f"SELECT w.warranty_type, a.asset_code, w.building_id::text FROM plenum_cafm.asset_warranties w "
                        f"JOIN plenum_cafm.assets a ON a.id = w.asset_id ORDER BY 1")
    assert rows == [("extended", "A-1", B101), ("manufacturer", "A-1", B101)]
    cols = {r[0] for r in await _fetch("SELECT column_name FROM information_schema.columns WHERE table_schema = "
                                       "'plenum_cafm' AND table_name = 'asset_warranties'")}
    assert "asset_code" not in cols
