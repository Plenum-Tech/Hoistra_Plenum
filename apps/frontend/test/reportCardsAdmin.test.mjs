// reportCardsAdmin — Super Admin › Scheduled cards (logic/reportCardsAdmin.js), 1 Dec 2026.
// A card refreshing every hour ran 21 paid times in a day and only its owner could stop it.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { rcaVals, relTime, reportCardsAdminMethods } from '../src/logic/reportCardsAdmin.js';
import { superAdminMethods } from '../src/logic/superAdmin.js';
import { superAdminApi } from '../src/api/superAdmin.js';

const NOW = new Date(Date.UTC(2026, 11, 1, 10, 30));

const DATA = {
  ok: true, window_days: 30, costs_read: true,
  totals: { cards: 3, active: 2, paused: 1, runs_per_day: 25, cost_30d_usd: 4.6, projected_30d_usd: 85.5 },
  cards: [
    { id: 'daily', name: 'Bishopsgate Tower', organization_name: 'Plenum Technologies', owner_email: 'a@example.com',
      refresh_label: 'Every day', runs_per_day: 1, enabled: true, status: 'ready', removed: false,
      last_run_at: '2026-12-01T08:30:00Z', next_run_at: '2026-12-02T08:30:00Z',
      runs_30d: 16, cost_30d_usd: 1.8785, avg_cost_per_run_usd: 0.1174, projected_30d_usd: 3.52 },
    { id: 'hourly', name: 'Contract expiry by quarter', organization_name: 'Plenum Technologies', owner_email: 'a@example.com',
      refresh_label: 'Every 1 hr', runs_per_day: 24, enabled: true, status: 'ready', removed: false,
      last_run_at: '2026-12-01T10:07:00Z', next_run_at: '2026-12-01T11:07:00Z',
      runs_30d: 20, cost_30d_usd: 2.726, avg_cost_per_run_usd: 0.1363, projected_30d_usd: 81.98 },
    { id: 'off', name: 'Energy by floor', organization_name: 'Northbridge Estates Ltd', owner_email: 'b@example.com',
      refresh_label: 'Daily at 02:00', runs_per_day: 1, enabled: false, status: 'paused', removed: false,
      last_run_at: null, next_run_at: null, runs_30d: 0, cost_30d_usd: 0, avg_cost_per_run_usd: null, projected_30d_usd: 0 }
  ]
};

function ctl(state) {
  const calls = [];
  const c = {
    state: Object.assign({ rcaData: DATA, rcaLoadedAt: NOW.getTime() - 60000 }, state),
    rcaLoad: () => calls.push(['load']),
    rcaSetEnabled: (id, on) => calls.push(['enabled', id, on]),
    rcaAskRemove: (id) => calls.push(['ask', id]),
    rcaCancelRemove: () => calls.push(['cancel']),
    rcaRemove: (id) => calls.push(['remove', id]),
    rcaSetFilter: (f) => calls.push(['filter', f])
  };
  return { c, calls };
}

test('relative times read as a person says them', () => {
  assert.equal(relTime('2026-12-01T10:27:00Z', NOW), '3 min ago');
  assert.equal(relTime('2026-12-01T11:07:00Z', NOW), 'in 37 min');
  assert.equal(relTime('2026-11-29T10:30:00Z', NOW), '2 days ago');
  assert.equal(relTime(null, NOW), '—');
});

test('active cards come first, costliest first, and an hourly card is flagged', () => {
  const v = rcaVals(ctl().c, NOW);
  assert.equal(v.rcaFilter, 'active');
  assert.deepEqual(v.rcaRows.map((r) => r.id), ['hourly', 'daily']);
  const [hourly, daily] = v.rcaRows;
  assert.equal(hourly.hot, true);
  assert.equal(daily.hot, false);
  assert.equal(hourly.cadence, 'Every 1 hr');
  assert.equal(hourly.perDay, '24 runs a day');
  assert.equal(hourly.cost, '$2.73');
  assert.equal(hourly.perRun, '$0.14 a run');
  assert.equal(hourly.projected, '$81.98');
  assert.equal(hourly.nextRun, 'in 37 min');
  assert.equal(hourly.toggleLabel, 'Pause');
});

test('the summary says what is running and what it will cost', () => {
  const v = rcaVals(ctl().c, NOW);
  assert.equal(v.rcaSummary, '2 cards are refreshing on a schedule — about 25 paid runs a day, $85.50 over the next 30 days.');
  assert.deepEqual(v.rcaCards.map((c) => c.value), ['2', '25', '$4.60', '$85.50']);
  assert.deepEqual(v.rcaFilters.map((f) => [f.key, f.count]), [['active', 2], ['paused', 1], ['all', 3]]);
});

test('a paused card offers Resume, shows no next run and projects nothing', () => {
  const v = rcaVals(ctl({ rcaFilter: 'paused' }).c, NOW);
  assert.deepEqual(v.rcaRows.map((r) => r.id), ['off']);
  const [r] = v.rcaRows;
  assert.equal(r.stateLabel, 'Paused');
  assert.equal(r.toggleLabel, 'Resume');
  assert.equal(r.nextRun, '—');
  assert.equal(r.projected, '—');
  assert.equal(r.perDay, 'Not refreshing');
});

test('the row buttons call the controller with that card', () => {
  const { c, calls } = ctl();
  const v = rcaVals(c, NOW);
  v.rcaRows[0].toggle();
  v.rcaRows[0].askRemove();
  v.rcaRows[0].remove();
  v.rcaFilters[1].pick();
  assert.deepEqual(calls, [['enabled', 'hourly', false], ['ask', 'hourly'], ['remove', 'hourly'], ['filter', 'paused']]);
  const asking = rcaVals(ctl({ rcaConfirm: 'hourly' }).c, NOW);
  assert.equal(asking.rcaRows[0].confirming, true);
  assert.equal(asking.rcaRows[1].confirming, false);
});

test('unknown cost reads as a dash, never $0', () => {
  const d = { ...DATA, costs_read: false, totals: { ...DATA.totals, cost_30d_usd: null },
    cards: [{ ...DATA.cards[1], cost_30d_usd: null, runs_30d: null, avg_cost_per_run_usd: null, projected_30d_usd: null }] };
  const v = rcaVals(ctl({ rcaData: d }).c, NOW);
  assert.equal(v.rcaRows[0].cost, '—');
  assert.equal(v.rcaRows[0].runs, '—');
  assert.equal(v.rcaRows[0].projected, '—');
  assert.equal(v.rcaCards[2].value, '—');
  assert.equal(v.rcaCards[2].hint, 'Run costs could not be read');
});

test('before the first read there is nothing to show and a failure offers a retry', () => {
  const { c, calls } = ctl({ rcaData: null, rcaLoading: true });
  const v = rcaVals(c, NOW);
  assert.equal(v.rcaStatus.loading, true);
  assert.equal(v.rcaCards, null);
  assert.deepEqual(v.rcaRows, []);
  const failed = rcaVals(ctl({ rcaData: null, rcaErr: 'HTTP 500' }).c, NOW);
  assert.equal(failed.rcaStatus.error, 'HTTP 500');
  failed.rcaStatus.retry();
  assert.deepEqual(calls, []);
});

test('pausing patches the row, then reads the list again; a failure leaves the row alone', async () => {
  const orig = { set: superAdminApi.setReportCardEnabled, list: superAdminApi.reportCards };
  const sent = [];
  const flashes = [];
  try {
    superAdminApi.reportCards = async () => DATA;
    superAdminApi.setReportCardEnabled = async (id, on) => { sent.push([id, on]); return { ok: true }; };
    const c = Object.assign({ state: { rcaData: DATA }, setState(p) { this.state = Object.assign({}, this.state, p); }, flash: (m) => flashes.push(m) }, reportCardsAdminMethods);
    await c.rcaSetEnabled('hourly', false);
    assert.deepEqual(sent, [['hourly', false]]);
    assert.match(flashes[0], /^Paused/);

    superAdminApi.setReportCardEnabled = async () => { throw new Error('HTTP 403'); };
    const d = Object.assign({ state: { rcaData: DATA }, setState(p) { this.state = Object.assign({}, this.state, p); }, flash: (m) => flashes.push(m) }, reportCardsAdminMethods);
    await d.rcaSetEnabled('hourly', false);
    assert.equal(d.state.rcaData.cards[1].enabled, true);
    assert.equal(d.state.rcaBusy, null);
    assert.match(flashes[1], /Could not pause the card: HTTP 403/);
  } finally {
    superAdminApi.setReportCardEnabled = orig.set;
    superAdminApi.reportCards = orig.list;
  }
});

test('the console opens Scheduled cards and reads it on the way in', () => {
  const loads = [];
  const set = [];
  const c = { state: {}, setState: (p) => set.push(p), rcaLoad: () => loads.push(1) };
  const v = superAdminMethods.saValsBase.call(c, { saPage: 'cards', saCompanies: [] });
  assert.equal(v.saPage, 'cards');
  v.saGoCards();
  assert.deepEqual(set[0], { saPage: 'cards', rcaConfirm: null });
  assert.equal(loads.length, 1);
  assert.equal(superAdminMethods.saValsBase.call(c, { saPage: 'nonsense', saCompanies: [] }).saPage, 'companies');
});
