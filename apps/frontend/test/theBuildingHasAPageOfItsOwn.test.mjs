// A building opens on a page of its own (Hussain, 10 Dec 2026): "open a new page for each
// building and when we press back we can come back to building page - it should not be a
// section". The page is ?page=building&id=<code>: a place like any other, so the browser's Back
// returns to the Buildings list, a reload stays on the building, and the link can be sent.
import { test, beforeEach } from 'node:test';
import assert from 'node:assert/strict';

const calls = [];
const listeners = {};
const loc = { origin: 'http://test.local', pathname: '/', search: '' };
function setUrl(url) { const i = url.indexOf('?'); loc.search = i < 0 ? '' : url.slice(i); }
globalThis.window = {
  location: loc, scrollTo: () => {}, innerWidth: 1470,
  addEventListener: (type, fn) => { listeners[type] = fn; }, removeEventListener: () => {},
  history: {
    pushState: (st, t, url) => { calls.push(['push', url]); setUrl(url); },
    replaceState: (st, t, url) => { calls.push(['replace', url]); setUrl(url); },
    back: () => { calls.push(['back']); }
  },
  localStorage: { getItem: () => null, setItem: () => {}, removeItem: () => {} }
};
globalThis.document = { title: '', addEventListener: () => {}, removeEventListener: () => {} };
const asked = [];
globalThis.fetch = async (url) => {
  asked.push(new URL(String(url)).pathname);
  return { ok: true, status: 200, statusText: '200', text: async () => JSON.stringify({ ok: true, sections: {}, branches: [] }) };
};
globalThis.WebSocket = class { constructor() { throw new Error('no sockets in tests'); } };

const { placeFor, stateFor, titleFor, placeAllowed } = await import('../src/logic/routing.js');
const { HoistraLogic } = await import('../src/logic/HoistraLogic.js');
const { shapeLiveBuilding } = await import('../src/logic/buildingsLive.js');

const SIGNED_IN = { signedIn: true, refreshToken: 'x', account: { id: 'u1', email: 'a@b.c', role: 'admin', status: 'active' } };
// The row as the buildings register serves it, shaped by the list's own shaper.
const ROW = shapeLiveBuilding({ site_key: 'S-751', building_id: 'dd57828a-08cd-463a-b6ae-f5859d9f4827', code: 'B-751',
  name: 'Maple Residential', country_code: 'US', region: 'East', use_type: 'Residential' }, 0);
const settle = () => new Promise((r) => setTimeout(r, 20));

beforeEach(() => { calls.length = 0; asked.length = 0; loc.search = ''; document.title = ''; for (const k of Object.keys(listeners)) delete listeners[k]; });

function store() {
  const s = new HoistraLogic();
  s.setState(Object.assign({}, SIGNED_IN, { bldLive: [ROW] }));
  s.routeBoot();
  return s;
}

test('a building page names the building by its code', () => {
  assert.equal(placeFor({ view: 'bld', buildingKey: 'B-751' }), '?page=building&id=B-751');
  assert.deepEqual(stateFor('?page=building&id=B-751'), { view: 'bld', buildingKey: 'B-751' });
  assert.equal(titleFor({ view: 'bld', buildingKey: 'B-751' }), 'B-751 · Buildings · Hoistra');
});

test('a building address without a building is the Buildings list', () => {
  assert.deepEqual(stateFor('?page=building'), { view: 'buildings' });
  assert.equal(placeFor({ view: 'buildings', buildingKey: 'B-751' }), '?page=buildings');
});

test('whoever may open Buildings may open a building, and no one else', () => {
  const consultant = { account: { id: 'c', role: 'user', access_role: 'consultant', status: 'active' } };
  assert.equal(placeAllowed(Object.assign({}, SIGNED_IN), { view: 'bld', buildingKey: 'B-751' }), true);
  assert.equal(placeAllowed(consultant, { view: 'bld', buildingKey: 'B-751' }),
    placeAllowed(consultant, { view: 'buildings' }));
});

test('clicking a building opens its page as a new history entry and reads its records', async () => {
  const s = store();
  s.setState({ view: 'buildings' });
  s.bgOpenPage({ id: 'S-751', idText: 'B-751', name: 'Maple Residential' });
  assert.equal(s.state.view, 'bld');
  assert.equal(s.state.buildingKey, 'B-751');
  assert.deepEqual(calls[calls.length - 1], ['push', '/?page=building&id=B-751']);
  await settle();
  assert.ok(asked.some((p) => p.endsWith('/buildings/S-751/graph')), 'the graph is read');
  assert.ok(asked.some((p) => p.endsWith('/buildings/S-751/property')), 'the property records are read');
});

test('Back from a building returns to the Buildings list', () => {
  const s = store();
  s.setState({ view: 'buildings' });
  s.bgOpenPage({ id: 'S-751', idText: 'B-751', name: 'Maple Residential' });
  setUrl('/?page=buildings');
  listeners.popstate();
  assert.equal(s.state.view, 'buildings');
  assert.equal(s.bdVals().bdPage, null);
});

test('the page\'s own Back link goes back in history when the list is behind it', () => {
  const s = store();
  s.setState({ view: 'buildings' });
  s.bgOpenPage({ id: 'S-751', idText: 'B-751', name: 'Maple Residential' });
  s.bdVals().bdBack();
  assert.deepEqual(calls[calls.length - 1], ['back']);
});

test('opened from a link, the Back link goes to the list instead of leaving the app', () => {
  setUrl('/?page=building&id=B-751');
  const s = store();
  assert.equal(s.state.view, 'bld');
  s.bdVals().bdBack();
  assert.equal(s.state.view, 'buildings');
  assert.deepEqual(calls[calls.length - 1], ['push', '/?page=buildings']);
});

test('a building opened from a link is found by its code and its records are read', async () => {
  setUrl('/?page=building&id=B-751');
  const s = store();
  const v = s.bdVals();
  assert.equal(v.bdPage.b.name, 'Maple Residential');
  await settle();
  assert.ok(asked.some((p) => p.endsWith('/buildings/' + ROW.id + '/property')));
});

test('a code this company does not have says so, rather than showing another building', () => {
  setUrl('/?page=building&id=B-999');
  const s = store();
  const v = s.bdVals();
  assert.equal(v.bdPage.b, null);
  assert.match(v.bdPage.note, /No building B-999/);
});

test('the Buildings link in the navigator still opens the list, not the last building', () => {
  const s = store();
  s.setState({ view: 'buildings' });
  s.bgOpenPage({ id: 'S-751', idText: 'B-751', name: 'Maple Residential' });
  s.setState({ view: 'buildings' });
  assert.equal(s.bdVals().bdPage, null);
  assert.deepEqual(calls[calls.length - 1], ['push', '/?page=buildings']);
});
