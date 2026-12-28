// complianceLive — the compliance console read from svc-operations-intelligence.
//
// Reads certificates, per-building and per-vendor coverage and the country packs, and
// shapes them exactly like the seed dataset (src/data/hoistra-compliance.js) so
// ccModel() renders either without knowing which it has. The seed stays as the fallback
// when the backend is unreachable, and the page always says which one it is showing —
// nothing is asserted without disclosure.
//
// Methods are mixed into HoistraLogic.prototype; `this` is the controller.
import { copyText } from './copyText.js';
import { withAssignments } from './vendorBuildings.js';
import { isScheduleRequest } from './crons.js';
import { investigationContext } from './assetsActions.js';
import { MODULES, INGEST_ASK } from './constants.js';
import { HOISTRA_CC } from '../data/hoistra-compliance.js';
import { complianceApi } from '../api/compliance.js';
import { isSpreadsheet, mgIsListRequest, cmmsName } from './migration.js';
import { bcIsHoistRequest } from './buildingsCrud.js';
import { deepAgentsApi, newTurn } from '../api/deepAgents.js';
import { errorFromAnswer } from './chat.js';
import { isStaleScope } from '../api/client.js';
import { scrubInternal } from './publicText.js';
import { splitProgram, plainTextOf } from '../openui/detect.js';
import { withoutCellDuplicates } from './complianceCell.js';
import { createFramePainter } from './framePainter.js';
import { callNames, extractOpenUIView, viewFromEvent } from './openuiView.js';
import { preloadOpenUI } from '../openui/host.js';
import { traceBeacon, beaconOf } from '../api/traceBeacon.js';
import { instanceReports, instanceShowsModule } from './instances.js';

// How many buildings the Home chat context names before saying the rest are on the register.
const REGISTER_LINES = 25;

// The backend spells the Emirates "UAE"; the shell spells it "AE" (PACKS, CC_OF).
const COUNTRY = {
  UK: { code: "UK", api: "UK", flag: "🇬🇧", name: "United Kingdom" },
  US: { code: "US", api: "US", flag: "🇺🇸", name: "United States" },
  AE: { code: "AE", api: "UAE", flag: "🇦🇪", name: "UAE" },
  SG: { code: "SG", api: "SG", flag: "🇸🇬", name: "Singapore" },
  AU: { code: "AU", api: "AU", flag: "🇦🇺", name: "Australia" }
};
// A streamed note as the reader sees it: "data.. Answering" → "data. Answering". Exactly two
// dots only, so an ellipsis ("...") someone wrote on purpose is left alone.
export function tidyNote(raw) {
  return String(raw || "").replace(/(^|[^.])\.\.(?!\.)/g, "$1.");
}

// A failed answer in plain words (17 Nov 2026). The sentence says what happened and whether
// anything changed; the server's own message is kept as `detail`, shown small under it.
// `retry`: safe to ask again. Never after a timeout: the run may still be finishing on the
// server, and asking again could ingest a document twice.
export function answerErrorText(e, msg) {
  const m = String(msg || "");
  const st = e && typeof e.status === "number" ? e.status : null;
  const timedOut = /timed out/i.test(m);
  const unreachable = !timedOut && (st === 502 || st === 503 || st === 504 || /ECONNREFUSED|ENOTFOUND|network|failed to fetch/i.test(m));
  let text;
  if (timedOut) {
    text = "The assistant was reached but didn't answer in time, and it may still be finishing on the server: a long contract can outlast this wait. Check the Ingestion audit trail before sending the same file again.";
  } else if (unreachable) {
    text = "The assistant can't be reached right now. Nothing was changed. Your question is kept above; press Retry in a moment.";
  } else if (st === 404) {
    text = "The assistant isn't available right now (it may be restarting or being updated). Nothing was changed. Press Retry in a moment.";
  } else if (st === 401) {
    text = "You were signed out, so the question wasn't answered. Nothing was changed. Sign in again, then press Retry.";
  } else if (st === 403) {
    text = "Your account doesn't have access to answer this. Nothing was changed. Ask an admin for access to these buildings.";
  } else if (st === 429) {
    text = "The assistant is busy right now. Nothing was changed. Wait a moment, then press Retry.";
  } else {
    text = "The assistant couldn't answer this time. Nothing was changed. Press Retry, or ask it differently.";
  }
  return { text: text, detail: scrubInternal(m), retry: !timedOut, unreachable: unreachable, timedOut: timedOut };
}

export function normCountry(raw) {
  const u = String(raw || "UK").trim().toUpperCase();
  if (u === "UAE" || u === "AE" || u === "ARE") return "AE";
  if (u === "GB" || u === "UK" || u === "GBR") return "UK";
  if (u === "US" || u === "USA") return "US";
  if (u === "SG" || u === "SGP") return "SG";
  if (u === "AU" || u === "AUS" || u === "AUSTRALIA") return "AU";
  return u;
}
export function countryMeta(code) { return COUNTRY[code] || { code: code, api: code, flag: "🏳", name: code }; }

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
export function fmtDate(iso) {
  if (!iso) return "—";
  const d = new Date(iso);
  if (isNaN(d)) return String(iso);
  return String(d.getDate()).padStart(2, "0") + " " + MONTHS[d.getMonth()] + " " + d.getFullYear();
}
export function fmtTime(iso) {
  const d = iso ? new Date(iso) : null;
  if (!d || isNaN(d)) return "—";
  const today = new Date();
  const hm = String(d.getHours()).padStart(2, "0") + ":" + String(d.getMinutes()).padStart(2, "0");
  return d.toDateString() === today.toDateString() ? hm + " today" : hm + " · " + fmtDate(d.toISOString());
}
// Tick labels for the expiry runway: today, then +3/+6/+9/+12 months.
export function runwayTicks() {
  const out = [];
  for (let i = 0; i <= 12; i += 3) {
    const d = new Date(); d.setDate(1); d.setMonth(d.getMonth() + i);
    out.push(MONTHS[d.getMonth()] + " " + String(d.getFullYear()).slice(2));
  }
  return out;
}
function daysUntil(iso, stored) {
  if (typeof stored === "number" && isFinite(stored)) return stored;
  if (!iso) return null;
  const d = new Date(iso);
  if (isNaN(d)) return null;
  const today = new Date(); today.setHours(0, 0, 0, 0);
  d.setHours(0, 0, 0, 0);
  return Math.round((d - today) / 86400000);
}

// Expiry runway: 14% of the width is today, the right edge is twelve months out; lapsed
// certificates sit in the 0-14% band. Same geometry as the seed's hand-placed `pos`.
export function runwayPos(days) {
  if (days === null || days === undefined || !isFinite(days)) return 99;
  const p = 14 + days * (85 / 365);
  return Math.max(0.5, Math.min(99, Math.round(p * 10) / 10));
}
// Relative expiry copy. Infinity = no expiry date on the record.
export function relDays(days, long) {
  if (!isFinite(days)) return long ? "no expiry on record" : "no expiry";
  if (days < 0) return Math.abs(days) + (long ? " days ago" : "d ago");
  return "in " + days + (long ? " days" : "d");
}

// One rule with the chat (svc-deepagents agents/cert_checks.py, 3 Nov 2026): a review or an edited verdict is doubt too.
export function authenticityOf(r) { return authOf(r || {}); }
function authOf(r) {
  const verdict = String(r.forensics_verdict || r.forensics_ccc_verdict || "").toLowerCase();
  const score = r.forensics_risk_score;
  const flagged = /suspect|forg|fail|reject|high|review|edited/.test(verdict);
  const cleared = /genuine|pass|verified|clear|low/.test(verdict);
  // authenticity_warning is a MIXED field. It carries forensic findings, but also purely
  // advisory notes — "confirm against the register via Verify now", "vendor not yet on
  // platform". Reading its mere presence as doubt about the paper marked three Northbridge
  // accreditations suspect on 22 Sep 2026 whose forensics had passed at risk 0, and the
  // Compliance card then told the reader forensics had flagged them. It had not.
  // The document's own verdict decides. An advisory note beside a clean verdict is a task
  // still to do, not a reason to distrust the document.
  if (flagged || (r.authenticity_warning && !cleared)) {
    return { auth: "suspect" + (score !== null && score !== undefined ? " · " + Math.round(Number(score)) : ""), authSev: "warn" };
  }
  if (cleared) return { auth: "genuine", authSev: "ok" };
  return { auth: "not checked", authSev: "none" };
}
const webUrl = (u) => (typeof u === "string" && /^https?:\/\/[^\s]+$/i.test(u.trim()) ? u.trim() : null);

// What a person recorded after opening the register, in words.
const HUMAN_VER = {
  human_verified: "Confirmed on the register",
  human_not_found: "Not on the register",
  human_mismatch: "Register details differ"
};
function verificationOf(r) {
  const meta = r.raw_metadata || {};
  return meta.verification || meta.ccc_verification || {};
}
function verOf(r) {
  const meta = r.raw_metadata || {};
  const v = verificationOf(r);
  const st = v.status || v.result || meta.verification_status;
  if (st && HUMAN_VER[st]) return HUMAN_VER[st];
  if (st) return String(st).replace(/_/g, " ");
  return r.issuing_body || "Not checked";
}
// The Verification column's chip: a short status and its severity, never the issuer
// sentence (that sits under the certificate name, where it has room).
const VER_CHIP = {
  human_verified: ["Confirmed on register", "ok"],
  human_not_found: ["Not on register", "risk"],
  human_mismatch: ["Details differ", "risk"],
  verified: ["Verified", "ok"],
  website_only: ["Website only", "none"],
  needs_human: ["Needs a person", "warn"],
  needs_partner: ["Needs partner", "warn"],
  needs_config: ["Not configured", "none"],
  failed: ["Failed", "risk"],
  dump_miss: ["Not in register data", "warn"],
  // Read from an Australian register by number (channels/au_registers.py, au_lookups.py). None of these
  // rejects the certificate: each is for a person to look at.
  name_differs: ["Held by another name", "warn"],
  licence_suspended: ["Suspension recorded", "warn"],
  licence_cancelled: ["Cancellation recorded", "warn"],
  not_on_register: ["Number not found", "warn"],
  not_active: ["Not active", "warn"],
  other_licence: ["Different licence type", "warn"],
  compare_name: ["Compare the name", "warn"],
  test_record: ["Test record, not checked", "none"]
};
// "Verified" alone hid which of two things was shown: that this certificate is on the register,
// or only that the firm or insurer behind it is. verify_link.proves says which.
const PROVED = { certificate: "Certificate confirmed", firm: "Firm confirmed" };
// What to do on the register's page. Most ask for a number or a name; some are a list to read.
export function enterLine(link) {
  const say = link && link.url && !link.direct ? String(link.enter || "") : "";
  return !say ? null : /^(Look|Find|Follow|Filter) /.test(say) ? say : "Type in: " + say;
}
// Older checks stored the setting's own name ("Set FCA_API_KEY to enable…"); a reader is told
// what it means.
const plainMessage = (m) => (!m ? null : /\b[A-Z]+(?:_[A-Z]+)*_(?:KEY|EMAIL)\b/.test(m) ? "The automatic check is waiting for a free key" : m);
const copyOf = (link) => (link && link.url && link.copy && link.copy.text ? { kind: link.copy.kind, text: String(link.copy.text) } : null);
export function verChipOf(r) {
  const v = verificationOf(r);
  const st = String(v.status || v.result || (r.raw_metadata || {}).verification_status || "");
  const proved = PROVED[(r.verify_link || {}).proves];
  if (proved && (st === "verified" || st === "human_verified" || (!st && v.verified === true))) return { label: proved, sev: "ok" };
  // A made-up record is said to be one from the start, not only once a check has run on it.
  if (r.test_record && st.indexOf("human_") !== 0) return { label: VER_CHIP.test_record[0], sev: VER_CHIP.test_record[1] };
  if (VER_CHIP[st]) return { label: VER_CHIP[st][0], sev: VER_CHIP[st][1] };
  if (v.verified === true) return { label: "Verified", sev: "ok" };
  if (v.verified === false) return { label: "Failed", sev: "risk" };
  if (st) return { label: st.replace(/_/g, " ").replace(/^./, (x) => x.toUpperCase()), sev: "none" };
  return { label: "Not checked", sev: "none" };
}

// Where the verification stands, for the row's controls:
//   system — the platform checked it against the register (verified true/false)
//   human  — a person checked it and recorded the finding
//   open   — nobody has: website-only / needs human / needs partner, or never run
export function verStateOf(r) {
  const v = verificationOf(r);
  const st = String(v.status || "");
  if (HUMAN_VER[st]) {
    const when = v.checked_at ? fmtDate(String(v.checked_at).slice(0, 10)) : null;
    return {
      state: "human", ok: st === "human_verified",
      line: "Checked by " + (v.checked_by_label || "a person") + (when ? " · " + when : "") + (v.human_note ? " — " + v.human_note : "")
    };
  }
  if (v.verified === true || v.verified === false) return { state: "system", ok: v.verified === true, line: null };
  return { state: "open", ok: null, line: null };
}
function riskOf(days, blocked) {
  if (blocked) return { risk: "Blocked", sev: "risk" };
  if (!isFinite(days)) return { risk: "No expiry", sev: "none" };
  if (days < 0) return { risk: "Lapsed", sev: "risk" };
  if (days <= 30) return { risk: "<30d", sev: "warn" };
  if (days <= 90) return { risk: "<90d", sev: "warn" };
  return { risk: "OK", sev: "ok" };
}

function packTypesOf(packs) {
  const out = {};
  Object.keys(packs).forEach((cc) => (packs[cc] || []).forEach((t) => {
    const code = t && t.certificate_type_code;
    if (!code || out[code]) return;
    out[code] = {
      name: t.certificate_type_name || code,
      scope: String(t.certificate_scope || "").toLowerCase() === "vendor" ? "vendor" : "building",
      trade: t.trade_category || null,
      requires: t.required_contractor_accreditation || null,
      // The regulation that attaches the obligation and who issues it — the Building & Hoist
      // Graph names both beside each obligation (hoistGraph.js).
      reg: t.regulation_reference || null,
      issuer: t.issuing_body || null
    };
  }));
  return out;
}

// Pure: API payloads -> the seed's shape. Exported so it can be tested without a store.
//   certificates: rows from GET /api/compliance/certificates
//   coverage:     { [cc]: { buildings: [...], vendors: [...] } }  (GET /coverage/*)
//   packs:        { [cc]: types[] }                              (GET /country-pack)
//   gone:         vendor ids deleted from this tab (logic/vendorDelete.js) — a read that left
//                 before the delete still lists them
export function shapeLiveCompliance(input) {
  const certificates = (input && input.certificates) || [];
  const coverage = (input && input.coverage) || {};
  const packs = (input && input.packs) || {};

  const typeName = {};
  const packByCc = {};
  Object.keys(packs).forEach((cc) => {
    // `building` is what the pack expects of EVERY building. A conditional type
    // (applies_by_default false: a medical gas test, a radiation licence) is expected only of
    // a building whose own record says so, and the coverage row is what knows that, so those
    // are kept apart: counted as gaps for every building they would show an office tower as
    // missing a steriliser validation.
    const p = { building: [], conditional: [], vendor: [], byCode: {} };
    (packs[cc] || []).forEach((t) => {
      const code = t.certificate_type_code;
      if (!code) return;
      p.byCode[code] = t;
      if (!typeName[code]) typeName[code] = t.certificate_type_name || code;
      if (String(t.certificate_scope || "").toLowerCase() === "vendor") p.vendor.push(code);
      else if (t.applies_by_default === false) p.conditional.push(code);
      else p.building.push(code);
    });
    packByCc[cc] = p;
  });
  const nameOf = (code) => typeName[code] || String(code || "").replace(/_/g, " ");

  const rows = certificates.map((r) => {
    const cc = normCountry(r.country_code);
    const kind = String(r.cert_scope || "").toLowerCase() === "vendor" ? "vendor" : "building";
    const d0 = daysUntil(r.expiry_date, r.days_to_expiry);
    const days = d0 === null ? Infinity : d0;
    const vendorBlocked = String(r.vendor_block_state || "").toLowerCase() === "blocked" || String(r.risk_badge || "").toLowerCase() === "blocked";
    const building = r.building_name || r.site_label || r.building_reference || null;
    const vendor = r.vendor_name || null;
    const holder = kind === "vendor" ? (vendor || "Unlinked vendor") : (building || "No building on certificate");
    const a = authOf(r);
    const rk = riskOf(days, kind === "vendor" && vendorBlocked);
    // The real file behind this certificate, if any — the id a download link is built
    // from. Falls back to the first linked document when the certificate's own
    // document_id/graph_document_id were not carried through by the API response.
    const documentId = r.document_id || r.graph_document_id
      || (Array.isArray(r.linked_documents) && r.linked_documents[0]
          && r.linked_documents[0].document_id) || null;
    return {
      id: r.id, code: r.certificate_type_code, number: r.certificate_number || null,
      nm: r.certificate_type_name || nameOf(r.certificate_type_code),
      holder: holder, kind: kind, cc: cc, state: r.state || r.region || null,
      building: building, vendor: vendor, vendorId: r.vendor_id || null,
      // Whether the vendor named here is in the vendor master. The API says so outright
      // (vendor_on_record — false when the id points at a vendor no longer there, with the name
      // read back from the certificate; a RETIRED vendor stays on record with vendor_deleted
      // set); an older build without it is read off the id.
      // Hoist vendors (vendorHoist.js) lists the names that are not.
      vendorOnRecord: typeof r.vendor_on_record === "boolean" ? r.vendor_on_record : !!r.vendor_id,
      // The vendor named here was deleted with its history kept — retired (Hussain, 12 Oct 2026).
      // The certificate is that history and stays; the vendor is in no list (below).
      vendorDeleted: r.vendor_deleted === true,
      exp: fmtDate(r.expiry_date), days: days, risk: rk.risk, sev: rk.sev,
      auth: a.auth, authSev: a.authSev, ver: verOf(r), pos: runwayPos(d0),
      status: r.status || null, trade: r.trade_category || null,
      verificationUrl: r.verification_url || null, draft: !!r.draft,
      // GET /certificates carries verify_link: the register URL for this certificate,
      // prefilled where the register allows it. A plain link — building it writes nothing.
      // http(s) only — the stored URL is client-writable, and <a href="javascript:…">
      // would run in the app on click. The backend filters too; this is the second lock.
      // A verify_link with no url is an answer: this type has no page for its state. The type's
      // one stored address is not used instead, because it may be another state's.
      verifyUrl: webUrl(r.verify_link ? r.verify_link.url : r.verification_url),
      verifyProves: (r.verify_link && r.verify_link.proves) || null,
      verifyEnter: enterLine(r.verify_link),
      // What to paste into that page's search, or why there is nothing to paste.
      verifyCopy: copyOf(r.verify_link),
      verifyMissing: (r.verify_link && r.verify_link.url && r.verify_link.copy && r.verify_link.copy.missing) || null,
      // What the platform's own check read on the register, and where.
      verMessage: verificationOf(r).channel === "public_api" ? plainMessage((verificationOf(r).evidence || {}).message) : null,
      verSource: verificationOf(r).channel === "public_api" ? ((verificationOf(r).evidence || {}).source_name || null) : null,
      autoCheck: r.auto_check === true && r.test_record !== true,
      testRecord: r.test_record === true,
      verifyRegister: (r.verify_link && r.verify_link.register) || r.issuing_body || null,
      verifyNote: (r.verify_link && r.verify_link.note) || null,
      verState: verStateOf(r),
      verChip: verChipOf(r),
      // When the register was last checked, by the platform or by a person, and by whom —
      // both write checked_at onto raw_metadata.verification. Shown, never computed from.
      verWhen: verificationOf(r).checked_at ? fmtDate(String(verificationOf(r).checked_at).slice(0, 10)) : null,
      verBy: verificationOf(r).checked_by_label || null,
      issuer: r.issuing_body || null,
      // Is there a source document behind this certificate, or only fields someone typed?
      // A certificate with no document cannot be re-read, cannot be scored by forensics and
      // cannot be produced to an insurer — so the register says which it is rather than
      // showing both the same way.
      doc: !!documentId, documentId: documentId,
      // Worth offering a download: a document is linked. The download route serves its stored
      // original, or its extracted text when no original was kept. raw_metadata.blob_url is
      // not a source — it is a client-writable field (see certificate_file.py).
      hasFile: !!documentId
    };
  });

  // Buildings: coverage rows first (they carry required/on-record), then anything a
  // certificate names that coverage did not (a building in a country whose pack is not seeded).
  const bMap = {};
  const ensureB = (name, cc) => {
    if (!bMap[name]) bMap[name] = { name: name, cc: cc, state: null, use: "—", cov: 0, on: 0, req: 0, certs: 0, high: 0, med: 0, cur: 0, blocked: 0, noDoc: 0, gaps: [], gapCodes: [], naCodes: [], linked: false, siteId: null, _n: 0, _codes: {} };
    return bMap[name];
  };
  // The country comes from the ROW, not from which country's endpoint returned it. The
  // outer key is only "whose coverage did we ask for"; stamping it onto every building in
  // the reply is what put a Dubai hospital and a New York mall inside the United Kingdom
  // scope chip, and from there into the UK's building count, certificate count and tiles.
  Object.keys(coverage).forEach((cc) => {
    ((coverage[cc] && coverage[cc].buildings) || []).forEach((b) => {
      const x = ensureB(b.site_name || "No building on certificate", normCountry(b.country_code || cc));
      x.cov = Math.round(Number(b.coverage_pct || 0)); x.on = b.on_record || 0; x.req = b.required || 0;
      x.certs = b.certificates_total || 0; x.linked = !!b.linked; x.siteId = b.site_id || b.site_ref || null;
      x.gapCodes = b.gaps || []; x.gaps = (b.gaps || []).map(nameOf);
      // Types the building's own record says do not apply to it: neither required nor a gap.
      x.naCodes = b.not_applicable || [];
      x.use = b.linked ? "Site on record" : "Named on certificate only";
      // Where it is, for the scope filter's region tier. The certificate's own state is
      // the fallback below; the site row is the better source because it is filled in for
      // every building rather than only the ones whose document happened to state one.
      if (!x.state) x.state = b.state || b.region || null;
    });
  });
  rows.filter((c) => c.kind === "building").forEach((c) => {
    const x = ensureB(c.holder, c.cc);
    // The building map is keyed by name, but coverage is fetched once per country and a
    // site with no country recorded comes back under more than one — so whichever
    // response landed first used to decide the building's country, at random. The
    // certificates held against the building are the authoritative statement of which
    // country it is in, so they win here.
    if (c.cc) x.cc = c.cc;
    if (!x.state && c.state) x.state = c.state;
    x._n += 1; x._codes[c.code] = true;
    if (!c.doc) x.noDoc += 1;
    if (c.days <= 30) x.high += 1; else if (c.days <= 90) x.med += 1; else x.cur += 1;
  });
  Object.keys(bMap).forEach((name) => {
    const x = bMap[name];
    if (!x.certs) x.certs = x._n;
    if (!x.req) {
      const p = packByCc[x.cc];
      const codes = Object.keys(x._codes);
      x.req = p && p.building.length ? p.building.length : codes.length;
      x.on = p && p.building.length ? codes.filter((k) => p.building.indexOf(k) > -1).length : codes.length;
      x.cov = x.req ? Math.round((100 * x.on) / x.req) : 0;
      x.gapCodes = p ? p.building.filter((k) => !x._codes[k]) : [];
      x.gaps = x.gapCodes.map(nameOf);
    }
    if (!x.state) x.state = countryMeta(x.cc).name + " · region not recorded";
    delete x._n; delete x._codes;
  });

  // Vendors: coverage rows plus every vendor holding an accreditation certificate — never a
  // retired one. Its certificates still name it (they are its history), so each source below
  // skips a vendor whose certificates say it was deleted, or one deleted from this tab.
  const retired = {};
  ((input && input.gone) || []).forEach((id) => { retired[String(id)] = true; });
  rows.forEach((c) => { if (c.vendorDeleted && c.vendorId) retired[String(c.vendorId)] = true; });
  const live = (c) => !c.vendorDeleted && !(c.vendorId && retired[String(c.vendorId)]);
  const vMap = {};
  const ensureV = (name, cc) => {
    if (!vMap[name]) vMap[name] = { name: name, cc: cc, id: null, cov: 0, on: 0, req: 0, block: "Clear", worst: "OK", sev: "ok", serves: [], gaps: [], certs: 0, noDoc: 0, spec: "—", _n: 0, _worst: Infinity };
    return vMap[name];
  };
  Object.keys(coverage).forEach((cc) => {
    ((coverage[cc] && coverage[cc].vendors) || []).forEach((v) => {
      if (v.vendor_id && retired[String(v.vendor_id)]) return;
      const x = ensureV(v.vendor_name || v.vendor_id, normCountry(v.country_code || cc));
      x.id = v.vendor_id || null; x.cov = Math.round(Number(v.coverage_pct || 0)); x.on = v.on_record || 0; x.req = v.required || 0;
      x.certs = v.certificates_total || 0; x.gaps = (v.gaps || []).map(nameOf);
      if (/blocked/i.test(String(v.block_state || ""))) x.block = "Blocked";
      if (v.blocked_accreditation_type) x.blockedType = nameOf(v.blocked_accreditation_type);
    });
  });
  rows.filter((c) => c.kind === "vendor" && live(c)).forEach((c) => {
    const x = ensureV(c.holder, c.cc);
    // Same fix as buildings: vendor coverage is fetched once per country and a vendor with
    // no country recorded comes back under several, so the first response used to decide
    // the vendor's country at random — which dropped every vendor from scope as soon as a
    // country was picked. Its own accreditations are the authoritative statement.
    if (c.cc) x.cc = c.cc;
    if (!x.id && c.vendorId) x.id = c.vendorId;
    x._n += 1;
    if (!c.doc) x.noDoc += 1;
    if (x.spec === "—" && c.trade) x.spec = c.trade;
    x._worst = Math.min(x._worst, c.days);
    if (c.risk === "Blocked") x.block = "Blocked";
  });
  // A vendor ON RECORD named on a building certificate serves that building even when it holds
  // no vendor accreditation. Coverage only lists vendors that hold one (or are blocked), so a
  // vendor hoisted from a certificate — linked to it, nothing else on file yet — was in no
  // list at all (12 Oct 2026). A name that is not on record stays out: it is not a vendor in
  // the master, and the building's "Not on record" view is where it belongs.
  rows.filter((c) => c.kind === "building" && c.vendor && c.vendorOnRecord && live(c)).forEach((c) => {
    const x = ensureV(c.vendor, c.cc);
    if (!x.id && c.vendorId) x.id = c.vendorId;
  });
  // A vendor "serves" the buildings whose building certificates name it.
  rows.filter((c) => c.kind === "building" && c.vendor && live(c)).forEach((c) => {
    const x = vMap[c.vendor];
    if (x && x.serves.indexOf(c.holder) < 0) x.serves.push(c.holder);
  });
  Object.keys(vMap).forEach((name) => {
    const x = vMap[name];
    if (!x.certs) x.certs = x._n;
    // Nothing held at all — not a vendor whose accreditations are all current.
    x.noAccreditations = !x.certs;
    const w = x._worst;
    x.worst = x.block === "Blocked" ? "Blocked" : !isFinite(w) ? (x.certs ? "OK" : "None on file") : w < 0 ? "Lapsed" : w <= 30 ? "<30d" : w <= 90 ? "<90d" : "OK";
    x.sev = x.block === "Blocked" || x.worst === "Lapsed" ? "risk" : /</.test(x.worst) ? "warn" : x.certs ? "ok" : "none";
    if (!x.req) x.req = Math.max(x.on, 1);
    if (!x.cov && x.req) x.cov = Math.round((100 * x.on) / x.req);
    delete x._n; delete x._worst;
  });
  const vendors = Object.keys(vMap).map((k) => vMap[k]);
  Object.keys(bMap).forEach((name) => {
    bMap[name].blocked = vendors.filter((v) => v.block === "Blocked" && v.serves.indexOf(name) > -1).length;
  });

  // States (sub-national) with certificate totals, from the buildings' recorded state.
  const stMap = {};
  const stKey = (cc, st) => cc + "|" + st;
  Object.keys(bMap).forEach((name) => {
    const b = bMap[name];
    const k = stKey(b.cc, b.state);
    if (!stMap[k]) stMap[k] = { name: b.state, country: b.cc, certs: 0, lapsed: 0 };
  });
  rows.forEach((c) => {
    const b = c.kind === "building" ? bMap[c.holder] : null;
    if (!b) return;
    const s = stMap[stKey(b.cc, b.state)];
    s.certs += 1; if (c.days < 0) s.lapsed += 1;
  });

  // Region identity must carry its country. Two countries can hold the same region name
  // — the live register has "England" under both UK and US — and keying the scope filter
  // on the bare name made one row's tick select both, so narrowing to UK/England also
  // pulled in the US buildings. `key` is what selection compares on; `label` names the
  // country only when the region name is genuinely ambiguous, so the common case stays clean.
  const states = Object.keys(stMap).map((k) => stMap[k]);
  const stSeen = {};
  states.forEach((st) => { stSeen[st.name] = (stSeen[st.name] || 0) + 1; });
  states.forEach((st) => {
    st.key = stKey(st.country, st.name);
    st.label = stSeen[st.name] > 1 ? st.name + " · " + countryMeta(st.country).name : st.name;
  });

  const ccSet = {};
  rows.forEach((c) => { ccSet[c.cc] = true; });
  Object.keys(coverage).forEach((cc) => { ccSet[cc] = true; });
  const countries = Object.keys(ccSet).map((cc) => {
    const m = countryMeta(cc);
    const cs = rows.filter((c) => c.cc === cc);
    const p = packByCc[cc];
    return {
      code: cc, flag: m.flag, name: m.name,
      pack: p && (p.building.length || p.vendor.length) ? (p.building.length + p.conditional.length) + " building · " + p.vendor.length + " vendor types" : "pack not loaded",
      certs: cs.length, lapsed: cs.filter((c) => c.days < 0).length
    };
  }).sort((a, b) => b.certs - a.certs || a.name.localeCompare(b.name));

  // Requirement matrix: the most-held building types first, capped so it stays a summary.
  const held = {};
  rows.filter((c) => c.kind === "building").forEach((c) => { held[c.code] = (held[c.code] || 0) + 1; });
  const typeSet = {};
  Object.keys(packByCc).forEach((cc) => packByCc[cc].building.forEach((code) => { typeSet[code] = true; }));
  Object.keys(held).forEach((code) => { typeSet[code] = true; });
  const mxCodes = Object.keys(typeSet)
    .sort((a, b) => (held[b] || 0) - (held[a] || 0) || nameOf(a).localeCompare(nameOf(b)))
    .slice(0, 18);
  const mx = {};
  Object.keys(bMap).forEach((name) => {
    const b = bMap[name];
    const p = packByCc[b.cc];
    const own = rows.filter((c) => c.kind === "building" && c.holder === name);
    mx[name] = mxCodes.map((code) => {
      const cs = own.filter((c) => c.code === code);
      if (cs.length) {
        const d = Math.min.apply(null, cs.map((c) => c.days));
        return d < 0 ? "risk" : d <= 90 ? "warn" : "ok";
      }
      // The building's own record first: it says a type does not apply here, or that a
      // conditional one does (the server lists that one among the building's gaps).
      if (b.naCodes.indexOf(code) > -1) return "na";
      if (b.gapCodes.indexOf(code) > -1) return "gap";
      if (!p || !p.building.length) return "gap";
      return p.building.indexOf(code) > -1 ? "gap" : "na";
    });
  });

  const gapSeen = {};
  const gapTypes = [];
  Object.keys(bMap).forEach((name) => bMap[name].gaps.forEach((g) => { if (!gapSeen[g]) { gapSeen[g] = true; gapTypes.push(g); } }));

  const buildings = Object.keys(bMap).map((k) => bMap[k]).sort((a, b) => b.certs - a.certs || a.name.localeCompare(b.name));
  return {
    live: true,
    countries: countries,
    states: states,
    buildings: buildings,
    vendors: vendors.sort((a, b) => b.certs - a.certs || a.name.localeCompare(b.name)),
    certs: rows,
    mxTypes: mxCodes.map(nameOf),
    // The column's code, for a clicked cell to look its certificates up by (complianceCell.js).
    mxCodes: mxCodes,
    // Every pack type's trade and the contractor accreditation it requires, first country wins:
    // how a building type is matched to the vendors who do its work (complianceCell.js).
    packTypes: packTypesOf(packs),
    // Each country's building obligations, in pack order: what a building in that country
    // must hold (the Building & Hoist Graph's rows, hoistGraph.js).
    packBuilding: Object.keys(packByCc).reduce((o, cc) => { o[cc] = packByCc[cc].building.slice(); return o; }, {}),
    mxShort: mxCodes.map((code) => String(code).replace(/_/g, " ").slice(0, 8)),
    mx: mx,
    mxLabel: HOISTRA_CC.mxLabel,
    mxGlyph: HOISTRA_CC.mxGlyph,
    gapTypes: gapTypes
  };
}

// The compliance preflight attaches its structured answer to two tool calls:
//   compliance_response → { narrative, sections, groups, kpis, actions, insights,
//                           certificates, pending, validation, offers }
//   compliance_pipeline → { steps: [{ stage, label, detail, parts?, queries?, issues? }] }
// (See svc-deepagents orchestrator.py — the schema is declared around line 2200.)
//
// Returns null when the preflight did not answer — the generic select_skill → task path
// carries none of this, and the reply then renders as markdown instead.
export function extractComplianceAnswer(toolCalls) {
  const calls = toolCalls || [];
  const find = (name) => {
    const hit = calls.find((t) => t && t.tool === name);
    const out = hit && hit.output;
    // Outputs arrive as objects on this path, but a JSON string is cheap to tolerate.
    if (typeof out === "string") {
      try { return JSON.parse(out); } catch (e) { return null; }
    }
    return out && typeof out === "object" ? out : null;
  };

  const res = find("compliance_response");
  const pipe = find("compliance_pipeline");
  if (!res && !pipe) return null;

  const arr = (v) => (Array.isArray(v) ? v : []);
  return {
    narrative: (res && res.narrative) || "",
    sections: arr(res && res.sections),
    groups: arr(res && res.groups),
    kpis: arr(res && res.kpis),
    actions: arr(res && res.actions),
    insights: arr(res && res.insights),
    certificates: arr(res && res.certificates),
    pending: arr(res && res.pending),
    offers: arr(res && res.offers),
    validation: (res && res.validation) || null,
    steps: arr(pipe && pipe.steps),
    // This build reports no per-step model/ms/usd and no cost block, so nothing about
    // cost is shown rather than guessed. `cost` stays here for a build that does.
    cost: (pipe && pipe.cost) || null
  };
}

// Whether a `rich` payload has any card content of its own — narrative, sections, groups,
// KPIs, actions, insights, certificates, pending items or offers. `compliance_response` does
// not fire on every turn (some route through the pipeline alone, or through a plain skill
// with no structured payload), and when it doesn't, `extractComplianceAnswer` still returns
// a `rich` object because `compliance_pipeline`'s steps are enough to build one — every card
// field on it is simply empty. Callers use this to decide whether to fall back to the plain
// markdown answer instead of rendering an empty-looking card.
export function richHasCards(rich) {
  if (!rich) return false;
  return !!rich.narrative || !!(rich.sections || []).length || !!(rich.groups || []).length ||
    !!(rich.kpis || []).length || !!(rich.actions || []).length || !!(rich.insights || []).length ||
    !!(rich.certificates || []).length || !!(rich.pending || []).length || !!(rich.offers || []).length;
}

// $ formatting for the cost panel: a handful of significant figures, never scientific
// notation. The turn total reads naturally with 3 decimals ("$0.522"); a single role's
// slice is usually under a cent, where 3 fixed decimals would print "$0.045" for a call
// that actually cost $0.0449 — 2 significant figures ("$0.045", "$0.0037") keeps the
// number honest at whatever scale it lands.
function fmtUsdSig(usd, sig) {
  const n = Number(usd) || 0;
  if (n === 0) return "$0";
  const digits = sig || 2;
  const mag = Math.floor(Math.log10(Math.abs(n)));
  const decimals = Math.max(0, digits - 1 - mag);
  return "$" + n.toFixed(Math.min(decimals, 6));
}
const fmtSecs = (ms) => (Math.round(ms) / 1000).toFixed(ms < 10000 ? 1 : 0) + " s";

// Shapes one turn's llm_cost ledger summary (svc-deepagents `compliance_pipeline.output.cost`
// — see llm_cost.py `Ledger.summary()`) into the figures the answer panel's header and its
// "Cost by role" bar read. Every number here is what the orchestrator actually spent on this
// turn's model calls; nothing is estimated or inferred. Returns null when the turn carried no
// ledger at all (the shortcut ran before llm_cost tracked it, or `cost` was never attached).
export function costSummary(cost) {
  if (!cost || typeof cost !== "object") return null;
  const byRole = cost.by_role || {};
  const roleKeys = Object.keys(byRole);
  if (!cost.calls && !roleKeys.length) return null;
  const total = Number(cost.usd) || 0;
  const roles = roleKeys
    .map((role) => ({ role: role, usd: Number(byRole[role]) || 0 }))
    .sort((a, b) => b.usd - a.usd)
    .map((r) => ({
      role: r.role,
      label: r.role.replace(/_/g, " "),
      usd: r.usd,
      usdLabel: fmtUsdSig(r.usd, 2),
      // Share of the priced total, for the segmented bar. A role costing $0 (a pure lookup
      // step with no LLM call recorded under it) still gets a legend row at 0 width.
      pct: total > 0 ? Math.max(0, Math.min(100, (r.usd / total) * 100)) : 0
    }));
  return {
    calls: cost.calls || 0,
    usd: total,
    usdLabel: fmtUsdSig(total, 3),
    usdComplete: cost.usd_complete !== false,
    secsLabel: typeof cost.wall_ms === "number" ? fmtSecs(cost.wall_ms) : null,
    models: (cost.models || []).filter(Boolean),
    inputTokens: cost.input_tokens || 0,
    outputTokens: cost.output_tokens || 0,
    cacheRead: cost.cache_read || 0,
    cacheReadLabel: cost.cache_read ? cost.cache_read.toLocaleString("en-GB") + " tok" : null,
    roles: roles
  };
}

// Shapes one pipeline step's own ledger fields (`ms`, `usd`, `model`, `effort`, `cache_hit` —
// attached server-side to the step that made the call, right after that call returns) into
// the small badge a step row shows beside its label. A step with no `ms` never made a model
// call the ledger saw (a database read, or a call that raised before recording) — it renders
// with no badge, not a "0 s / $0" that would read as a free call that happened.
export function stepCostLabel(step) {
  if (!step || typeof step.ms !== "number") return null;
  const hasUsd = typeof step.usd === "number";
  return {
    secsLabel: fmtSecs(step.ms),
    usdLabel: hasUsd ? fmtUsdSig(step.usd, 2) : null,
    model: step.model || null,
    effort: step.effort || null,
    cacheHit: !!step.cache_hit,
    // One line for a compact render, e.g. "2.7 s · $0.0037 · claude-sonnet-5 · low".
    line: [
      fmtSecs(step.ms),
      hasUsd ? fmtUsdSig(step.usd, 2) : null,
      step.model || null,
      [step.effort, step.cache_hit ? "cache hit" : null].filter(Boolean).join(" · ") || null
    ].filter(Boolean).join(" · ")
  };
}

// Days-overdue bars for the answer panel, split by scope. The analysis names its
// certificates by id, and the live register already knows each one's days-to-expiry, so
// the two are joined on id rather than re-deriving dates. `reason` carries "… , N days"
// as a fallback for a certificate the register does not hold, and only for one whose status
// says it is past its date: "1 day left" on an expiring certificate is not a day overdue
// (27 Oct 2026, a certificate expiring tomorrow was drawn as "1 day" overdue).
//
// One bar is one certificate, so its label says which: owner and certificate. Labelled by owner
// alone, a building's FRA and EICR were two identical "Building — Bishopsgate Tower" bars that
// read as a duplicate (27 Oct 2026); the scope prefix went with it, since the chart's title
// already says buildings or vendors. Only the eight longest overdue per scope are drawn, and
// `more` says how many were left out, so a cut is never silent.
const PAST_DUE = /lapsed|expired|overdue/i;
const BAR_ROWS = 8;
export function overdueBars(certificates, register) {
  const byId = {};
  ((register && register.certs) || []).forEach((c) => { if (c.id) byId[c.id] = c; });
  const parse = (reason) => {
    const m = /(\d[\d,]*)\s*days?/i.exec(String(reason || ""));
    return m ? Number(m[1].replace(/,/g, "")) : null;
  };
  const rows = { building: [], vendor: [] };
  (certificates || []).forEach((c) => {
    const live = byId[c.id];
    const days = live && isFinite(live.days) ? Math.max(0, -live.days)
      : PAST_DUE.test(String(c.status || "")) ? parse(c.reason) : null;
    if (!days) return;
    const scope = String(c.scope || "").toLowerCase() === "vendor" ? "vendor" : "building";
    const label = [c.company, c.name].map((v) => String(v || "").trim()).filter(Boolean).join(" · ");
    rows[scope].push({ label: label, days: days, severity: c.severity });
  });
  const top = (list) => list.sort((a, b) => b.days - a.days).slice(0, BAR_ROWS);
  const scale = (list) => {
    const max = list.reduce((m, r) => Math.max(m, r.days), 0) || 1;
    return list.map((r) => Object.assign({}, r, { pct: Math.max(1, Math.round((r.days / max) * 100)) + "%" }));
  };
  return {
    buildings: scale(top(rows.building)),
    vendors: scale(top(rows.vendor)),
    more: { buildings: Math.max(0, rows.building.length - BAR_ROWS), vendors: Math.max(0, rows.vendor.length - BAR_ROWS) }
  };
}

// How long a finished answer waits on its socket for the server's layout (ccStreamTurn). The
// server's own layout call gives up at 40 s (answer_presenter.TIMEOUT_S); past this the socket is
// let go and the answer stays as it is drawn.
export const LAYOUT_WAIT_MS = 60000;

// An id for one chat message, stable for its life and kept on the session record with it.
export function newMessageId() {
  const c = typeof globalThis !== "undefined" ? globalThis.crypto : null;
  if (c && typeof c.randomUUID === "function") return "m-" + c.randomUUID();
  return "m-" + Date.now().toString(36) + "-" + Math.random().toString(16).slice(2, 10);
}

// One answer with its layout applied: the view the server drew it with ({ lang, tail }, the shape
// extractOpenUIView gives), and the turn's cost brought up to date on its pipeline panel — the
// cost card (costSummary(rich.cost)) then counts the layout's own model call. The words are never
// touched, and a view the answer already carried (a general-loop answer that wrote its own) is
// the author's and is kept. Returns the message itself when there is nothing to change.
export function withAnswerView(m, view, cost) {
  if (!m) return m;
  const addView = !!view && !m.view;
  const addCost = !!cost && !!m.rich;
  if (!addView && !addCost) return m;
  const out = Object.assign({}, m);
  if (addView) out.view = view;
  if (addCost) out.rich = Object.assign({}, m.rich, { cost: cost });
  return out;
}

// Pages that answer in the side dock rather than on the chat page. Home is one of them: the
// tiles and the ask bar stay in view and the orchestrator works beside them, as it does on
// the compliance console. The chat page is reached from a space's ask bar and by reopening
// a conversation from the sessions list.
// "insp" is the inspection-reports page (Maintenance → Open all reports).
// "vh" (Hoist vendors): a hoist's attached certificates are uploaded in its own panel.
export const DOCK_VIEWS = ["cc", "vp", "buildings", "insp", "hg", "vh"];
//: The modules whose page answers beside itself instead of handing the screen over to the
//: conversation. They share one view name ("module"), so they cannot live in DOCK_VIEWS.
//: These are MODULES keys, not page titles: Maintenance is keyed "ops". Naming it by its
//: title silently matched nothing, and the page went on handing the screen to the seed
//: answer view — a test that invents the key passes while the app stays broken, so
//: moduleDock.test.mjs checks every entry here against MODULES itself.
export const DOCK_MODULES = ["energy", "assets", "ops"];
// Home is deliberately not a dock view: a question from the hero bar (or "+ New query") is the
// main orchestrator's and answers on the chat page. The dock on Home is only what the top-bar
// icon opens beside the tiles.
const RETRY_MS = 30000;
const RETRY_MAX = 6;

export const complianceLiveMethods = {
  // What ccModel() reads: the live register when loaded, the seed otherwise.
  // The live register with each vendor's building assignments merged in (vendorBuildings.js), so
  // every screen that reads it sees them; memoized on the two reads.
  ccData() {
    const live = this.state.ccLive;
    if (!live) return HOISTRA_CC;
    const vb = this.state.vbRows, gone = this.state.vdlGone;
    if (!vb || !vb.length) return live;
    const m = this._ccVbMemo;
    if (m && m.live === live && m.vb === vb && m.gone === gone) return m.out;
    // A vendor deleted from this tab keeps its rows until the next read; it is not merged back.
    const no = (gone || []).map((x) => String(x).toLowerCase());
    const rows = no.length ? vb.filter((r) => no.indexOf(String(r.vendor_id || '').toLowerCase()) < 0) : vb;
    const out = withAssignments(live, rows);
    this._ccVbMemo = { live: live, vb: vb, gone: gone, out: out };
    return out;
  },
  ccIsLive() { return !!this.state.ccLive; },

  async ccLoad(opts) {
    if (this._ccLoading) return;
    this._ccLoading = true;
    clearTimeout(this._ccRetry);
    this.setState({ ccLoading: true });
    try {
      const certRes = await complianceApi.listCertificates();
      const certificates = (certRes && certRes.certificates) || [];
      const ccs = [];
      certificates.forEach((r) => { const cc = normCountry(r.country_code); if (ccs.indexOf(cc) < 0) ccs.push(cc); });
      if (!ccs.length) ccs.push("UK");
      const coverage = {}, packs = {};
      await Promise.all(ccs.map(async (cc) => {
        const api = countryMeta(cc).api;
        const [b, v, p] = await Promise.allSettled([
          complianceApi.buildingCoverage(api), complianceApi.vendorCoverage(api), complianceApi.countryPack(api)
        ]);
        coverage[cc] = {
          buildings: b.status === "fulfilled" ? (b.value.buildings || []) : [],
          vendors: v.status === "fulfilled" ? (v.value.vendors || []) : []
        };
        packs[cc] = p.status === "fulfilled" ? (p.value.types || []) : [];
      }));
      // Read from state when the answer lands, not when the read left: a vendor deleted while it
      // was on the wire is in the answer and must not come back with it.
      const shaped = shapeLiveCompliance({ certificates: certificates, coverage: coverage, packs: packs, gone: this.state.vdlGone });
      this._ccAttempts = 0;
      this.setState((s) => {
        // Prune scope selections that do not exist in the live register.
        const cN = shaped.countries.map((c) => c.code);
        const sN = shaped.states.map((x) => x.name);
        const bN = shaped.buildings.map((b) => b.name);
        return {
          ccLive: shaped, ccLoading: false, ccError: "", ccLoadedAt: new Date().toISOString(),
          ccCountries: s.ccCountries.filter((c) => cN.indexOf(c) > -1),
          ccStates: s.ccStates.filter((x) => sN.indexOf(x) > -1),
          ccBuildings: s.ccBuildings.filter((x) => bN.indexOf(x) > -1)
        };
      });
      if (opts && opts.announce) this.flash("Compliance register loaded — " + certificates.length + " certificates");
    } catch (e) {
      // The company changed while this read was in flight: api/client.js disowned the
      // response, and the switch has already started a correctly-scoped read. Reporting
      // it would put a spurious error on a register that is loading perfectly well.
      if (isStaleScope(e)) return;
      const msg = (e && e.message) || String(e);
      this._ccAttempts = (this._ccAttempts || 0) + 1;
      this.setState({ ccLoading: false, ccError: msg });
      if (this._ccAttempts < RETRY_MAX) this._ccRetry = setTimeout(() => this.ccLoad(), RETRY_MS);
      if (opts && opts.announce) this.flash("Compliance backend unreachable — " + msg);
    } finally {
      this._ccLoading = false;
    }
  },

  ccRetryNow() { this._ccAttempts = 0; return this.ccLoad({ announce: true }); },

  // Ask-bar router. The compliance console, the home page and the chat page run their
  // questions through the live orchestrator; every other screen keeps the existing
  // seed-answer behaviour, so nothing else changes shape.
  // Views whose ask bar talks to the live orchestrator. The console, the vendors page and the
  // buildings page keep their side dock (DOCK_VIEWS) so the data stays in view beside the
  // answer; home and the chat page make the conversation the page.
  // A space's ask bar starts a conversation filed in that space, so it is a chat view too.
  // Energy, Assets and Maintenance keep their own side dock too — same reason as Buildings:
  // the figures the question is about stay in view beside the answer. All three are served by
  // the Module screen (view "module", not a view name of their own), so they are named by
  // module here and checked alongside DOCK_VIEWS rather than added to it.
  isModuleDock() { return this.state.view === "module" && DOCK_MODULES.indexOf(this.state.module) > -1; },
  //: Energy alone, for the context block that describes EUI and anomaly figures. Firing that
  //: for Assets would tell the orchestrator about a page the reader is not looking at.
  isEnergyDock() { return this.state.view === "module" && this.state.module === "energy"; },
  chatView() { return this.isModuleDock() || ["cc", "home", "chat", "space"].concat(DOCK_VIEWS).indexOf(this.state.view) > -1; },
  // Where the answer lands: the dock on the dock pages (Home included), the chat page
  // everywhere else. A task carried onto a dock page (the Hoist a building form, say) stays
  // in view and the question is answered beside it.
  //
  // renderVals reads THIS rather than keeping a list of its own. The two were separate, and
  // they drifted: this counted the Energy module page, that one did not, so a question asked
  // there ran and opened the dock while the dock rendered the legacy task panel — the answer
  // had been produced and was simply never on screen.
  dockAnswers() { return this.isModuleDock() || DOCK_VIEWS.indexOf(this.state.view) > -1; },
  // What the inspection panel is showing, for the orchestrator: the corpus and the four
  // cross-report readings as the page states them (a card this database cannot answer is
  // said to be unanswerable, not given a number).
  mxInspContext() {
    if (!this.mxIsLive()) return "The inspection reports have not loaded from the backend yet.";
    const m = this.mxModel();
    const c = m.corpus;
    const parts = [c
      ? "Inspection reports on file: " + c.reports + " reports across " + c.assets + " assets" + (c.since ? " since " + c.since : "") + ", read together with warranty documents."
      : "No inspection report is on record for the user's buildings."];
    const cards = (m.intelligence || []).map((x) => x.l + ": " + (x.answerable ? (x.n === null ? "—" : x.n) : "cannot be answered from this database" + (x.s ? " (" + x.s + ")" : "")));
    if (cards.length) parts.push("The page's readings across the reports — " + cards.join("; ") + ".");
    parts.push("Questions from the inspection box are about these reports: recommendations, findings, grades, warranties and the PPM contracts they belong to.");
    return parts.join(" ");
  },
  askScoped(q) {
    if (this.chatView()) return this.ccAsk(q);
    return this.ask(q);
  },
  // A question asked from the PAGE - its ask bar, a suggested question, the Home bar, a space's
  // bar - opens a new session (Hussain, 2 Nov 2026: "make sure to open a new session when
  // question asked"). It used to go through askScoped and join whatever conversation the dock
  // last held, even one closed with x. Only the conversation's own composer (orchSubmitNow) and
  // the buttons drawn inside an answer (openuiHost.ask, choice cards) carry a conversation on.
  // The same clean start as a requirement-matrix cell (ccCellAsk): no thread, no transcript, and
  // no draft, held document or migration card from the conversation being left. Staged files
  // and the building chosen for them stay: they are this question's.
  askNew(q) {
    if (!this.chatView()) return this.ask(q);
    // Starting clean would abandon the answer still being written; ccAsk refuses the same way.
    // Refused (false), the caller keeps what was typed (pre-push review, 3 Nov 2026).
    if (this.state.ccBusy) { this.flash("Still answering — stop it first, or wait for it to finish."); return false; }
    this.ccChatReset();
    if (typeof this.ccCaseClear === "function") this.ccCaseClear();
    if (typeof this.mgDetach === "function") this.mgDetach();
    this.setState({ flow: null, flowDone: "" });
    return this.ccAsk(q);
  },

  // What the orchestrator is told about the page the question came from. Live figures
  // when the backend answered; an honest note when it did not.
  chatContext() {
    const s = this.state;
    // A support session is told it is support and given the Hoistra guide (logic/support.js),
    // wherever it was opened from.
    if (typeof this.supIsOn === "function" && this.supIsOn()) return this.supContextNow();
    // The page is described as the instance draws it: without Compliance (Ops Brain, Assets OS)
    // nothing here names a certificate or an accreditation (Hussain, 2 Nov 2026).
    const ccOn = instanceShowsModule(instanceReports(s), "Compliance");
    if (s.view === "vp") {
      const vm = this.vpModel();
      const parts = ["The user is on the Hoistra vendors page (contract performance)."];
      if (vm.live) {
        const sel = vm.vendors.find((v) => v.id === s.vpVendor) || vm.vendors[0] || null;
        // By tab id: 5 and 6 (Accreditations, Buildings served) were added after Invoices (4).
        const tabs = ["Scorecard", "Contract terms", "Evidence", "Coverage", "Invoices", "Accreditations", "Buildings served"];
        parts.push("It is showing live scorecards: " + vm.vendors.length +
          (vm.vendors.length === 1 ? " vendor" : " vendors") + (vm.month ? ", " + vm.month + " scorecard" : "") + " — " +
          vm.vendors.map((v) => v.name + " " + (v.score === null ? "unscored" : v.score + "/100") + (ccOn
            ? " (" + v.accred.toLowerCase() + (v.blocked ? ", blocked" : "") + ")"
            : (v.blocked ? " (blocked)" : ""))).join("; ") + ".");
        // Without Compliance the page has no Coverage, Accreditations or Buildings served tab (renderVals vpTab).
        if (sel) parts.push("Selected vendor: " + sel.name + ", tab: " + (tabs[!ccOn && [3, 5, 6].indexOf(s.vpTab) > -1 ? 0 : s.vpTab] || tabs[0]) + ".");
        const t = vm.tiles;
        parts.push("Tiles — vendors blocked " + (t.blocked === null ? "—" : t.blocked) + ", pending approvals " + (t.pending === null ? "—" : t.pending) +
          ", invoice lines held " + (t.held === null ? "—" : t.held) + ", contract terms on platform default " + (t.defaults === null ? "—" : t.defaults) + ".");
      } else {
        parts.push("The contract-performance backend has not answered, so the page is empty: no vendor, score or figure is shown and every tile reads a dash.");
      }
      return parts.join(" ");
    }
    if (s.view === "buildings") {
      const rows = this.bldData();
      const parts = ["The user is on the Hoistra buildings page."];
      if (this.bldIsLive()) parts.push("The building table shows " + rows.length + " buildings, live from the buildings register.");
      else parts.push("The building table has not loaded from the backend yet.");
      const b = this.glSelected();
      if (b) {
        parts.push("Selected building: " + b.name + " (" + (b.buildingId ? "building ID " + b.buildingId : "site ID " + b.id) + ").");
        const counted = Object.entries(b.counts || {}).filter(([k]) => ccOn || !/certificate/.test(k)).map(([k, n]) => n + " " + k);
        if (counted.length) parts.push("On record: " + counted.join(", ") + ".");
      }
      const t = this.glTable(s.gTable);
      if (t && (ccOn || !/certificate/.test(String(t.table)))) parts.push("Selected record type: " + String(t.table).replace(/_/g, " ") + (typeof t.rows === "number" ? " (" + t.rows + " rows)" : "") + ".");
      return parts.join(" ");
    }
    if (this.isEnergyDock()) {
      const bs = this.bldData();
      const en = this.enAnomalies();
      const parts = ["The user is on the Hoistra Energy module page."];
      if (this.bldIsLive()) {
        const withEui = bs.filter((b) => typeof b.euiN === "number").length;
        const withCc = bs.filter((b) => b.cc && b.cc !== "—").length;
        parts.push("Live: " + bs.length + " buildings on record, " +
          withEui + " with an EUI reading, " + withCc + " with a country attributed.");
      } else {
        parts.push("The buildings register has not loaded from the backend yet, so it is showing seed data.");
      }
      if (this.enAnomIsLive()) {
        parts.push(en.length + " open anomal" + (en.length === 1 ? "y" : "ies") + " on record" +
          (en.length ? ": " + en.slice(0, 6).map((a) => a.type + " at " + a.building + " (" + a.impact + "/yr)").join("; ") + "." : "."));
      } else {
        parts.push("Anomalies have not loaded from the backend yet.");
      }
      const sc = this.enScope(s);
      if (!sc.isAll) parts.push("Scope filter — " + sc.sel.join(", ") + ".");
      return parts.join(" ");
    }
    // The other module pages that answer in their own dock. Without this they fell through to
    // the generic context and the answer was written as if the reader were nowhere in
    // particular — a dock that answers beside the figures should know which figures.
    if (this.isModuleDock()) {
      const mod = MODULES[s.module];
      const parts = ["The user is on the Hoistra " + ((mod && mod.name) || s.module) + " module page."];
      if (s.module === "assets") {
        const assets = s.asLive || [];
        const wos = s.asLiveWos || [];
        parts.push(assets.length || wos.length
          ? "Live: " + assets.length + " assets and " + wos.length +
            " work orders on record."
          : s.asLiveError
            // A page-load failure is about the PAGE, not the data. Said as a bare fact, the
            // orchestrator relayed it back: "the asset-register page's 401 error does not
            // affect this result" — true, and noise, in an answer about unscored assets. The
            // tools make their own authenticated reads; the page's fetch is not their evidence.
            ? "The asset register on this page did not load (" + String(s.asLiveError).slice(0, 120) +
              "). That is the page's own fetch, not evidence about the data — the tools read the register themselves. Do not mention it unless asked."
            : "The asset register has not loaded from the backend yet.");
        // An investigation open in the dock: its three datasets ride along, so a follow-up
        // ("why is the bill not comparable?") is answered from them rather than from nothing.
        if (s.flow === "investigate" && s.orchOpen) {
          const block = investigationContext(s.inv);
          if (block) parts.push(block);
        }
      } else if (s.module === "ops") {
        parts.push(this.mxIsLive()
          ? "The maintenance register is live."
          : "The maintenance register has not loaded from the backend yet.");
        parts.push(this.mxInspContext());
      }
      if (s.filter && s.filter !== "All") parts.push("Current filter — " + s.filter + ".");
      return parts.join(" ");
    }
    if (s.view === "insp") {
      return "The user is on the Hoistra inspection-reports page (Maintenance → inspection reports). " + this.mxInspContext();
    }
    // The Compliance Graph report (hoistGraph.js): the figures on screen, from the live register.
    // Nothing is said about a register that has not answered.
    if (s.view === "hg") {
      const m = this.hgModel();
      return "The user is on the Hoistra Compliance Graph report: each building's regulated areas (the compliance pack's trades — fire, gas, electrical, water…), the obligations the pack attaches to each, the certificate that discharges each one, the vendor who issued it and that vendor's accreditations." +
        (m.answered
          ? " It is showing the live compliance register: " + m.stats.map((x) => x.v + " " + x.l.toLowerCase()).join(", ") + "." +
            (m.buildings.length ? " Buildings: " + m.buildings.slice(0, 40).map((b) => b.name + " (" + (b.areas.filter((a) => a.state === "risk").map((a) => a.name).join(", ") || "no area") + " out of compliance)").join("; ") + "." : "")
          : " The compliance register has not answered yet, so it shows no figures.");
    }
    if (s.view === "cc") {
      const d = this.ccData();
      const scope = [
        s.ccCountries && s.ccCountries.length ? "countries: " + s.ccCountries.join(", ") : null,
        s.ccBuildings && s.ccBuildings.length ? "buildings: " + s.ccBuildings.join(", ") : null,
        s.ccStates && s.ccStates.length ? "regions: " + s.ccStates.join(", ") : null
      ].filter(Boolean).join(" · ");
      return "The user is on the Hoistra compliance console." +
        (this.ccIsLive()
          ? " It is showing the live register: " +
            ((d.certs || []).length) + " certificates, " + ((d.buildings || []).length) + " buildings, " +
            ((d.vendors || []).length) + " vendors."
          : " The backend is unreachable, so it is showing seed data.") +
        (scope ? " Current scope filter — " + scope + "." : " No scope filter is applied.") +
        // The requirement-matrix cell this conversation was opened from (compliance.js ccCellAsk).
        (s.ccCell && s.ccCell.sessionId === s.sessionId ? " " + s.ccCell.context : "");
    }
    if (s.view === "space") {
      const e = this.spaceEntry(s.spaceKey);
      if (e && e.custom) return "The user is in “" + e.name + "”, a saved space they created in Hoistra to file conversations under. Answer the question on its own terms.";
      if (e) {
        return "The user is in the Hoistra “" + e.name + "” space — questions here are about " + e.page.toLowerCase() + "." +
          (e.live && e.kpis.length ? " Live figures: " + e.kpis.map((k) => k.label.toLowerCase() + " " + k.value).join(", ") + "." : " The engine has not answered yet, so no live figures are on the page.");
      }
    }
    const h = this.homeModel();
    const parts = [s.view === "chat" ? "The user is in the Hoistra orchestrator conversation." : "The user is on the Hoistra home page."];
    // A dock carried onto the home page with a task in progress: say so, so "this building"
    // in a question can mean the one being hoisted.
    if (s.view === "home" && s.orchOpen && s.orchTask) {
      parts.push("The orchestrator dock is open on the task “" + s.orchTask.label + "”.");
    }
    // The buildings register itself (Hussain, 2 Nov 2026: "information for hoisted buildings and
    // ingested data is not available on the home page orchestrator chat"). The chat was told
    // only a count off the compliance register — no names, no IDs, nothing ingested, and
    // nothing at all until that register had loaded. Newest first, so a building hoisted a
    // minute ago is in it; cut at REGISTER_LINES and said to be cut, because the router must
    // never take a page's list for the register (agent_router, 29 Oct 2026).
    if (this.bldIsLive()) {
      const rows = this.bldData().slice().sort((a, b) => String(b.updatedAt || "").localeCompare(String(a.updatedAt || "")));
      const docsOf = (b) => (typeof (b.counts || {}).documents === "number" ? b.counts.documents : null);
      const line = (b) => {
        const facts = [b.code || b.buildingId ? "building ID " + (b.code || b.buildingId) : null,
          b.cc && b.cc !== "—" ? b.cc : null, typeof b.floors === "number" ? b.floors + " floors" : null].filter(Boolean);
        const d = docsOf(b);
        return b.name + (facts.length ? " (" + facts.join(", ") + ")" : "")
          + (d === null ? "" : d ? " — " + d + (d === 1 ? " document" : " documents") + " ingested" : " — no documents ingested");
      };
      const shown = rows.slice(0, REGISTER_LINES);
      parts.push("Buildings register (" + rows.length + (rows.length === 1 ? " building" : " buildings")
        + ", most recently hoisted or changed first): " + shown.map(line).join("; ")
        + (rows.length > shown.length ? "; and " + (rows.length - shown.length) + " more — the tools read the full register." : "."));
      const counted = rows.filter((b) => docsOf(b) !== null);
      if (counted.length) {
        const total = counted.reduce((q, b) => q + docsOf(b), 0);
        parts.push(total + (total === 1 ? " document" : " documents") + " ingested across the portfolio.");
      }
    }
    if (h.hero.buildings !== null) {
      // With the buildings register above, this line keeps only what it alone knows.
      parts.push((this.bldIsLive() ? "Compliance register: " : "Live register: " + h.hero.buildings + " buildings, ") +
        (ccOn ? h.hero.certificates + " certificates, " : "") + h.hero.vendors + " vendors" +
        (h.hero.countries.length ? " across " + h.hero.countries.join(", ") : "") + ".");
    }
    // The pending count and the score's gap as this instance shows them (queueModel is scoped).
    const pendingHere = ccOn ? h.pending : this.queueModel().count;
    if (pendingHere !== null && pendingHere !== undefined) parts.push(pendingHere + " items are pending in the approvals queue.");
    const gap = ccOn || !/certificat|complian|accreditat/i.test(String(h.score.gap || "")) ? h.score.gap : "";
    if (h.score.value !== null) parts.push("Hoist Score " + h.score.value + "/100 — " + h.score.band + (gap ? "; " + gap : "") + ".");
    if (!h.live && !this.ccIsLive()) parts.push("The operations backend is unreachable, so the page is showing seed data.");
    return parts.join(" ");
  },

  // "Run compliance scan" — the real A1 scan, then the register is re-read.
  //
  // This is a page action, not a conversation: it does not open the orchestrator dock.
  // Progress and the result are reported where the scan's effect is visible — the status
  // pill, the LAST RUN box and a toast — and every tile, the expiry runway and the pivots
  // are refreshed from the backend when it returns.
  async ccRunScan() {
    if (this.state.ccScanning) return;
    this.setState({ ccScanning: true, ccScanMsg: "" });
    this.flash("Compliance scan running — the register refreshes when it finishes.");
    // The UI's own action goes into the activity log as one turn: input now, output or error
    // when the scan returns, so it sits in the same trail as the server-side stages.
    const t0 = Date.now(); const turn = newTurn();
    deepAgentsApi.logActivity({ turn_id: turn, stage: "action", direction: "input", summary: "Run compliance scan", payload: { action: "scan", request: { scope: "all" } } });
    try {
      const res = await complianceApi.runScan({});
      deepAgentsApi.logActivity({ turn_id: turn, stage: "action", direction: "output", summary: "Compliance scan returned", latency_ms: Date.now() - t0, payload: { action: "scan", response: res } });
      const b = res && res.building_scanned, v = res && res.vendor_scanned;
      const n = (typeof b === "number" || typeof v === "number") ? (b || 0) + (v || 0) : null;
      const alerts = res && res.alerts_created;
      const blocks = res && res.blocks_set;

      // Re-read certificates, coverage and the country packs so the page matches what
      // the scan just wrote.
      await this.ccLoad();

      const msg = "Scan complete" +
        (n !== null ? " — " + n + " certificates evaluated (" + (b || 0) + " building, " + (v || 0) + " vendor)" : "") +
        (typeof alerts === "number" ? ", " + alerts + " alert" + (alerts === 1 ? "" : "s") + " raised" : "") +
        (typeof blocks === "number" && blocks ? ", " + blocks + " vendor block" + (blocks === 1 ? "" : "s") + " set" : "") +
        ". The register has been refreshed.";
      this.setState({ ccScanning: false, ccLastScan: new Date().toISOString(), ccScanMsg: msg });
      this.flash(msg);
    } catch (e) {
      deepAgentsApi.logActivity({ turn_id: turn, stage: "action", direction: "error", summary: "Compliance scan failed", ok: false, error: String((e && (e.rawMessage || e.message)) || e), latency_ms: Date.now() - t0, payload: { action: "scan" } });
      const msg = "The scan could not be run: " + ((e && e.message) || e) +
        ". Showing " + (this.ccIsLive() ? "the last loaded register" : "seed data") + ".";
      this.setState({ ccScanning: false, ccScanMsg: msg });
      this.flash(msg);
    }
  },

  // Actions for a certificate row. Live records add the two the backend can do now.
  ccCertActions(c) {
    const base = this.certActions(c);
    if (!c.id) return base;
    return base.concat(["Verify register", "Draft renewal email"]).filter((l, i, a) => a.indexOf(l) === i);
  },

  // Routes a certificate action to the compliance engine when the label has a true
  // endpoint behind it, and to the simulated orchestrator flow when it does not.
  // "Approve booking", "Extend deadline", "Change priority" and "Monitor" are booking /
  // workflow steps with no compliance-engine route, so they keep the existing behaviour
  // rather than being mapped onto an endpoint that means something else.
  ccRunCertAction(label, c, subject, vendorName) {
    const low = label.toLowerCase();
    if (c.id && /^verify register/.test(low)) return this.ccVerify(c, subject);
    if (c.id && /^draft renewal email/.test(low)) return this.ccRenewal(c, subject);
    if (c.code && /^change contractor/.test(low)) return this.ccContractors(c, subject);
    if (c.id && /^escalate/.test(low)) return this.ccEscalate(c, subject);
    if (/^request evidence from vendor/.test(low)) return this.ccVendorEvidence(c, subject);
    // Confirm finalises a draft. On an already-finalised record it would mean nothing,
    // so only a draft takes the live path.
    if (c.id && c.draft && /^acknowledge/.test(low)) return this.ccConfirmDraft(c, subject);
    return this.runAction(label, subject, vendorName);
  },

  async ccVerify(c, subject) {
    this.orch("Verify register", subject, [
      { a: "Orchestrator", t: "Intent: verify certificate against its register · " + c.nm },
      { a: "Planner", t: "Channel from the verification sources: public API → weekly dump → register bot → Verify-now link" },
      { a: "Worker", t: "Verifying the certificate" },
      { a: "Quality", t: "Verdict written to the certificate record; the register re-reads" }
    ]);
    const t0 = Date.now(); const turn = newTurn();
    deepAgentsApi.logActivity({ turn_id: turn, stage: "action", direction: "input", summary: "Verify register — " + c.nm + " — " + c.holder, payload: { action: "verify", certificate_id: c.id, certificate: { type: c.nm, code: c.code, holder: c.holder, number: c.number } } });
    try {
      const r = await complianceApi.verifyCertificate(c.id);
      deepAgentsApi.logActivity({ turn_id: turn, stage: "action", direction: "output", summary: "Verify register returned " + String((r && (r.status || r.verification_status)) || "?"), latency_ms: Date.now() - t0, payload: { action: "verify", certificate_id: c.id, response: r } });
      const st = (r && (r.status || r.verification_status || (r.verification || {}).status)) || (r && r.ok ? "checked" : "unknown");
      const ch = r && (r.channel || (r.verification || {}).channel);
      const url = r && (r.verify_url || r.verification_url || (r.verification || {}).verify_url);
      this.setState({ flow: null, flowDone: "Verification returned “" + String(st).replace(/_/g, " ") + "” for " + c.nm + " — " + c.holder + (ch ? " via " + String(ch).replace(/_/g, " ") : "") + "." + (url ? " Register: " + url : "") });
      this.ccLoad();
    } catch (e) {
      deepAgentsApi.logActivity({ turn_id: turn, stage: "action", direction: "error", summary: "Verify register failed", ok: false, error: String((e && (e.rawMessage || e.message)) || e), latency_ms: Date.now() - t0, payload: { action: "verify", certificate_id: c.id } });
      this.setState({ flow: null, flowDone: "Verification failed: " + ((e && e.message) || e) });
    }
  },

  // Check now, on a certificate the platform can look up itself. Says what the register
  // answered in its own words; nothing is rejected or blocked by it.
  async ccAutoCheck(c) {
    this.setState({ ccAutoId: c.id });
    try {
      const r = await complianceApi.verifyCertificate(c.id);
      if (!r || r.ok === false) throw new Error((r && r.error) || "the check did not run");
      const said = String((r.evidence && r.evidence.message) || "").replace(/[.\s]+$/, "");
      this.flash(c.nm + ": " + (said || "checked") + ".");
      await this.ccLoad();
    } catch (e) {
      this.flash("Not checked: " + ((e && e.message) || e));
    } finally {
      this.setState({ ccAutoId: null });
    }
  },

  // The register's link was clicked: put what it asks for on the clipboard, and open the form
  // that records the answer, so it is there when the person comes back from the other tab.
  // Another certificate's half-written result is left alone.
  ccCopyForRegister(c) {
    const s = this.state;
    if (!c || !c.verifyCopy) return Promise.resolve(false);
    const busyElsewhere = s.ccHvId && s.ccHvId !== c.id && (s.ccHvOutcome || String(s.ccHvNote || "").trim() || s.ccHvBusy);
    if (c.id && s.ccHvId !== c.id && !busyElsewhere) {
      this.setState({ ccHvId: c.id, ccHvOutcome: "", ccHvNote: "", ccHvError: "" });
    }
    return copyText(c.verifyCopy.text).then((ok) => {
      this.setState({ ccCopied: { id: c.id, ok: ok } });
      return ok;
    });
  },

  // A person opened the register and says what it showed. Validated here before the
  // network: a negative finding without a note is refused by the server, and a refusal after
  // the click reads as "saved" to someone who has already looked away.
  async ccHumanVerify(c) {
    const outcome = this.state.ccHvOutcome;
    const note = String(this.state.ccHvNote || "").trim();
    if (["confirmed", "not_found", "mismatch"].indexOf(outcome) < 0) {
      return this.setState({ ccHvError: "Pick what the register showed." });
    }
    if (outcome !== "confirmed" && !note) {
      return this.setState({ ccHvError: "Say what the register showed — a different company, a lapsed membership, no record." });
    }
    this.setState({ ccHvBusy: true, ccHvError: "" });
    try {
      const r = await complianceApi.recordHumanVerification(c.id, {
        outcome: outcome, note: note || null, register_url: c.verifyUrl || null,
        // The server names the checker from the signed-in account and ignores this; sent
        // for older servers, and from the account — never the sign-in form's email field.
        checked_by_label: (this.state.account && (this.state.account.email || this.state.account.full_name)) || null
      });
      if (!r || r.ok === false) throw new Error((r && r.error) || "not recorded");
      this.setState({ ccHvBusy: false, ccHvId: null, ccHvOutcome: "", ccHvNote: "" });
      this.flash("Recorded: " + c.nm + " — " + ({ confirmed: "confirmed on the register", not_found: "not on the register", mismatch: "register details differ" })[outcome] + ".");
      await this.ccLoad();
    } catch (e) {
      this.setState({ ccHvBusy: false, ccHvError: "Not recorded: " + ((e && e.message) || e) });
    }
  },

  // Download the certificate from Azure Blob through the service. Saved under the
  // uploader's filename; the object URL is revoked once the browser has taken it.
  async ccDownloadCert(c) {
    if (!c || !c.id || this.state.ccDlId) return;
    this.setState({ ccDlId: c.id });
    try {
      const f = await complianceApi.certificateFile(c.id);
      const url = URL.createObjectURL(f.blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = f.filename || (c.nm + ".pdf");
      document.body.appendChild(a);
      a.click();
      a.remove();
      setTimeout(() => URL.revokeObjectURL(url), 60000);
      this.setState({ ccDlId: null });
    } catch (e) {
      this.setState({ ccDlId: null });
      this.flash("Could not download " + c.nm + ": " + ((e && e.message) || e));
    }
  },

  async ccRenewal(c, subject) {
    this.orch("Draft renewal email", subject, [
      { a: "Orchestrator", t: "Intent: renewal email · " + c.nm + " — " + c.holder },
      { a: "Planner", t: "Alert ladder step for " + relDays(c.days, true) + " → responsible party, tone, deadline" },
      { a: "Worker", t: "Drafting the renewal email — drafted, not sent" },
      { a: "Quality", t: "Queued on the approvals card. Nothing leaves the platform until you send it." }
    ]);
    const t0 = Date.now(); const turn = newTurn();
    deepAgentsApi.logActivity({ turn_id: turn, stage: "action", direction: "input", summary: "Draft renewal email — " + c.nm + " — " + c.holder, payload: { action: "renewal_email", certificate_id: c.id, certificate: { type: c.nm, code: c.code, holder: c.holder, days: isFinite(c.days) ? c.days : null } } });
    try {
      const r = await complianceApi.draftRenewalEmail(c.id);
      deepAgentsApi.logActivity({ turn_id: turn, stage: "action", direction: r && r.ok === false ? "error" : "output", summary: (r && r.message) || "Renewal email drafted", ok: !(r && r.ok === false), latency_ms: Date.now() - t0, payload: { action: "renewal_email", certificate_id: c.id, response: r } });
      if (r && r.ok === false) throw new Error(r.error || "not drafted");
      const d = (r && r.email_draft) || {};
      this.setState({ flow: null, flowDone: (r && r.message) || "Renewal email drafted and queued for approval.", emTo: d.to || "", emSubject: d.subject || "", emBody: d.body || "" });
      this.ccLoad();
    } catch (e) {
      deepAgentsApi.logActivity({ turn_id: turn, stage: "action", direction: "error", summary: "Renewal email failed", ok: false, error: String((e && (e.rawMessage || e.message)) || e), latency_ms: Date.now() - t0, payload: { action: "renewal_email", certificate_id: c.id } });
      this.setState({ flow: null, flowDone: "Renewal email could not be drafted: " + ((e && e.message) || e) });
    }
  },

  // "Change contractor" — who else actually holds the accreditation this obligation needs.
  async ccContractors(c, subject) {
    this.orch("Change contractor", subject, [
      { a: "Orchestrator", t: "Intent: find an accredited alternative · " + c.nm },
      { a: "Planner", t: "Required accreditation is the certificate type on the record: " + c.code },
      { a: "Worker", t: "Recommending contractors — vendors holding the type, blocked vendors excluded" },
      { a: "Quality", t: "Accreditation currency is read from the register record, not from the vendor's own claim" }
    ]);
    try {
      const r = await complianceApi.recommendContractors(c.code, 5);
      const names = ((r && r.contractors) || []).map((v) => v.vendor_name || v.name).filter(Boolean);
      this.setState({
        flow: null,
        flowDone: names.length
          ? names.length + " accredited alternative" + (names.length === 1 ? "" : "s") + " for " + c.nm + " — " + names.join(", ") + "."
          : "No vendor on record holds " + c.nm + ", so there is no accredited alternative to put forward. Onboard a vendor with this accreditation, or ingest the certificate that proves an existing one holds it."
      });
    } catch (e) {
      this.setState({ flow: null, flowDone: "Contractor recommendation failed: " + ((e && e.message) || e) });
    }
  },

  // "Escalate" — records that the remedial work on this certificate is outstanding.
  // The engine accepts Open | In Progress | Closed; escalating reopens it.
  async ccEscalate(c, subject) {
    this.orch("Escalate", subject, [
      { a: "Orchestrator", t: "Intent: escalate the remedial position · " + c.nm + " — " + c.holder },
      { a: "Planner", t: "Remedial status on the certificate record moves to Open" },
      { a: "Worker", t: "Updating the remedial status" },
      { a: "Quality", t: "Written to the compliance audit trail with actor and timestamp; the register re-reads" }
    ]);
    try {
      const r = await complianceApi.setRemedialStatus(c.id, "Open");
      if (r && r.ok === false) throw new Error(r.error || "not updated");
      this.setState({ flow: null, flowDone: "Remedial status for " + c.nm + " — " + c.holder + " is now Open. The exposure stays on the register until a satisfactory certificate is ingested." });
      this.ccLoad();
    } catch (e) {
      this.setState({ flow: null, flowDone: "The remedial status could not be updated: " + ((e && e.message) || e) });
    }
  },

  // "Request evidence from vendor" — the engine assembles what is actually on file as the
  // auditable pack. The route answers a PDF, so this hands back the link rather than
  // parsing a body.
  async ccVendorEvidence(c, subject) {
    const scoped = !!c.vendorId;
    this.orch("Request evidence from vendor", subject, [
      { a: "Orchestrator", t: "Intent: evidence pack · " + (scoped ? c.holder : "whole portfolio") },
      { a: "Planner", t: "Certificates, verification verdicts and approvals for the scope, rendered as one bundle" },
      { a: "Worker", t: "Building the evidence pack" + (scoped ? " for this vendor" : "") + " (PDF)" },
      { a: "Quality", t: "The pack states what is on file and what is missing; nothing is asserted without a record behind it" }
    ]);
    try {
      const query = scoped ? { vendor_id: c.vendorId } : {};
      // The route answers application/pdf, so the bytes come back as a Blob and the
      // pack is handed to the browser. A URL in a status line is not a deliverable.
      const blob = await complianceApi.evidencePackBlob(query);
      const kb = Math.max(1, Math.round(blob.size / 1024));
      const objectUrl = URL.createObjectURL(blob);
      const name = "compliance-evidence-" +
        (scoped ? String(c.holder || "vendor").toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "") : "portfolio") +
        "-" + new Date().toISOString().slice(0, 10) + ".pdf";

      // Object URLs pin the blob in memory until revoked. Kept so the pack can be opened
      // from the draft rather than forced on the reader as a download.
      this._ccPack = { url: objectUrl, name: name, kb: kb };
      setTimeout(() => URL.revokeObjectURL(objectUrl), 600000);

      // Draft the request and hand it to the shell's own email panel — To is editable,
      // subject and body are pre-written, and nothing is sent until it is approved.
      // No vendor on the record means there is no named addressee — "Dear the
      // responsible vendor" is worse than a neutral salutation.
      const salutation = scoped ? "Dear " + c.holder + "," : "Dear Sir or Madam,";
      const expiry = c.exp && c.exp !== "—" ? c.exp : "the recorded expiry date";
      const lapsed = isFinite(c.days) && c.days < 0;
      const subject = "Evidence request — " + c.nm + (scoped ? " (" + c.holder + ")" : "");
      const body = [
        salutation,
        "",
        "Our compliance register shows the following certificate is " +
          (lapsed ? "lapsed" : "due for renewal") + " and we need current evidence for it:",
        "",
        "  Certificate:  " + c.nm,
        "  Held against: " + c.holder,
        "  Expiry:       " + expiry + (lapsed ? " (" + Math.abs(c.days) + " days ago)" : ""),
        c.number ? "  Reference:    " + c.number : null,
        "",
        "Please reply with the current certificate as a PDF. Until it is on record this " +
          "obligation stays open on the register and regulated work against it remains blocked.",
        "",
        "A compliance evidence pack covering what we currently hold" +
          (scoped ? " for you" : "") + " is attached for reference (" + kb + " KB).",
        "",
        "Regards,",
        "Compliance — Planum Technologies"
      ].filter((l) => l !== null).join("\n");

      this.setState({
        flow: "email",
        flowDone: "",
        emKind: "evidence",
        emCertId: c.id || null,
        emKicker: "Request evidence from vendor",
        emTo: "",
        emSubject: subject,
        emBody: body
      });
    } catch (e) {
      this.setState({ flow: null, flowDone: "The evidence pack could not be built: " + ((e && e.message) || e) });
    }
  },

  // "Acknowledge" on a draft — PM confirmation finalises the record and links the source
  // document to the vendor / site / asset it resolves to.
  async ccConfirmDraft(c, subject) {
    this.orch("Acknowledge", subject, [
      { a: "Orchestrator", t: "Intent: confirm the draft certificate · " + c.nm },
      { a: "Planner", t: "Clear the draft flag and link the source document to every target that resolves" },
      { a: "Worker", t: "Confirming the certificate" },
      { a: "Quality", t: "Confirmation is a deliberate act by a named PM — it is logged as one" }
    ]);
    try {
      const r = await complianceApi.confirmCertificate(c.id, {});
      if (r && r.ok === false) throw new Error(r.error || "not confirmed");
      const linked = (r && (r.linked || r.link_results)) || null;
      this.setState({
        flow: null,
        flowDone: c.nm + " — " + c.holder + " is confirmed and off the draft list." +
          (linked ? " Linked: " + (Array.isArray(linked) ? linked.join(", ") : Object.keys(linked).join(", ")) + "." : "")
      });
      this.ccLoad();
    } catch (e) {
      this.setState({ flow: null, flowDone: "The certificate could not be confirmed: " + ((e && e.message) || e) });
    }
  },

  // The ask bar on the compliance page, run against svc-deepagents instead of the seed
  // answer set. The orchestrator picks its own sub-agent, so the tool calls it actually
  // made are replayed as the chain — the answer and the route it took are both visible.
  //
  // Scope is passed as context so "which buildings put me at risk" means the scope the
  // page is showing, not the whole graph.
  //
  // opts.nextSteps — a requirement-matrix cell's next steps ({ text, choices, code }; compliance.js
  // ccCellAsk). They follow the answer as their own message, whatever the answer was: they come
  // from the register, not from the reply.
  async ccAsk(q, opts) {
    // One turn at a time on one session: a second question mid-answer would race the first
    // on the server. Stop the running one (or edit it) first.
    if (this.state.ccBusy) return this.flash("Still answering — stop it first, or wait for it to finish.");
    // Support answers some messages itself (logic/support.js): "I need support" opens it, a
    // request for a person opens the email to Plenum, and a message after a request was
    // resolved starts a new request. Before the context is read — it may be a support one now.
    if (typeof this.supIntercept === "function" && this.supIntercept(q)) return;
    // The answer may come back as OpenUI: fetch its renderer now, while the question is
    // answered, so nothing waits on it when the first words stream in.
    preloadOpenUI().catch(() => {});
    // With the scope bar's setting (logic/scope.js), so the answer is for that scope.
    const context = [this.chatContext(), typeof this.scopeForChat === "function" ? this.scopeForChat() : ""].filter(Boolean).join(" ");

    if (this.dockAnswers()) {
      // The console, vendors and buildings pages keep their side dock: the data stays in
      // view beside the answer. First question of a conversation opens the dock and titles
      // the session. Follow-ups append to the same transcript instead of restarting it.
      // A dock that is open on a task with a form in progress keeps that task's title too:
      // the question is asked beside the work, not instead of it.
      //
      // No scripted step chain is passed: the real route is reported per reply by the
      // "how this answer was produced" panel, and a narration of what the code was about
      // to do added nothing beside it.
      if (!this.state.orchOpen || (!(this.state.ccChat || []).length && !this.state.flow)) {
        this.orch(q, this.ctxLabel(), [], { record: false });
      }
      this.sessionEnsure(q);
    } else {
      // A space and the chat page: the conversation IS the page. The question makes (or
      // continues) the session record before the view changes, so the record carries the
      // page it was asked from; then the page opens with no dock, and whatever flow the dock
      // was showing is dropped with it.
      this.sessionEnsure(q);
      this.setState({ flow: null, flowDone: "" });
      this.openChat();
    }

    // Capture the staged attachments before the tray is cleared — the setState below
    // both clears it and records the names on the question bubble.
    const files = (this.state.ccFiles || []).slice();

    // The question lands in the transcript immediately; the reply streams in after. The
    // dock's flow panel (a form mid-entry, a draft) is left as it is — a question is not a
    // cancel; Cancel is.
    this.setState((p) => ({
      ccBusy: true,
      ccFiles: [],
      ccChat: (p.ccChat || []).concat([{ role: "you", text: q, files: files.map((f) => f.name) }])
    }));

    // A HELD DOCUMENT IS ANSWERED HERE, NOT BY THE ROUTER.
    //
    // The held-upload reply promises "reply with your reason and I will put it to the
    // check". On 21 Sep 2026 that reply went to the orchestrator, whose router read the
    // words "upload" and "file", sent it to the migration sub-agent, and answered "the file
    // cannot be found in the system". The case was never touched. Routing is what failed,
    // so this does not route: an open case takes the next message, unless it carries files
    // — a document is an ingest, not an explanation.
    if (this.ccCaseShouldAnswer(files.length > 0)) {
      const turn = await this.ccCaseAnswer(q);
      this.setState((p) => ({ ccBusy: false, ccChat: (p.ccChat || []).concat([turn]) }));
      return;
    }

    // "migrations" IS A REQUEST TO SEE THE LIST, NOT A QUESTION ABOUT ONE.
    //
    // Answered here for the same reason the held case is: there is nothing to judge, and
    // the answer is a list this browser can already read. mgIsListRequest matches the whole
    // message, so "why did that migration fail?" is untouched and goes to the orchestrator
    // like any other question. A message carrying files is never a list request — an
    // attachment is a job, not an enquiry.
    if (!files.length && mgIsListRequest(q)) {
      await this.mgAnswerList();
      this.setState({ ccBusy: false });
      return;
    }

    // HOISTING A BUILDING IS A FORM, NOT AN ANSWER.
    //
    // The record it writes needs a country, a use mix, a floor area in square metres and a
    // metering route; a model cannot invent those and must not guess them. Saying "hoist a
    // building" therefore opens the form here — under the sentence that asked for it —
    // rather than starting a conversation about what the building might be.
    // In Support the reader is asking HOW to do these, and the guide answers; the hoist form and
    // the schedule card below open only outside it (8 Oct 2026).
    const inSupport = typeof this.supIsOn === "function" && this.supIsOn();
    if (!files.length && !inSupport && bcIsHoistRequest(q)) {
      // The same affordance the Buildings page uses. HOIST_ROLES is not a permission —
      // the service authorises neither route — but opening a form here for an account
      // whose own screens omit it would have them fill in a record on the strength of
      // nothing. So the answer names who can instead.
      if (!this.renderVals().bcCanHoist) {
        this.setState((p) => ({
          ccBusy: false,
          ccChat: (p.ccChat || []).concat([{
            role: 'bot', isNote: true,
            text: 'Hoisting a building is an administrator action — adding one to the portfolio is company-wide, so it is not offered on a building-restricted account. An administrator can do it from Buildings, or here.'
          }])
        }));
        return;
      }
      this.bcOpenForm();
      this.setState({ ccBusy: false });
      return;
    }

    // SCHEDULING A JOB IS A CARD, NOT AN ANSWER.
    //
    // "Run an energy anomaly scan every hour" asks the platform to do something on a clock,
    // and the clock is the service's (engines/crons). The card opens under the sentence, ticked
    // from it; nothing goes to the orchestrator, which has no way to keep a cadence anyway.
    if (!files.length && !inSupport && isScheduleRequest(q)) {
      if (!['admin', 'superadmin'].includes(String(this.state.role || ''))) {
        this.setState((p) => ({
          ccBusy: false,
          ccChat: (p.ccChat || []).concat([{
            role: 'bot', isNote: true,
            text: "Scheduling a job is an administrator action — a job runs company-wide scans on the company's data. An administrator can schedule it here; the jobs already scheduled are on the Hoist Crons panel on Home."
          }])
        }));
        return;
      }
      this.cronOpenFromChat(q, { appendQuestion: false });
      this.setState({ ccBusy: false });
      return;
    }

    const t0 = Date.now();
    const next = (opts && opts.nextSteps) || null;
    const sid0 = this.state.sessionId;
    // The rail's clock. Stream events are bursty — without this the elapsed reading would
    // sit still through a long tool call and read as a hung run.
    clearInterval(this._ccTick);
    this.setState({ ccTick: 0, ccTraceIdx: null });
    this._ccTick = setInterval(() => this.setState({ ccTick: Math.round((Date.now() - t0) / 1000) }), 1000);
    // A live turn can be cancelled from the chat's stop button.
    const ctrl = (typeof AbortController !== "undefined") ? new AbortController() : null;
    this._ccAbort = ctrl;
    try {
      // run-stateful, NOT run. The compliance preflight that produces the structured
      // answer (compliance_response + compliance_pipeline) lives in
      // orchestrator._stateful_preflight_shortcut, which only the stateful path calls —
      // the stateless run() has no reference to it and returns prose only.
      // The thread id is the session record's id (sessionEnsure above), so the server keeps
      // its state under the same key this browser lists the conversation by.
      const sid = this.state.sessionId;
      // Files still go by POST — the streaming route takes no upload. Everything else
      // streams, so the pipeline steps and the answer's zones paint as they are produced
      // instead of appearing all at once when the turn ends.
      // The building this upload is being filed against, when the ingest panel set one.
      // Only sent with files: it is a filing instruction, not a property of the question.
      // A spreadsheet starts a migration: open it as soon as it exists, not when the reply
      // comes back from its first gate (logic/migration.js, mgDiscoverDuringUpload).
      const stopDiscovery = files.some(isSpreadsheet) ? this.mgDiscoverDuringUpload(sid) : () => {};
      let r;
      try {
      r = files.length
        ? await deepAgentsApi.runStatefulWithFiles(
            q, sid, context, files, ctrl && ctrl.signal, this.cbFilingBuildingId(),
            // A spreadsheet is a migration with human gates. Interactive: the run stops at
            // its first gate and the run opens in the transcript, instead of the
            // backend approving every gate on the reader's behalf.
            { interactiveMigration: files.some(isSpreadsheet),
              // Only meaningful alongside a spreadsheet, and only sent then.
              cmmsName: files.some(isSpreadsheet) ? cmmsName(this.state.mgCmms) : null })
        : await this.ccStreamTurn(q, context, ctrl);
      } finally {
        stopDiscovery();
      }

      // A held upload comes back with validation_cases; the composer answers it next.
      this.ccCaseFromTurn(r);
      const answer = (r && r.answer) || "";
      const calls = (r && r.tool_calls) || [];
      if (r && r.success === false) throw new Error(r.error || "the orchestrator returned no answer");
      // A turn can "succeed" while the engine it routed to failed — the answer is then a
      // bare JSON error. Say so, and say where it came from.
      // A turn whose attachment started a migration opens it here. The reply used to carry
      // a link to a page; the page is gone, and the gates belong under the answer that
      // produced them.
      const startedRuns = (r && Array.isArray(r.ingested_migration_ids)) ? r.ingested_migration_ids.filter(Boolean).map(String) : [];

      const engineError = errorFromAnswer(answer);
      if (engineError) {
        const via = calls.map((t) => t.tool).filter(Boolean).filter((t, j, a) => a.indexOf(t) === j);
        throw Object.assign(new Error(engineError + (via.length ? " — returned by " + via.join(", ") : "")), { engine: true });
      }
      // A turn that filed documents (or started a migration) changed what the buildings register
      // counts: it is read again, so Buildings and the next question see it (buildingsLive.js).
      if ((files.length || startedRuns.length) && typeof this.bldAfterChange === "function") this.bldAfterChange();

      // Structured payload when the compliance preflight answered; null otherwise,
      // in which case the reply falls back to rendering the markdown answer.
      // A turn cut short (_partial) has cards only when its zones or steps had streamed: an
      // engine's draft alone is Markdown, and an empty card panel built round it was badged
      // Compliance and hid the draft behind "returned an empty answer" (27 Oct 2026).
      const partialCards = !!(r && r._partial && (Object.keys(r._partial.zones || {}).length || (r._partial.steps || []).length));
      const rich = extractComplianceAnswer(calls) || (partialCards ? {
        narrative: r._partial.zones.narrative || "",
        sections: r._partial.zones.sections || [], groups: r._partial.zones.groups || [],
        kpis: r._partial.zones.kpis || [], actions: r._partial.zones.actions || [],
        insights: r._partial.zones.insights || [], certificates: r._partial.zones.certificates || [],
        pending: r._partial.zones.pending || [], offers: r._partial.zones.offers || [],
        validation: null, steps: r._partial.steps || [], cost: null
      } : null);
      this.setState((p) => ({
        ccBusy: false,
        ccChat: (p.ccChat || []).concat([{
          role: "bot",
          // This message's own id, for as long as it exists: the answer's layout arrives after
          // it (ccStreamTurn) and is applied by this id, in whichever session it sits by then.
          mid: (r && r._mid) || newMessageId(),
          // No words but cards: the cards are the answer, and a placeholder sentence would be
          // drawn above them as if it were one. A socket that closed before anything arrived
          // says so; "returned an empty answer" is only for an answer that really was empty.
          text: answer || (richHasCards(rich) ? ""
            : r && r._partial ? "The connection closed before the orchestrator answered."
            : "The orchestrator returned an empty answer."),
          // Cut short before the completion (ccStreamTurn): Stop, or a dropped socket, after the
          // answer had started to arrive. What arrived is the answer, said to be unfinished.
          ...(r && r.stopped ? { stopped: true } : {}),
          ...(r && r.incomplete ? { incomplete: true } : {}),
          // Runs this turn's attachments started. The bubble still names them — an older
          // turn's run is reopened from it — and the newest opens in the card below.
          migrations: startedRuns,
          // Option cards the reply offers ("I want to migrate my data" -> three ways in).
          choices: (r && Array.isArray(r.choices)) ? r.choices : [],
          // Named tools behind this reply, so the route is visible per message.
          calls: callNames(calls),
          // The answer as the orchestrator drew it (OpenUI), beside its Markdown `text`.
          view: extractOpenUIView(calls),
          // Watched as it was written: the finished answer takes the draft's place without
          // entering again.
          live: !!(r && r._streamed),
          interrupted: !!(r && r.interrupted),
          // A cell's own next steps replace the reply's buttons for the same certificate.
          rich: next ? withoutCellDuplicates(rich, next.choices, next.code) : rich,
          // The run's sequence of thoughts, kept per turn so the trace rail can show an
          // older answer's route. Empty on the POST path, which reports no events.
          trace: (r && r._trace) || [],
          // The run in the trace store, so the rail can load its queries and offer corrections.
          turnId: (r && r.turn_id) || null,
          ms: Date.now() - t0
        }])
      }));
      if (r && r.turn_id && typeof this.crLoadRun === 'function') setTimeout(() => this.crLoadRun(r.turn_id), 800);
      // A run this turn started opens under the answer, at whichever gate it stopped on.
      // Opened after the turn lands so the card is below the reply, not above. The first of
      // several, and never switching away from one the card already shows: the discovery poll
      // (migration.js mgDiscoverDuringUpload) usually opened it mid-upload, and re-opening —
      // or opening a second file's run over it — would drop a half-answered gate.
      if (startedRuns.length && !startedRuns.includes(this.state.mgId)) this.mgOpen(startedRuns[0]);
    } catch (e) {
      const msg = (e && e.message) || String(e);
      if (e && e.cancelled) {
        this.setState((p) => ({
          ccBusy: false,
          ccChat: (p.ccChat || []).concat([{ role: "bot", stopped: true, text: "Stopped before the orchestrator answered." }])
        }));
        return;
      }
      // A dead upstream reaches here either as a gateway 5xx or as a raw connect error,
      // depending on whether the gateway or the browser gave up first.
      //
      // A TIMEOUT IS NOT THAT, and used to be counted as one. On 17 Sep 2026 an ingest ran
      // past the browser's 180s budget while the service was up and answering — the header
      // beside the transcript read "Connected · 172 tools" — and the reader was told to
      // start a running service and check its LLM key. The two need different advice: a
      // dead upstream did nothing, whereas a timeout may still be finishing on the server,
      // which makes "upload it again" the one genuinely harmful next step.
      // Plain words first, the server's message as a detail line, Retry where it is safe.
      const err = answerErrorText(e, msg);
      const unreachable = err.unreachable;
      this.setState((p) => ({
        ccBusy: false,
        ccChat: (p.ccChat || []).concat([{
          role: "bot",
          error: true,
          // Whether the upstream did NOTHING is the one thing a caller may safely retry on.
          // A timeout must never be retried automatically: the run may still be completing
          // server-side, and a second upload would be a second migration.
          unreachable: unreachable,
          // The message is the server's or the engine's own, and can name the platform's parts.
          text: err.text,
          detail: err.detail,
          // Asked again as a follow-up in this conversation (renderVals `retry`).
          // Not for a message that carried files: they are not kept, and a retry without them
          // would answer a different question.
          retryQ: err.retry && !files.length && typeof q === "string" && q.trim() ? q : null
        }])
      }));
    } finally {
      clearInterval(this._ccTick);
      this._ccTick = null;
      if (this._ccAbort === ctrl) this._ccAbort = null;
      traceBeacon(beaconOf(this.state, q, sid0, t0)); // Trace Lab, off unless VITE_TRACE_LAB=1: what the browser saw
      // Only into the conversation that asked — not one started while this answer ran.
      if (next && next.choices.length && this.state.sessionId === sid0) {
        this.setState((p) => ({ ccChat: (p.ccChat || []).concat([{ role: "bot", text: next.text, choices: next.choices }]) }));
      }
    }
  },

  // One streamed turn. Resolves with the same payload shape the POST returns, so the
  // caller does not care which transport was used. Partial state is written into the
  // live placeholder message as events arrive; if the socket cannot open at all, this
  // falls back to the plain POST so a failed upgrade never costs the answer.
  //
  // AFTER THE ANSWER, ITS LAYOUT (27 Oct 2026). The turn resolves at workflow_completed, as it
  // always did: the answer shows and the composer unlocks. The socket is no longer closed there.
  // When the server lays the answer out (agents/answer_presenter.py) it sends a `reasoning`
  // {label: 'Layout'} and then one `answer_view` {view, cost} on the same socket, and closes it.
  // The answer used to wait up to 40 s for that layout, and a Stop in the wait threw the finished
  // answer away. Now the wait is after it: a quiet "Laying out…" cue on the finished message
  // (state.ccLayout, by the message's id — never stored on the record, so a reload never shows a
  // cue nothing will clear), and the view and cost are applied to THAT message by its id
  // (ccApplyAnswerView), wherever the reader has gone since. The cue goes on answer_view, on the
  // socket's close, on an error, on a Stop, or after LAYOUT_WAIT_MS.
  //
  // CUT SHORT BEFORE THE ANSWER. A Stop, or a socket that closes, after the answer had begun to
  // stream keeps what arrived as the answer, marked stopped/incomplete, with the tools seen so far
  // (they name the engine). It used to read "Stopped before the orchestrator answered." or "The
  // orchestrator returned an empty answer." under a draft the reader had just watched being
  // written. With nothing written yet, a Stop is still "Stopped before the orchestrator answered."
  ccStreamTurn(q, context, ctrl) {
    return new Promise((resolve, reject) => {
      const sid = this.state.sessionId;
      // The finished message's id, chosen now so the layout that follows the completion can find
      // the message it belongs to (ccAsk stamps it as `mid`).
      const mid = newMessageId();
      let opened = false;
      let done = false;
      // After the completion: true while the socket is kept for the layout, false once it is let go.
      let layoutOpen = false;
      let layoutTimer = null;
      // `answer` is the draft: the engine's words as it writes them (answer_delta events),
      // shown where the narrative goes until a zone or the completion replaces it. Compliance
      // never sends deltas — its analyst's zones stream instead — so for it this stays empty.
      const partial = { steps: [], zones: {}, reasoning: "", trace: [], answer: "" };
      const t0 = Date.now();

      // The trace is the run's sequence of thoughts, kept in arrival order so the rail can
      // replay it. Previously reasoning and tool_started were flattened onto one string and
      // tool_completed / agent_switch were dropped, which left nothing to render but the
      // latest line. Each entry keeps its own clock so a slow stage is visible as a slow one.
      const push = (e) => { partial.trace.push(Object.assign({ at: Date.now() - t0 }, e)); };
      // The tools a turn cut short had run, as the completion would have listed them: the label
      // and the space are read off these (domainOf), so a stopped energy draft is still Energy.
      // A tool's name does not always say its engine (get_building_cost_drivers is energy's), so
      // the engine its events named is added the way the completion adds it, as the
      // phase2_engine wrapper domainOf trusts first.
      const toolsSeen = () => {
        const tools = partial.trace.filter((e) => e.kind === "tool" && e.tool);
        const names = tools.map((e) => e.tool);
        const engine = tools.map((e) => e.domain).filter((x) => x && x !== "orchestrator" && x !== "meta").pop();
        if (engine) names.push("phase2_engine:" + engine);
        return names.filter((t, i, a) => a.indexOf(t) === i).map((t) => ({ tool: t }));
      };
      // A turn cut short with words on screen: those words are its answer, said to be unfinished.
      // A general-loop draft is its OpenUI program: kept as the view it was being drawn as, with
      // its words (not its code) as the text that is shown without the view and saved (28 Oct 2026:
      // a Stop mid-program showed and saved "root = Answer([h, k]) …").
      const keepDraft = (extra) => {
        const { lead, program } = splitProgram(partial.answer);
        const drawn = program ? {
          answer: [lead, plainTextOf(program)].filter(Boolean).join('\n\n'),
          tool_calls: toolsSeen().concat([{ tool: 'openui_view', input: {}, output: { v: 1, lang: program } }])
        } : {};
        resolve(Object.assign({
          session_id: sid, answer: partial.answer, tool_calls: toolsSeen(), success: true, incomplete: true,
          _trace: partial.trace.slice(), _streamed: true, _mid: mid
        }, drawn, extra || {}));
      };

      // The layout wait is over, however it ended: the cue goes and the socket is let go. Safe to
      // call more than once, and a no-op unless the completion kept the socket.
      const endLayout = () => {
        if (!layoutOpen) return;
        layoutOpen = false;
        clearTimeout(layoutTimer);
        if (this._ccLayouts) this._ccLayouts.delete(mid);
        this.ccLayoutCue(mid, false);
        handle.close();
      };
      // What arrives after the completion. Only the layout is read: nothing after the answer may
      // paint a live turn back, or touch the answer's words.
      const afterDone = (d) => {
        if (!layoutOpen) return;
        if (d.type === "reasoning" && d.label === "Layout") { this.ccLayoutCue(mid, true); return; }
        if (d.type === "answer_view") { this.ccApplyAnswerView(sid, mid, d); endLayout(); }
      };

      // Everything the stream has produced so far, in the shape ComplianceAnswer reads.
      const paint = () => {
        const z = partial.zones;
        this.setState({
          ccStream: {
            steps: partial.steps.slice(),
            reasoning: partial.reasoning,
            trace: partial.trace.slice(),
            rich: {
              narrative: z.narrative || partial.answer || "",
              sections: z.sections || [], groups: z.groups || [], kpis: z.kpis || [],
              actions: z.actions || [], insights: z.insights || [],
              certificates: z.certificates || [], pending: z.pending || [],
              offers: z.offers || [], validation: z.validation || null,
              steps: partial.steps.slice(), cost: null
            }
          }
        });
      };
      // The answer's words arrive a few characters at a time; they paint once a frame
      // (logic/framePainter.js), not once a delta. Steps, tools and zones still paint at once.
      const painter = createFramePainter(paint);

      const handle = deepAgentsApi.stream(sid, q, context, {
        onOpen: () => { opened = true; },
        onEvent: (d) => {
          if (done) { afterDone(d); return; }
          // The answer arriving as it is written — energy, maintenance, vendors and the
          // general loop send these; compliance streams zones instead. Appended, painted,
          // not traced: a trace entry per token would bury the run rail under the prose.
          if (d.type === "answer_delta") {
            if (typeof d.text === "string" && d.text) { partial.answer += d.text; painter.request(); }
            return;
          }
          if (d.type === "compliance_step" && d.step) {
            partial.steps.push(d.step);
            push({ kind: "step", step: d.step });
            paint();
            return;
          }
          if (d.type === "compliance_zone" && d.zone) { partial.zones[d.zone] = d.data; paint(); return; }
          if (d.type === "reasoning") {
            // A reason that already ends in a full stop, joined to a sentence that adds one,
            // read "lifecycle data.. Answering" (17 Nov 2026). Collapse exactly two dots.
            const text = tidyNote(d.text);
            partial.reasoning = (d.label ? d.label + " — " : "") + text;
            push({ kind: "reason", label: d.label || "Thinking", text: text, domain: d.domain || "" });
            paint();
            return;
          }
          if (d.type === "tool_started" && d.tool) {
            partial.reasoning = "Running " + d.tool + "…";
            push({ kind: "tool", tool: d.tool, domain: d.domain || "", running: true });
            paint();
            return;
          }
          if (d.type === "tool_completed" && d.tool) {
            // Close the newest open call for this tool rather than appending a second row,
            // so a tool that runs twice still reads as two calls and not four.
            for (let i = partial.trace.length - 1; i >= 0; i -= 1) {
              const e = partial.trace[i];
              if (e.kind === "tool" && e.tool === d.tool && e.running) { e.running = false; e.ranMs = (Date.now() - t0) - e.at; break; }
            }
            paint();
            return;
          }
          if (d.type === "agent_switch" && d.to_domain) {
            push({ kind: "switch", from: d.from_domain || "", to: d.to_domain });
            paint();
            return;
          }
        },
        onDone: (d) => {
          done = true;
          painter.cancel();
          this.setState({ ccStream: null });
          // The completion keeps the socket: the answer's layout may follow on it (see above).
          // The server closes it when it has nothing more to send, which ends the wait at once
          // for an answer it does not lay out. A gate stops the run; nothing follows it.
          if (d && d.type === "workflow_completed") {
            layoutOpen = true;
            (this._ccLayouts || (this._ccLayouts = new Map())).set(mid, endLayout);
            layoutTimer = setTimeout(endLayout, this._ccLayoutWaitMs || LAYOUT_WAIT_MS);
          } else {
            handle.close();
          }
          // Carry the trace out with the answer so the finished turn keeps its own run
          // record — the rail can then replay any past turn, not just the live one.
          // _streamed: the reader watched this answer being written, so it replaces the draft
          // in place rather than entering again.
          resolve(Object.assign({}, d, { _trace: partial.trace.slice(), _streamed: partial.answer.length > 0, _mid: mid }));
        },
        onError: (e) => {
          // After the completion an error can only be the layout's: it ends the wait, and the
          // answer stands.
          if (done) { endLayout(); return; }
          done = true;
          painter.cancel();
          this.setState({ ccStream: null });
          // Never opened → the upgrade was refused somewhere in the chain. Take the
          // non-streaming path rather than failing the question.
          if (!opened) {
            deepAgentsApi.runStateful(q, sid, context, ctrl && ctrl.signal).then(resolve, reject);
            return;
          }
          reject(e);
        },
        onClose: () => {
          if (done) return;
          done = true;
          painter.cancel();
          this.setState({ ccStream: null });
          if (!opened) {
            deepAgentsApi.runStateful(q, sid, context, ctrl && ctrl.signal).then(resolve, reject);
            return;
          }
          // Closed after opening but before completing — treat what arrived as the answer: the
          // draft the reader watched, or the zones that streamed (ccAsk draws those as cards).
          // Either way it is marked unfinished; with nothing at all, ccAsk says the connection
          // closed. Never "returned an empty answer" over words that were on screen.
          const zones = Object.keys(partial.zones).length > 0;
          if (partial.answer) { keepDraft({ _partial: partial }); return; }
          resolve({ session_id: sid, answer: "", tool_calls: toolsSeen(), success: true, incomplete: zones, _partial: partial, _trace: partial.trace.slice(), _mid: mid });
        },
        // The socket's close, whenever it comes. Before the completion onClose has dealt with it;
        // after, it is the end of the layout wait.
        onEnd: () => { if (done) endLayout(); }
      });

      // The stop button closes the socket.
      if (ctrl && ctrl.signal) {
        ctrl.signal.addEventListener("abort", () => {
          // After the completion a Stop only lets the layout go: the answer is finished and is
          // never removed or replaced by it.
          if (done) { endLayout(); return; }
          done = true;
          handle.close();
          painter.cancel();
          this.setState({ ccStream: null });
          if (partial.answer) { keepDraft({ stopped: true }); return; }
          const err = new Error("cancelled");
          err.cancelled = true;
          reject(err);
        });
      }
    });
  },

  // The action buttons the analysis offers against a certificate. `kind` is the
  // instruction, so the mapping is a lookup rather than matching on the label text.
  //
  // Results land in the transcript as a note. These deliberately do NOT call orch() —
  // that would retitle the dock and replace the conversation with a step chain, the same
  // way the compliance scan used to.
  //
  // NOTE: verify_now and confirm_draft WRITE to the register:
  //   POST /certificates/{id}/verify   records a verification verdict
  //   POST /certificates/{id}/confirm  finalises a draft and links its document
  // renewal_email only drafts — nothing is sent until the email panel is approved. The draft
  // route does write one row, though: the compliance service queues the draft on the Approvals
  // card (approvals_queue_items) every time it is called.
  //
  // `opts.at` is the transcript index of the answer whose button this is: on the chat page the
  // draft is drawn under that answer (renderVals emChatPlace). 28 Oct 2026: the chat page drew
  // no email card, so the draft was made and queued and then never shown; and every further
  // click queued another Approvals item. A certificate's draft is now made once per session
  // (ccOfferDrafts): a second click opens the same draft again and asks the service for nothing.
  async ccRunOffer(offer, opts) {
    if (!offer || !offer.kind) return;
    const at = opts && Number.isInteger(opts.at) ? opts.at : null;
    // A certificate type missing from the register: "Attach certificate" opens the ingest card for
    // it, filed against the building when the offer names one. It used to do nothing (it carries
    // no cert_id), silently.
    if (offer.kind === "attach_certificate") {
      const type = offer.cert_name || offer.certificate_type_code || "certificate";
      return this.ccUploadMissing(type, offer.owner_kind === "building" ? (offer.owner || "") : "", { keepChat: true });
    }
    if (!offer.cert_id) return;
    const key = offer.cert_id + ":" + offer.kind;
    if ((this.state.ccOfferBusy || {})[key]) return;

    const reg = this.ccData();
    const cert = ((reg && reg.certs) || []).find((c) => c.id === offer.cert_id) || null;
    const name = (cert && cert.nm) || offer.cert_name || "this certificate";
    const holder = (cert && cert.holder) || offer.owner || "";
    const who = holder ? name + " — " + holder : name;

    // ccOfferFailed marks an offer whose last run failed, so its button says so and offers the
    // retry (28 Oct 2026: a failed draft left the button looking untouched, the reason only in a
    // note further down). Pressing it again clears the mark.
    const mark = (on) => this.setState((p) => {
      const b = Object.assign({}, p.ccOfferBusy || {});
      if (on) b[key] = true; else delete b[key];
      const f = Object.assign({}, p.ccOfferFailed || {});
      if (on) delete f[key];
      return { ccOfferBusy: b, ccOfferFailed: f };
    });
    const note = (text, isError) => {
      mark(false);
      this.setState((p) => Object.assign({ ccChat: (p.ccChat || []).concat([{ role: "bot", note: true, error: !!isError, text: text }]) },
        isError ? { ccOfferFailed: Object.assign({}, p.ccOfferFailed || {}, { [key]: true }) } : {}));
    };

    // Hand a renewal draft to the shell's email card (the dock's, or the chat page's under this
    // answer) so the address is editable and nothing leaves the platform until it is approved.
    // This opens a draft without starting a task (see above), so a Decision-queue draft still open
    // in the dock has its item and wording cleared here. The draft's own Approvals item, when the
    // service made one, goes with it instead: Approve & send is recorded on that item, so the
    // Decision queue does not offer the same email again. A stale outcome line from an earlier
    // send, and an earlier draft's "already sent" note, are cleared; the history check runs again.
    const openDraft = (d, extra) => {
      this.setState((p) => {
        const b = Object.assign({}, p.ccOfferBusy || {});
        delete b[key];
        return Object.assign({
          ccOfferBusy: b,
          flow: "email", flowDone: "",
          emKind: "renewal",
          emCertId: offer.cert_id,
          emKicker: "Draft renewal email",
          emTo: d.to || "",
          emSubject: d.subject || ("Renewal required — " + name),
          emBody: d.body || "",
          emQueueItemId: d.queueItemId || null, emSentLabel: "", emSentNote: "", emSample: false,
          emPrev: null, emOrig: null, emReminder: false, emReceipt: null,
          // The certificate whose draft is addressed to the default PM address because the service
          // found no vendor contact (to_is_fallback): the card says so (renderVals em.toFallback).
          emToFallback: d.toFallback ? offer.cert_id : "",
          emAt: at !== null ? { i: at, kind: "renewal", cert: offer.cert_id } : null
        }, extra ? extra(p) : {});
      }, () => { if (typeof this.emCheckHistory === "function") this.emCheckHistory(); });
    };

    if (offer.kind === "renewal_email") {
      // The send in flight closes the card when it lands, which would take this draft with it.
      if (this.state.emSending) { if (typeof this.flash === "function") this.flash("An email is still sending — draft this one once it has gone."); return; }
      const made = (this.state.ccOfferDrafts || {})[key];
      if (made) return openDraft(made);
    }

    mark(true);
    try {
      if (offer.kind === "renewal_email") {
        const r = await complianceApi.draftRenewalEmail(offer.cert_id);
        if (r && r.ok === false) throw new Error(r.error || "not drafted");
        const d = (r && r.email_draft) || {};
        // The route (28 Oct 2026) also says whether it handed back an Approvals item that was already
        // pending for this certificate (`reused`) instead of queueing another, and whether `to` is
        // the default PM address because no vendor contact was found (`to_is_fallback`).
        const made = { to: d.to || "", subject: d.subject || "", body: d.body || "", queueItemId: (r && r.queue_item_id) || null,
          reused: !!(r && r.reused), toFallback: !!(r && r.to_is_fallback) };
        const onCard = !made.queueItemId ? "" : made.reused ? " — it was already on the Approvals card, so nothing new was added" : " and added to the Approvals card";
        // One render for the card, the note and the remembered draft, so the chat page brings the
        // card into view after the note has landed, not before it (screens/Chat.jsx).
        openDraft(made, (p) => ({
          ccOfferDrafts: Object.assign({}, p.ccOfferDrafts || {}, { [key]: made }),
          ccChat: (p.ccChat || []).concat([{ role: "bot", note: true, error: false,
            text: "Renewal email drafted for " + who + onCard + "." + (made.toFallback ? " No vendor contact was found, so it is addressed to the default PM address." : "") + " Check the address, then press Approve & send." }])
        }));
        return;
      }

      if (offer.kind === "verify_now") {
        const r = await complianceApi.verifyCertificate(offer.cert_id);
        const st = (r && (r.status || r.verification_status || (r.verification || {}).status)) || (r && r.ok ? "checked" : "unknown");
        const ch = r && (r.channel || (r.verification || {}).channel);
        const url = r && (r.verify_url || r.verification_url || (r.verification || {}).verify_url);
        note("Verification for " + who + " returned “" + String(st).replace(/_/g, " ") + "”" +
          (ch ? " via " + String(ch).replace(/_/g, " ") : "") + "." + (url ? " Register: " + url : ""));
        this.setState((p) => ({ ccOfferDone: Object.assign({}, p.ccOfferDone || {}, { [key]: true }) }));
        this.ccLoad();
        return;
      }

      if (offer.kind === "confirm_draft") {
        const r = await complianceApi.confirmCertificate(offer.cert_id, {});
        if (r && r.ok === false) throw new Error(r.error || "not confirmed");
        const linked = (r && (r.linked || r.link_results)) || null;
        note(who + " is confirmed and off the draft list." +
          (linked ? " Linked: " + (Array.isArray(linked) ? linked.join(", ") : Object.keys(linked).join(", ")) + "." : ""));
        this.setState((p) => ({ ccOfferDone: Object.assign({}, p.ccOfferDone || {}, { [key]: true }) }));
        this.ccLoad();
        return;
      }

      note("No action is wired for “" + (offer.label || offer.kind) + "”.", true);
    } catch (e) {
      note("Could not complete “" + (offer.label || offer.kind) + "” for " + who + ": " + ((e && e.message) || e), true);
    }
  },

  // Inline question editing, in place in the transcript: the bubble becomes a box with
  // the text, a Cancel and a Run again. Running it again asks the edited question at the END
  // of the conversation, where a re-run goes (corrections.rerunTranscript): the original
  // question, its answer and every turn after it stay where they were (2 Nov 2026 - it used to
  // cut the transcript at the edit, taking the later turns with it, and the shorter transcript
  // never re-engaged the scroll follow).
  ccEditStart(i) {
    const m = (this.state.ccChat || [])[i];
    if (!m || m.role !== "you") return;
    if (this._ccAbort) this._ccAbort.abort();
    this.setState({ ccEditIdx: i, ccEditText: m.text });
  },
  ccEditSet(v) { this.setState({ ccEditText: v }); },
  ccEditCancel() { this.setState({ ccEditIdx: null, ccEditText: "" }); },
  ccEditRun() {
    const i = this.state.ccEditIdx;
    const q = String(this.state.ccEditText || "").trim();
    if (i === null || i === undefined || !q) return;
    this.setState({ ccEditIdx: null, ccEditText: "" });
    // Let the closed edit box land before the new turn appends to the transcript.
    setTimeout(() => this.ccAsk(q), 0);
  },

  // Open the chat without asking anything — pressing Ask on an empty bar should get you
  // into the conversation, not a toast telling you off. On the console that is the dock;
  // everywhere else it is the chat page.
  ccOpenChat() {
    if (this.dockAnswers()) this.setState({ orchOpen: true });
    else this.openChat();
    if (typeof document === "undefined") return;
    // Focus whichever composer has mounted — at once, and again on the next frame for one the
    // render is still mounting. It used to wait 80 ms, and a reader who clicked Ask and started
    // typing straight away lost the first letters to the page ("hich vendors…", 27 Oct 2026).
    // The dock's composer also takes focus itself as it mounts (autoFocus, OrchestratorDock.jsx).
    const focus = () => {
      if (typeof document === "undefined") return;
      const el = document.getElementById("chat-composer") || document.getElementById("orch-composer");
      if (el && document.activeElement !== el) el.focus();
    };
    focus();
    if (typeof requestAnimationFrame === "function") requestAnimationFrame(focus);
    else setTimeout(focus, 0);
  },

  // Composer submit, shared by the send button and the Enter key. While a turn is running
  // the draft stays in the box: the button is Stop, and Enter says so.
  orchSubmitNow() {
    const staged = this.state.ccFiles || [];
    // Nothing typed, but a spreadsheet staged: send starts its migration. A CMMS export is
    // not a question waiting for a sentence to go with it — the gates are the conversation.
    const typed = String(this.state.orchQuery || "").trim();
    if (!typed && staged.some(isSpreadsheet)) return this.mgStartFromChat();
    // Nothing typed, but a document staged: the attachment is the instruction, exactly as
    // on the Home bar. Without this an empty send with a PDF or photo did nothing, so every
    // document after the first sat in the tray with a send button that did not send.
    // An empty send with nothing staged is still nothing.
    const q = typed || (staged.length ? INGEST_ASK : "");
    if (!q) return;
    if (this.state.ccBusy) return this.flash("Still answering — stop it first, or wait for it to finish.");
    this.setState({ orchQuery: "" });
    this.askScoped(q);
  },

  // Stop button — abandons the turn in flight. The orchestrator keeps working server
  // side; this only stops the console waiting for it.
  // With no turn running, a Stop can only mean the layouts still being waited for (27 Oct 2026):
  // they are let go and every answer stays exactly as it is drawn. A Stop on a follow-up stops
  // the follow-up alone — an earlier answer's layout is not the reader's to lose by it.
  ccStop() {
    if (this._ccAbort) this._ccAbort.abort();
    else this.ccLayoutStopAll();
  },

  // Every answer still waiting for its layout stops waiting (ccStreamTurn's endLayout).
  ccLayoutStopAll() {
    const all = this._ccLayouts ? Array.from(this._ccLayouts.values()) : [];
    all.forEach((end) => end());
  },

  // The "Laying out…" cue on one finished message, by its id. Kept off the message (state, not the
  // record): a cue saved into a session would come back after a reload with nothing to clear it.
  ccLayoutCue(mid, on) {
    if (!mid) return;
    this.setState((p) => {
      const cur = p.ccLayout || {};
      if (!!cur[mid] === !!on) return {};
      const next = Object.assign({}, cur);
      if (on) next[mid] = true; else delete next[mid];
      return { ccLayout: next };
    });
  },

  // An `answer_view` {view, cost} applied to the message it belongs to: `sid` is the session the
  // question was asked in and `mid` the message's id. On screen when that session still is, so
  // the view swaps in where the reader is looking (and sessionSync keeps it on the record);
  // otherwise straight onto the session's record, so reopening it draws the answer laid out. A
  // record whose transcript was shed has nothing here to change — the server stored the view on
  // the turn (chat_threads.record_view), and hydrating it brings the view back.
  ccApplyAnswerView(sid, mid, d) {
    const view = viewFromEvent(d && d.view);
    const cost = d && d.cost && typeof d.cost === "object" && !Array.isArray(d.cost) ? d.cost : null;
    if (!sid || !mid || (!view && !cost)) return;
    const apply = (list) => {
      if (!(list || []).some((m) => m && m.mid === mid)) return null;
      return list.map((m) => (m && m.mid === mid ? withAnswerView(m, view, cost) : m));
    };
    this.setState((p) => {
      if (p.sessionId === sid) {
        const chat = apply(p.ccChat);
        if (chat) return { ccChat: chat };
      }
      const list = p.sessions || [];
      const i = list.findIndex((x) => x && x.id === sid);
      const turns = i < 0 ? null : apply(list[i].turns);
      if (!turns) return {};
      const next = list.slice();
      next[i] = Object.assign({}, list[i], { turns: turns });
      return { sessions: next };
    });
  },

  // Edit a question already asked: it and everything after it leave the transcript and
  // the text goes back into the composer, so the thread can be taken a different way.
  ccEditQuestion(i) {
    // Editing mid-flight means abandoning the answer being written for the old wording.
    if (this._ccAbort) this._ccAbort.abort();
    this.setState((p) => {
      const chat = (p.ccChat || []);
      const m = chat[i];
      if (!m || m.role !== "you") return {};
      return { ccChat: chat.slice(0, i), orchQuery: m.text, ccFiles: [] };
    });
  },

  // Documents and photos ride along with the next question. CSV/Excel go to the
  // migration flow, PDF/Word/images to doc-rag indexing — the backend routes by type.
  ccAddFiles(fileList) {
    const add = Array.from(fileList || []);
    if (!add.length) return;
    this.setState((p) => ({ ccFiles: (p.ccFiles || []).concat(add).slice(0, 10) }));
  },
  ccDropFile(idx) {
    this.setState((p) => ({ ccFiles: (p.ccFiles || []).filter((f, j) => j !== idx) }));
  },

  // Clears the transcript without closing the dock, and drops the orchestrator session so
  // the next question starts a fresh thread rather than inheriting the old one.
  ccChatReset() {
    if (this._ccAbort) this._ccAbort.abort();
    // A draft drawn under an answer of this transcript, and its receipt, lose their place with it
    // (a draft still open moves to the end of the page rather than vanishing).
    this.setState({ sessionId: null, ccChat: [], ccBusy: false, ccStream: null, ccTraceIdx: null, ccStepsOpen: {}, flowDone: "", emAt: null, emReceipt: null });
  }
};
