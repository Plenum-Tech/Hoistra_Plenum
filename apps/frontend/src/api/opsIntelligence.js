// api/opsIntelligence — svc-operations-intelligence, the routers api/compliance.js does not cover:
//   /api/approvals             the unified approvals queue (Features A, B and C write into it)
//   /api/contract-performance  Feature B — contract terms, scorecards, weights, invoice flags
//   /api/energy                Feature C — meters, anomalies, EUI reports
// Routes: apps/backend/.../svc-operations-intelligence/src/api/routes/{approvals,contract_performance,energy}.py
// Mounted behind the gateway at /backend/ops-intelligence/.
//
// Reads only. The Home page composes these into its tiles (src/logic/homeLive.js) and the
// Vendors page into its scorecards (src/logic/vendorsLive.js), the way the Plenum AI shell's
// saved-space panels read the same summaries. Nothing here holds state or touches the
// store; the transport is api/client.js.
import { BASES, currentOrgId, apiFetch } from './client.js';

const B = BASES.opsIntelligence;
// Writes wait longer than reads: confirming and patching both commit and audit in one call.
const T_WRITE = 30000;
// currentOrgId() is ORG_ID (the build's default tenant) unless a superadmin is viewing
// as another company, in which case that company's id takes over for every read here.
const withOrg = (q) => { const o = currentOrgId(); return o ? Object.assign({ organization_id: o }, q || {}) : (q || {}); };
// An outbound mail waits on Microsoft Graph's token call and then its send — both remote,
// and neither bounded by anything this app controls. The client's 20s default expires
// mid-send, which reads as a failure on a message that is already on its way.
const T_MAIL = 60000;

export const opsApi = {
  // After a migration: the contract terms, invoices and plant telemetry a single end-to-end
  // workbook carried. The platform reads a finished run itself; POST asks it now (force: read
  // again), GET says where it stands, latest is the company's newest for the Vendors page.
  migrationWorkbookExtras: (migrationId, opts) =>
    apiFetch(B, '/api/contract-performance/migration/' + encodeURIComponent(migrationId) + '/workbook-extras',
      { method: 'POST', query: withOrg(opts && opts.force ? { force: true } : {}), timeoutMs: 180000 }),
  migrationWorkbookExtrasStatus: (migrationId) =>
    apiFetch(B, '/api/contract-performance/migration/' + encodeURIComponent(migrationId) + '/workbook-extras',
      { query: withOrg({}) }),
  latestWorkbookExtras: () => apiFetch(B, '/api/contract-performance/workbook-extras/latest', { query: withOrg({}) }),

  // ── Approvals ───────────────────────────────────────────────────────────
  // Everything the engines have queued for a human. `status` defaults to pending on the
  // server too; `source_feature` (A|B|C) narrows to one engine. Server caps limit at 500.
  approvals: (query) =>
    apiFetch(B, '/api/approvals', { query: withOrg(Object.assign({ status: 'pending', limit: 500 }, query || {})) }),

  // Send a drafted email. This is the one call in the app that reaches a person outside it.
  //
  // It goes straight to send_platform_email (Microsoft Graph, else SMTP) rather than through
  // the queue's decide path, because the drafts this sends are composed and approved in the
  // dock in one motion — there is no queue item to decide on.
  //
  // The reply is NOT a boolean. `ok` is true for a dry run as well as a real send, so the
  // caller must read `status`: "sent" left the platform, "dry_run" did not. Reporting on
  // `ok` alone is how the dock came to tell a PM that a vendor had been emailed when the
  // button made no request at all.
  // What this company already sent for one request (matched on the subject) - the dock turns a
  // repeat draft into a reminder. Never returns a body.
  // What this person archived from their own decision queue: {available, items: [{key, priority}]}.
  // `available` is false on a database that does not hold the archive yet.
  queueArchive: () => apiFetch(B, '/api/approvals/archive', { query: withOrg({}) }),
  // Put one thing away ({key, priority}), or bring it back ({key}). The item itself is not changed.
  queueArchiveAdd: (body) =>
    apiFetch(B, '/api/approvals/archive', { method: 'POST', body: withOrg(body), timeoutMs: 15000 }),
  queueArchiveRestore: (body) =>
    apiFetch(B, '/api/approvals/archive/restore', { method: 'POST', body: withOrg(body), timeoutMs: 15000 }),
  sentEmails: (subject) =>
    apiFetch(B, '/api/approvals/sent-emails', { query: withOrg({ subject }) }),
  // Where a draft to this vendor may be sent: { vendor, email, candidates }. The primary contact
  // or the only one; several and none marked primary is no email and the candidates. Reads only;
  // 404 for a vendor outside the company in view.
  vendorContact: (vendorId) =>
    apiFetch(B, '/api/approvals/vendor-contact', { query: withOrg({ vendor_id: vendorId }), timeoutMs: 15000 }),
  sendEmail: (body) =>
    apiFetch(B, '/api/approvals/send-email', {
      method: 'POST',
      // The tenant scope goes in the payload for a POST — withOrg() builds it the same way.
      body: withOrg(body),
      timeoutMs: T_MAIL,
    }),

  // ── Contract performance ────────────────────────────────────────────────
  // Contract parameter sets read out of contract documents: SLA hours, rates, KPI clauses.
  // `status` filters draft | confirmed.
  contracts: (query) =>
    apiFetch(B, '/api/contract-performance/contracts', { query: withOrg(Object.assign({ limit: 500 }, query || {})) }),
  // Monthly vendor scorecards, newest first.
  scorecards: (query) =>
    apiFetch(B, '/api/contract-performance/scorecards', { query: withOrg(query) }),
  // The scored work orders behind the scorecards (vendor_wo_scores), each with the work
  // order's hours and the confirmed contract's targets — the Evidence tab. Read-only.
  // `opts` (timeoutMs) for the Vendors page's read: the slowest on the page.
  woScores: (query, opts) =>
    apiFetch(B, '/api/contract-performance/wo-scores', Object.assign({ query: withOrg(query) }, opts || {})),
  // The Vendors saved-space summary: the newest 200 scorecards, the weights, the pending
  // Feature B approvals and unapproved asset criticalities, one read.
  contractSummary: () =>
    apiFetch(B, '/api/contract-performance/saved-space/summary', { query: withOrg() }),
  // One contract parameter set by id — scorecards name the set they were scored against.
  contract: (parametersId) =>
    apiFetch(B, '/api/contract-performance/contracts/' + encodeURIComponent(parametersId)),

  // ── The two writes on this router ──────────────────────────────────────
  // A draft parameter set is what an ingest produces; scoring refuses to run against one.
  // Confirming is the act that turns extracted numbers into agreed ones, so it is deliberate
  // and it is audited — `confirmed_by` names the person when the session has a uuid for them.
  //
  // Correct before you confirm, not after: a confirmed set is already being scored against.
  // `updates` carries ONLY the fields that changed, because the route writes what it is given
  // and a whole-row body would silently restate every value the reader never looked at.
  confirmContract: (parametersId, body) =>
    apiFetch(B, '/api/contract-performance/contracts/' + encodeURIComponent(parametersId) + '/confirm', {
      method: 'POST', body: body || {}, timeoutMs: T_WRITE
    }),
  updateContract: (parametersId, updates, actor) =>
    apiFetch(B, '/api/contract-performance/contracts/' + encodeURIComponent(parametersId), {
      method: 'PATCH', body: { updates: updates, actor: actor || null }, timeoutMs: T_WRITE
    }),
  // Cut the scorecards from the work orders already migrated into plenum_cafm. This is what
  // the Vendors page's "Rebuild scorecards" button does — it used to hand the WORDS to the
  // chat orchestrator through runAction(), which matched no action spec, so the button asked
  // a question and nothing was ever scored. vendor_wo_scores and vendor_monthly_scorecards
  // both sat empty while the jobs to score were in the table.
  //
  // all_buckets scores every vendor x month present, not just last month, so a portfolio
  // migrated in one go is scored in one go. A vendor with no CONFIRMED contract comes back
  // ok:false and is skipped — scoring against platform defaults would hold a vendor to terms
  // they never agreed to.
  rebuildScorecards: (body) =>
    apiFetch(B, '/api/contract-performance/score/from-udr', {
      method: 'POST',
      body: Object.assign({ all_buckets: true, generate_scorecard: true, limit: 500 }, withOrg(body || {})),
      timeoutMs: T_WRITE
    }),
  // The scoring weights in force (SLA response / completion / first fix / recall /
  // accreditation percentages, the blocked-score cap, the invoice adversary threshold).
  weights: () =>
    apiFetch(B, '/api/contract-performance/admin/weights', { query: withOrg() }),
  // Feature B's own view of the approvals queue: invoice line flags, contract parameter
  // reviews, overlapping-contract ties. `status` defaults to pending on the server.
  contractApprovals: (query) =>
    apiFetch(B, '/api/contract-performance/approvals', { query: withOrg(query) }),
  // FR-039: a work order whose re-ingested values disagree with the stored row is flagged
  // and excluded from scoring, and the flag is sticky — the scoring fetch filters on
  // `conflict_flag IS NOT TRUE`. The resolver has existed on the server since the flag did;
  // nothing here ever called it, so the only way to release a work order was a hand-written
  // UPDATE. `accept` is 'stored' or 'incoming': the two records genuinely differ and someone
  // has to say which is true, because scoring measures money against those numbers.
  resolveWoConflict: (woCode, accept, note) =>
    apiFetch(B, '/api/contract-performance/work-orders/' + encodeURIComponent(woCode) + '/resolve-conflict', {
      method: 'POST',
      body: { accept: accept, note: note || null },
      query: withOrg(),
      timeoutMs: T_WRITE
    }),
  // Asset criticality register (L1 / L2 / L3), approved or proposed.
  assetCriticalities: (query) =>
    apiFetch(B, '/api/contract-performance/asset-criticality', { query: withOrg(Object.assign({ limit: 500 }, query || {})) }),
  // FR-028 cost and labour variance for a vendor (or the portfolio), with the work orders behind it.
  insights: (query) =>
    apiFetch(B, '/api/contract-performance/insights', { query: withOrg(query) }),

  // ── Energy ──────────────────────────────────────────────────────────────
  // Meters on record with their MPAN / MPRN and the site they are linked to.
  meters: (query) =>
    apiFetch(B, '/api/energy/meters', { query: withOrg(Object.assign({ limit: 500 }, query || {})) }),
  // Detected anomalies. `status` defaults to open on the server. The limit matches the
  // server's cap — at 100 the sidebar badge read "100" against 162 real open anomalies,
  // an undercount dressed as a count.
  anomalies: (query) =>
    apiFetch(B, '/api/energy/anomalies', { query: withOrg(Object.assign({ status: 'open', limit: 500 }, query || {})) }),
  // The Energy saved-space summary: KPIs, monthly reports with their EUI trend, open anomalies.
  energySummary: () =>
    apiFetch(B, '/api/energy/saved-space/summary', { query: withOrg() }),

  // ── Value ───────────────────────────────────────────────────────────────
  // The Home page's two money cards in one read: the Platform value ledger (detected vs
  // saved per module, with the lines behind each figure) and the P&L actuals. Derived on
  // the server from the store — anomalies, invoice lines, variance alerts,
  // recommendations, meter readings — never from a constant. Budgets are null until a
  // budget ledger exists, and the payload says so.
  valueSummary: (query) =>
    apiFetch(B, '/api/value/summary', { query: withOrg(query) }),
  // The Value Ledger: the same records one line at a time, each with its stage, evidence and
  // owner (engines/value_lines.py). Read-only.
  valueLedger: (query) =>
    apiFetch(B, '/api/value/ledger', { query: withOrg(query), timeoutMs: 30000 }),

  // A risk a person puts a figure on, for the ledger's Penalties · insurance category, and its
  // removal (engines/value_risk.py). The company goes in the body, as for every write.
  recordRiskLine: (body) =>
    apiFetch(B, '/api/value/risk-lines', { method: 'POST', body: withOrg(body), timeoutMs: 20000 }),
  decideRiskLine: (id, to, note) =>
    apiFetch(B, '/api/value/risk-lines/' + encodeURIComponent(id) + '/decide', {
      method: 'POST', body: withOrg({ to: to, note: note || null }), timeoutMs: 20000 }),

  // The company's portfolios (svc-operations-intelligence engines/portfolios.py): listed to everyone,
  // changed by an administrator. `configured: false` until the database has the portfolio columns.
  portfolios: () => apiFetch(B, '/api/portfolios', { query: withOrg({}), timeoutMs: 15000 }),
  createPortfolio: (body) => apiFetch(B, '/api/portfolios', { method: 'POST', query: withOrg({}), body: body, timeoutMs: 15000 }),
  updatePortfolio: (id, body) => apiFetch(B, '/api/portfolios/' + encodeURIComponent(id), { method: 'PATCH', query: withOrg({}), body: body, timeoutMs: 15000 }),
  deletePortfolio: (id) => apiFetch(B, '/api/portfolios/' + encodeURIComponent(id), { method: 'DELETE', query: withOrg({}), timeoutMs: 15000 }),
  setPortfolioBuildings: (id, buildingIds) => apiFetch(B, '/api/portfolios/' + encodeURIComponent(id) + '/buildings', { method: 'PUT', query: withOrg({}), body: { building_ids: buildingIds }, timeoutMs: 20000 }),

  // A decision on one flagged invoice line: challenge (dispute) | reject | approve (as charged).
  // Kept on the invoice's verification, which is where the Value Ledger reads it.
  decideInvoiceLine: (verificationId, lineId, decision, notes) =>
    apiFetch(B, '/api/contract-performance/invoices/' + encodeURIComponent(verificationId) + '/lines/decide', {
      method: 'POST',
      body: { line_id: String(lineId), decision: decision, pm_notes: notes || null },
      timeoutMs: 20000
    })
};
