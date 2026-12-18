// api/client — one fetch wrapper for every gateway-mounted backend.
//
// The single-URL model serves the UI at `/` and every service under `/backend/<name>/`
// (see infra/single-url/nginx.conf), so the defaults are same-origin paths and the
// browser never needs CORS. `VITE_*` build args override them for other deployments;
// `npm run dev` proxies `/backend` to the running gateway (vite.config.js).
//
// Auth. Once the controller has installed its hooks (configureAuth, from logic/auth.js)
// every request carries `Authorization: Bearer <access token>` — on every base, so the day
// a service starts enforcing it nothing here changes. A 401 whose reason is `expired` is
// refreshed once and retried once; the terminal reasons (session revoked, password changed,
// a replayed refresh token …) are reported through onTerminal so the shell can sign out.
// The auth endpoints themselves pass `auth: false`: no header and no interception, so a
// failing /login or /refresh can never trigger a refresh of its own.
import { scrubInternal } from '../logic/publicText.js';
import { pagesForRequest, requestHeld } from '../logic/accessRoles.js';

const env = (typeof import.meta !== 'undefined' && import.meta.env) || {};
const trim = (s) => String(s || '').replace(/\/+$/, '');

export const BASES = {
  opsIntelligence: trim(env.VITE_OPS_INTELLIGENCE_BASE_URL || '/backend/ops-intelligence'),
  workOrder: trim(env.VITE_WO_BASE_URL || '/backend/work-order'),
  connector: trim(env.VITE_CONNECTOR_BASE_URL || '/backend/connector'),
  schemaMapper: trim(env.VITE_SCHEMA_MAPPER_BASE_URL || '/backend/schema-mapper'),
  deepAgents: trim(env.VITE_DEEP_AGENTS_BASE_URL || '/backend/deep-agents'),
  // svc-udr — schema introspection and read access to every plenum_cafm table.
  udr: trim(env.VITE_UDR_BASE_URL || '/backend/udr'),
  // doc-rag (served by svc-ai-schema-mapper under /doc-rag) — the ingested document index.
  docRag: trim(env.VITE_DOC_RAG_BASE_URL || '/backend/doc-rag')
};

// Optional tenant scope. Empty = the backend's default organisation.
export const ORG_ID = String(env.VITE_ORGANIZATION_ID || '').trim();

// The company a superadmin has chosen to view as, overriding ORG_ID for the rest of the
// tab's session — null means no override (the caller's own company). This only chooses
// what the client SENDS; every route that reads it enforces server-side
// (access.organization_for) that only a superadmin gets the company they asked for, so
// setting this from a non-superadmin session would just get every request 403'd, not
// grant access. Cleared back to null on sign-out.
let actingOrgId = null;
// Bumped every time the acting company changes. A request is stamped with the value in
// force when it was ISSUED; if that has moved by the time it comes back, the response
// describes the company the caller was looking at before the switch, and handing it to
// the register that asked would repaint the previous company's rows under the new
// company's name. That is exactly how the Buildings table came to show one company's 619
// buildings while the header said another's.
let orgEpoch = 0;
export function setActingOrg(id) { actingOrgId = id ? String(id) : null; orgEpoch += 1; }
// The scope bar's country (logic/scope.js), sent as X-Scope-Country so every service narrows
// its reads to the caller's buildings in that country (it can only narrow). It goes with every
// read, and with the two services whose reads and questions travel as POSTs (svc-udr's table
// reads, the orchestrator); a write to the other services is never narrowed by a view filter.
// A change is a change of scope like a company switch: reads in flight under the old one are
// disowned (orgEpoch), so they cannot repaint the page with the previous country's rows.
let scopeCountry = null;
export function setScopeCountry(code) {
  const next = code && code !== 'all' ? String(code) : null;
  if (next === scopeCountry) return false;
  scopeCountry = next;
  orgEpoch += 1;
  return true;
}
export function getScopeCountry() { return scopeCountry; }
// The scope bar's portfolio (a portfolio id), sent as X-Scope-Portfolio on the same reads as the
// country, under the same rules: it can only narrow, it never rides a write, and it is not sent
// while a superadmin acts for a company.
let scopePortfolio = null;
export function setScopePortfolio(id) {
  const next = id && id !== 'all' ? String(id) : null;
  if (next === scopePortfolio) return false;
  scopePortfolio = next;
  orgEpoch += 1;
  return true;
}
export function getScopePortfolio() { return scopePortfolio; }
export function scopePortfolioSent() { return scopePortfolio; }
// The scope bar's building (a building id), sent as X-Scope-Building on the same reads.
let scopeBuilding = null;
export function setScopeBuilding(id) {
  const next = id && id !== 'all' ? String(id) : null;
  if (next === scopeBuilding) return false;
  scopeBuilding = next;
  orgEpoch += 1;
  return true;
}
export function getScopeBuilding() { return scopeBuilding; }
// The country the reads are actually narrowed to: none while a superadmin acts for a company, when
// the header is not sent. What the chat is told must be what was sent (15 Dec 2026 review).
export function scopeCountrySent() { return scopeCountry; }
// Reads only: GET, svc-udr's SELECT, and a question to the orchestrator (which forwards the country
// on its own reads only, http_client.scope_country_reads). Every other POST files or changes
// something, and the country on the bar never narrows where a record is filed.
// A superadmin viewing a company sends them too (15 Dec 2026): every service works the scope out
// for the company in view (the identity service honours X-Acting-Organization-Id for a superadmin).
const scopeHeaderFor = (base, method, path) => {
  if (method === 'GET' || method === 'HEAD' || base === BASES.deepAgents) return true;
  return base === BASES.udr && String(path || '').split('?')[0].endsWith('/api/tables/query/select');
};
// True for the error thrown when a response outlived the company it was issued under.
// Loaders check it to stay quiet: the switch has already started a correctly-scoped read,
// so there is nothing to report and nothing to retry.
export function isStaleScope(e) { return !!(e && e.staleScope); }
// A refusal for a page the person does not hold (logic/accessRoles.js), sent or not. It is not
// an error to show: the part it would have filled is simply left out.
export function isPageRefusal(e) {
  return !!(e && (e.pageNotAllowed || (e.status === 403 && e.reason === 'page_not_allowed')));
}
export function getActingOrg() { return actingOrgId; }

// The role space the user is working in (logic/instances.js: ops, comp, assets, full). A space
// answers only from its own modules, and the backend cannot know which one you are looking at
// unless it is told - the instance was declared in the browser and never left it, which is why
// compliance certificates could come back inside Ops Brain. Null means no space was declared,
// which the backend reads as no restriction.
let activeSpace = null;
export function setActiveSpace(key) { activeSpace = key ? String(key) : null; }
export function getActiveSpace() { return activeSpace; }
export function currentOrgId() { return actingOrgId || ORG_ID || ''; }

// getAccount and onPageRefused are the access-role hooks (logic/accessRoles.js): the account
// says which pages the person holds, so a request for a page they do not hold is answered
// here without being sent; and a refusal from the server tells the shell its copy of the
// pages is out of date.
let hooks = { getToken: () => null, refresh: null, onTerminal: null, getAccount: null, onPageRefused: null };
export function configureAuth(h) { hooks = Object.assign({}, hooks, h || {}); }

// The access token itself, for the one caller that cannot go through apiFetch: a browser
// WebSocket constructor takes a URL and a list of subprotocols and nothing else, so the
// streaming route reads the token out of the handshake instead of a header. Everything that
// can send a header should — apiFetch attaches it, refreshes it and retries, and none of
// that is available here.
export function accessToken() { return hooks.getToken(); }

// 401 reasons after which the credential is finished. Only `expired` is worth a retry.
export const TERMINAL_401 = new Set(['invalid', 'wrong_type', 'session_revoked', 'password_changed', 'replayed', 'no_account', 'disabled']);

// svc-work-order-management's envelope. That service wraps every HTTPException as
// {success:false, errors:[{code, message, field}]} (its app.py http_exception_handler):
// the {detail:{error, reason}} its principal.py builds never reaches the wire, so a 401
// from it carried no reason here at all. On a reload the Assets and Maintenance reads go
// out before authBoot()'s refresh has a token back, and with no reason to match the
// missing_token retry below, both pages read "Unreachable — 401" until the loader's own
// 30-second retry or a reload that happened to win the race (Azure, 30 Sep 2026). One
// client for both services means reading both shapes.
function envelopeError(data) {
  const errs = data && Array.isArray(data.errors) ? data.errors : null;
  const first = errs && errs[0];
  return first && typeof first === 'object' ? first : null;
}

// The message a FastAPI failure body carries, as it may be shown: the services word their
// errors for the people who run them ("plenum_cafm.sites does not exist", "svc-udr did not
// answer"), and every page prints this into its own error line, so the platform's internal
// names are taken out here, once (logic/publicText.js).
export function errorMessage(data, res) {
  return scrubInternal(rawErrorMessage(data, res));
}

// The auth router nests {ok, error, reason} under `detail`; a 422 puts an array of field
// errors there; older routers use a string; the work-order service puts it in errors[0].message.
function rawErrorMessage(data, res) {
  const d = data && data.detail;
  if (d && typeof d === 'object' && !Array.isArray(d)) {
    if (typeof d.error === 'string') return d.error;
    if (typeof d.message === 'string') return d.message;
    return JSON.stringify(d);
  }
  if (Array.isArray(d)) {
    const parts = d.map((x) => (x && typeof x.msg === 'string' ? x.msg : '')).filter(Boolean);
    if (parts.length) return parts.join('; ');
  }
  const msg = data && (data.error || data.detail || data.message);
  if (typeof msg === 'string' && msg) return msg;
  const env = envelopeError(data);
  if (env && typeof env.message === 'string' && env.message) return env.message;
  return res.status + ' ' + res.statusText;
}

// What every service says for data owned by a page the caller does not hold.
const PAGE_NOT_ALLOWED = 'That is not part of the pages you have access to.';
const pageBases = () => ({ ops: BASES.opsIntelligence, wo: BASES.workOrder, con: BASES.connector });

// The same refusal the server would send, made here, for a request that is never sent.
function pageRefusal(pages) {
  const e = new ApiError(PAGE_NOT_ALLOWED, 403, {
    detail: { ok: false, reason: 'page_not_allowed', page: (pages && pages[0]) || null, error: PAGE_NOT_ALLOWED }
  });
  e.pageNotAllowed = true;
  e.notSent = true;
  return e;
}

export class ApiError extends Error {
  // `message` is what may be shown; `rawMessage` is the service's own wording, for the activity
  // log and anyone diagnosing it - not for the screen.
  constructor(message, status, body, rawMessage) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
    this.body = body;
    this.rawMessage = rawMessage || message;
    const d = body && body.detail;
    const env = envelopeError(body);
    this.reason = d && typeof d === 'object' && !Array.isArray(d) && typeof d.reason === 'string' ? d.reason
      : env && typeof env.code === 'string' ? env.code : '';
  }
}

// apiFetch(base, path, { method, query, body, form, timeoutMs, signal, auth }) → parsed JSON.
// Throws ApiError on non-2xx (message taken from the FastAPI body when present),
// a plain Error on network failure / timeout. Callers decide how to fall back.
//
// `form` sends a FormData as multipart — the browser sets the boundary, so no
// Content-Type is provided. `signal` lets a caller cancel in flight (the chat's stop
// button); it is separate from the timeout, and cancelling that way is reported as a
// cancellation rather than a timeout. `auth: false` sends no bearer and skips the 401
// interceptor.
export async function apiFetch(base, path, opts) {
  const o = opts || {};
  const useAuth = o.auth !== false;
  // A person an admin has held to some pages (logic/accessRoles.js): a request that is
  // certainly another page's own is not sent. The server would refuse it; this keeps a
  // loader that reads for several pages from asking at all. Everyone else is not looked at.
  if (useAuth && typeof hooks.getAccount === 'function'
    && !requestHeld(hooks.getAccount(), base, path, pageBases())) {
    throw pageRefusal(pagesForRequest(base, path, pageBases()));
  }
  const issuedUnder = orgEpoch;
  // No token yet, and one on its way (authBoot's refresh at first paint): wait for it rather
  // than go out bare. Every mount read used to be sent before that refresh landed, come back
  // 401 missing_token, and ask for a second refresh of its own — each reload sent every read
  // twice and rotated the refresh token twice (1 Oct 2026). A refresh that fails leaves the
  // read to meet its 401 exactly as before.
  if (useAuth && !hooks.getToken() && typeof hooks.pending === 'function') {
    const inFlight = hooks.pending();
    if (inFlight) await Promise.resolve(inFlight).then(() => {}, () => {});
  }
  // Stamped so a read still waiting in the send queue when the company changes is never sent.
  const out = await attempt(base, path, useAuth ? Object.assign({}, o, { _issuedUnder: issuedUnder }) : o,
    useAuth ? hooks.getToken() : null, useAuth);
  // Checked AFTER the await, on the way back — the company can change while this is in
  // flight, and this is the one place every register's reads pass through.
  //
  // Never for `auth: false`. Those are the auth endpoints, which are not company-scoped,
  // and a /refresh response carries the ONLY copy of the rotated refresh token: discarding
  // it because a company switch landed mid-flight left the next refresh presenting the
  // token the server had just consumed — a replay, which revokes every session on the account.
  if (useAuth && issuedUnder !== orgEpoch) {
    const stale = new Error('the company changed while this request was in flight');
    stale.staleScope = true;
    throw stale;
  }
  return out;
}

// One attempt plus, at most, one refreshed retry. The retry comes back through here so a
// terminal 401 on it is reported the same way as on the first try.
//
// `missing_token` retries the same way `expired` does: componentDidMount fires every page's
// load in one breath, and the access token — never persisted, only rebuilt by authBoot()'s
// refresh — is not back from that refresh yet on the very first requests of a session. That
// used to mean every page loaded seed-only on first paint, live backend or not; a request
// that gets no token together is exactly a request that should ask for one and go again.
const RETRY_ONCE_401 = new Set(['expired', 'missing_token']);
async function attempt(base, path, o, token, useAuth) {
  try {
    return await request(base, path, o, token);
  } catch (e) {
    // The server refused a page this client thought was held: its copy of the person's pages
    // is out of date (an admin has just changed them). Marked, so no caller shows it as an
    // error, and reported, so the shell re-reads the account.
    if (e instanceof ApiError && e.status === 403 && e.reason === 'page_not_allowed') {
      e.pageNotAllowed = true;
      if (useAuth && typeof hooks.onPageRefused === 'function') hooks.onPageRefused(e);
      throw e;
    }
    if (!(e instanceof ApiError) || e.status !== 401 || !useAuth) throw e;
    if (RETRY_ONCE_401.has(e.reason) && hooks.refresh && !o._retried) {
      // A refresh in this tab may already have replaced the token this request went out
      // with — it only needs the newer one, not a refresh (and a rotation) of its own.
      const now = hooks.getToken ? hooks.getToken() : null;
      if (now && now !== token) return attempt(base, path, Object.assign({}, o, { _retried: true }), now, useAuth);
      let fresh;
      try { fresh = await hooks.refresh(); } catch (e2) { throw e; }
      return attempt(base, path, Object.assign({}, o, { _retried: true }), fresh, useAuth);
    }
    if (TERMINAL_401.has(e.reason) && hooks.onTerminal) hooks.onTerminal(e.reason, e.message);
    throw e;
  }
}

// ── the send queue ───────────────────────────────────────────────────────
// A browser sends at most six requests at a time to one host over HTTP/1.1 (the dev server and
// the gateway both speak it), and a page mount asks for forty-odd reads in one breath. Each
// read's 20 s timer used to start the moment it was asked for, so a read that waited behind slow
// ones for most of that time was cut off moments after it was sent: the server logged a 200 and
// the page showed "—" (2 Nov 2026 - Vendors in Ops Brain lost approvals, contracts and the
// summary that way while the gateway answered each in 4-8 s). Reads now wait their turn here,
// with no timer running, and the timer starts when a read is actually sent. Five at a time
// leaves the browser's sixth for writes, uploads and the orchestrator's long POSTs, which never
// queue.
export const MAX_READS = 5;
// Switched on by the browser entry (main.jsx): the queue models the browser's connection pool,
// which node (the tests) does not have. Off, every read goes straight out, as before.
let readQueueOn = false;
export function enableReadQueue(on) { readQueueOn = on !== false; }
let readsInFlight = 0;
const readQueue = [];
function takeReadSlot(signal) {
  if (signal && signal.aborted) return Promise.reject(cancelledError());
  if (readsInFlight < MAX_READS) { readsInFlight += 1; return Promise.resolve(); }
  return new Promise((resolve, reject) => {
    const entry = { resolve: resolve, signal: signal || null, onAbort: null };
    if (signal) {
      // Cancelled while waiting: it leaves the queue and is never sent.
      entry.onAbort = () => {
        const i = readQueue.indexOf(entry);
        if (i > -1) readQueue.splice(i, 1);
        reject(cancelledError());
      };
      signal.addEventListener('abort', entry.onAbort);
    }
    readQueue.push(entry);
  });
}
// The slot passes straight to the next read waiting, so the count only drops when none waits.
function releaseReadSlot() {
  const next = readQueue.shift();
  if (next) {
    if (next.signal && next.onAbort) next.signal.removeEventListener('abort', next.onAbort);
    next.resolve();
    return;
  }
  readsInFlight = Math.max(0, readsInFlight - 1);
}
function cancelledError() {
  const err = new Error('cancelled');
  err.cancelled = true;
  return err;
}

async function request(base, path, o, token) {
  const url = new URL(base + path, window.location.origin);
  if (o.query) {
    Object.entries(o.query).forEach(([k, v]) => {
      if (v !== undefined && v !== null && v !== '') url.searchParams.set(k, String(v));
    });
  }
  // A read takes a slot first (the send queue above); the timer below starts once it has one.
  const isRead = readQueueOn && String(o.method || 'GET').toUpperCase() === 'GET';
  if (isRead) await takeReadSlot(o.signal);
  if (isRead && o._issuedUnder !== undefined) {
    // The company changed (a view-as switch, a sign-out) while this read waited for its turn:
    // never sent, so the new company's reads do not queue behind it and no read goes out
    // under the previous company (pre-push review, 3 Nov 2026).
    if (o._issuedUnder !== orgEpoch) {
      releaseReadSlot();
      const stale = new Error('the company changed while this request was waiting to be sent');
      stale.staleScope = true;
      throw stale;
    }
    // A token refreshed while it waited is the one it goes out with.
    const now = hooks.getToken ? hooks.getToken() : null;
    if (now) token = now;
  }
  let slotHeld = isRead;
  const giveBack = () => { if (slotHeld) { slotHeld = false; releaseReadSlot(); } };
  const ctrl = new AbortController();
  // A timed-out read gives its slot back at once, even if the fetch it started never settles
  // (a browser's fetch rejects on abort; a stub may not).
  const timer = setTimeout(() => { giveBack(); ctrl.abort(); }, o.timeoutMs || 20000);
  let cancelled = false;
  const onAbort = () => { cancelled = true; ctrl.abort(); };
  if (o.signal) {
    if (o.signal.aborted) onAbort();
    else o.signal.addEventListener('abort', onAbort);
  }
  try {
    const hasBody = o.body !== undefined;
    const headers = o.raw ? { Accept: '*/*' }
      : o.form ? { Accept: 'application/json' }
      : hasBody ? { 'Content-Type': 'application/json', Accept: 'application/json' }
      : { Accept: 'application/json' };
    if (token) headers.Authorization = 'Bearer ' + token;
    if ((scopeCountry || scopePortfolio || scopeBuilding) && scopeHeaderFor(base, String(o.method || 'GET').toUpperCase(), path)) {
      if (scopeCountry) headers['X-Scope-Country'] = scopeCountry;
      if (scopePortfolio) headers['X-Scope-Portfolio'] = scopePortfolio;
      if (scopeBuilding) headers['X-Scope-Building'] = scopeBuilding;
    }
    const res = await fetch(url.toString(), {
      method: o.method || 'GET',
      headers,
      body: o.form ? o.form : (hasBody ? JSON.stringify(o.body) : undefined),
      signal: ctrl.signal
    });
    // `raw`: a file, not JSON — handed back as a Blob with the server's filename, after
    // the same token, refresh and error handling every other read gets.
    if (o.raw && res.ok) {
      const cd = res.headers.get('content-disposition') || '';
      const star = /filename\*=UTF-8''([^;]+)/i.exec(cd);
      const plain = /filename="?([^";]+)"?/i.exec(cd);
      let filename = null;
      try { filename = star ? decodeURIComponent(star[1]) : (plain ? plain[1] : null); } catch (e) { filename = plain ? plain[1] : null; }
      return { blob: await res.blob(), filename: filename, type: res.headers.get('content-type') };
    }
    const text = await res.text();
    let data = null;
    try { data = text ? JSON.parse(text) : null; } catch (e) { data = { raw: text }; }
    if (!res.ok) throw new ApiError(errorMessage(data, res), res.status, data, rawErrorMessage(data, res));
    return data;
  } catch (e) {
    if (e && e.name === 'AbortError') {
      if (cancelled) {
        const err = new Error('cancelled');
        err.cancelled = true;
        throw err;
      }
      throw new Error('timed out after ' + Math.round((o.timeoutMs || 20000) / 1000) + 's');
    }
    throw e;
  } finally {
    clearTimeout(timer);
    giveBack();
    if (o.signal) o.signal.removeEventListener('abort', onAbort);
  }
}
