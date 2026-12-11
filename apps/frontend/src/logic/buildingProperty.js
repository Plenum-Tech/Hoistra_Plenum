// buildingProperty — the property tabs inside an open building on the Buildings page (10 Dec 2026).
//
// Leasing (rent roll, stacking plan, floorplans, arrears), Finance (budget against actual,
// payables, debt, insurance, tax, valuation, ownership, tariff), Projects, Staff and Affordable,
// read from GET /api/energy/buildings/{id}/property when a building is opened. Every figure is a
// row the server returned: a table with no rows says so, a table this deployment does not hold
// says that, and a failed read says it failed - never sample data.
//
// shapePropertyTabs is pure and tested in test/buildingProperty.test.mjs; the methods are mixed
// into HoistraLogic.prototype and `this` is the controller.
import { energyApi } from '../api/energy.js';
import { plainFailure } from './plainErrors.js';

export const TABS = [['leasing', 'Leasing'], ['finance', 'Finance'], ['projects', 'Projects'], ['staff', 'Staff'], ['affordable', 'Affordable']];

const LABELS = {
  unit_code: 'Unit', floor_label: 'Floor', unit_type: 'Type', area_sqft: 'Sq ft', has_balcony: 'Balcony',
  status: 'Status', market_rent_monthly: 'Asking rent', floorplan_id: 'Floorplan', lease_ref: 'Lease',
  unit_id: 'Unit', tenant_id: 'Tenant', end_date: 'Expires', prior_rent_amount: 'Prior rent',
  rent_amount: 'Current rent', renewal_offer_amount: 'Proposed renewal', renewal_status: 'Renewal',
  move_in_date: 'Move in', move_out_date: 'Move out', floorplan_code: 'Floorplan',
  interior_area_sqft: 'Interior sq ft', spec_text: 'Specification', charge_ref: 'Charge',
  charge_type: 'Charge type', period_month: 'Period', amount: 'Amount', amount_paid: 'Paid',
  balance: 'Balance', tenant_code: 'Tenant', tenant_name: 'Name', tenant_type: 'Space type',
  account_name: 'GL line', category: 'Category', period_months: 'Months', budget_amount: 'Budget',
  actual_amount: 'Actual', variance_amount: 'Variance', variance_is_favorable: 'Favourable',
  variance_note: 'Why', invoice_ref: 'Invoice', vendor_name: 'Vendor', gl_account_name: 'GL account',
  invoice_date: 'Invoice date', due_date: 'Due', payment_status: 'Payment', processing_stage: 'Stage',
  loan_number: 'Loan', lender: 'Lender', current_balance: 'Balance', interest_rate_pct: 'Rate',
  monthly_payment: 'Monthly payment', annual_debt_service: 'Annual debt service',
  next_payment_due: 'Next payment due', maturity_date: 'Matures', policy_number: 'Policy',
  coverage_type: 'Coverage', insurer: 'Insurer', coverage_limit: 'Limit', expiration_date: 'Expires',
  policy_id: 'Policy', minimum_limit: 'Minimum limit', compliance_status: 'Lender requirement',
  status_as_of: 'As of', claim_number: 'Claim', topic: 'Claim for', amount_requested: 'Requested',
  amount_received: 'Received', tax_year: 'Tax year', notice_date: 'Notice', appeal_deadline: 'Appeal deadline',
  deadline_basis: 'Deadline basis', appeal_status: 'Appeal', assessed_value: 'Assessed value',
  annual_tax: 'Annual tax', valuation_date: 'Valued on', noi_used: 'NOI used', cap_rate_pct: 'Cap rate',
  market_value: 'Market value', notes: 'Notes', assessment_type: 'Assessment', subject: 'Subject',
  finding: 'Finding', remaining_useful_life_years: 'Remaining life (years)', sequence_no: '#',
  transfer_date: 'Date', from_entity: 'From', to_entity: 'To', transfer_type: 'Type',
  is_current_owner: 'Current owner', effective_from: 'From', rate_per_kwh: 'Rate per kWh',
  change_vs_prior_pct: 'Change', supplier: 'Supplier', project_code: 'Project', project_name: 'Name',
  schedule_status: 'Schedule', forecast_at_completion: 'Forecast cost', forecast_variance: 'Over budget',
  planned_completion: 'Target', forecast_completion: 'Forecast finish',
  expected_annual_noi_benefit: 'NOI benefit a year', employee_code: 'Employee', full_name: 'Name',
  job_title: 'Role', staff_category: 'Category', employment_status: 'Status', employee_id: 'Employee',
  as_of: 'As of', ot_week: 'OT this week', ot_dec_mtd: 'OT Dec to date', ot_q4_to_date: 'OT Q4 to date',
  ot_ytd: 'OT year to date', shift_date: 'Date', start_time: 'Start', end_time: 'End',
  scheduled_hours: 'Hours', week_start: 'Week of', regular_hours: 'Regular hours',
  overtime_hours: 'Overtime hours', month: 'Month', beginning_headcount: 'Headcount at start',
  ending_headcount: 'Headcount at end', separations: 'Left', technician_average_headcount: 'Technicians (avg)',
  technician_separations: 'Technicians left', inspection_category: 'Inspection', inspection_date: 'Inspected',
  next_inspection_due: 'Due', result: 'Result', score: 'Score', description: 'Description',
  correction_due: 'Correct by', completed_date: 'Completed', amount_billed: 'Billed',
  potential_rental_income: 'Potential rent', earned_rental_income: 'Earned rent', region: 'Region',
  property_type: 'Type', capacity: 'Capacity', occupied: 'Occupied', capacity_unit: 'Unit',
  compliance_due: 'Compliance due', compliant: 'Compliant', violations_opened: 'Violations opened',
  violations_closed: 'Violations closed', ytd_noi_budget: 'NOI budget YTD', ytd_noi_actual: 'NOI actual YTD',
  annual_expense_budget: 'Expense budget', utility_budget: 'Utility budget'
};

const MONEY = new Set(['amount', 'amount_paid', 'balance', 'budget_amount', 'actual_amount', 'variance_amount',
  'prior_rent_amount', 'rent_amount', 'renewal_offer_amount', 'market_rent_monthly', 'current_balance',
  'monthly_payment', 'annual_debt_service', 'coverage_limit', 'minimum_limit', 'amount_requested',
  'amount_received', 'assessed_value', 'annual_tax', 'noi_used', 'market_value', 'forecast_at_completion',
  'forecast_variance', 'expected_annual_noi_benefit', 'amount_billed', 'potential_rental_income',
  'earned_rental_income', 'ytd_noi_budget', 'ytd_noi_actual', 'annual_expense_budget', 'utility_budget']);
const PERCENT = new Set(['interest_rate_pct', 'cap_rate_pct', 'change_vs_prior_pct']);
// Prices per kWh read as money; years and sequence numbers are never grouped (2027, not 2,027).
MONEY.add('rate_per_kwh');
const PLAIN = new Set(['tax_year', 'fiscal_year', 'sequence_no']);
// A column holding another row's id, shown as that row's code.
const REFS = { unit_id: 'units', tenant_id: 'tenants', floorplan_id: 'floorplans', employee_id: 'employees', policy_id: 'insurance_policies' };
const CODE_OF = { units: 'unit_code', tenants: 'tenant_code', floorplans: 'floorplan_code', employees: 'employee_code', insurance_policies: 'policy_number' };
const MON = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
const DASH = '—';

const group = (n) => String(n).replace(/\B(?=(\d{3})+(?!\d))/g, ',');

function plainNumber(n) {
  const [whole, frac] = String(Math.abs(n)).split('.');
  return (n < 0 ? '-' : '') + group(whole) + (frac ? '.' + frac : '');
}

function cell(key, v) {
  if (v === null || v === undefined || v === '') return DASH;
  if (typeof v === 'boolean') return v ? 'Yes' : 'No';
  if (typeof v === 'number') {
    if (PLAIN.has(key)) return String(v);
    if (MONEY.has(key)) return (v < 0 ? '-$' : '$') + plainNumber(Math.abs(v));
    if (PERCENT.has(key)) return plainNumber(v) + '%';
    return plainNumber(v);
  }
  const s = String(v);
  const d = /^(\d{4})-(\d{2})-(\d{2})(?:$|T)/.exec(s);
  if (d) return Number(d[3]) + ' ' + MON[Number(d[2]) - 1] + ' ' + d[1];
  const t = /^(\d{2}:\d{2}):\d{2}$/.exec(s);
  if (t) return t[1];
  return s;
}

const money = (n) => (n < 0 ? '-$' : '$') + plainNumber(Math.abs(n));
const isNum = (v) => typeof v === 'number' && isFinite(v);

const labelOf = (key) => LABELS[key] || key.replace(/_/g, ' ').replace(/^./, (c) => c.toUpperCase());

function entriesOf(payload) {
  const out = {};
  const sections = (payload && payload.sections) || {};
  Object.keys(sections).forEach((name) => { (sections[name] || []).forEach((e) => { out[e.key] = e; }); });
  return out;
}

function lookups(byKey) {
  const out = {};
  Object.keys(CODE_OF).forEach((table) => {
    const e = byKey[table];
    const map = {};
    if (e && e.rows && e.columns) {
      const id = e.columns.indexOf('id'), code = e.columns.indexOf(CODE_OF[table]);
      if (id > -1 && code > -1) e.rows.forEach((r) => { map[r[id]] = r[code]; });
    }
    out[table] = map;
  });
  return out;
}

// Budget against actual arrives one row per GL line per period (months, quarters). Read on the
// page it is one row per line, year to date: the periods summed, the variance actual less budget,
// income lines first. A variance is good when income beats budget or a cost stays under it.
function shapeBudget(e) {
  const col = (k) => e.columns.indexOf(k);
  const lines = [];
  const byName = {};
  e.rows.forEach((r) => {
    const name = r[col('account_name')];
    let line = byName[name];
    if (!line) { line = byName[name] = { name, category: r[col('category')], budget: 0, actual: 0, note: null }; lines.push(line); }
    if (isNum(r[col('budget_amount')])) line.budget += r[col('budget_amount')];
    if (isNum(r[col('actual_amount')])) line.actual += r[col('actual_amount')];
    if (!line.note && r[col('variance_note')]) line.note = r[col('variance_note')];
  });
  lines.sort((a, b) => (a.category === 'income' ? 0 : 1) - (b.category === 'income' ? 0 : 1));
  const cat = (c) => (c ? String(c).charAt(0).toUpperCase() + String(c).slice(1) : DASH);
  return {
    label: e.label,
    columns: [['account_name', 'GL line', 'left'], ['category', 'Type', 'left'], ['budget', 'Budget YTD', 'right'],
      ['actual', 'Actual YTD', 'right'], ['variance', 'Variance', 'right'], ['note', 'Why', 'left']].map(([key, label, align]) => ({ key, label, align })),
    rows: lines.map((l) => [l.name, cat(l.category), money(l.budget), money(l.actual), money(l.actual - l.budget), l.note || DASH]),
    tones: lines.map((l) => {
      const diff = l.actual - l.budget;
      if (diff === 0) return 'even';
      return (l.category === 'income' ? diff > 0 : diff < 0) ? 'good' : 'bad';
    }),
    note: lines.length ? '' : 'No budget against actual on record.'
  };
}

function shapeTable(e, refs) {
  if (e.unavailable) return { label: e.label, columns: [], rows: [], note: 'Not recorded in this database.' };
  if (e.key === 'budget_actuals' && (e.rows || []).length && (e.columns || []).indexOf('account_name') > -1) return shapeBudget(e);
  const keep = (e.columns || []).map((k, i) => [k, i]).filter(([k]) => k !== 'id');
  const rows = (e.rows || []).map((r) => keep.map(([k, i]) => {
    if (REFS[k]) return r[i] == null ? DASH : (refs[REFS[k]][r[i]] || DASH);
    return cell(k, r[i]);
  }));
  // A column with nothing in any row says nothing: leave it out (a lease with no tenant on record
  // anywhere, an invoice register with no dates). The first column always stays.
  const shown = keep.map((c, i) => i === 0 || rows.some((r) => r[i] !== DASH));
  return {
    label: e.label,
    columns: keep.filter((c, i) => shown[i]).map(([k]) => ({ key: k, label: labelOf(k), align: (MONEY.has(k) || PERCENT.has(k)) ? 'right' : 'left' })),
    rows: rows.map((r) => r.filter((c, i) => shown[i])),
    note: rows.length ? (e.truncated ? 'Showing the first ' + rows.length + '.' : '') : 'No ' + e.label.toLowerCase() + ' on record.'
  };
}

function stackOf(byKey) {
  const units = byKey.units, leases = byKey.leases;
  if (!units || !units.rows || !units.rows.length) return null;
  const col = (e, k) => (e && e.columns ? e.columns.indexOf(k) : -1);
  const leaseOf = {};
  if (leases && leases.rows) leases.rows.forEach((r) => { leaseOf[r[col(leases, 'unit_id')]] = r; });
  const get = (e, r, k) => (r && col(e, k) > -1 ? r[col(e, k)] : null);
  const rent = (v) => (isNum(v) ? money(v) : DASH);
  const KIND = { occupied: 'let', vacant: 'open', down: 'down' };
  const floors = {};
  units.rows.forEach((u) => {
    const floor = get(units, u, 'floor_label');
    if (floor === null || floor === undefined) return;
    const l = leaseOf[get(units, u, 'id')];
    const current = get(leases, l, 'rent_amount');
    (floors[floor] = floors[floor] || []).push({
      code: get(units, u, 'unit_code'),
      status: get(units, u, 'status'),
      kind: KIND[get(units, u, 'status')] || 'other',
      rents: [get(leases, l, 'prior_rent_amount'), current === null || current === undefined ? get(units, u, 'market_rent_monthly') : current,
        get(leases, l, 'renewal_offer_amount')].map(rent).join(' / '),
      renewal: get(leases, l, 'renewal_status') || DASH
    });
  });
  const keys = Object.keys(floors).sort((a, b) => Number(b) - Number(a) || (a < b ? 1 : -1));
  if (!keys.length) return null;
  return keys.map((f) => ({ floor: f, units: floors[f].sort((a, b) => String(a.code).localeCompare(String(b.code), undefined, { numeric: true })) }));
}

// The building's snapshot (building_kpi_snapshots) as a handful of plain statements. A figure the
// snapshot does not hold leaves its statement out; nothing is shown as zero that was not counted.
function summaryOf(snap) {
  if (!snap || !snap.rows || !snap.rows.length) return { summary: [], summaryAsOf: '', facts: [] };
  const r = snap.rows[0];
  const v = (k) => { const i = snap.columns.indexOf(k); return i > -1 ? r[i] : null; };
  const out = [];
  const cap = v('capacity'), occ = v('occupied'), unit = v('capacity_unit') || '';
  if (isNum(cap) && isNum(occ) && cap > 0) {
    out.push({ label: 'Occupancy', value: plainNumber(occ) + ' of ' + plainNumber(cap) + (unit ? ' ' + unit : ''), detail: Math.round((occ / cap) * 100) + '% occupied' });
  }
  const due = v('compliance_due'), ok = v('compliant');
  if (isNum(due) && isNum(ok)) out.push({ label: 'Compliance', value: ok + ' of ' + due + ' compliant', detail: due - ok ? (due - ok) + ' not compliant' : 'all compliant' });
  const op = v('violations_opened'), cl = v('violations_closed');
  if (isNum(op) && isNum(cl)) out.push({ label: 'Violations', value: op + ' opened · ' + cl + ' closed', detail: op - cl > 0 ? (op - cl) + ' still open' : 'none open' });
  const nb = v('ytd_noi_budget'), na = v('ytd_noi_actual');
  if (isNum(nb) && isNum(na)) {
    const gap = na - nb;
    out.push({ label: 'NOI year to date', value: money(na), detail: gap === 0 ? 'on the ' + money(nb) + ' budget' : money(Math.abs(gap)) + (gap < 0 ? ' under' : ' over') + ' the ' + money(nb) + ' budget' });
  }
  const eb = v('annual_expense_budget'), ub = v('utility_budget');
  if (isNum(eb)) out.push({ label: 'Annual budgets', value: money(eb) + ' expenses', detail: isNum(ub) ? money(ub) + ' of it utilities' : '' });
  return { summary: out, summaryAsOf: v('as_of') ? cell('as_of', v('as_of')) : '', facts: [v('property_type'), v('region')].filter(Boolean) };
}

export function shapePropertyTabs(payload) {
  if (payload && payload.loading) return { loading: true, error: '', tabs: TABS.map(([key, label]) => ({ key, label, count: 0, tables: [] })), summary: [], summaryAsOf: '', facts: [], empty: false };
  if (payload && payload.error) {
    return {
      loading: false,
      error: 'The property records could not be read — ' + plainFailure({ message: payload.error, status: payload.status }) + '.',
      tabs: TABS.map(([key, label]) => ({ key, label, count: 0, tables: [] })), summary: [], summaryAsOf: '', facts: [], empty: false
    };
  }
  const sections = (payload && payload.sections) || {};
  const byKey = entriesOf(payload);
  const refs = lookups(byKey);
  const tabs = TABS.map(([key, label]) => {
    const entries = sections[key] || [];
    const tab = {
      key, label,
      count: entries.reduce((n, e) => n + (e.unavailable ? 0 : (e.count || 0)), 0),
      tables: entries.map((e) => shapeTable(e, refs))
    };
    if (key === 'leasing') tab.stack = stackOf(byKey);
    return tab;
  });
  const sum = summaryOf(byKey.building_kpi_snapshots);
  const empty = !sum.summary.length && tabs.every((t) => t.count === 0);
  return Object.assign({ loading: false, error: '', tabs, empty }, sum);
}

export const buildingPropertyMethods = {
  async bpLoad(id) {
    const prev = (this.state.bpTree || {})[id];
    if (prev && (prev.loading || prev.ok)) return;
    this.setState((p) => ({ bpTree: Object.assign({}, p.bpTree, { [id]: { loading: true } }) }));
    try {
      const res = await energyApi.buildingProperty(id);
      this.setState((p) => ({ bpTree: Object.assign({}, p.bpTree, { [id]: res || { ok: true, sections: {} } }) }));
    } catch (e) {
      this.setState((p) => ({ bpTree: Object.assign({}, p.bpTree, { [id]: { error: (e && e.message) || String(e), status: e && e.status } }) }));
    }
  },

  bpVals() {
    const tree = this.state.bpTree || {};
    const picked = this.state.bpTab || {};
    return {
      bpFor: (b) => {
        const v = shapePropertyTabs(tree[b.id] || { loading: true });
        const selected = picked[b.id] || 'overview';
        return Object.assign(v, {
          selected,
          pick: (key) => this.setState((p) => ({ bpTab: Object.assign({}, p.bpTab, { [b.id]: key }) })),
          retry: () => this.bpLoad(b.id)
        });
      }
    };
  }
};
