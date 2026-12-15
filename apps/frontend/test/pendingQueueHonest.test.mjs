// The Pending pill and the Decision queue tell the truth (Hussain, 17 Nov 2026, from the UI
// audit: "The Pending pill can't be acted on … solve all this").
//
//   · Until a read answers there is no number and no card: the pill says "—" and the drawer says
//     it is reading, or that the queue could not be read, with Retry. Seed cards (LOLER, Gas Safe…)
//     read as the company's own and are gone.
//   · The pill says how many are urgent, and is loud only when something is.
//     (14 Dec 2026: the pill is now Critical — the P1 decisions, oldest first, at most 10 — and
//     loud whenever a P1 waits. P1 is the platform's one definition: critical, urgent, emergency,
//     highest, p1, 1.)
//   · A card can be opened or snoozed for a day; a snoozed card leaves the count, so the pill can
//     be cleared. Snoozing is this browser's own, and says so.
//   · The Runs / Notify settings sit behind a settings button, not above the first decision.
import { test, beforeEach } from 'node:test';
import assert from 'node:assert/strict';

const mem = {};
globalThis.window = { location: { origin: 'http://test.local' }, scrollTo: () => {}, addEventListener: () => {}, removeEventListener: () => {} };
globalThis.localStorage = { getItem: (k) => (k in mem ? mem[k] : null), setItem: (k, v) => { mem[k] = String(v); }, removeItem: (k) => { delete mem[k]; } };
globalThis.fetch = () => Promise.reject(new TypeError('Failed to fetch'));
globalThis.WebSocket = class { constructor() { throw new Error('no sockets in tests'); } };

const { HoistraLogic } = await import('../src/logic/HoistraLogic.js');
const { queueBadge, loadQueueSnoozes } = await import('../src/logic/queueLive.js');

const approval = (over) => Object.assign({
  id: 'a1', item_type: 'invoice_flag_high_value', summary: 'Invoice INV-2847 — 2 of 12 lines flagged',
  severity: 'high', source_feature: 'B', created_at: '2026-09-24T10:00:00Z', payload: { line: { delta_gbp: 230.25 } }
}, over || {});
const lapsed = approval({ id: 'a2', item_type: 'certificate_lapsed', summary: 'FRA lapsed — Bishopsgate Tower', severity: 'critical', source_feature: 'A' });
const anomaly = { id: 'n1', anomaly_type: 'weekend_spike', status: 'open', detected_at: '2026-09-25T02:00:00Z', metric_pct: 303, financial_gbp: 38400, meter_id: 'MPAN-1' };

let c;
beforeEach(() => { Object.keys(mem).forEach((k) => delete mem[k]); c = new HoistraLogic({}); });
const cleanup = () => { clearInterval(c._orchTick); clearTimeout(c._tt); clearTimeout(c._homeRetry); clearTimeout(c._ccRetry); clearTimeout(c._qTimer); };
const live = (items, extra) => c.setState(Object.assign({ homeRaw: { approvals: { items: items }, anomalies: { anomalies: [anomaly] } } }, extra || {}));

// ── before any read answers ──────────────────────────────────────────────

test('before a read answers there is no seed card and no number', () => {
  const v = c.renderVals();
  assert.deepEqual(v.queueItems, [], 'no sample LOLER / Gas Safe cards');
  assert.deepEqual(v.queuePreview, []);
  assert.equal(v.queueCount, null);
  assert.equal(v.queueBadgeText, '— Critical');
  assert.equal(v.queueBadgeHot, false, 'nothing known is urgent, so the pill is not loud');
  assert.equal(v.owedN, '—', 'Decisions owed has no number before the queue is read');
  cleanup();
});

test('the drawer says it is reading, then that it could not read, with Retry', () => {
  c.setState({ homeLoading: true });
  let v = c.renderVals();
  assert.equal(v.queueStateShow, 'block');
  assert.match(v.queueStateText, /Reading/);
  assert.equal(v.queueRetryShow, 'none');

  c.setState({ homeLoading: false, homeError: 'HTTP 503' });
  v = c.renderVals();
  assert.equal(v.queueStateShow, 'block');
  assert.match(v.queueStateText, /could not be read/i);
  assert.doesNotMatch(v.queueStateText, /503/, 'no HTTP code in the sentence');
  assert.equal(v.queueRetryShow, 'inline-flex');
  assert.equal(typeof v.queueRetry, 'function');
  assert.equal(v.queueEmptyShow, 'none', '"nothing is waiting" is never said about a queue that was not read');
  cleanup();
});

// ── Critical: the P1 decisions, oldest first, at most 10 (Home restructure, 14 Dec 2026) ───
// The pill was "N Pending", then "N urgent"; it is now "N Critical" — the P1s — and Home's
// "Decisions owed to you" counts every open decision, P1 or not.

test('Critical is the P1s; the pill counts them; Decisions owed counts them all', () => {
  live([approval(), lapsed]);   // a high invoice (P2), a critical lapse (P1), an anomaly (P3)
  const v = c.renderVals();
  assert.equal(v.queueTitle, 'Critical');
  assert.equal(v.queueItems.length, 1, 'only the P1');
  assert.match(v.queueItems[0].title, /FRA lapsed/);
  assert.equal(v.queueItems[0].priority, 'P1');
  assert.equal(v.queueBadgeText, '1 Critical');
  assert.equal(v.queueBadgeHot, true, 'a P1 is waiting');
  assert.equal(v.queueCount, 1);
  assert.equal(v.queueListLabel, 'P1 · 1');
  assert.equal(v.queueHeadLine, '1 P1 · 3 decisions owed in all');
  assert.equal(v.owedN, '3');
  assert.equal(v.queueSwitchShow, 'inline-flex', 'two more are owed outside Critical');
  assert.equal(v.queueSwitchLabel, 'All 3 decisions owed');
  const all = v.queueFilterOpts.find((f) => f.label === 'All');
  assert.equal(all.n, '1', 'the chips count the cards on screen');
  cleanup();
});

test('Critical stops at ten P1s, oldest first; a P2 never enters it; Decisions owed opens the rest', () => {
  const many = Array.from({ length: 12 }, (_, i) => approval({
    id: 'w' + i, summary: 'Invoice ' + i, severity: 'critical',
    created_at: '2026-09-' + String(10 + i).padStart(2, '0') + 'T10:00:00Z'
  }));
  const older = approval({ id: 'old', summary: 'Old but high', severity: 'high', created_at: '2026-08-01T10:00:00Z' });
  live(many.concat([lapsed, older]));
  let v = c.renderVals();
  assert.equal(v.queueBadgeText, '10 Critical', 'never more than ten');
  assert.equal(v.queueItems.length, 10);
  assert.ok(v.queueItems.every((i) => i.priority === 'P1'), 'only P1s');
  assert.equal(v.queueItems[0].title, 'Invoice 0', 'the oldest P1 first');
  assert.ok(!v.queueItems.some((i) => i.title === 'Old but high'), 'the older P2 stays out');
  assert.equal(v.owedN, '15', '12 invoices, the lapse, the older P2 and the anomaly');
  assert.match(v.owedSub, /^10 in Critical · 5 more across modules$/);
  assert.equal(v.owedCells.length, 15);
  assert.equal(v.owedCells.filter((x) => x.bg === 'var(--st-risk)').length, 10, 'the Critical ones are filled');
  assert.equal(v.queueListLabel, 'P1 · 10 of 13, oldest first');
  assert.equal(v.queueSwitchLabel, 'All 15 decisions owed');
  v.openOwed();
  v = c.renderVals();
  assert.equal(c.state.queueOpen, true);
  assert.equal(v.queueTitle, 'Decisions owed to you');
  assert.equal(v.queueItems.length, 15);
  assert.deepEqual(v.queueItems.slice(12).map((i) => i.priority), ['P1', 'P2', 'P3'], 'P1s, then P2, then P3');
  assert.equal(v.queueBadgeText, '10 Critical', 'the pill does not move with the view');
  v.queueSwitch();
  assert.equal(c.renderVals().queueItems.length, 10, 'back to Critical');
  v.closeQueue();
  assert.equal(c.state.queueAll, false, 'the pill always opens on Critical');
  cleanup();
});

test('module chips with nothing in them are not offered', () => {
  live([approval(), lapsed]);
  let v = c.renderVals();
  assert.deepEqual(v.queueFilterOpts.map((f) => f.label).sort(), ['All', 'Compliance'], 'in Critical only Compliance has a P1');
  v.openOwed();
  v = c.renderVals();
  assert.deepEqual(v.queueFilterOpts.map((f) => f.label).sort(), ['All', 'Compliance', 'Energy', 'Vendors']);
  cleanup();
});

test('no P1: a calm pill, an empty Critical that says where the rest are', () => {
  live([approval()]);
  const v = c.renderVals();
  assert.equal(v.queueBadgeText, '0 Critical');
  assert.equal(v.queueBadgeHot, false);
  assert.equal(v.queueItems.length, 0);
  assert.equal(v.queueEmptyShow, 'block');
  assert.equal(v.queueEmptyNote, 'No P1 decision is waiting — 2 lower-priority decisions are in Decisions owed.');
  assert.equal(v.owedN, '2');
  cleanup();
});

test('queueBadge (pure): unread, P1 only, capped at ten, info items never counted', () => {
  assert.deepEqual(queueBadge({ live: false, items: [] }, {}, 0), { total: null, p1: null, owed: null, urgent: null, snoozed: 0, text: '— Critical', hot: false });
  const calm = queueBadge({ live: true, items: [{ key: 'b', priority: 'P2' }] }, {}, 0);
  assert.equal(calm.text, '0 Critical');
  assert.equal(calm.hot, false, 'loud only when a P1 waits');
  assert.equal(calm.owed, 1);
  const items = [{ key: 'a', priority: 'P1' }, { key: 'b', priority: 'P2' }, { key: 'c', priority: 'P1', info: true }, { key: 'd', priority: 'P1' }];
  assert.equal(queueBadge({ live: true, items }, {}, 0).text, '2 Critical', 'the info item is listed, not counted');
  assert.equal(queueBadge({ live: true, items }, { a: 10 }, 0).text, '1 Critical', 'a snoozed item leaves the count');
  const twelve = Array.from({ length: 12 }, (_, i) => ({ key: 'k' + i, priority: 'P1' }));
  const b = queueBadge({ live: true, items: twelve }, {}, 0);
  assert.equal(b.text, '10 Critical');
  assert.equal(b.p1, 12);
  assert.equal(b.owed, 12);
});

// ── cards: open and snooze ───────────────────────────────────────────────

test('every card has Open and Snooze; Open is the card click', () => {
  live([approval(), lapsed]);
  const card = c.renderVals().queueItems[0];
  assert.equal(typeof card.open, 'function');
  assert.equal(typeof card.snooze, 'function');
  assert.equal(card.open, card.click);
  cleanup();
});

test('a snoozed card leaves the list, the chips and the pill, in this browser, until tomorrow', () => {
  live([approval(), lapsed, approval({ id: 'a3', summary: 'Vendor blocked — Apex Lifts', severity: 'critical', source_feature: 'A' })]);
  let v = c.renderVals();
  assert.equal(v.queueBadgeText, '2 Critical', 'the two critical ones are P1');
  assert.equal(v.queueFilterOpts.find((f) => f.label === 'All').n, '2');
  v.queueItems.find((i) => /FRA lapsed/.test(i.title)).snooze();
  v = c.renderVals();
  assert.equal(v.queueItems.length, 1);
  assert.equal(v.queueBadgeText, '1 Critical');
  assert.equal(v.queueFilterOpts.find((f) => f.label === 'All').n, '1', 'the chip moves with the list');
  assert.match(v.queueSnoozedNote, /1 snoozed until tomorrow/);
  assert.match(v.queueSnoozedNote, /this browser/i);
  assert.equal(v.queueSnoozedShow, 'flex');
  const saved = loadQueueSnoozes(Date.now());
  assert.equal(Object.keys(saved).length, 1);
  assert.ok(Object.keys(loadQueueSnoozes(Date.now() + 25 * 3600 * 1000)).length === 0, 'gone after a day');
  cleanup();
});

test('snoozed cards are shown in their own section, outside every count, and can be put back', () => {
  live([approval(), lapsed]);
  c.renderVals().queueItems[0].snooze();
  c.renderVals().queueToggleSnoozed();
  let v = c.renderVals();
  assert.equal(v.queueItems.length, 0, 'the only P1 is snoozed');
  assert.equal(v.queueSnoozedItems.length, 1, 'snoozed shown apart');
  assert.equal(v.queueCount, 0);
  assert.equal(v.queueFilterOpts.find((f) => f.label === 'All').n, '0');
  v.queueSnoozedItems[0].unsnooze();
  v = c.renderVals();
  assert.equal(v.queueCount, 1);
  assert.equal(v.queueItems.length, 1);
  assert.equal(v.queueSnoozedShow, 'none');
  cleanup();
});

test('a new company starts with no snoozes from another', () => {
  live([lapsed]);
  c.renderVals().queueItems[0].snooze();
  assert.equal(c.renderVals().queueCount, 0);
  c.setState({ viewOrgId: 'other-co' });
  assert.equal(c.renderVals().queueCount, 1, 'snoozes are kept per company');
  cleanup();
});

// ── settings behind a button ─────────────────────────────────────────────

test('Runs and Notify sit behind the settings button', () => {
  live([approval()]);
  let v = c.renderVals();
  assert.equal(v.queueSettingsShow, 'none');
  v.queueSettingsToggle();
  v = c.renderVals();
  assert.equal(v.queueSettingsShow, 'flex');
  assert.equal(v.queueSettingsPressed, true);
  cleanup();
});
