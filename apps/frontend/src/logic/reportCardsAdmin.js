// reportCardsAdmin — the Super Admin console's Scheduled cards page
// (components/shell/ReportCardsAdminPage.jsx): every company's report cards, how often each
// refreshes, what it has cost and will cost, with Pause / Resume / Remove.
//
// Why it exists (1 Dec 2026): a card set to refresh every hour re-asked the same question 21
// times in a day, each a paid model run and each a new row on the Sessions page. Only the
// card's owner could stop it, and their page had Remove but no pause.
//
// rcaVals() is pure over the controller's state; the methods are mixed into
// HoistraLogic.prototype and `this` is the controller.
import { superAdminApi } from '../api/superAdmin.js';
import { fmtUsd } from './platformCost.js';

// A card refreshing this often or faster is flagged on its row: hourly is 24 paid runs a day.
export const HOT_RUNS_PER_DAY = 12;

const errText = (e) => (e && e.message) || String(e || 'no reason given');

export const reportCardsAdminMethods = {
  rcaValsFor() { return rcaVals(this); },

  async rcaLoad() {
    const seq = (this._rcaSeq = (this._rcaSeq || 0) + 1);
    this.setState({ rcaLoading: true, rcaErr: '' });
    try {
      const out = await superAdminApi.reportCards();
      if (seq !== this._rcaSeq) return;
      this.setState({ rcaLoading: false, rcaData: out || null, rcaLoadedAt: Date.now() });
    } catch (e) {
      if (seq !== this._rcaSeq) return;
      this.setState({ rcaLoading: false, rcaErr: errText(e) });
    }
  },

  // Pause or resume. The row shows the new state as soon as the server agrees, then the
  // whole list is read again so the totals and the projected cost follow.
  async rcaSetEnabled(id, enabled) {
    if (this.state.rcaBusy) return;
    this.setState({ rcaBusy: id });
    try {
      await superAdminApi.setReportCardEnabled(id, enabled);
      this.setState({ rcaBusy: null, rcaData: patchCard(this.state.rcaData, id, { enabled: !!enabled, status: enabled ? 'pending' : 'paused' }) });
      if (typeof this.flash === 'function') this.flash(enabled ? 'Resumed — the card refreshes on its schedule again.' : 'Paused — the card will not refresh until it is resumed.');
      this.rcaLoad();
    } catch (e) {
      this.setState({ rcaBusy: null });
      if (typeof this.flash === 'function') this.flash((enabled ? 'Could not resume the card: ' : 'Could not pause the card: ') + errText(e));
    }
  },

  // Remove asks first, on the row itself.
  rcaAskRemove(id) { this.setState({ rcaConfirm: id }); },
  rcaCancelRemove() { this.setState({ rcaConfirm: null }); },
  async rcaRemove(id) {
    if (this.state.rcaBusy) return;
    this.setState({ rcaBusy: id });
    try {
      await superAdminApi.removeReportCard(id);
      const d = this.state.rcaData;
      this.setState({ rcaBusy: null, rcaConfirm: null,
        rcaData: d ? Object.assign({}, d, { cards: (d.cards || []).filter((c) => c.id !== id) }) : d });
      if (typeof this.flash === 'function') this.flash('Removed — the card is off its owner\'s report and will not refresh.');
      this.rcaLoad();
    } catch (e) {
      this.setState({ rcaBusy: null });
      if (typeof this.flash === 'function') this.flash('Could not remove the card: ' + errText(e));
    }
  },

  rcaSetFilter(f) { this.setState({ rcaFilter: f }); }
};

function patchCard(d, id, patch) {
  if (!d) return d;
  return Object.assign({}, d, { cards: (d.cards || []).map((c) => (c.id === id ? Object.assign({}, c, patch) : c)) });
}

// "3 min ago", "in 52 min", "2 days ago". Null in, a dash out.
export function relTime(iso, now) {
  if (!iso) return '—';
  const t = new Date(iso).getTime();
  if (isNaN(t)) return '—';
  const diff = Math.round((t - now.getTime()) / 60000);
  const a = Math.abs(diff);
  const span = a < 1 ? 'under a minute' : a < 60 ? a + ' min' : a < 48 * 60 ? Math.round(a / 60) + ' hr' : Math.round(a / 1440) + ' days';
  if (a < 1) return 'just now';
  return diff < 0 ? span + ' ago' : 'in ' + span;
}

function stateOf(c) {
  if (c.removed) return { key: 'removed', label: 'Removed' };
  if (!c.enabled) return { key: 'paused', label: 'Paused' };
  if (c.status === 'error' || c.last_error) return { key: 'failing', label: 'Last run failed' };
  return { key: 'active', label: 'Active' };
}

const money = (v) => (v === null || v === undefined ? '—' : fmtUsd(v, 2));

export function rcaVals(ctl, now) {
  const s = ctl.state || {};
  const at = now || new Date();
  const d = s.rcaData;
  const cards = (d && d.cards) || [];
  const t = (d && d.totals) || {};
  const filter = s.rcaFilter === 'paused' || s.rcaFilter === 'all' ? s.rcaFilter : 'active';
  const counts = { active: 0, paused: 0, all: cards.length };
  cards.forEach((c) => { if (c.enabled && !c.removed) counts.active += 1; else if (!c.removed) counts.paused += 1; });

  const shown = cards
    .filter((c) => (filter === 'all' ? true : filter === 'active' ? c.enabled && !c.removed : !c.enabled && !c.removed))
    // What will spend the most first; among equals, the most frequent.
    .slice().sort((a, b) => (Number(b.projected_30d_usd) || 0) - (Number(a.projected_30d_usd) || 0)
      || (Number(b.runs_per_day) || 0) - (Number(a.runs_per_day) || 0));

  const rows = shown.map((c) => {
    const st = stateOf(c);
    const busy = s.rcaBusy === c.id;
    const hot = c.enabled && !c.removed && Number(c.runs_per_day) >= HOT_RUNS_PER_DAY;
    return {
      id: c.id,
      name: c.name || c.prompt || 'Untitled card',
      prompt: c.prompt || '',
      company: c.organization_name || 'No company',
      owner: c.owner_email || 'Unknown owner',
      cadence: c.refresh_label || '—',
      perDay: c.enabled && !c.removed ? (Math.round((Number(c.runs_per_day) || 0) * 10) / 10) + ' runs a day' : 'Not refreshing',
      hot,
      state: st.key, stateLabel: st.label,
      lastRun: relTime(c.last_run_at, at),
      nextRun: c.enabled && !c.removed ? relTime(c.next_run_at, at) : '—',
      error: c.last_error || '',
      runs: c.runs_30d === null || c.runs_30d === undefined ? '—' : String(c.runs_30d),
      cost: money(c.cost_30d_usd),
      perRun: c.avg_cost_per_run_usd === null || c.avg_cost_per_run_usd === undefined ? '' : fmtUsd(c.avg_cost_per_run_usd, 2) + ' a run',
      projected: !c.enabled || c.removed ? '—' : money(c.projected_30d_usd),
      busy,
      canToggle: !c.removed,
      toggleLabel: c.enabled ? 'Pause' : 'Resume',
      toggleIcon: c.enabled ? 'ph-pause' : 'ph-play',
      toggle: () => ctl.rcaSetEnabled(c.id, !c.enabled),
      confirming: s.rcaConfirm === c.id,
      askRemove: () => ctl.rcaAskRemove(c.id),
      cancelRemove: () => ctl.rcaCancelRemove(),
      remove: () => ctl.rcaRemove(c.id)
    };
  });

  const runsPerDay = Number(t.runs_per_day) || 0;
  const summary = !d ? ''
    : counts.active === 0
      ? (cards.length ? 'No card is refreshing on a schedule right now.' : 'No company has a scheduled report card.')
      : counts.active + (counts.active === 1 ? ' card is' : ' cards are') + ' refreshing on a schedule — about '
        + (Math.round(runsPerDay * 10) / 10) + ' paid runs a day'
        + (t.projected_30d_usd === null || t.projected_30d_usd === undefined ? '.' : ', ' + money(t.projected_30d_usd) + ' over the next 30 days.');

  return {
    rcaStatus: {
      loading: !!s.rcaLoading && !d,
      refreshing: !!s.rcaLoading && !!d,
      error: s.rcaErr || '',
      retry: () => ctl.rcaLoad()
    },
    rcaReload: () => ctl.rcaLoad(),
    rcaReadAt: s.rcaLoadedAt ? 'Read ' + relTime(new Date(s.rcaLoadedAt).toISOString(), at) : '',
    rcaSummary: summary,
    rcaCards: d ? [
      { label: 'Active cards', value: String(counts.active), hint: counts.paused ? counts.paused + ' paused' : 'None paused' },
      { label: 'Runs a day', value: String(Math.round(runsPerDay * 10) / 10), hint: 'At each active card\'s cadence' },
      { label: 'Cost, last ' + (d.window_days || 30) + ' days', value: money(t.cost_30d_usd), hint: d.costs_read === false ? 'Run costs could not be read' : 'Model spend on card refreshes' },
      { label: 'Next 30 days', value: money(t.projected_30d_usd), hint: 'If nothing is paused' }
    ] : null,
    rcaFilter: filter,
    rcaFilters: [['active', 'Active'], ['paused', 'Paused'], ['all', 'All']].map(([k, label]) => ({
      key: k, label, count: counts[k], current: filter === k, pick: () => ctl.rcaSetFilter(k)
    })),
    rcaRows: rows,
    rcaEmpty: d && !rows.length
      ? (filter === 'paused' ? 'No paused cards.' : filter === 'active' ? 'No card is refreshing on a schedule.' : 'No company has a scheduled report card.')
      : ''
  };
}
