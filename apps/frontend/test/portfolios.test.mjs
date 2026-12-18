// Real portfolios on the scope bar (15 Dec 2026): the company's portfolios are listed with their
// building counts; picking one resets Country and Building, narrows both lists to its buildings,
// takes its reporting currency, and goes with every read (never a write) as X-Scope-Portfolio; the
// chat is told it. An administrator creates one, names its currency and ticks its buildings.
import { test, beforeEach } from 'node:test';
import assert from 'node:assert/strict';

const mem = {};
globalThis.window = { location: { origin: 'http://test.local' }, scrollTo: () => {}, addEventListener: () => {}, removeEventListener: () => {} };
globalThis.localStorage = { getItem: (k) => (k in mem ? mem[k] : null), setItem: (k, v) => { mem[k] = String(v); }, removeItem: (k) => { delete mem[k]; } };
globalThis.WebSocket = class { constructor() { throw new Error('no sockets in tests'); } };

const P1 = '11111111-1111-1111-1111-111111111111', P2 = '22222222-2222-2222-2222-222222222222';
const LIST = { ok: true, configured: true, can_manage: true, unassigned: 1, portfolios: [
  { id: P1, name: 'US Residential Fund', owner_entity: 'Plenum', reporting_currency: 'USD', building_ids: ['b2', 'b3'], building_count: 2 },
  { id: P2, name: 'UK Commercial', owner_entity: null, reporting_currency: null, building_ids: ['b1'], building_count: 1 }] };
let calls, reply;
globalThis.fetch = async (url, opts) => {
  const u = new URL(String(url));
  const call = { method: (opts && opts.method) || 'GET', path: u.pathname, headers: (opts && opts.headers) || {}, body: opts && opts.body ? JSON.parse(opts.body) : null };
  calls.push(call);
  const body = reply(call) || { ok: true, items: [], count: 0 };
  return { ok: true, status: 200, statusText: '200', headers: { get: () => null }, text: async () => JSON.stringify(body) };
};

const client = await import('../src/api/client.js');
const { HoistraLogic } = await import('../src/logic/HoistraLogic.js');

const ACCOUNT = { id: 'u', email: 'a@x.y', role: 'admin', organization_id: 'org-1',
  buildings: [{ id: 'b1', name: 'One House', building_code: 'B-1' }, { id: 'b2', name: 'Two Plaza', building_code: 'B-2' }, { id: 'b3', name: 'Three Tower', building_code: 'B-3' }] };
let c;
const settle = () => new Promise((r) => setTimeout(r, 30));
const field = (key) => c.renderVals().scopeFields.find((f) => f.key === key);
const done = () => { clearTimeout(c._homeRetry); clearTimeout(c._homeRefresh); clearTimeout(c._enRetry); clearTimeout(c._tt); clearTimeout(c._qTimer); clearTimeout(c._ccRetry); };

beforeEach(async () => {
  Object.keys(mem).forEach((k) => delete mem[k]);
  calls = [];
  reply = (call) => (call.path.endsWith('/api/portfolios') && call.method === 'GET' ? LIST : null);
  client.setActingOrg(null); client.setScopePortfolio(null); client.setScopeCountry(null);
  c = new HoistraLogic({});
  c.scopeCountryOf = (id) => ({ b1: 'UK', b2: 'US', b3: 'US' })[id] || null;
  c.scopeCounts = () => ({ UK: 1, US: 2 });
  // The page reloads a scope change starts are other tests' business; here they only count.
  c.reloads = 0;
  c.resetLiveData = () => {}; c.loadLiveData = () => { c.reloads += 1; };
  c.setState({ signedIn: true, role: 'admin', account: ACCOUNT });
  await c.portfoliosLoad(true); await settle();
});

test('the Portfolio field lists the company portfolios with counts and currency, and Manage for an administrator', () => {
  const p = field('p');
  const opts = p.rows.filter((r) => !r.head).map((r) => [r.l, r.meta]);
  assert.deepEqual(opts, [['All portfolios', ''], ['US Residential Fund', '2 buildings · USD'], ['UK Commercial', '1 building'], ['Manage portfolios…', '']]);
  done();
});

test('picking a portfolio resets Country, narrows Country and Building, takes its currency, and rides reads only', async () => {
  c.setState({ scCountry: 'UK' });
  field('p').rows.find((r) => r.l === 'US Residential Fund').pick();
  await settle();
  assert.equal(c.state.scPortfolio, P1);
  assert.equal(c.state.scCountry, 'all');
  assert.equal(c.state.currency, 'USD');
  const countries = field('c').rows.filter((r) => !r.head && r.code).map((r) => [r.code, r.meta]);
  assert.deepEqual(countries[0], ['US', '2 buildings']);
  const blds = field('b').rows.filter((r) => !r.head).map((r) => r.l);
  assert.deepEqual(blds, ['All buildings', 'Two Plaza', 'Three Tower']);
  assert.equal(client.getScopePortfolio(), P1);
  assert.ok(c.reloads >= 1, 'every register is read again for the portfolio');
  calls = [];
  await client.apiFetch(client.BASES.opsIntelligence, '/api/energy/buildings');
  await client.apiFetch(client.BASES.opsIntelligence, '/api/energy/buildings', { method: 'POST', body: {} });
  assert.deepEqual(calls.map((x) => x.headers['X-Scope-Portfolio'] || null), [P1, null]);
  assert.match(c.scopeForChat(), /portfolio US Residential Fund/);
  done();
});

test('Reset clears the portfolio; a portfolio that no longer exists falls back to all', async () => {
  field('p').rows.find((r) => r.l === 'UK Commercial').pick();
  await settle();
  assert.equal(c.renderVals().scopeResetShow, true);
  c.renderVals().scopeReset();
  await settle();
  assert.equal(c.state.scPortfolio, 'all');
  assert.equal(client.getScopePortfolio(), null);
  c.setState({ scPortfolio: '99999999-9999-9999-9999-999999999999' });
  await c.portfoliosLoad(true); await settle();
  assert.equal(c.state.scPortfolio, 'all');
  done();
});

test('without the database columns nothing is listed and the bar says why; a user gets no Manage', async () => {
  reply = (call) => (call.path.endsWith('/api/portfolios') ? { ok: true, configured: false, portfolios: [], can_manage: false } : null);
  await c.portfoliosLoad(true); await settle();
  const p = field('p');
  assert.deepEqual(p.rows.filter((r) => !r.head).map((r) => r.l), ['All portfolios']);
  assert.match(p.note, /not set up on this database yet/);
  reply = (call) => (call.path.endsWith('/api/portfolios') ? Object.assign({}, LIST, { can_manage: false }) : null);
  await c.portfoliosLoad(true); await settle();
  assert.ok(!field('p').rows.some((r) => r.l === 'Manage portfolios…'));
  done();
});

test('an administrator creates a portfolio with its buildings; the bar re-reads the list', async () => {
  reply = (call) => {
    if (call.path.endsWith('/api/portfolios') && call.method === 'POST') return { ok: true, id: P2, name: call.body.name };
    if (call.path.endsWith('/buildings') && call.method === 'PUT') return { ok: true, building_count: call.body.building_ids.length };
    if (call.path.endsWith('/api/portfolios')) return LIST;
    return null;
  };
  field('p').rows.find((r) => r.l === 'Manage portfolios…').pick();
  assert.equal(c.state.pfOpen, true);
  let v = c.renderVals();
  v.pfNew();
  c.renderVals().setPfName({ target: { value: 'EU Office Fund' } });
  c.renderVals().setPfCurrency({ target: { value: 'EUR' } });
  c.renderVals().pfBuildings.find((b) => b.name === 'One House').toggle();
  calls = [];
  await c.renderVals().pfSave(); await settle();
  const post = calls.find((x) => x.method === 'POST');
  const put = calls.find((x) => x.method === 'PUT');
  assert.deepEqual(post.body, { name: 'EU Office Fund', owner_entity: null, reporting_currency: 'EUR' });
  assert.equal(put.path, '/backend/ops-intelligence/api/portfolios/' + P2 + '/buildings');
  assert.deepEqual(put.body, { building_ids: ['b1'] });
  // portfolio writes never carry the bar's scope
  assert.ok(!post.headers['X-Scope-Portfolio'] && !put.headers['X-Scope-Portfolio']);
  assert.match(c.renderVals().pfMsg, /^Created EU Office Fund with 1 building\./);
  assert.ok(calls.some((x) => x.method === 'GET' && x.path.endsWith('/api/portfolios')), 'the list is read again');
  done();
});

test('a refusal is said and nothing claims it was saved', async () => {
  reply = (call) => (call.method === 'POST' ? { ok: false, error: 'A portfolio called X already exists.' } : (call.path.endsWith('/api/portfolios') ? LIST : null));
  c.setState({ pfOpen: true });
  c.renderVals().pfNew();
  c.renderVals().setPfName({ target: { value: 'X' } });
  await c.renderVals().pfSave(); await settle();
  assert.match(c.renderVals().pfMsg, /^Not saved - A portfolio called X already exists\./);
  assert.equal(c.renderVals().pfMsgBad, true);
  done();
});

test('a list read disowned by a scope change is read again, not left "could not be read"', async () => {
  let first = true;
  reply = (call) => {
    if (call.path.endsWith('/api/portfolios') && call.method === 'GET') {
      // The bar changes scope while this read is in flight: api/client.js disowns its answer.
      if (first) { first = false; client.setScopeCountry('US'); }
      return LIST;
    }
    return null;
  };
  c.setState({ pfList: null });
  calls = [];
  await c.portfoliosLoad(true); await settle();
  // A moment later, not at once: the reads queued with it are disowned by the same change.
  assert.equal(c.state.pfList, null, 'never said as a failure');
  await new Promise((r) => setTimeout(r, 450));
  assert.equal(calls.filter((x) => x.method === 'GET' && x.path.endsWith('/api/portfolios')).length, 2, 'the disowned read was made again');
  assert.equal(c.state.pfList.error, '');
  assert.deepEqual(c.state.pfList.portfolios.map((x) => x.name), ['US Residential Fund', 'UK Commercial']);
  assert.ok(!field('p').note);
  client.setScopeCountry(null);
  done();
});

test('a list read disowned again and again is never said as "could not be read"', async () => {
  let n = 0;
  reply = (call) => {
    if (call.path.endsWith('/api/portfolios') && call.method === 'GET') {
      n += 1;
      if (n <= 3) client.setScopeCountry(n % 2 ? 'US' : 'UK');
      return LIST;
    }
    return null;
  };
  c.setState({ pfList: null });
  await c.portfoliosLoad(true);
  for (let i = 0; i < 3; i += 1) {
    assert.ok(!(c.state.pfList && c.state.pfList.error), 'no "could not be read" while it retries');
    await new Promise((r) => setTimeout(r, 400 * (i + 1) + 60));
  }
  assert.equal(n, 4);
  assert.deepEqual(c.state.pfList.portfolios.map((x) => x.name), ['US Residential Fund', 'UK Commercial']);
  client.setScopeCountry(null);
  done();
});

test('a building picked on the bar rides every read as X-Scope-Building; a new portfolio or country lets it go', async () => {
  field('b').rows.find((r) => r.l === 'Two Plaza').pick();
  await settle();
  assert.equal(c.state.scBuilding, 'b2');
  assert.equal(client.getScopeBuilding(), 'b2');
  calls = [];
  await client.apiFetch(client.BASES.opsIntelligence, '/api/energy/buildings');
  assert.equal(calls[0].headers['X-Scope-Building'], 'b2');
  field('p').rows.find((r) => r.l === 'UK Commercial').pick();
  await settle();
  assert.equal(c.state.scBuilding, 'all', 'a new portfolio starts the building over');
  field('b').rows.find((r) => r.l === 'One House').pick(); await settle();
  c.scopeSave({ scCountry: 'UK' }); await settle();
  assert.equal(c.state.scBuilding, 'all', 'so does a new country');
  done();
});

test('a superadmin viewing a company sends the bar with its reads (the services scope that company)', async () => {
  client.setActingOrg('99999999-9999-9999-9999-999999999999');
  c.setState({ viewOrgId: '99999999-9999-9999-9999-999999999999' });
  field('p').rows.find((r) => r.l === 'US Residential Fund').pick();
  await settle();
  calls = [];
  await client.apiFetch(client.BASES.opsIntelligence, '/api/energy/buildings');
  assert.equal(calls[0].headers['X-Scope-Portfolio'], P1);
  client.setActingOrg(null);
  done();
});
