// The Hoist Graph keeps the look it always had (Hussain, 25 Dec 2026: "it should be like before,
// just add the respective things only if the building have them"): a hub, its branches round it,
// the picked branch opened into its tables. What these hold: every building has a hub, a branch
// or a table appears only where the building has records in it, and nothing sits on anything.
import { test, beforeEach } from 'node:test';
import assert from 'node:assert/strict';

const mem = {};
globalThis.window = { location: { origin: 'http://test.local' }, scrollTo: () => {}, addEventListener: () => {}, removeEventListener: () => {} };
globalThis.localStorage = { getItem: (k) => (k in mem ? mem[k] : null), setItem: (k, v) => { mem[k] = String(v); }, removeItem: (k) => { delete mem[k]; } };
globalThis.WebSocket = class { constructor() { throw new Error('no sockets in tests'); } };

const G = await import('../src/logic/graphCanvas.js');
const { HoistraLogic } = await import('../src/logic/HoistraLogic.js');

const cols = (...names) => names.map((n) => ({ name: n, type: 'uuid', key: n === 'id' ? 'PK' : /_id$/.test(n) ? 'FK' : '' }));
const reg = (table, label, group, parent, ...extra) => ({ table, label, group, parent: parent || null, rows: 7, columns: cols('id', 'building_id', ...extra) });
const REGS = {
  ok: true, relationships: 4, uncounted: ['loans'],
  groups: [{ key: 'leasing', label: 'Leasing' }, { key: 'finance', label: 'Finance' }, { key: 'staff', label: 'Staff' }, { key: 'record', label: 'Building record' }],
  registers: [
    reg('building_sections', 'Sections', 'floors'), reg('ppm_visits', 'PPM visits', 'assets'),
    reg('units', 'Units', 'leasing'), reg('leases', 'Leases', 'leasing', 'units', 'unit_id'), reg('tenants', 'Tenants', 'leasing', 'leases'),
    reg('budget_actuals', 'Budget and actuals', 'finance'), Object.assign(reg('loans', 'Loans', 'finance'), { rows: null }),
    reg('employees', 'Staff', 'staff'), reg('building_violations', 'Violations', 'record')
  ],
  counts: { b1: { units: 12, leases: 9, budget_actuals: 60 } }
};
const bld = (i, std, name) => ({ key: 'b' + i, id: 'b' + i, buildingId: 'b' + i, code: 'B-' + i, name: name || 'Building ' + i, cc: 'UK', std: std || '—', floors: 9, counts: { floors: 9, assets: 4 }, spaces: 3, mix: [] });

let c, asked, fail;
const orgs = {};
globalThis.fetch = async (url) => {
  const p = new URL(String(url)).pathname.replace(/^.*\/api\/energy/, '');
  asked.push(p); orgs[p] = new URL(String(url)).searchParams.get('organization_id');
  const bad = fail.some((x) => p.endsWith(x));
  const body = p === '/graph/registers' ? REGS
    : p === '/buildings/b1/floors' ? { ok: true, kinds: [], floors: [{ id: 'f', name: 'Floor 1', counts: { units: 10, assets: 2 } }, { id: 'g', name: 'Floor 2', counts: { units: 1 } }], unplaced: { units: 1 } }
      : /\/floors$/.test(p) ? { ok: true, kinds: [], floors: [], unplaced: {} } : { ok: true };
  return { ok: !bad, status: bad ? 500 : 200, statusText: '', text: async () => JSON.stringify(bad ? { detail: 'boom' } : body) };
};
const settle = () => new Promise((r) => setTimeout(r, 25));
beforeEach(() => {
  Object.keys(mem).forEach((k) => delete mem[k]);
  asked = []; fail = [];
  c = new HoistraLogic({});
  c.setState({ signedIn: true, view: 'home', role: 'admin', account: { id: 'u', email: 'a@b.c', role: 'admin' } });
});
const done = () => { clearInterval(c._orchTick); clearTimeout(c._tt); clearTimeout(c._homeRetry); clearTimeout(c._ccRetry); clearTimeout(c._qTimer); clearTimeout(c._bldRetry); };
const reads = (end) => asked.filter((p) => p.endsWith(end)).length;
const open = async () => { c.setState({ bldLive: [bld(1, '', 'Alpha'), bld(2, '', 'Beta')], bldLoadedAt: new Date().toISOString() }); c.setState({ view: 'buildings' }); await settle(); };
const node = (label) => c.renderVals().gNodes.find((n) => n.label === label);
const press = (label) => { const n = node(label); assert.ok(n, label + ' is drawn'); n.click(); };
// The names drawn beside the picked building; an unpicked one shows its circles without them.
const names = () => c.renderVals().gNodes.map((n) => n.label).filter((x) => x && x !== 'Alpha' && x !== 'Beta');

test('every building has a hub, and no two are near enough to touch', () => {
  const rows = Array.from({ length: 36 }, (_, i) => bld(i + 1, i % 3 ? 'CIBSE TM46' : ''));
  const { hubs, w, h } = G.placeHubs(rows);
  assert.equal(new Set(hubs.map((x) => x.key)).size, 36);
  hubs.forEach((a, i) => hubs.slice(i + 1).forEach((b) => assert.ok(Math.hypot(a.cx - b.cx, a.cy - b.cy) > 850, a.name + ' ' + b.name)));
  assert.ok(hubs.every((x) => x.cx >= 600 && x.cx <= w - 600 && x.cy >= 500 && x.cy <= h - 500));
  G.placeShared(hubs).forEach((sh) => hubs.forEach((x) => assert.ok(Math.hypot(sh.cx - x.cx, sh.cy - x.cy) > 330, sh.label)));
});

test('a building with none of the new records shows its four branches and nothing more', async () => {
  await open();
  press('Beta');
  assert.deepEqual(names(), ['floors', 'assets', 'equipment', 'meters', 'work_orders', 'documents', 'contracts']);
  done();
});

test('a branch or a table is drawn only where the building has records in it', async () => {
  await open();
  press('Alpha');
  assert.deepEqual(names().filter((x) => ['leasing', 'finance', 'staff', 'building record', 'ppm_visits'].includes(x)), ['leasing', 'finance']);
  assert.equal(node('leasing').sub, '21 records');
  press('leasing');
  assert.ok(node('units') && node('leases') && !node('tenants'), 'no tenants on record, none drawn');
  assert.equal(node('leases').sub, 'FK unit_id · 9');
  press('finance');
  assert.ok(node('budget_actuals') && !node('loans'), 'not counted is not "has some"');
  done();
});

test('floors open into what stands on them', async () => {
  await open();
  press('Alpha'); press('floors');
  assert.equal(node('spaces').sub, 'FK floor_id · 3');
  assert.equal(node('units').sub, 'floor label · 11', 'the one unit on no floor is not counted here');
  assert.ok(!node('building_sections'), 'it has none');
  done();
});

test('the panels below list the same branches, and a pressed table shows its real columns', async () => {
  await open();
  press('Alpha'); press('leasing'); press('leases');
  let v = c.renderVals();
  assert.deepEqual(v.hier.children.map((x) => x.tbl), ['floors', 'assets', 'documents', 'contracts', 'leasing', 'finance']);
  assert.deepEqual(v.hier.children.find((x) => x.tbl === 'leasing').subs.map((x) => x.tbl), ['units', 'leases']);
  assert.equal(v.tbl.name, 'leases'); assert.deepEqual(v.tbl.cols.map((x) => x.name), ['id', 'building_id', 'unit_id']);
  assert.equal(v.exportT.name, 'leases');
  press('Beta');
  v = c.renderVals();
  assert.deepEqual(v.hier.children.map((x) => x.tbl), ['floors', 'assets', 'documents', 'contracts']);
  assert.match(v.graphCodes, /IN invoices · LE leasing · FI finance$/, 'codes only for branches some building has');
  done();
});

test('an instance without the Compliance module shows none of its records', () => {
  const ids = G.graphTree(REGS, { compliance: false }).flatMap((b) => b.leaves.map((l) => l.id));
  assert.ok(!ids.includes('certificate') && !ids.includes('building_violations') && ids.includes('units'));
});

test('opening any branch puts no name on another and no line through a neighbour', () => {
  const RAD = Math.PI / 180, long = ['budget_actuals', 'invoice_payments', 'loans', 'loan_insurance_requirements', 'insurance_policies', 'insurance_claims', 'property_tax_assessments', 'property_valuations', 'ownership_transfers', 'acquisition_assessments'];
  const hub = { cx: 0, cy: 0, r: 62, sat: 176, ang: [96, 142, 188, 234] };
  const box = (x, y, r, s) => ({ l: x - s.length * 3.2, r: x + s.length * 3.2, t: y + r + 5, b: y + r + 30 });
  for (let n = 5; n <= 11; n += 1) {
    const ring = G.branchRing(hub, n), sats = ring.ang.map((a) => ({ x: Math.cos(a * RAD) * ring.sat, y: -Math.sin(a * RAD) * ring.sat }));
    ring.ang.forEach((_, i) => [5, 8, 10].forEach((m) => {
      const list = long.slice(0, m), at = G.fan(hub, ring, i, list), boxes = at.map((p, j) => box(p.cx, p.cy, 16, list[j]));
      const where = n + ' branches, ' + m + ' tables on ' + i;
      boxes.forEach((a, j) => boxes.slice(j + 1).forEach((b) => assert.ok(!(Math.min(a.r, b.r) - Math.max(a.l, b.l) > 2 && Math.min(a.b, b.b) - Math.max(a.t, b.t) > 3), where)));
      at.forEach((p) => {
        assert.ok(Math.hypot(p.cx, p.cy) < 600, 'stays clear of the next building: ' + where);
        sats.forEach((s, k) => { if (k === i) return; const a = sats[i], dx = p.cx - a.x, dy = p.cy - a.y, t = Math.max(0, Math.min(1, ((s.x - a.x) * dx + (s.y - a.y) * dy) / (dx * dx + dy * dy))); assert.ok(Math.hypot(a.x + t * dx - s.x, a.y + t * dy - s.y) > 23, 'a line through a branch: ' + where); });
      });
    }));
  }
});

test('the records and the floors are read only on the Buildings page, once each', async () => {
  c.setState({ bldLive: [bld(1)], bldLoadedAt: new Date().toISOString() }); await settle();
  assert.equal(reads('/graph/registers'), 0, 'not from Home');
  await open();
  assert.equal(reads('/graph/registers'), 1); assert.equal(reads('/b1/floors'), 1);
  press('Beta'); await settle();
  assert.equal(reads('/graph/registers'), 1); assert.equal(reads('/b2/floors'), 1);
  done();
});

// 26 Dec 2026, Hussain: "whenever I select a building, the graph below should be selected".
test('opening a building in the table picks it on the graph, and closing it leaves the graph there', async () => {
  await open();
  press('Alpha'); press('leasing');
  c.renderVals().bgToggle('b2'); await settle();
  let v = c.renderVals();
  assert.equal(c.glSelected().name, 'Beta'); assert.equal(v.hier.building, 'Beta');
  assert.equal(c.state.gChild, 'asset', 'on its own first branch, not one left open on the last building');
  assert.ok(v.gNodes.find((n) => n.label === 'Beta').fill === 'var(--color-accent)', 'its hub is the one filled');
  assert.equal(reads('/b2/floors'), 1);
  c.renderVals().bgToggle('b2');
  assert.equal(c.glSelected().name, 'Beta');
  done();
});

test('the scope bar\'s building is the graph\'s building, found once the register answers for it', async () => {
  const moves = [];
  c.glBox()({ clientWidth: 1160, clientHeight: 800, scrollTo: (x) => moves.push(x) });
  await open(); await new Promise((r) => setTimeout(r, 80));
  // A scope change reads every page's register again, timers and all; its answer is set below.
  c.loadLiveData = () => {};
  c.setState({ scBuilding: 'b2' });
  assert.equal(c.state.gBuildingKey, 'b2');
  c.setState({ bldLive: [bld(2, '', 'Beta')], bldLoadedAt: new Date().toISOString() }); await new Promise((r) => setTimeout(r, 80));
  assert.equal(c.glSelected().name, 'Beta');
  const hub = c.glHubs()[0], last = moves[moves.length - 1];
  assert.ok(Math.abs(last.left + 580 - hub.cx) <= 130, 'the box is on it where it now stands');
  c.setState({ bldLive: [bld(1, '', 'Alpha'), bld(2, '', 'Beta')] });
  assert.equal(c.glSelected().name, 'Beta', 'and stays on it when the scope is opened up again');
  c.setState({ scBuilding: 'all' }); // the scope is the module's, not this controller's
  done();
});

test('two buildings of one name are told apart', async () => {
  c.setState({ bldLive: [bld(1, '', 'Twin'), bld(2, '', 'Twin')], bldLoadedAt: new Date().toISOString(), view: 'buildings' }); await settle();
  c.renderVals().bgToggle('b2');
  assert.equal(c.glSelected().key, 'b2');
  done();
});

test('the box follows what is picked and nothing else', async () => {
  const moves = [];
  c.glBox()({ clientWidth: 1160, clientHeight: 800, scrollTo: (x) => moves.push(x) });
  await open(); await new Promise((r) => setTimeout(r, 80));
  assert.equal(moves.length, 1); assert.equal(moves[0].behavior, 'auto', 'it opens there, it does not travel there');
  c.renderVals().bgToggle('b2'); await new Promise((r) => setTimeout(r, 80));
  const hub = c.glHubs().find((h) => h.key === 'b2');
  assert.equal(moves.length, 2); assert.equal(moves[1].behavior, 'smooth');
  assert.ok(Math.abs(moves[1].left + 580 - hub.cx) <= 130 && Math.abs(moves[1].top + 400 - hub.cy) <= 130, 'the building is in view');
  c.setState({ bldLive: c.state.bldLive.slice() }); await new Promise((r) => setTimeout(r, 80));
  assert.equal(moves.length, 2, 'the register read again moves nothing');
  done();
});

test('when the register is read again the floors are too', async () => {
  await open();
  assert.equal(reads('/b1/floors'), 1);
  c.setState({ bldLive: c.state.bldLive.slice() }); await settle();
  assert.equal(reads('/graph/registers'), 2); assert.equal(reads('/b1/floors'), 2);
  done();
});

test('readings too many to count are still drawn on the buildings that have some', async () => {
  await open();
  c.setState({ glRegs: Object.assign({}, REGS, { uncounted: ['loans'], present: { loans: ['b1'] } }) });
  press('Alpha'); press('finance');
  assert.equal(node('loans').sub, 'FK building_id · many');
  press('Beta');
  assert.ok(!node('finance'), 'and not on one that has none');
  done();
});

// The first try left this out: a superadmin viewing Plenum Technologies was answered for their own
// company, so no building had any of the new branches and every floors read was a 404.
test('both reads name the company being viewed', async () => {
  const { setActingOrg } = await import('../src/api/client.js');
  setActingOrg('11111111-1111-1111-1111-111111111111');
  try {
    await open();
    assert.equal(orgs['/graph/registers'], '11111111-1111-1111-1111-111111111111');
    assert.equal(orgs['/buildings/b1/floors'], '11111111-1111-1111-1111-111111111111');
  } finally { setActingOrg(null); }
  done();
});

test('when the other records cannot be read the diagram stands as it was, and says so', async () => {
  fail = ['/graph/registers'];
  await open();
  const v = c.renderVals();
  assert.ok(v.gNodes.some((n) => n.label === 'floors') && !v.gNodes.some((n) => n.label === 'leasing'));
  assert.match(v.graphNote, /could not be read/);
  done();
});

test('another company starts with none of the last one\'s records or floors', async () => {
  await open();
  c.resetLiveData();
  assert.equal(c.state.glRegs, null); assert.deepEqual(c.state.glFloors, {}); assert.equal(!!c._glRegsLoading, false);
  done();
});
