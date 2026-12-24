// The Maintenance page lists the 30 most pressing decisions and still counts all of them
// (Bala, 24 Dec 2026: "it can show first 30 top priority in top list").
import test from 'node:test';
import assert from 'node:assert/strict';

const store = new Map();
globalThis.localStorage = { getItem: (k) => store.get(k) ?? null, setItem: (k, v) => store.set(k, String(v)), removeItem: (k) => store.delete(k) };
globalThis.window = globalThis.window || { addEventListener() {}, removeEventListener() {}, location: { href: 'http://x/', search: '' } };

const { byPriority, dueNote, maintenanceMethods } = await import('../src/logic/maintenance.js');
const { shapeLiveMaintenance, scopeMaintenance } = await import('../src/logic/maintenanceLive.js');
const { QUEUE_MAX } = await import('../src/logic/queueLive.js');

const dec = (work_order, state, priority, due, extra) => Object.assign({ work_order, state, priority, due, source: 'Vendors', building: 'B' }, extra);
const acct = { id: 'u', role: 'admin', all_buildings: true, organization_name: 'Co' };

// 60 P3, 40 P2, 20 critical notices: 120 owed, and neither the server's order nor severity picks the list.
const rows = [];
for (let i = 0; i < 20; i++) rows.push(dec(null, 'To raise', 'Critical', null, { source: 'Compliance', building: 'N' + i }));
for (let i = 0; i < 60; i++) rows.push(dec('P3-' + i, 'Deviation', 'P3', '2026-01-' + String(1 + (i % 28)).padStart(2, '0')));
for (let i = 0; i < 40; i++) rows.push(dec('P2-' + i, i % 2 ? 'Blocked' : 'Deviation', i % 3 ? 'P2' : 'high', '2026-0' + (9 - (i % 9)) + '-10 09:00:00',
  i < 35 ? { statutory_certificate: { name: 'C' } } : {}));
const payload = (list, group) => ({
  count: list.length, matched: list.length, total: list.length, group_by: group || null,
  by_state: { Blocked: 20, Deviation: 80, 'To raise': 20 }, by_source: { Vendors: 100, Compliance: 20 },
  available: { state: ['Blocked', 'Deviation', 'To raise'], source: ['Compliance', 'Vendors'] },
  groups: group ? ['Blocked', 'Deviation', 'To raise'].map((k) => { const d = list.filter((r) => r.state === k); return { key: k, count: d.length, blocked: 0, to_raise: 0, deviating: 0, awaiting_approval: 0, estimated_cost: null, priced: 0, decisions: d }; }) : null,
  decisions: list
});
const page = (state, group, ccOff) => {
  const self = Object.assign(Object.create(maintenanceMethods), { state: {}, setState(p) { Object.assign(this.state, typeof p === 'function' ? p(this.state) : p); } });
  self.state = Object.assign({ view: 'module', module: 'ops', filter: 'All' }, state);
  const model = shapeLiveMaintenance({ decisions: payload(rows, group) }, acct);
  self.mxModel = () => scopeMaintenance(model, !ccOff);
  self.mxLiveVals = () => ({});
  return { self, vals: () => self.mxVals(self.state) };
};

test('the page lists 30 of what is owed, and its counts stay whole', () => {
  const v = page({}).vals();
  assert.equal(v.mxGroups.length, 1);
  assert.equal(v.mxGroups[0].name, 'Top 30 by priority');
  assert.equal(v.mxGroups[0].items.length, QUEUE_MAX);
  assert.equal(v.mxDecSummary, 'Showing the top 30 of 120 decisions');
  const n = (l) => v.mxFilterOpts.find((f) => f.label === l).n;
  assert.deepEqual([n('All'), n('Deviation'), n('To raise')], ['120', '80', '20']);
});

test('highest priority first, then the longest overdue, and "high" is P2', () => {
  const items = page({}).vals().mxGroups[0].items;
  assert.ok(items.every((i) => i.pr === 'P2'), 'no P3 while a P2 waits');
  const at = items.map((i) => Date.parse(i.due));
  assert.deepEqual(at, at.slice().sort((a, b) => a - b));
});

test('a notice with no job behind it never takes a job\'s place, whatever its severity', () => {
  const all = byPriority(rows.map((r) => ({ id: r.work_order, state: r.state, priority: r.priority, due: r.due })));
  assert.equal(all.length, rows.length);
  assert.ok(all.slice(0, 100).every((r) => r.state !== 'To raise'));
  assert.ok(all.slice(100).every((r) => r.state === 'To raise'));
});

test('undated goes after dated of the same priority, and a tie keeps the server\'s order', () => {
  const r = byPriority([{ id: 'a', priority: 'P3', due: null }, { id: 'b', priority: 'P3', due: '02 Jan 2026' }, { id: 'c', priority: 'P3', due: '02 Jan 2026' }, { id: 'd', priority: 'P1', due: null }]);
  assert.deepEqual(r.map((x) => x.id), ['d', 'b', 'c', 'a']);
  assert.deepEqual(byPriority(null), []);
});

test('grouped, a group lists its own top 30, says so, and only one group is open', () => {
  const p = page({ mxGroup: 'State' }, 'state');
  let g = p.vals().mxGroups;
  assert.deepEqual(g.map((x) => x.open), [true, false, false]);
  g[1].toggle();
  g = p.vals().mxGroups;
  assert.deepEqual(g.map((x) => x.open), [false, true, false], 'opening one closes the other');
  assert.equal(g[1].n, '80');
  assert.equal(g[1].items.length, QUEUE_MAX);
  assert.match(g[1].desc, /the top 30 by priority are listed/);
  assert.doesNotMatch(g[0].desc, /top 30/, 'a group of 20 is listed whole');
  g[1].toggle();
  assert.deepEqual(p.vals().mxGroups.map((x) => x.open), [false, false, false]);
});

test('the statutory view counts every statutory decision, not the 30 listed', () => {
  const v = page({ mxStatutory: true }).vals();
  assert.equal(v.mxStatN, '35');
  assert.equal(v.mxDecSummary, 'Showing the top 30 of 35 statutory decisions');
  const g = page({ mxStatutory: true, mxGroup: 'State' }, 'state').vals().mxGroups;
  assert.equal(g.reduce((n, x) => n + Number(x.n), 0), 35);
});

test('an instance without Compliance counts without its notices', () => {
  assert.equal(page({}, null, true).vals().mxDecSummary, 'Showing the top 30 of 100 decisions');
});

test('a row says when it was due and how late it is', () => {
  const now = Date.parse('24 Dec 2026') + 3600000;
  assert.equal(dueNote('25 Sep 2026', now).replace(/\d+ days/, 'N days'), 'due 25 Sep 2026 · N days late');
  assert.equal(dueNote('23 Dec 2026', now), 'due 23 Dec 2026 · 1 day late');
  assert.equal(dueNote('24 Dec 2026', now), 'due 24 Dec 2026');
  assert.equal(dueNote(null, now), '');
  assert.equal(page({}).vals().mxGroups[0].items[0].lateShow, 'inline');
});
