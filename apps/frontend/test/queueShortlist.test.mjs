// Nobody is shown more than thirty things waiting on them (Bala, 21 Dec 2026). Home's
// "Decisions owed to you" read 1,297 for one company: three reads of five hundred, added up.
// The queue is now a shortlist of the most pressing thirty, and everything that counts the
// queue counts the shortlist.
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import { shortlistQueue, QUEUE_MAX, capCount, queueBadge, decisionsOf, criticalOf, shapeLiveQueue } from '../src/logic/queueLive.js';

const item = (module, priority, n, extra) => Object.assign({ key: module + ':' + priority + ':' + n, module, priority, tone: 'warn' }, extra || {});
const ranked = (items) => items.slice().sort((a, b) => a.priority.localeCompare(b.priority));
const model = (items) => ({ live: true, items: ranked(items), byModule: {}, count: items.length });
const many = (module, priority, count) => Array.from({ length: count }, (_, i) => item(module, priority, i));

test('the cap is thirty', () => { assert.equal(QUEUE_MAX, 30); });

test('a queue of 1,297 is shown as its thirty most pressing', () => {
  const m = model([...many('Compliance', 'P1', 77), ...many('Vendors', 'P2', 400), ...many('Energy', 'P3', 500), ...many('Maintenance', 'P2', 320)]);
  assert.equal(m.items.length, 1297);
  const s = shortlistQueue(m, {});
  assert.equal(s.items.length, 30);
  assert.equal(s.count, 30);
  assert.equal(s.more, true, 'the screen must be able to say these are the most urgent, not the total');
  assert.equal(queueBadge(s, {}).owed, 30);
});

test('Critical is kept whole, then every module gets its turn', () => {
  const m = model([...many('Compliance', 'P1', 77), ...many('Vendors', 'P2', 400), ...many('Energy', 'P3', 500), ...many('Maintenance', 'P2', 320)]);
  const s = shortlistQueue(m, {});
  assert.equal(criticalOf(s.items).length, 10);
  const by = {};
  s.items.forEach((i) => { by[i.module] = (by[i.module] || 0) + 1; });
  // Ten Critical (all Compliance here), then the other twenty a module at a time.
  assert.deepEqual(by, { Compliance: 15, Vendors: 5, Energy: 5, Maintenance: 5 });
  assert.deepEqual(s.byModule, by);
});

test('within a module the model\'s own order decides, and the result keeps that order', () => {
  const m = model([...many('Vendors', 'P2', 40), ...many('Energy', 'P3', 40)]);
  const s = shortlistQueue(m, {});
  assert.deepEqual(s.items.filter((i) => i.module === 'Vendors').map((i) => i.key), many('Vendors', 'P2', 15).map((i) => i.key));
  const at = s.items.map((i) => m.items.indexOf(i));
  assert.deepEqual(at, at.slice().sort((a, b) => a - b));
});

test('a short queue is shown whole and says nothing waits behind it', () => {
  const m = model([...many('Compliance', 'P1', 3), ...many('Energy', 'P3', 4)]);
  const s = shortlistQueue(m, {});
  assert.equal(s.items.length, 7);
  assert.equal(s.more, false);
});

test('a snoozed item gives its place to the next one', () => {
  const m = model(many('Energy', 'P3', 40));
  const until = Date.now() + 3600e3;
  const first = shortlistQueue(m, {});
  const snoozed = { [first.items[0].key]: until };
  const s = shortlistQueue(m, snoozed);
  const open = s.items.filter((i) => !snoozed[i.key]);
  assert.equal(open.length, 30, 'still thirty to act on');
  assert.ok(open.some((i) => i.key === 'Energy:P3:30'), 'the thirty-first came up');
  assert.equal(queueBadge(s, snoozed).owed, 30);
  assert.equal(queueBadge(s, snoozed).snoozed, 1);
});

test('a notice takes a place only when the decisions leave one', () => {
  const notice = item('Platform', 'P4', 0, { info: true });
  assert.ok(!shortlistQueue(model([...many('Energy', 'P3', 40), notice]), {}).items.includes(notice));
  const s = shortlistQueue(model([...many('Energy', 'P3', 4), notice]), {});
  assert.ok(s.items.includes(notice));
  assert.equal(decisionsOf(s.items).length, 4);
});

test('a queue that has not been read is left alone', () => {
  const m = { live: false, items: [], count: null };
  assert.equal(shortlistQueue(m, {}), m);
  assert.equal(shortlistQueue(null, {}), null);
});

test('the live reads, five hundred each, come out as thirty', () => {
  const approvals = { items: Array.from({ length: 500 }, (_, i) => ({ id: 'a' + i, source_feature: i % 2 ? 'A' : 'B', item_type: 'vendor_risk', severity: i < 80 ? 'critical' : 'medium', summary: 'Item ' + i, created_at: '2026-11-01T00:00:00Z' })) };
  const anomalies = { anomalies: Array.from({ length: 500 }, (_, i) => ({ id: 'n' + i, status: 'open', anomaly_type: 'peak_excursion', detected_at: '2026-10-01T00:00:00Z' })) };
  const s = shortlistQueue(shapeLiveQueue({ approvals, anomalies, decisionsAnswered: true, decisions: [] }), {});
  assert.equal(s.items.length, 30);
  assert.ok(s.items.some((i) => i.module === 'Energy') && s.items.some((i) => i.module === 'Vendors'));
});

test('a badge count stops at the cap', () => {
  assert.equal(capCount(14), '14');
  assert.equal(capCount(30), '30');
  assert.equal(capCount(74), '30+');
  assert.equal(capCount('500+'), '30+');
  assert.equal(capCount('500'), '30+');
  assert.equal(capCount(0), '0');
  assert.equal(capCount(''), '');
  assert.equal(capCount(null), '');
});

test('the controller builds its queue through the shortlist, and the navigator caps its counts', () => {
  const q = fs.readFileSync(new URL('../src/logic/queueLive.js', import.meta.url), 'utf8');
  assert.match(q, /const model = shortlistQueue\(splitArchived\(scopeQueue\(shapeLiveQueue\(/);
  assert.match(q, /instanceReports\(s\)\), this\.queueArchiveHere\(\)\), this\.queueSnoozesHere\(\)\);/);
  const r = fs.readFileSync(new URL('../src/logic/renderVals.js', import.meta.url), 'utf8');
  const nav = r.slice(r.indexOf('navSections: s.role === "admin"'), r.indexOf('label: "Value Ledger"'));
  ['compliance', 'vendors', 'energy', 'ops'].forEach((k) => assert.match(nav, new RegExp('capCount\\(spm\\.byKey\\.' + k)));
  assert.match(nav, /capCount\(this\.asVals\(s\)\.asThreatN\)/);
  assert.match(r, /qlm\.more \? "The " \+ qBadge\.owed \+ " most urgent/);
});

test('a "To raise" maintenance decision is not a thing to do: it is another module\'s item again', () => {
  const decisions = [
    { id: null, asset: '—', b: 'Bishopsgate Tower', detail: '—', state: 'To raise', priority: 'medium', estimated: null, est: '—' },
    { id: 'WO-1', asset: 'Chiller 2', b: 'Bishopsgate Tower', detail: 'awaiting parts', state: 'Blocked', priority: 'P2', estimated: null, est: '—' }
  ];
  const m = shapeLiveQueue({ decisions, decisionsAnswered: true });
  assert.deepEqual(m.items.filter((i) => i.kind === 'decision').map((i) => i.d.state), ['Blocked']);
  assert.equal(m.count, 1);
});

test('one card per meter and kind of anomaly: the newest detection, saying how often', () => {
  const a = (id, meter, type, day) => ({ id, meter_id: meter, anomaly_type: type, status: 'open', detected_at: day + 'T00:00:00Z', financial_gbp: 100 });
  const m = shapeLiveQueue({ anomalies: { anomalies: [
    a('1', 'M-1', 'nonocc_spike', '2026-01-15'), a('2', 'M-1', 'nonocc_spike', '2026-05-21'), a('3', 'M-1', 'nonocc_spike', '2026-03-02'),
    a('4', 'M-1', 'peak_excursion', '2026-02-01'), a('5', 'M-2', 'nonocc_spike', '2026-02-01'),
    Object.assign(a('6', 'M-2', 'nonocc_spike', '2026-06-01'), { status: 'acknowledged' })
  ] } });
  const cards = m.items.filter((i) => i.kind === 'anomaly');
  assert.deepEqual(cards.map((c) => c.key).sort(), ['anomaly:2', 'anomaly:4', 'anomaly:5']);
  assert.match(cards.find((c) => c.key === 'anomaly:2').meta, /detected 3 times/);
  assert.doesNotMatch(cards.find((c) => c.key === 'anomaly:5').meta, /times/, 'an acknowledged one is not counted');
});
