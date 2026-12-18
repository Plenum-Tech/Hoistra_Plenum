// Hoistra v2 changes, 14 Dec 2026 (Aasim's call): every Home card opens something, a back path
// under the top bar, the navigator's most-used order, and the global scope bar (section 2).
import { test, beforeEach } from 'node:test';
import assert from 'node:assert/strict';

const mem = {};
globalThis.window = { location: { origin: 'http://test.local' }, scrollTo: () => {}, addEventListener: () => {}, removeEventListener: () => {} };
globalThis.localStorage = { getItem: (k) => (k in mem ? mem[k] : null), setItem: (k, v) => { mem[k] = String(v); }, removeItem: (k) => { delete mem[k]; } };
globalThis.fetch = () => Promise.reject(new TypeError('Failed to fetch'));
globalThis.WebSocket = class { constructor() { throw new Error('no sockets in tests'); } };

const { HoistraLogic } = await import('../src/logic/HoistraLogic.js');
const { loadScope } = await import('../src/logic/scope.js');
const { shapeLiveBuilding } = await import('../src/logic/buildingsLive.js');

let c;
beforeEach(() => { Object.keys(mem).forEach((k) => delete mem[k]); c = new HoistraLogic({}); });
const done = () => { clearInterval(c._orchTick); clearTimeout(c._tt); clearTimeout(c._homeRetry); clearTimeout(c._ccRetry); clearTimeout(c._qTimer); };

test('every Home card opens something; three ask their question', () => {
  const asked = [];
  c.askNew = (q) => asked.push(q);
  const v = c.renderVals();
  for (const k of ['scoreOpen', 'expOpen', 'pnlOpen', 'openOwed', 'pvOpen']) assert.equal(typeof v[k], 'function', k);
  v.scoreOpen(); v.expOpen(); v.pnlOpen();
  assert.deepEqual(asked, ['What is driving my Hoist Score?', 'What is my regulatory exposure, by regulation pack?', 'Show my portfolio P&L against budget']);
  done();
});

test('the navigator keeps its order, Value Ledger last', () => {
  c.setState({ role: 'user' });
  assert.deepEqual(c.renderVals().navSections.map((n) => n.label), ['Buildings', 'Compliance', 'Vendors', 'Energy', 'Assets', 'Maintenance', 'Value Ledger']);
  done();
});

test('the back path follows each page walked, cuts back on a return, and clears at Home', () => {
  c.setState({ signedIn: true, view: 'home' });
  c.setState({ view: 'cc' });
  c.setState({ view: 'vp' });
  c.setState({ view: 'module', module: 'energy' });
  let v = c.renderVals();
  assert.equal(v.trailShow, true);
  assert.deepEqual(v.trailItems.map((t) => t.label), ['Home', 'Compliance', 'Vendors', 'Energy']);
  assert.equal(v.trailItems[3].here, true);
  v.trailItems[1].go();
  assert.equal(c.state.view, 'cc');
  v = c.renderVals();
  assert.deepEqual(v.trailItems.map((t) => t.label), ['Home', 'Compliance'], 'going back cuts the path there');
  v.trailItems[0].go();
  assert.equal(c.state.view, 'home');
  assert.equal(c.renderVals().trailShow, false);
  assert.deepEqual(c.state.trail, []);
  done();
});

test('scope: the prototype\'s five fields; Country narrows Building, persists, and resets', () => {
  const live = [['b1', 'One', 'UK'], ['b2', 'Two', 'US'], ['b3', 'Three', 'US']].map(([id, name, cc], i) => shapeLiveBuilding({ building_id: id, name, country_code: cc }, i));
  const picked = [];
  c.authSelectBuilding = (id) => picked.push(id);
  c.setState({ bldLive: live, account: { id: 'u', buildings: [{ id: 'b1', name: 'One' }, { id: 'b2', name: 'Two' }, { id: 'b3', name: 'Three' }], selected_building_id: null } });
  let v = c.renderVals();
  assert.deepEqual(v.scopeFields.map((f) => f.label + ': ' + f.display), ['Portfolio: All portfolios', 'Country: All countries', 'Building: All buildings', 'Period: Year to date', 'Currency: GBP']);
  const f = (k) => c.renderVals().scopeFields.find((x) => x.key === k);
  // Portfolio is a real field (15 Dec 2026): it opens and lists the company portfolios.
  // Portfolio opens its list now (15 Dec 2026: real portfolios), and closes again.
  f('p').toggle();
  assert.equal(c.state.scOpen, 'p');
  f('p').toggle();
  assert.equal(c.state.scOpen, null);
  f('c').toggle();
  const rows = f('c').rows;
  assert.deepEqual(rows.filter((r) => r.head).map((r) => r.title), ['In your portfolio', 'All countries']);
  assert.deepEqual(rows.filter((r) => !r.head).slice(0, 3).map((r) => r.l + ' ' + r.meta), ['All countries ', 'United Kingdom 1 building', 'United States 2 buildings']);
  assert.equal(f('c').search, true, 'forty countries: searchable');
  rows.find((r) => r.code === 'US').pick();
  assert.equal(c.state.scCountry, 'US');
  assert.deepEqual(f('b').rows.filter((r) => !r.head && r.l !== 'All buildings').map((r) => r.l), ['Two', 'Three'], 'Building lists the country\'s');
  f('b').rows.find((r) => r.l === 'Two').pick();
  assert.deepEqual(picked, ['b2']);
  f('t').rows.find((r) => r.l === 'Last 7 days').pick();
  f('$').rows.find((r) => r.code === 'USD').pick();
  assert.deepEqual(loadScope(), { scPortfolio: 'all', scCountry: 'US', scBuilding: 'b2', scPeriod: '7d', currency: 'USD' }, 'kept for the next visit');
  assert.equal(c.renderVals().scopeResetShow, true);
  c.renderVals().scopeReset();
  assert.equal(c.state.scCountry, 'all');
  done();
});

test('a stored scope with unknown values falls back to the defaults', () => {
  mem['hoistra.scope.v2'] = JSON.stringify({ c: 'UK', t: 'decade', currency: 'XYZ' });
  assert.deepEqual(loadScope(), { scPortfolio: 'all', scCountry: 'UK', scBuilding: 'all', scPeriod: 'ytd', currency: 'GBP' });
});

test('the orchestrator is told the scope, and nothing when there is none', async () => {
  const client = await import('../src/api/client.js');
  assert.equal(c.scopeForChat(), '');
  c.setState({ scCountry: 'US', scPeriod: '7d', currency: 'USD', account: { id: 'u', buildings: [{ id: 'b2', name: 'Two' }], selected_building_id: 'b2' } });
  // The country the reads carry, as scopeAfterChange sets it when the bar changes.
  client.setScopeCountry('US');
  const said = c.scopeForChat();
  assert.match(said, /country United States, building Two, period the last 7 days/);
  assert.match(said, /Answer only for that scope/);
  // Amounts as the records hold them: the page converts pounds itself, so the model converts nothing
  // (15 Dec 2026: a USD amount told "records hold money in GBP" would be converted at the pound's rate).
  assert.match(said, /reporting currency is USD\. Write every amount exactly as the records give it, in its own currency, and never convert one/);
  assert.ok(!/1 GBP =/.test(said));
  client.setScopeCountry('all');
  done();
});

test('the orchestrator is told the scope for a superadmin viewing a company too, and nothing in the console', async () => {
  const client = await import('../src/api/client.js');
  // 15 Dec 2026: a superadmin viewing a company is narrowed by the bar like anyone (every service
  // works the scope out for the company in view), so the chat is told it.
  c.setState({ role: 'superadmin', scCountry: 'US', scPeriod: 'ytd', currency: 'GBP', account: { id: 'u', role: 'superadmin', buildings: [] } });
  client.setActingOrg('org-x');
  client.setScopeCountry('US');
  try { assert.match(c.scopeForChat(), /country United States/); } finally { client.setActingOrg(null); }
  // The Super Admin console is not a company's view: nothing is claimed there.
  c.setState({ saOn: true });
  assert.equal(c.scopeForChat(), '');
  c.setState({ saOn: false });
  client.setScopeCountry('all');
  done();
});

test('Platform value: cost is the credits used, payback is not claimed, and the period is named', () => {
  c.setState({ homeRaw: { value: { year: 2026, ledger: { total_detected: 2660000, total_saved: 0, counted_modules: 1, modules: [] }, pnl: { heads: [] } } },
    usageRaw: { totals: { credits_total: 1240 } } });
  let v = c.renderVals();
  assert.equal(v.pvCost, '1,240 credits');
  assert.equal(v.pvPayback, '—', 'a credit has no price, so no payback is claimed');
  assert.match(v.pvSub, /2026$/);
  c.setState({ scPeriod: 'mtd' });
  v = c.renderVals();
  assert.match(v.pvSub, /month to date$/);
  assert.equal(v.periodShort, 'MTD');
  done();
});

test('the period a dated read is given: a key, a start, and a day count', () => {
  const at = new Date('2026-12-14T09:30:00Z');
  assert.deepEqual(c.scopePeriod(at), { key: 'ytd', q: { period: 'ytd' }, from: '2026-01-01T00:00:00.000Z', days: 348 });
  c.setState({ scPeriod: '7d' });
  assert.deepEqual(c.scopePeriod(at), { key: '7d', q: { period: '7d' }, from: '2026-12-08T00:00:00.000Z', days: 7 });
  c.setState({ scPeriod: 'qtd' });
  assert.equal(c.scopePeriod(at).from, '2026-10-01T00:00:00.000Z');
  c.setState({ scPeriod: '12m' });
  assert.equal(c.scopePeriod(at).days, 365);
  done();
});

test('Critical reads every decision owed, not the page\'s period', () => {
  const row = (wo) => ({ work_order: wo, asset: 'Chiller', building: 'One', state: 'Blocked', source: 'Maintenance', priority: 'P1', detail: 'held' });
  c.setState({ mxRaw: { decisions: { decisions: [row('WO-NEW')] }, decisionsAll: { decisions: [row('WO-NEW'), row('WO-OLD')] } } });
  const titles = c.queueModel().items.map((i) => i.title);
  assert.equal(titles.length, 2);
  assert.ok(titles.some((t) => /WO-OLD/.test(t)), 'the older decision is still in Critical');
  done();
});

test('the pages\' own filters follow the bar: Compliance console and Energy chips', () => {
  c.setState({ ccCountries: ['UK'], ccStates: ['London'], ccBuildings: ['One'] });
  c.scopeSave({ scCountry: 'US' });
  assert.deepEqual([c.state.ccCountries, c.state.ccStates, c.state.ccBuildings, c.state.eScope], [['US'], [], [], ['US']]);
  c.scopeSave({ scCountry: 'JP' });
  assert.deepEqual(c.state.eScope, [], 'a country Energy has no pack for leaves its chips on all');
  c.scopeSave({ scCountry: 'all' });
  assert.deepEqual([c.state.ccCountries, c.state.eScope], [[], []]);
  // The Compliance Engine instance keeps its own area scoping.
  c.setState({ instance: 'comp', ccCountries: ['AE'] });
  c.scopeSave({ scCountry: 'US' });
  assert.deepEqual(c.state.ccCountries, ['AE']);
  done();
});
