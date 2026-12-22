// The Value Ledger track (Hoistra v2, 14 Dec 2026): real lines by stage, only verified counts as
// delivered, nothing is verified without a finance system, and capex is never delivered.
import { test, beforeEach } from 'node:test';
import assert from 'node:assert/strict';

const mem = {};
globalThis.window = { location: { origin: 'http://test.local' }, scrollTo: () => {}, addEventListener: () => {}, removeEventListener: () => {} };
globalThis.localStorage = { getItem: (k) => (k in mem ? mem[k] : null), setItem: (k, v) => { mem[k] = String(v); }, removeItem: (k) => { delete mem[k]; } };
globalThis.fetch = () => Promise.reject(new TypeError('Failed to fetch'));
globalThis.WebSocket = class { constructor() { throw new Error('no sockets in tests'); } };

const { HoistraLogic } = await import('../src/logic/HoistraLogic.js');
const { shapeLedger, nextStep } = await import('../src/logic/ledger.js');

const line = (over) => Object.assign({ id: 'EN-1', cat: 'energy', what: 'Weekend spike', where: 'One', owner: null, evidence: { type: 'meter', ref: 'M1' }, stage: 'detected', amount: 1000, confidence: 3, basis: 'measured', at: '2026-03-10T00:00:00Z' }, over || {});
const LEDGER = { ok: true, finance_connected: false, merged_overlaps: 2, unread: [], spend_by_building: [{ building: 'One', actual: 5000 }], lines: [
  line(),
  line({ id: 'INV-1', cat: 'vendor', what: 'Labour over rate', where: 'Apex', vendor_id: 'v1', evidence: { type: 'invoice', ref: 'INV-9' }, stage: 'actioned', amount: 400 }),
  line({ id: 'INV-2', cat: 'vendor', what: 'Callout', where: 'Apex', evidence: { type: 'invoice', ref: 'INV-8' }, stage: 'realised', amount: 250 }),
  line({ id: 'INV-3', cat: 'vendor', what: 'Old credit', where: 'Apex', evidence: { type: 'invoice', ref: 'INV-7' }, stage: 'verified', amount: 100 }),
  line({ id: 'CAP-1', cat: 'capex', what: 'Repair chiller', stage: 'actioned', amount: 9000, confidence: 1, evidence: { type: 'workorder', ref: 'recommendation' } })
] };
const LL97 = { ratings: [{ id: 'r1', scheme: 'll97', months_of_data: 12, basis: 'actual', detail: { penalty_usd: 12957, building_name: 'Westpark' } }] };

test('not answered until the read answers', () => {
  assert.equal(shapeLedger(null).answered, false);
});

test('without a finance system a verified line is shown as realised, and nothing is delivered', () => {
  const L = shapeLedger(LEDGER, LL97, new Date('2026-06-15'));
  assert.equal(L.tot.verified, 0);
  assert.equal(L.tot.realised, 350, 'the realised line and the one finance cannot confirm yet');
  assert.equal(L.delivered, 0);
  assert.equal(L.tot.detected, 1000 + 10000, 'the anomaly and the LL97 penalty in pounds');
  const risk = L.lines.find((x) => x.cat === 'risk');
  assert.equal(Math.round(risk.amount), 10000);
  assert.equal(L.byMonth.length, 6, 'January to the current month');
  assert.equal(L.byMonth[2].v, 350, 'realised lines by the month they were raised');
});

test('with a finance system only verified counts, and capex never does', () => {
  const L = shapeLedger(Object.assign({}, LEDGER, { finance_connected: true, lines: LEDGER.lines.concat([line({ id: 'CAP-2', cat: 'capex', stage: 'verified', amount: 7000 })]) }), null);
  assert.equal(L.tot.verified, 7100);
  assert.equal(L.delivered, 100, 'the capex estimate is not delivered value');
});

test('the next step follows the stage', () => {
  assert.equal(nextStep({ st: 'detected', cat: 'energy', id: 'EN-1' }).label, 'Create work order');
  assert.equal(nextStep({ st: 'detected', cat: 'vendor', id: 'INV-1' }).label, 'Dispute invoice');
  assert.equal(nextStep({ st: 'detected', cat: 'vendor', id: 'VAR-1' }).label, 'Escalate');
  assert.equal(nextStep({ st: 'actioned', cat: 'vendor', id: 'INV-1' }).label, 'Chase');
  assert.equal(nextStep({ st: 'realised', cat: 'vendor', id: 'INV-1' }, false).needsFinance, true);
  assert.equal(nextStep({ st: 'verified' }), null);
});

let c;
beforeEach(() => { Object.keys(mem).forEach((k) => delete mem[k]); c = new HoistraLogic({}); c.setState({ signedIn: true }); });
const done = () => { clearInterval(c._orchTick); clearTimeout(c._tt); clearTimeout(c._homeRetry); clearTimeout(c._ccRetry); clearTimeout(c._qTimer); };

test('before the read answers the card and the page show dashes, never a figure', () => {
  const v = c.renderVals();
  assert.equal(v.pvDelivered, '—');
  assert.deepEqual(v.pvStageBar, []);
  assert.match(v.lgState, /has not been read yet/);
  done();
});

test('the page: stage cards, category chips, rows, totals and filters', () => {
  const asked = [], said = [];
  c.askNew = (q) => asked.push(q);
  c.flash = (m) => said.push(m);
  c.setState({ homeRaw: { ledger: LEDGER, ll97: LL97 } });
  let v = c.renderVals();
  assert.equal(v.pvDelivered, '£0');
  assert.equal(v.pvDetectedOpen, '£11k');
  assert.deepEqual(v.pvStageBar.map((g) => g.key), ['detected', 'actioned', 'realised']);
  assert.deepEqual(v.lgStages.map((g) => g.label + ' ' + g.total + ' ' + g.count), ['Detected £11k 2 lines', 'Actioned £9.4k 2 lines', 'Realised £350 2 lines', 'Verified £0 0 lines']);
  assert.equal(v.lgFinance, 'No finance system connected · nothing can be verified yet');
  assert.equal(v.lgConnectShow, true);
  assert.equal(v.lgDedupe, 'One saving, one line · 2 overlapping claims merged');
  assert.equal(v.lgCats.find((x) => x.key === 'hours').v, '—', 'nothing records hours saved');
  assert.equal(v.lgRows.length, 6);
  assert.equal(v.lgSumVerified, '£0');
  v.lgStages[0].pick();
  v = c.renderVals();
  assert.equal(v.lgRows.length, 2, 'the stage card filters the table');
  assert.equal(v.lgShownNote, '2 of 6 lines · detected');
  v.lgRows.find((r) => r.id === 'EN-1').next.run();
  assert.match(asked[0], /^Create work order — Weekend spike · One/);
  v.lgStages[2].pick();
  v = c.renderVals();
  v.lgRows[0].next.run();
  assert.match(said[0], /No finance system is connected/);
  v.lgRows.find((r) => r.id === 'INV-2').evOpen();
  assert.equal(c.state.view, 'vp');
  done();
});

// Mark resolved (21 Dec 2026): nothing could move an energy line to Realised, so the card read
// £0 whatever had been fixed. It is offered once a line is Actioned and never sent without a note.
const ACTED = { ok: true, finance_connected: false, unread: [], lines: [
  line(),
  line({ id: 'EN-2', what: 'Baseline drift', stage: 'actioned', amount: 700 }),
  line({ id: 'EN-3', what: 'Asset spike', stage: 'realised', amount: 300 })
] };

test('an actioned energy line can be marked resolved; a detected or realised one cannot', () => {
  c.setState({ view: 'ledger', homeRaw: { ledger: ACTED, ll97: null } });
  const rows = c.renderVals().lgRows;
  const acts = (id) => rows.find((r) => r.id === id).acts.map((a) => a.label);
  assert.deepEqual(acts('EN-2'), ['Mark resolved']);
  assert.deepEqual(acts('EN-1'), ['Acknowledge', 'Monitor', 'Mark expected']);
  assert.deepEqual(acts('EN-3'), []);
  done();
});

test('resolving asks what was done, and sends nothing until it is said', async () => {
  const sent = [];
  c.enAnomalySave = async (id, action, why) => { sent.push([id, action, why]); return { ok: true, status: 'resolved', acted_by: 'Asha Rao' }; };
  c.setState({ view: 'ledger', homeRaw: { ledger: ACTED, ll97: null } });
  c.renderVals().lgRows.find((r) => r.id === 'EN-2').acts[0].run();
  let row = c.renderVals().lgRows.find((r) => r.id === 'EN-2');
  assert.equal(row.reasonOpen, true);
  assert.match(row.reasonHint, /^What was done\?/);
  assert.equal(row.reasonLabel, 'What was done to resolve Baseline drift');
  assert.equal(await row.saveReason(), false, 'an empty note is not a resolution');
  assert.deepEqual(sent, []);
  row = c.renderVals().lgRows.find((r) => r.id === 'EN-2');
  assert.equal(row.msgBad, true);
  assert.match(row.msg, /Say what was done to resolve it/);

  row.setReason({ target: { value: '  Boiler schedule corrected  ' } });
  row = c.renderVals().lgRows.find((r) => r.id === 'EN-2');
  assert.equal(await row.saveReason(), true);
  assert.deepEqual(sent, [['2', 'resolve', 'Boiler schedule corrected']]);
  const v = c.renderVals();
  row = v.lgRows.find((r) => r.id === 'EN-2');
  assert.equal(row.stage, 'Realised');
  assert.equal(row.owner, 'Asha Rao', 'the line carries who resolved it');
  assert.equal(row.reasonOpen, false);
  assert.match(row.msg, /^Resolved\. This line is now Realised/);
  assert.deepEqual(row.acts, [], 'a resolved line takes no further decision');
  assert.deepEqual(v.lgStages.map((g) => g.label + ' ' + g.total + ' ' + g.count),
    ['Detected £1.0k 1 line', 'Actioned £0 0 lines', 'Realised £1.0k 2 lines', 'Verified £0 0 lines']);
  done();
});

test('a resolution the service refuses is not shown as made', async () => {
  c.enAnomalySave = async () => { throw new Error('already_settled'); };
  c.setState({ view: 'ledger', homeRaw: { ledger: ACTED, ll97: null }, lgReasonFor: 'EN-2', lgReasonMode: 'resolve', lgReason: 'Fixed' });
  assert.equal(await c.renderVals().lgRows.find((r) => r.id === 'EN-2').saveReason(), false);
  const row = c.renderVals().lgRows.find((r) => r.id === 'EN-2');
  assert.equal(row.stage, 'Actioned');
  assert.equal(row.msg, 'Not saved — already_settled');
  done();
});

test('the reason box still asks why when the line is being marked expected', () => {
  c.setState({ view: 'ledger', homeRaw: { ledger: ACTED, ll97: null } });
  c.renderVals().lgRows.find((r) => r.id === 'EN-1').acts[2].run();
  const row = c.renderVals().lgRows.find((r) => r.id === 'EN-1');
  assert.match(row.reasonHint, /^Why is this expected\?/);
  assert.equal(row.reasonLabel, 'Reason Weekend spike is expected');
  done();
});

// A risk a person records (21 Dec 2026): nothing computes a penalty avoided, so Penalties · insurance
// had nothing but the LL97 exposure. The form asks for the figure and where it comes from.
const { opsApi } = await import('../src/api/opsIntelligence.js');
const RISKY = { ok: true, finance_connected: false, unread: [], lines: [
  line({ id: 'RSK-9', cat: 'risk', what: 'LOLER lapse avoided', where: 'Bishopsgate Tower', evidence: { type: 'certificate', ref: 'LOLER-4471-26' }, stage: 'detected', amount: 85000, confidence: 2, basis: "insurer's stated exposure" }),
  line({ id: 'RSK-8', cat: 'risk', what: 'Old risk', evidence: { type: 'certificate', ref: 'X' }, stage: 'realised', amount: 500, confidence: 2 })
] };

test('a risk line sits under Penalties · insurance and opens the compliance register', () => {
  c.setState({ view: 'ledger', homeRaw: { ledger: RISKY, ll97: null } });
  const v = c.renderVals();
  const row = v.lgRows.find((r) => r.id === 'RSK-9');
  assert.equal(row.cat, 'Penalties · insurance');
  assert.equal(row.conf, 'Medium', 'a stated figure is never High');
  assert.equal(row.ev, 'LOLER-4471-26');
  assert.equal(v.lgCats.find((x) => x.key === 'risk').v, '£86k');
  assert.deepEqual(row.acts.map((a) => a.label), ['Mark removed']);
  assert.deepEqual(v.lgRows.find((r) => r.id === 'RSK-8').acts, [], 'a removed risk takes no further decision');
  row.evOpen();
  assert.equal(c.state.view, 'cc');
  done();
});

test('Mark removed needs what removed it, then saves on the risk line and the line is Realised', async () => {
  const sent = [];
  const was = opsApi.decideRiskLine;
  opsApi.decideRiskLine = async (id, to, note) => { sent.push([id, to, note]); return { ok: true, status: 'realised', decided_by: 'Asha Rao' }; };
  try {
    c.homeLoad = () => {};
    c.setState({ view: 'ledger', homeRaw: { ledger: RISKY, ll97: null } });
    const row = () => c.renderVals().lgRows.find((r) => r.id === 'RSK-9');
    row().acts[0].run();
    assert.match(row().reasonHint, /^What removed the risk\?/);
    assert.equal(await row().saveReason(), false);
    assert.deepEqual(sent, []);
    assert.match(row().msg, /Say what removed the risk/);
    row().setReason({ target: { value: 'Certificate renewed' } });
    assert.equal(await row().saveReason(), true);
    assert.deepEqual(sent, [['9', 'realised', 'Certificate renewed']]);
    assert.equal(row().stage, 'Realised');
    assert.equal(row().owner, 'Asha Rao');
    assert.match(row().msg, /^Recorded\. The risk is removed/);
  } finally { opsApi.decideRiskLine = was; done(); }
});

test('recording a risk: every part is asked for, and an amount with no basis is not sent', async () => {
  const sent = [], said = [];
  const was = opsApi.recordRiskLine;
  opsApi.recordRiskLine = async (body) => { sent.push(body); return { ok: true, status: body.removed ? 'realised' : 'detected' }; };
  try {
    let reloads = 0;
    c.homeLoad = () => { reloads += 1; };
    c.flash = (m) => said.push(m);
    c.scopeAllBuildings = () => [{ id: 'b2', name: 'Zeta House' }, { id: 'b1', name: 'Bishopsgate Tower' }];
    c.setState({ view: 'ledger', homeRaw: { ledger: RISKY, ll97: null } });
    assert.equal(c.renderVals().lgRisk, null);
    c.renderVals().lgRiskStart();
    const form = () => c.renderVals().lgRisk;
    assert.deepEqual(form().buildings.map((b) => b.name), ['Bishopsgate Tower', 'Zeta House']);
    const fill = (key, value) => form().set(key)({ target: key === 'removed' ? { checked: value } : { value } });
    const refused = async (re) => { assert.equal(await form().save(), false); assert.match(form().msg, re); assert.equal(form().msgBad, true); };
    await refused(/Say what the risk is/);
    fill('title', 'LOLER lapse avoided on Lift Asset-4471');
    await refused(/Choose the building/);
    fill('building', 'b1');
    await refused(/amount at risk/);
    fill('amount', '£85,000');
    await refused(/where the figure comes from/);
    fill('basis', "Insurer's stated exposure");
    fill('removed', true);
    await refused(/what removed the risk/);
    assert.deepEqual(sent, [], 'nothing was sent while a part was missing');
    fill('note', 'Certificate renewed');
    fill('ref', ' LOLER-4471-26 ');
    assert.equal(await form().save(), true);
    assert.deepEqual(sent, [{ building_id: 'b1', title: 'LOLER lapse avoided on Lift Asset-4471', amount_gbp: 85000,
      basis: "Insurer's stated exposure", evidence_ref: 'LOLER-4471-26', removed: true, outcome_note: 'Certificate renewed' }]);
    assert.equal(c.renderVals().lgRisk, null, 'the form closes');
    assert.equal(reloads, 1, 'the ledger is read again');
    assert.match(said[0], /^Recorded\. The line is Realised under Penalties · insurance/);
  } finally { opsApi.recordRiskLine = was; done(); }
});

test('a risk the service refuses stays on the form with what it said', async () => {
  const was = opsApi.recordRiskLine;
  opsApi.recordRiskLine = async () => { throw new Error('That building is not one of this company\'s.'); };
  try {
    c.setState({ view: 'ledger', homeRaw: { ledger: RISKY, ll97: null },
      lgRisk: { title: 'T', building: 'b1', ref: '', amount: '10', basis: 'B', removed: false, note: '' } });
    assert.equal(await c.renderVals().lgRisk.save(), false);
    assert.equal(c.renderVals().lgRisk.msg, "Not saved — That building is not one of this company's.");
    assert.equal(c.renderVals().lgRisk.f.title, 'T', 'what was typed is kept');
  } finally { opsApi.recordRiskLine = was; done(); }
});

test('the two risk calls go to the value routes with the body the service reads', async () => {
  const seen = [];
  const was = globalThis.fetch;
  globalThis.fetch = async (url, opts) => {
    seen.push({ path: new URL(url).pathname, method: opts.method, body: JSON.parse(opts.body) });
    return { ok: true, status: 200, headers: { get: () => null }, text: async () => JSON.stringify({ ok: true }) };
  };
  try {
    await opsApi.recordRiskLine({ building_id: 'b1', title: 'T', amount_gbp: 5, basis: 'B', evidence_ref: null, removed: false, outcome_note: null });
    await opsApi.decideRiskLine('abc', 'realised', 'Renewed');
  } finally { globalThis.fetch = was; done(); }
  assert.deepEqual(seen.map((x) => x.method + ' ' + x.path), [
    'POST /backend/ops-intelligence/api/value/risk-lines',
    'POST /backend/ops-intelligence/api/value/risk-lines/abc/decide']);
  assert.equal(seen[0].body.basis, 'B');
  assert.deepEqual(seen[1].body, { to: 'realised', note: 'Renewed' });
});

test('the Home card opens the ledger, and the navigator lists it', () => {
  c.setState({ role: 'user' });
  const v = c.renderVals();
  assert.ok(v.navSections.some((n) => n.label === 'Value Ledger'));
  v.pvOpen();
  assert.equal(c.state.view, 'ledger');
  assert.equal(c.renderVals().isLedger, true);
  done();
});
