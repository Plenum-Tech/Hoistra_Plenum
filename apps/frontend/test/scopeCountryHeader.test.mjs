// The scope bar's country goes with the requests (api/client.js, 14 Dec 2026): every read, and
// the two services whose reads and questions are POSTs. A write elsewhere is never narrowed. A
// superadmin viewing a company sends it too (15 Dec 2026).
import { test, beforeEach } from 'node:test';
import assert from 'node:assert/strict';

globalThis.window = { location: { origin: 'http://test.local' } };
let calls;
globalThis.fetch = async (url, opts) => {
  calls.push({ method: (opts && opts.method) || 'GET', path: new URL(String(url)).pathname, headers: (opts && opts.headers) || {} });
  return { ok: true, status: 200, statusText: '200', text: async () => '{}' };
};

const { apiFetch, BASES, configureAuth, setActingOrg, setScopeCountry, getScopeCountry } = await import('../src/api/client.js');
const sent = () => calls.map((c) => c.headers['X-Scope-Country'] || null);

beforeEach(() => { calls = []; configureAuth({ getToken: () => null, refresh: null, onTerminal: null }); setActingOrg(null); setScopeCountry(null); });

test('no country: no header', async () => {
  await apiFetch(BASES.opsIntelligence, '/api/energy/buildings');
  assert.deepEqual(sent(), [null]);
});

test('a country goes with every read, and with POSTs to svc-udr and the orchestrator only', async () => {
  assert.equal(setScopeCountry('US'), true);
  assert.equal(setScopeCountry('US'), false, 'the same country is not a change');
  assert.equal(getScopeCountry(), 'US');
  await apiFetch(BASES.opsIntelligence, '/api/energy/buildings');
  await apiFetch(BASES.workOrder, '/api/maintenance/decisions');
  await apiFetch(BASES.udr, '/api/tables/query/select', { method: 'POST', body: {} });
  await apiFetch(BASES.deepAgents, '/api/workflow/run-stateful', { method: 'POST', body: {} });
  await apiFetch(BASES.opsIntelligence, '/api/energy/buildings', { method: 'POST', body: {} });
  await apiFetch(BASES.workOrder, '/api/work-orders', { method: 'POST', body: {} });
  assert.deepEqual(sent(), ['US', 'US', 'US', 'US', null, null]);
});

test('it goes while a superadmin views a company too, and "all" clears it', async () => {
  // 15 Dec 2026: the services work the scope out for the company in view, so it is sent.
  setScopeCountry('UK');
  setActingOrg('11111111-1111-1111-1111-111111111111');
  await apiFetch(BASES.opsIntelligence, '/api/energy/buildings');
  setActingOrg(null);
  setScopeCountry('all');
  await apiFetch(BASES.opsIntelligence, '/api/energy/buildings');
  assert.deepEqual(sent(), ['UK', null]);
});
