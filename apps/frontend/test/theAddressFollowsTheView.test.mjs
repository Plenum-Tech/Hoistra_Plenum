// The address follows the view (26 Nov 2026).
//
// Every page of Hoistra had the same address: the view lived in store state, nothing ever
// told the browser a page had changed, and the only history call was a replaceState that
// scrubbed a token. So Back left the app, nothing could be bookmarked or sent, a reload
// landed on Home and the tab was always called "Hoistra". Trace Lab had already solved it
// with ?view= on /lab/ (LabApp.jsx keepPlace); this is the same idea on /.
//
// The address is a query on "/" (?page=…), not a path: the invitation and cron links are
// already query links so that a host with no path fallback still serves the app, and the
// same holds here. Home is "/" with no query.
import { test, beforeEach } from 'node:test';
import assert from 'node:assert/strict';

// A browser with a history and an address, remembered rather than rendered.
const calls = [];
const listeners = {};
const loc = { origin: 'http://test.local', pathname: '/', search: '' };
function setUrl(url) { const i = url.indexOf('?'); loc.search = i < 0 ? '' : url.slice(i); }
globalThis.window = {
  location: loc, scrollTo: () => {}, innerWidth: 1470,
  addEventListener: (type, fn) => { listeners[type] = fn; }, removeEventListener: () => {},
  history: {
    pushState: (st, t, url) => { calls.push(['push', url]); setUrl(url); },
    replaceState: (st, t, url) => { calls.push(['replace', url]); setUrl(url); }
  }
};
globalThis.document = { title: '', addEventListener: () => {}, removeEventListener: () => {} };
globalThis.fetch = () => Promise.reject(new TypeError('Failed to fetch'));
globalThis.WebSocket = class { constructor() { throw new Error('no sockets in tests'); } };

const { placeFor, stateFor, titleFor } = await import('../src/logic/routing.js');
const { HoistraLogic } = await import('../src/logic/HoistraLogic.js');

const SIGNED_IN = { signedIn: true, refreshToken: 'x', account: { id: 'u1', email: 'a@b.c', role: 'admin', status: 'active' } };

beforeEach(() => { calls.length = 0; loc.search = ''; loc.pathname = '/'; document.title = ''; for (const k of Object.keys(listeners)) delete listeners[k]; });

// ── the mapping, both ways ──────────────────────────────────────────────────────────────

test('Home is "/" and every other page names itself in the query', () => {
  assert.equal(placeFor({ view: 'home' }), '');
  assert.equal(placeFor({ view: 'buildings' }), '?page=buildings');
  assert.equal(placeFor({ view: 'cc' }), '?page=compliance');
  assert.equal(placeFor({ view: 'vp' }), '?page=vendors');
  assert.equal(placeFor({ view: 'module', module: 'ops' }), '?page=maintenance');
  assert.equal(placeFor({ view: 'module', module: 'assets' }), '?page=assets');
  assert.equal(placeFor({ view: 'users' }), '?page=users');
});

test('a conversation, a space and a report carry their key', () => {
  assert.equal(placeFor({ view: 'chat', sessionId: 'abc-123' }), '?page=chat&session=abc-123');
  assert.equal(placeFor({ view: 'space', spaceKey: 'compliance' }), '?page=space&space=compliance');
  assert.equal(placeFor({ view: 'report', reportKey: 'r9' }), '?page=reports&report=r9');
  assert.equal(placeFor({ view: 'report', reportKey: null }), '?page=reports');
});

test('the instance picker is not a place: it reads as Home', () => {
  assert.equal(placeFor({ view: 'instances' }), '');
});

test('an address reads back as the view it names, and anything else is nothing', () => {
  assert.deepEqual(stateFor('?page=buildings'), { view: 'buildings' });
  assert.deepEqual(stateFor('?page=maintenance'), { view: 'module', module: 'ops' });
  assert.deepEqual(stateFor('?page=chat&session=abc-123'), { view: 'chat', sessionId: 'abc-123' });
  assert.deepEqual(stateFor('?page=space&space=energy'), { view: 'space', spaceKey: 'energy' });
  assert.equal(stateFor(''), null);
  assert.equal(stateFor('?cron=0f0f0f0f-0000-4000-8000-000000000000'), null);
  assert.equal(stateFor('?page=no-such-page'), null);
});

test('every page survives a round trip through its address', () => {
  const views = ['home', 'buildings', 'cc', 'vp', 'vh', 'hg', 'insp', 'sessions', 'users', 'integ', 'audit', 'crons', 'traces', 'skilllab', 'memories'];
  for (const view of views) {
    const back = stateFor(placeFor({ view })) || { view: 'home' };
    assert.equal(back.view, view, view);
  }
  for (const module of ['assets', 'ops', 'energy', 'vendors', 'compliance']) {
    assert.deepEqual(stateFor(placeFor({ view: 'module', module })), { view: 'module', module }, module);
  }
});

test('the tab is named after the page', () => {
  assert.equal(titleFor({ view: 'home' }), 'Hoistra');
  assert.equal(titleFor({ view: 'cc' }), 'Compliance · Hoistra');
  assert.equal(titleFor({ view: 'module', module: 'ops' }), 'Maintenance · Hoistra');
  assert.equal(titleFor({ view: 'chat' }), 'Orchestrator · Hoistra');
});

// ── the store, with the real HoistraLogic ───────────────────────────────────────────────

test('moving to a page pushes its address and names the tab', () => {
  const store = new HoistraLogic();
  store.setState(SIGNED_IN);
  store.routeBoot();
  calls.length = 0;
  store.openModule('ops');
  assert.deepEqual(calls, [['push', '/?page=maintenance']]);
  assert.equal(document.title, 'Maintenance · Hoistra');
  store.setState({ view: 'buildings' });
  assert.deepEqual(calls[calls.length - 1], ['push', '/?page=buildings']);
  assert.equal(document.title, 'Buildings · Hoistra');
});

test('a change that is not a move pushes nothing', () => {
  const store = new HoistraLogic();
  store.setState(SIGNED_IN);
  store.routeBoot();
  calls.length = 0;
  store.setState({ query: 'which lifts', paletteOpen: true });
  assert.deepEqual(calls, []);
});

test('Back restores the page the address names without pushing again', () => {
  const store = new HoistraLogic();
  store.setState(SIGNED_IN);
  store.routeBoot();
  store.setState({ view: 'buildings' });
  store.setState({ view: 'cc' });
  calls.length = 0;
  // the browser went back: the address is already the previous one
  setUrl('/?page=buildings');
  listeners.popstate({});
  assert.equal(store.state.view, 'buildings');
  assert.deepEqual(calls, []);
  setUrl('/');
  listeners.popstate({});
  assert.equal(store.state.view, 'home');
  assert.deepEqual(calls, []);
});

test('opening a deep link lands on that page, with the address only tidied', () => {
  setUrl('/?page=vendors');
  const store = new HoistraLogic();
  store.setState(SIGNED_IN);
  calls.length = 0;
  store.routeBoot();
  assert.equal(store.state.view, 'vp');
  assert.ok(!calls.some((c) => c[0] === 'push'), JSON.stringify(calls));
  assert.equal(document.title, 'Vendors · Hoistra');
});

test('a deep link opened on the sign-in gate opens once the person is in', () => {
  setUrl('/?page=compliance');
  const store = new HoistraLogic();
  store.setState({ signedIn: false, view: 'home' });
  store.routeBoot();
  assert.equal(store.state.view, 'home');
  store.setState(SIGNED_IN);
  assert.equal(store.state.view, 'cc');
});

test('a reload with a bare address keeps the page the session restored, and says so in the bar', () => {
  const store = new HoistraLogic();
  store.setState(Object.assign({ view: 'users' }, SIGNED_IN));
  calls.length = 0;
  store.routeBoot();
  assert.deepEqual(calls, [['replace', '/?page=users']]);
  assert.equal(store.state.view, 'users');
});
