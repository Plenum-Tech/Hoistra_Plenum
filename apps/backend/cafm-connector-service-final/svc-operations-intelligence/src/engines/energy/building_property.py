"""A building's property records, for the Buildings page tabs (10 Dec 2026).

GET /api/energy/buildings/{id}/property reads these. They are the owner's property-management
registers (rent roll, leases, arrears, budget against actual, payables, debt, insurance, tax,
valuation, capital projects, staff, affordable-housing compliance) that no other page shows.

Every statement is built from SECTIONS below and nothing else: each identifier passes SAFE_IDENT
and is checked against information_schema before it is used, so a deployment without a table or
a column reports that ("unavailable") instead of failing or pretending the building has none.
Every read is narrowed to one building and the asking company. Reads only.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime, time
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from ...core.logging import get_logger

log = get_logger(__name__)

SAFE_IDENT = re.compile(r"^[a-z_][a-z0-9_]{0,62}$")
ROW_LIMIT = 500


@dataclass(frozen=True)
class TableSpec:
    key: str
    table: str
    label: str
    columns: tuple[str, ...]
    order_by: str


def _t(key: str, label: str, columns: str, order_by: str, table: str | None = None) -> TableSpec:
    return TableSpec(key, table or key, label, tuple(c.strip() for c in columns.split(",")), order_by)


SECTIONS: dict[str, list[TableSpec]] = {
    "leasing": [
        _t("units", "Units", "id, unit_code, floor_label, unit_type, area_sqft, has_balcony, status, "
           "market_rent_monthly, floorplan_id", "floor_label DESC, unit_code"),
        _t("leases", "Leases", "lease_ref, unit_id, tenant_id, status, end_date, prior_rent_amount, "
           "rent_amount, renewal_offer_amount, renewal_status, move_in_date, move_out_date",
           "end_date, lease_ref"),
        _t("floorplans", "Floorplans", "id, floorplan_code, interior_area_sqft, has_balcony, spec_text",
           "floorplan_code"),
        _t("tenant_ledger", "Arrears", "charge_ref, unit_id, tenant_id, charge_type, period_month, "
           "amount, amount_paid, balance, status", "charge_ref"),
        _t("tenants", "Tenants", "id, tenant_code, tenant_name, tenant_type", "tenant_code"),
    ],
    "finance": [
        _t("budget_actuals", "Budget against actual", "account_name, category, period_month, "
           "period_months, budget_amount, actual_amount, variance_amount, variance_is_favorable, "
           "variance_note", "category DESC, account_name, period_month"),
        _t("invoice_payments", "Payables", "invoice_ref, vendor_name, gl_account_name, invoice_date, "
           "due_date, amount, payment_status, processing_stage", "invoice_ref"),
        _t("loans", "Debt", "loan_number, lender, current_balance, interest_rate_pct, monthly_payment, "
           "annual_debt_service, next_payment_due, maturity_date", "loan_number"),
        _t("insurance_policies", "Insurance policies", "id, policy_number, coverage_type, insurer, "
           "coverage_limit, expiration_date, status", "expiration_date"),
        _t("loan_insurance_requirements", "Insurance the lender requires", "coverage_type, policy_id, "
           "minimum_limit, compliance_status, status_as_of", "coverage_type"),
        _t("insurance_claims", "Insurance claims", "claim_number, topic, amount_requested, "
           "amount_received, status", "claim_number"),
        _t("property_tax_assessments", "Property tax", "tax_year, notice_date, appeal_deadline, "
           "deadline_basis, appeal_status, assessed_value, annual_tax", "tax_year"),
        _t("property_valuations", "Valuation", "valuation_date, noi_used, cap_rate_pct, market_value, "
           "notes", "valuation_date"),
        _t("acquisition_assessments", "Acquisition due diligence", "assessment_type, subject, finding, "
           "remaining_useful_life_years, notes", "assessment_type"),
        _t("ownership_transfers", "Ownership", "sequence_no, transfer_date, from_entity, to_entity, "
           "transfer_type, is_current_owner", "sequence_no"),
        _t("energy_tariff_history", "Electricity tariff", "effective_from, rate_per_kwh, "
           "change_vs_prior_pct, supplier", "effective_from"),
    ],
    "projects": [
        _t("capex_projects", "Capital projects", "project_code, project_name, status, schedule_status, "
           "budget_amount, forecast_at_completion, forecast_variance, planned_completion, "
           "forecast_completion, expected_annual_noi_benefit", "project_code"),
    ],
    "staff": [
        _t("employees", "Staff", "id, employee_code, full_name, job_title, staff_category, "
           "employment_status", "employee_code"),
        _t("staff_overtime_snapshots", "Overtime", "employee_id, as_of, ot_week, ot_dec_mtd, "
           "ot_q4_to_date, ot_ytd", "employee_id"),
        _t("staff_shifts", "Shifts", "employee_id, shift_date, start_time, end_time, scheduled_hours",
           "shift_date, employee_id"),
        _t("timesheets", "Timesheets", "employee_id, week_start, regular_hours, overtime_hours",
           "week_start, employee_id"),
        _t("staff_monthly_summaries", "Hours and headcount by month", "month, regular_hours, "
           "overtime_hours, beginning_headcount, ending_headcount, separations, "
           "technician_average_headcount, technician_separations", "month"),
    ],
    "affordable": [
        _t("agency_inspections", "Agency inspections", "inspection_category, inspection_date, "
           "next_inspection_due, result, score", "next_inspection_due"),
        _t("inspection_deficiencies", "Deficiencies", "unit_code, category, description, "
           "correction_due, status, completed_date", "correction_due"),
        _t("tenant_recertifications", "Recertifications", "unit_code, due_date, status, completed_date",
           "due_date"),
        _t("subsidy_receivables", "Subsidy", "period_month, amount_billed, amount_received, balance, "
           "potential_rental_income, earned_rental_income", "period_month"),
    ],
    "snapshot": [
        _t("building_kpi_snapshots", "Snapshot", "as_of, region, property_type, capacity, occupied, "
           "capacity_unit, compliance_due, compliant, violations_opened, violations_closed, "
           "ytd_noi_budget, ytd_noi_actual, annual_expense_budget, utility_budget", "as_of DESC"),
    ],
}

for _specs in SECTIONS.values():  # fail at import, never at request time
    for _s in _specs:
        for _ident in (_s.table, *_s.columns, *re.findall(r"[a-z_]+", _s.order_by)):
            if _ident not in ("desc", "asc") and not SAFE_IDENT.match(_ident):
                raise ValueError(f"unsafe identifier in SECTIONS: {_ident!r}")


def _json(v: Any) -> Any:
    if isinstance(v, Decimal):
        return int(v) if v == v.to_integral_value() else float(v)
    if isinstance(v, (date, datetime, time)):
        return v.isoformat()
    if isinstance(v, UUID):
        return str(v)
    return v


async def _columns(session: AsyncSession, tables: list[str]) -> dict[str, set[str]]:
    rows = (await session.execute(
        text("""SELECT table_name, column_name FROM information_schema.columns
                 WHERE table_schema = 'plenum_cafm' AND table_name = ANY(:t)"""),
        {"t": tables},
    )).all()
    have: dict[str, set[str]] = {}
    for table, column in rows:
        have.setdefault(table, set()).add(column)
    return have


async def building_property(session: AsyncSession, building_id: str, organization_id: str) -> dict:
    tables = sorted({s.table for specs in SECTIONS.values() for s in specs})
    have = await _columns(session, tables)
    params = {"b": str(building_id), "org": str(organization_id)}
    sections: dict[str, list[dict]] = {}
    for name, specs in SECTIONS.items():
        entries = []
        for spec in specs:
            entry: dict[str, Any] = {"key": spec.key, "label": spec.label}
            cols = have.get(spec.table)
            if not cols or not {"building_id", "organization_id"} <= cols:
                entry["unavailable"] = "table not in this database"
                entries.append(entry)
                continue
            picked = [c for c in spec.columns if c in cols]
            company = ("COALESCE(organization_id, org_id)" if "org_id" in cols else "organization_id")
            order = ", ".join(p for p in (o.strip() for o in spec.order_by.split(","))
                              if p.split()[0] in cols) or picked[0]
            sql = (f"SELECT {', '.join(picked)} FROM plenum_cafm.{spec.table} "
                   f"WHERE building_id = CAST(:b AS uuid) AND {company} = CAST(:org AS uuid) "
                   f"ORDER BY {order} LIMIT {ROW_LIMIT + 1}")
            rows = (await session.execute(text(sql), params)).mappings().all()
            entry.update(columns=picked,
                         rows=[[_json(r.get(c)) for c in picked] for r in rows[:ROW_LIMIT]],
                         count=min(len(rows), ROW_LIMIT), truncated=len(rows) > ROW_LIMIT)
            entries.append(entry)
        sections[name] = entries
    log.debug("building_property.read", building_id=str(building_id),
              rows=sum(e.get("count", 0) for es in sections.values() for e in es))
    return {"ok": True, "building_id": str(building_id), "sections": sections}
