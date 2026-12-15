// instances — the four instances a person picks from after signing in (11 Oct 2026).
//
// An instance is the USER view set up for one kind of customer: which reports the navigator
// lists, which spaces sit under them, the four cards across the top of Home, the question in
// the ask bar and the questions pinned under it. Instance 04 is the full platform — the user
// view exactly as it was before instances existed.
//
// What an instance does NOT touch:
//   - the admin view, beyond two additions Hussain asked for (12 Oct 2026): the instance chip in
//     the top bar, and the Compliance Engine's Compliance Graph in the navigator. An admin picks
//     an instance at sign-in and lands in the admin view; the rest of the instance takes effect
//     once they switch to User view.
//   - the superadmin. A superadmin signs straight into the platform console and is never
//     shown the picker; their User view is the full platform, as before.
//   - the data. Every figure on an instance home is read from the same live registers the
//     rest of the app reads (value ledger, maintenance overview, vendor scorecards, the
//     compliance register, the condition scan). The prototype these instances come from
//     (hoistra-frontend-changes, 11 Oct 2026) shows sample estates — Bishopsgate Tower, a
//     Dubai hospital, three owned buildings — and none of those names reach this screen:
//     they are not this company's buildings.
//
// The prototype's data scoping (one building in Ops Brain, a hospital in the Compliance
// Engine) has no live equivalent: the building scope picker in the top bar already narrows
// every read to one building, and the instance does not second-guess it.
//
// The pure shapers here are tested in test/instances.test.mjs; the methods are mixed into
// HoistraLogic.prototype and `this` is the controller.
import { setActiveSpace } from '../api/client.js';
import { isConsultant, isRoleUser, roleHome, roleLabel, roleReports, screensOf } from './accessRoles.js';
import { money, COUNTRY_SHORT } from './homeLive.js';
import { t } from './constants.js';

export const INSTANCES = [
  {
    key: 'ops', n: '01', name: 'Ops Brain', icon: 'ph-brain',
    icp: 'Property manager · UK',
    desc: 'Your daily operations, connected in real time and turned into intelligence that feeds your financial model, so you control your P&L instead of reading it after the fact.',
    reports: ['buildings', 'ops', 'vendors'],
    // The value ledger's module keys (engines/value_ledger.py) this instance answers for. Not
    // compliance: it is not one of this instance's modules (Hussain, 2 Nov 2026).
    value: ['maintenance', 'vendors'],
    placeholder: 'What needs my decision this week?',
    // [chip label, the question it asks]
    pinned: [
      ['What needs my decision this week?', 'What needs my approval today?'],
      ['Which vendor is costing me most?', 'Which vendor is costing me money?'],
      ['Which recommendations were never actioned?', 'Which inspection recommendations were never actioned?'],
      ['Is PPM running to plan?', 'Is planned maintenance running to plan?']
    ],
    asks: {
      buildings: ['What is open across my buildings this week?', 'What documents have I ingested?', 'Which assets are unaccounted for?'],
      vp: ['Is each vendor inside its SLA?', 'Which vendor is costing me money?', 'What service credit can I claim?']
    }
  },
  {
    key: 'comp', n: '02', name: 'Compliance Engine', icon: 'ph-shield-check',
    icp: 'Regulated estates · UAE hospital',
    desc: 'Every room, floor and regulated area provably compliant, every day, without a spreadsheet, a chase email or a surprise on inspection day.',
    // 'graph' is the Compliance Graph report (logic/hoistGraph.js), added 12 Oct 2026. It is the
    // one report this instance shows in the admin view as well.
    reports: ['buildings', 'graph', 'compliance', 'vendors'],
    // Left out on purpose: its value is fines and closures avoided, which nothing measures.
    value: null,
    placeholder: 'Which buildings are out of compliance today?',
    pinned: [
      ['Which buildings are out of compliance?', 'Which buildings are out of compliance today?'],
      ['Which vendors are not eligible?', 'Which vendors are not eligible to work here?'],
      ['What lapses in the next 30 days?', 'What certificates lapse in the next 30 days?'],
      ['Which certificates failed authenticity?', 'Which certificates failed authenticity checks?']
    ],
    asks: {
      buildings: ['Which buildings are out of compliance today?', 'What documents evidence each certificate?', 'Which certificates lapse next?'],
      vp: ['Which vendors are not eligible to work here?', 'Which approvals expire this month?', 'Who can replace a blocked vendor?']
    }
  },
  {
    key: 'assets', n: '03', name: 'Assets Operating System', icon: 'ph-cube',
    icp: 'Building owner · UAE and US',
    desc: 'An estate where no asset fails unannounced and every one runs to the end of its useful life, so capital is spent when the numbers say so and the value of what you own keeps rising.',
    reports: ['buildings', 'energy', 'assets', 'ops', 'vendors'],
    value: ['energy', 'assets', 'maintenance', 'vendors'],
    placeholder: 'Which of my assets are losing value fastest?',
    pinned: [
      ['Which assets are losing value?', 'Which assets are losing value fastest?'],
      ['What is energy telling me about asset health?', 'What is energy telling me about asset health?'],
      ['Which assets should I remediate first?', 'Which assets should I remediate first?'],
      ['What will break in the next 90 days?', 'What will break in the next 90 days?']
    ],
    asks: {
      buildings: ['Which building carries the most asset risk?', 'What documents are bound to each building?', 'Which assets are unaccounted for?'],
      vp: ['Is repair work holding?', 'Which vendor is capped and why?', 'What service credit can I claim?']
    }
  },
  {
    key: 'full', n: '04', name: 'Full platform', icon: 'ph-squares-four',
    icp: 'Every role · every market',
    desc: 'Your whole estate run from one place, where operations, compliance, energy, assets and vendors all add up to one P&L you control.',
    reports: ['buildings', 'compliance', 'vendors', 'energy', 'assets', 'ops'],
    value: null, placeholder: null, pinned: null, asks: null
  }
];
export const INSTANCE_KEYS = INSTANCES.map((i) => i.key);

export const REPORT_LABEL = { buildings: 'Buildings & Hoist Graph', graph: 'Compliance Graph', compliance: 'Compliance', vendors: 'Vendors', energy: 'Energy', assets: 'Assets', ops: 'Maintenance' };
// The navigator's report keys (renderVals navSections) → the instance's report keys.
const NAV_REPORT = { buildings_user: 'buildings', compliance: 'compliance', vendors: 'vendors', energy: 'energy', assets: 'assets', ops: 'ops' };
// The built-in spaces (spacesLive.js BUILTIN_SPACES) → the report each one belongs to.
const SPACE_REPORT = { compliance: 'compliance', energy: 'energy', vendors: 'vendors', ops: 'ops' };

const num = (v) => (typeof v === 'number' && isFinite(v) ? v : null);
const plural = (n, one, many) => n + ' ' + (n === 1 ? one : many);
const isBuilding = (b) => b && b.name && !/no building on certificate/i.test(b.name);

export function instanceOf(key) { return INSTANCES.find((i) => i.key === key) || null; }

// ── a module's data stays in the module ─────────────────────────────────
// Hussain, 2 Nov 2026: "Each module should separate the data specific to it. For example you
// cannot have compliance certificates shown in the OpsBrain. It is not part of the module". The
// instance's `reports` are its modules. A module label — a queue item's module, a session's
// engine — names one of them; a label that names none (Platform, Documents, Migration, the
// Orchestrator) belongs to every instance. The orchestrator applies the same rule to answers
// (svc-deepagents agents/spaces.py).
// Buildings is in every instance, so naming it here changes nothing for one; a user with an
// access role (accessRoles.js) may hold pages without it.
const MODULE_REPORT = { Compliance: 'compliance', Vendors: 'vendors', Energy: 'energy', Maintenance: 'ops', 'Work orders': 'ops', Assets: 'assets', Buildings: 'buildings' };
// The page a session was raised on (core.js ctxLabel) → its report. Buildings is every instance's.
const PAGE_REPORT = { Compliance: 'compliance', 'Compliance Graph': 'graph', Vendors: 'vendors', 'Hoist vendors': 'vendors', Energy: 'energy', Assets: 'assets', Maintenance: 'ops', 'Inspection reports': 'ops', Buildings: 'buildings' };

// The reports of the instance in view, or null when nothing is narrowed (admin view, superadmin,
// full platform, none picked yet) — scopedInstance's rule.
//
// A user with an access role (accessRoles.js) has no instance: their reports are the pages an
// admin ticked for them, in every view. Everything that narrows by an instance's reports -
// the navigator, the queue, the sessions, the crons, a module's own screens - narrows by
// those, so their pages behave as an instance of their own.
export function instanceReports(s) {
  const mine = roleReports(s && s.account);
  if (mine) return mine;
  const c = scopedInstance(s);
  return c ? c.reports : null;
}

// True when an instance with these reports shows data of this module. null reports show all.
export function instanceShowsModule(reports, label) {
  if (!reports) return true;
  const r = MODULE_REPORT[label];
  return !r || reports.indexOf(r) > -1;
}

// A session belongs to the module its answers came from (its `domain`) and the page it was
// raised on: a task raised on the Compliance page is compliance whatever engine ran it.
export function instanceShowsSession(reports, rec) {
  if (!reports || !rec) return true;
  if (!instanceShowsModule(reports, rec.domain)) return false;
  const p = PAGE_REPORT[rec.page];
  return !p || reports.indexOf(p) > -1;
}

// An admin or a user picks an instance. So does a superadmin while viewing as a company
// (superAdmin.js viewAsCompany, `viewOrgId`) — for that view they are the company's admin.
// A superadmin's own sign-in goes to the console, and their own company app underneath it
// is the full platform, as it always was.
export function usesInstances(account, viewOrgId) {
  if (!account) return false;
  // A user with an access role is never asked to pick one (Hussain, 12 Nov 2026): what they
  // see is the pages they were given.
  if (isRoleUser(account)) return false;
  if (account.role === 'user' || account.role === 'admin') return true;
  return account.role === 'superadmin' && !!viewOrgId;
}

// The instance whose Home is drawn: the one picked, in User view only. The admin view keeps the full
// platform's Home (Hussain, 15 Dec 2026: "keep the full platform home view in admin").
export function homeInstance(s) {
  if (!s || isRoleUser(s.account) || isConsultant(s.account)) return null;
  return scopedInstance(s);
}

// The scope bar's period, as the Home greeting names it (logic/scope.js PERIODS).
const PERIOD_LABEL = { today: 'Today', '7d': 'Last 7 days', mtd: 'Month to date', qtd: 'Quarter to date', ytd: 'Year to date', '12m': 'Last 12 months' };
export const periodLabelOf = (key) => PERIOD_LABEL[key] || PERIOD_LABEL.ytd;

// The line under "Hi <name>," on an instance Home (the prototype's greetLine): the period, the
// buildings and countries in view, and how many critical decisions wait. A count not read yet is
// left out, never guessed: `nB`, `nC` and `critical` are null until their reads answer.
export function instanceGreetLine(period, nB, nC, critical) {
  const where = nB === null || nB === undefined ? '' : ' across ' + plural(nB, 'building', 'buildings')
    + (nC ? ' in ' + plural(nC, 'country', 'countries') : '');
  const crit = critical === null || critical === undefined ? ''
    : critical ? ' ' + critical + ' critical ' + (critical === 1 ? 'decision needs' : 'decisions need') + ' you first.'
      : ' No critical decision is waiting.';
  return period + where + '.' + crit;
}

// The line under "Ask. Run. Anything." on an instance Home, in the prototype's shape: what is in
// view first (the building, else the portfolio, else the company; for the Assets OS "Your N
// buildings"), then what the instance is about, counted from the live registers. A figure whose
// register has not answered is left out. `x`:
//   rows        the building register in view (buildingsLive.js shape: name, use, floors)
//   nB          buildings in view when the register rows are not read yet
//   countries   market codes in view
//   portfolio, tenant   names, or ''
//   assets, vendors, obligations   counts, or null
export function instanceTitleLine(key, x) {
  const rows = x.rows || [];
  const one = rows.length === 1 ? rows[0] : null;
  const nB = rows.length || x.nB || 0;
  const where = (x.countries || []).length ? x.countries.map((cc) => COUNTRY_SHORT[cc] || cc).join(' · ') : null;
  const count = (n, one1, many) => (n === null || n === undefined ? null : plural(n, one1, many));
  if (key === 'assets') {
    const title = one ? one.name : nB ? 'Your ' + plural(nB, 'building', 'buildings') : null;
    const named = !one && rows.length && rows.length <= 3
      ? rows.map((b) => b.name + (b.use && b.use !== '—' ? ' · ' + String(b.use).toLowerCase() : ''))
      : [where];
    return [title].concat(named, [x.assets === null || x.assets === undefined ? null : plural(x.assets, 'asset', 'assets') + ' on the register']).filter(Boolean);
  }
  const title = one ? one.name : (x.portfolio || x.tenant || null);
  const buildings = one ? null : count(nB || null, 'building', 'buildings');
  const mid = key === 'ops'
    ? [one && one.floors ? plural(one.floors, 'floor', 'floors') : buildings, count(x.assets, 'asset', 'assets'), count(x.vendors, 'vendor', 'vendors')]
    : [buildings, count(x.obligations, 'obligation', 'obligations'), count(x.vendors, 'vendor', 'vendors')];
  return [title, where].concat(mid).filter(Boolean);
}

// The instance shaping the screen right now: a chosen, scoped instance in User view.
// null for the admin view, the superadmin, the full platform and before one is picked.
export function scopedInstance(s) {
  if (!s || s.role === 'admin' || !usesInstances(s.account, s.viewOrgId)) return null;
  const c = instanceOf(s.instance);
  return c && c.key !== 'full' ? c : null;
}

// The instance's own slice of the value ledger (GET /api/value/summary). The headline is
// the detected sum over the modules the instance answers for, the same figure the full
// platform's card headlines. A module the server could not price stays "—"; when none of
// them is priced the headline is "—" too, never a £0 nobody derived.
export function instanceValue(value, modules) {
  if (!value || !value.ledger) return { answered: false };
  const want = modules || [];
  const rows = (value.ledger.modules || []).filter((m) => want.indexOf(m.key) > -1);
  const counted = rows.filter((m) => m.counted && num(m.detected) !== null);
  return {
    answered: true,
    year: value.year,
    total: counted.length ? money(counted.reduce((q, m) => q + m.detected, 0)) : '—',
    rows: want.map((k) => rows.find((m) => m.key === k)).filter(Boolean).map((m) => ({
      key: m.key, head: m.name, counted: !!m.counted,
      detected: m.counted ? money(m.detected) : '—',
      saved: m.counted ? money(m.saved) : '—',
      note: m.note || '',
      items: (m.items || []).map((i) => ({
        what: i.what, action: i.action, detected: money(i.detected),
        saved: i.saved === null || i.saved === undefined ? '—' : money(i.saved),
        basis: i.basis || '', est: /estimated/i.test(i.basis || '')
      }))
    }))
  };
}

// The Compliance Engine's four cards, from the live compliance register (ccLive). Nothing is
// counted from the sample register that stands in before the read answers.
//   Buildings compliant  no pack type missing and no building certificate lapsed
//   Lapsed               building and vendor certificates past expiry
//   Failed checks        certificates whose authenticity check flagged them
//   Vendors not eligible blocked vendors; the sub-line counts the next to expire
export function complianceEngineCards(reg, opts) {
  const o = opts || {};
  if (!reg) {
    const s = o.loading ? 'Reading the compliance register…' : 'The compliance register has not answered yet';
    return ['Buildings compliant', 'Lapsed', 'Failed checks', 'Vendors not eligible'].map((l) => ({ l: l, v: '—', s: s, tone: null }));
  }
  const certs = reg.certs || [];
  const buildings = (reg.buildings || []).filter(isBuilding);
  const vendors = reg.vendors || [];
  const lapsedAt = {};
  certs.forEach((c) => { if (c.kind === 'building' && num(c.days) !== null && c.days < 0) lapsedAt[c.holder] = true; });
  const ok = buildings.filter((b) => !(b.gaps || []).length && !lapsedAt[b.name]).length;
  const obligations = buildings.reduce((q, b) => q + (num(b.req) || 0), 0);
  const lapsed = certs.filter((c) => num(c.days) !== null && c.days < 0);
  // Authenticity OR registration, as the card says (3 Nov 2026): a document in doubt, or a register check that failed
  // (not on the register, details differ, the lookup failed). The chat counts the same (agents/cert_checks.py).
  const failed = certs.filter((c) => /suspect/.test(String(c.auth || '')) || (c.verChip && c.verChip.sev === 'risk'));
  const blocked = vendors.filter((v) => v.block === 'Blocked');
  const soon = vendors.filter((v) => v.block !== 'Blocked' && v.worst === '<30d').length;
  return [
    { l: 'Buildings compliant', v: buildings.length ? ok + ' of ' + buildings.length : '0',
      s: plural(obligations, 'obligation', 'obligations') + ' mapped to buildings',
      tone: ok < buildings.length ? 'warn' : 'ok' },
    { l: 'Lapsed', v: String(lapsed.length),
      s: lapsed.length ? lapsed.filter((c) => c.kind === 'building').length + ' building · ' + lapsed.filter((c) => c.kind === 'vendor').length + ' vendor' : 'nothing past expiry',
      tone: lapsed.length ? 'risk' : 'ok' },
    { l: 'Failed checks', v: String(failed.length), s: 'authenticity or registration',
      tone: failed.length ? 'risk' : 'ok' },
    { l: 'Vendors not eligible', v: blocked.length + ' of ' + vendors.length,
      s: soon + ' more expire inside 30 days',
      tone: blocked.length ? 'warn' : 'ok' }
  ];
}

// ── controller methods ──────────────────────────────────────────────────
export const instancesMethods = {
  // Picking keeps the role: an admin goes on to the admin view as it was, a user (or an admin
  // who opened the picker from User view) to the instance's home.
  instPick(key) {
    if (!instanceOf(key)) return;
    if (typeof window !== 'undefined' && window.scrollTo) window.scrollTo(0, 0);
    // The backend answers from this space's modules only, and can only do that if it is
    // told which space you are in (api/client.js, agents/spaces.py).
    setActiveSpace(key);
    // A conversation belongs to the instance it was held in: another instance starts a fresh
    // one, or its transcript stays in the dock and a follow-up goes out under the new space
    // on top of the old thread (pre-push review, 3 Nov 2026).
    if (this.state.instance && this.state.instance !== key && this.ccChatReset) this.ccChatReset();
    this.setState({ instance: key, view: 'home', navOpen: true, detail: null, queueOpen: false, orchOpen: false, acctOpen: false, query: '' });
  },

  instSwitch() {
    if (typeof window !== 'undefined' && window.scrollTo) window.scrollTo(0, 0);
    this.setState({ view: 'instances', detail: null, queueOpen: false, orchOpen: false, acctOpen: false });
  },

  // The four cards across an instance home. A card whose read has not answered says so.
  instHomeCards(c, s) {
    const go = (patch) => () => {
      if (typeof window !== 'undefined' && window.scrollTo) window.scrollTo(0, 0);
      this.setState(Object.assign({ navOpen: true, detail: null }, patch));
    };
    let cards = [];
    if (c.key === 'ops') {
      const mx = this.mxModel();
      const card = (k) => (mx.cards || []).find((x) => x.k === k) || {};
      const owed = card('decisions_owed'), rec = card('recommendations_unconverted');
      const waiting = s.mxLiveLoading ? 'Reading the maintenance records…' : 'The maintenance records have not answered yet';
      const vm = this.vpModel();
      const scored = (vm.vendors || []).filter((v) => num(v.score) !== null);
      const below = scored.filter((v) => v.score < 80);
      cards = [
        { l: 'Decisions owed', v: owed.v === null || owed.v === undefined ? '—' : String(owed.v),
          s: mx.live ? (owed.s || 'across your buildings') : waiting, tone: 'risk', click: () => this.openModule('ops') },
        { l: 'Recommendations open', v: rec.answerable === false || rec.v === null || rec.v === undefined ? '—' : String(rec.v),
          s: !mx.live ? waiting : rec.answerable === false ? (rec.reason || 'The inspection reports cannot answer this yet') : (rec.s || 'from inspection reports'),
          tone: 'warn', click: () => this.openInsp('Which recommendations were never converted to orders?') },
        { l: 'Vendors below 80', v: vm.live ? below.length + ' of ' + scored.length : '—',
          s: !vm.live ? (s.vpLoading ? 'Reading the vendor scorecards…' : 'The vendor scorecards have not answered yet')
            : below.length ? below.map((v) => v.name + ' ' + Math.round(v.score)).join(' · ') : 'every scored vendor at 80 or above',
          tone: below.length ? 'warn' : 'ok',
          click: go({ view: 'vp', vpVendor: (below[0] || scored[0] || {}).id || s.vpVendor }) }
      ];
    } else if (c.key === 'assets') {
      // Counted over the live asset register. Before it answers, "0 threats" would claim
      // there are none, so each card says it is still reading instead.
      const read = Array.isArray(s.asLive);
      cards = (this.asVals(s).asCards || []).slice(0, 3).map((x) => ({
        l: x.l, v: read ? x.v : '—',
        s: read ? x.s : (s.asLiveLoading ? 'Reading the asset register…' : 'The asset register has not answered yet'),
        color: x.color, click: () => this.openModule('assets')
      }));
    } else if (c.key === 'comp') {
      // A card opens the page on its list, as the page's own tile does (tile and list together).
      const clicks = [go({ view: 'cc', ccTile: null, ccQueue: null }), go({ view: 'cc', ccTile: 'lapsed', ccQueue: 'lapsed', ccQueueOpenId: null }), go({ view: 'cc', ccTile: 'auth', ccQueue: 'auth', ccQueueOpenId: null }), go({ view: 'vp' })];
      cards = complianceEngineCards(s.ccLive, { loading: s.ccLoading }).map((x, i) => Object.assign(x, { click: clicks[i] }));
    }
    if (c.value) {
      const pv = instanceValue(s.homeRaw && s.homeRaw.value, c.value);
      cards = [{
        l: 'Platform value · ' + (pv.answered ? pv.year : new Date().getFullYear()),
        v: pv.answered ? pv.total : '—',
        s: pv.answered
          ? 'detected · ' + pv.rows.map((r) => r.head + ' ' + r.detected).join(' · ')
          : (s.homeLoading ? 'Reading the value ledger…' : 'The value ledger has not answered yet'),
        tone: 'ok',
        click: () => this.orchWith('Platform value ledger · ' + (pv.answered ? pv.year : new Date().getFullYear()), c.name, 'value', {})
      }].concat(cards.slice(0, 3));
    }
    // A dash is no verdict, so it carries no status colour: a green "—" reads as all clear.
    return cards.map((x) => Object.assign({}, x, {
      color: x.v === '—' ? 'var(--color-neutral-500)' : (x.color || (x.tone ? t(x.tone).color : 'var(--color-text)'))
    }));
  },

  // An instance Home, laid out as the prototype's (15 Dec 2026): "Hi <name>," with the period, the
  // buildings in view and the critical decisions; the four cards; the kicker, the title line, the ask
  // bar's question and the pinned runs. Every figure is a live read; one not read yet is left out.
  instHomeVals(c, s, vals, hm) {
    const acc = s.account || {};
    const first = String(acc.full_name || acc.name || '').trim().split(/\s+/)[0] || '';
    const rows = (typeof this.bldIsLive === 'function' && this.bldIsLive() ? this.bldData() : []).filter((b) => b && b.buildingId);
    const nB = rows.length || (vals.heroLive ? hm.hero.buildings : null);
    const nC = vals.heroLive ? hm.hero.countries.length : null;
    const reg = s.ccLive || null;
    const vm = c.key === 'ops' ? this.vpModel() : null;
    const port = s.scPortfolio && s.scPortfolio !== 'all' && typeof this.pfFind === 'function' ? this.pfFind(s.scPortfolio) : null;
    const out = {
      isInstHome: true,
      homePh: c.placeholder,
      pinned: c.pinned.map((p) => ({ label: p[0], run: () => this.askNew(p[1]) })),
      instKicker: 'Instance ' + c.n + ' · ' + c.name + ' · ' + c.icp,
      instHello: first ? 'Hi ' + first : 'Hi',
      instPeriod: periodLabelOf(s.scPeriod),
      instGreet: instanceGreetLine(periodLabelOf(s.scPeriod), nB, nC, typeof vals.queueCount === 'number' ? vals.queueCount : null),
      instTitleLine: nB === null ? [] : instanceTitleLine(c.key, {
        rows: rows, nB: nB, countries: vals.heroLive ? hm.hero.countries : [],
        portfolio: port ? port.name : '', tenant: vals.tenant || '',
        assets: Array.isArray(s.asLive) ? s.asLive.length : null,
        vendors: c.key === 'ops' ? (vm.live ? vm.vendors.length : null) : (reg ? (reg.vendors || []).length : null),
        obligations: reg ? (reg.buildings || []).filter(isBuilding).reduce((q, b) => q + (num(b.req) || 0), 0) : null
      }),
      instHomeCards: this.instHomeCards(c, s)
    };
    if (c.value) {
      const pv = instanceValue(s.homeRaw && s.homeRaw.value, c.value);
      // Before the ledger answers the panel says so: the full platform's sample figures
      // (renderVals pvTotal "£970k", VALUE_LEDGER) never stand in on an instance (review, 12 Oct).
      if (!pv.answered) {
        out.pvTotal = '—';
        out.pvLedger = [];
        out.pvNote = s.homeLoading ? 'Reading the value ledger…' : 'The value ledger has not answered yet.';
      }
      if (pv.answered) {
        out.pvTotal = pv.total;
        out.pvLedger = pv.rows.map((r) => ({
          mod: r.head, saved: r.saved, detected: r.detected,
          items: (r.items.length ? r.items : [{
            what: r.counted ? 'Nothing priced this year' : 'No figure claimed',
            action: r.counted ? 'The engines recorded no priced row' : 'Not counted',
            detected: r.detected, saved: '', basis: r.note, est: false
          }]).map((i) => ({ what: i.what, action: i.action, detected: i.detected, saved: i.saved, basis: i.basis, est: i.est ? 'est.' : '', estShow: i.est ? 'inline' : 'none' }))
        }));
      }
    }
    return out;
  },

  // The instance layer over the user view. Returned keys override the full-platform values;
  // in the admin view, for a superadmin and in the full platform it changes only what the
  // picker and the chip need.
  instVals(s, vals) {
    const a = s.account || null;
    const on = usesInstances(a, s.viewOrgId);
    const chosen = instanceOf(s.instance);
    const userView = s.role !== 'admin';
    const c = scopedInstance(s);
    const hm = this.homeModel();
    const nB = hm.hero.buildings;
    const out = {
      isPicker: !!s.signedIn && s.view === 'instances',
      pickerSignedIn: 'Signed in' + (vals.tenant ? ' · ' + vals.tenant : ''),
      pickerSignOut: () => this.authSignOut(),
      // A superadmin viewing as a company reaches the picker straight from the console
      // (superAdmin.js viewAsCompany). The picker hides the top bar that holds "Exit", so it
      // carries its own way back - the same as the account menu's "Super Admin console".
      pickerExit: a && a.role === 'superadmin' && s.viewOrgId ? () => {
        this.exitViewAsCompany();
        this.setState({ saOn: true }, () => { if (typeof this.saLiveLoad === 'function') this.saLiveLoad(); });
      } : null,
      // Opened from the chip with an instance already picked: a way back without picking again.
      pickerBack: on && chosen ? () => this.setState({ view: 'home' }) : null,
      instCards: INSTANCES.map((x) => ({
        key: x.key, n: x.n, name: x.name, icon: x.icon, icp: x.icp,
        // The full platform's scope is the company's own estate, counted; the other three
        // describe who they are for and nothing else.
        scope: x.key === 'full' ? 'All modules' + (nB !== null ? ' · ' + plural(nB, 'building', 'buildings') : '') : '',
        desc: x.desc,
        reports: x.reports.map((r) => REPORT_LABEL[r]).join(' · '),
        current: s.instance === x.key,
        pick: () => this.instPick(x.key)
      })),
      // The chip in the top bar (and its line in the account menu) names the instance and
      // switches it, in the user view and the admin view alike (Hussain, 12 Oct 2026). Before an
      // instance is picked there is nothing to name.
      instShow: on && !!chosen,
      instName: chosen ? chosen.name : '',
      instLine: chosen ? chosen.name + ' · ' + chosen.icp : '',
      instSwitch: () => this.instSwitch(),
      // True when the chip only names something and switches nothing (a user's access role).
      instStatic: false,
      isInstHome: false,
      navReportAdd: !c,
      homePh: 'Which buildings put me at risk this month?'
    };
    // A user with an access role: the chip names the role and switches nothing, and the
    // navigator lists the pages they were given. Home stays the full platform's, drawn from
    // the same pages (renderVals), not one of the three instance homes.
    // A consultant (23 Nov 2026): the chip names the role, the navigator lists Buildings only
    // and the spaces of other pages are left out, as for a role user. Everything else - Home,
    // sessions, reports, the queue - is the full platform's, because their data is every page's.
    if (isConsultant(a)) {
      const screens = screensOf(a);
      out.instShow = true;
      out.instName = roleLabel(a) || '';
      out.instLine = out.instName;
      out.instStatic = true;
      out.instSwitch = () => {};
      out.navSections = (vals.navSections || []).filter((n) => screens.indexOf(NAV_REPORT[n.key]) > -1);
      out.navSpaces = (vals.navSpaces || []).filter((sp) => !SPACE_REPORT[sp.key] || screens.indexOf(SPACE_REPORT[sp.key]) > -1);
      // Home is the question box only: no Hoist Score, P&L, Hoist Crons or Platform value row
      // (Hussain, 25 Nov 2026). Consultants only - nobody else is given this flag.
      out.homeQueryOnly = true;
      return out;
    }
    const mine = roleReports(a);
    if (mine) {
      out.instShow = true;
      out.instName = roleLabel(a) || '';
      out.instLine = out.instName;
      out.instStatic = true;
      out.instSwitch = () => {};
      out.navSections = (vals.navSections || []).filter((n) => mine.indexOf(NAV_REPORT[n.key]) > -1);
      // The spaces of the pages they hold, and Support and saved spaces, which are everyone's.
      out.navSpaces = (vals.navSpaces || []).filter((sp) => !SPACE_REPORT[sp.key] || mine.indexOf(SPACE_REPORT[sp.key]) > -1);
      if (mine.indexOf('graph') > -1) {
        const at = out.navSections.findIndex((n) => n.key === 'buildings_user');
        out.navSections.splice(at + 1, 0, this.hgNavItem(s));
      }
      // Home's tiles, bars, line and pinned questions, less what an unticked page feeds.
      return Object.assign(out, roleHome(a, vals, hm.hero));
    }
    // The Compliance Engine's admin view keeps everything it had and adds its Compliance Graph
    // (Hussain, 12 Oct 2026). The admin view lists no other user-view report.
    if (on && !userView && chosen && chosen.reports.indexOf('graph') > -1) out.navSections = [this.hgNavItem(s)];
    // Home is the picked instance's, in either view (homeInstance).
    const hc = homeInstance(s);
    if (hc) Object.assign(out, this.instHomeVals(hc, s, vals, hm));
    if (!c) return out;

    const reports = c.reports;
    out.navSections = (vals.navSections || []).filter((n) => reports.indexOf(NAV_REPORT[n.key]) > -1);
    // The Compliance Graph is this instance's own report, not one of the full platform's, so it
    // is placed here, after Buildings.
    if (reports.indexOf('graph') > -1) {
      const at = out.navSections.findIndex((n) => n.key === 'buildings_user');
      out.navSections.splice(at + 1, 0, this.hgNavItem(s));
    }
    out.navSpaces = (vals.navSpaces || []).filter((sp) => !SPACE_REPORT[sp.key] || reports.indexOf(SPACE_REPORT[sp.key]) > -1);
    out.navReports = [];
    // The Buildings and Vendors ask bars, in the instance's words.
    if (s.view === 'buildings' && c.asks) {
      out.abPh = 'Ask anything about your ' + (nB !== null ? plural(nB, 'building', 'buildings') : 'buildings') + ' — schema, documents, open risk';
      out.abChips = c.asks.buildings.map((q) => ({ label: q, run: () => this.askNew(q) }));
    }
    if (s.view === 'vp' && c.asks) out.abChips = c.asks.vp.map((q) => ({ label: q, run: () => this.askNew(q) }));
    return out;
  }
};
