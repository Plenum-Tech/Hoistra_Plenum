# Synthetic property records for four new buildings: design

Date: 10 Dec 2026. Branch: `hussain-prod` (production code, `origin/Hoistra_Frontend` 47a77fe). Database: `hoistra_test`.

## Intent

Hussain has 18 CSVs plus five text files of invented property data in
`~/Downloads/Hoistra_Synthetic_Property_Source_Files/`. They describe four properties:

- Maple Residential: a 9-unit apartment building.
- Cedar Office: an office building.
- Harbor Hospital: a hospital.
- Willow Affordable: affordable housing.

The data is dated 9 Dec 2026. It covers leases, rents, arrears, budget against actual, unpaid invoices, energy, capital
projects, insurance, tax appeals, debt, equipment, valuation, work orders, staff, preventive maintenance and
affordable-housing inspections and subsidy.

He wants three things:

1. All of it in `hoistra_test`, linked to its building and to the related records.
2. Visible on the pages. His words: "if I add the data about the vendors, I'm able to see it at the vendors page".
3. Answered in chat when someone asks about it.

Existing tables are filled; a table that does not exist is created.

## Goals

- **Buildings:** four new buildings in Plenum Technologies (organization_id `ad88d1ed-4376-447c-8196-e4e5b81d5af6`),
  intended codes B-751 Maple Residential, B-752 Cedar Office, B-753 Harbor Hospital and B-754 Willow Affordable.
  Every CSV row is linked to its own building.
- **Existing tables:** data that an existing page already reads goes into the tables that page reads, so it shows
  there with no code change: vendors, assets, work orders, preventive maintenance, energy meters, compliance records
  and the building itself.
- **New UI:** data that no page shows today appears in new tabs inside each building on the Buildings page: Leasing,
  Finance, Projects, Staff and Affordable.
- **Chat:** chat answers questions about all of it, for users of Plenum Technologies, within the buildings they may see.

## Non-goals

- No change to B-741..B-744, US-001 or US-002, or any other building's rows.
- No portfolio-wide property pages, no new left-menu entries, and no new page-access roles.
- No deploy to Azure and no git commit or push, unless Hussain names them.
- No import wizard and no generic CSV importer. This is a one-off load of these files.

## Anti-goals (failure even if it "works")

- **Invented records.** A count in the CSV stays a count. For example, "violations opened 5, closed 4" does not become
  five made-up violation rows. A missing field stays empty, never a guess.
- **Leaks.** Rows that another company, or a user without access to the building, can see.
- **Broken existing pages.** Any existing page or chat answer for other buildings changes, slows down or breaks.
- **A load that cannot be undone cleanly.**

## Constraints

- **Shared live database.** `hoistra_test` is shared and live. The hosted all-in-one and two other Azure ops-intel
  instances read and write it.
  - Every write runs first as `BEGIN … ROLLBACK`, and is applied only on Hussain's word "apply".
  - No long locks on busy core tables (assets, work_orders, vendors, buildings, meter_readings).
- **Core tables get no ALTER**, because it takes a lock that blocks their writers. A CSV field with no column there
  goes into the row's existing `raw_metadata` or notes column, or into a side table this load owns.
- **The 4 Dec property tables** (units, leases, tenant_ledger and the rest) may gain nullable columns: adding one is a
  quick metadata change, and only the 4 Dec load writes those tables.
- **Missing fields are left blank (Hussain, 10 Dec).** Where a 4 Dec table makes a column required and the CSVs do not
  give it (loan lender, employee name, policy insurer and the like), that column's NOT NULL is dropped, on the 4 Dec
  tables only, and the field stays empty. Nothing is invented and no placeholder is written. Budget is stored as
  quarters: Q1, Q2, Q3 and Oct–Nov, which sum exactly to the YTD column.
- **Undo tags.** Every row this load writes carries `data_batch = 'synthetic-pm-20261209'` where the table has that
  column. Core tables without that column get their row ids recorded in a manifest, so an undo script removes exactly
  these rows.
- **New tables** follow the 4 Dec conventions:
  - `organization_id` + `building_id` on every company-owned table (the scoped views filter on exactly those names);
  - a single-column uuid primary key;
  - no foreign key to busy core tables;
  - `data_batch`.
- **Shared working tree.** Other Claude sessions use this tree. Edit by exact replacement; never commit.

## Approaches considered

**Where the data goes (decided):**

| Option | Result |
|---|---|
| Four new buildings (B-751..B-754) | **Picked.** The names match the CSVs, and the data stays apart from the 4 Dec load. |
| Reuse B-741..B-744 | Rejected: the names would not match, and it would mix with the 4 Dec data. |
| A new company | Rejected: Plenum Technologies users would not see the data. |

**Where data with no page shows (decided):**

| Option | Result |
|---|---|
| Tabs inside each building on the Buildings page | **Picked.** One place per building and the least new navigation. Cost: no portfolio-wide view. |
| New left-menu pages (Leasing, Finance, Staff…) | Rejected: the most work (page-access roles, instance menus, URL routes). |
| One generic "Records" page of raw tables | Rejected: raw tables rather than designed screens. |

**How chat learns the tables:** bring the 4 Dec records-engine changes back from the consultant stash `afe31f15` onto
`hussain-prod`, and add the new tables to them.
- Rejected alternative: rewriting the changes fresh. That loses tested work (92 routing cases and the
  property-records tests).
- Rejected alternative: a second extractor. Memory rule: `ontology_qa.answer_question` is the one structured query
  layer.

## Where each file goes

Building per file: 01, 02, 04, 05, 06, 12, 14, 16 → Maple. 03 → Maple + Cedar. 08, 09, 10 → Cedar (09, 10 also Maple).
11, 13, 15 → Harbor. 17, 18 → Willow. 07 → all four.

| File | Into (existing unless marked NEW) | Seen on |
|---|---|---|
| 07 Portfolio snapshot | the four `buildings` rows (region, type); capacity, occupied, compliance due/compliant, violations opened/closed, NOI budget/actual, expense and utility budgets go to a NEW `building_kpi_snapshots` (as of 2026-12-09) | Buildings list, Home, building tabs |
| 01 AP open invoices | `vendors` (ElevatorCo, CleanCo, PowerCo, PlumbCo, LandscapeCo, linked to Maple) + the invoice tables the Vendors page and the 4 Dec `invoice_payments` read | Vendors page; Finance tab |
| 02 Lease/unit register + stacking plan | `units`, `tenants`, `leases` (prior / current / proposed rent, renewal status, expiry, move-in, move-out) | Leasing tab (rent roll + stacking plan drawn from units by floor) |
| A1/B1/C1 floorplans | NEW `floorplans` (code, area, balcony, spec text); `units.floorplan_id` links to it | Leasing tab |
| 03 AR register | `tenants` (Cedar T-101, T-102) + `tenant_ledger`, one row per charge type with an amount above zero | Leasing / Finance tab |
| 04 Income statement | `gl_accounts` + `budget_actuals` (Q1, Q2, Q3, Oct–Nov and YTD, with the variance note) | Finance tab |
| 05 Energy | `energy_meters` (HVAC, Lighting, Pumps, Other, Whole building) + one monthly `meter_readings` row each + `energy_tariff_history`; expected kWh goes to a NEW `meter_usage_expectations` | Energy page; Finance tab |
| 06 CapEx | `capex_projects` (expected NOI benefit included) | Projects tab |
| 08 Insurance | `insurance_policies`, `insurance_claims`, `loan_insurance_requirements` | Finance tab |
| 09 Tax appeals | `property_tax_assessments` | Finance tab |
| 10 Debt | `loans` | Finance tab |
| 11 Equipment log | `assets` (E1–E5) + `asset_warranties`. The inspection expiry becomes an asset-scope compliance record with a US pack code; it gets no code if none fits. Permit and deficiency go to the asset's record. Actual against expected kWh goes to `meter_usage_expectations` | Assets, Compliance, Maintenance pages |
| 12 Valuation / due diligence | `property_valuations`, `acquisition_assessments`, `ownership_transfers` | Finance tab |
| 13 Work order log | `work_orders` (category, not a guessed asset) | Maintenance page |
| 14 Staff roster | `employees` + `staff_shifts` (week of 7 Dec) + overtime figures | Staff tab |
| 16 Monthly hours/headcount | NEW `staff_monthly_summaries` | Staff tab |
| 15 PM schedule | `ppm_visits` (scheduled date, completed date, task), linked to E1–E5. The Maintenance page's next-service logic reads it, and it needs no frequency, unlike `maintenance_plans` | Maintenance, Assets pages |
| 17 Affordable inspections | `agency_inspections`, `inspection_deficiencies`, `tenant_recertifications`, `affordable_programs` | Affordable tab |
| 18 Subsidy ledger | `subsidy_receivables` (potential and earned rent included) | Affordable tab |

## Decided parts of the how

1. **Order of work:**
   1. Create the four buildings.
   2. Write the load scripts.
   3. Rehearse on a local Postgres copy.
   4. Dry run on `hoistra_test`.
   5. "apply".
   6. Scoped views + chat catalogue refresh.
   7. Code.
   8. Verify every page and chat.
2. **Creating the buildings:** with the app's own create code (`engines/energy/building_create.create_building`, the
   function behind `POST /api/energy/buildings`), so the buildings are exactly what the UI makes.
   - It runs inside the ops-intel container in one transaction: rolled back for the dry run, committed on "apply".
     No token is needed, and the same rows are written as the form writes.
   - The codes B-751..B-754 are passed in. The function refuses a code that is taken (409); never overwrite.
   - Fields from the CSVs only:
     - name;
     - country US;
     - use type: Residential for Maple and Willow, Commercial for Cedar (the app stores "office" that way),
       Hospital for Harbor;
     - region East or West;
     - floors (Maple: 3);
     - floor area in m²: Cedar 100,000 sq ft = 9,290 m², Harbor 200,000 sq ft = 18,581 m².
   - Maple's 9,150 sq ft is the sum of unit interiors, not the gross area, so its area stays empty. Willow's area is
     not given. City is not given.
   - `building_profiles` is NOT written: its city, state, purchase price and unit count columns are required, and the
     CSVs do not give them.
3. **Load files:** a folder outside the repo, `~/Desktop/hoist/synthetic-pm-data/`, laid out like `us-pm-data`:
   - schema, data, checks, `dryrun.sql`, `apply.sql`, `99_undo.sql`;
   - a generator that reads the CSVs directly, so no value is typed by hand.
4. **Backend:** one new ops-intel read route, `GET /api/energy/buildings/{id}/property`. It returns the five tab
   sections for one building, checks building access the way `building_graph` does, and filters by company.
   It does not write.
5. **Frontend:**
   - New tabs in the Buildings page's open-building panel, each with plain tables and the existing card styles.
   - Every tab shows its rows, "No <thing> on record." when the building has none, or a plain error when the read
     fails. Never sample data.
   - The tabs show for every building, so B-741..B-744 also show their 4 Dec records.
6. **Chat:**
   - Restore the property parts of stash `afe31f15`: `ontology_qa.py`, `ontology_tables.json`, `phase2_intents.py`,
     the routing in `orchestrator.py` and `agent_router.py`, the udr `SKILL.md`, and their tests. Port them by hunk
     onto 47a77fe.
   - Leave out the stash's cognee, memorilla and memory-quality parts.
   - Add the new tables.
   - Rebuild the svc-udr catalogue for the loaded tables.

## Left to the builder

- Exact column-by-column mapping, and any nullable columns the 4 Dec tables need. Example: `leases.proposed_rent`,
  if `renewal_offer_amount` does not mean the same thing.
- Which preventive-maintenance and invoice tables the Maintenance and Vendors pages really read, and their required
  columns. Example: `maintenance_plans` needs `frequency_type` and `frequency_value`, which the CSV does not give;
  use a one-off value only if the page accepts it, otherwise bring it back to Hussain.
- Tab layout details within the existing Buildings page styles.
- Tests: route access (another company and an unassigned user get nothing), the tab states, and the chat engine's
  table list.

## Calls made by Claude (check these)

- **File 16 has no property column.** It is filed under Maple Residential: headcount 4 → 3 in June with one technician
  separation matches Maple's separated technician S4.
- **Willow units A101–A105** are stored as unit codes on the affordable records. No unit rows are created for
  Willow's other 95 units.
- **Work orders** keep their category (HVAC, Plumbing, Electrical) and are not tied to a specific asset.
- **Energy readings** are one month per meter, as given. The Energy page shows what that supports; no other months
  are filled in.
- **Deploy:** the data reaches the hosted app the moment it is applied, because the hosted app reads the same
  database. The new tabs and chat changes run on the local stack (gateway :3001) until Hussain pushes and deploys.
