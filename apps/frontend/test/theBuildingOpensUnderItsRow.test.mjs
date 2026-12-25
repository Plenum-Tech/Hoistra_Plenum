// A building's records open under its row of the Buildings list (25 Dec 2026, Hussain: "just
// like before"). From 11 to 25 Dec a click opened a page per building with Leasing, Finance,
// Projects, Staff and Affordable tabs; that page is gone. These tests hold the three things
// that could quietly bring it back: the click, the reads the click makes, and the old address.
import { test, beforeEach } from 'node:test';
import assert from 'node:assert/strict';

const mem = {};
globalThis.window = { location: { origin: 'http://test.local' }, scrollTo: () => {}, addEventListener: () => {}, removeEventListener: () => {} };
globalThis.localStorage = { getItem: (k) => (k in mem ? mem[k] : null), setItem: (k, v) => { mem[k] = String(v); }, removeItem: (k) => { delete mem[k]; } };
globalThis.WebSocket = class { constructor() { throw new Error('no sockets in tests'); } };

const ID = 'b0000000-0000-0000-0000-0000000000aa';
const OTHER = 'b0000000-0000-0000-0000-0000000000bb';
let asked;
globalThis.fetch = async (url) => {
  const p = new URL(String(url)).pathname;
  asked.push(p);
  const body = /\/graph$/.test(p) ? { ok: true, building_id: ID, branches: [] } : { ok: true, rows: [] };
  return { ok: true, status: 200, statusText: '200', text: async () => JSON.stringify(body) };
};

const { HoistraLogic } = await import('../src/logic/HoistraLogic.js');
const { stateFor, placeFor, titleFor, PLACE_KEYS } = await import('../src/logic/routing.js');

let c;
beforeEach(() => {
  Object.keys(mem).forEach((k) => delete mem[k]);
  asked = [];
  c = new HoistraLogic({});
  c.setState({ signedIn: true, view: 'buildings', role: 'user' });
});
const done = () => { clearInterval(c._orchTick); clearTimeout(c._tt); clearTimeout(c._homeRetry); clearTimeout(c._ccRetry); clearTimeout(c._qTimer); };
const settle = () => new Promise((r) => setTimeout(r, 30));

test('pressing a building opens its records under the row and stays on the Buildings list', async () => {
  let v = c.renderVals();
  assert.equal(v.bgIsOpen(ID), false);
  v.bgToggle(ID);
  await settle();
  v = c.renderVals();
  assert.equal(v.bgIsOpen(ID), true, 'the section under the row is open');
  assert.equal(c.state.view, 'buildings', 'no other page was opened');
  assert.equal(v.isBuildings, true);
  done();
});

test('opening a building reads its graph and nothing else: no cost table, no leasing or finance records', async () => {
  c.renderVals().bgToggle(ID);
  await settle();
  const mine = asked.filter((p) => p.indexOf('/buildings/' + ID + '/') > -1).map((p) => p.split('/').pop()).sort();
  assert.deepEqual(mine, ['graph']);
  assert.equal(asked.some((p) => /\/property$/.test(p)), false, 'the property records are not read for the list');
  // "What it is costing" was taken out of the section (25 Dec 2026): nothing reads or shapes it.
  assert.equal(typeof c.bgLoadCost, 'undefined');
  assert.equal(typeof c.bgCostFor, 'undefined');
  done();
});

test('pressing the open building closes it, and pressing another moves the section there', async () => {
  let v = c.renderVals();
  v.bgToggle(ID);
  await settle();
  c.renderVals().bgToggle(ID);
  assert.equal(c.renderVals().bgIsOpen(ID), false, 'a second press closes it');
  c.renderVals().bgToggle(ID);
  c.renderVals().bgToggle(OTHER);
  await settle();
  v = c.renderVals();
  assert.equal(v.bgIsOpen(OTHER), true);
  assert.equal(v.bgIsOpen(ID), false, 'one building is open at a time');
  done();
});

test('there is no page per building: nothing in the view model opens one', () => {
  const v = c.renderVals();
  assert.equal(typeof v.bgOpenPage, 'undefined');
  assert.equal(typeof v.bdPage, 'undefined');
  assert.equal(typeof v.isBuilding, 'undefined');
  assert.equal(typeof c.bgOpenPage, 'undefined');
  done();
});

test('an old link to a building page lands on the Buildings list', () => {
  assert.deepEqual(stateFor('?page=building&id=US-002'), { view: 'buildings' });
  assert.deepEqual(stateFor('?page=building'), { view: 'buildings' });
  assert.equal(placeFor({ signedIn: true, view: 'buildings' }), '?page=buildings');
  assert.equal(titleFor({ view: 'buildings' }), 'Buildings · Hoistra');
  assert.equal(PLACE_KEYS.indexOf('buildingKey'), -1, 'a building is not a place of its own any more');
  done();
});

test('a row of the section reads as a name and its facts, and a fact that repeats the name becomes the name', async () => {
  const { graphRow } = await import('../src/logic/buildingsGraph.js');
  // A certificate: named by its type, its number says the type again at greater length.
  assert.deepEqual(graphRow({ id: 'c1', label: 'US_ASBESTOS_OM', detail: 'US_ASBESTOS_OM-US-002-2026 · 2029-06-03 · Current' }),
    { id: 'c1', label: 'US_ASBESTOS_OM-US-002-2026', detail: '2029-06-03 · Current', title: 'US_ASBESTOS_OM-US-002-2026 · 2029-06-03 · Current' });
  // Everything else is drawn as sent.
  assert.deepEqual(graphRow({ id: 'f1', label: 'Floor 10', detail: '10 · 67441.85' }),
    { id: 'f1', label: 'Floor 10', detail: '10 · 67441.85', title: 'Floor 10 · 10 · 67441.85' });
  assert.deepEqual(graphRow({ id: 'w1', label: 'Annual inspection', detail: 'WO-US-002-013 · Scheduled' }),
    { id: 'w1', label: 'Annual inspection', detail: 'WO-US-002-013 · Scheduled', title: 'Annual inspection · WO-US-002-013 · Scheduled' });
  assert.deepEqual(graphRow({ id: 'd1', label: 'report.pdf', detail: null }), { id: 'd1', label: 'report.pdf', detail: '', title: 'report.pdf' });
  assert.equal(graphRow({ id: 'x', label: 'A1', detail: 'A1-long · ok' }).label, 'A1', 'a two-letter name is too short to match on');
  done();
});
