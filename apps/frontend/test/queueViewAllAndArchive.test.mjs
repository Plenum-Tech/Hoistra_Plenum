// The whole queue, twenty at a time, and an archive (Bala and Aasim, 24 Dec 2026).
//
//   · Critical stays the top ten. "View all" opens every decision owed, not the top thirty.
//   · The action sheet lists everything: twenty, then "Load 20 more" until there are none left.
//   · An item can be archived for good. It is the person's own, kept by the server; the item stays
//     pending for everyone else, and comes back if it becomes more urgent than when it was archived.
//   · Home's "Decisions owed to you" keeps its thirty (Bala, 21 Dec 2026) and says of how many.
import { test, beforeEach } from 'node:test';
import assert from 'node:assert/strict';

const mem = {};
globalThis.window = { location: { origin: 'http://test.local' }, scrollTo: () => {}, addEventListener: () => {}, removeEventListener: () => {} };
globalThis.localStorage = { getItem: (k) => (k in mem ? mem[k] : null), setItem: (k, v) => { mem[k] = String(v); }, removeItem: (k) => { delete mem[k]; } };
globalThis.fetch = () => Promise.reject(new TypeError('Failed to fetch'));
globalThis.WebSocket = class { constructor() { throw new Error('no sockets in tests'); } };

const { HoistraLogic } = await import('../src/logic/HoistraLogic.js');
const { opsApi } = await import('../src/api/opsIntelligence.js');
const { workOrderApi } = await import('../src/api/workOrder.js');
const { archiveKey, splitArchived, pagesAfter, QUEUE_PAGE } = await import('../src/logic/queueLive.js');

const approval = (over) => Object.assign({
  id: 'a1', item_type: 'alert', summary: 'FRA lapsed — Bishopsgate Tower', severity: 'critical', source_feature: 'A',
  related_entity_type: 'compliance_certificate', related_entity_id: 'c1', created_at: '2026-09-24T10:00:00Z', payload: { certificate_id: 'c1' }
}, over || {});
const nth = (i, over) => approval(Object.assign({
  id: 'w' + i, summary: 'Item ' + i, related_entity_id: 'c' + i, payload: { certificate_id: 'c' + i },
  created_at: new Date(Date.UTC(2026, 7, 1) + i * 3600000).toISOString()
}, over || {}));
const many = (n, over, from) => Array.from({ length: n }, (_, i) => nth((from || 0) + i, over));
const anomaly = (id, over) => Object.assign({ id, anomaly_type: 'weekend_spike', status: 'open', detected_at: '2026-09-25T02:00:00Z', meter_id: 'M-1' }, over || {});

const real = { approvals: opsApi.approvals, anomalies: opsApi.anomalies, archive: opsApi.queueArchive, add: opsApi.queueArchiveAdd, back: opsApi.queueArchiveRestore, dec: workOrderApi.maintenanceDecisions };
let c;
beforeEach(() => {
  Object.assign(opsApi, { approvals: real.approvals, anomalies: real.anomalies, queueArchive: real.archive, queueArchiveAdd: real.add, queueArchiveRestore: real.back });
  workOrderApi.maintenanceDecisions = real.dec;
  Object.keys(mem).forEach((k) => delete mem[k]);
  c = new HoistraLogic({});
  c.setState({ signedIn: true });
});
const done = () => { clearInterval(c._orchTick); ['_tt', '_homeRetry', '_homeRefresh', '_ccRetry', '_qTimer', '_qArmTimer'].forEach((k) => clearTimeout(c[k])); };
const show = (items, extra) => c.setState(Object.assign({ homeRaw: { approvals: { items } } }, extra || {}));
// The archive as the server gave it: what is archived, each at the priority it had.
const archived = (rows) => c.setState({ queueArchive: { org: c.queueSnoozeOrg(), rows: rows || {} } });

// ── View all ─────────────────────────────────────────────────────────────

test('Critical stays at ten, and View all opens every decision, twenty at a time', () => {
  show(many(12).concat(many(40, { severity: 'high' }, 100)));
  c.renderVals().toggleQueue();
  let v = c.renderVals();
  assert.equal(v.queueItems.length, 10);
  assert.equal(v.queueListLabel, 'P1 · 10 of 12, oldest first');
  assert.equal(v.queueSwitchLabel, 'View all 52');
  assert.equal(v.queueViewAllShow, true);
  assert.equal(v.queueViewAllLabel, 'View all 52 decisions');
  assert.equal(v.queueMoreShow, false, 'Critical is not paged: it is the ten');

  v.queueSwitch();
  v = c.renderVals();
  assert.equal(QUEUE_PAGE, 20);
  assert.equal(v.queueItems.length, 20);
  assert.equal(v.queueListLabel, 'All · 20 of 52');
  assert.equal(v.queueSwitchLabel, 'Back to Critical');
  assert.equal(v.queueViewAllShow, false);
  assert.equal(v.queueMoreLabel, 'Load 20 more');
  v.queueMore();
  v = c.renderVals();
  assert.equal(v.queueItems.length, 40);
  assert.equal(v.queueMoreLabel, 'Load 12 more');
  v.queueMore();
  v = c.renderVals();
  assert.equal(v.queueItems.length, 52);
  assert.equal(v.queueListLabel, 'All · 52');
  assert.equal(v.queueMoreShow, false);
  done();
});

test('leaving the full list and coming back starts at the first twenty', () => {
  show(many(60));
  c.renderVals().openOwed();
  c.renderVals().queueMore();
  assert.equal(c.renderVals().queueItems.length, 40);
  c.renderVals().closeQueue();
  c.renderVals().openOwed();
  assert.equal(c.renderVals().queueItems.length, 20);
  c.renderVals().queueMore();
  c.renderVals().queueFilterOpts.find((f) => f.label === 'Compliance').pick();
  assert.equal(c.renderVals().queueItems.length, 20, 'a new filter is a new list');
  done();
});

test('a module filter in Critical reads every P1 of that module, not the ones in the top thirty', () => {
  show(many(40).concat(many(15, { source_feature: 'B', item_type: 'vendor_risk' }, 100)));
  c.setState({ queueOpen: true, queueFilter: 'Vendors' });
  const v = c.renderVals();
  assert.equal(v.queueItems.length, 10);
  assert.equal(v.queueListLabel, 'P1 · 10 of 15, oldest first');
  assert.ok(v.queueItems.every((i) => i.module === 'Vendors'));
  done();
});

test('Home keeps its thirty and says of how many', () => {
  show(many(12).concat(many(40, { severity: 'high' }, 100)));
  const v = c.renderVals();
  assert.equal(v.owedN, '30');
  assert.equal(v.owedSub, 'The 30 most urgent of 52 · 10 in Critical');
  assert.equal(v.queueHeadLine, '12 P1 · 52 decisions owed in all');
  assert.match(v.queueBadgeTitle, /2 more P1 · 52 decisions owed in all/);
  done();
});

// ── the action sheet ─────────────────────────────────────────────────────

test('the action sheet lists everything, twenty and then twenty more', () => {
  show(many(45));
  c.renderVals().todayGo();
  let v = c.renderVals();
  assert.equal(v.todayActs.length, 20);
  assert.equal(v.todayHeadline, '45 things to do');
  assert.equal(v.todayN, '45');
  assert.equal(v.todayShownNote, 'Showing 20 of 45');
  assert.equal(v.todayMoreLabel, 'Load 20 more');
  v.todayMore();
  v = c.renderVals();
  assert.equal(v.todayActs.length, 40);
  assert.equal(v.todayActs[39].n, '40');
  assert.equal(v.todayMoreLabel, 'Load 5 more');
  v.todayMore();
  v = c.renderVals();
  assert.equal(v.todayActs.length, 45);
  assert.equal(v.todayMoreShow, false);
  done();
});

test('done is counted over everything, not over the twenty on screen', () => {
  show(many(40));
  const keys = c.queueModel().all.map((d) => d.key);
  c.setState({ todayDone: { [keys[0]]: true, [keys[35]]: true } });
  const v = c.renderVals();
  assert.equal(v.todayDoneN, '2');
  assert.equal(v.todayPct, '5%');
  done();
});

test('the Home strip steps through all of them ten at a time', () => {
  show(many(45));
  let v = c.renderVals();
  assert.equal(v.upCount, '10');
  assert.equal(v.upMoreText, '35 more to do');
  for (let i = 0; i < 4; i++) c.renderVals().upMore();
  v = c.renderVals();
  assert.equal(v.upHead, 'more to do · 41–45 of 45');
  assert.equal(v.upMoreShow, false);
  done();
});

// ── what an archive is about ─────────────────────────────────────────────

test('an archive names the thing, so the same thing raised again stays archived', () => {
  const key = (it) => archiveKey(c.queueModel().all.find((d) => d.item.id === it));
  show([approval(), approval({ id: 'a2', summary: 'FRA lapsed — 8 days ago', created_at: '2026-10-01T10:00:00Z' }),
    approval({ id: 'a3', item_type: 'booking_request' }),
    approval({ id: 'i1', source_feature: 'B', item_type: 'invoice_flag', related_entity_type: 'invoice', related_entity_id: 'v1', payload: {}, summary: 'Line 1 over by £40' }),
    approval({ id: 'i2', source_feature: 'B', item_type: 'invoice_flag', related_entity_type: 'invoice', related_entity_id: 'v1', payload: {}, summary: 'Line 2 over by £90' })]);
  assert.equal(key('a1'), key('a2'), 'one certificate notice, whatever its day count says');
  assert.notEqual(key('a1'), key('a3'), 'another kind of item about it is another decision');
  assert.notEqual(key('i1'), key('i2'), 'two flags on one invoice stay two');

  c.setState({ homeRaw: { anomalies: { anomalies: [anomaly('n1')] } } });
  const before = archiveKey(c.queueModel().all[0]);
  c.setState({ homeRaw: { anomalies: { anomalies: [anomaly('n2', { detected_at: '2026-12-01T02:00:00Z' })] } } });
  assert.equal(archiveKey(c.queueModel().all[0]), before, 'the same meter and fault, detected again');
  assert.ok(before.length <= 400);
  const long = archiveKey({ kind: 'approval', key: 'approval:x', item: { source_feature: 'B', item_type: 't', summary: 'x'.repeat(3000) } });
  assert.ok(long.length <= 400, 'a long summary still fits what the server keeps');
  done();
});

test('an archived item comes back when it is more urgent than it was', () => {
  const d = { kind: 'approval', key: 'approval:1', priority: 'P3', meta: 'Alert', item: { source_feature: 'A', item_type: 'alert', payload: { certificate_id: 'c1' } } };
  const rows = { [archiveKey(d)]: 'P3' };
  const m = (p) => splitArchived({ live: true, items: [Object.assign({}, d, { priority: p })] }, rows);
  assert.equal(m('P3').items.length, 0);
  assert.equal(m('P4').archived.length, 1, 'less urgent stays archived');
  const back = m('P1');
  assert.equal(back.items.length, 1);
  assert.equal(back.archived.length, 0);
  assert.equal(back.items[0].meta, 'Alert · you archived this at P3; it is now P1');
});

// ── archiving ────────────────────────────────────────────────────────────

test('nothing offers an archive until the server has one', () => {
  show([nth(1, { severity: 'high' })]);
  c.renderVals().openOwed();
  assert.equal(c.renderVals().queueItems[0].archivable, false);
  archived();
  assert.equal(c.renderVals().queueItems[0].archivable, true);
  assert.equal(c.renderVals().todayActs[0].archivable, true);
  done();
});

test('archiving takes the item out of every list and count, and restoring puts it back', async () => {
  const sent = [];
  opsApi.queueArchiveAdd = async (b) => { sent.push(b); return { ok: true }; };
  opsApi.queueArchiveRestore = async (b) => { sent.push(b); return { ok: true }; };
  show([nth(1, { severity: 'high' }), nth(2, { severity: 'high' })]);
  archived();
  c.renderVals().openOwed();
  await c.renderVals().queueItems[0].archive();
  let v = c.renderVals();
  assert.equal(v.queueItems.length, 1);
  assert.equal(v.owedN, '1');
  assert.equal(v.todayActs.length, 1);
  assert.equal(sent[0].priority, 'P2');
  assert.equal(v.queueArchivedShow, true);
  assert.match(v.queueArchivedNote, /^1 archived by you/);
  assert.deepEqual(v.queueArchivedItems, [], 'shown on request');
  v.queueToggleArchived();
  v = c.renderVals();
  assert.equal(v.queueArchivedItems.length, 1);
  assert.equal(v.queueArchivedItems[0].archived, true);
  await v.queueArchivedItems[0].restore();
  v = c.renderVals();
  assert.equal(v.queueItems.length, 2);
  assert.equal(v.queueArchivedShow, false);
  assert.equal(sent[1].key, sent[0].key);
  done();
});

test('an archived item leaves its place to the next one in Critical', async () => {
  opsApi.queueArchiveAdd = async () => ({ ok: true });
  show(many(11));
  archived();
  c.setState({ queueOpen: true });
  const first = c.renderVals().queueItems[0];
  first.archive(); await c.renderVals().queueItems[0].archive();
  const v = c.renderVals();
  assert.equal(v.queueItems.length, 10);
  assert.ok(!v.queueItems.some((i) => i.title === first.title));
  assert.equal(v.queueItems[9].title, 'Item 10');
  done();
});

test('a P1 is archived on the second press', async () => {
  let sent = 0;
  opsApi.queueArchiveAdd = async () => { sent += 1; return { ok: true }; };
  show([nth(1), nth(2, { severity: 'high' })]);
  archived();
  c.renderVals().openOwed();
  assert.equal(c.renderVals().queueItems[0].archiveLabel, 'Archive');
  await c.renderVals().queueItems[0].archive();
  assert.equal(sent, 0);
  assert.equal(c.renderVals().queueItems[0].archiveLabel, 'Archive this P1? Press again');
  assert.equal(c.renderVals().queueItems[1].archiveLabel, 'Archive', 'only the one pressed is asked about');
  await c.renderVals().queueItems[0].archive();
  assert.equal(sent, 1);
  done();
});

test('an archive the server did not take is put back, and said', async () => {
  const said = [];
  c.flash = (m) => said.push(m);
  opsApi.queueArchiveAdd = async () => { throw Object.assign(new Error('HTTP 503'), { status: 503 }); };
  show([nth(1, { severity: 'high' })]);
  archived();
  c.renderVals().openOwed();
  await c.renderVals().queueItems[0].archive();
  assert.equal(c.renderVals().queueItems.length, 1);
  assert.match(said[0], /could not be archived/i);

  opsApi.queueArchiveRestore = async () => { throw new Error('HTTP 503'); };
  archived({ [archiveKey(c.queueModel().all[0])]: 'P2' });
  c.setState({ queueShowArchived: true });
  await c.renderVals().queueArchivedItems[0].restore();
  assert.equal(c.renderVals().queueArchivedItems.length, 1);
  assert.match(said[1], /could not be brought back/i);
  done();
});

test('the archive is read from the server, for the company in view only', async () => {
  show([nth(1, { severity: 'high' })]);
  const key = archiveKey(c.queueModel().all[0]);
  opsApi.queueArchive = async () => ({ ok: true, available: true, items: [{ key, priority: 'P2' }] });
  await c.queueArchiveLoad();
  assert.equal(c.renderVals().todayActs.length, 0);
  c.setState({ viewOrgId: 'other-co' });
  assert.equal(c.renderVals().todayActs.length, 1, "another company's archive hides nothing here");
  assert.equal(c.renderVals().todayActs[0].archivable, false);
  c.setState({ viewOrgId: null });
  opsApi.queueArchive = async () => { throw new Error('HTTP 502'); };
  await c.queueArchiveLoad();
  assert.equal(c.renderVals().todayActs.length, 0, 'a failed re-read does not bring archived items back');
  opsApi.queueArchive = async () => ({ ok: true, available: false, items: [] });
  await c.queueArchiveLoad();
  assert.equal(c.state.queueArchive, null, 'a database without the table offers no archive');
  done();
});

test('a list read before the press, or while it is being saved, does not undo it', async () => {
  show(many(3, { severity: 'high' }));
  archived({});
  const keys = () => Object.keys((c.state.queueArchive || {}).rows || {}).length;
  const gate = () => { let open; const p = new Promise((r) => { open = r; }); return { p, open }; };
  const old = { ok: true, available: true, items: [] };

  // Asked for before the press, answered after it was saved.
  let read = gate();
  opsApi.queueArchive = () => read.p;
  opsApi.queueArchiveAdd = async () => ({ ok: true });
  let loading = c.queueArchiveLoad();
  await c.queueArchiveItem(c.queueModel().all[0]);
  read.open(old); await loading;
  assert.equal(keys(), 1, 'the older answer is not taken');

  // Asked for and answered while the press is still being saved.
  const save = gate();
  opsApi.queueArchiveAdd = () => save.p;
  const saving = c.queueArchiveItem(c.queueModel().all[0]);
  opsApi.queueArchive = async () => old;
  await c.queueArchiveLoad();
  assert.equal(keys(), 2);
  save.open({ ok: true }); await saving;
  assert.equal(keys(), 2);

  // Once it is saved the server's list is taken again.
  await c.queueArchiveLoad();
  assert.equal(keys(), 0);
  done();
});

test('a figure and a platform notice are not archived', () => {
  archived();
  c.setState({ homeRaw: { approvals: { items: [nth(1)] } }, cronLoadedAt: '2026-12-25T00:00:00Z', signedIn: true, account: { id: 'u', role: 'admin', email: 'a@b.c' },
    cronJobs: [{ id: 'j1', name: 'Nightly', enabled: true, last_status: 'error', last_error: 'x', last_run_at: '2026-12-24T00:00:00Z' }] });
  c.renderVals().openOwed();
  const cards = c.renderVals().queueItems;
  cards.filter((i) => i.module === 'Platform').forEach((i) => assert.equal(i.archivable, false));
  assert.equal(cards.find((i) => i.module === 'Compliance').archivable, true);
  done();
});

// ── everything means everything: the reads page past five hundred ────────

test('pages are read until one comes back short', async () => {
  const rows = (from, n) => Array.from({ length: n }, (_, i) => ({ id: from + i }));
  const asked = [];
  const out = await pagesAfter(rows(0, 500), async (q) => { asked.push(q.offset); return q.offset === 500 ? rows(500, 500) : rows(1000, 20); });
  assert.deepEqual(asked, [500, 1000]);
  assert.equal(out.rows.length, 520);
  assert.equal(out.cut, false);

  const short = await pagesAfter(rows(0, 499), async () => { throw new Error('not asked'); });
  assert.deepEqual(short, { rows: [], cut: false });

  const same = await pagesAfter(rows(0, 500), async () => rows(0, 500));
  assert.deepEqual(same, { rows: [], cut: true }, 'a server that does not page yet: stop, and say it is not all');

  const broke = await pagesAfter(rows(0, 500), async (q) => { if (q.offset === 1000) throw new Error('HTTP 502'); return rows(500, 500); });
  assert.equal(broke.rows.length, 500, 'what was read is kept');
  assert.equal(broke.cut, true);
});

test('the queue holds what sits behind the first five hundred, oldest first', async () => {
  const first = many(500, { severity: 'high' }, 1000), older = many(30, {}, 0);
  opsApi.approvals = async (q) => ({ items: q && q.offset === 500 ? older : [] });
  show(first);
  await c.queueReadRest('home');
  assert.equal(c.queueModel().all.length, 530);
  const v = c.renderVals();
  assert.equal(v.todayN, '530');
  assert.equal(v.todayActs[0].finding, 'Item 0', 'the oldest P1, which the first page did not hold');
  assert.equal(v.queueCutNote, '');
  // The same row on both pages (one was raised between the reads) is one item.
  c.setState((p) => ({ homeRaw: { approvals: { items: p.homeRaw.approvals.items.concat([older[0]]) } } }));
  assert.equal(c.queueModel().all.length, 530);
  done();
});

test('when the rest could not be read, the list says it may not be all', async () => {
  opsApi.approvals = async () => { throw new Error('HTTP 502'); };
  show(many(500, { severity: 'high' }));
  await c.queueReadRest('home');
  assert.match(c.renderVals().queueCutNote, /may not be every/i);
  done();
});

test('more than five hundred work orders owed are read state by state', async () => {
  const wo = (i, state) => ({ work_order: 'WO-' + i, state, source: 'Maintenance', asset: 'AHU', building: 'B', priority: 'high' });
  const asked = [];
  workOrderApi.maintenanceDecisions = async (q) => { asked.push(q.state); return { decisions: Array.from({ length: q.state === 'Deviation' ? 450 : 60 }, (_, i) => wo(q.state + i, q.state)), matched: q.state === 'Deviation' ? 450 : 60 }; };
  c.setState({ mxRaw: { overview: {}, decisions: { decisions: [] }, decisionsAll: { decisions: Array.from({ length: 500 }, (_, i) => wo(i, 'Deviation')), by_state: { Blocked: 60, Deviation: 450, 'Awaiting approval': 60, 'To raise': 900 } } } });
  await c.queueReadRest('mx');
  assert.deepEqual(asked.sort(), ['Awaiting approval', 'Blocked', 'Deviation']);
  assert.equal(c.queueModel().all.filter((d) => d.kind === 'decision').length, 570);
  done();
});

test('a company switch drops what was read for the last one', () => {
  c.setState({ queueRest: { home: { approvals: [nth(1)], anomalies: [], cut: false } }, queueArchive: { org: 'x', rows: {} } });
  c.resetLiveData();
  assert.equal(c.state.queueRest, null);
  assert.equal(c.state.queueArchive, null);
  done();
});
