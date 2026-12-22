// Acknowledge / Monitor / Mark expected on a live energy anomaly (14 Dec 2026): each saves the
// decision on the anomaly through POST /api/energy/anomalies/{id}/act — the status the Value
// Ledger reads to count the line as actioned. Before, the drawer said "recorded" and sent nothing.
import { test, beforeEach } from 'node:test';
import assert from 'node:assert/strict';

const mem = {};
globalThis.window = { location: { origin: 'http://test.local' }, scrollTo: () => {}, addEventListener: () => {}, removeEventListener: () => {} };
globalThis.localStorage = { getItem: (k) => (k in mem ? mem[k] : null), setItem: (k, v) => { mem[k] = String(v); }, removeItem: (k) => { delete mem[k]; } };
globalThis.WebSocket = class { constructor() { throw new Error('no sockets in tests'); } };

let posts, reply, served = null;
const json = (body) => ({ ok: true, status: 200, headers: { get: () => null }, text: async () => JSON.stringify(body) });
globalThis.fetch = async (url, opts) => {
  const u = new URL(url);
  if (opts && opts.method === 'POST' && /\/api\/energy\/anomalies\/[^/]+\/act$/.test(u.pathname)) {
    posts.push({ path: u.pathname, body: JSON.parse(opts.body) });
    const r = reply();
    // As the server does: a saved decision is what the ledger reads on its next read.
    if (r.body && r.body.ok && served) {
      const id = 'EN-' + u.pathname.split('/').slice(-2)[0];
      // A resolution is read as Realised, every other decision as Actioned (value_lines.py).
      const to = posts[posts.length - 1].body.action === 'resolve' ? 'realised' : 'actioned';
      served = Object.assign({}, served, { lines: served.lines.map((l) => l.id === id ? Object.assign({}, l, { stage: to }) : l) });
    }
    return { ok: r.status === 200, status: r.status, headers: { get: () => null }, text: async () => JSON.stringify(r.body) };
  }
  if (/\/api\/value\/ledger$/.test(u.pathname) && served) return json(served);
  return { ok: true, status: 200, headers: { get: () => null }, text: async () => JSON.stringify({ ok: true, anomalies: [], meters: [], items: [], count: 0 }) };
};

const { HoistraLogic } = await import('../src/logic/HoistraLogic.js');

const anomaly = { live: true, id: 'an-1', type: 'Baseline drift', asset: 'Meter 1200012345678', building: 'Lothian Arc', status: 'New', impact: '£3.3m', tone: 'risk', days: 4 };
let c;
const settle = () => new Promise((r) => setTimeout(r, 30));
const act = (label) => c.renderVals().detailActions.find((a) => a.label === label);
beforeEach(() => {
  served = null; posts = []; reply = () => ({ status: 200, body: { ok: true, anomaly_id: 'an-1', status: 'acknowledged', pm_action: 'acknowledge' } });
  c = new HoistraLogic({}); c.setState({ signedIn: true, detail: c.anomalyDetail(anomaly) });
});
const done = () => { clearTimeout(c._enRetry); clearTimeout(c._homeRetry); clearTimeout(c._homeRefresh); clearTimeout(c._tt); clearTimeout(c._qTimer); clearTimeout(c._ccRetry); };

test('an open anomaly offers Acknowledge, Monitor and Mark expected', () => {
  assert.deepEqual(c.renderVals().detailActions.map((a) => a.label), ['Inspect now', 'Acknowledge', 'Monitor', 'Mark expected']);
  done();
});

test('Acknowledge saves on the anomaly and says so only after the service answers', async () => {
  await act('Acknowledge').click(); await settle();
  assert.deepEqual(posts, [{ path: '/backend/ops-intelligence/api/energy/anomalies/an-1/act', body: { action: 'acknowledge', reason: null } }]);
  const v = c.renderVals();
  // the ledger was not read: nothing is said about it
  assert.equal(v.anActMsg, 'Acknowledged.');
  assert.equal(c.state.detail.fields.find((f) => f.l === 'Status').v, 'Acknowledged');
  // acted on: the three are not offered again
  assert.deepEqual(v.detailActions.map((a) => a.label), ['Inspect now']);
  done();
});

test('the message says whether the Value Ledger moves: only a finding that is one of its lines does', async () => {
  c.setState({ homeRaw: { ledger: { lines: [{ id: 'EN-an-1' }] } } });
  await act('Acknowledge').click(); await settle();
  assert.equal(c.renderVals().anActMsg, 'Acknowledged. Its Value Ledger line moves to Actioned.');
  done();
  c = new HoistraLogic({}); c.setState({ signedIn: true, detail: c.anomalyDetail(anomaly), homeRaw: { ledger: { lines: [{ id: 'EN-other' }] } } });
  await act('Acknowledge').click(); await settle();
  assert.match(c.renderVals().anActMsg, /^Acknowledged\. The Value Ledger does not change: it lists each meter once, by its largest finding/);
  done();
});

test('Monitor sends monitor', async () => {
  reply = () => ({ status: 200, body: { ok: true, status: 'monitoring', pm_action: 'monitor' } });
  await act('Monitor').click(); await settle();
  assert.equal(posts[0].body.action, 'monitor');
  assert.match(c.renderVals().anActMsg, /^Put on monitoring/);
  done();
});

test('Mark expected asks for a reason first and sends nothing without one', async () => {
  act('Mark expected').click();
  let v = c.renderVals();
  assert.equal(v.anReasonShow, true);
  await v.anReasonSave(); await settle();
  assert.equal(posts.length, 0);
  assert.match(c.renderVals().anActMsg, /^Say why/);
  c.renderVals().setAnReason({ target: { value: 'Tenant fit-out raises the load' } });
  reply = () => ({ status: 200, body: { ok: true, status: 'expected', pm_action: 'mark_expected' } });
  await c.renderVals().anReasonSave(); await settle();
  assert.deepEqual(posts[0].body, { action: 'mark_expected', reason: 'Tenant fit-out raises the load' });
  v = c.renderVals();
  assert.equal(v.anReasonShow, false);
  assert.match(v.anActMsg, /^Marked expected/);
  done();
});

test('a refusal is said, and nothing claims it was recorded', async () => {
  reply = () => ({ status: 200, body: { ok: false, error: 'not_found' } });
  await act('Acknowledge').click(); await settle();
  assert.match(c.renderVals().anActMsg, /^Not saved — not_found/);
  assert.equal(c.state.detail.fields.find((f) => f.l === 'Status').v, 'New');
  done();
});

// ── the same three on the Value Ledger's own energy lines ──
const ledger = { ok: true, finance_connected: false, unread: [], lines: [
  { id: 'EN-an-1', cat: 'energy', what: 'Baseline drift — meter 1200012345678', where: 'Lothian Arc', evidence: { type: 'meter', ref: '1200012345678' }, stage: 'detected', amount: 18400, confidence: 3, basis: 'measured excess', at: '2026-12-01T09:00:00Z' },
  { id: 'EN-an-2', cat: 'energy', what: 'Peak demand', where: 'Bishopsgate Tower', evidence: { type: 'meter', ref: 'M2' }, stage: 'actioned', amount: 900, confidence: 3, basis: 'measured excess', at: '2026-12-01T09:00:00Z' },
  { id: 'INV-1', cat: 'vendor', what: 'Labour over rate', where: 'Apex', evidence: { type: 'invoice', ref: 'INV-2847' }, stage: 'detected', amount: 4200, confidence: 3, basis: 'billed over the contracted rate', at: '2026-12-01T09:00:00Z' }] };
const row = (id) => c.renderVals().lgRows.find((r) => r.id === id);
const onLedger = () => { served = ledger; c = new HoistraLogic({}); c.setState({ signedIn: true, view: 'ledger', homeRaw: { ledger } }); };

test('a detected energy line offers the three; an actioned one offers Mark resolved; an invoice line neither', () => {
  done(); onLedger();
  assert.deepEqual(row('EN-an-1').acts.map((a) => a.label), ['Acknowledge', 'Monitor', 'Mark expected']);
  assert.deepEqual(row('EN-an-2').acts.map((a) => a.label), ['Mark resolved']);
  assert.deepEqual(row('INV-1').acts, []);
  done();
});

test('Acknowledge on a ledger line saves on its own anomaly and the line becomes Actioned', async () => {
  done(); onLedger();
  await row('EN-an-1').acts[0].run(); await settle();
  assert.deepEqual(posts[0], { path: '/backend/ops-intelligence/api/energy/anomalies/an-1/act', body: { action: 'acknowledge', reason: null } });
  const r = row('EN-an-1');
  assert.equal(r.stage, 'Actioned');
  assert.equal(r.msg, 'Acknowledged. This line is now Actioned.');
  assert.deepEqual(r.acts.map((a) => a.label), ['Mark resolved'], 'what is left to record is the outcome');
  done();
});

// 21 Dec 2026: nothing could move an energy line past Actioned. The note is what the service is sent.
test('Mark resolved on an actioned line sends resolve with what was done, and the line is Realised', async () => {
  done(); onLedger();
  row('EN-an-2').acts[0].run();
  assert.equal(await row('EN-an-2').saveReason(), false, 'nothing is sent without a note');
  assert.equal(posts.length, 0);
  row('EN-an-2').setReason({ target: { value: 'Boiler schedule corrected' } });
  await row('EN-an-2').saveReason(); await settle();
  assert.deepEqual(posts[0], { path: '/backend/ops-intelligence/api/energy/anomalies/an-2/act', body: { action: 'resolve', reason: 'Boiler schedule corrected' } });
  const r = row('EN-an-2');
  assert.equal(r.stage, 'Realised');
  assert.match(r.msg, /^Resolved\. This line is now Realised/);
  assert.deepEqual(r.acts, []);
  done();
});

test('Mark expected on a ledger line needs its reason; a refusal leaves the line Detected', async () => {
  done(); onLedger();
  row('EN-an-1').acts[2].run();
  assert.equal(row('EN-an-1').reasonOpen, true);
  await row('EN-an-1').saveReason(); await settle();
  assert.equal(posts.length, 0);
  assert.equal(row('EN-an-1').msgBad, true);
  row('EN-an-1').setReason({ target: { value: 'Fit-out' } });
  reply = () => ({ status: 200, body: { ok: false, error: 'not_found' } });
  await row('EN-an-1').saveReason(); await settle();
  assert.deepEqual(posts[0].body, { action: 'mark_expected', reason: 'Fit-out' });
  assert.equal(row('EN-an-1').stage, 'Detected');
  assert.match(row('EN-an-1').msg, /^Not saved — not_found/);
  done();
});

// ── invoice lines on the Value Ledger: the decision is saved on the invoice's verification ──
const invLedger = { ok: true, finance_connected: false, unread: [], lines: [
  { id: 'INV-l1', cat: 'vendor', what: 'Labour over rate', where: 'Apex', verification_id: 'ver-1', line_key: 'L1', evidence: { type: 'invoice', ref: 'INV-2847' }, stage: 'detected', amount: 4200, confidence: 3, basis: 'billed over the contracted rate', at: '2026-12-01T09:00:00Z' },
  { id: 'INV-l2', cat: 'vendor', what: 'Callout twice', where: 'Meridian', verification_id: 'ver-2', line_key: '2', evidence: { type: 'invoice', ref: 'INV-2811' }, stage: 'actioned', amount: 2100, confidence: 3, basis: 'dispute raised', at: '2026-12-01T09:00:00Z' },
  { id: 'INV-l3', cat: 'vendor', what: 'No key', where: 'Bolt', evidence: { type: 'invoice', ref: 'INV-1' }, stage: 'detected', amount: 50, confidence: 3, basis: 'x', at: '2026-12-01T09:00:00Z' },
  { id: 'VAR-1', cat: 'vendor', what: 'Work cost over its estimate', where: 'Apex', evidence: { type: 'workorder', ref: 'variance' }, stage: 'detected', amount: 900, confidence: 2, basis: 'x', at: '2026-12-01T09:00:00Z' }] };
let decided;
const realFetch = globalThis.fetch;
const onInvoices = (answer) => {
  decided = [];
  let srv = invLedger;
  globalThis.fetch = async (url, opts) => {
    const u = new URL(url);
    if (opts && opts.method === 'POST' && /\/lines\/decide$/.test(u.pathname)) {
      const body = JSON.parse(opts.body);
      decided.push({ path: u.pathname, body: body });
      const out = answer || { ok: true, decision: body.decision };
      // As the server reads it next time: disputed is actioned, rejected realised, approved gone.
      if (out.ok) {
        const ver = u.pathname.split('/').slice(-3)[0];
        const to = { challenge: 'actioned', reject: 'realised', approve: null }[body.decision];
        srv = Object.assign({}, srv, { lines: srv.lines
          .filter((l) => !(l.verification_id === ver && to === null))
          .map((l) => l.verification_id === ver ? Object.assign({}, l, { stage: to }) : l) });
      }
      return json(out);
    }
    if (/\/api\/value\/ledger$/.test(u.pathname)) return json(srv);
    return realFetch(url, opts);
  };
  c = new HoistraLogic({}); c.setState({ signedIn: true, view: 'ledger', homeRaw: { ledger: invLedger } });
};

test('an invoice line offers dispute, reject and approve; once disputed, reject and approve; without its keys, none', () => {
  done(); onInvoices();
  assert.deepEqual(row('INV-l1').acts.map((a) => a.label), ['Mark disputed', 'Mark rejected', 'Approve as charged']);
  assert.deepEqual(row('INV-l2').acts.map((a) => a.label), ['Mark rejected', 'Approve as charged']);
  assert.deepEqual(row('INV-l3').acts, []);
  assert.deepEqual(row('VAR-1').acts, []);
  done(); globalThis.fetch = realFetch;
});

test('Mark disputed saves challenge on the line and the line is Actioned; rejected is Realised', async () => {
  done(); onInvoices();
  await row('INV-l1').acts[0].run(); await settle();
  assert.deepEqual(decided[0], { path: '/backend/ops-intelligence/api/contract-performance/invoices/ver-1/lines/decide', body: { line_id: 'L1', decision: 'challenge', pm_notes: null } });
  assert.equal(c.ledgerModel().lines.find((x) => x.id === 'INV-l1').st, 'actioned');
  assert.equal(row('INV-l1').msg, 'Disputed. This line is now Actioned.');
  await row('INV-l2').acts[0].run(); await settle();
  assert.equal(decided[1].body.decision, 'reject');
  assert.equal(c.ledgerModel().lines.find((x) => x.id === 'INV-l2').st, 'realised');
  done(); globalThis.fetch = realFetch;
});

test('Approve as charged takes the line off the ledger; a refusal changes nothing', async () => {
  done(); onInvoices();
  await row('INV-l1').acts[2].run(); await settle();
  assert.equal(decided[0].body.decision, 'approve');
  assert.equal(row('INV-l1'), undefined);
  assert.match(c.state.toast, /^Approved as charged/);
  done(); globalThis.fetch = realFetch;
  onInvoices({ ok: false, error: 'line_not_found' });
  await row('INV-l1').acts[1].run(); await settle();
  assert.equal(row('INV-l1').stage, 'Detected');
  assert.match(row('INV-l1').msg, /^Not saved — line_not_found/);
  done(); globalThis.fetch = realFetch;
});
