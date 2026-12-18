// Close the loop on the module pages (Hoistra v2 section 6, 14 Dec 2026): a finding in risk or
// warning carries the action that resolves it, a healthy row carries none, and every action is
// asked of the orchestrator in a new session (logic/actions.js ctaVals, the prototype's).
import { test, beforeEach } from 'node:test';
import assert from 'node:assert/strict';

const mem = {};
globalThis.window = { location: { origin: 'http://test.local' }, scrollTo: () => {}, addEventListener: () => {}, removeEventListener: () => {} };
globalThis.localStorage = { getItem: (k) => (k in mem ? mem[k] : null), setItem: (k, v) => { mem[k] = String(v); }, removeItem: (k) => { delete mem[k]; } };
globalThis.fetch = () => Promise.reject(new TypeError('Failed to fetch'));
globalThis.WebSocket = class { constructor() { throw new Error('no sockets in tests'); } };

const { HoistraLogic } = await import('../src/logic/HoistraLogic.js');
const { actionAsk, isBad } = await import('../src/logic/actions.js');

let c, asked;
beforeEach(() => {
  Object.keys(mem).forEach((k) => delete mem[k]);
  c = new HoistraLogic({}); c.setState({ signedIn: true });
  asked = []; c.askNew = (q) => { asked.push(q); return true; };
});
const RISK = 'var(--st-risk)', WARN = 'var(--st-warn)', OK = 'var(--st-ok)';
const labels = (x) => (x.ctas || []).map((k) => k.label);

test('a risk or warning colour is a finding; ok and neutral are not', () => {
  assert.ok(isBad(RISK)); assert.ok(isBad(WARN));
  assert.ok(!isBad(OK)); assert.ok(!isBad('var(--color-neutral-500)')); assert.ok(!isBad(undefined));
});

test('the question names the action and the record, and the vendor once', () => {
  assert.equal(actionAsk('Escalate', 'PPM-1 · Apex Lifts', 'Apex Lifts'), 'Escalate — PPM-1 · Apex Lifts. What is needed to do this, and do it where you can.');
  assert.equal(actionAsk('Dispute invoice', 'INV-9', 'Apex Lifts'), 'Dispute invoice — INV-9 (vendor: Apex Lifts). What is needed to do this, and do it where you can.');
});

test('each module list gets the prototype\'s actions on its bad rows only', () => {
  const out = c.ctaVals({
    enRatings: [{ l: 'LL97 2030', color: RISK }, { l: 'EPC', color: OK }],
    modRows: [{ c0: 'Chiller 2', c1: 'B-101', color: WARN, rowShow: 'table-row' }, { c0: 'AHU', color: OK, rowShow: 'table-row' }, { group: 'UK', color: RISK, rowShow: 'none' }],
    mxPpm: [{ contract: 'Lifts PPM', vendor: 'Apex Lifts', color: RISK, missed: '3' }, { contract: 'Fire PPM', vendor: 'Sentinel', color: WARN, missed: '—' }, { contract: 'HVAC', vendor: 'X', color: OK, missed: '0' }],
    inspRows: [{ asset: 'Boiler', b: 'B-102', rec: 'Replace burner', recState: 'open', vendor: 'V' }, { asset: 'Pump', b: 'B-1', rec: 'None', recState: '' }, { asset: 'Fan', rec: 'Clean', recState: 'done' }],
    ccRows: [{ name: 'Tower', covColor: RISK, tags: [] }, { name: 'Annex', covColor: OK, tags: [{ label: '1 lapsed' }] }, { name: 'Park', covColor: OK, tags: [] }],
    ccVendorRows: [{ name: 'Apex', block: 'Blocked', covColor: OK }, { name: 'Bolt', block: 'Clear', covColor: WARN }, { name: 'Cora', block: 'Clear', covColor: OK }],
    buildingRows: [{ name: 'B-101', euiColor: RISK, scoreColor: OK }, { name: 'B-102', euiColor: OK, scoreColor: OK }],
    enGroups: [{ buildings: [{ name: 'B-9', eui: 'no reading', anomalies: [{ asset: 'Meter M', type: 'Weekend spike' }] }, { name: 'B-8', eui: '210 kWh/m²', anomalies: [] }] }]
  }, Object.assign({}, c.state, { view: 'module', module: 'energy' }));
  assert.deepEqual(labels(out.enRatings[0]), ['Build improvement plan', 'Create work order']);
  assert.equal(out.enRatings[1].ctaShow, 'none');
  assert.deepEqual(labels(out.modRows[0]), ['Create work order']);
  assert.equal(out.modRows[1].ctaShow, 'none'); assert.equal(out.modRows[2].ctaShow, 'none');
  assert.deepEqual(labels(out.mxPpm[0]), ['Apply SLA credit', 'Escalate']);
  assert.deepEqual(labels(out.mxPpm[1]), ['Escalate']);
  assert.equal(out.mxPpm[2].ctaShow, 'none');
  assert.deepEqual(labels(out.inspRows[0]), ['Create work order', 'Accept', 'Defer', 'Reject']);
  assert.equal(out.inspRows[1].ctaShow, 'none'); assert.equal(out.inspRows[2].ctaShow, 'none');
  assert.deepEqual(labels(out.ccRows[0]), ['Book renewals', 'Audit pack']);
  assert.deepEqual(labels(out.ccRows[1]), ['Book renewals', 'Audit pack']);
  assert.equal(out.ccRows[2].ctaShow, 'none');
  assert.deepEqual(labels(out.ccVendorRows[0]), ['Replace blocked vendor', 'Escalate']);
  assert.deepEqual(labels(out.ccVendorRows[1]), ['Request evidence from vendor']);
  assert.equal(out.ccVendorRows[2].ctaShow, 'none');
  assert.deepEqual(labels(out.buildingRows[0]), ['Create work order', 'Audit pack']);
  assert.deepEqual(labels(out.buildingRows[1]), ['Audit pack']);
  assert.deepEqual(labels(out.enGroups[0].buildings[0]), ['Connect data']);
  assert.equal(out.enGroups[0].buildings[1].ctaShow, 'none');
  assert.equal(out.enGroups[0].buildings[0].anomalies[0].woLabel, 'Work order');
  assert.deepEqual(labels(out.pageActs), ['Connect data', 'Schedule track']);
  // the first button of a row is the filled one; page actions are all outlined
  assert.equal(out.mxPpm[0].ctas[0].primary, true); assert.equal(out.mxPpm[0].ctas[1].primary, false);
  assert.ok(out.pageActs.ctas.every((k) => !k.primary));
});

test('a click asks the orchestrator and does not open the row', () => {
  const out = c.ctaVals({ mxPpm: [{ contract: 'Lifts PPM', vendor: 'Apex Lifts', color: RISK, missed: '3' }],
    enGroups: [{ buildings: [{ name: 'B-9', eui: '1', anomalies: [{ asset: 'Meter M', type: 'Weekend spike' }] }] }] }, c.state);
  let stopped = 0;
  out.mxPpm[0].ctas[1].run({ stopPropagation: () => { stopped += 1; } });
  out.enGroups[0].buildings[0].anomalies[0].wo({ stopPropagation: () => { stopped += 1; } });
  assert.equal(stopped, 2);
  assert.deepEqual(asked, [
    'What is overdue or failing for Lifts PPM · Apex Lifts, since when, and draft the escalation to the vendor.',
    'Create work order — Meter M · Weekend spike · B-9. What is needed to do this, and do it where you can.'
  ]);
});

test('Connect data opens Integrations instead of asking', () => {
  const out = c.ctaVals({}, Object.assign({}, c.state, { view: 'module', module: 'energy' }));
  out.pageActs.ctas[0].run();
  assert.equal(c.state.view, 'integ');
  assert.equal(asked.length, 0);
});

test('a vendor page: scorecard lines under target, owed accreditations, held invoice lines', () => {
  const out = c.ctaVals({ vp: { name: 'Apex Lifts',
    metrics: [{ label: 'SLA response', color: RISK }, { label: 'First-time fix', color: OK }],
    certs: [{ name: 'LOLER', status: 'Lapsed', requestShow: true }, { name: 'SafeContractor', status: 'Not on record', requestShow: false }, { name: 'ISO 9001', status: 'Expiring', requestShow: true }, { name: 'CHAS', status: 'Current' }],
    invoices: [{ ref: 'INV-1', line: 'Callout', flag: 'Rate above contract', status: 'Held' }, { ref: 'INV-2', flag: 'x', status: 'Disputed' }, { ref: 'INV-3', flag: '', status: 'Held' }] } }, Object.assign({}, c.state, { view: 'vp' }));
  assert.deepEqual(labels(out.vp.metrics[0]), ['Apply SLA credit', 'Escalate']);
  assert.equal(out.vp.metrics[1].ctaShow, 'none');
  assert.deepEqual(labels(out.vp.certs[0]), ['Replace vendor']);
  assert.deepEqual(labels(out.vp.certs[1]), ['Request evidence from vendor', 'Replace vendor']);
  assert.deepEqual(labels(out.vp.certs[2]), ['Add to calendar']);
  assert.equal(out.vp.certs[3].ctaShow, 'none');
  assert.deepEqual(labels(out.vp.invoices[0]), ['Dispute invoice']);
  assert.equal(out.vp.invoices[1].ctaShow, 'none'); assert.equal(out.vp.invoices[2].ctaShow, 'none');
  // Adding a vendor is an administrator's (Hoist vendors); nobody else is offered it.
  assert.deepEqual(labels(out.pageActs), ['Schedule track']);
  const admin = Object.assign({}, c.state, { view: 'vp', role: 'user', account: { id: 'a', role: 'admin', organization_id: 'o' } });
  assert.deepEqual(labels(c.ctaVals({}, admin).pageActs), ['Add a vendor', 'Schedule track']);
});

// 15 Dec 2026: sent to the orchestrator, "Invite a vendor" came back asking which register was
// meant and "Schedule track" was refused as an administrator action. The page buttons open the
// place that does it, or ask one concrete question.
test('Schedule track opens the track builder with the page as its source and its question', () => {
  c.ctaRun('Schedule track', 'Vendors');
  assert.equal(asked.length, 0, 'not sent to the orchestrator');
  assert.equal(c.state.reportMenu, true);
  const v = c.renderVals();
  assert.equal(v.reportSources[0].label, 'Vendors page');
  assert.equal(v.reportSources[0].on, true);
  assert.equal(v.reportPickedPage, true);
  assert.match(v.reportQuestion, /vendors are under target or blocked/);
  assert.equal(v.reportCanCreate, true);
  assert.equal(v.reportNamePh, 'Vendors track');
});

test('a track made from a page carries the page and no session', async () => {
  let posted = null;
  c.rpPostCard = async (body) => { posted = body; return { card: null, tzFellBack: false }; };
  c.rpLoad = async () => {};
  c.setState({ reportPresets: [{ key: 'weekly', label: 'Weekly' }], reportCad: 0 });
  c.ctaRun('Schedule track', 'Maintenance');
  c.setState({ reportQuestion: 'Which work orders are overdue?' });
  await c.rpCreate();
  assert.equal(posted.prompt, 'Which work orders are overdue?');
  assert.equal(posted.source_page, 'Maintenance');
  assert.equal(posted.name, 'Maintenance track');
  assert.ok(!('source_session_id' in posted));
  assert.equal(c.state.reportPageSrc, null, 'the page source goes when the builder closes');
});

test('Add a vendor opens Hoist a new vendor; Audit pack and Draft insurer note ask a concrete question', () => {
  let started = 'no';
  c.vhStart = (d) => { started = d; };
  c.ctaRun('Add a vendor', 'Vendors');
  assert.equal(started, null);
  assert.equal(asked.length, 0);
  c.ctaRun('Audit pack', 'Compliance');
  c.ctaRun('Draft insurer note', 'Compliance');
  assert.match(asked[0], /^Build the audit pack for Compliance: every certificate by building/);
  assert.match(asked[1], /^Draft a note to our insurer about Compliance, from the certificates on record/);
  assert.ok(asked.every((q) => !/What is needed to do this/.test(q)));
});

test('page actions follow the page; Home and Integrations have none', () => {
  const page = (view, module) => labels(c.ctaVals({}, Object.assign({}, c.state, { view, module })).pageActs);
  assert.deepEqual(page('cc'), ['Audit pack', 'Draft insurer note', 'Schedule track']);
  assert.deepEqual(page('buildings'), ['Audit pack', 'Schedule track']);
  assert.deepEqual(page('module', 'assets'), ['Schedule track']);
  assert.deepEqual(page('insp'), ['Schedule track']);
  assert.deepEqual(page('home'), []);
  assert.deepEqual(page('integ'), []);
});

test('the Compliance row buttons ask one concrete question each', () => {
  c.ctaRun('Book renewals', 'Aire Mill Court');
  c.ctaRun('Request evidence from vendor', 'Apex Fire', 'Apex Fire');
  c.ctaRun('Replace blocked vendor', 'Apex Fire', 'Apex Fire');
  c.ctaRun('Escalate', 'Apex Fire', 'Apex Fire');
  assert.deepEqual(asked, [
    'Which certificates at Aire Mill Court have lapsed or expire in the next 60 days, who holds each one, and draft the renewal booking to each holder.',
    'Which accreditations of Apex Fire are missing, lapsed or not verified, and draft the evidence request to them.',
    'Why is Apex Fire not eligible, which buildings and certificates does it cover, and which eligible vendors in the same trade could take over?',
    'What is overdue or failing for Apex Fire, since when, and draft the escalation to the vendor.'
  ]);
  assert.ok(asked.every((q) => !/What is needed to do this/.test(q)));
});

test('renderVals decorates the page it builds', () => {
  c.setState({ view: 'module', module: 'energy' });
  const v = c.renderVals();
  assert.deepEqual(v.pageActs.ctas.map((k) => k.label), ['Connect data', 'Schedule track']);
});
