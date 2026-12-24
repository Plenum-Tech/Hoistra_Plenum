// Money is shown in the currency it is held in (23 Dec 2026): Plenum Australia's dollars were
// printed with a pound sign, and its loaded budgets were on no card.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { FX } from '../src/logic/constants.js';
import { coreMethods } from '../src/logic/core.js';
import { shapeLiveHome } from '../src/logic/homeLive.js';
import { ledgerMethods, shapeLedger } from '../src/logic/ledger.js';
import { splitFigure } from '../src/logic/homeFigure.js';

const on = (state) => Object.assign({}, coreMethods, { state: Object.assign({ currency: 'GBP' }, state) });
const AU = { value: { currency: 'AUD' } };

test('a figure held in Australian dollars keeps its number and takes its sign', () => {
  const c = on({ homeRaw: AU });
  assert.equal(c.cvt('£1.27m'), 'A$1.27m');
  assert.deepEqual(c.cvt({ a: ['-£763,853', 'no £ alone'] }), { a: ['-A$763,853', 'no £ alone'] });
});

test('a currency somebody picks is converted from the one it is held in, pounds included', () => {
  assert.equal(on({ homeRaw: AU, currency: 'USD' }).cvt('£19,832'), '$12,957');
  assert.equal(on({ homeRaw: AU, currency: 'GBP', scCurPicked: true }).cvt('£19,832'), '£10,000');
});

test('pounds stay pounds, and so does a scope of several currencies and the console', () => {
  assert.equal(on({ homeRaw: { value: { currency: 'GBP' } } }).cvt('£10'), '£10');
  assert.equal(on({ homeRaw: null }).cvt('£10'), '£10');
  assert.equal(on({ homeRaw: AU, saOn: true }).cvt('£10'), '£10');
  assert.equal(on({ homeRaw: null, currency: 'USD' }).cvt('£10,000'), '$12,957');
});

test('the P&L card shows the budget, what is over it, and what the ledger covers', () => {
  const pnl = shapeLiveHome({ raw: { value: { currency: 'AUD', pnl: { budget_connected: true, saved: -300, budget_buildings: 8, budget_span: 'Apr to Nov 2026',
    heads: [{ key: 'energy', name: 'Energy', budget: 500, actual: 800 }, { key: 'unplanned', name: 'Unplanned', budget: null, actual: 40 }] } } } }).pnl;
  assert.equal(pnl.saved, '£300');
  assert.equal(pnl.over, true);
  assert.deepEqual(pnl.rows.map((r) => [r.budget, r.actual, r.over]), [['£500', '£800', true], ['—', '£40', false]]);
  assert.equal(pnl.budgetBuildings, 8);
});

test('a dollar penalty beside dollar figures is not turned into pounds', () => {
  const ll97 = { ratings: [{ id: 'x', scheme: 'll97', months_of_data: 12, status: 'over', detail: { penalty_usd: 12957 } }] };
  assert.equal(Math.round(shapeLedger({ currency: 'USD', lines: [] }, ll97).tot.detected), 12957);
  assert.equal(Math.round(shapeLedger({ currency: 'GBP', lines: [] }, ll97).tot.detected), 10000);
});

test('a card figure in A$ is split like the others', () => {
  assert.deepEqual(splitFigure('A$1.27m'), { sym: 'A$', n: '1.27', u: 'm' });
  assert.equal(FX.AUD.s, 'A$');
});

// 24 Dec 2026: with every country in view, dollars were added to pounds as if they were pounds.
test('one finding beside a total is in the total\'s currency, and the card says it was converted', () => {
  const anomalies = { anomalies: [{ id: 'a', detected_at: '2026-12-01T00:00:00Z', anomaly_type: 'weekend_spike', financial_gbp: 12957, currency: 'USD', status: 'open' }] };
  const home = (value) => shapeLiveHome({ raw: { value, anomalies } });
  const ledger = { total_detected: 10000, total_saved: 0, counted_modules: 1, modules: [] };
  const mixed = home({ currency: 'GBP', converted_from: ['USD'], ledger });
  assert.match(mixed.crons[0].text, /£10,000\/yr/);
  assert.match(mixed.value.note, /USD converted at the 11 Dec 2026 rates/);
  const us = home({ currency: 'USD', converted_from: [], ledger });
  assert.match(us.crons[0].text, /£12,957\/yr/, 'held in dollars: the page gives it its sign');
  assert.doesNotMatch(us.value.note, /converted/);
});

test('a risk is entered in its own building\'s currency', () => {
  const form = (cc) => Object.assign(on({ homeRaw: { value: { currency: 'GBP' } }, lgRisk: { building: 'b1' } }),
    { ledgerRiskCurrency: ledgerMethods.ledgerRiskCurrency, scopeCountryOf: () => cc }).ledgerRiskCurrency();
  assert.deepEqual(['US', 'AU', 'UK', null].map(form), ['USD', 'AUD', 'GBP', 'GBP']);
});
