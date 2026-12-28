// The ABN box on an Australian vendor, and what the certificate row says about an online check.
import { test } from 'node:test';
import assert from 'node:assert/strict';

globalThis.window = { location: { origin: 'http://test.local' }, scrollTo: () => {}, addEventListener: () => {}, removeEventListener: () => {} };
let sent = [], reply = null;
globalThis.fetch = async (url, init) => {
  sent.push({ url: String(url), init });
  const r = reply ? reply(String(url), init) : { status: 200, body: { ok: true } };
  return new Response(JSON.stringify(r.body), { status: r.status, headers: { 'content-type': 'application/json' } });
};
globalThis.WebSocket = class { constructor() { throw new Error('no sockets in tests'); } };

const { cleanAbn, showAbn } = await import('../src/logic/vendorAbn.js');
const { shapeLiveCompliance, verChipOf, enterLine } = await import('../src/logic/complianceLive.js');
const { certChecks } = await import('../src/logic/compliance.js');
const { HoistraLogic } = await import('../src/logic/HoistraLogic.js');

const ATO = '51824753556'; // the Taxation Office's own, printed publicly
const VID = 'aaaaaaaa-0000-4000-8000-000000000001';

function logic(over) {
  const c = new HoistraLogic();
  c.setState = (p) => { c.state = Object.assign({}, c.state, typeof p === 'function' ? p(c.state) : p); };
  c.flash = (t) => { c.said = t; };
  c.state = Object.assign({}, c.state, { abnBy: {}, signedIn: true, role: 'admin', account: { role: 'admin' } }, over);
  return c;
}

test('an ABN is read however it is spaced, and a mistyped digit is refused', () => {
  for (const v of [ATO, '51 824 753 556', 'ABN 51 824 753 556']) assert.equal(cleanAbn(v), ATO);
  for (const v of ['51824753557', '5182475355', '', null, 'AU_ABN_REGISTRATION-SY-48']) assert.equal(cleanAbn(v), null);
  assert.equal(showAbn(ATO), '51 824 753 556');
});

test('the box shows for an Australian vendor only, and offers Add to an admin only', () => {
  const c = logic();
  assert.equal(c.abnVals(VID, 'Aqua', false), null);
  assert.equal(c.abnVals(VID, 'Aqua', true).editLabel, 'Add ABN');
  c.setState({ role: 'user' });
  assert.equal(c.abnVals(VID, 'Aqua', true).editLabel, 'Add ABN');
  assert.ok(c.abnVals(VID, 'Aqua', true).edit, 'an admin in the user view too');
  c.setState({ account: { role: 'user' } });
  assert.equal(c.abnVals(VID, 'Aqua', true).edit, null);
});

test('an ABN list that could not be read is not shown as none saved', () => {
  const v = logic({ abnBy: null }).abnVals(VID, 'Aqua', true);
  assert.equal(v.empty, 'Could not be read just now');
  assert.equal(v.edit, null);
});

test('a wrong ABN is caught before anything is sent; a right one is saved and shown', async () => {
  const c = logic({ abnEdit: VID, abnText: '51 824 753 557' });
  sent = [];
  await c.abnSave(VID, 'Aqua');
  assert.equal(sent.length, 0);
  assert.match(c.state.abnError, /11 digits/);
  c.setState({ abnText: '51 824 753 556' });
  reply = () => ({ status: 200, body: { ok: true, vendor_id: VID, abn: ATO, url: 'https://abr.business.gov.au/ABN/View?abn=' + ATO } });
  await c.abnSave(VID, 'Aqua');
  assert.equal(sent[0].init.method, 'PUT');
  assert.match(sent[0].url, new RegExp('/vendors/' + VID + '/abn'));
  assert.deepEqual(JSON.parse(sent[0].init.body), { abn: ATO });
  const v = c.abnVals(VID, 'Aqua', true);
  assert.equal(v.abn, '51 824 753 556');
  assert.match(v.url, /abn=51824753556$/);
  assert.equal(v.editing, false);
});

test('a refused save keeps what was typed and says why', async () => {
  const c = logic({ abnEdit: VID, abnText: ATO });
  reply = () => ({ status: 409, body: { detail: { ok: false, reason: 'other_number', error: 'This vendor already has a different company number saved' } } });
  await c.abnSave(VID, 'Aqua');
  assert.match(c.state.abnError, /^Not saved: /);
  assert.equal(c.state.abnText, ATO);
  reply = null;
});

const row = (over) => Object.assign({ id: 'c1', certificate_type_code: 'AU_BUILDING_CONTRACTOR_LICENCE', country_code: 'AU', state: 'QLD' }, over);

test('a type with no page for its state does not fall back to another state\'s address', () => {
  const nsw = 'https://www.service.nsw.gov.au/transaction/check-builder-or-tradespersons-licence';
  const c = shapeLiveCompliance({ certificates: [row({ verification_url: nsw, verify_link: { url: null, proves: 'none', note: 'Ask the council' } })] }).certs[0];
  assert.equal(c.verifyUrl, null);
  assert.equal(c.verifyNote, 'Ask the council');
});

test('the result says whether the certificate or only the firm was confirmed', () => {
  const at = (proves, status) => verChipOf(row({ verify_link: { proves }, raw_metadata: { verification: { status, verified: true } } })).label;
  assert.equal(at('certificate', 'verified'), 'Certificate confirmed');
  assert.equal(at('firm', 'verified'), 'Firm confirmed');
  assert.equal(at('firm', 'human_verified'), 'Firm confirmed');
  assert.equal(at('none', 'verified'), 'Verified');
});

test('a suspended licence is a warning to look at, never "Failed"', () => {
  for (const st of ['licence_suspended', 'licence_cancelled', 'name_differs', 'not_on_register', 'not_active', 'other_licence', 'compare_name']) {
    const chip = verChipOf(row({ raw_metadata: { verification: { status: st, verified: null } } }));
    assert.equal(chip.sev, 'warn', st);
    assert.notEqual(chip.label, 'Failed');
  }
});

test('a test record says so before any check has run, and is not offered one', () => {
  const c = shapeLiveCompliance({ certificates: [row({ test_record: true, auto_check: true })] }).certs[0];
  assert.equal(c.verChip.label, 'Test record, not checked');
  assert.equal(c.autoCheck, false);
  const reg = certChecks(c).find((k) => k.key === 'reg');
  assert.equal(reg.status, 'Test record, not checked');
  assert.match(reg.detail, /made-up record/);
});

test('Check now looks the licence up and repeats the register\'s words', async () => {
  const c = logic();
  c.ccLoad = async () => { c.reloaded = true; };
  sent = [];
  reply = () => ({ status: 200, body: { ok: true, status: 'licence_cancelled', evidence: { message: 'Queensland recorded a cancellation of licence 15061780 on 29 Nov 2026' } } });
  await c.ccAutoCheck({ id: 'c1', nm: 'Building licence' });
  assert.match(sent[0].url, /\/certificates\/c1\/verify/);
  assert.equal(c.said, 'Building licence: Queensland recorded a cancellation of licence 15061780 on 29 Nov 2026.');
  assert.equal(c.state.ccAutoId, null);
  assert.ok(c.reloaded);
  reply = null;
});

// The vendor audit trail already owned vaLoad/vaError: named the same, its loader replaced this
// one on the shared prototype and the ABN list was never asked for (found running it, 25 Dec 2026).
test('no other module takes these method names, and the list is really asked for', async () => {
  const { vendorAbnMethods } = await import('../src/logic/vendorAbn.js');
  for (const k of Object.keys(vendorAbnMethods)) {
    if (k === 'abnLoad') continue; // wrapped by the page guard (accessRoles.js); asked for below
    assert.equal(String(HoistraLogic.prototype[k]), String(vendorAbnMethods[k]), k + ' is replaced by another module');
  }
  const c = logic({ abnBy: null });
  sent = [];
  reply = () => ({ status: 200, body: { ok: true, available: true, vendors: [{ vendor_id: VID.toUpperCase(), abn: ATO, url: 'u' }] } });
  await c.abnLoad();
  assert.match(sent[0].url, /\/api\/compliance\/vendor-abns$/);
  assert.equal(c.abnVals(VID, 'Aqua', false).abn, '51 824 753 556');
  reply = null;
});

test('the row says what to type, or what to look for where the page is a list', () => {
  assert.equal(enterLine({ url: 'u', enter: 'Licence number or name' }), 'Type in: Licence number or name');
  assert.equal(enterLine({ url: 'u', enter: "Look for the insurer's name in the list" }), "Look for the insurer's name in the list");
  assert.equal(enterLine({ url: 'u', enter: 'ABN', direct: true }), null);
  assert.equal(enterLine({ url: null, enter: 'ABN' }), null);
  assert.equal(enterLine(null), null);
});

test('Check now is offered only where the platform can ask, and shows what ABN Lookup said', async () => {
  const c = logic();
  const list = (can) => () => ({ status: 200, body: { ok: true, available: true, can_check: can, vendors: [{ vendor_id: VID, abn: ATO, url: 'u', check: null }] } });
  reply = list(false);
  await c.abnLoad();
  assert.equal(c.abnVals(VID, 'Aqua', true).check, null);
  reply = list(true);
  await c.abnLoad();
  const before = c.abnVals(VID, 'Aqua', true);
  assert.ok(before.check);
  assert.equal(before.chip, null);
  sent = [];
  reply = () => ({ status: 200, body: { ok: true, abn: ATO, answered: true, said: 'This ABN belongs to Tax, not Aqua', check: { status: 'name_differs', message: 'This ABN belongs to Tax, not Aqua', checked_at: '2026-12-28T06:00:00Z' } } });
  await c.abnCheck(VID);
  assert.equal(sent[0].init.method, 'POST');
  assert.match(sent[0].url, new RegExp('/vendors/' + VID + '/abn/check'));
  const v = c.abnVals(VID, 'Aqua', true);
  assert.equal(v.chip, 'Held by another name');
  assert.match(v.when, /^Checked /);
  assert.equal(c.said, 'ABN: This ABN belongs to Tax, not Aqua.');
  // The service being down says so and leaves the last answer on the row.
  reply = () => ({ status: 200, body: { ok: true, abn: ATO, answered: false, said: 'ABN Lookup did not answer. Try again later' } });
  await c.abnCheck(VID);
  assert.equal(c.abnVals(VID, 'Aqua', true).chip, 'Held by another name');
  assert.equal(c.state.abnBusy, false);
  reply = null;
});
