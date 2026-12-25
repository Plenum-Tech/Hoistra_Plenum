// buildingsGraph — the section under a row of the Buildings list reads one building's graph
// (GET /buildings/{id}/graph) and must not flood the gateway doing it: a building that is gone
// or a signed-out reader is asked about once, and a server error a bounded number of times.
// Read-only, so this exercises the real controller against a mocked fetch. (Until 25 Dec 2026
// the section also read /cost-drivers for a "What it is costing" table; that table is gone.)
import { test, beforeEach } from 'node:test';
import assert from 'node:assert/strict';

const mem = {};
globalThis.window = {
  location: { origin: 'http://test.local' }, scrollTo: () => {},
  addEventListener: () => {}, removeEventListener: () => {},
  localStorage: { getItem: (k) => (k in mem ? mem[k] : null), setItem: (k, v) => { mem[k] = String(v); }, removeItem: (k) => { delete mem[k]; } }
};
globalThis.WebSocket = class { constructor() { throw new Error('no sockets in tests'); } };

let handlers;
globalThis.fetch = async (url) => {
  const u = new URL(String(url));
  const h = handlers[u.pathname];
  if (!h) throw new TypeError('Failed to fetch: no handler for ' + u.pathname);
  const [status, body] = typeof h === 'function' ? h(u) : h;
  return { ok: status >= 200 && status < 300, status: status, statusText: String(status), text: async () => JSON.stringify(body) };
};

const { HoistraLogic } = await import('../src/logic/HoistraLogic.js');

const ID = 'b0000000-0000-0000-0000-000000000001';
const GRAPH_PATH = '/backend/ops-intelligence/api/energy/buildings/' + ID + '/graph';

let c;
beforeEach(() => {
  Object.keys(mem).forEach((k) => { delete mem[k]; });
  handlers = { [GRAPH_PATH]: () => [200, { branches: [] }] };
  c = new HoistraLogic();
  c.setState({ signedIn: true, view: 'buildings', role: 'user' });
});
const cleanup = () => { clearInterval(c._orchTick); clearTimeout(c._tt); };
const settle = () => new Promise((r) => setTimeout(r, 20));

test('a building that is gone is asked about once, not on every render', async () => {
  // The failure this exists for: an error was cached, the guard read "cached and not an
  // error", so the next render counted it as nothing cached and asked again — immediately,
  // for as long as the tab stayed open. One deleted building code put the gateway under a
  // request per frame from every tab.
  let graphCalls = 0;
  handlers[GRAPH_PATH] = () => { graphCalls += 1; return [404, { detail: { ok: false, reason: 'building_not_found' } }]; };

  c.bgToggle(ID);
  await settle();
  assert.equal(graphCalls, 1);

  // Whatever re-renders next must not turn a settled "no" back into a question.
  for (let i = 0; i < 5; i += 1) { c.bgLoad(ID); await settle(); }
  assert.equal(graphCalls, 1, 'a 404 is final — the building is gone and asking again cannot change that');
  cleanup();
});

test('a 401 is not retried either — signing in is what fixes it, not asking again', async () => {
  let calls = 0;
  handlers[GRAPH_PATH] = () => { calls += 1; return [401, { detail: { ok: false, reason: 'missing_token' } }]; };
  c.bgToggle(ID);
  await settle();
  for (let i = 0; i < 4; i += 1) { c.bgLoad(ID); await settle(); }
  assert.equal(calls, 1);
  cleanup();
});

test('a server error IS retried, but a bounded number of times', async () => {
  // A 5xx or a dropped connection may genuinely differ next time — a restart mid-request is
  // the ordinary case — so these are worth re-asking. Bounded, so a service that stays down
  // does not become the same flood by another route.
  let calls = 0;
  handlers[GRAPH_PATH] = () => { calls += 1; return [503, { detail: 'restarting' }]; };
  c.bgToggle(ID);
  await settle();
  for (let i = 0; i < 8; i += 1) { c.bgLoad(ID); await settle(); }
  assert.ok(calls > 1, 'a transient failure is worth asking about again');
  assert.ok(calls <= 3, 'but not without end — got ' + calls);
  cleanup();
});
