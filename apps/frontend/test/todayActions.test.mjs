// Close the loop (Hoistra v2 section 6, 14 Dec 2026): every decision owed carries its action,
// the Home strip and the Today page list them action first, and the action is asked of the
// orchestrator. Also: the navigator's session categories are the spaces.
import { test, beforeEach } from 'node:test';
import assert from 'node:assert/strict';

const mem = {};
globalThis.window = { location: { origin: 'http://test.local' }, scrollTo: () => {}, addEventListener: () => {}, removeEventListener: () => {} };
globalThis.localStorage = { getItem: (k) => (k in mem ? mem[k] : null), setItem: (k, v) => { mem[k] = String(v); }, removeItem: (k) => { delete mem[k]; } };
globalThis.fetch = () => Promise.reject(new TypeError('Failed to fetch'));
globalThis.WebSocket = class { constructor() { throw new Error('no sockets in tests'); } };

const { HoistraLogic } = await import('../src/logic/HoistraLogic.js');
const { actionOf } = await import('../src/logic/today.js');

const approval = (over) => Object.assign({ id: 'a1', item_type: 'certificate_lapsed', summary: 'FRA lapsed — Bishopsgate Tower', severity: 'critical', source_feature: 'A', created_at: '2026-09-24T10:00:00Z', payload: {} }, over || {});
const anomaly = { id: 'n1', anomaly_type: 'weekend_spike', status: 'open', detected_at: '2026-09-25T02:00:00Z', metric_pct: 303, financial_gbp: 38400, meter_id: 'MPAN-1' };

let c;
beforeEach(() => { Object.keys(mem).forEach((k) => delete mem[k]); c = new HoistraLogic({}); c.setState({ signedIn: true }); });
const done = () => { clearInterval(c._orchTick); clearTimeout(c._tt); clearTimeout(c._homeRetry); clearTimeout(c._ccRetry); clearTimeout(c._qTimer); };

test('each kind of finding names the action that resolves it', () => {
  assert.equal(actionOf({ kind: 'anomaly', title: 'Weekend spike — meter M' }).cta, 'Create work order');
  assert.equal(actionOf({ kind: 'approval', module: 'Compliance', title: 'FRA lapsed', item: { item_type: 'certificate_lapsed' } }).cta, 'Book renewal');
  assert.equal(actionOf({ kind: 'approval', module: 'Compliance', title: 'Vendor blocked — Apex Lifts' }).cta, 'Replace blocked vendor');
  assert.equal(actionOf({ kind: 'approval', module: 'Vendors', title: 'Invoice INV-1 — lines flagged', item: { item_type: 'invoice_flag' } }).cta, 'Dispute invoice');
  assert.equal(actionOf({ kind: 'decision', title: 'WO-1 — Chiller', d: { state: 'To raise' } }).cta, 'Create work order');
  assert.equal(actionOf({ kind: 'decision', title: 'WO-1 — Chiller', d: { state: 'Blocked' } }).cta, 'Escalate');
  const a = actionOf({ kind: 'anomaly', title: 'Weekend spike — meter M', meta: 'Detected 25 Sep' });
  assert.equal(a.act, 'Raise a work order to investigate Weekend spike — meter M');
  assert.match(a.ask, /^Create work order — Weekend spike — meter M \(Detected 25 Sep\)/);
});

test('the strip and the Today page list the queue, action first, and share the done tick', () => {
  const asked = [];
  c.askNew = (q) => asked.push(q);
  c.setState({ homeRaw: { approvals: { items: [approval()] }, anomalies: { anomalies: [anomaly] } } });
  let v = c.renderVals();
  assert.equal(v.upShow, true);
  assert.equal(v.upCount, '2');
  assert.equal(v.upHead, 'things to do today');
  assert.equal(v.todayHeadline, '2 things to do today');
  assert.equal(v.todayActs[0].cta, 'Book renewal', 'the P1 first');
  assert.equal(v.todayActs[0].act, 'Book the renewal: FRA lapsed — Bishopsgate Tower');
  assert.equal(v.up.key, v.todayActs[0].key);
  v.todayActs[0].run();
  assert.match(asked[0], /^Book renewal — FRA lapsed/);
  v.upDone();
  v = c.renderVals();
  assert.equal(v.todayActs[0].done, true, 'ticked on the strip, ticked on the page');
  assert.equal(v.todayDoneN, '1');
  assert.equal(v.todayPct, '50%');
  assert.equal(v.up.key, v.todayActs[1].key, 'the strip moves on to the next');
  v.todayGo();
  assert.equal(c.state.view, 'today');
  assert.equal(c.renderVals().isToday, true);
  assert.equal(c.renderVals().isHome, false);
  done();
});

test('a drawer card carries its action, asked of the orchestrator', () => {
  const asked = [];
  c.askNew = (q) => asked.push(q);
  c.setState({ homeRaw: { approvals: { items: [approval()] } }, queueOpen: true });
  const card = c.renderVals().queueItems[0];
  assert.equal(card.cta, 'Book renewal');
  card.run();
  assert.equal(c.state.queueOpen, false);
  assert.equal(asked.length, 1);
  done();
});

test('nothing to do: no strip', () => {
  assert.equal(c.renderVals().upShow, false);
  done();
});

test('the navigator\'s session categories are the spaces: chips count, a tag files', () => {
  c.setState({ account: { id: 'u', email: 'me@x.y' }, sessions: [
    { id: 's1', kind: 'chat', title: 'Why did the meter spike?', domain: 'Energy', owner: 'me@x.y', at: 2, turns: [] },
    { id: 's2', kind: 'chat', title: 'Hello', domain: 'Orchestrator', owner: 'me@x.y', at: 1, turns: [] }
  ] });
  let v = c.renderVals();
  assert.equal(v.navSessChips[0].label, 'All');
  assert.equal(v.navSessChips[0].n, 2);
  const energy = v.navSessChips.find((ch) => ch.label === 'Energy');
  assert.equal(energy.n, 1);
  assert.equal(v.navSessions.find((q) => q.id === 's1').cat, 'Energy');
  assert.equal(v.navSessions.find((q) => q.id === 's2').cat, 'Unsorted');
  energy.pick();
  v = c.renderVals();
  assert.deepEqual(v.navSessions.map((q) => q.id), ['s1'], 'the chip filters the list');
  assert.equal(v.navSessionsMore, 'All sessions · 2');
  done();
});
