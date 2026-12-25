// A UK vendor's or building's number on an official register.
import { test } from 'node:test';
import assert from 'node:assert/strict';

globalThis.window = { location: { origin: 'http://test.local' }, scrollTo: () => {}, addEventListener: () => {}, removeEventListener: () => {} };
let sent = [], reply = null;
globalThis.fetch = async (url, init) => {
  sent.push({ url: String(url), init });
  const r = reply(String(url), init);
  return new Response(JSON.stringify(r.body), { status: r.status, headers: { 'content-type': 'application/json' } });
};
globalThis.WebSocket = class { constructor() { throw new Error('no sockets in tests'); } };
const { registerNumberMethods } = await import('../src/logic/registerNumbers.js');
const { HoistraLogic } = await import('../src/logic/HoistraLogic.js');

const ID = 'aaaaaaaa-0000-4000-8000-000000000001';
const KINDS = [{ register: 'waste_carrier', kind: 'vendor', label: 'Waste carrier number', source: 'Environment Agency', hint: 'h' },
  { register: 'nhs_ods', kind: 'building', label: 'NHS code', source: 'NHS', hint: 'h' }];
const saved = { register: 'waste_carrier', subject_id: ID, number: 'CBDU104360', status: 'name_differs', message: 'This number belongs to BIFFA', url: 'https://x', checked_at: '2026-12-25T10:00:00Z' };

function logic(over) {
  const c = new HoistraLogic();
  c.setState = (p) => { c.state = Object.assign({}, c.state, typeof p === 'function' ? p(c.state) : p); };
  c.flash = (t) => { c.said = t; };
  c.state = Object.assign({}, c.state, { signedIn: true, account: { role: 'admin' }, regNumBy: {}, regNumKinds: KINDS, regNumAvailable: true }, over);
  sent = [];
  return c;
}

test('no other module takes these method names, and the list is asked for', async () => {
  for (const k of Object.keys(registerNumberMethods)) {
    if (k === 'regNumLoad') continue; // wrapped by the page guard; asked for below
    assert.equal(String(HoistraLogic.prototype[k]), String(registerNumberMethods[k]), k);
  }
  const c = logic({ regNumBy: null });
  reply = () => ({ status: 200, body: { ok: true, available: true, registers: KINDS, numbers: [saved] } });
  await c.regNumLoad();
  assert.match(sent[0].url, /\/api\/compliance\/register-numbers$/);
  const row = c.regNumVals('vendor', ID.toUpperCase(), true).rows[0];
  assert.equal(row.number, 'CBDU104360');
  assert.equal(row.chip, 'Held by another name');
});

test('it shows for the UK only, each kind has its own registers, and only an admin may add', () => {
  const c = logic();
  assert.equal(c.regNumVals('vendor', ID, false), null);
  assert.equal(logic({ regNumAvailable: false }).regNumVals('vendor', ID, true), null);
  assert.deepEqual(c.regNumVals('building', ID, true).rows.map((r) => r.label), ['NHS code']);
  assert.equal(c.regNumVals('vendor', ID, true).rows[0].editLabel, 'Add');
  assert.equal(logic({ account: { role: 'user' } }).regNumVals('vendor', ID, true).rows[0].edit, null);
  assert.equal(logic({ regNumBy: null }).regNumVals('vendor', ID, true).unread, true);
});

test('saving shows what the register said; a refusal keeps what was typed', async () => {
  const c = logic({ regNumEdit: 'waste_carrier:' + ID, regNumText: 'cbdu 104360' });
  reply = () => ({ status: 400, body: { detail: { ok: false, error: 'That is not a waste carrier number.' } } });
  await c.regNumSave('waste_carrier', ID, 'Waste carrier number');
  assert.match(c.state.regNumError, /^Not saved: That is not/);
  assert.equal(c.state.regNumText, 'cbdu 104360');
  reply = () => ({ status: 200, body: { ok: true, said: 'This number belongs to BIFFA', number: saved } });
  await c.regNumSave('waste_carrier', ID, 'Waste carrier number');
  assert.equal(c.said, 'Waste carrier number saved. This number belongs to BIFFA.');
  assert.equal(c.regNumVals('vendor', ID, true).rows[0].editing, false);
  reply = () => ({ status: 200, body: { ok: true, cleared: true } });
  await c.regNumSave('waste_carrier', ID, 'Waste carrier number');
  assert.equal(c.regNumVals('vendor', ID, true).rows[0].number, null);
});

test('a check that got no answer keeps the last one on screen', async () => {
  const c = logic({ regNumBy: { ['waste_carrier:' + ID]: saved } });
  reply = () => ({ status: 200, body: { ok: true, answered: false, said: 'Environment Agency did not answer. Try again later', number: saved } });
  await c.regNumCheck('waste_carrier', ID, 'Waste carrier number');
  assert.match(sent[0].url, /register-numbers\/waste_carrier\/.*\/check/);
  assert.match(c.said, /did not answer/);
  assert.equal(c.regNumVals('vendor', ID, true).rows[0].chip, 'Held by another name');
});
