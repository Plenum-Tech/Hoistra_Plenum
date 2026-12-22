// A certificate type that applies only to some buildings (22 Dec 2026).
//
// The Australian pack gained 43 conditional building types: medical gas, radiation, plant
// registrations. The screen read every Building type of a country's pack as owed by every
// building there, in three places: the requirement matrix, the fallback coverage figure, and
// the Building & Hoist Graph, which draws a red "No certificate" row per pack type. Unchanged,
// an office tower with everything it needs would have shown a missing steriliser validation.
//
// The pack row now says whether it is expected of every building (applies_by_default), and the
// coverage row carries the building's own record: `gaps` holds a conditional type only where
// the record says it applies, `not_applicable` the types it says do not.
import { test } from 'node:test';
import assert from 'node:assert/strict';

const { shapeLiveCompliance } = await import('../src/logic/complianceLive.js');
const { hoistGraphModel } = await import('../src/logic/hoistGraph.js');

const type = (code, name, trade, byDefault) => Object.assign(
  { certificate_type_code: code, certificate_type_name: name, certificate_scope: 'Building', trade_category: trade },
  byDefault === false ? { applies_by_default: false } : {});
const PACK = [
  type('AU_FIRE_SAFETY_STATEMENT', 'Annual Fire Safety Statement', 'Fire'),
  type('AU_COOLING_TOWER_AUDIT', 'Cooling Water System Audit', 'Water'),
  type('AU_MEDICAL_GAS_SERVICE', 'Medical Gas Service', 'Hospital engineering', false),
  type('AU_RADIATION_LICENCE', 'Radiation Management Licence', 'Hospital engineering', false),
  { certificate_type_code: 'AU_PUBLIC_LIABILITY', certificate_type_name: 'Public Liability', certificate_scope: 'Vendor', trade_category: 'Insurance' }
];
const cert = (id, building, code) => ({
  id, cert_scope: 'Building', certificate_type_code: code, building_name: building, country_code: 'AU',
  expiry_date: new Date(Date.now() + 200 * 864e5).toISOString().slice(0, 10), status: 'Current'
});
const row = (name, extra) => Object.assign({ site_name: name, country_code: 'AU', linked: false, certificates_total: 1 }, extra);

const shaped = () => shapeLiveCompliance({
  certificates: [
    cert('c1', 'Banksia Quay Tower', 'AU_FIRE_SAFETY_STATEMENT'), cert('c2', 'Banksia Quay Tower', 'AU_COOLING_TOWER_AUDIT'),
    cert('c3', 'Paperbark Chambers', 'AU_FIRE_SAFETY_STATEMENT'),
    cert('c4', 'Coral Ridge Medical Centre', 'AU_FIRE_SAFETY_STATEMENT'), cert('c5', 'Coral Ridge Medical Centre', 'AU_COOLING_TOWER_AUDIT'),
    cert('c6', 'Coral Ridge Medical Centre', 'AU_RADIATION_LICENCE')
  ],
  coverage: { AU: { buildings: [
    // No record of its own: measured against the two types every building owes.
    row('Banksia Quay Tower', { required: 2, on_record: 2, coverage_pct: 100, gaps: [], not_applicable: [] }),
    // An office with no cooling tower: its record takes the audit out.
    row('Paperbark Chambers', { required: 1, on_record: 1, coverage_pct: 100, gaps: [],
      not_applicable: ['AU_COOLING_TOWER_AUDIT', 'AU_MEDICAL_GAS_SERVICE', 'AU_RADIATION_LICENCE'] }),
    // A hospital: medical gas applies and nothing is on file.
    row('Coral Ridge Medical Centre', { required: 4, on_record: 3, coverage_pct: 75, gaps: ['AU_MEDICAL_GAS_SERVICE'], not_applicable: [] })
  ] } },
  packs: { AU: PACK }
});

test('only the types every building owes are a country\'s building obligations', () => {
  const out = shaped();
  assert.deepEqual(out.packBuilding.AU, ['AU_FIRE_SAFETY_STATEMENT', 'AU_COOLING_TOWER_AUDIT']);
  // The pack is still described whole, and a conditional type keeps its name and trade.
  assert.equal(out.countries.find((c) => c.code === 'AU').pack, '4 building · 1 vendor types');
  assert.equal(out.packTypes.AU_MEDICAL_GAS_SERVICE.trade, 'Hospital engineering');
});

test('the matrix follows the building\'s own record', () => {
  const out = shaped();
  const cell = (building, code) => out.mx[building][out.mxCodes.indexOf(code)];
  assert.equal(cell('Paperbark Chambers', 'AU_COOLING_TOWER_AUDIT'), 'na');
  assert.equal(cell('Banksia Quay Tower', 'AU_COOLING_TOWER_AUDIT'), 'ok');
  assert.equal(cell('Banksia Quay Tower', 'AU_RADIATION_LICENCE'), 'na', 'a tower with no record is not owed a radiation licence');
  assert.equal(cell('Coral Ridge Medical Centre', 'AU_RADIATION_LICENCE'), 'ok');
  if (out.mxCodes.indexOf('AU_MEDICAL_GAS_SERVICE') > -1) {
    assert.equal(cell('Coral Ridge Medical Centre', 'AU_MEDICAL_GAS_SERVICE'), 'gap');
    assert.equal(cell('Banksia Quay Tower', 'AU_MEDICAL_GAS_SERVICE'), 'na');
  }
});

test('the graph draws what each building has to hold, and no more', () => {
  const g = hoistGraphModel(shaped());
  const codes = (name) => g.buildings.find((b) => b.name === name).areas.flatMap((a) => a.rows.map((r) => r.code)).sort();
  assert.deepEqual(codes('Banksia Quay Tower'), ['AU_COOLING_TOWER_AUDIT', 'AU_FIRE_SAFETY_STATEMENT']);
  assert.deepEqual(codes('Paperbark Chambers'), ['AU_FIRE_SAFETY_STATEMENT']);
  assert.deepEqual(codes('Coral Ridge Medical Centre'),
    ['AU_COOLING_TOWER_AUDIT', 'AU_FIRE_SAFETY_STATEMENT', 'AU_MEDICAL_GAS_SERVICE', 'AU_RADIATION_LICENCE']);
  const gas = g.buildings.find((b) => b.name === 'Coral Ridge Medical Centre').areas
    .flatMap((a) => a.rows).find((r) => r.code === 'AU_MEDICAL_GAS_SERVICE');
  assert.equal(gas.held, false);
  assert.equal(gas.tone, 'risk');
});
