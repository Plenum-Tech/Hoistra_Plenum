// api/superAdmin — svc-operations-intelligence's /api/superadmin: onboard companies and
// observe them, deliberately nothing else. Routes: apps/backend/.../svc-operations-
// intelligence/src/api/routes/superadmin.py. Mounted behind the gateway at
// /backend/ops-intelligence/. Superadmin role required — anyone below gets 403
// {reason: "forbidden", required_role: "superadmin"}; every failure is {detail: {ok, error, reason}}.
//
// No withOrg: these routes are the platform-operator surface, above any one company.
// The company being acted on is named in the path, never in a query param.
import { BASES, apiFetch } from './client.js';

const B = BASES.opsIntelligence;

export const superAdminApi = {
  // Every company with lifecycle (created|onboarding|active), country_code (UK|US|AE|SG)
  // and credits_this_month — ordered by credits, plus buildings_without_company.
  // admin_email is NOT here; it rides on the detail card's company object.
  listCompanies: () => apiFetch(B, '/api/superadmin/companies'),

  // 201 → {organization_id, lifecycle, admin_invitation}. body: {name, country_code?,
  // admin_email?, admin_name?, industry?, timezone?}. country_code takes UK | US | AE | SG
  // (names like "UAE"/"Singapore" resolve server-side; an unmapped name is 400 bad_country);
  // with admin_email the administrator is invited in the same call. Duplicate name → 409.
  createCompany: (body) => apiFetch(B, '/api/superadmin/companies', { method: 'POST', body }),

  // One company's usage card: buildings_created, hoist_graphs, last_activity,
  // udr_rows (rows in the unified store, null when not countable), udr_tables{}, compliance_certificates,
  // certificate_countries[], api_requests_30d (null until recorded) + api_requests_recorded,
  // credits_this_month/_total (floats),
  // users{total,active,invited,can_ingest}, pending_invitations, tariff, counted_from.
  company: (organizationId) =>
    apiFetch(B, '/api/superadmin/companies/' + encodeURIComponent(organizationId)),

  // Send (or idempotently re-send) the administrator invitation. body: {email, full_name?}.
  // → the invite receipt: user_id, expires_at, email_sent, accept_url when undelivered.
  // Bumps lifecycle created→onboarding. An already-active address is 409 already_active.
  inviteAdmin: (organizationId, body) =>
    apiFetch(B, '/api/superadmin/companies/' + encodeURIComponent(organizationId) + '/invite-admin',
      { method: 'POST', body }),

  // The bars: {month_total, tariff, companies: [{organization_id, name, credits_this_month}]}.
  credits: () => apiFetch(B, '/api/superadmin/credits'),

  // Each company's Platform value — its ledger's total detected, the sum of the DETECTED
  // column its own Home page shows → {ok, year, currency, companies[{organization_id, name,
  // total_detected (null: nothing counted or not readable), counted_modules, error}]}. About
  // ten reads per company server-side, hence the longer timeout.
  value: () => apiFetch(B, '/api/superadmin/value', { timeoutMs: 120000 }),
  // What each company cost to run in a month against what it was billed: {month, companies:[...],
  // totals, by_model, assumptions, not_recorded}. month = 'this' | 'last' | 'YYYY-MM'.
  // The default month travels as no query at all: superadmin calls carry no query string unless they must.
  platformCost: (month) => apiFetch(B, '/api/superadmin/platform-cost', Object.assign({ timeoutMs: 30000 }, month && month !== 'this' ? { query: { month: month } } : {})),
  // One company's month split every way (the drill-down). The company is in the path, as everywhere here.
  platformCostCompany: (id, month) => apiFetch(B, '/api/superadmin/platform-cost/' + encodeURIComponent(id),
    Object.assign({ timeoutMs: 30000 }, month && month !== 'this' ? { query: { month: month } } : {})),

  // Every company's scheduled report cards → {ok, window_days, costs_read, totals{cards, active,
  // paused, runs_per_day, cost_30d_usd, projected_30d_usd}, cards[{id, name, prompt,
  // organization_name, owner_email, refresh_label, runs_per_day, enabled, status, last_run_at,
  // next_run_at, last_error, runs_30d, cost_30d_usd, avg_cost_per_run_usd, projected_30d_usd}]}.
  // Cost is null when it could not be read, never 0.
  reportCards: () => apiFetch(B, '/api/superadmin/report-cards', { timeoutMs: 30000 }),
  // Pause (false) or resume (true) one card, whoever owns it. Audited server-side.
  setReportCardEnabled: (id, enabled) => apiFetch(B, '/api/superadmin/report-cards/' + encodeURIComponent(id),
    { method: 'PATCH', body: { enabled: !!enabled } }),
  // Remove one card from its owner's report (soft: its answers stay). Audited server-side.
  removeReportCard: (id) => apiFetch(B, '/api/superadmin/report-cards/' + encodeURIComponent(id), { method: 'DELETE' })
};
