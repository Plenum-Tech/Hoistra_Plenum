// buildingProperty — the Buildings page's property tabs (10 Dec 2026): Leasing, Finance,
// Projects, Staff and Affordable, drawn from GET /buildings/{id}/property. The shaper is pure;
// one controller test proves a failed property read leaves the graph panel alone.
import { test } from 'node:test';
import assert from 'node:assert/strict';

const mem = {};
globalThis.window = {
  location: { origin: 'http://test.local' }, scrollTo: () => {},
  addEventListener: () => {}, removeEventListener: () => {},
  localStorage: { getItem: (k) => (k in mem ? mem[k] : null), setItem: (k, v) => { mem[k] = String(v); }, removeItem: (k) => { delete mem[k]; } }
};
globalThis.WebSocket = class { constructor() { throw new Error('no sockets in tests'); } };

const { shapePropertyTabs } = await import('../src/logic/buildingProperty.js');

const T = (key, label, columns, rows) => ({ key, label, columns, rows, count: rows.length, truncated: false });
const U1 = 'u-301', U2 = 'u-103', U3 = 'u-101';
const PAYLOAD = {
  ok: true,
  sections: {
    leasing: [
      T('units', 'Units', ['id', 'unit_code', 'floor_label', 'status', 'market_rent_monthly', 'floorplan_id'],
        [[U1, '301', '3', 'occupied', null, 'fp-a1'], [U2, '103', '1', 'vacant', 2025, 'fp-b1'], [U3, '101', '1', 'occupied', null, 'fp-a1']]),
      T('leases', 'Leases', ['lease_ref', 'unit_id', 'end_date', 'prior_rent_amount', 'rent_amount', 'renewal_offer_amount', 'renewal_status'],
        [['B-751-301', U1, '2027-03-31', 1500, 1550, 1625, 'renewal offered'],
         ['B-751-103', U2, '2026-12-08', 1900, null, null, 'not renewed'],
         ['B-751-101', U3, '2026-12-31', 1500, 1550, 1600, 'renewed']]),
      T('floorplans', 'Floorplans', ['id', 'floorplan_code'], [['fp-a1', 'A1'], ['fp-b1', 'B1']]),
      { key: 'tenant_ledger', label: 'Arrears', unavailable: 'table not in this database' },
      T('tenants', 'Tenants', ['id', 'tenant_code'], [])
    ],
    finance: [
      T('budget_actuals', 'Budget against actual', ['account_name', 'category', 'period_month', 'period_months', 'budget_amount', 'actual_amount', 'variance_amount', 'variance_is_favorable', 'variance_note'],
        [['Payroll', 'operating expense', '2026-01-01', 3, 59400, 63700, 4300, false, 'Overtime and agency coverage'],
         ['Payroll', 'operating expense', '2026-10-01', 2, 41800, 46550, 4750, false, 'Overtime and agency coverage'],
         ['Base rent', 'income', '2026-01-01', 3, 243000, 228800, -14200, false, 'Vacancy'],
         ['Base rent', 'income', '2026-04-01', 3, 243000, 237600, -5400, false, 'Vacancy'],
         ['Base rent', 'income', '2026-07-01', 3, 243000, 246400, 3400, true, 'Vacancy'],
         ['Base rent', 'income', '2026-10-01', 2, 171000, 167200, -3800, false, 'Vacancy']]),
      T('invoice_payments', 'Payables', ['invoice_ref', 'vendor_name', 'amount', 'due_date'],
        [['AP-1', 'ElevatorCo', 12500, null]]),
      T('loans', 'Debt', ['loan_number', 'current_balance', 'next_payment_due'], [['L-002', 4200000, '2027-01-01']])
    ],
    projects: [T('capex_projects', 'Capital projects', ['project_code', 'project_name'], [])],
    staff: [T('employees', 'Staff', ['id', 'employee_code'], [])],
    affordable: [T('subsidy_receivables', 'Subsidy', ['period_month', 'amount_billed'], [])],
    snapshot: [T('building_kpi_snapshots', 'Snapshot',
      ['as_of', 'region', 'property_type', 'capacity', 'occupied', 'capacity_unit', 'compliance_due', 'compliant', 'violations_opened', 'violations_closed', 'ytd_noi_budget', 'ytd_noi_actual', 'annual_expense_budget', 'utility_budget'],
      [['2026-12-09', 'East', 'Multifamily', 9, 6, 'units', 10, 8, 5, 4, 350000, 302000, 720000, 144000]])]
  }
};

test('the five tabs come in order with their counts', () => {
  const v = shapePropertyTabs(PAYLOAD);
  assert.deepEqual(v.tabs.map((t) => t.label), ['Leasing', 'Finance', 'Projects', 'Staff', 'Affordable']);
  assert.deepEqual(v.tabs.map((t) => t.count), [8, 8, 0, 0, 0]);
});

test('an empty table says "No <label lowercased> on record."', () => {
  const v = shapePropertyTabs(PAYLOAD);
  const projects = v.tabs.find((t) => t.key === 'projects').tables[0];
  assert.equal(projects.note, 'No capital projects on record.');
  assert.deepEqual(projects.rows, []);
});

test('an unavailable table says it is not in this database', () => {
  const v = shapePropertyTabs(PAYLOAD);
  const arrears = v.tabs.find((t) => t.key === 'leasing').tables.find((x) => x.label === 'Arrears');
  assert.equal(arrears.note, 'Not recorded in this database.');
  assert.deepEqual(arrears.rows, []);
});

test('a failed read gives the plain error and no rows', () => {
  const v = shapePropertyTabs({ error: 'HTTP 500 Internal Server Error: psycopg boom', status: 500 });
  assert.match(v.error, /^The property records could not be read — /);
  assert.doesNotMatch(v.error, /psycopg/);
  assert.deepEqual(v.tabs.flatMap((t) => t.tables), []);
  assert.equal(shapePropertyTabs({ loading: true }).loading, true);
});

test('money shows as $12,500 and dates as 31 Dec 2026', () => {
  const v = shapePropertyTabs(PAYLOAD);
  const fin = v.tabs.find((t) => t.key === 'finance');
  const ap = fin.tables.find((x) => x.label === 'Payables');
  assert.deepEqual(ap.rows[0], ['AP-1', 'ElevatorCo', '$12,500']);
  const debt = fin.tables.find((x) => x.label === 'Debt');
  assert.deepEqual(debt.rows[0], ['L-002', '$4,200,000', '1 Jan 2027']);
  assert.deepEqual(debt.columns.map((c) => c.label), ['Loan', 'Balance', 'Next payment due']);
});

test('ids are shown as the codes they point at, never as raw ids', () => {
  const v = shapePropertyTabs(PAYLOAD);
  const units = v.tabs.find((t) => t.key === 'leasing').tables.find((x) => x.label === 'Units');
  assert.ok(!units.columns.some((c) => c.label === 'Id'));
  assert.equal(units.columns.find((c) => c.key === 'floorplan_id').label, 'Floorplan');
  assert.equal(units.rows[0][units.columns.findIndex((c) => c.key === 'floorplan_id')], 'A1');
  const leases = v.tabs.find((t) => t.key === 'leasing').tables.find((x) => x.label === 'Leases');
  assert.equal(leases.rows[0][leases.columns.findIndex((c) => c.key === 'unit_id')], '301');
});

test('the stacking plan puts floor 3 first', () => {
  const v = shapePropertyTabs(PAYLOAD);
  const stack = v.tabs.find((t) => t.key === 'leasing').stack;
  assert.deepEqual(stack.map((f) => f.floor), ['3', '1']);
  assert.equal(stack[0].units[0].code, '301');
  assert.equal(stack[0].units[0].rents, '$1,500 / $1,550 / $1,625');
  assert.equal(stack[0].units[0].kind, 'let');
  const u103 = stack[1].units.find((u) => u.code === '103');
  assert.equal(u103.rents, '$1,900 / $2,025 / —');
  assert.equal(u103.status, 'vacant');
  assert.equal(u103.kind, 'open');
  assert.equal(u103.renewal, 'not renewed');
});

test('the snapshot reads as plain statements, not a run of fields', () => {
  const v = shapePropertyTabs(PAYLOAD);
  assert.equal(v.summaryAsOf, '9 Dec 2026');
  assert.deepEqual(v.summary, [
    { label: 'Occupancy', value: '6 of 9 units', detail: '67% occupied' },
    { label: 'Compliance', value: '8 of 10 compliant', detail: '2 not compliant' },
    { label: 'Violations', value: '5 opened · 4 closed', detail: '1 still open' },
    { label: 'NOI year to date', value: '$302,000', detail: '$48,000 under the $350,000 budget' },
    { label: 'Annual budgets', value: '$720,000 expenses', detail: '$144,000 of it utilities' }
  ]);
  assert.deepEqual(v.facts, ['Multifamily', 'East']);
});

test('a summary figure that is missing is left out, not shown as zero', () => {
  const p = JSON.parse(JSON.stringify(PAYLOAD));
  const snap = p.sections.snapshot[0];
  snap.rows[0][snap.columns.indexOf('compliance_due')] = null;
  const v = shapePropertyTabs(p);
  assert.ok(!v.summary.some((x) => x.label === 'Compliance'));
});

test('budget against actual is one row per GL line, year to date, income first', () => {
  const v = shapePropertyTabs(PAYLOAD);
  const t = v.tabs.find((x) => x.key === 'finance').tables.find((x) => x.label === 'Budget against actual');
  assert.deepEqual(t.columns.map((c) => c.label), ['GL line', 'Type', 'Budget YTD', 'Actual YTD', 'Variance', 'Why']);
  assert.deepEqual(t.rows, [
    ['Base rent', 'Income', '$900,000', '$880,000', '-$20,000', 'Vacancy'],
    ['Payroll', 'Operating expense', '$101,200', '$110,250', '$9,050', 'Overtime and agency coverage']
  ]);
  assert.deepEqual(t.tones, ['bad', 'bad']);
});

test('no sample data', () => {
  const v = shapePropertyTabs({});
  assert.deepEqual(v.tabs.flatMap((t) => t.tables), []);
  assert.deepEqual(v.summary, []);
  assert.equal(v.empty, true);
});

test('a failed property read leaves the graph panel loading normally', async () => {
  const ID = 'b0000000-0000-0000-0000-0000000000aa';
  const base = '/backend/ops-intelligence/api/energy/buildings/' + ID;
  globalThis.fetch = async (url) => {
    const p = new URL(String(url)).pathname;
    const body = p === base + '/graph' ? [200, { ok: true, building_id: ID, branches: {} }]
      : p === base + '/cost-drivers' ? [200, { ok: true, rows: [] }]
      : p === base + '/property' ? [500, { detail: 'boom' }] : [404, {}];
    return { ok: body[0] < 300, status: body[0], statusText: String(body[0]), text: async () => JSON.stringify(body[1]) };
  };
  const { HoistraLogic } = await import('../src/logic/HoistraLogic.js');
  const c = new HoistraLogic();
  c.setState({ signedIn: true, view: 'buildings', role: 'user' });
  // Opening the row reads the graph; the property records are read on their own (bpLoad).
  c.bgToggle(ID);
  c.bpLoad(ID);
  await new Promise((r) => setTimeout(r, 30));
  assert.ok(c.state.bpTree[ID].error, 'the property read failed');
  assert.ok(c.state.bgTree[ID] && !c.state.bgTree[ID].error, 'the graph still loaded');
  const shaped = c.bpVals().bpFor({ id: ID });
  assert.match(shaped.error, /could not be read/);
  clearInterval(c._orchTick); clearTimeout(c._tt);
});

test('missing building fields are named in words, not as database keys', async () => {
  const { missingText } = await import('../src/logic/buildingsGraph.js');
  assert.equal(missingText(['gfa_sqm', 'energy_profile', 'eui']), 'Not yet on the record: floor area, energy profile, EUI.');
  assert.equal(missingText(['some_new_field']), 'Not yet on the record: some new field.');
  assert.equal(missingText([]), '');
});

test('a column empty in every row is left out; years are not grouped; tariff rates read as money', () => {
  const p = JSON.parse(JSON.stringify(PAYLOAD));
  p.sections.finance.push(T('property_tax_assessments', 'Property tax', ['tax_year', 'jurisdiction', 'appeal_status'], [[2027, null, 'deadline upcoming']]));
  p.sections.finance.push(T('energy_tariff_history', 'Electricity tariff', ['effective_from', 'rate_per_kwh'], [['2026-11-01', 0.165]]));
  const fin = shapePropertyTabs(p).tabs.find((t) => t.key === 'finance');
  const tax = fin.tables.find((t) => t.label === 'Property tax');
  assert.deepEqual(tax.columns.map((c) => c.key), ['tax_year', 'appeal_status']);
  assert.deepEqual(tax.rows[0], ['2027', 'deadline upcoming']);
  const ap = fin.tables.find((t) => t.label === 'Payables');
  assert.deepEqual(ap.columns.map((c) => c.key), ['invoice_ref', 'vendor_name', 'amount']);
  assert.equal(fin.tables.find((t) => t.label === 'Electricity tariff').rows[0][1], '$0.165');
});
