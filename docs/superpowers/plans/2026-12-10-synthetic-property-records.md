# Synthetic Property Records (B-751..B-754) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Load the 18 synthetic CSVs into `hoistra_test` as four new buildings, so they show on the existing pages, in new
property tabs on the Buildings page, and in chat.

**Architecture:**
- **Load.** A generator turns the CSVs into deterministic SQL. A runner then does everything inside ONE transaction:
  creates the buildings with the app's own `create_building`, runs schema, data, checks, and rolls back unless `--apply`.
- **Backend.** One read-only ops-intel route serves a building's property records through an allow-listed table spec.
- **Frontend.** Renders that spec as tabs.
- **Chat.** Gets the 4 Dec records-engine changes back from the stash, plus the new tables.

**Tech Stack:** Postgres 16 (Azure), Python 3.12 + SQLAlchemy 2 async (ops-intel), React/Vite (frontend, `node --test`),
svc-deepagents (LangChain, pytest in Docker).

**Spec:** `docs/superpowers/specs/2026-12-10-synthetic-property-records-design.md`

## Global Constraints

- **Git.** No `git commit`, `merge`, `stash`, `reset` or `push` (Hussain's hard rule). Where a step would say "Commit",
  leave the work uncommitted and list the changed files instead.
- **DB writes.** Writes to `hoistra_test` happen only through `run_load.py --apply`, `udr_scoped_views.sql` and the
  catalogue rebuild, and each runs only after Hussain says "apply". Every other DB access is read-only:
  `PGOPTIONS='-c default_transaction_read_only=on'`.
- **Company.** Plenum Technologies, `organization_id = 'ad88d1ed-4376-447c-8196-e4e5b81d5af6'`.
- **Building codes:**

  | Code | Name | Use type | Region | Floors | GFA (m²) |
  |---|---|---|---|---|---|
  | B-751 | Maple Residential | Residential | East | 3 | none |
  | B-752 | Cedar Office | Commercial | East | none | 9290 |
  | B-753 | Harbor Hospital | Hospital | West | none | 18581 |
  | B-754 | Willow Affordable | Residential | West | none | none |

  All four are country US.
- **Undo tag.** `data_batch = 'synthetic-pm-20261209'` on every row of a table that has the column. Core-table rows use
  `uuid5(NAMESPACE_URL, 'synthetic-pm-20261209/<table>/<source key>')` ids, so undo deletes by id.
- **As-of date:** `2026-12-09` (README). Money is USD; `energy_meters.tariff_gbp_per_kwh` holds USD for US buildings.
- **No invented values.** A field the CSV does not give is NULL. Derived values are allowed only where the plan names
  the formula.
- **Untouched.** No row of B-741..B-744, US-001, US-002 or any other building changes. No ALTER on core tables:
  buildings, assets, work_orders, vendors, energy_meters, meter_readings, compliance_certificates, ppm_visits.
- **New tables** carry:
  - `id uuid PRIMARY KEY DEFAULT gen_random_uuid()`, `organization_id uuid NOT NULL`, `building_id uuid NOT NULL`;
  - `data_batch text`, `created_at timestamptz DEFAULT now()`;
  - no FK to core tables. FKs between this load's own tables are fine.
- **Locks.** Every write transaction runs `SET LOCAL lock_timeout = '5s'; SET LOCAL statement_timeout = '120s'`.
- **Load folder:** `~/Desktop/hoist/synthetic-pm-data/` (outside the repo). CSV source:
  `~/Downloads/Hoistra_Synthetic_Property_Source_Files/`.
- **Reference dumps** (read-only, made 10 Dec), in `/private/tmp/claude-501/s/489184490466/scratchpad/pm2/`:
  `cols.txt` (columns), `cons.txt` (constraints), `shape.txt` (B-741 core-row shapes). Re-make them if the scratchpad is
  gone.

## Review Focus

1. **A user allocated only to B-741 opens B-751's property route** → expect 403, before any SQL runs. Pinned in Task 5,
   Step 1.
2. **A dry run that leaves anything behind.** `create_building` commits on its own; in a dry run that commit must land
   in a savepoint and roll back. Pinned in Task 3, Step 4: after the dry run, a read-only count of B-751..B-754 is 0.
3. **A building with no property rows** (e.g. B-301) → each tab says "No <thing> on record.", not blank and not an
   error. Pinned in Task 6, Step 1.
4. **The property route fails** (timeout, 500) → the tab shows the plain error, and the graph panel above it still
   renders. Pinned in Task 6, Step 1.
5. **A chat question on an old domain** ("which certificates expire next month") still routes to compliance after the
   port. Pinned in Task 7, Step 4 by the ported 92-case routing test.

---

## The mapping (single source for Tasks 1–2)

The 4 Dec tables are defined in `~/Desktop/hoist/us-pm-data/01_schema.sql`. "Relax" means
`ALTER TABLE … ALTER COLUMN … DROP NOT NULL` in Task 2. Code prefixes (`B-751-…`) avoid the global UNIQUE keys on
`employee_code`, `policy_number`, `claim_number`, `loan_number`, `project_code` and `charge_ref`.

| CSV | Rows → table | Field rules |
|---|---|---|
| 07 | 4 → `building_kpi_snapshots` (NEW) | one row per building, as_of 2026-12-09. Columns: region, property_type, capacity, occupied, capacity_unit, compliance_due, compliant, violations_opened, violations_closed, ytd_noi_budget, ytd_noi_actual, annual_expense_budget, utility_budget. |
| A1/B1/C1 | 3 → `floorplans` (NEW) | building B-751; floorplan_code, interior_area_sqft, has_balcony, spec_text = the file text. |
| 02 | 9 → `units`, 9 → `leases` (B-751) | **units:** unit_code = Unit, unit_name = Unit, floor_label = Floor, unit_type 'residential', area_sqft, has_balcony, status = lower(Status); new `floorplan_id` → floorplans.id; market_rent_monthly = "Current asking or contract rent" only when Status ≠ Occupied. **leases:** lease_ref 'B-751-<Unit>', org_id = organization_id = company, unit_id, end_date = Expiry, prior_rent_amount = Prior rent, rent_amount = current rent only when Occupied, renewal_offer_amount = Proposed renewal; renewal_status Renewed → 'renewed', Pending → 'renewal offered', Non-renewed → 'not renewed'; move_in_date, move_out_date; tenant_id and status NULL. |
| 03 | Maple: one `tenant_ledger` row per charge column with amount > 0 | unit_id + lease_id of that unit; tenant_id NULL. Columns map: Base rent → 'base rent', CAM → 'CAM', Tax → 'real estate tax', Insurance → 'insurance', Percentage rent → 'percentage rent', Other → 'other' (constraint widened). status 'unpaid'; period_month, due_date, amount_paid NULL; charge_ref 'B-75x-AR-<unit>-<type>'. |
| 03 | Cedar: 2 `tenants` + 2 `units` + charge rows | tenant_code T-101 and T-102, org_id set, tenant_type = Space type. Units: unit_code = tenant code, unit_type lower(Space type), area_sqft, status 'occupied'. Ledger rows as above, with tenant_id set. |
| 04 | 11 → `gl_accounts` (when absent); 44 → `budget_actuals` | **gl_accounts:** if `account_name` already matches exactly, reuse that code; else account_code = GL line text. category Revenue → 'income', Expense → 'operating expense'; counts_toward_noi true; account_group NULL. **budget_actuals:** fiscal_year 2026; period_month Q1 01-01, Q2 04-01, Q3 07-01, Oct-Nov 10-01; NEW period_months 3/3/3/2; variance_amount = actual − budget; variance_is_favorable = (actual > budget) for income, (actual < budget) for expense; variance_note = the CSV text on all four rows. |
| 01 | 5 → `vendors`; 5 → `invoice_payments` | **vendors:** id uuid5, vendor_name, status 'active'; all else NULL. **invoice_payments:** invoice_ref = Invoice ID, building B-751, vendor_id, vendor_name, amount = Balance, payment_status 'unpaid', gl_account_name; invoice_verification_id, invoice_date, due_date, processing_stage NULL. |
| 05 | 5 → `energy_meters`; 5 → `meter_readings`; 2 → `energy_tariff_history`; 5 → `usage_expectations` (NEW) | **Meters:** 4 sub-meters (description = end use, is_sub_meter true) + 1 'Whole building' (is_sub_meter false); meter_type 'electricity', active true, building_id, building_code; tariff_gbp_per_kwh = latest USD/kWh. **Readings:** reading_at = period start 00:00Z, period_minutes = days in month × 1440, consumption_kwh, source 'synthetic-pm-20261209'. **Tariffs:** on the whole-building meter, 2025-11-01 at 0.15 and 2026-11-01 at 0.165, change_vs_prior_pct 10.0. **Expected:** expected_kwh per meter and period. |
| 06 | 3 → `capex_projects` | project_code 'B-751-CX-1..3', project_name, budget_amount = Approved, forecast_at_completion = Forecast, forecast_variance = forecast − approved, planned_completion = Target, forecast_completion; schedule_status Behind → 'behind', On track → 'on track'; status 'planned' for Proposed, else NULL; NEW expected_annual_noi_benefit. |
| 08 | 3 → `insurance_policies`; 2 → `insurance_claims`; 3 → `loan_insurance_requirements` | **Policies:** policy_number 'B-752-P1..3', coverage_type lower(Coverage), expiration_date, status Active Yes → 'active', No → 'expired'. **Claims:** claim_number 'B-752-C1..2', topic = Coverage or claim, description = topic, amount_requested, amount_received; status 'partially paid' when received < requested; policy_id NULL. **Requirements:** loan L-001, policy_id, coverage_type; compliance_status 'met' if active else 'not active'; status_as_of 2026-12-09. |
| 09 | 2 → `property_tax_assessments` | tax_year 2027, appeal_deadline = Internal deadline, deadline_basis 'Internal appeal deadline', NEW notice_date, appeal_status 'deadline upcoming'. |
| 10 | 2 → `loans` | loan_number = Loan, interest_rate_pct = rate × 100, monthly_payment, annual_debt_service = 12 × monthly, current_balance, balance_as_of 2026-12-09, next_payment_due. |
| 11 | 5 → `assets`; 5 → `asset_warranties`; 3 → `compliance_certificates` | **Assets:** asset_code 'B-753-E1..E5', asset_name = Equipment, criticality lower(Criticality), installation_date = Install year-01-01 (raw_metadata.install_year keeps the year), design_life_years, replacement_value + replacement_currency 'USD', warranty_expiry, status 'Active', building_id/code, site_name 'Harbor Hospital'. raw_metadata: source_id, permit_number, permit_status, deficiency, deficiency_status, inspection_expiry, efficiency kWh. **Warranties:** expiry_date. **Certificates** (only where Inspection required = Yes and a code fits): E1 'US_GENERATOR_NFPA110', E3 'US_SPRINKLER_NFPA25', E4 'US_ELEVATOR_A17' (E2 chiller has no US code, so no certificate). cert_scope 'Asset', asset_id/code, expiry_date = next_due_date = Inspection expiry, country_code 'US', defects_found = Deficiency unless 'None', remedial_status Pending → 'Open', Resolved → 'Closed'. The efficiency pair goes to `usage_expectations` (asset_id set). |
| 12 | V1+V2 → 1 `property_valuations`; D1, D2 → 2 `acquisition_assessments`; L1, L2 → 2 `ownership_transfers` | **Valuation:** noi_used 350000, cap_rate_pct 6.0, NEW notes = both Notes; market_value and valuation_date NULL. **Assessments:** assessment_type = Metric; finding = Value; D2 also remaining_useful_life_years 6, subject 'Roof'; D1 subject 'Environmental'. **Transfers:** seq 1: 2021-06-30 → 'Maple Holdings LLC', type 'acquisition'. seq 2: 2024-09-30 'Maple Holdings LLC' → 'Maple Residential SPV LLC', 'internal transfer', is_current_owner true. |
| 13 | 6 → `work_orders` (B-753) | id uuid5, wo_code 'WO-B-753-W1..6', title = category, maintenance_type = category, status Closed → 'Completed', Open → 'Open'; reported_at = Opened, completed_at = Closed; building_id/code; asset_id NULL; raw_metadata.hours_to_close. |
| 15 | 5 → `ppm_visits` | asset_id/code by E-id, task, scheduled_date = Due, completed_date; status Complete → 'Completed', else 'Scheduled'; tolerance_days = the value the migration writes when the source gives none (find it in `svc-operations-intelligence/src/engines/contract_performance/post_migration.py`; if none is written, use 14, the commonest value in the table); source 'synthetic-pm-20261209', raw_metadata `{"csv_status": <Status>}`, building_code. |
| 14 | 4 → `employees`; shifts for 7–11 Dec / Tue–Sat; 3 → `timesheets`; 4 → `staff_overtime_snapshots` (NEW) | **Employees:** employee_code 'B-751-S1..4', job_title = Role; staff_category Engineer/Technician → 'Engineering', Manager → 'Management'; employment_status Active → 'active', Separated → 'terminated'. **Shifts:** one per scheduled day of the week of 2026-12-07, start_time/end_time from the schedule, scheduled_hours = end − start. **Timesheets:** week_start 2026-12-07, week_ending 2026-12-13, overtime_hours = OT week. **Overtime snapshot:** ot_week, ot_dec_mtd, ot_q4_to_date, ot_ytd. |
| 16 | 11 → `staff_monthly_summaries` (NEW, B-751) | one row per month; all columns as given. |
| 17 | 2 → `agency_inspections`; 5 → `inspection_deficiencies`; 3 → `tenant_recertifications` (B-754) | **Inspections:** next_inspection_due = Due, result = Status, NEW inspection_category. **Deficiencies:** category, description = category, NEW unit_code, correction_due = Due, status Complete → 'completed', Pending → 'outstanding', completed_date. **Recertifications:** NEW unit_code, due_date, status lower, completed_date. |
| 18 | 1 → `subsidy_receivables` (B-754) | period_month 2026-11-01, amount_billed, amount_received, balance = billed − received; NEW potential_rental_income, earned_rental_income. |

---

### Task 1: CSV → SQL generator

**Files:**
- Create: `~/Desktop/hoist/synthetic-pm-data/gen_data.py`
- Create: `~/Desktop/hoist/synthetic-pm-data/test_gen_data.py`
- Output: `~/Desktop/hoist/synthetic-pm-data/02_data.sql`

**Interfaces:**
- Produces: `02_data.sql`. Every INSERT resolves buildings by code with
  `(SELECT building_id FROM plenum_cafm.buildings WHERE organization_id = '<org>' AND building_code = 'B-75x')`.
  Every row of the 4 Dec and new tables carries `data_batch`. Core rows use uuid5 ids. It also writes
  `core_ids.json`: `{table: [ids]}`, which Task 2's undo uses.
- Functions:
  - `load_csv(name: str) -> list[dict[str, str]]`
  - `sql_literal(v) -> str`: NULL for '' and None; quotes doubled.
  - `render() -> str`

- [ ] **Step 1: Write the failing tests** in `test_gen_data.py` (pytest, run with `python3 -I -m pytest`):
  - `test_every_csv_row_becomes_rows`: rendered INSERT tuple counts per table equal the mapping table above.
    Examples: units 11 (9 Maple + 2 Cedar), leases 9, budget_actuals 44, invoice_payments 5, ppm_visits 5,
    work_orders 6, compliance_certificates 3.
  - `test_money_sums`:
    - AP amounts sum to 32000.
    - budget_actuals actual for 'Base rent' sums to 880000; 'Payroll' budget sums to 220000.
    - tenant_ledger has 15 rows and its amounts sum to 35400. That is Cedar 23200 + 8900 (T-101
      18000+3200+1400+600; T-102 6000+1200+500+300+900) plus Maple 550 + 1100 + 1650 (base + other per unit).
  - `test_no_placeholder_text`: the rendered SQL contains none of 'Not given', 'TBD', 'N/A', 'Unknown'.
  - `test_core_ids_are_stable`: two renders produce identical `core_ids.json`.
  - `test_status_maps`: 'Pending' → 'renewal offered'; 'Separated' → 'terminated'; 'Complete' → 'Completed'.
- [ ] **Step 2:** Run `python3 -I -m pytest -q test_gen_data.py`. Expected: FAIL (module missing).
- [ ] **Step 3:** Implement `gen_data.py` from the mapping table, using `csv.DictReader` on the source folder (path as
  argv[1]). Write `02_data.sql` and `core_ids.json` next to the script.
- [ ] **Step 4:** Run the tests. Expected: all pass.
- [ ] **Step 5:** Leave uncommitted (outside the repo).

### Task 2: Schema changes, checks and undo

**Files** (all in `~/Desktop/hoist/synthetic-pm-data/`):
- Create: `01_schema.sql`, `03_checks.sql`, `99_undo.sql`

**Interfaces:**
- Consumes: `core_ids.json` (Task 1).
- Produces: `03_checks.sql`, which raises `EXCEPTION 'check failed: <name>'` on the first failure, so a failure aborts the
  runner's transaction.

- [ ] **Step 1: Write `03_checks.sql` first** as a `DO $$ … $$` block with one `IF … THEN RAISE` per check:
  - per-table counts per building, equal to the mapping table;
  - every new row's building_id is one of B-751..B-754;
  - 0 rows with `data_batch = 'synthetic-pm-20261209'` on any other building;
  - every units.floorplan_id resolves;
  - every tenant_ledger row's unit is on the same building;
  - ppm_visits and certificates point at B-753 assets;
  - tariff rows point at the B-751 whole-building meter;
  - AP sum 32000, ledger sum 35400 over 15 rows, Base rent actual 880000;
  - B-741's row counts in assets, work_orders, units, leases, employees and loans equal their values before the load
    (inline them from a read-only count taken now: assets 55, work_orders 378; read the rest).
- [ ] **Step 2: Write `01_schema.sql`:**
  - **New tables:** `building_kpi_snapshots`, `floorplans`, `usage_expectations` (meter_id or asset_id, period_month,
    expected_kwh, actual_kwh), `staff_overtime_snapshots`, `staff_monthly_summaries`.
  - **New nullable columns:** `units.floorplan_id` (FK → floorplans), `budget_actuals.period_months`,
    `capex_projects.expected_annual_noi_benefit`, `property_tax_assessments.notice_date`, `property_valuations.notes`,
    `agency_inspections.inspection_category`, `inspection_deficiencies.unit_code`, `tenant_recertifications.unit_code`,
    `subsidy_receivables.potential_rental_income` and `.earned_rental_income`.
  - **DROP NOT NULL** on exactly the columns the mapping leaves NULL in the 4 Dec tables. Read the required columns
    from `cols.txt` (the `!` marks), e.g. loans.lender, employees.full_name, insurance_policies.insurer.
  - **Constraints:** replace `tenant_ledger_charge_type_check` with the same list plus 'other'. Drop `employees_check`
    (terminated ⇔ termination_date).
- [ ] **Step 3: Write `99_undo.sql`:**
  - delete by `data_batch` from every 4 Dec and new table;
  - delete core rows by the ids in `core_ids.json`, inlined;
  - delete the four buildings and the location rows `create_building` made for them (by building_code within the
    company);
  - drop the new tables.

  It does NOT restore the NOT NULLs: other loads may now rely on them being relaxed. Say so in a comment.
- [ ] **Step 4:** Leave uncommitted.

### Task 3: Runner and dry run on hoistra_test

**Files:**
- Create: `~/Desktop/hoist/synthetic-pm-data/run_load.py`

**Interfaces:**
- Consumes: `01_schema.sql`, `02_data.sql`, `03_checks.sql`, `99_undo.sql`; `engines.energy.building_create.create_building(session, payload)`,
  imported from `svc-operations-intelligence/src` on the host (the ops-intel suite already runs on the host).
- Produces: `python3 run_load.py [--apply] [--undo]`. Exit 0 means checks passed. It prints the building ids and
  per-table counts.

- [ ] **Step 1:** Implement `run_load.py`:
  1. `engine = create_async_engine(DSN)` from the repo `.env` `PLENUM_DB_DSN`. Never print it.
  2. `async with engine.connect() as conn: trans = await conn.begin()`, then
     `session = AsyncSession(bind=conn, join_transaction_mode="create_savepoint")`. This makes `create_building`'s own
     `commit()` land in a savepoint.
  3. Set the lock and statement timeouts.
  4. Call `create_building` four times with the Global Constraints payloads, `building_code` passed, `source` 'synthetic-pm-20261209'.
     Stop on any non-ok result: a 409 means the code is taken.
  5. Run the SQL files through the raw asyncpg connection (`(await conn.get_raw_connection()).driver_connection.execute(sql)`).
  6. Run `03_checks.sql`.
  7. With `--undo`: also run `99_undo.sql`, then assert 0 rows remain.
  8. `await trans.commit()` only with `--apply`; otherwise `await trans.rollback()`.
- [ ] **Step 2:** Run `python3 run_load.py --undo` (dry run with undo). Expected: the checks pass, the undo leaves 0
  rows, and it rolls back.
- [ ] **Step 3:** Run `python3 run_load.py` (plain dry run). Expected: the checks pass, the per-table counts are
  printed, and it rolls back.
- [ ] **Step 4:** Run read-only:
  `SELECT count(*) FROM plenum_cafm.buildings WHERE building_code IN ('B-751','B-752','B-753','B-754')`.
  Expected: `0` (proof that the dry run left nothing).
- [ ] **Step 5: STOP.** Show Hussain the counts. The next step writes to the shared database; ask: "Apply the load to hoistra_test?"

### Task 4: Apply, scoped views and read-only verification (only on Hussain's "apply")

- [ ] **Step 1:** Run `python3 run_load.py --apply`. Expected: the same counts as the dry run, then COMMIT.
- [ ] **Step 2:** Run the platform's `svc-operations-intelligence/migrations/udr_scoped_views.sql`. The new tables get
  views, and the altered tables' views pick up the new columns. Wrap the dry run first: `BEGIN; \i …; ROLLBACK;` must
  report 0 existing views dropped.
- [ ] **Step 3:** Run `03_checks.sql` read-only again (the `DO` block needs no writes). Expected: it passes.
- [ ] **Step 4:** Save a memory note (load applied, the undo command).

### Task 5: ops-intel route `GET /api/energy/buildings/{building_id}/property`

**Files:**
- Create: `svc-operations-intelligence/src/engines/energy/building_property.py`
- Modify: `svc-operations-intelligence/src/api/routes/energy.py`: a route right after `building_graph` (~line 838)
- Modify: `svc-operations-intelligence/src/engines/auth/page_map.py:74`: add `"GET /buildings/{building_id}/property"`
  to the Buildings page list
- Test: `svc-operations-intelligence/tests/unit/test_building_property.py`; extend the parametrize lists in
  `tests/unit/test_domain_routes_scoped.py`

**Interfaces:**
- Produces:
  - `SECTIONS: dict[str, list[TableSpec]]` with sections `leasing`, `finance`, `projects`, `staff`, `affordable`,
    `snapshot`.
  - `TableSpec(key: str, table: str, label: str, columns: list[str], order_by: str)`.
  - `async def building_property(session, building_id: str, organization_id: str) -> dict`, returning
    `{"ok": True, "sections": {section: [{"key", "label", "columns", "rows", "count", "truncated", "unavailable"?}]}}`.
  - The route returns that dict. Section contents:

    | Section | Tables |
    |---|---|
    | leasing | units, leases, floorplans, tenant_ledger (AR) |
    | finance | budget_actuals, invoice_payments, loans, insurance_policies, insurance_claims, loan_insurance_requirements, property_tax_assessments, property_valuations, acquisition_assessments, ownership_transfers, energy_tariff_history |
    | projects | capex_projects |
    | staff | employees, staff_shifts, timesheets, staff_overtime_snapshots, staff_monthly_summaries |
    | affordable | agency_inspections, inspection_deficiencies, tenant_recertifications, subsidy_receivables |
    | snapshot | building_kpi_snapshots |

- [ ] **Step 1: Write the failing tests:**
  - In `test_domain_routes_scoped.py`, add `f"/api/energy/buildings/{MINE}/property"` to the needs-a-token and
    the `THEIRS` refusal lists. The Exploding session proves the refusal comes before any SQL.
  - `test_every_statement_is_built_from_the_allow_list`: a fake session records SQL. Every table and column in it
    appears in SECTIONS, and the params carry `b` and `org`.
  - `test_rows_are_narrowed_to_the_building_and_company`: every recorded statement has
    `WHERE building_id = :b AND organization_id = :org`. Exception: `leases`, which filters on
    `COALESCE(organization_id, org_id) = :org`.
  - `test_a_table_this_database_lacks_is_unavailable_not_empty`: the information_schema fake lacks `floorplans`, so
    that entry has `unavailable: "table not in this database"` and no `rows` key.
  - `test_more_than_500_rows_is_marked_truncated`.
- [ ] **Step 2:** From `svc-operations-intelligence`, run
  `python3 -m pytest -q -p no:warnings tests/unit/test_building_property.py tests/unit/test_domain_routes_scoped.py`.
  Expected: FAIL.
- [ ] **Step 3:** Implement:
  - Columns are checked against one `information_schema.columns` read per call; identifiers pass `_SAFE_IDENT`.
  - `LIMIT 501` per table, so truncation can be detected.
  - The route resolves the building with `_building_or_404` and passes `s.organization_id` (a superadmin's view-org via
    `access.organization_for`).
- [ ] **Step 4:** Run the same command, then the whole suite: `python3 -m pytest -q -p no:warnings`.
  Expected: new tests pass; the suite count is the old baseline + the new tests, with 0 new failures. Record the
  baseline before Step 1.
- [ ] **Step 5:** Leave uncommitted; list the files.

### Task 6: Buildings page property tabs

**Files:**
- Create: `apps/frontend/src/logic/buildingProperty.js` (methods + the pure `shapePropertyTabs`)
- Create: `apps/frontend/src/components/shell/BuildingPropertyTabs.jsx`
- Modify:
  - `apps/frontend/src/api/energy.js`: `buildingProperty: (id) => apiFetch(B, '/api/energy/buildings/' + enc(id) + '/property', { timeoutMs: 20000 })`
  - `apps/frontend/src/logic/buildingsGraph.js:110` (`bgToggle` also calls `this.bpLoad(id)` when opening)
  - `apps/frontend/src/logic/renderVals.js:2157` (spread `...this.bpVals()`)
  - `apps/frontend/src/logic/HoistraLogic.js:426` (add `buildingPropertyMethods`)
  - `apps/frontend/src/screens/Buildings.jsx`: render `<BuildingPropertyTabs p={vals.bpFor(b)} />` inside the
    open-building panel, before its closing `</div>` (~line 338)
- Test: `apps/frontend/test/buildingProperty.test.mjs`

**Interfaces:**
- Consumes: Task 5's payload.
- Produces:
  - `shapePropertyTabs(payload | {error} | {loading}) -> { tabs: [{key, label, count, tables: [{label, columns: [{key, label, align}], rows: [[cell]], note}]}], error, loading }`.
    Tab order and labels: Leasing, Finance, Projects, Staff, Affordable.
  - State: `bpTree[buildingId]`.
  - Leasing also carries `stack: [{floor, units: [{code, status, rents: 'prior / current / proposed', renewal}]}]`,
    floors descending.

- [ ] **Step 1: Write the failing tests** in `buildingProperty.test.mjs`:
  - `the five tabs come in order with their counts`.
  - `an empty table says "No <label lowercased> on record."`.
  - `an unavailable table says it is not in this database`.
  - `a failed read gives the plain error and no rows`. Use `plainErrors.js` wording.
  - `money shows as $12,500 and dates as 31 Dec 2026`.
  - `the stacking plan puts floor 3 first`. Unit 301 reads `1500 / 1550 / 1625`, and a vacant unit with no proposed
    rent reads `1900 / 2025 / —`.
  - `no sample data`: shaping `{}` gives zero rows.
- [ ] **Step 2:** Run `cd apps/frontend && node --test test/buildingProperty.test.mjs`. Expected: FAIL.
- [ ] **Step 3:** Implement:
  - `bpLoad` mirrors `bgLoad`: cache per id, `{loading}`, then the payload or `{error, status}`.
  - The component draws a tab strip and plain tables with the panel's existing inline styles (`var(--color-divider)`,
    11px tabular-nums, `ui-monospace` for codes). Use `<button>` for tabs ([[real-buttons-26-nov]] rule).
- [ ] **Step 4:** Run `npm test`, then `npm run build`. Expected: all pass (baseline + new), and the build is clean.
- [ ] **Step 5:** Leave uncommitted; list the files.

### Task 7: Chat reads the property records

**Files** (under `apps/backend/cafm-connector-service-final/svc-deepagents/`):
- Modify: `src/agents/ontology_qa.py`, `src/agents/ontology_tables.json`, `src/agents/phase2_intents.py`,
  `src/agents/agent_router.py`, `skills/udr/SKILL.md`. Each gets the WHOLE stash diff: `git diff stash@{0}^1 stash@{0} -- <file>`.
- Modify: `src/agents/orchestrator.py`, but ONLY the import hunk at old line 165 and the hunk at old line 5646 (the
  `names_property_records` preflight stand-down). Leave out every other hunk: they are memory/cognee.
- Add tests from the stash (`git show stash@{0}^3:<path>`, the untracked tree):
  - `tests/test_property_management_records_reach_the_engine.py`
  - `tests/test_property_questions_are_not_read_as_certificates.py`
  - `tests/test_the_records_engine_adds_up_amounts.py`
- Leave out: llm_factory, cognee, memorilla, memory_quality, chat_memories, config, final_answer, meta_tools, trace,
  documents.

**Interfaces:**
- Produces: the ontology knows the five new tables. `BUILDER_VERSION` is bumped to `"11-svc1"`.

- [ ] **Step 1:** Apply the hunks with `git diff … | git apply --include=<file>`. Check `git apply --check` first.
  Production changed `orchestrator.py` by one line since e571d4c, so the two orchestrator hunks may need `-3`.
- [ ] **Step 2: Write the failing test** `tests/test_synthetic_property_tables_reach_the_engine.py`:
  - each of `building_kpi_snapshots`, `floorplans`, `usage_expectations`, `staff_overtime_snapshots` and
    `staff_monthly_summaries` has a description in `ontology_tables.json`;
  - each falls in an AREA;
  - "how many hours of overtime did Maple staff work in November" → concept for `staff_monthly_summaries`
    (via `_concept_words`).
- [ ] **Step 3:** Start Docker Desktop. Run the suite as in the 4 Dec recipe:
  `docker run --rm --network none -v <repo>:/repo:ro -w /repo/apps/backend/cafm-connector-service-final/svc-deepagents -e PYTHONDONTWRITEBYTECODE=1 -e DB_URL=postgresql+asyncpg://t:t@127.0.0.1:1/t -e db_url=… -e DATABASE_URL=… -e database_url=… --entrypoint python hoistra_plenum-svc-deepagents -m pytest -q -p no:cacheprovider tests`.
  Expected: the new test FAILS; the others are the baseline.
- [ ] **Step 4:** Add descriptions and AREA entries for the new tables, plus new-column notes for the altered tables.
  Rerun. Expected: all pass. That includes the 92 routing cases, which pin Review Focus 5.
- [ ] **Step 5:** Leave uncommitted; list the files.

### Task 8: Run it and see it

- [ ] **Step 1:** Rebuild the local stack from `hussain-prod`: ops-intel, frontend-app, svc-deepagents, svc-udr.
  - Use the compose files in [[consultant-branch-23-nov]]: single-url.local + azure-safe + tracelab +
    `consultant-local.override.yml`, then `cognee-memory.override.yml` last.
  - The running images are consultant code. Tell Hussain the local stack moves to production code + this work before
    rebuilding.
  - Restart the gateway after the frontend rebuild (it keeps the old IP and answers 502).
- [ ] **Step 2:** Catalogue: in svc-udr, run a copy of `~/Desktop/hoist/us-pm-data/rebuild_catalogue.py` with
  `TABLES` = the 5 new tables + the 4 Dec tables altered in Task 2. A DB write (the catalogue rows), so only on
  Hussain's word.
- [ ] **Step 3:** Run
  `python3 db/tools/check_data_visibility.py ad88d1ed-4376-447c-8196-e4e5b81d5af6 --home-org 00000000-0000-0000-0000-000000000001 --role superadmin`.
  Expected: 0 FAIL.
- [ ] **Step 4:** Use playwright-core + the installed Chrome ([[hoistra-ui-verification]]) to screenshot:

  | Page | Expect |
  |---|---|
  | Buildings list | B-751..B-754 |
  | B-751 open, each of the five tabs | the CSV values |
  | Vendors | ElevatorCo…LandscapeCo |
  | Assets, B-753 scope | E1–E5 |
  | Maintenance, B-753 | W1–W6 and the PPM due dates |
  | Energy, B-751 | 5 meters |
  | Compliance, B-753 | 3 asset certificates; NFPA 110 expired 2026-11-30 |

  Any page that does not show its rows: find out why before reporting.
- [ ] **Step 5:** Ask these in chat on :3001, and check each answer against the CSV:
  - "What is Maple Residential's AP balance?" → $32,000
  - "Which Maple leases are pending renewal?" → 102, 201, 301, 303
  - "What is the YTD base rent variance at Maple?" → −$20,000, vacancy
  - "Which Cedar insurance policy required by the loan is not active?" → Flood
  - "How many overtime hours in November?" → 42
  - "What is Willow's subsidy shortfall?" → $7,000
- [ ] **Step 6:** Report to Hussain: what shows where, the chat results, and the uncommitted files. Push and deploy
  stay his call.
