// The scope bar's Building and Country lists do not depend on the register on screen (15 Dec 2026).
// Every scope change empties the building register and reads it again (10-20 s), and once it
// answers it holds only the narrowed buildings. Portfolio nnn + United Kingdom showed only
// "All buildings" while it reloaded, though two of nnn's three buildings are in the UK: the
// bar looked each building's country up in the emptied register. It now keeps the company's
// buildings with their country and region, per company, on this device.
import { test, beforeEach } from 'node:test';
import assert from 'node:assert/strict';

const mem = {};
globalThis.window = { location: { origin: 'http://test.local' }, scrollTo: () => {}, addEventListener: () => {}, removeEventListener: () => {} };
globalThis.localStorage = { getItem: (k) => (k in mem ? mem[k] : null), setItem: (k, v) => { mem[k] = String(v); }, removeItem: (k) => { delete mem[k]; } };
globalThis.WebSocket = class { constructor() { throw new Error('no sockets in tests'); } };

const P = '33333333-3333-3333-3333-333333333333';
const LIST = { ok: true, configured: true, can_manage: true, unassigned: 0, portfolios: [
  { id: P, name: 'nnn', owner_entity: null, reporting_currency: null, building_ids: ['b1', 'b2', 'b3'], building_count: 3 }] };
globalThis.fetch = async (url, opts) => {
  const u = new URL(String(url));
  const body = u.pathname.endsWith('/api/portfolios') && (!opts || !opts.method || opts.method === 'GET') ? LIST : { ok: true, items: [], count: 0 };
  return { ok: true, status: 200, statusText: '200', headers: { get: () => null }, text: async () => JSON.stringify(body) };
};

const client = await import('../src/api/client.js');
const { HoistraLogic } = await import('../src/logic/HoistraLogic.js');

const { shapeLiveBuilding } = await import('../src/logic/buildingsLive.js');
const ROW = (id, name, cc, region) => shapeLiveBuilding({ building_id: id, code: id.toUpperCase(), name, country_code: cc, region }, 0);
const REGISTER = [ROW('b1', 'ABC', 'UK', 'Leeds'), ROW('b2', 'Aire Mill Court', 'UK', 'Leeds'), ROW('b3', '1001 Pennsylvania Avenue', 'US', 'DC'), ROW('b4', 'Outside House', 'UK', 'London')];
const ACCOUNT = { id: 'u', email: 'a@x.y', role: 'admin', organization_id: 'org-1',
  buildings: REGISTER.map((r) => ({ id: r.buildingId, name: r.name, building_code: r.code })) };
const settle = () => new Promise((r) => setTimeout(r, 30));
const quiet = (c) => { ['_homeRetry', '_homeRefresh', '_enRetry', '_tt', '_qTimer', '_ccRetry'].forEach((k) => clearTimeout(c[k])); };

let c;
const field = (key) => c.renderVals().scopeFields.find((f) => f.key === key);
const listed = (key) => field(key).rows.filter((r) => !r.head).map((r) => r.l);

const boot = async (state) => {
  const x = new HoistraLogic({});
  x.resetLiveData = () => {}; x.loadLiveData = () => {};
  x.setState(Object.assign({ signedIn: true, role: 'admin', account: ACCOUNT }, state || {}));
  await x.portfoliosLoad(true); await settle();
  // A read disowned by the bar's own change is read again a moment later (portfolios.js).
  for (let i = 0; i < 40 && !(x.state.pfList && x.state.pfList.configured); i += 1) await settle();
  return x;
};

beforeEach(async () => {
  Object.keys(mem).forEach((k) => delete mem[k]);
  client.setActingOrg(null); client.setScopePortfolio(null); client.setScopeCountry(null); client.setScopeBuilding(null);
  c = await boot();
  // The register read once with nothing on the bar: the bar learns every building's country.
  c.setState({ bldLive: REGISTER });
  c.renderVals();
});

test('portfolio + country lists the portfolio buildings in that country while the register is read again', async () => {
  field('p').rows.find((r) => r.l === 'nnn').pick(); await settle();
  // A scope change empties the register and reads it again.
  c.setState({ bldLive: null, bldLoading: true });
  const countries = field('c').rows.filter((r) => !r.head && r.code && r.meta).map((r) => [r.code, r.meta]);
  assert.deepEqual(countries, [['UK', '2 buildings'], ['US', '1 building']]);
  c.scopeSave({ scCountry: 'UK' }); await settle();
  c.setState({ bldLive: null, bldLoading: true });
  assert.deepEqual(listed('b'), ['All buildings', 'ABC', 'Aire Mill Court']);
  assert.equal(field('b').note, '');
  // The narrowed register answers: the same two, with their region beside them.
  c.setState({ bldLive: [REGISTER[0], REGISTER[1]], bldLoading: false });
  assert.deepEqual(listed('b'), ['All buildings', 'ABC', 'Aire Mill Court']);
  assert.equal(field('b').rows.find((r) => r.l === 'ABC').meta, 'Leeds');
  quiet(c);
});

test('a superadmin viewing the company gets the same lists from the kept register', async () => {
  c = await boot({ account: Object.assign({}, ACCOUNT, { role: 'superadmin' }), viewOrgId: 'org-1' });
  c.setState({ bldLive: REGISTER }); c.renderVals();
  field('p').rows.find((r) => r.l === 'nnn').pick(); await settle();
  c.scopeSave({ scCountry: 'UK' }); await settle();
  c.setState({ bldLive: null, bldLoading: true });
  assert.deepEqual(listed('b'), ['All buildings', 'ABC', 'Aire Mill Court']);
  quiet(c);
});

test('a later visit that opens already narrowed still lists them, from this device', async () => {
  c = await boot({ account: Object.assign({}, ACCOUNT, { role: 'superadmin' }), viewOrgId: 'org-1' });
  c.setState({ bldLive: REGISTER }); c.renderVals();
  const next = await boot({ account: Object.assign({}, ACCOUNT, { role: 'superadmin' }), viewOrgId: 'org-1', scPortfolio: P, scCountry: 'UK', bldLoading: true });
  c = next;
  assert.deepEqual(listed('b'), ['All buildings', 'ABC', 'Aire Mill Court']);
  quiet(c);
});

test('a scope with no building says so, and says it is reading while it is', async () => {
  field('p').rows.find((r) => r.l === 'nnn').pick(); await settle();
  c.scopeSave({ scCountry: 'AE' }); await settle();
  c.setState({ bldLive: [], bldLoading: false });
  assert.deepEqual(listed('b'), ['All buildings']);
  assert.match(field('b').note, /No buildings in this scope/);
  // Another company, nothing kept for it yet, register still reading.
  c.setState({ account: Object.assign({}, ACCOUNT, { organization_id: 'org-2' }), bldLive: null, bldLoading: true });
  assert.equal(field('b').note, 'Reading buildings…');
  quiet(c);
});

test('a narrowed read updates the country it holds, and never shrinks the kept list', async () => {
  field('p').rows.find((r) => r.l === 'nnn').pick(); await settle();
  c.setState({ bldLive: [ROW('b3', '1001 Pennsylvania Avenue', 'CA', 'Ontario')] });
  c.renderVals();
  assert.equal(c.scopeKnown().list.length, 4);
  assert.equal(c.scopeCountryOf('b3'), 'CA');
  c.setState({ bldLive: null });
  assert.equal(c.scopeCountryOf('b3'), 'CA');
  assert.equal(c.scopeCountryOf('b4'), 'UK');
  quiet(c);
});
