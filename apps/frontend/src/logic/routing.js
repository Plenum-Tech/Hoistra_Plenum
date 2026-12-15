// The address follows the view (26 Nov 2026).
//
// Which page is open lives in store state (core.js openModule, chat.js openChat, ...). Until
// now nothing told the browser about a move, so every page was "/" and the tab was always
// "Hoistra": Back left the app, nothing could be bookmarked or sent to a colleague, and a
// reload landed on Home. Trace Lab already keeps its place in the address (LabApp.jsx
// keepPlace, ?view= on /lab/); this is the same idea on "/".
//
// The place is a query on "/", not a path, for the reason the invitation and cron links are
// query links (auth.js authInviteFromUrl, cronsPage.js cpLinkFromUrl): a host with no path
// fallback still serves the app at "/". Home is "/" with no query. The instance picker is not
// a place - it is Home with a question in front of it - and neither is an overlay (the dock,
// the queue, a drawer): those stay where they are, in state.
//
// Three things talk to each other here:
//   placeFor(state)  - the address for a state      (pure)
//   stateFor(search) - the state an address names   (pure, null when it names none)
//   titleFor(state)  - the tab's name               (pure)
// and routingMethods, mixed into HoistraLogic: routeBoot() reads the address once, keeps it
// in step after every move (setState hands prev over), and answers popstate by restoring the
// page the address names.

import { canAdmin } from './auth.js';
import { viewOffLimits } from './accessRoles.js';
import { instanceReports, instanceShowsSession } from './instances.js';
import { ownSessions } from './sessions.js';

const PAGES = [
  ['home', ''],
  ['today', 'today'],
  ['ledger', 'value-ledger'],
  ['buildings', 'buildings'],
  ['bld', 'building'],
  ['cc', 'compliance'],
  ['vp', 'vendors'],
  ['vh', 'hoist-vendors'],
  ['hg', 'graph'],
  ['insp', 'inspections'],
  ['sessions', 'sessions'],
  ['users', 'users'],
  ['integ', 'integrations'],
  ['audit', 'audit'],
  ['crons', 'crons'],
  ['traces', 'traces'],
  ['skilllab', 'skill-lab'],
  ['memories', 'memories'],
  ['chat', 'chat'],
  ['space', 'space'],
  ['report', 'reports'],
  ['answer', 'answer']
];
const SLUG_OF_VIEW = Object.fromEntries(PAGES);
const VIEW_OF_SLUG = Object.fromEntries(PAGES.map(([v, s]) => [s, v]));

// A module page (screens/Module.jsx) is one view with a module key; each gets a page of its own.
const SLUG_OF_MODULE = { assets: 'assets', ops: 'maintenance', energy: 'energy', vendors: 'vendor-engine', compliance: 'compliance-engine' };
const MODULE_OF_SLUG = Object.fromEntries(Object.entries(SLUG_OF_MODULE).map(([m, s]) => [s, m]));

const TITLE_OF_VIEW = {
  today: 'Today', ledger: 'Value Ledger', buildings: 'Buildings', bld: 'Buildings', cc: 'Compliance', vp: 'Vendors', vh: 'Hoist vendors', hg: 'Compliance Graph',
  insp: 'Inspection reports', sessions: 'Sessions', users: 'Users & access', integ: 'Integrations',
  audit: 'Audit trail', crons: 'Hoist Crons', traces: 'Traces', skilllab: 'Skill lab', memories: 'Memories',
  chat: 'Orchestrator', space: 'Spaces', report: 'Tracks', answer: 'Query'
};
const TITLE_OF_MODULE = { assets: 'Assets', ops: 'Maintenance', energy: 'Energy', vendors: 'Vendor performance', compliance: 'Compliance' };

// The keys of state that make a place. A change to any of them is a move. The question on an
// answer page is not one: it stays out of the address, the history and the server's access log
// (27 Nov 2026 review) - the page is named, the words asked are not.
export const PLACE_KEYS = ['view', 'module', 'sessionId', 'spaceKey', 'reportKey', 'buildingKey'];

// The Admin-view pages: only an account that can administer stands on one, and in Admin view
// (integrations.js navAdmin). Those with a list of their own open through their opener, which
// reads it (cronsPage cpOpen, memoriesPage mpOpen, tracesPage tpOpen, skillLabPage slOpen).
const ADMIN_VIEWS = ['users', 'integ', 'audit', 'crons', 'traces', 'skilllab', 'memories'];
const ADMIN_OPENER = { crons: 'cpOpen', memories: 'mpOpen', traces: 'tpOpen', skilllab: 'slOpen' };

// The page a view or a module is, as the instances name them (instances.js PAGE_REPORT): a page
// the instance in view does not hold is not opened by a link, as its navigator does not list it.
const PAGE_OF_VIEW = { cc: 'Compliance', hg: 'Compliance Graph', vp: 'Vendors', vh: 'Hoist vendors', insp: 'Inspection reports', buildings: 'Buildings', bld: 'Buildings' };
const PAGE_OF_MODULE = { compliance: 'Compliance', energy: 'Energy', assets: 'Assets', ops: 'Maintenance', vendors: 'Vendors' };

// Whether this account, as things stand, may be taken to the place an address names.
export function placeAllowed(state, want) {
  const s = state || {};
  if (!want || !want.view) return false;
  if (ADMIN_VIEWS.indexOf(want.view) > -1) return canAdmin(s.account);
  if (viewOffLimits(s.account, want.view, want.module, want.spaceKey)) return false;
  const page = want.view === 'module' ? PAGE_OF_MODULE[want.module] : PAGE_OF_VIEW[want.view];
  return !page || instanceShowsSession(instanceReports(s), { page });
}

export function placeFor(state) {
  const s = state || {};
  const q = new URLSearchParams();
  if (s.view === 'module') {
    const slug = SLUG_OF_MODULE[s.module];
    if (!slug) return '';
    q.set('page', slug);
  } else {
    const slug = SLUG_OF_VIEW[s.view];
    if (!slug) return '';
    q.set('page', slug);
    if (s.view === 'chat' && s.sessionId) q.set('session', String(s.sessionId));
    if (s.view === 'space' && s.spaceKey) q.set('space', String(s.spaceKey));
    if (s.view === 'report' && s.reportKey) q.set('report', String(s.reportKey));
    // A building's own page (10 Dec 2026): named by its code, which is what the screen shows.
    if (s.view === 'bld') {
      if (!s.buildingKey) return '?page=buildings';
      q.set('id', String(s.buildingKey));
    }
  }
  const out = q.toString();
  return out ? '?' + out : '';
}

export function stateFor(search) {
  let q;
  try { q = new URLSearchParams(String(search || '')); } catch (e) { return null; }
  const slug = q.get('page');
  if (!slug) return null;
  if (MODULE_OF_SLUG[slug]) return { view: 'module', module: MODULE_OF_SLUG[slug] };
  const view = VIEW_OF_SLUG[slug];
  if (!view) return null;
  const out = { view };
  if (view === 'chat' && q.get('session')) out.sessionId = q.get('session');
  if (view === 'space' && q.get('space')) out.spaceKey = q.get('space');
  if (view === 'report' && q.get('report')) out.reportKey = q.get('report');
  if (view === 'bld') {
    if (!q.get('id')) return { view: 'buildings' };
    out.buildingKey = q.get('id');
  }
  return out;
}

export function titleFor(state) {
  const s = state || {};
  const label = s.view === 'module' ? TITLE_OF_MODULE[s.module] : TITLE_OF_VIEW[s.view];
  if (s.view === 'bld' && s.buildingKey) return s.buildingKey + ' · ' + label + ' · Hoistra';
  return label ? label + ' · Hoistra' : 'Hoistra';
}

function browser() {
  try { return typeof window !== 'undefined' && window && window.location && window.history ? window : null; } catch (e) { return null; }
}

export const routingMethods = {
  // The back path (Hoistra v2, Aasim 14 Dec 2026): the pages walked since Home, at most five,
  // shown under the top bar as Home › Compliance › Vendors. Going back to one cuts the path
  // there; Home (or the instance picker) clears it. Kept in state, never in the address.
  trailAfterChange(prev) {
    const st = this.state;
    if (!st.signedIn) return;
    if (!PLACE_KEYS.some((k) => prev[k] !== st[k])) return;
    if (st.view === 'home' || st.view === 'instances' || !st.view) {
      if ((st.trail || []).length) this.setState({ trail: [] });
      return;
    }
    const place = {};
    PLACE_KEYS.forEach((k) => { place[k] = st[k] === undefined ? null : st[k]; });
    const k = PLACE_KEYS.map((x) => String(place[x] === null ? '' : place[x])).join('|');
    const label = titleFor(st).replace(/ · Hoistra$/, '');
    const t = (st.trail || []).slice();
    const at = t.findIndex((x) => x.k === k);
    const next = at > -1 ? t.slice(0, at + 1) : t.concat([{ k, label, place }]).slice(-5);
    if (next.length !== t.length || next.some((x, i) => x !== t[i])) this.setState({ trail: next });
  },

  // Once, when the shell mounts (core.js componentDidMount, after authBoot has taken the
  // invitation and cron links off the address). A deep link opens its page now, or once the
  // person is through the gate - and stays in the bar until then, so a reload of the gate keeps
  // it; a bare "/" keeps the page the session restored and the bar is tidied to say so. Nothing
  // here is pushed: a reload or a link is not a move the person made. A link that fails to open
  // leaves the page as it was: startup goes on either way.
  routeBoot() {
    const w = browser();
    if (!w) return;
    this._routeOn = true;
    this._routeFirst = true;
    let held = false;
    try {
      const want = stateFor(w.location.search);
      if (want) {
        if (this.routeReady()) this.routeApply(want);
        else { this._routeWanted = want; held = true; }
      }
    } catch (e) { /* the page the session restored stays */ }
    try {
      this._routePop = () => this.routeRestore();
      w.addEventListener('popstate', this._routePop);
      if (held) this.routeTitle();
      else this.routeKeep(true);
    } catch (e) { /* the address is a convenience; the page itself is unaffected */ }
    finally { this._routeFirst = false; }
  },

  // When the shell unmounts (core.js componentWillUnmount).
  routeStop() {
    const w = browser();
    if (w && this._routePop) { try { w.removeEventListener('popstate', this._routePop); } catch (e) { /* gone already */ } }
    this._routePop = null;
    this._routeOn = false;
  },

  // Signed in and past the instance picker: the only state in which an address is followed.
  routeReady() {
    return !!this.state.signedIn && this.state.view !== 'instances';
  },

  // After every setState (HoistraLogic.setState hands over the state before it).
  routeAfterChange(prev) {
    if (!this._routeOn) return;
    const st = this.state;
    if (this._routeWanted) {
      // A link opened on the gate or the picker waits there, and the bar keeps it.
      if (!this.routeReady()) return;
      const want = this._routeWanted;
      this._routeWanted = null;
      try { this.routeApply(want); } catch (e) { /* they stay where sign-in put them */ }
      this.routeKeep(true);
      return;
    }
    // A conversation linked before its record reached this browser (the server's list arrives
    // after sign-in) opens when it arrives - unless something has been asked meanwhile.
    if (this._routePending && prev.sessions !== st.sessions) {
      const id = this._routePending;
      if (st.view !== 'chat' || st.sessionId || (st.ccChat || []).length) this._routePending = null;
      else if (ownSessions(st).some((x) => x.id === id)) {
        this._routePending = null;
        try { this.openSession(id); } catch (e) { /* the fresh conversation stays */ }
        return;
      }
    }
    if (PLACE_KEYS.some((k) => prev[k] !== st[k])) {
      // A conversation getting its id as its first question is asked is the same page, not a move.
      const named = st.view === 'chat' && prev.view === 'chat' && !prev.sessionId && !!st.sessionId;
      this.routeKeep(named);
    }
  },

  // The address and the tab for the state as it stands. A move the person made is a history
  // entry; the first address, a page the browser itself went back to, and a correction of the
  // bar only rewrite it.
  routeKeep(replace) {
    const w = browser();
    if (!w) return;
    try {
      const path = w.location.pathname || '/';
      const next = path + placeFor(this.state);
      const here = path + (w.location.search || '');
      if (next !== here && !this._routeSilent) {
        if (replace || this._routeFirst) w.history.replaceState(null, '', next);
        else w.history.pushState(null, '', next);
      }
    } catch (e) { /* the address is a convenience; the page itself is unaffected */ }
    this.routeTitle();
  },

  routeTitle() {
    try { if (typeof document !== 'undefined' && document) document.title = titleFor(this.state); } catch (e) { /* no tab to name */ }
  },

  // Back or Forward: the browser has already changed the address; show what it names, when it
  // may be shown. On the gate and the picker nothing behind them moves. Either way the bar ends
  // on the page actually shown - a Back that was refused (an answer still running, a page this
  // account may not open) does not leave it naming another.
  routeRestore() {
    const w = browser();
    if (!w) return;
    if (this.routeReady()) {
      this._routeSilent = true;
      try { this.routeApply(stateFor(w.location.search) || { view: 'home' }); } catch (e) { /* stays */ }
      finally { this._routeSilent = false; }
    }
    this.routeKeep(true);
  },

  // Open the place an address names, the way the page's own opener would - if it is this
  // account's to open (placeAllowed). False when nothing was opened.
  routeApply(want) {
    if (!placeAllowed(this.state, want)) return false;
    if (want.view === 'module') { this.openModule(want.module); return true; }
    if (ADMIN_VIEWS.indexOf(want.view) > -1) {
      const opener = ADMIN_OPENER[want.view];
      if (opener && typeof this[opener] === 'function') this[opener]();
      else this.setState({ view: want.view, role: 'admin', navOpen: true, detail: null, paletteOpen: false, queueOpen: false });
      return true;
    }
    if (want.view === 'chat') return this.routeOpenChat(want.sessionId);
    if (want.view === 'space' && want.spaceKey && typeof this.openSpace === 'function') { this.openSpace(want.spaceKey); return true; }
    if (want.view === 'report' && want.reportKey && typeof this.rpOpen === 'function') { this.rpOpen(want.reportKey); return true; }
    const patch = Object.assign({ paletteOpen: false, queueOpen: false, detail: null }, want);
    if (want.view === 'answer') {
      // The question is not in the address: an answer page reopens the last one asked, if any.
      const q = this.state.askedQuery;
      if (!q) return false;
      if (typeof this.resolve === 'function') patch.answerKey = this.resolve(q);
    }
    this.setState(patch);
    return true;
  },

  // The conversation page for a link. Only a conversation of this account's, in this company and
  // instance (sessions.js ownSessions - the navigator's own rule) opens by id: this browser's
  // store is shared by every account that has signed in here. Any other id opens the page
  // fresh - never the last transcript under an id it does not belong to - and is opened when
  // its record arrives, if it is this account's. A turn still running is never swapped out.
  routeOpenChat(id) {
    const st = this.state;
    if (id && ownSessions(st).some((x) => x.id === id)) { this.openSession(id); return true; }
    if (st.ccBusy) { if (st.view !== 'chat') this.openChat(); return false; }
    this._routePending = id || null;
    if (st.sessionId || (st.ccChat || []).length) this.ccChatReset();
    if (this.state.view !== 'chat') this.openChat();
    return true;
  }
};
