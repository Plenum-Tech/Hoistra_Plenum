// Australia on the Compliance page. Until 17 Dec 2026 the shell named four countries; an
// Australian certificate's country passed through as a bare code under a blank flag, and
// "AUS" or "Australia" from the register made a second, separate country group.
import test from 'node:test';
import assert from 'node:assert/strict';
import { normCountry, countryMeta } from '../src/logic/complianceLive.js';
import { COUNTRY_SHORT } from '../src/logic/homeLive.js';
import { ccLabel } from '../src/logic/superAdminLive.js';

test('every spelling of Australia is one country', () => {
  for (const raw of ['AU', 'au', ' Australia ', 'AUS']) assert.equal(normCountry(raw), 'AU', raw);
});

test('the country is named, flagged, and asked of the API under its pack code', () => {
  const m = countryMeta(normCountry('Australia'));
  assert.deepEqual({ code: m.code, api: m.api, name: m.name }, { code: 'AU', api: 'AU', name: 'Australia' });
  assert.notEqual(m.flag, '🏳');
  assert.equal(COUNTRY_SHORT.AU, 'Australia');
  assert.equal(ccLabel('AU'), 'Australia');
});

test('the other countries read as before', () => {
  assert.equal(normCountry('UAE'), 'AE');
  assert.equal(normCountry('GB'), 'UK');
  assert.equal(normCountry('USA'), 'US');
  assert.equal(normCountry(null), 'UK');
  assert.equal(countryMeta('AE').api, 'UAE');
  assert.equal(countryMeta('FR').name, 'FR', 'an unmapped code still passes through');
});

// 21 Dec 2026: the certificate pack was live and the Add building form still listed four
// countries, so an Australian building could not be made from the screen at all.
test('Australia can be chosen when a building is added', async () => {
  const { COUNTRIES } = await import('../src/logic/buildingsCrud.js');
  const au = COUNTRIES.find((c) => c.code === 'AU');
  assert.ok(au, 'Australia is in the country list');
  assert.equal(au.name, 'Australia');
  assert.equal(new Set(COUNTRIES.map((c) => c.code)).size, COUNTRIES.length);
});
