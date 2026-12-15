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

test('the Home card opens the ledger, and the navigator lists it', () => {
  c.setState({ role: 'user' });
  const v = c.renderVals();
  assert.ok(v.navSections.some((n) => n.label === 'Value Ledger'));
  v.pvOpen();
  assert.equal(c.state.view, 'ledger');
  assert.equal(c.renderVals().isLedger, true);
  done();
});
