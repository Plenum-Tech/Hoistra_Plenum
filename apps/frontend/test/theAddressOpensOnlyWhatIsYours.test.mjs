// The address opens only what is yours (27 Nov 2026 pre-push review of logic/routing.js).
//
// The first cut of "the address follows the view" opened whatever a link named:
//  - a conversation by id, though this browser's session store is one array shared by every
//    account that ever signed in here, so Back (or a pasted link) could show another account's
//    transcript and carry on their thread;
//  - a conversation this browser did not hold, by keeping the last transcript under the new id,
//    so the next question filed both conversations as one;
//  - the Admin-view pages (Users & access, Integrations, Audit trail, Hoist Crons, Chat memory,
//    Hoist Traces, Skill lab) for any signed-in account, and without their loads;
//  - a module page the chosen instance does not hold.
// And it let Back act on the sign-in gate and the instance picker, stopped startup on a link that
// threw, made a new conversation's id a second history entry, wrote the question asked into
// the address, left the bar naming a page Back was refused, and erased a link opened on the gate.
import { test, beforeEach } from 'node:test';
import assert from 'node:assert/strict';

const calls = [];
const listeners = {};
const loc = { origin: 'http://test.local', pathname: '/', search: '' };
function setUrl(url) { const i = url.indexOf('?'); loc.search = i < 0 ? '' : url.slice(i); }
globalThis.window = {
  location: loc, scrollTo: () => {}, innerWidth: 1470,
  addEventListener: (type, fn) => { listeners[type] = fn; },
  removeEventListener: (type, fn) => { if (listeners[type] === fn) delete listeners[type]; },
  history: {
    pushState: (st, t, url) => { calls.push(['push', url]); setUrl(url); },
    replaceState: (st, t, url) => { calls.push(['replace', url]); setUrl(url); }
  }
};
globalThis.document = { title: '', addEventListener: () => {}, removeEventListener: () => {} };
globalThis.fetch = () => Promise.reject(new TypeError('Failed to fetch'));
globalThis.WebSocket = class { constructor() { throw new Error('no sockets in tests'); } };
globalThis.cancelAnimationFrame = () => {};

const { placeFor } = await import('../src/logic/routing.js');
const { HoistraLogic } = await import('../src/logic/HoistraLogic.js');

const ME = 'a@b.c';
const ADMIN = { signedIn: true, refreshToken: 'x', account: { id: 'u1', email: ME, role: 'admin', status: 'active' } };
const USER = { signedIn: true, refreshToken: 'x', role: 'user', account: { id: 'u2', email: ME, role: 'user', status: 'active' } };
const CONSULTANT = { signedIn: true, refreshToken: 'x', role: 'user', account: { id: 'u3', email: ME, role: 'user', access_role: 'consultant', status: 'active' } };
const turn = (text) => ({ role: 'you', text });
const chat = (id, owner, text) => ({ id, title: text, kind: 'chat', owner, viewOrgId: null, at: Date.now(), createdAt: Date.now(), turns: [turn(text)] });

function boot(state, url) {
  setUrl(url || '/');
  const store = new HoistraLogic();
  store.flash = () => {};
  store.chatConnect = () => {};
  store.setState(state);
  calls.length = 0;
  store.routeBoot();
  return store;
}
const said = (store) => (store.state.ccChat || []).map((m) => m.text);

beforeEach(() => { calls.length = 0; loc.search = ''; loc.pathname = '/'; document.title = ''; for (const k of Object.keys(listeners)) delete listeners[k]; });

// ── conversations ───────────────────────────────────────────────────────────────────────

test('a link to another account\'s conversation does not open it', () => {
  const store = boot(Object.assign({ sessions: [chat('s-theirs', 'someone@else.co', 'their secret question')] }, ADMIN), '/?page=chat&session=s-theirs');
  assert.notEqual(store.state.sessionId, 's-theirs');
  assert.ok(!said(store).includes('their secret question'), JSON.stringify(said(store)));
});

test('Back to another account\'s conversation does not open it either', () => {
  const store = boot(Object.assign({ sessions: [chat('s-theirs', 'someone@else.co', 'their secret question')] }, ADMIN), '/');
  setUrl('/?page=chat&session=s-theirs');
  listeners.popstate({});
  assert.notEqual(store.state.sessionId, 's-theirs');
  assert.ok(!said(store).includes('their secret question'));
});

test('your own conversation opens by its link', () => {
  const store = boot(Object.assign({ sessions: [chat('s-mine', ME, 'my question')] }, ADMIN), '/?page=chat&session=s-mine');
  assert.equal(store.state.view, 'chat');
  assert.equal(store.state.sessionId, 's-mine');
  assert.deepEqual(said(store), ['my question']);
});

test('a link to a conversation this browser does not hold opens a fresh one, not the last one under its id', () => {
  const store = boot(Object.assign({ sessions: [chat('s-old', ME, 'old question')], sessionId: 's-old', ccChat: [turn('old question')] }, ADMIN), '/?page=chat&session=s-new');
  assert.equal(store.state.view, 'chat');
  assert.equal(store.state.sessionId, null, 'the old transcript must not be filed under the new id');
  assert.deepEqual(said(store), []);
});

test('…and opens it when the list it is in arrives, if nothing has been asked meanwhile', () => {
  const store = boot(Object.assign({ sessions: [] }, ADMIN), '/?page=chat&session=s-later');
  assert.equal(store.state.sessionId, null);
  store.setState({ sessions: [chat('s-later', ME, 'asked on another device')] });
  assert.equal(store.state.sessionId, 's-later');
  assert.deepEqual(said(store), ['asked on another device']);
});

test('a new conversation getting its id is the same page, not a second history entry', () => {
  const store = boot(Object.assign({ view: 'chat', sessionId: null, ccChat: [] }, ADMIN), '/?page=chat');
  calls.length = 0;
  store.setState({ sessionId: 's-n1' });
  assert.deepEqual(calls, [['replace', '/?page=chat&session=s-n1']]);
});

// ── who may stand where ─────────────────────────────────────────────────────────────────

test('an Admin-view page opens by link only for an account that can administer, and in Admin view', () => {
  for (const who of [USER, CONSULTANT]) {
    for (const slug of ['users', 'integrations', 'audit', 'crons', 'memories', 'traces', 'skill-lab']) {
      const store = boot(Object.assign({ view: 'home' }, who), '/?page=' + slug);
      assert.equal(store.state.view, 'home', who.account.access_role || 'user' + ' on ' + slug);
      assert.equal(loc.search, '', 'the bar names the page shown, not the refused link: ' + slug);
    }
  }
  const store = boot(Object.assign({ view: 'home', role: 'user' }, ADMIN), '/?page=users');
  assert.equal(store.state.view, 'users');
  assert.equal(store.state.role, 'admin');
});

test('an Admin-view page opened by link loads its list, as its own opener does', () => {
  setUrl('/?page=traces');
  const store = new HoistraLogic();
  let loaded = 0;
  store.tpLoad = () => { loaded += 1; };
  store.setState(Object.assign({ view: 'home' }, ADMIN));
  store.routeBoot();
  assert.equal(store.state.view, 'traces');
  assert.equal(loaded, 1);
});

test('a page the chosen instance does not hold is not opened by link', () => {
  // Ops Brain: Buildings, Maintenance, Vendors - no Energy, no Compliance.
  const store = boot(Object.assign({ view: 'home', instance: 'ops' }, USER), '/?page=energy');
  assert.equal(store.state.view, 'home');
  const ok = boot(Object.assign({ view: 'home', instance: 'ops' }, USER), '/?page=maintenance');
  assert.equal(ok.state.view, 'module');
  assert.equal(ok.state.module, 'ops');
});

// ── the gate and the picker ─────────────────────────────────────────────────────────────

test('Back on the sign-in gate changes nothing behind it', () => {
  const store = boot({ signedIn: false, view: 'home' }, '/');
  setUrl('/?page=compliance');
  listeners.popstate({});
  assert.equal(store.state.view, 'home');
  store.setState(ADMIN);
  assert.equal(store.state.view, 'home', 'a Back on the gate is not a link to follow after sign-in');
});

test('Back on the instance picker keeps the picker', () => {
  const store = boot(Object.assign({ view: 'instances', instance: null }, USER), '/');
  setUrl('/?page=vendors');
  listeners.popstate({});
  assert.equal(store.state.view, 'instances');
  assert.equal(loc.search, '', 'the bar says where they are');
});

test('a link opened on the gate stays in the bar until it is used', () => {
  const store = boot({ signedIn: false, view: 'home' }, '/?page=compliance');
  assert.equal(loc.search, '?page=compliance', JSON.stringify(calls));
  store.setState(ADMIN);
  assert.equal(store.state.view, 'cc');
  assert.equal(loc.search, '?page=compliance');
});

// ── robustness ──────────────────────────────────────────────────────────────────────────

test('a link that throws while it opens leaves startup and Back working', () => {
  setUrl('/?page=maintenance');
  const store = new HoistraLogic();
  store.setState(Object.assign({ view: 'home' }, ADMIN));
  store.openModule = () => { throw new Error('boom'); };
  assert.doesNotThrow(() => store.routeBoot());
  assert.equal(typeof listeners.popstate, 'function');
});

test('Back to a page that is refused leaves the bar on the page shown', () => {
  const store = boot(Object.assign({ sessions: [chat('s-a', ME, 'a'), chat('s-b', ME, 'b')], view: 'chat', sessionId: 's-a', ccChat: [turn('a')], ccBusy: true }, ADMIN), '/?page=chat&session=s-a');
  setUrl('/?page=chat&session=s-b');
  listeners.popstate({});
  assert.equal(store.state.sessionId, 's-a', 'a running answer is not swapped out');
  assert.equal(loc.search, '?page=chat&session=s-a');
});

test('the question asked is not written into the address or the history', () => {
  assert.equal(placeFor({ view: 'answer', askedQuery: 'which lifts at Harbour Point are overdue' }), '?page=answer');
  const store = boot(Object.assign({ view: 'home' }, ADMIN), '/');
  store.ask('which lifts at Harbour Point are overdue');
  assert.ok(calls.every((c) => !/lifts|Harbour/.test(c[1])), JSON.stringify(calls));
});

test('the shell stops listening for Back when it unmounts', () => {
  const store = boot(Object.assign({ view: 'home' }, ADMIN), '/');
  assert.equal(typeof listeners.popstate, 'function');
  store.componentWillUnmount();
  assert.equal(listeners.popstate, undefined);
});
