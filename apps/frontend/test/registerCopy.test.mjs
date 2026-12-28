// "Copy name and open": the register's link carries what to paste, and leaves the record form open.
import { test } from 'node:test';
import assert from 'node:assert/strict';

globalThis.window = { location: { origin: 'http://test.local' }, scrollTo: () => {}, addEventListener: () => {}, removeEventListener: () => {} };
globalThis.fetch = async () => new Response('{}', { status: 200, headers: { 'content-type': 'application/json' } });
globalThis.WebSocket = class { constructor() { throw new Error('no sockets in tests'); } };
let clip = null, refuse = false;
Object.defineProperty(globalThis, 'navigator', { configurable: true, value: { clipboard: { writeText: async (t) => { if (refuse) throw new Error('no'); clip = t; } } } });

const { shapeLiveCompliance } = await import('../src/logic/complianceLive.js');
const { HoistraLogic } = await import('../src/logic/HoistraLogic.js');

const URL_ = 'https://bpca.org.uk/find-a-pest-controller/check-a-member';
const cert = (copy, id = 'c1') => shapeLiveCompliance({ certificates: [{ id, certificate_type_code: 'BPCA', cert_scope: 'vendor', vendor_name: 'Capital Pest Solutions Ltd', country_code: 'UK',
  verify_link: { url: URL_, enter: 'Company name', proves: 'certificate', note: 'n', copy } }] }).certs[0];
const row = (l, c) => l.ccCertRowVals(c, { vendors: [] });
const FIRM = { kind: 'firm', text: 'Capital Pest Solutions Ltd' };

test('the link says it copies, and says what', () => {
  const l = new HoistraLogic({});
  const r = row(l, cert(FIRM));
  assert.equal(r.verifyLabel, 'Copy name and open');
  assert.equal(r.verifyEnter, 'Search for: Capital Pest Solutions Ltd');
  assert.equal(row(l, cert({ kind: 'number', text: '559120' })).verifyLabel, 'Copy number and open');
});

test('clicking copies the name and leaves the record form open for the answer', async () => {
  const l = new HoistraLogic({}); const c = cert(FIRM);
  assert.equal(await l.ccCopyForRegister(c), true);
  assert.equal(clip, 'Capital Pest Solutions Ltd');
  const r = row(l, c);
  assert.equal(r.hvOpen, true);
  assert.match(r.verifyEnter, /^Copied: Capital Pest Solutions Ltd/);
  assert.equal(row(l, cert(FIRM, 'c2')).verifyCopied, false);
});

test('a refused copy says so and still gives the name to type', async () => {
  const l = new HoistraLogic({}); const c = cert(FIRM);
  refuse = true; await l.ccCopyForRegister(c); refuse = false;
  assert.equal(row(l, c).verifyEnter, 'Could not copy it. Type in: Capital Pest Solutions Ltd');
});

test('a result half written for another certificate is not thrown away', async () => {
  const l = new HoistraLogic({});
  l.setState({ ccHvId: 'other', ccHvOutcome: 'mismatch', ccHvNote: 'different company' });
  await l.ccCopyForRegister(cert(FIRM));
  assert.equal(l.state.ccHvId, 'other');
  assert.equal(l.state.ccHvNote, 'different company');
});

test('a missing insurer is said, and the page still opens plainly', () => {
  const r = row(new HoistraLogic({}), cert({ kind: 'insurer', text: null, missing: "The insurer's name is not saved on this certificate" }));
  assert.equal(r.verifyLabel, 'Check online');
  assert.equal(r.verifyOpen, undefined);
  assert.equal(r.verifyEnter, null);
  assert.match(r.verifyMissing, /insurer/);
});

test('an older server that sends no copy keeps the plain link', () => {
  const r = row(new HoistraLogic({}), cert(undefined));
  assert.equal(r.verifyLabel, 'Check online');
  assert.equal(r.verifyEnter, 'Type in: Company name');
});

test('a setting name in an old message is never shown', () => {
  const at = (message) => shapeLiveCompliance({ certificates: [{ id: 'm', certificate_type_code: 'CONTRACTOR_PL_INSURANCE', country_code: 'UK',
    raw_metadata: { verification: { status: 'needs_config', channel: 'public_api', evidence: { message } } } }] }).certs[0].verMessage;
  assert.equal(at('Set FCA_API_KEY to enable live insurer authorisation checks'), 'The automatic check is waiting for a free key');
  assert.equal(at('Licence 1091096 is held by FITENI'), 'Licence 1091096 is held by FITENI');
  assert.equal(at(undefined), null);
});
