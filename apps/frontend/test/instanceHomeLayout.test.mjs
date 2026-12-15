// The three instance Homes laid out as the Hoistra v2 prototype draws them (15 Dec 2026): "Hi <name>,"
// with the period, the buildings and countries in view and the critical decisions; the four cards
// with their figure split "£ 308 k"; the kicker; the title line. Every figure is a live read, and one
// not read yet is left out rather than guessed.
import { test } from 'node:test';
import assert from 'node:assert/strict';

const mem = {};
globalThis.window = { location: { origin: 'http://test.local' }, scrollTo: () => {}, addEventListener: () => {}, removeEventListener: () => {} };
globalThis.localStorage = { getItem: (k) => (k in mem ? mem[k] : null), setItem: (k, v) => { mem[k] = String(v); }, removeItem: (k) => { delete mem[k]; } };
globalThis.fetch = () => Promise.reject(new TypeError('Failed to fetch'));
globalThis.WebSocket = class { constructor() { throw new Error('no sockets in tests'); } };

const { instanceGreetLine, instanceTitleLine, homeInstance, periodLabelOf } = await import('../src/logic/instances.js');
const { splitFigure } = await import('../src/logic/homeFigure.js');
const { HoistraLogic } = await import('../src/logic/HoistraLogic.js');

test('the greeting names the period, the buildings and countries in view, and the critical decisions', () => {
  assert.equal(instanceGreetLine('Year to date', 3, 3, 7), 'Year to date across 3 buildings in 3 countries. 7 critical decisions need you first.');
  assert.equal(instanceGreetLine('Month to date', 1, 1, 1), 'Month to date across 1 building in 1 country. 1 critical decision needs you first.');
  assert.equal(instanceGreetLine('Year to date', 2, 0, 0), 'Year to date across 2 buildings. No critical decision is waiting.');
  // Not read yet: left out, never a guess.
  assert.equal(instanceGreetLine('Year to date', null, null, null), 'Year to date.');
  assert.equal(periodLabelOf('qtd'), 'Quarter to date');
  assert.equal(periodLabelOf(undefined), 'Year to date');
});

test('the title line is what is in view, then what the instance is about', () => {
  const rows = [{ name: 'ABC', use: 'Commercial', floors: 25 }, { name: 'Aire Mill Court', use: 'Office', floors: 6 }, { name: '1001 Pennsylvania Avenue', use: 'Commercial', floors: null }];
  assert.deepEqual(instanceTitleLine('comp', { rows, countries: ['UK', 'US'], portfolio: 'nnn', tenant: 'Plenum Technologies', obligations: 31, vendors: 15 }),
    ['nnn', 'UK · US', '3 buildings', '31 obligations', '15 vendors']);
  assert.deepEqual(instanceTitleLine('ops', { rows: [rows[0]], countries: ['UK'], tenant: 'Plenum Technologies', assets: 412, vendors: 4 }),
    ['ABC', 'UK', '25 floors', '412 assets', '4 vendors']);
  assert.deepEqual(instanceTitleLine('assets', { rows, countries: ['UK', 'US'], assets: 2 }),
    ['Your 3 buildings', 'ABC · commercial', 'Aire Mill Court · office', '1001 Pennsylvania Avenue · commercial', '2 assets on the register']);
  // A register not read yet: its figure is left out.
  assert.deepEqual(instanceTitleLine('comp', { rows: [], nB: 33, countries: [], tenant: 'Plenum Technologies', obligations: null, vendors: null }),
    ['Plenum Technologies', '33 buildings']);
});

test('a card figure is split as the prototype draws it, after the currency is converted', () => {
  assert.deepEqual(splitFigure('£308k'), { sym: '£', n: '308', u: 'k' });
  assert.deepEqual(splitFigure('AED 7.4m'), { sym: 'AED', n: '7.4', u: 'm' });
  assert.deepEqual(splitFigure('$116,997'), { sym: '$', n: '116,997', u: '' });
  assert.deepEqual(splitFigure('88%'), { sym: '', n: '88', u: '%' });
  assert.deepEqual(splitFigure('3 of 9'), { sym: '', n: '3 of 9', u: '' });
  assert.deepEqual(splitFigure('—'), { sym: '', n: '—', u: '' });
  assert.deepEqual(splitFigure('7'), { sym: '', n: '7', u: '' });
});

test('the picked instance draws its Home in User view; the admin view and the full platform keep the full Home', () => {
  const c = new HoistraLogic({});
  const acc = { id: 'u', email: 'ada@x.y', full_name: 'Ada Lovelace', role: 'admin', organization_id: 'org-1', organization_name: 'Org' };
  c.setState({ signedIn: true, account: acc, role: 'admin', instance: 'comp', view: 'home' });
  assert.equal(homeInstance(c.state), null, 'admin view: the full platform Home');
  assert.equal(c.renderVals().isInstHome, false);
  c.setState({ role: 'user' });
  assert.equal(homeInstance(c.state).key, 'comp');
  let v = c.renderVals();
  assert.equal(v.isInstHome, true);
  assert.equal(v.instHello, 'Hi Ada');
  assert.equal(v.instPeriod, 'Year to date');
  assert.match(v.instKicker, /^Instance 02 · Compliance Engine/);
  assert.deepEqual(v.instHomeCards.map((x) => x.l), ['Buildings compliant', 'Lapsed', 'Failed checks', 'Vendors not eligible']);
  // Nothing read: every card is a dash, and the greeting says only the period.
  assert.ok(v.instHomeCards.every((x) => x.v === '—'));
  assert.equal(v.instGreet, 'Year to date.');
  c.setState({ instance: 'full' });
  v = c.renderVals();
  assert.equal(v.isInstHome, false);
  clearTimeout(c._tt);
});
