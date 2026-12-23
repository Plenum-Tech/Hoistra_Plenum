// scope — the global scope bar under the top header (Hoistra v2 section 2, 14 Dec 2026).
//
// The prototype's bar, field for field: Portfolio, Country, Building, Period and Currency, each a
// labelled trigger opening a grouped list (searchable past eight entries), and Reset once
// Portfolio, Country or Building differs from its default. One setting for every page.
//
//   Portfolio  the company's portfolios (GET /api/portfolios, logic/portfolios.js), each with its
//              building count (15 Dec 2026). Picking one resets Country and Building, as the
//              prototype does, narrows both lists to the portfolio's buildings, takes the
//              portfolio's reporting currency when it has one, and goes with every read and every
//              question as X-Scope-Portfolio - the pages and the orchestrator answer for that
//              portfolio only. An administrator manages portfolios from the same list.
//   Country    the countries the building register holds (with their building counts), then
//              the prototype's other forty. Picking one narrows Building, and goes with every
//              read and every question as X-Scope-Country (api/client.js): each service holds
//              its reads to the caller's buildings in that country, so the pages and the
//              orchestrator answer for that country only.
//   Building   the account's buildings, grouped by country; picking one is the account's
//              selected building (PATCH /api/auth/me/selected-building, auth.js), as the top
//              bar's switcher always kept it.
//   Period     the prototype's six periods. Home's P&L and Platform value are read for it
//              (GET /api/value/summary?period=), and so are the dated registers: maintenance
//              decisions and inspections, work orders, energy anomalies and floor meters
//              (scopePeriod). The top bar's Critical is not: it is what is owed now, whenever
//              it was raised. Compliance and Vendors are not either (Hussain, 14 Dec 2026).
//              The orchestrator is told the period with each question.
//   Currency   the reporting currencies core.cvt converts (constants FX); the orchestrator
//              is told it too, with the rate, so an answer is in the same money as the page.
//
// Country, Period and Currency are this browser's (localStorage "hoistra.scope.v2", restored on
// load as SCOPE0). Every change goes through scopeSave(patch), so dependent fields stay in step.
import { countryMeta } from './complianceLive.js';
import { FX, FX_SOURCE } from './constants.js';
import { setScopeCountry, scopeCountrySent, setScopePortfolio, scopePortfolioSent, setScopeBuilding } from '../api/client.js';

const KEY = 'hoistra.scope.v2';
export const SCOPE_DEFAULTS = { scPortfolio: 'all', scCountry: 'all', scBuilding: 'all', scPeriod: 'ytd', currency: 'GBP' };

const CN = { US: 'United States', CN: 'China', DE: 'Germany', JP: 'Japan', IN: 'India', UK: 'United Kingdom', FR: 'France', IT: 'Italy', CA: 'Canada', BR: 'Brazil', RU: 'Russia', ES: 'Spain', KR: 'South Korea', AU: 'Australia', MX: 'Mexico', TR: 'Türkiye', ID: 'Indonesia', NL: 'Netherlands', SA: 'Saudi Arabia', PL: 'Poland', CH: 'Switzerland', TW: 'Taiwan', BE: 'Belgium', AR: 'Argentina', SE: 'Sweden', IE: 'Ireland', IL: 'Israel', SG: 'Singapore', AE: 'UAE', TH: 'Thailand', AT: 'Austria', NO: 'Norway', PH: 'Philippines', VN: 'Vietnam', BD: 'Bangladesh', DK: 'Denmark', MY: 'Malaysia', CO: 'Colombia', HK: 'Hong Kong', ZA: 'South Africa' };
const C40 = ['US', 'CN', 'DE', 'JP', 'IN', 'UK', 'FR', 'IT', 'CA', 'BR', 'RU', 'ES', 'KR', 'AU', 'MX', 'TR', 'ID', 'NL', 'SA', 'PL', 'CH', 'TW', 'BE', 'AR', 'SE', 'IE', 'IL', 'SG', 'AE', 'TH', 'AT', 'NO', 'PH', 'VN', 'BD', 'DK', 'MY', 'CO', 'HK', 'ZA'];
const PERIODS = [['today', 'Today'], ['7d', 'Last 7 days'], ['mtd', 'Month to date'], ['qtd', 'Quarter to date'], ['ytd', 'Year to date'], ['12m', 'Last 12 months']];
const CURN = { GBP: 'Pounds sterling', USD: 'US dollars', AED: 'UAE dirhams', SGD: 'Singapore dollars', AUD: 'Australian dollars' };
const COMMON = ['GBP', 'USD'];
// The markets Energy has a pack for (energy.js): a country outside them leaves its chips on all.
const ENERGY_PACKS = ['UK', 'US', 'SG', 'AE'];

const nameOf = (cc) => CN[cc] || (countryMeta(cc) && countryMeta(cc).name) || cc;

function store() {
  try { return typeof localStorage !== 'undefined' ? localStorage : (typeof window !== 'undefined' && window.localStorage) || null; } catch (e) { return null; }
}

// What the last visit left, checked: anything unknown reads as the default.
export function loadScope() {
  const out = Object.assign({}, SCOPE_DEFAULTS);
  try {
    const st = store();
    const raw = st && JSON.parse(st.getItem(KEY) || 'null');
    if (raw && typeof raw.c === 'string' && raw.c) out.scCountry = raw.c;
    if (raw && typeof raw.p === 'string' && /^[0-9a-f-]{36}$/i.test(raw.p)) out.scPortfolio = raw.p;
    if (raw && typeof raw.b === 'string' && raw.b && raw.b.length <= 64) out.scBuilding = raw.b;
    if (raw && PERIODS.some((p) => p[0] === raw.t)) out.scPeriod = raw.t;
    if (raw && FX[raw.currency]) out.currency = raw.currency;
    // Pounds are kept as a choice only when somebody picked them; otherwise the money shows in the
    // currency it is held in (core.js shownCurrency).
    if (raw && raw.curPicked === true) out.scCurPicked = true;
  } catch (e) { /* defaults */ }
  return out;
}
export const SCOPE0 = loadScope();
// Before the first read goes out: a reload keeps the country the last visit chose.
setScopeCountry(SCOPE0.scCountry);
setScopePortfolio(SCOPE0.scPortfolio);
setScopeBuilding(SCOPE0.scBuilding);

const COUNTS_KEY = 'hoistra.scope.countries.v1';
const BLDS_KEY = 'hoistra.scope.buildings.v1';
const PERIOD_WORDS = { today: 'today only', '7d': 'the last 7 days', mtd: 'this month to date', qtd: 'this quarter to date', ytd: 'this year to date', '12m': 'the last 12 months' };

export const scopeMethods = {
  // The one way scope changes. A building outside the country chosen is let go.
  scopeSave(patch) {
    const p = Object.assign({}, patch || {});
    // A portfolio is chosen above country, as in the prototype: Country and Building start over,
    // and the money is the portfolio's own reporting currency when it names one we convert to.
    if ('scPortfolio' in p) {
      if (!('scCountry' in p)) p.scCountry = 'all';
      if (!('scBuilding' in p)) p.scBuilding = 'all';
      const port = this.pfFind ? this.pfFind(p.scPortfolio) : null;
      if (port && port.reporting_currency && FX[port.reporting_currency] && !('currency' in p)) { p.currency = port.reporting_currency; p.scCurPicked = true; }
      const sel = this.state.account && this.state.account.selected_building_id;
      if (sel && typeof this.authSelectBuilding === 'function' && (!port || (port.building_ids || []).indexOf(sel) < 0) && p.scPortfolio !== 'all') this.authSelectBuilding(null);
    }
    // A new country starts the building over, as a new portfolio does (the prototype's bar).
    if ('scCountry' in p && !('scBuilding' in p) && p.scCountry !== this.state.scCountry) p.scBuilding = 'all';
    if ('scCountry' in p && p.scCountry !== 'all') {
      const sel = this.state.account && this.state.account.selected_building_id;
      const cc = sel && this.scopeCountryOf(sel);
      if (sel && cc !== p.scCountry && typeof this.authSelectBuilding === 'function') this.authSelectBuilding(null);
    }
    // The pages' own filters follow the bar (Hoistra v2 section 12): the Compliance console's
    // country / region / building and Energy's market chips. Empty means all. The Compliance
    // Engine instance keeps its own area scoping.
    if ('scCountry' in p) {
      const c = p.scCountry === 'all' ? null : p.scCountry;
      if (this.state.instance !== 'comp') Object.assign(p, { ccCountries: c ? [c] : [], ccStates: [], ccBuildings: [] });
      p.eScope = c && ENERGY_PACKS.indexOf(c) > -1 ? [c] : [];
    }
    this.setState(Object.assign(p, { scOpen: null, scQ: '' }), () => {
      try {
        const st = store();
        if (st) st.setItem(KEY, JSON.stringify({ p: this.state.scPortfolio, c: this.state.scCountry, b: this.state.scBuilding, t: this.state.scPeriod, currency: this.state.currency, curPicked: this.state.scCurPicked && this.state.currency === 'GBP' ? true : undefined }));
      } catch (e) { /* the bar still works for this visit */ }
      // Everything read for the period is re-read under a new one: the money cards, and the
      // maintenance, assets and energy registers.
      if ('scPeriod' in p && this.state.signedIn) {
        if (typeof this.resetLiveData === 'function') this.resetLiveData();
        if (typeof this.loadLiveData === 'function') this.loadLiveData();
      }
    });
  },

  // After every setState (HoistraLogic.setState): the country the requests carry follows the
  // bar. Not while a superadmin views as another company (the lookup is the caller's own
  // company's) or in the Super Admin console. A change re-reads every register, as a
  // building switch does; the first call only sets it.
  scopeAfterChange() {
    const st = this.state;
    // The company's portfolios are read when the Portfolio field is first opened - and at once when
    // a portfolio was kept from the last visit, to show its name and check it still exists.
    if (st.signedIn && st.scPortfolio && st.scPortfolio !== 'all' && typeof this.portfoliosLoad === 'function') this.portfoliosLoad();
    // A superadmin viewing a company is scoped too (15 Dec 2026); the Super Admin console is not.
    const ok = st.signedIn && !st.saOn;
    const want = ok && st.scCountry && st.scCountry !== 'all' ? st.scCountry : null;
    const wantP = ok && st.scPortfolio && st.scPortfolio !== 'all' ? st.scPortfolio : null;
    const wantB = ok && st.scBuilding && st.scBuilding !== 'all' ? st.scBuilding : null;
    const key = (want || '') + '|' + (wantP || '') + '|' + (wantB || '');
    const first = this._scopeKey === undefined;
    if (!first && this._scopeKey === key) return;
    this._scopeKey = key;
    this._scopeSent = want;
    this._pfSent = wantP;
    this._bSent = wantB;
    const changed = setScopeCountry(want);
    const changedP = setScopePortfolio(wantP);
    const changedB = setScopeBuilding(wantB);
    if (first || !(changed || changedP || changedB) || !st.signedIn) return;
    if (typeof this.resetLiveData === 'function') this.resetLiveData();
    if (typeof this.loadLiveData === 'function') this.loadLiveData();
  },

  // The countries the company's register holds, with their building counts. Read from the
  // register while no country is set; once one is, the register on screen is that country's
  // alone, so the last full count is kept (per company, across reloads) for the bar to list.
  scopeCounts() {
    const st = this.state;
    const org = String((st.account && st.account.organization_id) || '');
    if (!this._scCounts || this._scCountsOrg !== org) {
      this._scCountsOrg = org;
      this._scCounts = {};
      try { const st0 = store(); const all = st0 && JSON.parse(st0.getItem(COUNTS_KEY) || 'null'); if (all && all.org === org && all.counts) this._scCounts = all.counts; } catch (e) { /* none kept */ }
    }
    const rows = typeof this.bldData === 'function' ? this.bldData() : [];
    if ((!st.scCountry || st.scCountry === 'all') && !this._scopeSent && !this._pfSent && !this._bSent && rows.length) {
      const counts = {};
      rows.forEach((b) => { if (b && b.cc && b.cc !== '—') counts[b.cc] = (counts[b.cc] || 0) + 1; });
      if (JSON.stringify(counts) !== JSON.stringify(this._scCounts)) {
        this._scCounts = counts;
        try { const st0 = store(); if (st0) st0.setItem(COUNTS_KEY, JSON.stringify({ org: org, counts: counts })); } catch (e) { /* this visit only */ }
      }
    }
    return this._scCounts;
  },

  // The scope bar's period for a read that lists dated work (Hussain, 14 Dec 2026: work
  // orders, assets, maintenance and energy; not compliance or vendors). `q` is the query the
  // read takes — { period } for the maintenance and energy reads, { from_date } for the work
  // order list — and `days` the same window as a day count, for a read that takes one.
  scopePeriod(now) {
    const key = PERIODS.some((p) => p[0] === this.state.scPeriod) ? this.state.scPeriod : 'ytd';
    const at = now || new Date();
    const day = Date.UTC(at.getUTCFullYear(), at.getUTCMonth(), at.getUTCDate());
    const end = day + 86400000;
    const start = {
      today: day, '7d': end - 7 * 86400000,
      mtd: Date.UTC(at.getUTCFullYear(), at.getUTCMonth(), 1),
      qtd: Date.UTC(at.getUTCFullYear(), 3 * Math.floor(at.getUTCMonth() / 3), 1),
      ytd: Date.UTC(at.getUTCFullYear(), 0, 1),
      '12m': end - 365 * 86400000
    }[key];
    return { key: key, q: { period: key }, from: new Date(start).toISOString(), days: Math.min(365, Math.max(1, Math.round((end - start) / 86400000))) };
  },

  // What the orchestrator is told with every question: the scope on the bar, so the answer is
  // for it and says so. Empty when nothing is narrowed and the money is in pounds.
  // What the orchestrator is told about the scope bar - only what its reads are really narrowed to
  // (15 Dec 2026 review). A superadmin's chat reads are not narrowed by the bar
  // (svc-deepagents principal), and no country is sent while acting for a company. Money is
  // written as the records hold it: the page converts every £ amount to the reporting currency
  // itself (core.cvt), so an amount the model converted was converted twice, a USD amount was
  // "converted" at the pound's rate, and the figure check dropped it as untraceable.
  scopeForChat() {
    const st = this.state;
    const acc = st.account || {};
    // Everyone's reads are narrowed by the bar now, a superadmin's for the company in view included.
    const country = st.saOn ? null : scopeCountrySent();
    const portId = st.saOn ? null : scopePortfolioSent();
    const port = portId && this.pfFind ? this.pfFind(portId) : null;
    const bid = st.scBuilding && st.scBuilding !== 'all' ? st.scBuilding : acc.selected_building_id;
    const sel = !st.saOn && bid ? this.scopeAllBuildings().find((b) => b.id === bid) || null : null;
    const parts = [];
    if (port) parts.push('portfolio ' + port.name);
    if (country) parts.push('country ' + nameOf(country));
    if (sel) parts.push('building ' + (sel.name || sel.building_code));
    if (st.scPeriod && st.scPeriod !== 'ytd') parts.push('period ' + (PERIOD_WORDS[st.scPeriod] || st.scPeriod));
    const cur = FX[st.currency] && st.currency !== 'GBP' ? st.currency : null;
    if (!parts.length && !cur) return '';
    return 'The user has set a scope on the scope bar'
      + (parts.length ? ': ' + parts.join(', ') + '. Answer only for that scope, and say which scope the answer covers.' : '.')
      + (cur ? ' The reporting currency is ' + cur + '. Write every amount exactly as the records give it, in its own currency, and never convert one: the page converts pound amounts to ' + cur + ' itself.' : '');
  },

  // A building's country: the live register's (buildingsLive.js shapes it as `cc`), else the one
  // the bar kept for it (scopeKnown). The register is emptied and read again on every scope change
  // (10-20 s) and holds only the narrowed buildings once it answers, so a lookup that read it alone
  // dropped every building from the Building list while it reloaded (15 Dec 2026: portfolio nnn +
  // United Kingdom showed only "All buildings", though two of its buildings are in the UK).
  scopeCountryOf(buildingId) {
    const rows = typeof this.bldData === 'function' ? this.bldData() : [];
    const hit = rows.find((b) => b && (b.buildingId === buildingId || b.id === buildingId));
    if (hit && hit.cc && hit.cc !== '—') return hit.cc;
    const kept = this.scopeKnown().byId[buildingId];
    return (kept && kept.cc) || null;
  },

  // A building's region for the Building list, the same way: live row first, then the kept one.
  scopeRegionOf(buildingId) {
    const rows = typeof this.bldData === 'function' ? this.bldData() : [];
    const hit = rows.find((b) => b && (b.buildingId === buildingId || b.id === buildingId));
    if (hit && hit.state && hit.state !== '—') return hit.state;
    const kept = this.scopeKnown().byId[buildingId];
    return (kept && kept.region) || '';
  },

  // The company's buildings as the bar knows them, kept per company on this device: id, name, code,
  // country and region. Taken whole from the register whenever it is read unnarrowed; a narrowed
  // read still updates the country and region of the buildings it holds. A visit that opens with a
  // portfolio already on the bar never reads the whole register, which is why it is kept at all.
  scopeKnown() {
    const st = this.state;
    const acc = st.account || {};
    const org = String(st.viewOrgId || acc.organization_id || '');
    const index = (list) => { const by = {}; list.forEach((b) => { if (b && b.id) by[b.id] = b; }); return by; };
    if (!this._scAll || this._scAll.org !== org) {
      let list = [];
      try { const st0 = store(); const kept = st0 && JSON.parse(st0.getItem(BLDS_KEY) || 'null'); if (kept && kept.org === org && Array.isArray(kept.list)) list = kept.list; } catch (e) { /* none kept */ }
      this._scAll = { org: org, list: list, byId: index(list), rows: null };
    }
    const rows = typeof this.bldData === 'function' ? this.bldData() : [];
    // Only when the register itself changed: this runs for every building on every render.
    if (!rows.length || this._scAll.rows === rows) return this._scAll;
    this._scAll.rows = rows;
    const live = rows.filter((r) => r && r.buildingId).map((r) => ({
      id: r.buildingId, name: r.name, building_code: r.code || r.id,
      cc: r.cc && r.cc !== '—' ? r.cc : null, region: r.state && r.state !== '—' ? r.state : ''
    }));
    const sig = (list) => list.map((b) => [b.id, b.name, b.cc || '', b.region || ''].join(':')).join('|');
    const narrowed = !!(this._scopeKey && this._scopeKey !== '||');
    let next = this._scAll.list;
    if (!narrowed) next = live;
    else if (next.length) {
      const by = index(live);
      next = next.map((b) => (by[b.id] ? Object.assign({}, b, { cc: by[b.id].cc, region: by[b.id].region }) : b));
    }
    if (sig(next) !== sig(this._scAll.list)) {
      this._scAll = { org: org, list: next, byId: index(next), rows: rows };
      try { const st0 = store(); if (st0) st0.setItem(BLDS_KEY, JSON.stringify({ org: org, list: next })); } catch (e) { /* this visit only */ }
    }
    return this._scAll;
  },

  // The company's buildings for the Building list and the portfolio manager, whatever the bar holds:
  // the account's own list - or, for a superadmin viewing a company, that company's register as it
  // was last read unnarrowed (the account's list is their own company's).
  scopeAllBuildings() {
    const st = this.state;
    const acc = st.account || {};
    const known = this.scopeKnown();
    if (!st.viewOrgId) return Array.isArray(acc.buildings) ? acc.buildings : [];
    if (known.list.length) return known.list;
    // Nothing kept yet: the buildings the register holds under the bar, which is what the bar
    // narrows to anyway.
    const rows = typeof this.bldData === 'function' ? this.bldData() : [];
    return rows.filter((r) => r && r.buildingId).map((r) => ({ id: r.buildingId, name: r.name, building_code: r.code || r.id }));
  },

  scopeVals(s) {
    const rows = typeof this.bldData === 'function' ? this.bldData() : [];
    const pf = s.pfList || null;
    const ports = pf && pf.configured ? pf.portfolios || [] : [];
    const port = ports.find((x) => x.id === s.scPortfolio) || null;
    const inPort = port ? new Set(port.building_ids || []) : null;
    // A portfolio holds the Country list to its buildings' countries, counted within it.
    let counts = this.scopeCounts();
    if (port) {
      counts = {};
      (port.building_ids || []).forEach((id) => { const cc = this.scopeCountryOf(id); if (cc) counts[cc] = (counts[cc] || 0) + 1; });
    }
    const ccs = Object.keys(counts).sort();
    const cty = s.scCountry || 'all';
    const acc = s.account || {};
    const all = this.scopeAllBuildings().filter((b) => !inPort || inPort.has(b.id));
    const canPick = !s.saOn && !s.viewOrgId && all.length > 1;
    // The bar's building (sent with every read); an account's saved selection still shows.
    const bid = s.scBuilding && s.scBuilding !== 'all' ? s.scBuilding : acc.selected_building_id;
    const sel = bid ? all.find((b) => b.id === bid) || null : null;
    const ccOf = (b) => this.scopeCountryOf(b.id);
    const inCty = all.filter((b) => cty === 'all' || ccOf(b) === cty);
    // The building's region, from the live register, as the prototype shows beside its name.
    const regionOf = (b) => this.scopeRegionOf(b.id);

    // One field: a trigger and its grouped, searchable list (the prototype's field()).
    const field = (key, label, value, def, groups, set, opt) => {
      const o = opt || {};
      const open = s.scOpen === key, q = open ? String(s.scQ || '').trim().toLowerCase() : '';
      const items = [].concat.apply([], groups.map((g) => g.items));
      const match = (it) => !q || String(it[1]).toLowerCase().indexOf(q) > -1 || String(it[0]).toLowerCase().indexOf(q) > -1 || String(it[3] || '').toLowerCase().indexOf(q) > -1;
      const out = [];
      groups.forEach((g) => {
        const its = g.items.filter(match);
        if (!its.length) return;
        if (g.title) out.push({ key: 'h:' + g.title, head: true, title: g.title });
        its.forEach((it) => out.push({ key: 'o:' + it[0], head: false, code: it[3] || '', l: it[1], meta: it[2] || '', on: it[0] === value, pick: () => { if (set) set(it[0]); else this.setState({ scOpen: null, scQ: '' }); } }));
      });
      const first = items.find(match);
      const chosen = items.find((it) => it[0] === value);
      return {
        key, label, open,
        display: chosen ? (o.short ? o.short(chosen) : chosen[1]) : (o.display || ''),
        edged: open || value !== def,
        w: o.w || '220px', right: !!o.right,
        search: items.length > 8, ph: o.ph || 'Search', q: open ? (s.scQ || '') : '', note: o.note || '',
        rows: out, empty: !out.length,
        toggle: o.inert ? () => {} : () => { if (!open && o.onOpen) o.onOpen(); this.setState((p) => ({ scOpen: p.scOpen === key ? null : key, scQ: '' })); },
        setQ: (e) => this.setState({ scQ: e.target.value }),
        onKey: (e) => {
          if (e.key === 'Escape') this.setState({ scOpen: null, scQ: '' });
          if (e.key === 'Enter' && first && set) set(first[0]);
        }
      };
    };

    const n = (cc) => counts[cc] + (counts[cc] === 1 ? ' building' : ' buildings');
    const fields = [
      // Portfolio: the company's portfolios; an administrator manages them from here.
      field('p', 'Portfolio', port ? port.id : 'all', 'all', [
        { items: [['all', 'All portfolios']] },
        { title: 'Your portfolios', items: ports.map((x) => [x.id, x.name, x.building_count + (x.building_count === 1 ? ' building' : ' buildings') + (x.reporting_currency ? ' · ' + x.reporting_currency : '')]) }
      ].concat(pf && pf.configured && pf.can_manage ? [{ title: 'Manage', items: [['__manage', 'Manage portfolios…', '']] }] : []),
      (v) => (v === '__manage' ? this.setState({ pfOpen: true, scOpen: null, scQ: '' }) : this.scopeSave({ scPortfolio: v })),
      { w: '270px', ph: 'Search portfolios', onOpen: () => { if (typeof this.portfoliosLoad === 'function') this.portfoliosLoad(); },
        note: !pf ? 'Reading portfolios…' : pf.error ? 'Portfolios could not be read (' + pf.error + ').'
          : !pf.configured ? 'Portfolios are not set up on this database yet.'
          : !ports.length ? (pf.can_manage ? 'No portfolios yet - create one with Manage portfolios.' : 'No portfolios yet - an administrator creates them.') : '' }),
      field('c', 'Country', cty, 'all', [
        { items: [['all', 'All countries']] },
        { title: 'In your portfolio', items: ccs.map((c) => [c, nameOf(c), n(c), c]) },
        { title: 'All countries', items: C40.filter((c) => ccs.indexOf(c) < 0).map((c) => [c, CN[c], '', c]) }
      ], (v) => this.scopeSave({ scCountry: v }), { w: '270px', ph: 'Search 40 countries' }),
      field('b', 'Building', sel ? sel.id : 'all', 'all',
        [{ items: [['all', 'All buildings']] }].concat(
          (cty === 'all' ? ccs.concat(['—']) : [cty]).map((cc) => ({
            title: cc === '—' ? 'Country not recorded' : nameOf(cc),
            items: inCty.filter((b) => (ccOf(b) || '—') === cc).map((b) => [b.id, b.name || b.building_code || 'Building', regionOf(b) || b.building_code || ''])
          }))),
        (v) => {
          const picked = v === 'all' ? null : all.find((b) => b.id === v);
          this.scopeSave(Object.assign({ scBuilding: v },
            s.instance !== 'comp' ? { ccBuildings: picked && picked.name ? [picked.name] : [] } : {}));
          if (canPick && typeof this.authSelectBuilding === 'function') this.authSelectBuilding(v === 'all' ? null : v);
        }, { w: '290px', ph: 'Search buildings',
          // Said, not left as a bare "All buildings": the register is read again after every scope
          // change, and a portfolio and a country can share no building.
          note: inCty.length ? '' : (s.bldLoading && !(typeof this.bldIsLive === 'function' && this.bldIsLive()))
            ? 'Reading buildings…' : (port || cty !== 'all') ? 'No buildings in this scope - widen the portfolio or the country.' : '' }),
      field('t', 'Period', s.scPeriod || 'ytd', 'ytd', [{ items: PERIODS }], (v) => this.scopeSave({ scPeriod: v }), { w: '200px', right: true }),
      field('$', 'Currency', this.shownCurrency(), this.heldCurrency(), [
        { title: 'Common', items: COMMON.map((c) => [c, CURN[c], FX[c].s.trim(), c]) },
        { title: 'All currencies', items: Object.keys(FX).filter((c) => COMMON.indexOf(c) < 0).map((c) => [c, CURN[c] || c, FX[c].s.trim(), c]) }
      ], (v) => this.scopeSave({ currency: v, scCurPicked: true }), { w: '270px', ph: 'Search currencies', short: (it) => it[0], right: true, note: 'Fixed rates: ' + FX_SOURCE + '.' })
    ];
    return {
      periodShort: { today: 'Today', '7d': '7 days', mtd: 'MTD', qtd: 'QTD', ytd: 'YTD', '12m': '12 mo' }[s.scPeriod] || 'YTD',
      scopeFields: fields,
      scAnyOpen: !!s.scOpen,
      scClose: () => this.setState({ scOpen: null, scQ: '' }),
      // As the prototype: Reset when Portfolio, Country or Building is not its default.
      scopeResetShow: !!port || cty !== 'all' || !!sel,
      scopeReset: () => {
        if (acc.selected_building_id && canPick && typeof this.authSelectBuilding === 'function') this.authSelectBuilding(null);
        this.scopeSave({ scPortfolio: 'all', scCountry: 'all', scBuilding: 'all' });
      }
    };
  }
};
