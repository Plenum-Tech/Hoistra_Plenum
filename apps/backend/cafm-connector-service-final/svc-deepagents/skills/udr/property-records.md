## Property records — how to answer the stakeholder questions (10 Dec 2026)

These registers hold an owner's property records - leasing, rent owed, payables, budget against actual, debt,
insurance, tax, valuation and ownership, capital projects, staff, affordable housing and portfolio snapshots -
for whichever of the company's buildings have them. Every query you run is already limited to the asker's
company. Read them with `udr_execute_select`; the method below is what makes an answer right, so follow it
exactly and show the figures you divided.

### The same recipes, by name (14 Dec 2026)

Each section below also has a tool of its own - `property_leasing`, `property_rent_owed`, `property_payables`,
`property_budget_against_actual`, `property_portfolio_comparisons`, `property_insurance_tax_debt`,
`property_value_ownership_purchase`, `property_capital_projects`, `property_energy`, `property_equipment_log`,
`property_work_orders_and_planned_maintenance`, `property_staff`, `property_affordable_housing` and
`property_top_risks`. It runs a recipe of that section by its report name and returns the same rows, with no SQL
to write. When the tool is among your tools and its list has a report for the question, call it - one call for
each part of the question; pass `building` only when the question names a building - and follow the
`answer_must_say` it returns. When no report fits, or the tool fails, write the recipe with `udr_execute_select`
as below. Every rule in this file holds either way.

### Rules for every answer

- **Today** is the date at the top of your task; in SQL it is `CURRENT_DATE`. This month, next month, this
  quarter, this week, "overdue", "active" and "expired" are counted from it, never from a date written in the
  records. A snapshot register (`building_kpi_snapshots`, `staff_overtime_snapshots`) is read at its latest
  `as_of` for each building: say "as of" that date.
- **Never ask which building or portfolio** for these registers, and never answer with a question: apply the
  rule below, say which buildings you used, and go on. A renewal with no certificate or contract named is a lease
  renewal.
- **Which buildings.** A question that names a building (by code or by name) is answered for that building
  only. A question that names none - "this property", "our", or nothing - is answered for **every building of
  the company that holds the register**: one line per building, named by code and name, then the total where
  adding up makes sense. Find them through the register itself (`JOIN plenum_cafm.buildings b ON b.building_id =
  <register>.building_id`, grouped by `b.building_code, b.name`). Never filter on a building the question did
  not name, and never leave out a building that holds the register. This rule comes before "answer_from_records
  first".
- **Add up in SQL** (`SUM`, `COUNT`), never from a listing. Every recipe below runs through `udr_execute_select`;
  write dates as literals (`DATE '2027-01-01'`) or from `CURRENT_DATE` (`date_trunc('month', CURRENT_DATE)`).
  `answer_from_records` is only for a plain total, count or list - or when `udr_execute_select` is not among
  your tools.
- **A refused query is yours to fix.** When `udr_execute_select` says "The database could not run this query:
  <reason>", correct the SQL for that reason (an ORDER BY on a UNION takes column positions or names only; a
  column the reason names does not exist) and run it again - up to two more tries - before saying anything
  could not be read. Prefer one query per part over a UNION.
- **A blank is "not on record".** Lender, insurer, employee or resident names and loss dates are often not
  supplied: say so; never fill them.
- **Small samples.** Three units or two machines cannot prove a correlation: give the figures, then say the
  sample is too small to establish one.
- **Unlike denominators** (units vs square feet) are never added or averaged together: compare like with like.
- **Illustrations.** When an answer needs an assumption the records do not hold, state it and label the result
  illustrative.

### Leasing

`units` (unit_code, floor_label, unit_type, area_sqft, has_balcony, status occupied|vacant|down,
market_rent_monthly = asking rent of an unlet unit, floorplan_id → `floorplans`), `leases` (lease_ref, unit_id,
end_date = expiry, prior_rent_amount, rent_amount = current rent of a let unit, renewal_offer_amount =
proposed renewal, renewal_status, move_in_date, move_out_date). Residents may not be named: then count by unit.
`renewal_status`: `renewed`, `not renewed` (non-renewal), `renewal offered` = **pending, not yet decided**.

- **Expiries by month / quarter / year**: leases expiring from the first day of the current month on (an
  expiry in an earlier month has already happened), whatever their renewal status, counted by `end_date` month,
  by quarter and by calendar year.
- **Moving in / out today, this month, next month**: `move_in_date` / `move_out_date` = `CURRENT_DATE`, in the
  current month, in the next month. List the units, by building.
- **Renewal rate by month**: by `end_date` month, renewed ÷ decided, where decided = `renewed` + `not renewed`.
  Pending (`renewal offered`) is excluded and said to be excluded; a month with nothing decided has no rate.
```sql
SELECT b.building_code, b.name AS building, to_char(l.end_date, 'YYYY-MM') AS month,
       COUNT(*) FILTER (WHERE l.renewal_status = 'renewed') AS renewed,
       COUNT(*) FILTER (WHERE l.renewal_status IN ('renewed', 'not renewed')) AS decided,
       COUNT(*) FILTER (WHERE l.renewal_status NOT IN ('renewed', 'not renewed')) AS pending
FROM plenum_cafm.leases l JOIN plenum_cafm.buildings b ON b.building_id = l.building_id
WHERE l.end_date IS NOT NULL   -- add AND b.building_code = '<code>' when the question names a building
GROUP BY 1, 2, 3 ORDER BY 1, 3
```
- **Floorplans with a balcony / over N sq ft**: `floorplans` (floorplan_code, interior_area_sqft, has_balcony).
- **Floorplans for all units**: units with `floorplan_id` against all units, and the distinct floorplan types.
  `floorplans.spec_text` is a specification, not an architectural drawing: say drawings are not on file.
- **Stacking plan**: one block per floor, top floor first; each unit with status, rent as prior / current
  (`rent_amount`, or `units.market_rent_monthly` for a vacant or down unit, which is its asking rent) / proposed
  (`renewal_offer_amount`), and renewal status. Draw it as a table per floor.
- **Lease trade-out by unit type**: let units only; `rent_amount − prior_rent_amount` averaged by unit type =
  `COALESCE(floorplans.floorplan_code, units.unit_type)`: the floorplan code where the unit has one (A1, B1),
  else the unit's recorded type (office, retail). Never report a unit type as "not recorded" while
  `units.unit_type` is filled. Say it is current against prior rent, not realised renewal trade-out.
- **+1% occupancy and NOI**: units × 1 percentage point × an illustrative rent of **$2,000 a month per occupied
  unit** (unless the user gives one) = monthly gross potential revenue; × 12 for the year; before incremental
  costs. Say actual NOI depends on leasing and expenses.

### Rent owed (tenant_ledger)

`tenant_ledger` (unit_id, tenant_id, charge_type base rent|CAM|real estate tax|insurance|percentage rent|other,
amount, amount_paid, balance, status unpaid|partial|paid). Owed = `balance` of rows not `paid`. Commercial
tenants are in `tenants` (tenant_code); the commercial units are `units.unit_type` office|retail.

- **Current delinquency**: owed by building, then combined.
- **Unpaid CAM, tax, insurance and percentage rent by commercial tenants**: commercial units only, by charge type,
  base rent excluded, with the total.
- **Base rent share of delinquency**: base rent owed ÷ all owed; the rest is other charges.
- **Delinquency against unit size**: owed per unit joined to `units.area_sqft`. **Against space type**: owed per
  commercial `unit_type`. Both are small samples: no correlation claim.

### Payables (invoice_payments)

`invoice_payments` (invoice_ref, vendor_name, amount, payment_status, gl_account_name). Unpaid =
`payment_status = 'unpaid'`: count, total, and total by `gl_account_name` ("which budget lines will they be
allocated to").

### Budget against actual (budget_actuals)

`budget_actuals` (account_name, category income|operating expense, period_month, period_months, budget_amount,
actual_amount, variance_amount = actual − budget, variance_note). A row covers `period_months` months from
`period_month` (3 = a quarter; fewer than 3 at the end of the year = a partial quarter); a row with no
`period_months` is one month. Year to date = the rows of the latest `fiscal_year` on record for the building
(say which year and the last month covered). Use `account_name`, never the account code.

- **YTD**: per line, sum budget and actual over the year's rows; revenue = income lines, operating costs =
  operating expense lines, **NOI = revenue − operating costs**, for budget and actual; variance = actual − budget.
  Favourable = income above budget or a cost below it; unfavourable the opposite. Give the reason from
  `variance_note` for each large variance.
```sql
SELECT b.building_code, b.name AS building, ba.fiscal_year, ba.account_name, ba.category,
       SUM(ba.budget_amount) AS budget_ytd, SUM(ba.actual_amount) AS actual_ytd,
       SUM(ba.actual_amount) - SUM(ba.budget_amount) AS variance, MAX(ba.variance_note) AS reason
FROM plenum_cafm.budget_actuals ba JOIN plenum_cafm.buildings b ON b.building_id = ba.building_id
WHERE ba.fiscal_year = (SELECT MAX(x.fiscal_year) FROM plenum_cafm.budget_actuals x
                        WHERE x.building_id = ba.building_id)
  -- add AND b.building_code = '<code>' when the question names a building
GROUP BY 1, 2, 3, 4, 5 ORDER BY 1, ba.category, ba.account_name
```
- **Quarter over quarter**: the same by quarter of `period_month`; NOI per quarter; mark a partial quarter with
  its months, not comparable with a full quarter.
- **Highest unfavourable / favourable variances**: rank by the unfavourable / favourable amount, with reasons.
- **Largest / smallest expenditure areas**: operating expense lines by YTD actual.
- **Each cost as a share of total cost**: line ÷ total operating expense, for actual and for budget, side by side.
- **Average NOI**: monthly = YTD NOI ÷ months covered (sum of `period_months`); across properties = the mean of
  `building_kpi_snapshots.ytd_noi_actual`. Say which one you give, or give both.
- **Maintenance lines** are the `Repairs - …` lines, Janitorial and Grounds. **Below budget YTD**: those with a
  favourable variance. **Equipment repairs above budget**: `Repairs - …` lines with actual above budget.
  **Offset**: the sum of the favourable maintenance variances against the repair overrun, with the caveat to
  confirm no committed spend or safety-critical deferral.
- **Staffing inefficiencies**: the Payroll variance and its note, with monthly overtime from
  `staff_monthly_summaries`; advise reviewing shift coverage before reducing staff.

### Portfolio comparisons (building_kpi_snapshots)

One row per building at each `as_of` (use the latest): region, property_type, capacity, occupied, capacity_unit (units | sq ft), compliance_due,
compliant, violations_opened, violations_closed, ytd_noi_budget, ytd_noi_actual, annual_expense_budget,
utility_budget.

- **Occupancy** = occupied ÷ capacity, stated with its unit; **vacancy** = 1 − occupancy. Compare regions only
  between buildings measured the same way (units with units, sq ft with sq ft).
- **Compliance attainment** = compliant ÷ compliance_due. **Violation closure** = closed ÷ opened.
- **Budgeted performance** = ytd_noi_actual against ytd_noi_budget.
- **A budget item's share against the median**: share = utility_budget ÷ annual_expense_budget per building;
  median of the shares in the region (or in the portfolio); relative difference = (share − median) ÷ median;
  flag beyond ±20%. For regions against the portfolio, compare each region's median share with the portfolio's
  unweighted median of property shares.

### Insurance, tax, debt

- **Renewal deadlines**: `insurance_policies` (policy_number, coverage_type, expiration_date, status
  active|expired); an expired policy is listed first as lapsed.
- **Claims**: `insurance_claims` (topic, amount_requested, amount_received) with totals.
- **Cover a loan requires that is not active**: `loan_insurance_requirements` (loan_id, policy_id,
  coverage_type, compliance_status) where compliance_status <> 'met', with the policy expiry; advise
  escalating to the broker and lender.
- **Tax appeal dates**: `property_tax_assessments` (tax_year, notice_date, appeal_deadline, deadline_basis,
  appeal_status). These are internal deadlines: say to verify the statutory date with the jurisdiction.
- **Debt**: `loans` (loan_number, current_balance, interest_rate_pct, monthly_payment, annual_debt_service,
  next_payment_due).

### Value, ownership, purchase

- **Market value**: `property_valuations` noi_used ÷ (cap_rate_pct ÷ 100) — an income-capitalisation
  indication, **not an appraisal**; external market comparables are not on file (say so, with the notes).
- **Chain of ownership**: `ownership_transfers` by sequence_no (date, from, to, type, current owner).
- **Land condition before purchase**: `acquisition_assessments` subject Environmental (finding, notes); say
  the original consultant report is needed for actual conclusions. **Roof life at purchase**: subject Roof,
  `remaining_useful_life_years`.
- **Upgrades that would raise value / revenue not maximised**: `capex_projects` with
  `expected_annual_noi_benefit` > 0 (forecast cost and benefit), plus income lines above budget (their reason)
  and vacancy to lease up. A protective project (roof, benefit 0) protects value rather than adding NOI.

### Capital projects (capex_projects)

project_name, status (planned = proposed, not started), schedule_status on track|behind, budget_amount
(approved), forecast_at_completion, forecast_variance, planned_completion, forecast_completion. **Reforecast**:
per project forecast against approved and days late = forecast_completion − planned_completion.

### Energy (end-use sub-meters)

A sub-meter (`energy_meters.is_sub_meter`) says what it serves in `description`: the end use itself (HVAC,
Lighting, Pumps, Other) or the plant or floor it feeds ("AHU-3 electricity sub-meter", "Chiller 1 …", "CHW pump
P-1 …", "Passenger lift 2 …", "<building> Level 4 electricity sub-meter"). Readings are in `meter_readings`
(reading_at, consumption_kwh), one row per month or per interval.
- **Usage by category for a full month**: every sub-meter's consumption summed over the latest full calendar
  month before today (not the whole-building meter), classed by what the description names - AHU, chiller,
  boiler, cooling tower, central plant or MER = HVAC; pump = Pumps; lift or elevator = Lifts; lighting =
  Lighting; a floor, level, basement, car park or tenant meter = Floor and tenant supply - with each building's
  total. `property_energy` report `usage_by_category` does exactly this for every building: answer from its
  rows and do not re-derive them meter by meter. Where interval meters stop before the month's end
  (`last_read`), say the month is part-read up to that date.
- **Cost per kWh year on year**: `energy_tariff_history` (effective_from, rate_per_kwh, change_vs_prior_pct)
  against the contract rate in `usage_expectations.contract_rate_per_kwh`; say taxes and demand charges are
  not included.

### Equipment log (assets.raw_metadata)

Some buildings keep an equipment log on each asset. `assets`: asset_code, asset_name, criticality
(critical | non-critical), installation_date (1 Jan of the install year; `raw_metadata->>'install_year'` is
exact), design_life_years, replacement_value, warranty_expiry. Its inspection, permit and deficiency are in
**`raw_metadata`**: `inspection_required` (Yes|No), `inspection_expiry`, `permit_number`, `permit_status`,
`deficiency`, `deficiency_status` (Pending | Resolved | None). Certificates exist in `compliance_certificates`
only for plant with a certificate type (generator, fire pump, elevator); **the chiller's inspection is only in
the equipment log** — report it from there, active or expired by its date, never as "no certificate".
```sql
SELECT a.asset_code, a.asset_name, a.criticality, a.warranty_expiry,
       a.raw_metadata->>'inspection_required' AS inspection_required,
       (a.raw_metadata->>'inspection_expiry')::date AS inspection_expiry,
       a.raw_metadata->>'permit_number' AS permit, a.raw_metadata->>'permit_status' AS permit_status,
       a.raw_metadata->>'deficiency' AS deficiency, a.raw_metadata->>'deficiency_status' AS deficiency_status,
       COALESCE((a.raw_metadata->>'install_year')::int, EXTRACT(YEAR FROM a.installation_date)::int)
         + a.design_life_years::int AS replacement_year, a.replacement_value, b.building_code
FROM plenum_cafm.assets a JOIN plenum_cafm.buildings b ON b.building_id = a.building_id
WHERE a.raw_metadata ? 'inspection_required'   -- add AND b.building_code = '<code>' when one is named
ORDER BY b.building_code, a.asset_code
```
- **Warranties**: active when `warranty_expiry` ≥ today, else expired.
- **Inspection certificates**: required = `inspection_required` Yes; active / expired by `inspection_expiry`;
  not required = No.
- **Deficiencies**: resolved / pending by `deficiency_status`; None = no deficiency.
- **Installation permits**: `permit_status` "Final closed" = closed; "Open; final pending" = open awaiting
  final inspection. A closed installation permit is not a recurring certificate: say so.
- **One report of all three, split by critical and non-critical** when asked: one row per asset.
- **Replacement in the next 5 years / near end of useful life**: replacement year = install year + design life
  ≤ this year + 5; total replacement_value; split by criticality when asked.
- **Running inefficiently**: `usage_expectations` rows with `asset_id`: (actual_kwh − expected_kwh) ÷
  expected_kwh; advise investigating operating conditions before calling it inefficiency.
- **Inefficiency against missed compliance**: the inefficient assets with their inspection state; two cases
  cannot establish a correlation.
- **Most risk**: critical, inspection expired, replacement due soonest; its value is the replacement estimate,
  not an expected loss.
- **Local compliance due this quarter**: inspections expiring in the current quarter or already overdue; say these are
  register dates, not verified legal requirements.

### Work orders and planned maintenance

`work_orders` (wo_code, asset_id, maintenance_type, status, reported_at, completed_at). A job's **category is
the trade of the asset it was raised on**: the part before " · " of `assets.category`, else of
`asset_categories.name` (through `assets.category_id`) - HVAC, Electrical, Vertical Transport, Life Safety, Water
Hygiene. Only a job with no asset falls back to its own `maintenance_type`, and "reactive"/"planned" there are a
job type, not a category. Never report categories as "not recorded" from `maintenance_type` alone. Some jobs were opened
and closed on dates without times, so a job closed the same day shows 0 from its dates: when the description
says "hours to close N", **those are the hours it took**; otherwise use completed_at − reported_at.
```sql
SELECT j.building_code, j.category, COUNT(*) AS closed, ROUND(AVG(j.hours), 1) AS avg_hours_to_close
FROM (SELECT b.building_code,
             COALESCE(NULLIF(split_part(COALESCE(a.category, ac.name), ' · ', 1), ''),
                      CASE WHEN lower(w.maintenance_type) NOT IN ('reactive', 'planned', 'ppm', 'preventive', 'corrective', 'inspection')
                           THEN w.maintenance_type END, 'Not recorded') AS category,
             COALESCE(substring(w.description from 'hours to close ([0-9.]+)')::numeric,
                      EXTRACT(EPOCH FROM (w.completed_at - w.reported_at)) / 3600.0) AS hours
      FROM plenum_cafm.work_orders w JOIN plenum_cafm.buildings b ON b.building_id = w.building_id
      LEFT JOIN plenum_cafm.assets a ON a.id = w.asset_id
      LEFT JOIN plenum_cafm.asset_categories ac ON ac.id = a.category_id
      WHERE w.completed_at IS NOT NULL   -- add AND b.building_code = '<code>' when the question names a building
     ) j
GROUP BY ROLLUP (j.building_code, j.category) ORDER BY 1, 2
```
- **Average completion time**: closed jobs only; open jobs excluded (say so). By category the same, grouped.
- **Share of all / open work orders by category**: count by category ÷ all (or ÷ open).
- **Planned maintenance schedule**: `ppm_visits` for the building's assets (task, scheduled_date,
  completed_date): completed when completed_date is set; otherwise pending, and **overdue** when scheduled_date
  is before today. List with the asset name.

### Staff

`employees` (employee_code, job_title Engineer|Technician|Manager, employment_status active |
terminated = separated), `staff_shifts` (shift_date, start_time, end_time),
`staff_overtime_snapshots` (ot_week, ot_dec_mtd, ot_q4_to_date, ot_ytd), `staff_monthly_summaries` (month,
regular_hours, overtime_hours, beginning_headcount, ending_headcount, separations,
technician_average_headcount, technician_separations). Names are not on record: use codes and roles.

- **Schedule this week** (Monday to Sunday of today's week; else the latest week on record, said so): per active employee, the days and hours of their shifts (e.g. Mon–Fri 07:00–15:00).
- **Overtime per week / month / quarter / YTD**: the four snapshot columns per employee.
- **Total staff**: active employees, by role.
- **Turnover YTD** = separations in the year ÷ average of the first month's beginning headcount and the last
  month's ending headcount. **By category**: technician separations ÷ average of the first and last month's
  technician headcount; other roles from employees (no separations = 0%).
- **Employees per unit**: active employees ÷ units (and units per employee).
- **Average hours per month**: mean of regular + overtime hours over the months on record; flag the highest
  months.

### Affordable housing

`agency_inspections` (inspection_category, next_inspection_due, result), `inspection_deficiencies` (unit_code,
category, status completed|outstanding, correction_due, completed_date), `tenant_recertifications` (unit_code,
due_date, status complete|pending, completed_date), `subsidy_receivables` (period_month, amount_billed,
amount_received, balance, potential_rental_income, earned_rental_income).

- **Inspection timelines**: inspections by due date; say to confirm the program's agency schedule.
- **Deficiencies completed / outstanding**: count and % of all, then by category (completed of total per
  category), and the list of each.
- **Recertification tracker**: every recertification with due date, status and completion date.
- **Rent realisation**: earned_rental_income ÷ potential_rental_income (and potential as a % of earned).
- **Subsidy not yet received**: (amount_billed − amount_received) ÷ amount_billed, with the amounts.

### Top risks (all buildings)

Combine, each with its figure: required insurance that is not active (loan requirement not met); the largest
unfavourable budget variances and vacancy; open violations (opened − closed) by building; critical equipment
with an expired inspection. End with: validate severity and exposure before acting.
