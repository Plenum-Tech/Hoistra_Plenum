import { docLabel } from './chatCases.js';
import { choiceCards, choiceIntro } from './choiceCards.js';
const PERIOD_NAME = { today: "Today", "7d": "Last 7 days", mtd: "Month to date", qtd: "Quarter to date", "12m": "Last 12 months" };
import { filterQueue, queueFiltersFor, queueBadge, isUrgent, decisionsOf, criticalOf, p1Of, capCount, QUEUE_MAX } from './queueLive.js';
import { plainFailure } from './plainErrors.js';
import { actionOf } from './today.js';
import { instanceReports, instanceShowsModule } from './instances.js';
// renderVals — the view model — everything the templates read.
// Methods are mixed into HoistraLogic.prototype; `this` is the controller.
import { USE_TINT, BUILDINGS, GRAPH, GRAPH_EDGES, GB, HUBS, SHARED_N, CHILD_OF_BUILDING, VECTOR_CLASSES, VFILES, UNITS, PER_BUILDING, NUM, SUB_OF, REGIONS, PACKS, ACTION_SPECS, CC, MK, VENDOR_POOL, CRONS, TONE, t, MODULES, VALUE_LEDGER, INGEST_ASK } from './constants.js';
import { fmtTime, runwayTicks, overdueBars } from './complianceLive.js';
import { COUNTRY_SHORT, fmtDateTime } from './homeLive.js';
import { domainOf } from './chat.js';
import { vendorsExtrasBanner } from './workbookExtras.js';
import { historyNote } from './emailHistory.js';
import { DAYS, cardStatusBadge, flattenCards, reportQuestionFor, pageSource } from './reports.js';
import { hiddenFor } from './reportCards.js';
import { ago, shapeSessionList, sessionIcon, spaceKeyOf, questionCount, ownSessions } from './sessions.js';
import { memoriesPageVals } from './memoriesPage.js';
import { supportVals } from './supportVals.js';
import { SUPPORT_SPACE_KEY } from './support.js';
import { skillLabVals } from './skillLabPage.js';
import { tracesPageVals } from './tracesPage.js';
import { correctionVals, railTurnIndex } from './corrections.js';
import { canRequest } from './accreditationRequest.js';
import { filterBuildings, PAGE_SIZE } from './buildingsLive.js';
import { openDocument } from '../api/docRag.js';
import { opsApi } from '../api/opsIntelligence.js';
import { isSpreadsheet } from './migration.js';
import { accountCanIngest } from './auth.js';
import { evidencePane } from './vendorsEvidence.js';
import { evidenceForMonth } from './vendorsLive.js';
import { scrubInternal } from './publicText.js';
import { withCardLinks } from './cardLinks.js';
import { hgAllowed } from './hoistGraph.js';

// Stage → icon for the trace rail. The pipeline stages svc-deepagents emits; anything it
// adds later falls back to a generic mark rather than disappearing from the run.
const TRACE_ICON = {
  route: 'ph-signpost', docs: 'ph-file-text', scope: 'ph-crosshair', plan: 'ph-list-checks',
  data: 'ph-database', analyse: 'ph-brain', validate: 'ph-shield-check', review: 'ph-eye',
  revise: 'ph-pencil-simple'
};

// A document's stored name, shortened to the part a person wrote.
//
// The real records carry the filename their ingestion pipeline produced, and each stage
// prepended its own id:
//
//   cf30c299-…-a41_9c519d0f…41c_0927bdcc-…770_79711cc5…069_ten-building-1786715110_FRA_building.pdf
//
// which fills the column and hides the only informative part, at the end. This strips
// leading uuid_ / 32-hex_ segments for display only — plenum_cafm.documents keeps the
// name exactly as ingested, and the row's detail flash still shows it in full. If a name
// is nothing BUT ids, the original is kept rather than rendering an empty cell.
const _FILE_ID_PREFIX =
  /^(?:[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}|[0-9a-f]{32})_/i;
// The ids "Download all" opens: every held document, then the document behind every
// certificate that has a file — each once. The tree nests certificates under the documents
// they were read from, so the two lists overlap on exactly the files people most want; a
// plain concatenation opened one PDF twice and reported two files.
export function downloadIds(files, certRows) {
  const ids = [];
  const seen = new Set();
  const add = (id) => { if (id && !seen.has(id)) { seen.add(id); ids.push(id); } };
  (files || []).forEach((f) => { if (f.held) add(f.docId); });
  (certRows || []).forEach((r) => { if (r.has_file === true && r.document_id) add(r.document_id); });
  return ids;
}

export function tidyFileName(name) {
  let out = String(name == null ? "" : name);
  while (_FILE_ID_PREFIX.test(out)) out = out.replace(_FILE_ID_PREFIX, "");
  return out.trim() || String(name == null ? "" : name);
}

// How a document-ish row should be drawn, given what sits behind it.
//
// Two questions, asked in order, because the answers are different findings:
//
//   hasRef    does this row name a document at all? (document_id on the row)
//   hasFile   is there anything to serve for it — a stored file, or extracted text?
//
// A certificate that names no document is a gap in the register — somebody recorded a
// certificate and nothing was ever filed against it. A certificate whose document we do not
// hold is a filing problem: the scan is somewhere else. Both used to render as "no file",
// which told a reader neither, and only the first is a compliance finding.
//
// Both flags are three-valued and the third value matters: null means the branch does not
// track that at all, and drawing it as "no" would be a new untruth in place of the old one.
export function fileAffordance(hasFile, hasRef, labels) {
  const L = labels || {};
  // Dimmed and inert. The row is still a record worth reading — that is what the detail
  // line and the id are for — but there is nothing to open.
  //
  // Mixed rather than picked: the palette's next step down (--color-neutral-700, #CFCCC2)
  // sits at about 1.5:1 on the page ground, which is not a dimmed icon but an invisible
  // one. Half-way to the background reads as disabled and still reads.
  const dim = "color-mix(in srgb, var(--color-neutral-500) 55%, var(--color-bg))";

  if (hasRef === false) {
    return {
      held: false,
      evidenced: false,
      // Not the same icon as "no file", and not the same colour: this one is a finding, so
      // it carries the warning tone the rest of the console uses for a gap rather than the
      // grey it uses for something merely unavailable.
      viewIcon: "ph ph-file-dashed",
      viewColor: "var(--st-warn)",
      viewCursor: "default",
      viewTitle: L.noRefTitle || "No document behind this record — nothing was filed against it",
      dlShow: "none",
      note: L.noRef || " · no document",
    };
  }
  if (hasFile === false) {
    return {
      held: false,
      evidenced: true,
      viewIcon: "ph ph-eye-slash",
      viewColor: dim,
      viewCursor: "default",
      viewTitle: L.noFileTitle || "No file held — this row records that the document exists",
      dlShow: "none",
      note: L.noFile || " · no file",
    };
  }
  return {
    held: hasFile === true,
    evidenced: hasRef !== false,
    viewIcon: "ph ph-eye hv6",
    viewColor: "var(--color-neutral-500)",
    viewCursor: "pointer",
    viewTitle: "View",
    dlShow: "inline-block",
    note: "",
  };
}

// A building's name as shown, to the id it is stored under. Returns null rather than a
// guess: an unmatched name means the row is not in the live set — a seed-only name, or a
// table that has not loaded — and sending nothing is better than sending something wrong,
// because the endpoint rejects an unknown id and accepts an absent one.
export function buildingIdByName(rows, name) {
  const want = String(name || '').trim().toLowerCase();
  if (!want) return null;
  const hit = (rows || []).find((r) => String(r.name || '').trim().toLowerCase() === want);
  return (hit && (hit.buildingId || hit.building_id)) || null;
}

// Whether a keydown is Enter meant as "send". The Enter that confirms an IME candidate (Japanese,
// Chinese, Korean input) is not: React's onChange has already put the uncommitted pre-edit text in
// the box, and sending on it asked the orchestrator a half-typed word and cleared the rest of the
// sentence (27 Oct 2026). Chrome marks that keydown isComposing; Safari fires it after
// compositionend with isComposing false, but keyCode 229 on both.
export function isSendEnter(e) {
  if (!e || e.key !== "Enter") return false;
  if (e.isComposing || (e.nativeEvent && e.nativeEvent.isComposing)) return false;
  return e.keyCode !== 229;
}

// Where the open email draft is drawn on the Hoistra chat page (28 Oct 2026). The dock draws the
// one open draft at its top; the chat page had no email card at all, so a draft opened there from
// an answer's button ("Draft renewal email") was made, queued on the Approvals card, and never
// shown. ccRunOffer records which answer asked (`emAt`: its index in the transcript, with the kind
// and certificate of the draft it opened), and the page draws the draft under that answer while
// the open draft is still that one. A draft no answer opened, on the chat page with the dock
// closed, goes at the end of the transcript rather than nowhere. The support email has its own
// card (supportVals), and a draft the dock opened over the page stays the dock's.
//   returns the transcript index to draw it under, -1 for the end, or null: not on the page.
export function emChatPlace(s) {
  if (!s || s.view !== "chat" || s.flow !== "email" || s.emKind === "support") return null;
  const a = s.emAt;
  const mine = !!a && a.kind === s.emKind && (a.cert || "") === (s.emCertId || "");
  if (!mine && s.orchOpen) return null;
  const n = (s.ccChat || []).length;
  return mine && a.i >= 0 && a.i < n ? a.i : -1;
}

// The tone of a send's outcome line (em.send's flowDone): refused or unconfirmed is a risk, a dry
// run or a handoff to the mail client went only part of the way, anything else went. It used to
// be drawn with the green tick of a delivered email whatever it said (28 Oct 2026).
export function emDoneTone(text) {
  const t = String(text || "");
  if (/^Not (sent|confirmed)/.test(t)) return "risk";
  if (/NOT delivered|handoff mode/.test(t)) return "warn";
  return "ok";
}

// The tools a reply's footer lists: what read or did something, not how the answer was presented,
// nor the orchestrator's own plumbing - "task" is the hand-off to a sub-agent, and a reply footed
// "task" named nothing the reader could use (15 Dec 2026).
const PRESENTATION_TOOLS = new Set(["compliance_pipeline", "compliance_response", "planner", "openui_view",
  "task", "select_skill", "select_agent", "write_todos", "read_todos"]);
export const shownTools = (calls) => (calls || []).filter((t, j, a) => t && !PRESENTATION_TOOLS.has(t) && a.indexOf(t) === j);

export const renderValsMethods = {
  // Live rows only. The seed list has names with no id behind them, and resolving one to a
  // fabricated key would file a document against a building that does not exist.
  bldIdFor(name) {
    return this.bldIsLive() ? buildingIdByName(this.bldData(), name) : null;
  },

  // What the Ingest documents card can file against, as { name, id }: the live register once
  // it has loaded (authoritative even when empty), else the account's own buildings. Never
  // the seed list — it used to be prepended to everything, so a company with four buildings
  // was offered thirteen, and picking a seed name filed the upload against no building.
  iBuildingRows() {
    if (this.bldIsLive()) {
      return this.bldData().filter((b) => b && b.name).map((b) => ({ name: b.name, id: b.buildingId || b.building_id || null }));
    }
    const acc = this.state.account && this.state.account.buildings;
    return (Array.isArray(acc) ? acc : []).filter((b) => b && typeof b === "object" && b.name).map((b) => ({ name: b.name, id: b.id || null }));
  },
  iBuildingIdFor(name) {
    const want = String(name || "").trim().toLowerCase();
    const hit = this.iBuildingRows().find((b) => String(b.name).trim().toLowerCase() === want);
    return (hit && hit.id) || null;
  },

  renderVals() {
    const D = this.D();
    const s = this.state;
    if (!D) return {};
    // The Decision queue's live model (memoized on its reads — queueLive.js).
    const qlm = this.queueModel();
    // The modules of the instance in view (instances.js), null when nothing is narrowed. A
    // module's data stays in it: the queue, its chips and the session lists below hold only
    // these (Hussain, 2 Nov 2026 - "you cannot have compliance certificates shown in the
    // OpsBrain").
    const instReports = instanceReports(s);
    // Whether the instance in view has Compliance. Without it (Ops Brain, Assets OS) no page
    // shows a certificate, an accreditation or a coverage figure, and nothing links into the
    // compliance console. A vendor's Blocked status and its score stay: one vendor, one score,
    // in every module - only the certificate detail behind them goes (Hussain, 2 Nov 2026).
    const ccOn = instanceShowsModule(instReports, "Compliance");
    const VP_CC_TABS = [3, 5, 6];
    const ccBlocked = !ccOn && (s.view === "cc" || s.view === "hg" || (s.view === "module" && s.module === "compliance"));
    // The Hoist Graph without Compliance: no certificate table under Document, and a pick left
    // on it reads as the document it hangs from.
    const SUB = ccOn ? SUB_OF : Object.assign({}, SUB_OF, { document: (SUB_OF.document || []).filter((x) => x.id !== "certificate") });
    const GRAPH_V = ccOn ? GRAPH : GRAPH.filter((g) => g.id !== "certificate");
    const GRAPH_EDGES_V = ccOn ? GRAPH_EDGES : GRAPH_EDGES.filter((e) => e[0] !== "certificate" && e[1] !== "certificate");
    const gTableId = !ccOn && s.gTable === "certificate" ? "document" : s.gTable;
    const vpTab = !ccOn && VP_CC_TABS.indexOf(s.vpTab) > -1 ? 0 : s.vpTab;
    // Nothing until a read answers (17 Nov 2026): the seed cards (LOLER, Gas Safe…) read as the
    // company's own decisions. Snoozed cards (this browser's, per company) leave the list and the
    // count unless the reader asks to see them.
    const qSnoozes = this.queueSnoozesHere();
    const qBadge = queueBadge(qlm, qSnoozes);
    // Every item is listed; only the urgent ones are counted on the pill (Hussain, 17 Nov 2026:
    // "show all the items but only the urgent ones' count in the pending pill"). The drawer shows
    // Urgent first (the pill's number) and then Everything else; the chips count the cards on
    // screen. Snoozed items sit apart, outside every count.
    const qAllItems = qlm.live ? qlm.items : [];
    const qPool = qAllItems.filter((d) => !qSnoozes[d.key]);
    const qSnoozedPool = qAllItems.filter((d) => qSnoozes[d.key]);
    // One card shape for the counted list and the snoozed one.
    const qCard = (d) => {
      const open = () => this.queueOpenItem(d);
      return {
        key: d.key, title: d.title, meta: d.meta, money: d.money, icon: d.icon, module: d.module, priority: d.priority || "",
        color: t(d.tone).color, bg: t(d.tone).bg, click: open, open: open,
        urgent: isUrgent(d), snoozable: !d.info, snoozed: !!qSnoozes[d.key],
        // The action that resolves it, asked of the orchestrator (logic/today.js).
        cta: actionOf(d).cta, ctaIcon: actionOf(d).icon,
        run: d.kind === "platform" ? open : () => { this.setState({ queueOpen: false, queueAll: false }); this.askNew(actionOf(d).ask); },
        snooze: () => this.queueSnooze(d.key),
        unsnooze: () => this.queueUnsnooze(d.key)
      };
    };
    const qFilter = queueFiltersFor(instReports).indexOf(s.queueFilter) > -1 ? s.queueFilter : "All";
    // The drawer opens on Critical (the P1 decisions, oldest first, at most CRITICAL_MAX);
    // Home's "Decisions owed to you" opens it on every open decision (s.queueAll).
    const qInMode = (items) => (s.queueAll ? items : criticalOf(items));
    const qShown = qInMode(filterQueue(qPool, qFilter));
    const qOwedHere = decisionsOf(filterQueue(qPool, qFilter)).length;
    // Sessions and reports are one shared browser store, not per-account (see
    // makeSession()'s own comment) — every account that has ever signed in in this tab,
    // superadmin's view-as-company included, left its own rows in the same arrays. These
    // two are the "mine" views everything below reads instead of the raw state arrays, so
    // nobody sees another account's questions, tasks or pinned reports.
    const myEmail = (s.account && s.account.email) ? String(s.account.email).trim().toLowerCase() : null;
    // owner alone is not enough: the SAME superadmin account asks questions while viewing
    // as different companies (viewAsCompany), each a separate server-side thread against
    // that company's own data. Without also matching viewOrgId, switching from "viewing as
    // TechCorp" to "viewing as Plenum Tech" left TechCorp's sessions (and their transcripts,
    // reopenable to continue that same thread) sitting in the navigator under Plenum Tech,
    // since both were asked by the one owner email. null means "my own account, not viewing
    // as anyone" and is its own scope, same as any company id.
    // And an instance lists only sessions of its own modules: a conversation about
    // certificates is not Ops Brain's (instanceShowsSession). A user with an access role: none
    // from before their access was narrowed (accessRoles.js). One rule, sessions.js
    // ownSessions, shared with the links that open a conversation (routing.js).
    const mySessions = ownSessions(s);
    // Reports are personal: every route in api/routes/reports.py filters on s.user_id, so
    // the array in state holds the rows of whoever was signed in when it was READ — which
    // is not necessarily who is looking now. rpLoad stamps that account on the read, and a
    // stamp that is not the current one is somebody else's list: it is not rendered, and
    // the sign-in that swapped accounts has already fired the read that replaces it. No
    // stamp (nothing read yet, or the slice cleared on the switch) shows nothing, the same
    // safe default mySessions takes.
    const myReports = myEmail && s.reportsOwner === myEmail ? (s.reports || []) : [];
    const myCards = flattenCards(myReports);
    // The pages that render the live orchestrator transcript: the dock pages (in their dock)
    // and the chat page (as the page). Home is a dock page too, but it has no dock until a
    // question or a carried-over task opens one, so it only counts once that has happened.
    //
    // The dock pages are read from the controller's own dockAnswers() rather than listed
    // again here. They used to be two lists, and they drifted: dockAnswers() counted the
    // Energy module page and this one did not, so a question asked on Energy ran, opened the
    // dock, and then rendered the legacy task panel — orchStepsShow below is the exact
    // inverse of orchChatShow — leaving an answer that had been produced nowhere on screen.
    const chatView = this.dockAnswers() || s.view === "chat" || (s.view === "home" && !!s.orchOpen);
    // The chat page carries the run in its trace rail, so an answer's own copy of the steps
    // starts collapsed there. The console's dock has no rail and keeps it open.
    const stepsDefault = s.view !== "chat";

    // A drawer button into Compliance ("Open compliance console", "Open compliance") is not
    // offered where the instance has no Compliance.
    const mkActions = (labels, ctx) => labels.filter((l) => ccOn || !/compliance console|open compliance/i.test(l)).map((l, i) => ({
      label: l, cls: i === 0 ? "btn-primary" : "btn-secondary",
      click: () => {
        // A drawer that brings its own handler for a button uses it — the asset drawer's
        // Vendor opens the vendor drawer, which no label match below could know about.
        if (detail && detail.handlers && typeof detail.handlers[l] === "function") return detail.handlers[l]();
        const low = l.toLowerCase();
        // The console is the live register; the module is the seed table. Check the
        // console first because its label also contains "open compliance".
        if (low.includes("compliance console")) { window.scrollTo(0, 0); return this.setState({ view: "cc", navOpen: true, detail: null, queueOpen: false }); }
        if (low.includes("open compliance")) return this.openModule("compliance");
        if (low.includes("open energy")) return this.openModule("energy");
        // Both vendor buttons go to the Vendors page, which is read from
        // svc-operations-intelligence — the module table for vendors is the seed one.
        if (low.includes("open vendor performance")) { window.scrollTo(0, 0); return this.setState({ view: "vp", navOpen: true, detail: null, queueOpen: false }); }
        if (low.includes("work the queue")) return this.setState({ queueOpen: true, view: "home" });
        if (low.includes("open vendor record")) { window.scrollTo(0, 0); return this.setState({ view: "vp", navOpen: true, detail: null, queueOpen: false }); }
        const subject = (detail && detail.title) || (ctx && ctx.title) || this.ctxLabel();
        const vendorName = (detail && detail.fields || []).reduce((a, f) => /vendor|contractor/i.test(f.l) ? f.v : a, "the responsible vendor");
        const spec = ACTION_SPECS.find((sp) => sp.m && sp.m.some((rx) => rx.test(low)));
        if (spec && spec.custom) {
          return this.orchWith(l, subject, spec.custom, { bkLocked: true, fSubject: subject, fVendor: vendorName });
        }
        if (spec) {
          const seed = {};
          (spec.inputs || []).forEach((f) => {
            seed[f.key] = f.seed !== undefined ? f.seed : (f.type === "date" ? "2026-09-16" : (f.type === "select" ? f.options[0] : ""));
          });
          if (spec.noMail) {
            this.orch(l, subject);
            return this.setState({ flow: null, fSubject: subject, fVendor: vendorName, flowDone: spec.done(seed, l, subject) });
          }
          return this.orchWith(l, subject, "inputs", { fSpec: spec.k, fiVals: seed, fLabel: l, fSubject: subject, fVendor: vendorName });
        }
        this.orch(l, subject);
      }
    }));

    // Dock width. orchBaseW is the designed width for the current flow and acts as the
    // floor; ORCH_MAX_W is the hard ceiling so a drag cannot swallow the page beside it.
    // Hoisting a vendor (vendorHoist.js) asks for typed fields and shows the record back.
    const navW = s.navOpen ? 248 : 52;
    const orchBaseW = s.flow === "investigate" ? 420 : s.flow === "vhoist" ? 380 : 280;
    // The dock opens at half the space right of the navigator (Hussain, 2 Nov 2026: "the side
    // chat open this much by default" - the width it had been dragged to every time, 611px on a
    // 1470px window). vw is the window width the resize listener keeps (core.js), so the half
    // follows a resized window; never under the flow's own designed width.
    const viewW = s.vw || (typeof window !== "undefined" && window.innerWidth) || 1440;
    const orchDefaultW = Math.max(orchBaseW, Math.round((viewW - navW) / 2));
    const ORCH_MAX_W = Math.max(720, orchDefaultW);
    const orchW = Math.max(orchBaseW, Math.min(ORCH_MAX_W, s.orchW || orchDefaultW));
    // Full width two ways. A task opened from the Sessions list fills the content area by
    // itself, for that task on that page. And the reader can ask for it at any time, which is
    // what the expand control sets: a long answer, a wide table or a trace to read is worth the
    // whole screen whether or not it came from a session (1 Nov 2026).
    const orchFull = !!(s.orchOpen && (s.orchFullManual
      || (s.orchFull && s.orchTask && s.orchFullTask === s.orchTask.id && s.orchFullView === s.view)));
    // The full dock's trace rail: only full, and only while it holds a conversation (orchChatShow).
    const dockRail = orchFull && chatView && ((s.ccChat || []).length > 0 || !!s.ccBusy);

    const detail = s.detail;
    const modKey = s.module;
    const mod = modKey ? MODULES[modKey] : null;
    const answer = s.answerKey ? D.answers[s.answerKey] : null;
    const rep = myCards.find((c) => c.id === s.reportKey) || null;
    // Vendors: the live model from svc-operations-intelligence (vendorsLive.js), and nothing
    // else. There is no seed fallback — a vendor, a score, a term, a coverage figure is on
    // this page only because a backend read answered with it. When nothing answered the
    // directory is empty and every figure reads "—", which is the truth about the register
    // rather than a dataset that was never in it.
    const vm = this.vpModel();
    const VD = {
      vendors: vm.vendors, V: vm.V, pkgOf: vm.pkgOf,
      // The published score is the engine's; the rows are its own components.
      score: (id) => { const R = vm.V[id]; return R ? { raw: R.raw, score: R.score, rows: R.rows } : { raw: null, score: null, rows: [] }; }
    };
    const firstId = VD.vendors.length ? VD.vendors[0].id : null;
    // Tile and stat clicks name a vendor by id; when the directory holds no such id the
    // computed alternative is used instead.
    const idOr = (id, alt) => (VD.V[id] ? id : (alt !== undefined && alt !== null ? alt : firstId));
    // Vendors carry the compliance engine's block state.
    const capOf = (v) => (v.blocked !== undefined ? !!v.blocked : v.accred === "Lapsed");
    const N = (x) => (x === null || x === undefined ? "—" : String(x));
    const vpV = VD.vendors.find((x) => x.id === s.vpVendor) || VD.vendors[0] || null;
    const vpR = vpV ? (VD.V[vpV.id] || null) : null;
    // The selected vendor as the Compliance register holds it (logic/compliance.js).
    const vpCC = vpV ? this.ccVendorRecord(vpV) : { CC: this.ccData(), rec: null, certs: [] };
    // The Evidence tab's chosen month: the card on screen, or another month read on demand.
    const vpEvm = vpV && vpR ? evidenceForMonth(vpR, vpV.id, s.vpEv, s.vpEvMonths) : null;
    const vpScore = VD.score;
    const SC = vpR ? vpScore(vpV.id) : { rows: [], raw: null, score: null };
    const score = vpR ? SC.score : null;
    // The refresh of the card in view (newest unless an older one was picked).
    const repRun = rep ? ((rep.runs || [])[s.reportRunIdx || 0] || (rep.runs || [])[0] || rep.latest_run || null) : null;
    // Spaces: the four engines with their live figures plus the saved spaces (spacesLive.js).
    const spm = this.spModel();
    const toneColor = (tone) => (tone && tone !== "none" ? t(tone).color : "var(--color-neutral-500)");
    const iso = (ms) => (typeof ms === "number" ? new Date(ms).toISOString() : null);
    // Where a session can be filed: the four built-in spaces, then the saved ones. A built-in
    // space also holds every conversation its engine answered, so its count includes those.
    const spaceTargets = spm.builtin.map((b) => ({ key: b.key, name: b.name, icon: b.icon, builtin: true }))
      .concat(spm.custom.map((c) => ({ key: c.id, name: c.name, icon: "ph-folder-simple", builtin: false })));
    // A support request is in the Support space, never in the engine space of whoever answered it.
    const inSpace = (r, t) => r.spaceId === t.key || (t.builtin && r.kind === "chat" && !(r.support && r.support.status) && spaceKeyOf(r.domain) === t.key);
    // Filing from the Sessions page, a space page or a drop on the navigator: one place, one
    // message saying where they went.
    const fileMany = (ids, key) => {
      const list = (ids || []).filter(Boolean);
      if (!list.length) return;
      // Support lists support requests by their status; a session filed there is listed nowhere.
      if (key === SUPPORT_SPACE_KEY) return this.flash("Support lists support requests — a session cannot be filed there.");
      this.fileSessions(list, key || null);
      const target = key ? spaceTargets.find((t) => t.key === key) : null;
      this.flash(key
        ? (list.length === 1 ? "Added to " : list.length + " sessions added to ") + (target ? target.name : "the space") + "."
        : (list.length === 1 ? "Removed from its space." : list.length + " sessions removed from their spaces."));
    };
    // One session row, as the Sessions page and a space page list them.
    const sessionRow = (r) => ({
      id: r.id, title: r.title, when: r.when, page: r.page, domain: r.domain, icon: r.icon,
      turns: r.turns ? r.turns + (r.turns === 1 ? " question" : " questions") : "",
      // A support request's reference and where it stands (logic/support.js).
      status: r.status || null, ref: r.ref || "", emailed: !!r.emailed,
      spaceName: r.spaceId && spm.byKey[r.spaceId] ? spm.byKey[r.spaceId].name : "",
      active: s.sessionId === r.id,
      open: () => this.openSession(r.id),
      remove: (e) => { if (e && e.stopPropagation) e.stopPropagation(); this.deleteSession(r.id); },
      // Any session can be filed — a conversation or a task — in a built-in space or a saved one.
      canFile: true,
      makeReport: () => this.rpOpenBuilder(r.id),
      kind: r.kind,
      spaceKey: r.spaceId || null,
      fileValue: r.spaceId || "",
      fileOptions: [{ value: "", label: "No space" }].concat(spaceTargets.map((t) => ({ value: t.key, label: t.name }))),
      fileTo: (e) => { if (e && e.stopPropagation) e.stopPropagation(); this.fileSession(r.id, e.target.value || null); }
    });
    const dayGroups = (groups) => groups.map((g) => ({ day: g.day, rows: g.rows.map(sessionRow) }));
    const bkVendor = s.fVendor && s.fVendor !== "the responsible vendor" ? s.fVendor : "Apex Lifts";
    const spec0 = ACTION_SPECS.find((sp) => sp.k === s.fSpec) || null;
    const cc = this.ccModel();
    // Home tiles from svc-operations-intelligence; hm.live is false until something answers.
    const hm = this.homeModel();
    const hmLive = hm.live;
    // The tile renders live when the score has a value OR the coverage read answered and
    // could count nothing (no building graph, no buildings hoisted). Gating on the value
    // alone sent both of those deliberate nulls to the seed 78%.
    const hmScore = hmLive && (hm.score.value !== null || hm.score.answered);
    const heroLive = hm.hero.buildings !== null;
    // The money cards render live the moment the value read answers — even a portfolio
    // with nothing priced yet, because "£0 detected so far" and "the seed's £800k" are
    // different claims and only one of them is true.
    const hmValue = hmLive && hm.value && hm.value.answered;
    const hmPnl = hmLive && hm.pnl && hm.pnl.answered;
    // What a Home figure says before its read answers: never a sample figure (17 Nov 2026).
    const homeUnread = s.homeLoading ? "Reading the operations backend…"
      : s.homeError ? "The operations backend could not be read — " + plainFailure(s.homeError).text + ". Nothing is shown in its place."
      : "The operations backend has not answered yet.";

    // Documents section — search + pagination over the same portfolio, independent of the
    // buildings table's own (docQuery/docPage) so paging one list never moves the other.
    const docAll = this.glBuildings();
    const docFiltered = filterBuildings(docAll, s.docQuery);
    const docPageCount = Math.max(1, Math.ceil(docFiltered.length / PAGE_SIZE));
    const docPage = Math.min(Math.max(0, s.docPage || 0), docPageCount - 1);
    const docPageStart = docFiltered.length ? docPage * PAGE_SIZE + 1 : 0;
    const docPageEnd = Math.min(docFiltered.length, (docPage + 1) * PAGE_SIZE);
    const docPageRows = docFiltered.slice(docPage * PAGE_SIZE, docPage * PAGE_SIZE + PAGE_SIZE);

    // The conversation page as a support session (logic/supportVals.js).
    const supV = supportVals(this);

    // The vendor on screen, for the path line (only read on the vendors page).
    const trailVendor = (() => {
      if (s.view !== "vp" || typeof this.vpModel !== "function") return "";
      try { const vm = this.vpModel(); const v = vm && vm.live ? (vm.vendors || []).find((x) => x.id === s.vpVendor) : null; return v ? v.name : ""; } catch (e) { return ""; }
    })();
    const vals = {
      // The signed-in account's real company, from login/refresh — never the seed
      // portfolio's name. Blank rather than a placeholder before the account has loaded.
      // While a superadmin is viewing as another company (superAdmin.js's
      // viewAsCompany), that company's name takes over here too — this sits in the
      // TopBar itself, so it stays visible on every page without opening the account menu.
      tenant: (s.viewOrgId && s.viewOrgName) || (s.account && s.account.organization_name) || '',
      scopeLine: D.portfolio.buildings + " buildings · " + D.portfolio.area + " · 4 regulation packs",
      // The line under "Ask. Run. Anything." — the live register when it has answered, the
      // seed portfolio otherwise. Floor area has no source yet, so the live line counts
      // certificates on record instead of asserting an area it cannot know.
      heroStats: heroLive
        ? [
            hm.hero.buildings + (hm.hero.buildings === 1 ? " building hoisted" : " buildings hoisted"),
            hm.hero.certificates + (hm.hero.certificates === 1 ? " certificate on record" : " certificates on record"),
            hm.hero.countries.length ? hm.hero.countries.map((c) => COUNTRY_SHORT[c] || c).join(", ") : hm.hero.vendors + " vendors"
          ]
        : [s.homeLoading ? "Reading your portfolio…" : "Your portfolio has not been read yet"],
      heroLive: heroLive,
      // Home's gated tiles (Decisions owed is always drawn). All drawn, except for a user with an access role, whose tiles with
      // nothing of theirs in them are left out (accessRoles.js roleHome, via instVals).
      homeTiles: { score: true, pnl: true, value: true, exposure: true },
      // A compliance page reached in an instance without Compliance (an old link, a stored view)
      // shows Home rather than the console or a blank page (ccBlocked).
      // A page the instance does not offer (the graph after a switch of instance) falls back Home
      // rather than rendering nothing (17 Nov 2026).
      isHome: s.signedIn && (s.view === "home" || ccBlocked || (s.view === "hg" && !hgAllowed(s))), isAnswer: s.signedIn && s.view === "answer", isModule: s.signedIn && s.view === "module" && !ccBlocked,
      isChat: s.signedIn && s.view === "chat",
      // The chat page's connection line and its empty-state copy.
      chatLinkLabel: s.chatLink === "connected"
        ? "Connected" + (s.chatTools ? " · " + s.chatTools + " tools" : "")
        : s.chatLink === "checking" ? "Connecting…"
        : s.chatLink === "unreachable" ? "Orchestrator unreachable — retry"
        : "",
      chatLinkDot: s.chatLink === "connected" ? "var(--st-ok)" : s.chatLink === "unreachable" ? "var(--st-risk)" : "var(--color-neutral-600)",
      chatLinkTip: s.chatLink === "unreachable" ? (s.chatLinkError || "The orchestrator did not answer") : "One conversation across every engine",
      chatRetry: () => this.chatConnect(true),
      // The intro names the modules this instance has, and only those.
      chatIntro: "Ask about " + (() => {
        const topics = [["Compliance", "compliance"], ["Energy", "energy"], ["Vendors", "vendors"], ["Maintenance", "work orders"]]
          .filter((x) => instanceShowsModule(instReports, x[0])).map((x) => x[1]).concat(["documents"]);
        return topics.slice(0, -1).join(", ") + " or " + topics[topics.length - 1];
      })() + ". The question goes to the engine that owns the answer, and how the answer was produced is shown with it — step by step.",
      queueOpen: s.queueOpen, paletteOpen: s.paletteOpen, detailOpen: !!detail,
      vendorDrawerOpen: !!(s.vdOpen && s.signedIn), vd: s.vdOpen && s.signedIn ? this.vendorDrawerVals() : null,
      toggleQueue: () => this.setState((p) => ({ queueOpen: !p.queueOpen, queueAll: false, acctOpen: false, paletteOpen: false, detail: null }), () => {
        // "On demand" means the run happens when you come for it: opening the drawer
        // re-reads the queue's sources. Silent — the fresh rows are on screen.
        if (this.state.queueOpen && this.state.freq === "On demand") this.queueRefresh({ silent: true });
        else if (this.state.queueOpen) { this.queueSeenInit(); this.queueModel().items.forEach((i) => { if (this._qSeen) this._qSeen[i.key] = true; }); }
      }),
      closeQueue: () => this.setState({ queueOpen: false, queueAll: false }),
      // Home's "Decisions owed to you": the same drawer, every open decision.
      openOwed: () => this.setState({ queueOpen: true, queueAll: true, acctOpen: false, paletteOpen: false, detail: null }),
      // How many are in Critical (at most CRITICAL_MAX), less what this browser snoozed; null until a read answers.
      queueCount: qBadge.total, query: s.query,
      // The pill: "10 Critical", loud (filled, pulsing) only when a risk item is among them.
      queueBadgeText: qBadge.text,
      queueBadgeHot: qBadge.hot,
      queueBadgeTitle: !qlm.live ? "The decision queue has not been read yet"
        : (qBadge.total ? qBadge.total + " P1 " + (qBadge.total === 1 ? "decision" : "decisions") + ", oldest first" : "No P1 decision is waiting")
          + (qBadge.p1 > qBadge.total ? " · " + (qBadge.p1 - qBadge.total) + " more P1" : "")
          + " · " + (qlm.more ? "the " + qBadge.owed + " most urgent decisions shown" : qBadge.owed + " decisions owed in all")
          + (qSnoozedPool.length ? " · " + qSnoozedPool.length + " snoozed" : ""),
      // The drawer's own line: Critical against the whole, so the pill's count is never mistaken for the total.
      queueHeadLine: !qlm.live ? "Not read yet"
        : qBadge.p1 + " P1 · " + (qlm.more ? "the " + qBadge.owed + " most urgent decisions" : qBadge.owed + " decisions owed in all"),
      chainOpen: s.chainOpen, chainIcon: s.chainOpen ? "ph-caret-down" : "ph-caret-right",
      toastOn: !!s.toast, toast: s.toast, askedQuery: s.askedQuery,
      themeIcon: s.dark ? "ph-sun" : "ph-moon",
      themeLabel: s.dark ? "Back to paper" : "Plant room / night shift",
      toggleTheme: () => this.toggleTheme(),
      // Close the loop (logic/today.js): the Home strip and the Today page, from the queue's
      // open decisions; and the action on each drawer card (qCard above).
      ...this.todayVals(s, decisionsOf(qPool), (d) => t(d.tone)),
      // The global scope bar (scope.js): Country, Reset; the building and currency controls are
      // auth.js's bld* and `currencies` below.
      ...this.scopeVals(s),
      ...this.pfVals(s),
      // The back path under the top bar (routing.js trailAfterChange): Home, then each page
      // walked; every crumb but the page you are on goes back to it.
      trailShow: s.signedIn && s.view !== "home" && s.view !== "instances" && (s.trail || []).length > 0,
      trailItems: [{ label: "Home", here: false, go: () => { window.scrollTo(0, 0); this.setState({ view: "home", detail: null, queueOpen: false, trail: [] }); } }]
        .concat((s.trail || []).map((x, i, all) => ({
          // On a vendor's scorecard the path names the vendor: "Vendors · Meridian Lifts".
          label: x.label + (i === all.length - 1 && s.view === "vp" && trailVendor ? " · " + trailVendor : ""), here: i === all.length - 1,
          go: () => { window.scrollTo(0, 0); this.setState(Object.assign({}, x.place, { detail: null, queueOpen: false })); }
        }))),
      // Going Home leaves the navigator as it was, like every other page change.
      goHome: () => this.setState({ view: "home", detail: null, queueOpen: false }),

      // The home ask bar. A question goes to the live orchestrator through the dock chat
      // (askNew: a new session, then ccAsk on this view); Run on an empty bar opens the chat instead.
      setQuery: (e) => this.setState({ query: e.target.value }),
      // An ATTACHMENT IS ITSELF THE INSTRUCTION. Staging a document and pressing Run with an
      // empty box is not an empty question — it is "file this". Without this the bar would
      // open the chat and leave the document sitting there unexplained, which reads as the
      // control having done nothing.
      onKey: (e) => {
        if (!isSendEnter(e)) return;
        const q = (s.query || "").trim() || ((s.ccFiles || []).length ? INGEST_ASK : "");
        if (!q) return;
        if (this.askNew(q) !== false) this.setState({ query: "" });
      },
      runQuery: () => {
        const q = (s.query || "").trim() || ((s.ccFiles || []).length ? INGEST_ASK : "");
        if (!q) return this.ccOpenChat();
        if (this.askNew(q) !== false) this.setState({ query: "" });
      },
      // Saved report cards' questions first, then the questions the portfolio is most often
      // asked. Every chip ASKS its question (Hussain, 8 Oct 2026): a card's chip used to open
      // the report page, and the same question then showed twice - once a page, once a query.
      // The report itself is under Reports in the navigator. One chip per question.
      pinned: (() => {
        const seen = new Set();
        const key = (q) => String(q || "").trim().toLowerCase().replace(/[?.!\s]+$/, "");
        return myCards.map((c) => ({ label: c.name || c.prompt, q: c.prompt || c.name }))
          .concat([
            "Which buildings put me at risk this month?",
            "What needs my approval today?",
            "Which vendors are blocked right now?"
          ].map((a) => ({ label: a, q: a })))
          .filter((p) => p.q && !seen.has(key(p.q)) && seen.add(key(p.q)))
          .map((p) => ({ label: p.label, run: () => this.askNew(p.q) }));
      })(),

      signedIn: s.signedIn, gated: !s.signedIn,
      f1: { o: s.frame === 0 ? 1 : 0, y: s.frame === 0 ? "0px" : (s.frame === 1 ? "-10px" : "10px") },
      f2: { o: s.frame === 1 ? 1 : 0, y: s.frame === 1 ? "0px" : (s.frame === 2 ? "-10px" : "10px") },
      f3: { o: s.frame === 2 ? 1 : 0, y: s.frame === 2 ? "0px" : (s.frame === 3 ? "-10px" : "10px") },
      f4: { o: s.frame === 3 ? 1 : 0, y: s.frame === 3 ? "0px" : (s.frame === 0 ? "-10px" : "10px"), pe: s.frame === 3 ? "auto" : "none" },
      f4items: [
        { name: "NABERS data pack", sub: "Bishopsgate Tower", icon: "ph-file-text" },
        { name: "ESOS data pack", sub: "Portfolio · Phase 4", icon: "ph-file-text" },
        { name: "Vendor scorecard", sub: "Meridian Lifts Ltd", icon: "ph-chart-bar" }
      ].map((p) => ({ ...p, click: () => this.setState({ authMode: "signin", authNotice: "Sign in to open " + p.name + "." }) })),
      f2items: [
        { label: "3 certificates expired", dot: "var(--st-risk)" },
        { label: "1 asset failure detected", dot: "var(--st-warn)" },
        { label: "Service charge estimated", dot: "var(--st-ok)" }
      ],

      costHeads: [
        { head: "Assets", body: "Maintained to replace, not retain" },
        { head: "Compliance", body: "Hundreds of building and vendor certificates, chased by hand" },
        { head: "Vendors", body: "Performance buried in reports and contracts" },
        { head: "Energy & ESG", body: "Ratings tied to lettability, evidence audited" },
        { head: "Life safety", body: "Named accountability" },
        { head: "Service charge", body: "Tenants audit the recovery" }
      ],

      noiImpacts: [
        { label: "NOI", icon: "ph-currency-circle-dollar" },
        { label: "Ratings", icon: "ph-lightning" },
        { label: "Risk", icon: "ph-scales" },
        { label: "Insurance", icon: "ph-shield-check" },
        { label: "Asset value", icon: "ph-trend-up" }
      ],

      doesCards: [
        { n: "01", name: "One door in", body: "Contracts, framework agreements, purchase orders, invoices, certificates, asset registers and half-hourly meter data are ingested through a single door into an ontology built for property — not a generic data lake with property fields bolted on." },
        { n: "02", name: "Agents on every discipline", body: "Compliance, energy, vendor performance, assets, work orders. Each runs on its own cadence, reads the same graph, and writes its findings with a chain of thought you can open." },
        { n: "03", name: "Priced, not reported", body: "Every deviation and potential deviation carries a financial estimate, and the platform integrates with your finance software so the number sits against the real ledger rather than beside it." },
        { n: "04", name: "You are the authority", body: "The agents take the operating. You take accountability for the building as a whole system — its performance, its risk, its value — deciding where it matters most and running the NOI end to end, rather than clearing a queue of fires." }
      ],

      flowSteps: [
        { n: "01", name: "Hoist Graph", body: "The property knowledge graph. Contracts, asset registers, certificates, invoices and half-hourly meter data enter through one door; a relationships agent links each cell to the clause that governs it.", bar: "var(--color-accent)", fg: "var(--color-text)", arrow: "block" },
        { n: "02", name: "Hoist Agents", body: "Compliance, energy, vendor, asset and work-order agents run against the graph on their own cadence and price what they find.", bar: "var(--color-accent)", fg: "var(--color-text)", arrow: "block" },
        { n: "03", name: "Hoisters", body: "Forward deployed engineers. We hoist buildings; Hoisters do the work — inside your operation, wiring the last feeds, resolving what the agents cannot, signing off the baseline.", bar: "var(--color-accent)", fg: "var(--color-text)", arrow: "block" },
        { n: "04", name: "Hoist Score", body: "How completely the portfolio is held in the graph. Coverage first, autonomy second: the score is what earns the agents more authority.", bar: "var(--st-ok)", fg: "var(--color-text)", arrow: "none" }
      ],
      flowOut: [
        { label: "NOI", pct: "86%" }, { label: "Autonomy", pct: "78%" }, { label: "Energy ratings", pct: "72%" },
        { label: "Safety", pct: "91%" }, { label: "Upskilling", pct: "64%" }
      ],
      coverageBands: [
        { range: "85 – 100", label: "Delegated", bg: "var(--color-accent)", fg: "var(--accent-ink)", border: "var(--color-accent)" },
        { range: "60 – 84", label: "Supervised", bg: "var(--color-accent-900)", fg: "var(--color-text)", border: "var(--color-accent-800)" },
        { range: "0 – 59", label: "Observed", bg: "transparent", fg: "var(--color-neutral-400)", border: "var(--color-divider)" }
      ],

      regPacks: [
        { country: "United Kingdom", body: "LOLER, EICR, Gas Safe CP12, asbestos re-inspection, L8 water. EUI benchmarked against CIBSE TM46." },
        { country: "United States", body: "Energy Star Portfolio Manager and ASHRAE Standard 100, with state and city benchmarking ordinances layered on top." },
        { country: "UAE", body: "No national benchmark, so the pack runs a rolling live comparison against every comparable building in your portfolio." },
        { country: "Singapore", body: "BCA Building Energy Benchmarking Report, with mandatory submission cycles tracked as obligations." }
      ],

      objections: [
        { q: "Is this another FM software?", a: "No. FM software records the work after someone decides to do it. Hoistra decides — it reads the portfolio, finds the exposure, prices it, and brings you the decision. It needs no cooperation from your FM provider, because it ingests the evidence directly rather than asking their system for a report." },
        { q: "Who is this meant for?", a: "The person accountable for NOI on a portfolio they do not operate day to day: asset and property managers, heads of real estate, owner-operators. Not the FM operative on site — Hoistra does not ask them to fill in a form." },
        { q: "Why do I need AI for this?", a: "Because the work is reading. A portfolio generates thousands of documents and millions of meter reads a month, and the exposure is always in the join between them: a lapsed certificate on the asset that is also burning 34% more energy than its peer group. No reporting layer finds that. Agents that read everything, every night, do." },
        { q: "Is my data secure and protected?", a: "Your Hoist Graph is single-tenant and scoped to the portfolios you hold. Meter consent is captured explicitly per MPAN and MPRN. Hoisters see only the buildings they are deployed to, and every read and write is logged with actor and timestamp in the Activity Log." },
        { q: "What happens to my existing systems?", a: "They stay. Hoistra ingests from your CMMS, finance system and document stores rather than replacing them, and writes back to finance. Nothing needs to be migrated before the first answer arrives." },
        { q: "How long before it is useful?", a: "The first Hoist Score lands during onboarding, on whatever has been ingested. Coverage grows from there, and the agents take on more as it does — you are not waiting on a completed data project to get the first decision." },
        { q: "What if the agents get it wrong?", a: "A Quality agent validates anything that carries consequence, and every finding opens to its full chain of thought — which source, which clause, which reading. Nothing dispatches on an agent's authority alone until you raise the autonomy level yourself." },
        { q: "Does this replace my team?", a: "It removes the reading, not the judgement. Teams that run on Hoistra spend their time on decisions and vendor negotiation instead of chasing certificates, which is why upskilling is one of the outcomes we hold ourselves to." }
      ].map((o, i) => {
        const open = s.openObj === i;
        return {
          q: o.q, a: o.a,
          fg: open ? "var(--color-accent)" : "var(--color-text)",
          icon: open ? "ph-minus" : "ph-plus",
          show: open ? "block" : "none",
          toggle: () => this.setState((p) => ({ openObj: p.openObj === i ? -1 : i }))
        };
      }),
      gateBlocks: [
        { name: "Hoist Graph", what: "The property knowledge graph", body: "Contracts, asset registers, certificates, invoices and half-hourly meter data, ingested through one door and linked cell to clause by a relationships agent." },
        { name: "Hoist Score", what: "Ingestion coverage → autonomy", body: "How completely your portfolio is represented in the Hoist Graph. The score is what earns the agents more authority: coverage first, autonomy second." },
        { name: "Hoisters", what: "Forward-deployed engineers", body: "We hoist buildings. Hoisters do the work — they sit inside your operation, wire up the feeds, and hand over a portfolio the agents can already read." }
      ],
      // The gate, the account menu and the change-password modal: logic/auth.js.
      ...this.authVals(s),

      currencies: ["GBP", "USD", "AED", "SGD", "AUD"].map((c) => ({
        label: { GBP: "£", USD: "$", AED: "AED", SGD: "S$", AUD: "A$" }[c],
        fg: c === this.shownCurrency() ? "var(--accent-ink)" : "var(--color-neutral-500)",
        bg: c === this.shownCurrency() ? "var(--color-accent)" : "transparent",
        pick: () => this.scopeSave({ currency: c, scCurPicked: true })
      })),

      customOpen: s.freq === "Custom",
      cFreq: s.cFreq, cDate: s.cDate, cTime: s.cTime,
      cFreqOpts: ["Every 15 min", "Every 30 min", "Hourly", "Every 6 hours", "Daily", "Weekly", "Monthly"],
      setCFreq: (e) => this.setState({ cFreq: e.target.value }),
      setCDate: (e) => this.setState({ cDate: e.target.value }),
      setCTime: (e) => this.setState({ cTime: e.target.value }),
      customSummary: s.cFreq + " from " + s.cDate + " at " + s.cTime,
      saveCustom: () => this.queueSaveCustom(),

      freqOpts: ["On demand", "30 min", "Hourly", "Nightly 02:00", "Custom"].map((o) => ({
        label: o,
        fg: o === s.freq ? "var(--color-accent)" : "var(--color-neutral-400)",
        border: o === s.freq ? "var(--color-accent)" : "var(--color-divider)",
        bg: o === s.freq ? "var(--color-accent-900)" : "transparent",
        pick: () => this.queueSetFreq(o)
      })),
      chanOpts: ["In-platform", "Email", "Push", "SMS"].map((o) => {
        const on = s.channels.includes(o);
        return {
          label: o,
          fg: on ? "var(--color-accent)" : "var(--color-neutral-500)",
          border: on ? "var(--color-accent)" : "var(--color-divider)",
          bg: on ? "var(--color-accent-900)" : "transparent",
          pick: () => this.queueToggleChannel(o)
        };
      }),

      // Portfolio P&L + Platform value: live from GET /api/value/summary the moment it
      // answers, the seed otherwise — and both cards say which they are showing. The
      // server derived every live figure from the store; a module or head it could not
      // price arrives as "—" with its reason, never as an invented number.
      // Before the value read answers: the modules, with "—" — never the sample ledger.
      pnlSaved: hmPnl ? hm.pnl.saved : "—",
      pnlSavedWord: hmPnl && hm.pnl.over ? "over budget to date" : "saved to date",
      pvTotal: hmValue ? hm.value.total : "—",
      pvTitle: "Platform value · " + (hmValue ? hm.value.year : String(new Date().getFullYear())),
      pvNote: hmValue ? "Live · " + hm.value.note : homeUnread,
      pvRows: hmValue
        ? hm.value.rows.map((r) => ({ head: r.head, detected: r.detected }))
        : VALUE_LEDGER.map((r) => ({ head: r.mod, detected: "—" })),
      // The Home card as the prototype lays it out: delivered value, the split against what is
      // still only detected, then cost and payback. Platform cost is the credits used (admins'
      // usage read); a credit carries no price on record, so payback has no figure to stand on.
      pvDelivered: hmValue ? hm.value.saved : "—",
      pvSub: "Delivered on actioned findings · " + (s.scPeriod && s.scPeriod !== "ytd" ? ((PERIOD_NAME[s.scPeriod] || "").toLowerCase() || s.scPeriod)
        : (hmValue ? hm.value.year : String(new Date().getFullYear()))),
      pvDetectedOpen: hmValue ? hm.value.open : "—",
      pvDeliveredPct: hmValue && hm.value.savedShare !== null ? Math.round(hm.value.savedShare * 100) + "%" : "0%",
      pvBarShow: !!(hmValue && hm.value.savedShare !== null),
      pvCost: s.usageRaw && s.usageRaw.totals && typeof s.usageRaw.totals.credits_total === "number"
        ? s.usageRaw.totals.credits_total.toLocaleString("en-GB") + (s.usageRaw.totals.credits_total === 1 ? " credit" : " credits") : "—",
      pvCostTip: "Credits used to date. A credit has no price on record, so payback cannot be worked out yet.",
      pvPayback: "—",
      // The Value Ledger track (logic/ledger.js): the card's figures are the ledger's own, by
      // stage, and the card opens the ledger page.
      ...this.ledgerVals(s, hm.exposure),
      pvOpen: () => this.ledgerOpen(),
      fValue: s.flow === "value",
      pvLedger: hmValue
        ? hm.value.rows.map((r) => ({
            mod: r.head, saved: r.saved, detected: r.detected,
            items: (r.items.length ? r.items : [{
              // A module with no line to show still explains itself in the ledger.
              what: r.counted ? "Nothing priced this year" : "No figure claimed",
              action: r.counted ? "The engines recorded no priced row" : "Not counted",
              detected: r.detected, saved: "", basis: r.note, est: false
            }]).map((i) => ({
              what: i.what, action: i.action, detected: i.detected, saved: i.saved,
              basis: i.basis, est: i.est ? "est." : "", estShow: i.est ? "inline" : "none"
            }))
          }))
        // Before the value read answers there is no ledger to open — never the sample one.
        : [],
      pnlTop: hmPnl
        // A tone only where the head has a budget to be over: anything else would be a
        // judgement against a number that does not exist.
        ? hm.pnl.rows.map((r) => ({ head: r.head, budget: r.budget, actual: r.actual, color: r.over ? "var(--st-risk)" : "var(--color-neutral-400)" }))
        : D.pnl.map((r) => ({ head: r.head, budget: "—", actual: "—", color: "var(--color-neutral-500)" })),
      pnlNote: hmPnl
        ? (hm.pnl.budgetConnected ? "Live · budget ledger, " + hm.pnl.budgetBuildings + (hm.pnl.budgetBuildings === 1 ? " building" : " buildings") + (hm.pnl.budgetSpan ? " · " + hm.pnl.budgetSpan : "")
          : "Live actuals · no budget ledger is connected yet")
        : homeUnread,
      pnlNoteShow: "block",
      cronCount: String(CRONS.filter((c) => c.action && !s.cronsGone.includes(c.text)).length),
      // Hoist Score: ingestion coverage per source, live when at least one source answered.
      // A bar with no source draws empty and says why in its tooltip.
      hoistScore: hmScore
        ? { value: hm.score.value === null ? "—" : String(hm.score.value), band: hm.score.band, gap: hm.score.gap, note: "Ingestion coverage across the Hoist Graph, read from the operations backend. At 85 the agents move from supervised to delegated dispatch on L3 assets." }
        : { value: "—", band: "Not read yet", gap: "", note: homeUnread },
      hoistBars: hmScore
        ? hm.score.bars.map((b) => ({
            key: b.key, label: b.label, short: b.short, val: b.val, note: b.note,
            pct: (b.pct === null ? 0 : b.pct) + "%",
            color: b.tone === "none" ? "var(--color-neutral-600)" : t(b.tone).color
          }))
        // The four sources with no figure: the bar is drawn empty, never at a sample percentage.
        : [
            { label: "Contracts and framework agreements", short: "Contracts" },
            { label: "Asset registers", short: "Assets" },
            { label: "Meter consent — MPAN / MPRN", short: "Meter consent" },
            { label: "Certificates and evidence", short: "Certificates" }
          ].map((b) => Object.assign(b, { val: "—", pct: "0%", color: "var(--color-neutral-600)", note: "not read yet" })),
      hoistScoreNote: hmScore ? hm.score.note : homeUnread,
      // Home restructure (14 Dec 2026): the score as one large figure in a ring — no
      // breakdown, no band. The ring is empty until there is a number.
      hoistScoreDash: (314.16 * Math.max(0, Math.min(100, Number(hmScore && hm.score.value) || 0)) / 100).toFixed(1) + " 999",
      // Exposure: what the regulation packs in scope would levy if nothing changes (homeLive).
      expTotal: hm.exposure && hm.exposure.answered ? hm.exposure.total : "—",
      expNote: hm.exposure && hm.exposure.answered ? hm.exposure.note : homeUnread,
      expTone: hm.exposure && hm.exposure.over ? "var(--st-risk)" : "var(--color-text)",
      // Every Home card opens something (Aasim, 14 Dec 2026): the three without a page of their
      // own ask the orchestrator the prototype's question; Decisions owed and Platform value
      // open the queue and the ledger.
      scoreOpen: () => this.askNew("What is driving my Hoist Score?"),
      expOpen: () => this.askNew("What is my regulatory exposure, by regulation pack?"),
      pnlOpen: () => this.askNew("Show my portfolio P&L against budget"),
      // Decisions owed to you: every open decision, Critical's ten and the rest; one cell each
      // (the first 60), the Critical ones filled. "—" until the queue has been read.
      owedN: qlm.live ? String(qBadge.owed) : "—",
      owedSub: qlm.live
        // Thirty at most (queueLive QUEUE_MAX). When more wait behind them the line says these
        // are the most urgent, so the figure is never read as the whole backlog.
        ? (qlm.more ? "The " + qBadge.owed + " most urgent · " + qBadge.total + " in Critical"
          : qBadge.total + " in Critical · " + Math.max(0, qBadge.owed - qBadge.total) + " more across modules")
        : (s.homeLoading ? "Reading the decision queue…" : "The decision queue has not been read yet"),
      owedCells: qlm.live
        ? decisionsOf(qPool).slice(0, 60).map((d, i) => ({ key: d.key, bg: i < qBadge.total ? "var(--st-risk)" : "var(--color-neutral-700)" }))
        : [],

      isBuildings: s.signedIn && s.view === "buildings",
      isBuilding: s.signedIn && s.view === "bld",
      useLegend: Object.keys(USE_TINT).map((k) => ({ label: k, color: USE_TINT[k].color, hatch: USE_TINT[k].hatch || "none" })),

      gCols: [],

      gNodes: (() => {
        const out = [];
        const CW = 2560;
        const clampL = (l, w) => Math.max(6, Math.min(CW - w - 6, parseFloat(l))) + "px";
        const shaped = (arr) => arr.map((n) => {
          const sq = n.shape === "square";
          return Object.assign({}, n, {
            labelLeft: clampL(n.labelLeft, parseFloat(n.labelW)),
            bx: n.files ? n.cx + n.r * 0.70 - 10 : 0,
            by: n.files ? n.cy - n.r * 0.70 - 10 : 0,
            bOp: n.files ? "1" : "0",
            bLeft: n.files ? (n.cx + n.r * 0.70 - 10) + "px" : "-999px",
            bTop: n.files ? (n.cy - n.r * 0.70 - 10) + "px" : "-999px",
            bText: n.files || "",
            circleR: sq ? 0 : n.r,
            rx: sq ? n.cx - n.r : 0, ry: sq ? n.cy - n.r : 0,
            rw: sq ? n.r * 2 : 0,
            rectOp: sq ? n.op : "0",
            hx: sq ? n.cx - n.r - 5 : 0, hy: sq ? n.cy - n.r - 5 : 0,
            hw: sq ? n.r * 2 + 10 : 0, haloOp: sq && n.halo ? "0.8" : "0"
          });
        });
        // The hand-placed positions, filled with real buildings. `gBuilding` holds a
        // name, so a saved selection can name a building this deployment does not have —
        // the live selection falls back to the first one drawn rather than to nothing.
        const HB = this.glHubs();
        const sel = this.glSelected();
        const selName = (sel && sel.name) || s.gBuilding;
        const selKid = s.gChild;
        const RAD = Math.PI / 180;

        this.glShared().forEach((sh) => {
          const mine = sh.links.indexOf(selName) > -1;
          out.push({
            cx: sh.cx, cy: sh.cy, r: sh.r,
            fill: mine ? "var(--color-accent-900)" : "var(--color-bg)",
            stroke: mine ? "var(--color-accent)" : "var(--color-neutral-700)",
            sw: mine ? "2" : "1.3", dash: "0", op: "1",
            glyph: "", glyphShow: "none", glyphSize: "10px", glyphFill: "transparent",
            glyphLeft: "0px", glyphTop: "0px", glyphW: "0px",
            labelLeft: (sh.cx - sh.r + 6) + "px", labelTop: (sh.cy - 18) + "px", labelW: (sh.r * 2 - 12) + "px",
            align: "center", wrap: "normal", pe: "auto",
            font: "var(--font-body)", fs: "11px",
            fg: mine ? "var(--color-text)" : "var(--color-neutral-300)",
            subFg: "var(--color-neutral-500)",
            label: sh.label, sub: sh.sub + " · " + sh.links.length + " hubs",
            click: () => this.setState({ gTable: sh.id })
          });
        });

        HB.forEach((h) => {
          const b = h.b;
          const on = h.name === selName;
          const r = on ? h.r + 6 : h.r;
          out.push({
            cx: h.cx, cy: h.cy, r: r,
            fill: on ? "var(--color-accent)" : "var(--color-accent-900)",
            stroke: "var(--color-accent)", sw: on ? "2.6" : "1.6", dash: "0", op: "1",
            glyph: "", glyphShow: "none", glyphSize: "11px", glyphFill: "transparent",
            glyphLeft: "0px", glyphTop: "0px", glyphW: "0px",
            labelLeft: (h.cx - r + 10) + "px", labelTop: (h.cy - 24) + "px", labelW: (r * 2 - 20) + "px",
            align: "center", wrap: "normal", pe: "auto",
            font: "var(--font-body)", fs: on ? "13px" : "12px",
            fg: on ? "var(--accent-ink)" : "var(--color-text)",
            subFg: on ? "var(--accent-ink)" : "var(--color-neutral-500)",
            label: h.name,
            // The building's own key and its floor count as recorded, not as computed.
            sub: (b.code || b.id || "") + (typeof b.floors === "number" ? " · " + b.floors + "f" : ""),
            // The badge counted vectorised files bound to this node. Nothing reachable
            // from this panel holds that, so it is absent rather than estimated.
            files: "",
            click: () => this.setState({ gBuilding: h.name, gChild: "asset", gTable: "building" })
          });

          CHILD_OF_BUILDING.forEach((k, i) => {
            const a = h.ang[i] * RAD;
            const cx = h.cx + Math.cos(a) * h.sat, cy = h.cy - Math.sin(a) * h.sat;
            const kOn = on && selKid === k.id;
            const t = GRAPH.find((g) => g.id === k.id);
            const rr = kOn ? 27 : on ? 23 : 18;
            out.push({
              cx: cx, cy: cy, r: rr,
              fill: kOn ? "var(--color-accent)" : "var(--color-bg)",
              stroke: "var(--color-accent)", sw: kOn ? "2.4" : on ? "1.5" : "1.2", dash: "0",
              op: on ? "1" : "0.66",
              glyph: k.glyph, glyphShow: "flex", glyphSize: on ? "10px" : "9px",
              glyphFill: kOn ? "var(--accent-ink)" : "var(--color-accent)",
              glyphLeft: (cx - rr) + "px", glyphTop: (cy - rr) + "px", glyphW: (rr * 2) + "px",
              labelLeft: (cx - 66) + "px", labelTop: (cy + rr + 5) + "px", labelW: "132px", align: "center",
              wrap: "nowrap", pe: on ? "auto" : "none",
              font: "ui-monospace, monospace", fs: "10.5px",
              fg: "var(--color-text)", subFg: "var(--color-neutral-500)",
              label: on ? t.tbl : "",
              // The relation, and beside it what this building actually has on that branch
              // — "?" where nobody counted it, which is not the same as none.
              sub: on && !kOn ? k.rel + " · " + this.glCountText(b, k.id) : "",
              files: "",
              click: () => this.setState({ gBuilding: h.name, gChild: k.id, gTable: k.id })
            });

            if (!kOn) return;
            const subs = SUB[k.id] || [];
            subs.forEach((sb, j) => {
              const spread = (j - (subs.length - 1) / 2) * 48 * RAD;
              const a2 = a + spread;
              const scx = h.cx + Math.cos(a2) * (h.sat + 158), scy = h.cy - Math.sin(a2) * (h.sat + 158);
              const st = GRAPH.find((g) => g.id === sb.id);
              out.push({
                cx: scx, cy: scy, r: 16,
                fill: sb.join ? "var(--color-accent-900)" : "var(--color-bg)",
                stroke: "var(--color-accent)", sw: "1.3", dash: sb.join ? "3 3" : "0", op: "1",
                glyph: sb.glyph, glyphShow: "flex", glyphSize: "9px", glyphFill: "var(--color-accent)",
                glyphLeft: (scx - 16) + "px", glyphTop: (scy - 16) + "px", glyphW: "32px",
                labelLeft: (scx - 72) + "px", labelTop: (scy + 21) + "px", labelW: "144px", align: "center",
                wrap: "nowrap", pe: "auto",
                font: "ui-monospace, monospace", fs: "10.5px", fg: "var(--color-text)",
                subFg: "var(--color-neutral-500)",
                label: st.tbl, sub: sb.on + " · " + this.glCountText(b, sb.id),
                files: "",
                click: () => this.setState({ gTable: sb.id })
              });
            });
          });
        });
        return shaped(out);
      })(),

      gEdges: (() => {
        const out = [];
        const HB = this.glHubs();
        const selNow = this.glSelected();
        const selName = (selNow && selNow.name) || s.gBuilding, selKid = s.gChild;
        const RAD = Math.PI / 180;

        this.glShared().forEach((sh) => {
          sh.links.forEach((nm) => {
            const h = HB.find((x) => x.name === nm);
            if (!h) return;
            const on = nm === selName;
            const dx = sh.cx - h.cx, dy = sh.cy - h.cy, L = Math.sqrt(dx * dx + dy * dy) || 1;
            out.push({
              d: "M" + (h.cx + (dx / L) * (h.r + 6)) + " " + (h.cy + (dy / L) * (h.r + 6)) +
                 " L" + (sh.cx - (dx / L) * sh.r) + " " + (sh.cy - (dy / L) * sh.r),
              stroke: on ? "var(--color-accent)" : "var(--color-neutral-700)",
              w: on ? "2" : "1.3", dash: "3 6", op: on ? "0.9" : "0.5"
            });
          });
        });

        HB.forEach((h) => {
          const on = h.name === selName;
          CHILD_OF_BUILDING.forEach((k, i) => {
            const a = h.ang[i] * RAD;
            const cx = h.cx + Math.cos(a) * h.sat, cy = h.cy - Math.sin(a) * h.sat;
            const kOn = on && selKid === k.id;
            const rr = kOn ? 27 : on ? 23 : 18;
            out.push({
              d: "M" + (h.cx + Math.cos(a) * (on ? h.r + 6 : h.r)) + " " + (h.cy - Math.sin(a) * (on ? h.r + 6 : h.r)) +
                 " L" + (cx - Math.cos(a) * rr) + " " + (cy + Math.sin(a) * rr),
              stroke: "var(--color-accent)", w: kOn ? "2.2" : on ? "1.5" : "1.2", dash: "0", op: on ? "1" : "0.55"
            });
            if (!kOn) return;
            (SUB[k.id] || []).forEach((sb, j) => {
              const subs = SUB[k.id];
              const a2 = a + (j - (subs.length - 1) / 2) * 48 * RAD;
              const scx = h.cx + Math.cos(a2) * (h.sat + 158), scy = h.cy - Math.sin(a2) * (h.sat + 158);
              const dx = scx - cx, dy = scy - cy, L = Math.sqrt(dx * dx + dy * dy) || 1;
              out.push({
                d: "M" + (cx + (dx / L) * rr) + " " + (cy + (dy / L) * rr) +
                   " L" + (scx - (dx / L) * 16) + " " + (scy - (dy / L) * 16),
                stroke: "var(--color-accent)", w: "1.5", dash: sb.join ? "3 4" : "0", op: "0.9"
              });
            });
          });
        });
        return out;
      })(),

      gEdgeLabels: [], /* relationships ride on the nodes and the schema panel */

      // Canonical destination table for whatever is selected, plus the three
      // snapshots behind it. Named by date and build so "which one am I taking"
      // needs no explanation.
      exportT: (() => {
        const n = GRAPH.find((x) => x.id === gTableId) || GRAPH[4];
        const b = this.glSelected();
        const t = this.glTable(n.id);
        const counted = typeof t.rows === "number";
        const rows = counted ? t.rows : 0;
        const cols = typeof t.columns === "number" ? t.columns : n.cols.length;
        return {
          name: t.table,
          // "?" rather than a number for a table this database does not have. The old panel
          // printed a formula's output here, so a table that did not exist still had rows.
          rows: counted ? NUM(rows) : "?",
          cols: String(cols),
          note: t.why,
          noteShow: t.why ? "block" : "none",
          basis: t.basis,
          basisShow: t.versions.length > 1 ? "block" : "none",
          download: () => counted
            ? this.flash(t.table + ".csv — " + NUM(rows) + " rows counted in "
                + t.table + ", every column resolved through the graph. Downloading now.")
            : this.flash("Nothing to export: " + t.why),
          downloadHistory: () => this.flash(t.versions.length > 1
            ? "Preparing " + t.table + " at each cutoff as one zip. Each is the set of rows "
              + "created before that time — a reconstruction from the live "
              + "table, not a stored build."
            : "No history for " + t.table + " — " + (t.why || "nothing to reconstruct from.")),
          // Counted at each cutoff, not scaled from a percentage. A table nobody has
          // written to since Friday shows the same figure four times, which is the truth
          // about that table rather than a fixed decline applied to every table alike.
          versions: t.versions.map((v) => ({
            label: v.label, note: v.note, rows: NUM(v.rows),
            delta: v.delta === null || v.delta === undefined ? "—"
              : v.delta === 0 ? "0" : (v.delta > 0 ? "+" : "") + v.delta,
            deltaFg: !v.delta ? "var(--color-neutral-500)"
              : v.delta < 0 ? "var(--color-neutral-400)" : "var(--st-ok)",
            bg: v.current ? "var(--color-accent-900)" : "transparent",
            fg: v.current ? "var(--color-text)" : "var(--color-neutral-300)",
            download: () => this.flash(t.table + " — " + v.label.toLowerCase() + ": "
              + NUM(v.rows) + " rows, " + v.note + ". Downloading as CSV.")
          })),
          versionsShow: t.versions.length ? "block" : "none",
          // A building is named beside the export only when one is selected; the export
          // itself is the whole table, and saying otherwise would misdescribe the file.
          scope: b ? "Whole table · " + b.name + " is the building in focus" : "Whole table"
        };
      })(),

      updateGraph: () => this.runAction("Update the graph", s.gBuilding),
      fUpdate: s.flow === "update",
      ug: (() => {
        const t = s.ugText || "";
        const low = t.toLowerCase();
        const b = s.gBuilding;
        // Read the instruction: which verb, which record, which document.
        const isRemove = /remov|delet|drop|take out|retire/.test(low);
        const isReplace = /replac|update|supersed|newer|new one|re-?issue/.test(low);
        const isCorrect = /correct|fix|wrong|change .*to|amend/.test(low);
        const verb = isRemove ? "REMOVE" : isCorrect ? "CORRECT" : isReplace ? "REPLACE" : "REPLACE";
        const target = /eicr/.test(low) ? "EICR — Landlord Supply"
          : /cp12|gas/.test(low) ? "Gas Safety (CP12)"
          : /loler|lift/.test(low) ? "LOLER Thorough Examination"
          : /asbestos/.test(low) ? "Asbestos Re-inspection"
          : /warrant/.test(low) ? "Warranty certificate"
          : /contract/.test(low) ? "FM framework agreement"
          : /meter|mpan/.test(low) ? "MPAN consent letter"
          : "EICR — Landlord Supply";
        const where = /an other/.test(low) ? "AN Other House" : /town hall/.test(low) ? "Town Hall"
          : /kingsway/.test(low) ? "Kingsway House" : /riverside/.test(low) ? "Riverside Court" : b;
        const plan = [];
        if (verb === "REMOVE") {
          plan.push({ tag: "REMOVE", what: target + " and its extracted rows", where: "documents · certificates — " + where });
          plan.push({ tag: "RECHECK", what: "Compliance position for " + where, where: "the obligation reopens as not on record" });
          plan.push({ tag: "RESCORE", what: "Hoist Score and coverage", where: "certificates coverage falls" });
        } else if (verb === "CORRECT") {
          plan.push({ tag: "CORRECT", what: "The value read from " + target, where: "the cell, not the file — the scan stays as filed" });
          plan.push({ tag: "AUDIT", what: "Original extraction kept alongside the correction", where: "activity log · actor and timestamp" });
          plan.push({ tag: "RESCORE", what: "Anything derived from that value", where: "expiry runway, risk band" });
        } else {
          plan.push({ tag: "REPLACE", what: target + " with the newer issue", where: "documents — " + where });
          plan.push({ tag: "SUPERSEDE", what: "Previous version retained, marked superseded", where: "nothing is destroyed — the old build stays exportable" });
          plan.push({ tag: "REBIND", what: "Re-vectorise and rebind to its column", where: "certificate type · re-scored" });
          plan.push({ tag: "RESCORE", what: "Expiry, risk band and Hoist Score", where: where + " · recomputed on apply" });
        }
        const TAGC = {
          REMOVE: ["var(--st-risk-bg)", "var(--st-risk)"], REPLACE: ["var(--color-accent-900)", "var(--color-accent)"],
          CORRECT: ["var(--color-accent-900)", "var(--color-accent)"], SUPERSEDE: ["var(--marker-tint)", "var(--color-neutral-300)"],
          REBIND: ["var(--marker-tint)", "var(--color-neutral-300)"], RECHECK: ["var(--color-neutral-900)", "var(--color-neutral-400)"],
          RESCORE: ["var(--color-neutral-900)", "var(--color-neutral-400)"], AUDIT: ["var(--color-neutral-900)", "var(--color-neutral-400)"]
        };
        return {
          asking: !s.ugParsed, confirming: !!s.ugParsed, text: t,
          setText: (e) => this.setState({ ugText: e.target.value }),
          examples: [
            "Replace the EICR for AN Other House with the new one",
            "Remove the duplicate CP12 on Town Hall",
            "The expiry on the asbestos survey is wrong — correct it"
          ].map((x) => ({ label: x, pick: () => this.setState({ ugText: x }) })),
          parse: () => this.setState({ ugParsed: true }),
          back: () => this.setState({ ugParsed: false }),
          plan: plan.map((p) => ({ tag: p.tag, what: p.what, where: p.where,
            tagBg: (TAGC[p.tag] || TAGC.RESCORE)[0], tagFg: (TAGC[p.tag] || TAGC.RESCORE)[1] })),
          docName: target + " — " + where + ".pdf",
          docMeta: verb === "REMOVE" ? "on file since 14 Jul 2026 · 1.2 MB · this is the file that would go"
            : "matched from your last ingestion · 2.4 MB · issued 28 Aug 2026",
          viewDoc: () => this.flash("Opening " + target + " for " + where + " — the file this change acts on, read-only."),
          consequence: verb === "REMOVE"
            ? "Removal is reversible for 30 days and the old build stays exportable. Confirm the file above is the right one."
            : "Nothing is overwritten. The current version becomes the canonical row; the previous one is kept and stays in the snapshot history.",
          apply: () => this.setState({ flow: null, ugParsed: false, ugText: "",
            flowDone: verb === "REMOVE"
              ? target + " removed from " + where + ". The obligation is back on the compliance queue and coverage has been rescored. Reversible for 30 days."
              : verb === "CORRECT"
                ? "Corrected on " + where + ". The original extraction is kept beside it, and everything derived from that value has been recomputed."
                : target + " replaced on " + where + ". Re-vectorised, rebound to its column and rescored — the previous issue is marked superseded, not deleted." })
        };
      })(),

      isVP: s.signedIn && s.view === "vp",
      // Calls the scoring endpoints directly. It used to go through runAction(), which
      // matched no action spec and handed the words to the chat — the button asked a
      // question and nothing was ever scored.
      vpRebuild: () => this.vpRebuildNow(),
      vpRebuilding: !!s.vpRebuilding,
      vpRebuildLabel: s.vpRebuilding ? "Scoring…" : "Rebuild scorecards",
      vpRebuildNote: s.vpRebuildNote || "",
      vpExtras: vendorsExtrasBanner(s.vpExtras),
      // Work orders scoring is holding back. The flag is sticky and the scoring fetch skips
      // flagged rows, so without a control here the only way to release one was a hand-written
      // UPDATE — which is what a reader had to do on 24 Sep when a comparison bug flagged the
      // only two work orders the one confirmed vendor had.
      vpConflicts: (vm.conflicts || []).map((cf) => ({
        woCode: cf.woCode,
        fields: cf.fields,
        summary: cf.summary,
        // Both readings, side by side. The choice is between two records, so the page shows
        // the records rather than asking for a verdict on a code.
        sides: cf.sides,
        busy: s.vpResolving === cf.woCode,
        acceptStored: () => this.vpResolveConflict(cf.woCode, "stored"),
        acceptIncoming: () => this.vpResolveConflict(cf.woCode, "incoming")
      })),
      vpConflictsShow: (vm.conflicts || []).length ? "block" : "none",
      vpConflictsTitle: (vm.conflicts || []).length === 1
        ? "1 work order held out of scoring"
        : (vm.conflicts || []).length + " work orders held out of scoring",
      vpResolveNote: s.vpResolveNote || "",
      // Where the page's figures came from, said on the page itself. The same pill the
      // compliance console carries: nothing here is seed data, so when the service has not
      // answered the page says so rather than filling itself in.
      vpSourceLabel: vm.live
        ? "Live" + (s.vpError ? " · refresh failed" : "")
        : s.vpLoading ? "Reading…" : "No data · backend unreachable",
      vpSourceDot: vm.live ? (s.vpError ? "var(--st-warn)" : "var(--st-ok)")
        : s.vpLoading ? "var(--color-neutral-500)" : "var(--st-warn)",
      vpSourceDetail: s.vpError || (s.vpLoadedAt ? "Read at " + fmtTime(s.vpLoadedAt) : ""),
      vpRetryShow: !s.vpLoading && (!vm.live || !!s.vpError) ? "inline" : "none",
      vpRetry: () => this.vpRetryNow(),
      // When the scorecards were last cut, from the newest card. No read returns that column
      // today, so this reads "—" rather than a time nothing on the record supports.
      vpLastRebuild: vm.lastRebuild ? fmtTime(vm.lastRebuild) : "—",
      // Nothing answered, or it answered with no vendors: two different sentences, neither
      // of them a directory of invented contractors.
      vpEmptyShow: VD.vendors.length ? "none" : "block",
      vpBodyShow: VD.vendors.length ? "grid" : "none",
      vpEmptyTitle: vm.live ? "No vendors on the register" : s.vpLoading ? "Reading the register…" : "Vendor records couldn\u2019t be loaded",
      vpEmptyNote: vm.live
        ? "No vendor with a scorecard or a contract parameter set is on record for this company. Ingest a signed contract or run the monthly scoring job, and the directory fills from what it writes."
        : s.vpLoading ? "Nothing is shown until it answers."
        // Plain words; the server's message is the small detail line (17 Nov 2026).
        : "The figures on this page could not be loaded — " + plainFailure(s.vpError).text + ". Nothing is shown in their place.",
      vpEmptyDetail: vm.live || s.vpLoading ? "" : (s.vpError || ""),
      vpEmptyIcon: vm.live ? "ph-users-three" : s.vpLoading ? "ph-circle-notch" : "ph-plugs",
      // The weights the engine scored against, or nothing. Quoting a set of numbers the
      // backend never sent would be the one place on this page a person cannot check.
      vpWeights: () => this.flash(vm.weightsText
        || "Scoring weights could not be loaded — there are no weights to report."),
      vpTiles: (() => {
        // Every figure is the model's, and the model leaves null whatever no read sourced.
        // A count is never inferred from an empty directory: "0 blocked" and "nothing has
        // loaded" are different statements and only the first is a fact about the register.
        const blocked = vm.tiles.blocked;
        const held = vm.tiles.held;
        const defaults = vm.tiles.defaults;
        const L1 = vm.tiles.L1;
        const pending = vm.tiles.pending;
        const critical = vm.tiles.critical;
        // The rail keeps the tile's identity; the figure goes grey when there is no figure.
        // A red "—" reads as a red number at a glance, which is the opposite of what it says.
        const fg = (n, colour) => (n === null || n === undefined ? "var(--color-neutral-400)" : colour);
        // A card opens its list in place, as the Compliance page's do (logic/vendorsQueue.js);
        // the same card again, or "Back", closes it.
        const card = (id, t) => Object.assign(t, {
          click: () => this.vpQueueOpen(id), active: s.vpQueue === id,
          bg: s.vpQueue === id ? "var(--color-accent-900)" : "var(--color-surface)",
          edge: s.vpQueue === id ? "var(--color-accent)" : "transparent"
        });
        return [
          card("blocked", { value: N(blocked), label: "Vendors blocked", hint: "ceiling of 60 applies", color: "var(--st-risk)", fg: fg(blocked, "var(--st-risk)") }),
          card("pending", { value: N(pending), label: "Pending tasks", hint: "awaiting your decision", color: "var(--st-warn)", fg: fg(pending, "var(--st-warn)") }),
          card("critical", { value: N(critical), label: "Pending critical", hint: "L1 assets · act first", color: "var(--st-risk)", fg: fg(critical, "var(--st-risk)") }),
          card("l1", { value: N(L1), label: "L1 breaches", hint: "weighted 3× · this period", color: "var(--st-risk)", fg: fg(L1, "var(--st-risk)") }),
          card("held", { value: N(held), label: "Invoice lines held", hint: "fail the rate schedule", color: "var(--st-warn)", fg: fg(held, "var(--st-warn)") }),
          card("defaults", { value: N(defaults), label: "Terms on default", hint: "not in any contract", color: "var(--st-warn)", fg: fg(defaults, "var(--st-warn)") })
        ];
      })(),

      ...this.vpQueueVals(),
      vpStats: (() => {
        const vendors = VD.vendors, V = VD.V;
        const rec = (id) => V[id] || {};
        const byPkg = {};
        vendors.forEach((v) => { byPkg[VD.pkgOf(v.id)] = (byPkg[VD.pkgOf(v.id)] || []).concat([v]); });
        const bar = (n, max) => (n === null || n === undefined ? "0%" : Math.round((n / Math.max(1, max)) * 100) + "%");
        const pkgMax = Math.max.apply(null, [1].concat(Object.keys(byPkg).map((k) => byPkg[k].length)));

        // Contract expiry dates, matched invoice lines and open work orders have no read
        // endpoint on this service, so the model holds null for them and the row shows "—".
        // The rest are counted from what answered.
        const expiringV = [];
        const expiring = vm.counts.expiring;
        const heldLines = vm.counts.heldLines;
        const totalLines = vm.counts.invoiceLines;
        const approvedLines = vm.counts.approvedLines;
        const woOpen = vm.counts.workordersOpen;
        const termsRead = vm.counts.termsRead;
        const termsDefault = vm.counts.termsDefault;
        const contractsN = vm.counts.contracts;

        // A count of an empty directory is only a fact once the directory has answered.
        // Until it does, every tally reads "—" rather than a confident zero.
        const cnt = (n) => (vm.live ? String(n) : "—");
        // A dash is never green or red. Colour states a position; an unsourced row has none.
        const tone = (n, colour) => (n === null || n === undefined ? "var(--color-neutral-400)" : colour);
        const cntTone = (colour) => (vm.live ? colour : "var(--color-neutral-400)");
        const scoredV = vendors.filter((v) => V[v.id] && vpScore(v.id).score !== null);
        const avgS = scoredV.length ? Math.round(scoredV.reduce((q, v) => q + vpScore(v.id).score, 0) / scoredV.length) : null;
        const band = (lo, hi) => scoredV.filter((v) => { const n = vpScore(v.id).score; return n >= lo && n <= hi; });
        const lowest = scoredV.slice().sort((a, b) => vpScore(a.id).score - vpScore(b.id).score)[0] || vendors[0] || null;
        const thinnest = vendors.filter((v) => V[v.id]).slice().sort((a, b) => V[a.id].contract.read - V[b.id].contract.read)[0] || vendors[0] || null;
        const idOf = (v) => (v ? v.id : firstId);
        const byAccred = (a) => vendors.filter((v) => v.accred === a);
        const mostRead = vendors.filter((v) => V[v.id]).slice().sort((a, b) => V[b.id].contract.read - V[a.id].contract.read)[0] || null;
        const heldOf = (v) => (rec(v.id).invoices || []).filter((i) => i.status === "Held" || i.status === "Disputed").length;
        const mostHeld = vendors.slice().sort((a, b) => heldOf(b) - heldOf(a))[0] || null;
        const cleanest = vendors.filter((v) => (rec(v.id).invoices || []).length && !heldOf(v))[0] || mostRead;

        return [
          {
            value: N(avgS), label: "Avg score",
            click: () => this.setState({ vpVendor: idOf(lowest), vpTab: 0 }),
            rows: [
              { label: "85 and above", n: cnt(band(85, 100).length), color: cntTone("var(--st-ok)"), bar: bar(band(85, 100).length, scoredV.length), click: () => this.setState({ vpVendor: idOf(band(85, 100)[0] || vendors[0]), vpTab: 0 }) },
              { label: "70 to 84", n: cnt(band(70, 84).length), color: cntTone("var(--st-warn)"), bar: bar(band(70, 84).length, scoredV.length), click: () => this.setState({ vpVendor: idOf(band(70, 84)[0] || vendors[0]), vpTab: 0 }) },
              { label: "Below 70", n: cnt(band(0, 69).length), color: cntTone("var(--st-risk)"), bar: bar(band(0, 69).length, scoredV.length), click: () => this.setState({ vpVendor: idOf(lowest), vpTab: 0 }) }
            ]
          },
          {
            value: cnt(vendors.length), label: "Vendors",
            click: () => this.setState({ vpVendor: idOr("v1", firstId), vpTab: 0 }),
            // Without Compliance the accreditation split is not this module's: the vendors are
            // counted by score instead, and a block stays a block.
            rows: ccOn ? [
              { label: "Fully accredited", n: cnt(byAccred("Current").length), color: cntTone("var(--st-ok)"), bar: bar(byAccred("Current").length, vendors.length), click: () => this.setState({ vpVendor: idOr("v3", idOf(byAccred("Current")[0] || vendors[0])), vpTab: 3 }) },
              { label: "Expiring", n: cnt(byAccred("Expiring").length), color: cntTone("var(--st-warn)"), bar: bar(byAccred("Expiring").length, vendors.length), click: () => this.setState({ vpVendor: idOr("v6", idOf(byAccred("Expiring")[0] || vendors[0])), vpTab: 3 }) },
              { label: "Lapsed", n: cnt(byAccred("Lapsed").length), color: cntTone("var(--st-risk)"), bar: bar(byAccred("Lapsed").length, vendors.length), click: () => this.setState({ vpVendor: idOr("v2", idOf(byAccred("Lapsed")[0] || vendors[0])), vpTab: 3 }) }
            ] : [
              { label: "Scored", n: cnt(scoredV.length), color: cntTone("var(--st-ok)"), bar: bar(scoredV.length, vendors.length), click: () => this.setState({ vpVendor: idOf(scoredV[0] || vendors[0]), vpTab: 0 }) },
              { label: "Not scored", n: cnt(vendors.length - scoredV.length), color: cntTone("var(--st-warn)"), bar: bar(vendors.length - scoredV.length, vendors.length), click: () => this.setState({ vpVendor: idOf(vendors.find((v) => scoredV.indexOf(v) < 0) || vendors[0]), vpTab: 0 }) },
              { label: "Blocked", n: cnt(vendors.filter(capOf).length), color: cntTone("var(--st-risk)"), bar: bar(vendors.filter(capOf).length, vendors.length), click: () => this.setState({ vpVendor: idOf(vendors.filter(capOf)[0] || vendors[0]), vpTab: 0 }) }
            ]
          },
          {
            value: cnt(Object.keys(byPkg).length), label: "Packages",
            click: () => this.flash("Vendors are grouped by service package. A package with a single vendor is a single point of failure — worth a second " + (ccOn ? "accredited " : "") + "contractor before the next renewal."),
            rows: Object.keys(byPkg).map((k) => ({
              label: k, n: cnt(byPkg[k].length),
              color: byPkg[k].some(capOf) ? "var(--st-risk)" : byPkg[k].length === 1 ? "var(--st-warn)" : "var(--st-ok)",
              bar: bar(byPkg[k].length, pkgMax),
              click: () => this.setState({ vpVendor: byPkg[k][0].id, vpTab: 0 })
            }))
          },
          {
            value: N(contractsN), label: "Contracts",
            click: () => this.setState({ vpVendor: idOr("v1", idOf(mostRead)), vpTab: 1 }),
            rows: [
              { label: "Terms read from document", n: N(termsRead), color: tone(termsRead, "var(--st-ok)"), bar: bar(termsRead, (termsRead || 0) + (termsDefault || 0)), click: () => this.setState({ vpVendor: idOr("v3", idOf(mostRead)), vpTab: 1 }) },
              { label: "On platform default", n: N(termsDefault), color: tone(termsDefault, "var(--st-warn)"), bar: bar(termsDefault, (termsRead || 0) + (termsDefault || 0)), click: () => this.setState({ vpVendor: idOf(thinnest), vpTab: 1 }) },
              // Nothing lists a contract's expiry date, so this is never green-because-none:
              // an unsourced figure is grey, the colour the rest of the page uses for "—".
              { label: "Expiring this year", n: N(expiring), color: expiring === null || expiring === undefined ? "var(--color-neutral-400)" : expiring ? "var(--st-warn)" : "var(--st-ok)", bar: bar(expiring, vendors.length), click: () => this.setState({ vpVendor: expiringV.length ? expiringV[0].id : idOr("v1", firstId), vpTab: 1 }) }
            ]
          },
          {
            value: N(totalLines), label: "Commercial orders",
            click: () => this.setState({ vpVendor: idOr("v1", idOf(mostHeld)), vpTab: 4 }),
            rows: [
              { label: "Approved as charged", n: N(approvedLines), color: tone(approvedLines, "var(--st-ok)"), bar: bar(approvedLines, totalLines || approvedLines), click: () => this.setState({ vpVendor: idOr("v3", idOf(cleanest)), vpTab: 4 }) },
              { label: "Held or disputed", n: N(heldLines), color: tone(heldLines, "var(--st-risk)"), bar: bar(heldLines, totalLines || heldLines), click: () => this.setState({ vpVendor: idOr("v1", idOf(mostHeld)), vpTab: 4 }) },
              { label: "Work orders open", n: N(woOpen), color: "var(--color-neutral-400)", bar: bar(woOpen, woOpen || 1), click: () => this.openModule("ops") }
            ]
          }
        ];
      })(),
      // The directory, searched and filtered rather than scrolled (12 Oct 2026). Every row is
      // shaped once with what the filters test, then narrowed; each filter's count is the search
      // narrowed by that filter alone, so pressing one never changes its own number.
      ...(() => {
      const dirRows = VD.vendors.map((v) => {
        const R = VD.V[v.id];
        // The compliance engine's coverage figure when it has one for this vendor, otherwise
        // counted from the accreditations on the record. Coverage is a fraction of what the
        // vendor's work requires: with no requirement on record there is no fraction, and
        // "0%" would read as a vendor missing all of its cover — a different fact from a
        // register that was never told what this vendor needs.
        const req = v.covReq !== undefined ? v.covReq : (R ? R.certs.filter((c) => c.req !== "Preferred").length : 0);
        const on = v.covOn !== undefined ? v.covOn : (R ? R.certs.filter((c) => c.req !== "Preferred" && (c.status === "Current" || c.status === "Expiring")).length : 0);
        const cov = v.cov !== undefined ? v.cov : (req ? Math.round((on / req) * 100) : null);
        const capped = capOf(v);
        const active = vpV && vpV.id === v.id;
        const sc = vpScore(v.id);
        const n = sc.score;
        const draft = !!(R && R.contract && R.contract.id && !R.contract.confirmed);
        return {
          // Without Compliance a capped vendor reads Blocked: the status stays, the lapse behind
          // it does not, and neither does the coverage column (covShow).
          name: v.name, meta: ccOn ? (v.meta || "") : String(v.meta || "").split(" · ").filter((x) => !/accreditation/i.test(x)).join(" · "),
          cap: capped ? (ccOn ? "ceiling 60 — mandatory lapse" : "blocked") : "", capShow: capped ? "block" : "none", capFg: "var(--st-risk)",
          capTag: ccOn ? "· ceiling 60" : "· blocked",
          covShow: ccOn,
          score: N(n), trend: v.trend,
          scoreFg: n === null ? "var(--color-neutral-500)" : n >= 85 ? "var(--st-ok)" : n >= 70 ? "var(--st-warn)" : "var(--st-risk)",
          cov: cov === null ? "—" : cov + "%", covFrac: req ? on + "/" + req : "—",
          covBar: cov === null ? "0%" : cov + "%",
          covFg: cov === null ? "var(--color-neutral-500)" : cov >= 90 ? "var(--st-ok)" : cov >= 60 ? "var(--st-warn)" : "var(--st-risk)",
          edge: capped ? "var(--st-risk)" : (v.score !== null && v.score >= 85) ? "var(--st-ok)" : "var(--st-warn)",
          bg: active ? "var(--color-accent-900)" : "transparent",
          pick: () => this.setState({ vpVendor: v.id, vpTab: 0 }),
          // A draft contract says so here: scoring refuses a draft, and "not scored" alone
          // never said why. Only a set with an id has anything to confirm.
          termsShow: draft ? "inline-flex" : "none",
          termsNote: draft ? (R.contract.readNothing ? "No terms read — review before confirming" : "Terms not confirmed") : "",
          termsTitle: draft ? "Scoring is blocked until this vendor's contract terms are confirmed. Opens the terms so you can review and confirm them." : "",
          goConfirm: (e) => { if (e && e.stopPropagation) e.stopPropagation(); this.vpGoConfirm(v.id); },
          active: !!active,
          // What the filters read. "Needs action" is the directory's own red/amber: blocked or
          // capped, scored below 80, or terms waiting to be confirmed before it can be scored.
          _needs: capped || !!v.blocked || (n !== null && n < 80) || draft,
          _unscored: n === null,
          _blocked: capped || !!v.blocked,
          _words: (v.name + " " + (v.meta || "")).toLowerCase()
        };
      });
      const q = String(s.vpDirQ || "").trim().toLowerCase();
      const searched = dirRows.filter((r) => !q || r._words.indexOf(q) > -1);
      const FILTERS = [["All", () => true], ["Needs action", (r) => r._needs], ["Not scored", (r) => r._unscored], ["Blocked", (r) => r._blocked]];
      const on = FILTERS.find((f) => f[0] === s.vpDirFilter) || FILTERS[0];
      const shown = searched.filter(on[1]);
      const plural = (k) => k + (k === 1 ? " vendor" : " vendors");
      return {
        // The page's words follow the module: without Compliance there is no coverage to name.
        vpIntro: ccOn
          ? "Contract terms, monthly scorecards, compliance coverage and invoice checking for every vendor serving your buildings. No score is asserted — each one decomposes to the clause it was measured against and the work orders behind it."
          : "Contract terms, monthly scorecards and invoice checking for every vendor serving your buildings. No score is asserted — each one decomposes to the clause it was measured against and the work orders behind it.",
        vpDirCols: ccOn ? "score · coverage" : "score",
        vpDirPh: ccOn ? "Search vendors, contracts, accreditation" : "Search vendors, contracts",
        vpDirFoot: ccOn ? "Coverage is the accreditation types a vendor holds against those its work requires. A mandatory lapse caps the score at 60." : "",
        vpList: shown,
        vpDirCount: shown.length === dirRows.length ? plural(dirRows.length) : shown.length + " of " + plural(dirRows.length),
        vpDirQ: s.vpDirQ || "",
        vpDirSetQ: (e) => this.setState({ vpDirQ: String((e && e.target ? e.target.value : e) || "").slice(0, 80) }),
        vpDirChips: FILTERS.map(([label, test]) => ({
          label: label, count: searched.filter(test).length, on: on[0] === label,
          pick: () => this.setState({ vpDirFilter: label })
        })),
        vpDirEmpty: shown.length ? "" : dirRows.length
          ? "No vendor matches" + (q ? " “" + (s.vpDirQ || "").trim() + "”" : "") + (on[0] !== "All" ? " in " + on[0] : "") + "."
          : "",
        vpDirClear: () => this.setState({ vpDirQ: "", vpDirFilter: "All" })
      };
      })(),
      // The count on each tab is the number of rows behind it. An empty tab counts 0 — it
      // never borrows the five components a scorecard would have had.
      //
      // Each tab carries its own id, so Accreditations (5) and Buildings served (6) sit beside
      // Coverage on screen while every existing link into Invoices (4) keeps its number.
      //
      // Coverage (3), Accreditations (5) and Buildings served (6) are the compliance register's
      // view of the vendor: an instance without Compliance has none of the three, and a tab left
      // on one of them (a link, a switch of instance) opens the Scorecard instead (vpTab below).
      vpTabs: [["Scorecard", SC.rows.length, 0], ["Contract terms", (vpR ? vpR.terms.length : 0), 1], ["Evidence", (vpEvm ? (vpEvm.status === "loading" && !vpEvm.jobs.length ? "…" : vpEvm.jobs.length) : 0), 2], ["Coverage", (vpR ? vpR.certs.length : 0), 3], ["Accreditations", vpCC.live === false ? "—" : vpCC.certs.length, 5], ["Buildings served", vpCC.live === false ? "—" : vpCC.rec ? vpCC.rec.serves.length : 0, 6], ["Invoices", (vpR ? (vpR.invoicesError ? "—" : vpR.invoices.length) : 0), 4]].filter((t) => ccOn || VP_CC_TABS.indexOf(t[2]) < 0).map((t) => ({
        label: t[0], n: String(t[1]),
        edge: vpTab === t[2] ? "var(--color-accent)" : "transparent",
        fg: vpTab === t[2] ? "var(--color-accent)" : "var(--color-neutral-500)",
        pick: () => this.setState({ vpTab: t[2] })
      })),
      vpPaneScore: vpTab === 0, vpPaneTerms: vpTab === 1, vpPaneEvidence: vpTab === 2,
      vpPaneCerts: vpTab === 3, vpPaneInv: vpTab === 4,
      // The vendor's accreditations as the Compliance register holds them — each with the three
      // checks — and the buildings it serves. One place for a vendor, not a second copy under
      // Compliance (Hussain, 7 Oct 2026).
      vpPaneAccred: vpTab === 5, vpPaneServed: vpTab === 6,
      vpAccredRows: vpCC.certs.map((c) => this.ccCertRowVals(c, vpCC.CC)),
      vpAccredKey: vpV ? "vendor:" + vpV.id : "",
      vpCCPending: vpCC.live === false,
      vpServedRows: (vpCC.rec ? vpCC.rec.serves : []).map((name) => {
        const b = vpCC.CC.buildings.find((x) => x.name === name) || null;
        const tone = !b ? "none" : b.blocked || b.high ? "risk" : b.med ? "warn" : "ok";
        // Assigned by an admin (vendorBuildings.js), named on its certificates, or both.
        const rec = vpCC.rec;
        const isAssigned = (rec.assigned || []).indexOf(name) > -1;
        const onCerts = (vpCC.CC.certs || []).some((c) => c.kind === "building" && c.holder === name
          && ((rec.id && c.vendorId && String(c.vendorId) === String(rec.id)) || c.vendor === rec.name));
        // The id the assignment was stored with, never a name lookup (second review).
        const bid = (rec.assignedIds || {})[name] || this.iBuildingIdFor(name);
        const key = rec.id + "|" + bid;
        return {
          tag: isAssigned ? (onCerts ? "Assigned · on certificates" : "Assigned") : "On certificates",
          assigned: isAssigned,
          unassignBusy: s.vbBusyKey === key,
          unassign: isAssigned && this.vhCan(s) && rec.id && bid ? async () => {
            if (this.state.vbBusyKey) return;
            this.setState({ vbBusyKey: key });
            const r = await this.vbUnassign(rec.id, bid);
            this.setState({ vbBusyKey: null });
            this.flash(r.ok ? rec.name + " is no longer assigned to " + name + "." : "Not unassigned — " + r.error + ".");
          } : null,
          name: name, state: b ? (b.state || "—") : "—",
          cov: b ? b.cov + "%" : "—", frac: b ? b.on + "/" + b.req : "—",
          covFg: !b ? "var(--color-neutral-500)" : b.cov >= 60 ? "var(--st-ok)" : b.cov >= 30 ? "var(--st-warn)" : "var(--st-risk)",
          certs: b ? String(b.certs) : "—",
          status: !b ? "Not in scope" : b.blocked ? b.blocked + " blocked" : b.high ? b.high + " high risk" : b.med ? b.med + " medium risk" : "Clear",
          statusBg: tone === "none" ? "var(--color-neutral-900)" : "var(--st-" + tone + "-bg)",
          statusFg: tone === "none" ? "var(--color-neutral-400)" : "var(--st-" + tone + ")",
          // A building Compliance does not list yet (assigned, nothing on file) has no record to
          // open there; opening it fell back to the first building (second review).
          open: b ? () => { if (typeof window !== "undefined" && window.scrollTo) window.scrollTo(0, 0); this.setState({ view: "cc", ccPivot: "buildings", ccFocus: { kind: "building", name: name }, ccTab: 0, ccQueue: null, ccQueueOpenId: null }); } : null
        };
      }),
      // Assign the vendor to a building from its Buildings served tab: an admin in User view, a
      // vendor with a record, a building it is not on yet. Hidden where the database is not set
      // up for assignments (vendorBuildings.js).
      vpAssign: (() => {
        const rec = vpCC.rec;
        // A vendor with nothing on file has no register record: the live directory's own id
        // (never a sample vendor's) is the vendor to assign (second review).
        const vid = (rec && rec.id) || (this.vpIsLive() && vpV && vpV.id ? vpV.id : null);
        const vname = (rec && rec.name) || (vpV && vpV.name) || "The vendor";
        if (!vid || !this.vhCan(s) || s.vbAvailable === false) return null;
        const on = (rec && rec.serves) || [];
        const rows = this.iBuildingRows().filter((b) => b.id);
        const opts = rows.map((b) => b.name).filter((nm) => on.indexOf(nm) < 0).sort((x, y) => x.localeCompare(y));
        const value = opts.indexOf(s.vpAssignName) > -1 ? s.vpAssignName : "";
        return {
          opts: opts, value: value, busy: !!s.vpAssignBusy,
          empty: rows.length ? "On every building already" : "The buildings list has not loaded",
          pick: (e) => this.setState({ vpAssignName: e && e.target ? e.target.value : e }),
          run: async () => {
            const nm = this.state.vpAssignName;
            const bid = nm ? this.iBuildingIdFor(nm) : null;
            if (!bid || this.state.vpAssignBusy) return;
            this.setState({ vpAssignBusy: true });
            const r = await this.vbAssign(vid, [bid], "manual");
            this.setState({ vpAssignBusy: false, vpAssignName: r.ok ? "" : nm });
            this.flash(r.ok ? vname + " is assigned to " + nm + "." : "Not assigned — " + r.error + ".");
          }
        };
      })(),
      vp: (() => {
        const v = vpV, R = vpR;
        if (!v || !R) return {};
        const evm = vpEvm;
        const capped = capOf(v);
        // Seed: the cap is a rule applied here. Live: the engine says whether it capped the
        // published score (block_capped); a block raised after the card was cut shows as a
        // note, not as a recomputed number.
        const capApplied = R.capApplied !== undefined ? R.capApplied : capped;
        const req = R.certs.filter((c) => c.req !== "Preferred");
        const onFile = req.filter((c) => c.status === "Current" || c.status === "Expiring");
        const missing = R.certs.filter((c) => c.status === "Not on record" || c.status === "Lapsed");
        const TAGS = {
          Current: ["var(--st-ok-bg)", "var(--st-ok)"], Expiring: ["var(--st-warn-bg)", "var(--st-warn)"],
          Lapsed: ["var(--st-risk-bg)", "var(--st-risk)"], "Not on record": ["var(--color-neutral-900)", "var(--color-neutral-400)"],
          Held: ["var(--st-warn-bg)", "var(--st-warn)"], Disputed: ["var(--st-risk-bg)", "var(--st-risk)"],
          Credited: ["var(--st-ok-bg)", "var(--st-ok)"], Approved: ["var(--color-neutral-900)", "var(--color-neutral-400)"]
        };
        const tag = (k) => TAGS[k] || TAGS["Not on record"];
        // Only rows the engine priced count. It has no credit schedule yet, so every row carries
        // creditValue null and there is no total — "£0" would say the clause was worked out.
        const priced = R.breaches.filter((b) => typeof b.creditValue === "number");
        const credit = priced.reduce((q, b) => q + b.creditValue, 0);
        // Summed to the penny, not per-line rounded: this figure goes on a credit note.
        // Math.round() per line turned £27.55 into £28, and a claim that does not tie back
        // to the invoice line it came from is a claim the vendor gets to argue about.
        const invTotal = R.invoices.filter((i) => i.status === "Held" || i.status === "Disputed")
          .reduce((q, i) => q + (typeof i.deltaValue === "number" ? Math.abs(i.deltaValue) : (parseFloat(String(i.delta || "0").replace(/[^0-9.]/g, "")) || 0)), 0);
        const mandatoryMissing = missing.filter((c) => c.req === "Mandatory");
        const capNames = mandatoryMissing.length ? mandatoryMissing.map((c) => c.name).join(" and ")
          : (v.blockedType || "a mandatory accreditation");
        return {
          name: v.name,
          contractLine: R.contract.line || "",
          score: N(score), trend: v.trend,
          scoreFg: score === null ? "var(--color-neutral-500)" : score >= 85 ? "var(--st-ok)" : score >= 70 ? "var(--st-warn)" : "var(--st-risk)",
          capShow: capped ? "flex" : "none", capBg: "var(--st-risk-bg)", capFg: "var(--st-risk)",
          // Without Compliance the block is stated, not the certificates behind it.
          capNote: !capped ? ""
            : !ccOn ? "Blocked — this vendor's score is held at " + (R.cap || 60) + " while the block stands."
            : "Score cannot exceed " + (R.cap || 60) + " while " + capNames + " " + (mandatoryMissing.length > 1 ? "are" : "is") + " not current — this vendor cannot hold regulated work whatever the delivery numbers say.",
          metrics: SC.rows.map((r) => {
            // A component the card did not report has no bar and no colour — an empty
            // track, not a full-width red one saying the vendor scored nothing.
            const scored = r.pts !== null && r.pts !== undefined;
            const ratio = scored && r.w ? r.pts / r.w : 0;
            return {
              label: r.label, max: String(r.w), pts: N(r.pts),
              requires: r.requires || ((r.ceiling ? "no more than " : "at least ") + r.target + "%"),
              measured: r.measured === null || r.measured === undefined ? "—" : r.measured + "%",
              sample: r.sample || (r.basis + " · " + R.samples[r.k] + (r.k === "invoice" ? " invoice lines" : " work orders")),
              bar: scored ? Math.round(Math.max(0, Math.min(1, ratio)) * 100) + "%" : "0%",
              color: !scored ? "var(--color-neutral-400)" : ratio >= 0.95 ? "var(--st-ok)" : ratio >= 0.75 ? "var(--st-warn)" : "var(--st-risk)",
              srcTag: r.srcTag || (r.fromContract ? "clause " + r.clause + " · p" + r.page
                : r.clause ? "default " + r.target + "% · obligation at " + r.clause
                : "platform default " + r.target + "%"),
              srcBg: r.fromContract ? "var(--color-accent-900)" : "var(--marker-tint)",
              srcFg: r.fromContract ? "var(--color-accent)" : "var(--color-neutral-300)"
            };
          }),
          totalPts: N(SC.raw),
          capRowShow: capApplied ? "grid" : "none",
          // The row keeps the total adding up; without Compliance it names the block, not the
          // accreditation behind it.
          capRowLabel: ccOn ? "Accreditation cap applied" : "Block cap applied",
          finalScore: N(score),
          critSplit: [
            { label: "L1 · critical", n: R.crit ? String(R.crit.L1) : "—", note: "misses weigh 3×", color: "var(--st-risk)" },
            // The engine's multipliers (scoring._sla_component_with_criticality): L2 1.5×, L3 1×.
            { label: "L2 · medium", n: R.crit ? String(R.crit.L2) : "—", note: "misses weigh 1.5×", color: "var(--st-warn)" },
            { label: "L3 · low", n: R.crit ? String(R.crit.L3) : "—", note: "misses weigh 1×", color: "var(--color-neutral-400)" }
          ],
          critNote: R.critNote || "Criticality is set per asset and approved by a person, not inferred. Unapproved assets default to L2 until someone confirms otherwise, so a mis-set L1 cannot quietly triple a vendor's penalty.",
          // "0 of 16 terms were read — 0% source coverage" is accurate and reads as a contract
          // with poor coverage. It is a different thing entirely: the extractor found no
          // contract terms because the document is not a service contract. The reader meets
          // this line before the table and long before the confirm bar, so it says so here.
          sourceNote: R.sourceNote || (R.contract.readNothing
            ? "NO CONTRACT TERMS were read from this document — all " + R.contract.fields +
              " values below are platform defaults, not anything the document said. This may " +
              "not be a service contract. Check the file before confirming anything here."
            : R.contract.read + " of " + R.contract.fields + " terms were read from the signed contract — " + Math.round((R.contract.read / Math.max(1, R.contract.fields)) * 100) + "% source coverage. The rest fell back to platform defaults, which are named below."),
          terms: R.terms.map((t) => ({
            label: t.label, value: t.value,
            valFg: t.src === "contract" ? "var(--color-text)" : "var(--color-neutral-400)",
            src: t.srcLabel || (t.src === "contract" ? t.clause + " · p" + t.page : "default"),
            bg: t.src === "contract" ? "var(--color-accent-900)" : "var(--marker-tint)",
            fg: t.src === "contract" ? "var(--color-accent)" : "var(--color-neutral-300)",
            cursor: t.src === "contract" ? "pointer" : "default",
            open: () => t.note ? this.flash(t.note)
              : t.src === "contract"
              ? this.flash("Opening " + R.contract.ref + " at clause " + t.clause + ", page " + t.page + " — the text this term was read from.")
              : this.flash(t.label + " was not found in " + R.contract.ref + ". The platform default of " + t.value + " applies until the term is agreed in writing."),
            // ── editing ──
            // Only a draft is editable. A confirmed set is already what scoring runs on, so
            // changing a value there would move the goalposts under scores already published.
            // A rate card is a table, not a value: it carries its own lines and opens
            // in place. Everything else on this tab is one line, so it stays collapsed
            // until asked for rather than pushing seventeen terms off the screen.
            lines: t.lines || null,
            hasLines: !!(t.lines && t.lines.length),
            linesOpen: s.vpCardOpen === t.field,
            toggleLines: () => this.setState((pp) => ({
              vpCardOpen: pp.vpCardOpen === t.field ? "" : t.field
            })),
            canEdit: !!(t.editable && R.contract.id && !R.contract.confirmed),
            editing: s.vpEditField === t.field,
            draft: s.vpEditField === t.field ? s.vpEditValue : "",
            startEdit: () => this.setState({
              vpEditField: t.field,
              // The stored value, not the formatted one: "£350 / day" is for reading, and
              // 350 is what the column holds and what a correction has to start from.
              vpEditValue: t.raw === null || t.raw === undefined ? "" : String(t.raw),
              vpConfirmArmed: false
            }),
            setDraft: (v) => this.setState({ vpEditValue: v }),
            cancelEdit: () => this.setState({ vpEditField: "", vpEditValue: "" }),
            saveEdit: () => {
              const field = t.field, value = s.vpEditValue;
              this.setState({ vpEditField: "", vpEditValue: "" });
              return this.vpEditTerm(R.contract.id, field, value);
            }
          })),
          // ── the confirm bar ──
          // Shown only where there is something to confirm. A vendor with no contract has no
          // draft to act on, and the panel already says so in its source note.
          confirmShow: R.contract.id ? "flex" : "none",
          confirmStatus: R.contract.confirmed ? "confirmed" : (R.contract.status || "draft"),
          confirmStatusBg: R.contract.confirmed ? "var(--st-ok-bg)" : "var(--st-warn-bg)",
          confirmStatusFg: R.contract.confirmed ? "var(--st-ok)" : "var(--st-warn)",
          confirmDone: !!R.contract.confirmed,
          confirmArmed: !!s.vpConfirmArmed && !R.contract.confirmed,
          // Lit for a moment after the directory's "Terms not confirmed" note brought you here.
          confirmFlash: s.vpConfirmFlash === v.id && !R.contract.confirmed,
          // What confirming actually commits to, in the reader's own numbers. A contract
          // ingested on 17 Sep 2026 carried a £350/day labour rate the document never
          // stated — priced per hour, per trade — and the panel called it "default", which
          // is true and reads like a shrug. Confirming would have made it the agreed rate
          // every invoice is checked against. The count goes in front of the button.
          // A document that yielded NOTHING gets its own sentence. Moreland's ingest read 0
          // of 16 terms because the file is a property management agreement, not a service
          // contract — and the panel showed it as a table of `default` badges, identical to a
          // contract with a few gaps. It was confirmed on the strength of that screen.
          confirmWarn: R.contract.readNothing
            ? "NO CONTRACT TERMS were read from this document — all " + R.contract.fields +
              " are platform defaults. This may not be a service contract at all. Confirming " +
              "would make " + R.contract.fields + " assumed values binding on the vendor, and " +
              "every SLA breach and invoice check would be judged against them."
            : R.contract.defaults > 0
            ? R.contract.defaults + " of " + R.contract.fields + " terms are platform defaults, not contract terms. " +
              "Confirming makes them the agreed values — scoring and invoice checks will treat them as though the contract said so. " +
              "Correct anything wrong first."
            : "All " + R.contract.fields + " terms were read from the document. Confirming makes them the agreed values scoring runs on.",
          confirmNote: R.contract.confirmed
            ? "These terms are confirmed and scoring runs against them" +
              (R.contract.confirmedBy ? " — confirmed by " + R.contract.confirmedBy : "") +
              (R.contract.confirmedOn ? (R.contract.confirmedBy ? " on " : " — confirmed ") + R.contract.confirmedOn : "") +
              ". Re-ingest the document to replace them."
            : "Scoring is blocked until these terms are confirmed.",
          confirmArm: () => this.setState({ vpConfirmArmed: true, vpEditField: "", vpEditValue: "" }),
          confirmCancel: () => this.setState({ vpConfirmArmed: false }),
          confirmGo: () => {
            this.setState({ vpConfirmArmed: false });
            return this.vpConfirmContract(R.contract.id);
          },
          // Evidence: one row per work order, filtered, searchable, a page at a time.
          ...evidencePane(R, v.id, s.vpEv, (ev) => this.setState({ vpEv: ev }),
            { view: evm, pick: (iso) => this.vpPickEvidenceMonth(v.id, iso, R.monthIso) }),
          // With no breach rows there is no recoverable total — "£0" would say the clause
          // was worked and came to nothing, and there is nothing to claim against it.
          creditTotal: priced.length ? "£" + credit.toLocaleString() : "—",
          creditNote: priced.length ? "" : "Not priced — the engine has no service-credit schedule, so nothing is claimed.",
          claimShow: priced.length ? "block" : "none",
          breachEmptyShow: evm.jobs.length ? "none" : "block",
          // The month select is already on the failed month, and choosing the selected option
          // again fires no change — so "choose it again to retry" could never retry. A button can.
          evRetryShow: !evm.latest && evm.status === "error" ? "inline-block" : "none",
          evRetry: () => this.vpPickEvidenceMonth(v.id, evm.iso, R.monthIso),
          breachEmpty: !evm.latest
            ? evm.status === "loading"
              ? "Reading the work orders scored for " + evm.label + "…"
              : evm.status === "error"
                ? "The work orders scored for " + evm.label + " could not be read (" + evm.error + ")."
                : "No scored work order came back for " + evm.label + ", though the engine published a card for it."
            : !R.evidenceRead
            ? "The scored work orders could not be read, so there is no evidence to show. The score above is the card the engine published."
            : v.score === null
              ? "No work order has been scored for this vendor yet. Rebuild scorecards scores the completed work orders once the vendor has a confirmed contract; each one then appears here with its hours against the contract."
              : R.evidenceTruncated
                ? "This vendor's work orders were not in this read — it reached its limit of scored rows. Narrow the scope to one vendor to see them."
                : "The engine published this card but returned no scored work orders for its month.",
          claim: () => this.runAction("Claim service credits", v.name),
          evidence: () => this.runAction("Request evidence", v.name),
          covNote: req.length
            ? onFile.length + " of " + req.length + " mandatory accreditations are on file" + (missing.length ? ", and " + missing.length + " " + (missing.length > 1 ? "are" : "is") + " lapsed or never supplied. " : ". ") + "Coverage is checked against the issuing register, not the document the vendor sent."
            : "No mandatory accreditation is on record for this vendor, so there is no coverage to state — not full coverage, and not none. Coverage is checked against the issuing register, not the document the vendor sent.",
          certs: R.certs.map((c) => ({
            name: c.name, req: c.req, status: c.status, exp: c.exp, ver: c.ver,
            reqFg: c.req === "Preferred" ? "var(--color-neutral-500)" : "var(--color-accent-300)",
            bg: tag(c.status)[0], fg: tag(c.status)[1],
            // Anything the vendor owes — never supplied, lapsed or running out — can be asked
            // for from its own row: the email opens in the dock to check and send.
            requestShow: canRequest(c),
            request: () => this.vpRequestAccreditation(v, c)
          })),
          chase: () => this.runAction("Request evidence", v.name),
          openCompliance: () => this.setState({ vpTab: 5 }),
          invoices: R.invoices.map((i) => ({
            ref: i.ref, period: i.period, line: i.line, charged: i.charged, should: i.should,
            delta: i.delta, deltaFg: i.delta === "—" ? "var(--color-neutral-500)" : "var(--st-risk)",
            status: i.status, bg: tag(i.status)[0], fg: tag(i.status)[1],
            flag: i.flag, flagShow: i.flag ? "block" : "none"
          })),
          // Only flagged lines reach the approvals queue, so an empty tab means nothing was
          // held — not that every line was checked and matched.
          invEmptyShow: R.invoices.length ? "none" : "block",
          invEmpty: R.invoicesError
            ? "The held invoice lines could not be read (" + R.invoicesError + "), so this tab cannot say whether any are held. Refresh to try again."
            : "No invoice line for this vendor is held. Only lines the rate check flags reach this queue, so matched lines are not listed here and no total is stated for them.",
          invTotal: R.invoices.some((i) => i.status === "Held" || i.status === "Disputed")
            ? "£" + invTotal.toLocaleString("en-GB", { minimumFractionDigits: 2, maximumFractionDigits: 2 }) : "—",
          invActionsShow: R.invoices.length ? "flex" : "none",
          challenge: () => this.runAction("Raise credit note", v.name),
          approveInv: () => this.runAction("Approve as charged", v.name),
          // Delete vendor (logic/vendorDelete.js): offered to an admin in User view, closing over
          // this vendor's id — the panel's vals carry its name only. The control that opened it
          // is where focus returns.
          canDelete: this.vdlCanFor(s, v.id),
          deleteVendor: (e) => this.vdlOpen(v.id, v.name, e && e.currentTarget)
        };
      })(),
      ...this.vdlVals(s),

      ...this.intVals(s),
      ...this.enVals(s),
      ...this.invVals(s),
      ...this.enBuildingVals(s),
      ...this.usersVals(s),
      ...this.auditVals(s),
      ...this.vendorAuditVals(s),
      ...this.ingestionVals(s),
      ...this.saVals(s),
      ...this.mgVals(s),

      /* Query-first: every non-admin report opens with the ask bar above the
         analysis, scoped to the page you are on. Admin pages (Buildings admin,
         Integrations) are configuration surfaces and do not carry it. */
      pq: s.pq || "",
      pqSet: (e) => this.setState({ pq: e.target.value }),
      pqKey: (e) => {
        if (!isSendEnter(e)) return;
        const q = (s.pq || "").trim();
        if (!q) return;
        if (this.askNew(q) !== false) this.setState({ pq: "" });
      },
      pqRun: () => {
        const q = (s.pq || "").trim();
        // Empty bar: open the chat and put the caret in it, rather than refusing.
        if (!q) return chatView
          ? this.ccOpenChat()
          : this.flash("Type a question — it runs against the graph behind this page, not the table on it.");
        if (this.askNew(q) !== false) this.setState({ pq: "" });
      },
      abPh: (() => {
        // Counted, not typed. "118 obligations across 24 buildings" sat above a register
        // holding none of either, which is the most misleading place on the screen to put
        // a constant: it is the first line a person reads, and it contradicts the figures
        // directly beneath it.
        if (s.view === "cc") {
          const cc = this.ccData();
          const obligations = (cc.certs || []).length;
          const covered = (cc.buildings || []).length;
          return "Ask anything about compliance — "
            + (obligations || covered
              ? obligations + (obligations === 1 ? " obligation" : " obligations")
                + " across " + covered + (covered === 1 ? " building" : " buildings")
              : "nothing on the register yet");
        }
        if (s.view === "vp") {
          // The live scorecard names its month. Until contract performance answers there is
          // no count to quote — the compliance register's vendor list is a different set,
          // read from a different service, and standing it in here would misdescribe both.
          if (vm.live) return "Ask anything about vendor performance — " + vm.vendors.length + (vm.vendors.length === 1 ? " vendor" : " vendors") + (vm.month ? ", " + vm.month + " scorecard" : "");
          return "Ask anything about vendor performance";
        }
        if (s.view === "report") return "Ask anything about this track, or ask for the next one";
        if (s.view === "buildings") return "Ask anything about your buildings — schema, documents, open risk";
        if (s.view === "module" && mod) return "Ask anything about " + mod.name.toLowerCase() + " across the portfolio";
        return "Ask the portfolio anything";
      })(),
      abChips: (() => {
        const q = s.view === "cc"
          ? ["Which buildings put me at risk this month?", "Which lapses void insurance?", "What needs my approval today?"]
          : s.view === "vp"
          ? ["Rank vendors by first-time fix", "Which vendors are blocked?", "What service credit can I claim?"]
          : s.view === "report"
          ? ["Which buildings drive this result?", "What changed since the last refresh?", "Show me the evidence behind row one"]
          : s.view === "buildings"
          ? ["Which of my buildings has open risk?", "What documents have I ingested?", "Which assets are unaccounted for?"]
          : (mod && mod.asks) || ["Which buildings put me at risk this month?"];
        return q.map((a) => ({ label: a, run: () => this.askNew(a) }));
      })(),

      isUser: s.role !== "admin",
      isAdmin: s.role === "admin",
      roleLabel: s.role === "admin" ? "Admin view" : "Your view",
      roleBg: s.role === "admin" ? "var(--color-accent)" : "var(--color-neutral-900)",
      roleFg: s.role === "admin" ? "var(--accent-ink)" : "var(--color-neutral-400)",
      docScope: s.role === "admin" ? "Everything ingested, per building" : "What you ingested, per building",
      // Without Compliance the documents are listed without the certificates they evidence.
      docBlurb: s.role === "admin"
        ? "Every document on the graph, per building — and beside each, the certificates it evidences. A building with nothing filed says so rather than showing an empty list."
        : ccOn ? "The documents on the graph for each building, and the certificates they evidence. Source files stay with whoever ingested them."
        : "The documents on the graph for each building. Source files stay with whoever ingested them.",
      docStats: (() => {
        const rows = this.glBuildings();
        const sum = (k) => rows.reduce((q, b) => {
          const n = (b.counts || {})[k];
          return typeof n === "number" ? q + n : q;
        }, 0);
        const docs = sum("documents");
        const certsKnown = this.glBranchCounted("certificates");
        const certs = certsKnown ? sum("certificates") : null;
        const none = rows.filter((b) => ((b.counts || {}).documents || 0) === 0).length;
        return [
          { value: NUM(docs), label: docs === 1 ? "document on the graph" : "documents on the graph", color: "var(--color-text)" },
          ccOn ? { value: certsKnown ? NUM(certs) : "?",
            label: certsKnown ? "certificates bound to them" : "certificates · branch not counted",
            color: certsKnown ? "var(--color-text)" : "var(--color-neutral-500)" } : null,
          // Not a total under management — the buildings with nothing filed, which is the
          // figure that says what to do next. plenum_cafm.documents records no file size,
          // so the "0.6 GB" that sat here was a formula over a seed building.
          { value: String(none), label: none === 1 ? "building with nothing filed" : "buildings with nothing filed",
            color: none ? "var(--st-warn)" : "var(--color-accent)" }
        ].filter(Boolean);
      })(),
      // Search + pagination — independent of the buildings table above (docQuery/docPage),
      // over the same portfolio, filtered the same way (name, building ID, country, state).
      docQuery: s.docQuery || "",
      setDocQuery: (e) => this.setState({ docQuery: e.target.value, docPage: 0 }),
      docQueryShow: docAll.length ? "flex" : "none",
      docPage: docPage,
      docPageCount: docPageCount,
      docPageLabel: docFiltered.length ? docPageStart + "–" + docPageEnd + " of " + docFiltered.length + (s.docQuery ? " matching" : "") : "0 of 0",
      docPagerShow: docFiltered.length > PAGE_SIZE ? "flex" : "none",
      docPagePrevShow: docPage > 0,
      docPageNextShow: docPage < docPageCount - 1,
      docPagePrev: () => this.setState((p) => ({ docPage: Math.max(0, (p.docPage || 0) - 1) })),
      docPageNext: () => this.setState((p) => ({ docPage: Math.min(docPageCount - 1, (p.docPage || 0) + 1) })),
      docEmptyShow: docFiltered.length ? "none" : "block",
      docEmptyText: "No buildings match “" + s.docQuery + "”. Try a name, building ID, country, city, state, use, floors or postcode.",
      docBuildings: docPageRows.map((b) => {
        const open = s.docOpen === b.name;
        const key = b.buildingId || b.id;
        const c = b.counts || {};
        const nDocs = c.documents, nCerts = c.certificates;
        // How many of those documents we hold, and how many of those certificates have
        // nothing filed against them. Both counted by the rollup over the whole building.
        const nHeld = c.documents_held, nBare = c.certificates_unevidenced;
        // The rows themselves come from the graph endpoint, fetched when the building is
        // opened and cached per building — the same call the drawer makes, so opening one
        // in both places costs one request.
        // Deferred, not called here: this runs inside render, and bgLoad sets state on its
        // first call. The cache guard inside bgLoad makes it a one-shot per building.
        if (open) setTimeout(() => this.bgLoad(key), 0);
        const fetched = this.bgRowsFor(key);
        const branch = fetched && fetched.documents;
        const certBranch = fetched && fetched.certificates;
        const state = (this.state.bgTree || {})[key] || {};
        // Same gate as removing a building, read once for the whole list rather than per row.
        const canRemoveDocs = this.dcVals().dcCanRemove;
        const files = ((branch && branch.rows) || []).map((r) => {
          // A document IS the document — the reference question is answered by its own
          // existence, so only "is there anything to serve" is left to ask.
          const a = fileAffordance(r.has_file, true);
          const open = a.held
            ? () => openDocument(r.document_id || r.id, (e) => this.flash("Could not open the document: " + ((e && e.message) || e)))
            : null;
          return {
            ...a,
            file: tidyFileName(r.label),
            became: r.detail ? "filed as " + r.detail : "no document type recorded",
            // No size and no ingest timestamp on plenum_cafm.documents; the row's own key
            // is what there is, and it is what identifies the file in the graph. The "no
            // file" marker rides here too, so the distinction survives a screenshot rather
            // than living only in a tooltip.
            meta: "Document ID " + String(r.id).slice(0, 8) + a.note,
            by: "graph",
            // The id the download route is keyed on, kept beside the row so "Download all"
            // can reach it without re-deriving which of the two columns holds it.
            docId: r.document_id || r.id,
            // The flash carries the stored name in full — the trim above is for the row,
            // not a claim about what the file is called.
            view: open || (() => this.flash(r.label + " — document record " + r.id
              + (r.detail ? ", " + r.detail : "") + ", filed against " + b.name
              + ". Nothing is stored for it — no file and no extracted text — so this is a "
              + "record that the document exists, not a copy of it.")),
            // Only ever drawn on a row that has something behind it.
            download: open || (() => {}),
            // Removing the document removes what was read out of it — the certificate on
            // Compliance, the contract terms on Vendors — because nothing in the database
            // ties those to it. The click only opens the dialog; the dialog reads the
            // counts off a dry run before anything is deleted. Drawn for the roles that
            // may remove a building, hidden for everyone else rather than shown and
            // refused at the click.
            delShow: canRemoveDocs ? "inline" : "none",
            del: () => this.dcAskDelete({ id: r.id, file: tidyFileName(r.label) }, b)
          };
        });
        return {
          // The certificates column and count are Compliance's: not drawn without it.
          certShow: ccOn,
          // Manage documents: type, personal, links, Index now, upload with a type (documentsRegister.js).
          manageDocs: (e) => { if (e && e.stopPropagation) e.stopPropagation(); this.dmOpen(key, b.name); },
          name: b.name, id: b.code || b.id, state: b.state,
          arrow: open ? "▾" : "▸",
          headBg: open ? "var(--color-accent-900)" : "transparent",
          openShow: open ? "flex" : "none",
          // "?" where the rollup did not count this branch, not "0" — the panel used to
          // print "2 structured" for every building in the portfolio, including the ones
          // with nothing filed at all.
          nStruct: typeof nDocs === "number" ? NUM(nDocs) : (this.glBranchCounted("documents") ? "0" : "?"),
          nUnstruct: typeof nCerts === "number" ? NUM(nCerts) : (this.glBranchCounted("certificates") ? "0" : "?"),
          // Counted, not sampled: these come from the rollup, so they are right for a
          // building with more rows than the drawer will ever load. Undefined means the
          // rollup did not count them, and the chip then says nothing rather than "0".
          structLabel: (nDocs === 1 ? "document" : "documents")
            + (typeof nHeld === "number" && typeof nDocs === "number" && nDocs
                ? (nHeld ? " · " + nHeld + " held" : " · none held") : ""),
          unstructLabel: (nCerts === 1 ? "certificate" : "certificates")
            + (typeof nBare === "number" && typeof nCerts === "number" && nCerts
                ? (nBare ? " · " + nBare + " unevidenced" : " · all evidenced") : ""),
          // plenum_cafm.documents records no file size, so the slot that showed "0.2 GB"
          // for every building shows nothing rather than a figure derived from row counts.
          size: "",
          structured: files,
          // The right-hand column held "unstructured files, vectorised and bound", with a
          // similarity score per row. Those scores were weights in a constant. What the
          // graph does hold on this side is the certificates evidenced by those documents,
          // so that is what sits there — real rows, in the same place.
          // A certificate holds no file of its own; the document it was read from does, and
          // has_file follows that reference all the way to what the link will actually
          // serve. Three states, because "no document was ever filed against this
          // certificate" and "the document exists and we cannot serve it" are different
          // findings and only the first is a compliance gap.
          unstructured: ((certBranch && certBranch.rows) || []).map((r) => {
            const a = fileAffordance(r.has_file, r.document_id != null, {
              noRef: " · no document",
              noRefTitle: "No document behind this certificate — nothing was ever filed "
                + "against it",
              noFile: " · no scan",
              noFileTitle: "No scan held — the certificate is recorded and nothing can be "
                + "served for the document it came from",
            });
            // Opens the stored original, or its extracted text where no original was kept.
            // Only built where the row says there is something to serve, so the link is
            // never offered on a row that would answer 404.
            const open = a.held
              ? () => openDocument(r.document_id, (e) => this.flash("Could not open the document: " + ((e && e.message) || e)))
              : () => this.flash(r.label + " — certificate record "
                  + r.id + (r.detail ? ", " + r.detail : "")
                  + (a.evidenced
                      ? ", bound to a document on " + b.name + ". Nothing is stored for that "
                        + "document — no file and no extracted text — so there is nothing "
                        + "to open."
                      : ". No document is linked to this record: this certificate is recorded on "
                        + b.name + " with nothing filed against it."));
            return {
              ...a,
              file: r.label,
              became: r.detail || "no expiry or status recorded",
              sim: "",
              meta: "certificate" + a.note,
              view: open,
              download: open,
              // A certificate is read OUT of a document, and deleting the document is what
              // removes it — DELETE /documents/{id} cascades to the certificate, the
              // contract terms, the invoice lines and the chunks, because no foreign key
              // does it for us. So this is the same dialog the Documents column opens, on
              // the document this certificate came from, and it counts what would go before
              // anything does.
              //
              // Hidden where the certificate names no document (the EPC is one): there is
              // no document to delete, and a trash icon that removes a row this panel
              // cannot show would be a different action wearing the same icon.
              delShow: (canRemoveDocs && r.document_id) ? "inline" : "none",
              del: () => this.dcAskDelete(
                { id: r.document_id, file: tidyFileName(r.label) }, b
              )
            };
          }),
          loading: !!state.loading,
          emptyText: state.loading ? "Reading the graph…"
            : state.error ? "Could not read this building's documents: " + state.error
            : branch && !branch.available ? (branch.empty_reason || "Documents cannot be read here.")
            : files.length ? "" : "Nothing filed against " + b.name + " yet.",
          emptyShow: files.length ? "none" : "block",
          // Each column says why it is empty on its own. A heading with nothing under it
          // reads as a screen that has not finished loading rather than as a record.
          // The column heading claims these certificates are evidenced by the documents
          // beside them. True of the ones that name a document; for the rest it was the
          // panel asserting the very thing they are missing.
          certHead: (() => {
            const rows = (certBranch && certBranch.rows) || [];
            const bare = rows.filter((r) => r.document_id == null).length;
            if (!rows.length) return "Certificates";
            if (!bare) return "Certificates — evidenced by those documents";
            if (bare === rows.length) return "Certificates — none evidenced by a document";
            return "Certificates — " + bare + " of " + rows.length + " with no document";
          })(),
          certEmpty: !certBranch ? "Reading the graph…"
            : !certBranch.available ? (certBranch.empty_reason || "Certificates cannot be read here.")
            : "No certificate has been filed against a document on this building.",
          certEmptyShow: certBranch && (certBranch.rows || []).length ? "none" : "block",
          toggle: () => {
            const opening = s.docOpen !== b.name;
            this.setState((p) => ({ docOpen: p.docOpen === b.name ? null : b.name }));
            if (opening) this.bgLoad(key);
          },
          // Counted over the rows loaded, and only those with a file behind them: a
          // building with eight document rows and no blob_url between them has nothing to
          // prepare, and "preparing eight" was the same untruth the icons were telling.
          // Every file on this card, documents and certificates alike, actually fetched.
          //
          // This used to flash "Preparing N documents … each fetched from its blob_url" and
          // then do nothing at all. The sentence was the whole implementation, and it named
          // a mechanism that was never invoked — which is worse than no button, because a
          // reader who clicks it and sees that text has been told the download started.
          //
          // Staggered, because a browser blocks a burst of same-tick window.opens and would
          // silently deliver one file out of eight. The count reported is what was actually
          // dispatched, and rows with nothing stored are named rather than quietly skipped.
          downloadAll: () => {
            const ids = downloadIds(files, (certBranch && certBranch.rows) || []);
            // One file needs no stagger and no popup allowance — the common case stays a
            // single, ordinary click-to-open.
            if (ids.length === 1) {
              openDocument(ids[0], (e) => this.flash("Could not open the document: " + ((e && e.message) || e)));
              return this.flash("Downloading 1 file from " + b.name + ".");
            }
            if (!ids.length) {
              return this.flash(
                typeof nDocs === "number" && nDocs
                  ? nDocs + (nDocs === 1 ? " document is" : " documents are") + " recorded "
                    + "against " + b.name + ", none with a file behind it — there is nothing "
                    + "to download. A row is downloadable once its original file is "
                    + "stored or its text has been extracted."
                  : "Nothing filed against " + b.name + " to download.");
            }
            ids.forEach((id, i) => setTimeout(
              () => openDocument(id), i * 350
            ));
            return this.flash(
              "Downloading " + ids.length + " files from " + b.name
              + ". If the browser blocks some, allow pop-ups for this site and retry.");
          },
          // Opens the same ingest panel the page header does, with this building already
          // chosen — the card is the answer to the question the panel would otherwise ask.
          // runAction() was routing here with an empty patch, so the building was dropped on
          // the way and the dropdown came up blank.
          ingestMore: () => {
            this.ccChatReset();
            this.orchWith("Ingest documents", b.name, "ingest",
              { declFor: b.name, declForId: b.buildingId || null });
          }
        };
      }),

      // Hierarchy for the selected building only — parent, children, sub-children,
      // each row carrying the key it is identified by.
      hier: (() => {
        const b = this.glSelected();
        // Vector bindings are a real thing the platform does, and nothing this panel can
        // reach reports them: the similarity scores and file counts here were weights in a
        // constant. An empty list renders the row without them rather than with numbers
        // nobody measured.
        const vecs = () => [];
        const parentSel = s.gTable === "building";
        const OK = "var(--color-accent)", INK = "var(--accent-ink)";
        // A branch prints its count, or "?" and the reason nobody has one. The two used to
        // be the same thing, and a building with no meters read identically to a building
        // whose meters were never counted.
        const line = (id, unit) => {
          const c = this.glCount(b, id);
          return c.counted ? NUM(c.n) + " " + unit + (c.surveyed ? " · recorded" : "")
            : "not counted";
        };
        return {
          building: b ? b.name : "No building on the register",
          rowKey: b ? (b.code || b.id) : "—",
          vectors: vecs(),
          empty: b ? "" : "The buildings register is empty.",
          emptyShow: b ? "none" : "block",
          pickParent: () => this.setState({ gTable: "building" }),
          parentBg: parentSel ? OK : "transparent",
          parentFg: parentSel ? INK : "var(--color-accent)",
          parentSub: parentSel ? INK : "var(--color-neutral-500)",
          pkBg: parentSel ? "var(--color-bg)" : OK,
          pkFg: parentSel ? OK : INK,
          children: CHILD_OF_BUILDING.map((k) => {
            const t = GRAPH.find((g) => g.id === k.id);
            const open = s.gChild === k.id;
            const sel = s.gTable === k.id;
            const subs = SUB[k.id] || [];
            return {
              tbl: t.tbl, glyph: k.glyph, rel: k.rel, pk: t.pk, rows: line(k.id, k.unit),
              arrow: open ? "▾" : "▸",
              bg: sel ? OK : "transparent",
              fg: sel ? INK : "var(--color-text)",
              sub: sel ? INK : "var(--color-neutral-500)",
              code: sel ? INK : "var(--color-accent)",
              chev: sel ? INK : "var(--color-neutral-500)",
              pkBg: sel ? "var(--color-bg)" : "var(--color-neutral-900)",
              pkFg: sel ? OK : "var(--color-accent-300)",
              openShow: open ? "flex" : "none", vectors: [],
              toggle: () => this.setState((p) => ({ gChild: p.gChild === k.id && p.gTable === k.id ? null : k.id, gTable: k.id })),
              subs: subs.map((sb) => {
                const st = GRAPH.find((g) => g.id === sb.id);
                const ssel = gTableId === sb.id;
                return {
                  tbl: st.tbl, glyph: sb.glyph, rel: sb.rel, on: sb.on, pk: st.pk,
                  rows: line(sb.id, UNITS[sb.id]),
                  bg: ssel ? OK : "transparent",
                  fg: ssel ? INK : "var(--color-text)",
                  sub: ssel ? INK : "var(--color-neutral-500)",
                  code: ssel ? INK : "var(--color-accent)",
                  pkBg: ssel ? "var(--color-bg)" : "var(--color-neutral-900)",
                  pkFg: ssel ? OK : "var(--color-accent-300)",
                  vectors: [],
                  pick: () => this.setState({ gTable: sb.id })
                };
              })
            };
          })
        };
      })(),

      gCrumbs: (() => {
        const path = [];
        let cur = GRAPH.find((n) => n.id === gTableId) || GRAPH[4];
        const up = (id) => { const e = GRAPH_EDGES.find((x) => x[0] === id); return e ? e[1] : null; };
        let guard = 0;
        while (cur && guard++ < 5) { path.unshift(cur); const p = up(cur.id); cur = p ? GRAPH.find((n) => n.id === p) : null; }
        return path.map((n, i) => ({
          label: n.tbl, sep: i < path.length - 1 ? "›" : "",
          color: i === path.length - 1 ? "var(--color-accent)" : "var(--color-neutral-400)",
          click: () => this.setState({ gTable: n.id })
        }));
      })(),
      tbl: (() => {
        const n = GRAPH.find((x) => x.id === gTableId) || GRAPH[4];
        const kids = GRAPH_EDGES_V.filter((e) => e[1] === n.id).map((e) => GRAPH.find((x) => x.id === e[0]));
        const pars = GRAPH_EDGES_V.filter((e) => e[0] === n.id).map((e) => GRAPH.find((x) => x.id === e[1]));
        const live = this.glTable(n.id);
        return {
          name: live.table,
          // Counted in this database. The number compiled in beside each table was written
          // when the diagram was drawn and has never been compared to anything since.
          rows: typeof live.rows === "number" ? NUM(live.rows) : "?",
          rowsNote: live.why,
          rowsNoteShow: live.why ? "block" : "none",
          cols: n.cols.map((c) => ({
            name: c[0], type: c[1], key: c[2],
            keyShow: c[2] ? "inline" : "none",
            keyBg: c[2] === "PK" ? "var(--color-accent)" : "var(--color-neutral-900)",
            keyFg: c[2] === "PK" ? "var(--accent-ink)" : "var(--color-accent-300)",
            fg: c[2] ? "var(--color-text)" : "var(--color-neutral-400)"
          })),
          children: kids.map((k) => ({
            name: k.tbl,
            rows: (() => { const t = this.glTable(k.id); return typeof t.rows === "number" ? NUM(t.rows) : "?"; })(),
            on: "on " + n.pk,
            click: () => this.setState({ gTable: k.id, gChild: CHILD_OF_BUILDING.some((c) => c.id === k.id) ? k.id : s.gChild })
          })),
          leafShow: kids.length ? "none" : "block",
          parentShow: pars.length ? "flex" : "none",
          parents: pars.map((p) => ({ name: p.tbl, click: () => this.setState({ gTable: p.id }) })),
          hopNote: n.hop === 0 ? "This is the key. Everything resolves to it."
            : n.join ? "No building key of its own — it reaches a building only indirectly, through the records it references."
            : n.hop === 1 ? "One hop from a building — a direct foreign key."
            : "Two hops from a building — reached through its parent."
        };
      })(),

      // Live when the register answered; the compiled-in figures only when it did not.
      // Live when the register answered. When it did not, the schema three are what this
      // build was drawn against — but "24 buildings" and "1,204 documents" were typed in,
      // and a figure nobody can source reads as "—" rather than as a number.
      graphStats: this.bldVals().graphStatsLiveShow ? this.bldVals().graphStatsLive : [
        { value: String(GRAPH_V.length), label: "tables in the diagram", color: "var(--color-neutral-400)" },
        { value: String(GRAPH_V.reduce((a, g) => a + g.cols.length, 0)), label: "columns in the diagram", color: "var(--color-neutral-400)" },
        { value: String(GRAPH_EDGES_V.length), label: "relationships drawn", color: "var(--color-neutral-400)" },
        { value: "—", label: "buildings · register unreachable", color: "var(--color-neutral-500)" },
        { value: "—", label: "documents · register unreachable", color: "var(--color-neutral-500)" }
      ],
      graphNote: this.glHubNote(),
      graphLegend: [
        { label: "selected — click any node to expand", fill: "var(--color-accent)", stroke: "0", radius: "50%" },
        { label: "direct child · carries the building key", fill: "var(--color-bg)", stroke: "1.4px solid var(--color-accent)", radius: "50%" },
        { label: "shared by several buildings", fill: "var(--color-bg)", stroke: "1.2px solid var(--color-neutral-700)", radius: "50%" },
        { label: "reaches a building only indirectly", fill: "var(--color-accent-900)", stroke: "1.4px dashed var(--color-accent)", radius: "50%" },
        { label: "counts beside each node are read from the graph; “?” means that branch is not counted", fill: "var(--color-bg)", stroke: "1.2px dashed var(--color-neutral-700)", radius: "3px" }
      ],
      graphCodes: "FL floors · AS assets · DO documents · CO contracts · EQ equipment · ME meters · WO work orders · " + (ccOn ? "CE certificates · " : "") + "SP spaces · IN invoices",
      graphHops: [
        { n: "1", node: "Building", rel: ":HAS_FLOOR", gives: "the regulation pack and the benchmark it is held to" },
        { n: "2", node: "Floor", rel: ":HAS_ASSET", gives: "area by use, so consumption can be normalised" },
        { n: "3", node: "Asset", rel: ":METERED_BY", gives: "the plant item and its design load" },
        { n: "4", node: "Meter", rel: ":ASSIGNED_TO", gives: "half-hourly readings, weather-corrected" },
        { n: "5", node: "Work order", rel: ":SERVICES", gives: "what was actually done, and when" },
        { n: "6", node: "Vendor", rel: ":INVOICES", gives: ccOn ? "who attended, their accreditation, what they charged" : "who attended and what they charged" }
      ].map((h, i) => ({
        n: h.n, node: h.node, rel: h.rel, gives: h.gives,
        dotBg: i === 0 ? "var(--color-accent)" : "var(--color-bg)",
        dotBorder: i === 0 ? "0" : "1.4px solid var(--color-accent)",
        dotFg: i === 0 ? "var(--accent-ink)" : "var(--color-accent)"
      })),
      graphOut: [
        { title: "Assets over design load", value: "23 of 2,847", color: "var(--st-risk)", note: "flagged against their own baseline and their peer group" },
        { title: "Energy attributable", value: "£186k", color: "var(--st-risk)", note: "annualised excess against benchmark, priced at contract tariff" },
        { title: "Paid to maintain them", value: "£412k", color: "var(--color-text)", note: "across 6 vendors — 4 with a PPM visit logged but no reading change" },
        { title: "Recoverable", value: "£38k", color: "var(--st-ok)", note: "service credits where the contract's outcome clause was missed" }
      ],
      // Buildings table — live rows from svc-operations-intelligence, seed as fallback (buildingsLive.js).
      ...this.bldVals(),
      ...this.bcVals(),
      ...this.cronVals(),
      ...this.cronsPageVals(),
      ...memoriesPageVals(this),
      ...supV,
      ...skillLabVals(this),
      ...tracesPageVals(this),
      ...correctionVals(this),
      ...this.dmVals(),
      ...this.dcVals(),
      ...this.oxVals(),
      ...this.drVals(),
      ...this.bgVals(),
      ...this.bpVals(),
      ...this.bdVals(),

      navWidth: s.navOpen ? "248px" : "52px",
      // The navigator is always 248px and is shown down to its 52px rail by clipping, not by
      // resizing: a width animation re-laid out the page on every frame (8 Oct 2026). Clipped,
      // the hidden part takes no clicks either.
      navClip: s.navOpen ? "inset(0 0 0 0)" : "inset(0 196px 0 0)",
      orchWidth: orchFull ? "calc(100vw - " + navW + "px)" : orchW + "px",
      orchFull,
      // Full screen with a conversation on it, the run's trace sits in a rail to the right of
      // it (17 Nov 2026). Only full: beside the page the dock is too narrow for two columns.
      orchRail: dockRail,
      // Full, the dock's content keeps a readable column instead of running the width of the
      // screen; with the rail, the column and the rail (≤ 400px + 28px gap) are centred together.
      orchPad: orchFull ? "22px max(28px, calc((100vw - " + navW + "px - " + (dockRail ? 1310 : 880) + "px) / 2)) 24px" : "22px 28px 24px",
      // The navigator behaves the same on every page, Home included: open, it sits beside the
      // content (never over it), and the dock sits beside the navigator. A full dock covers the
      // page, so the page is not pushed aside by it.
      shellPad: !s.signedIn ? "0px" : ((s.navOpen ? 248 : 52) + (s.orchOpen && !orchFull ? orchW : 0)) + "px",
      // The dock keeps `left` (not a transform): a transform would make it the containing block
      // for the position:fixed click-catchers inside it (8 Oct 2026 review).
      orchLeft: (s.navOpen ? 248 : 52) + "px",

      // Drag the dock's right edge to resize it. The floor is the flow's own designed width
      // (orchBaseW) so a drag can never make the dock narrower than designed, and the ceiling
      // is ORCH_MAX_W so it can never swallow the register beside it. It opens at the half
      // (orchDefaultW), so a drag can narrow it as well as widen it.
      orchResizeShow: s.orchOpen && !orchFull ? "block" : "none",
      orchFullToggle: () => this.toggleOrchFull(),
      orchFullIcon: orchFull ? "ph-arrows-in-simple" : "ph-arrows-out-simple",
      orchFullTitle: orchFull ? "Back to the side panel" : "Expand to full screen",
      orchAtMax: orchW >= ORCH_MAX_W,
      // The handle is fixed, not absolute: the dock scrolls its own content, and an
      // absolute handle would scroll away with it.
      orchHandleLeft: ((s.navOpen ? 248 : 52) + orchW - 3) + "px",
      // Tinted while the dock is at a width the reader dragged it to, not the default.
      orchHandleTint: s.orchW && orchW !== orchDefaultW ? "var(--color-accent)" : "transparent",
      orchResizeStart: (e) => {
        if (e.button !== undefined && e.button !== 0) return;
        e.preventDefault();
        e.stopPropagation();
        const startX = e.clientX;
        const startW = orchW;
        const move = (ev) => {
          const next = startW + (ev.clientX - startX);
          this.setState({ orchW: Math.max(orchBaseW, Math.min(ORCH_MAX_W, next)) });
        };
        const up = () => {
          window.removeEventListener("mousemove", move);
          window.removeEventListener("mouseup", up);
          document.body.style.userSelect = "";
          document.body.style.cursor = "";
        };
        window.addEventListener("mousemove", move);
        window.addEventListener("mouseup", up);
        // Without this a drag selects the text it passes over.
        document.body.style.userSelect = "none";
        document.body.style.cursor = "col-resize";
      },
      // Double-click the handle to snap back to the default width.
      orchResizeReset: () => this.setState({ orchW: null }),
      contentCols: s.orchOpen ? "minmax(0,1fr)" : "minmax(0,1fr) 320px",
      // Assets and Maintenance read their stamp from the register's own fetch. Energy still
      // carries a fixed string — it has not been taken off its seed data yet.
      modLastRun: s.module === "assets"
        ? (s.asLiveLoading ? "reading…" : s.asLiveLoadedAt ? fmtTime(s.asLiveLoadedAt) + " · register read" : "not yet")
        : s.module === "ops"
        // "Last run" on Maintenance is when the inspection reports were last re-read — a
        // recorded run, not this page's fetch. Null before the first one, and that means no
        // read has been recorded rather than zero reports, so it reads "—" not "0".
        ? (s.mxLiveLoading ? "reading…" : this.mxVals(s).mxLastRead || "—")
        : "02:14 today",
      answerCols: s.orchOpen ? "minmax(0,1fr)" : "minmax(0,1.5fr) minmax(0,1fr)",
      tenantShow: s.orchOpen ? "none" : "flex",

      orchOpen: s.signedIn && s.orchOpen,
      orchTitle: s.orchTask ? s.orchTask.label : "Orchestrator",
      // The chat reports its own route per reply, so the scripted chain is not shown there.
      orchStepsShow: chatView && ((s.ccChat || []).length > 0 || s.ccBusy) ? "none" : "flex",
      // Which draft or card the dock is showing above the conversation. It changes when a new one
      // opens — never as the reader types in it — and the dock scrolls up to it then: a next step
      // clicked under a long answer opens its draft at the top, out of sight (8 Oct 2026).
      orchFlowKey: s.flow ? [s.flow, s.orchTask ? s.orchTask.id : "", s.emKicker || "", s.emCertId || "", s.fVendor || "", s.ingExpect || ""].join("|") : "",
      orchSteps: (s.orchTask ? s.orchTask.steps : []).map((st, i) => ({
        a: st.a, t: st.t,
        state: i < s.orchDone ? "done" : (i === s.orchDone ? "live" : "wait"),
        dot: i < s.orchDone ? "var(--st-ok)" : (i === s.orchDone ? "var(--color-accent)" : "var(--color-divider)"),
        fg: i <= s.orchDone ? "var(--color-text)" : "var(--color-neutral-500)",
        icon: i < s.orchDone ? "ph-check" : (i === s.orchDone ? "ph-circle-notch" : "ph-circle")
      })),
      orchFinished: !!s.orchTask && s.orchDone >= s.orchTask.steps.length,
      orchRunning: !!s.orchTask && s.orchDone < s.orchTask.steps.length,
      orchQuery: s.orchQuery,
      setOrchQuery: (e) => this.setState({ orchQuery: e.target.value }),
      // On the compliance console a follow-up is a real question to the orchestrator, so
      // the dock is a conversation. Elsewhere it stays the scripted task replay.
      orchKey: (e) => { if (isSendEnter(e)) this.orchSubmitNow(); },
      orchSubmit: () => this.orchSubmitNow(),
      orchPlaceholder: !chatView ? "" : supV.supOn ? supV.supPlaceholder : ((s.ccChat || []).length ? "Ask a follow-up…"
        : s.view === "cc" ? "Ask anything about compliance…"
        : s.view === "vp" ? "Ask anything about vendor performance…"
        : s.view === "buildings" ? "Ask anything about your buildings…"
        : s.view === "home" ? "Ask anything about your portfolio…"
        : "Message the orchestrator…"),

      // Chat transcript. The console, vendors and buildings docks fill this; every other flow
      // keeps the single fDone result panel it already had.
      orchChatShow: chatView && ((s.ccChat || []).length > 0 || s.ccBusy),
      orchChat: (s.ccChat || []).map((m, i) => ({
        key: i,
        isYou: m.role === "you",
        isBot: m.role !== "you",
        text: m.text,
        // The answer as the orchestrator drew it (OpenUI), and a note a later check added under it.
        view: m.view && m.view.lang ? m.view.lang : null,
        viewTail: m.view && m.view.tail ? m.view.tail : "",
        // An answer watched as it was written replaces its draft in place; others enter.
        enter: m.live ? "none" : "fadeUp 0.25s ease both",
        // A re-run keeps its original question; the correction it was re-run with sits beneath.
        // A reopened thread stores no correction text, only that it was a re-run.
        correction: m.role !== "you" || !m.correction ? ""
          : m.correction === "Re-run with your correction" ? m.correction : "Re-run with your correction: " + m.correction,
        // Which engine answered, read off the tools behind the reply. Cards are not the
        // compliance engine's alone: every routed engine attaches the pipeline panel
        // (compliance_pipeline), so a vendor SLA answer with cards read "Compliance" above a
        // trace saying contract_performance (27 Oct 2026). Only a card payload with no tool
        // names at all — a stream cut short, an old stored turn — is taken as Compliance.
        domain: m.error ? "Orchestrator" : ((m.rich && !(m.calls || []).length) ? "Compliance" : domainOf(m.calls)),
        // The answer is finished and the server is laying it out (ccStreamTurn): a quiet cue
        // beside it until the layout lands, the socket closes, or the wait runs out.
        layingOut: !!(m.mid && (s.ccLayout || {})[m.mid]),
        // Tool names behind a reply, de-duplicated, so the route is visible per message. The
        // server's presentation records (the card panel every routed engine attaches, the
        // structured answer, the plan) read nothing, so they are not listed: an invoice answer
        // footed "compliance_pipeline" named a part that had nothing to do with it (15 Dec 2026).
        tools: shownTools(m.calls).join(" · "),
        toolsShow: shownTools(m.calls).length ? "block" : "none",
        isNote: !!m.note,
        bg: m.error ? "var(--st-risk-bg)" : m.note ? "var(--color-bg)" : "var(--color-surface)",
        // Readable ink on the pink: the risk orange on it was 2.75:1 (17 Nov 2026 audit).
        fg: "var(--color-text)",
        // A failed answer: the server's own message, small, and Retry where asking again is safe.
        errorDetail: m.error && m.detail ? m.detail : "",
        retryShow: !!(m.error && m.retryQ && !s.ccBusy),
        retry: () => { if (m.retryQ && !this.state.ccBusy) this.askScoped(m.retryQ); },
        interruptShow: m.interrupted ? "block" : "none",
        // Structured compliance payload when the preflight answered; the dock renders
        // the markdown answer instead when this is null.
        rich: m.rich ? Object.assign({}, m.rich, {
          // Bars are derived here because the live register (days-to-expiry per
          // certificate) lives on the controller, not in the answer payload.
          overdue: overdueBars(m.rich.certificates, this.ccData()),
          // Each offer becomes a real button (ComplianceAnswer's OfferButton). `kind` decides what
          // it runs; the answer's index goes with it, so a draft it opens on the chat page is drawn
          // under this answer (emChatPlace). 28 Oct 2026: four "Draft renewal email" buttons read
          // the same, so each also says which certificate it is for — the register's name, then
          // its holder where two in this answer share a name, then its number or expiry where
          // they still do. Its label is its own throughout ("Working…" is the busy state now).
          // "Log as outstanding" has no route to run, so it is not offered as a dead button.
          offers: (() => {
            const certs = ((this.ccData() || {}).certs) || [];
            const list = (m.rich.offers || []).filter((o) => o && o.kind !== "log_outstanding");
            const facts = list.map((o) => {
              const c = o.cert_id ? certs.find((x) => x.id === o.cert_id) : null;
              return { name: (c && c.nm) || o.cert_name || o.certificate_type_code || "", holder: (c && c.holder) || o.owner || "", extra: (c && (c.number || c.exp)) || "" };
            });
            const clash = (j, key) => facts.some((g, k) => k !== j && list[k].label === list[j].label && key(g) === key(facts[j]));
            return list.map((o, j) => {
              const f = facts[j];
              let forName = f.name;
              if (forName && f.holder && clash(j, (g) => g.name)) forName += " · " + f.holder;
              if (forName && f.extra && clash(j, (g) => g.name + "|" + g.holder)) forName += " · " + f.extra;
              const key = o.cert_id + ":" + o.kind;
              const busy = !!(s.ccOfferBusy || {})[key];
              const open = o.kind === "renewal_email" && s.flow === "email" && s.emKind === "renewal" && !!o.cert_id && s.emCertId === o.cert_id;
              const done = !!(s.ccOfferDrafts || {})[key] || !!(s.ccOfferDone || {})[key];
              const failed = !!(s.ccOfferFailed || {})[key];
              const state = busy ? "busy" : open ? "open" : failed ? "error" : done ? "done" : "";
              const who = [f.name, f.holder].filter(Boolean).join(", ");
              // Where its open draft is: under the answer on the chat page, at the top of the dock.
              const where = s.view === "chat" && emChatPlace(s) !== null ? "below" : "above";
              // A few words beside the label while it runs, while its draft is open, and after a
              // failure (28 Oct 2026: "more clickable, interactive"). The label itself never changes.
              const status = state === "busy" ? (o.kind === "renewal_email" ? "Drafting…" : o.kind === "verify_now" ? "Checking…" : o.kind === "confirm_draft" ? "Confirming…" : "Working…")
                : state === "open" ? "Open " + where
                : state === "error" ? "Failed — press to retry" : "";
              return Object.assign({}, o, {
                busy: busy, state: state, forName: forName, status: status,
                aria: o.label + (who ? " — " + who : "") + (open ? " (draft open " + where + ")"
                  : state === "busy" ? " (" + status.toLowerCase() + ")"
                  : state === "error" ? " (failed — press to retry)"
                  : state === "done" ? (o.kind === "renewal_email" ? " (drafted — opens it again)" : o.kind === "confirm_draft" ? " (confirmed)" : " (checked)") : ""),
                // A confirmed draft is off the draft list; confirming it again has nothing to do.
                run: busy || (done && o.kind === "confirm_draft") ? undefined : () => this.ccRunOffer(o, { at: i })
              });
            });
          })()
        }) : null,
        ms: m.ms,
        // Expanded by default — the route is the point of showing it. Collapses per
        // message once the reader closes it.
        // Always offered on a question, including mid-turn — clicking it stops the run
        // first, because the usual reason to edit is that the answer is going wrong.
        editShow: m.role === "you" && s.ccEditIdx !== i ? "inline-flex" : "none",
        edit: () => this.ccEditStart(i),
        // Editing turns the bubble into a box in place.
        editing: s.ccEditIdx === i,
        bubbleShow: s.ccEditIdx === i ? "none" : "block",
        fileNames: (m.files || []).join(" · "),
        filesShow: (m.files || []).length ? "block" : "none",
        // A turn cut short says so under what it shows. Stopped with nothing written is the old
        // "Stopped."; stopped or dropped mid-answer keeps the words that had arrived, and says
        // they are not the whole answer (27 Oct 2026).
        stoppedShow: m.stopped || m.incomplete ? "block" : "none",
        stopNote: m.stopped
          ? (m.incomplete ? "Stopped before the answer was finished — the text above is what had arrived." : "Stopped.")
          : m.incomplete ? "The connection closed before the answer was finished — the text above is what had arrived." : "",
        // A reply whose attachment started a migration reopens that run in the card below.
        // The newest opened on arrival; this is how an EARLIER turn's run is picked back up.
        migIds: (m.migrations || []).map((id) => ({ id: id, short: String(id).slice(0, 8), open: () => this.mgOpen(id) })),
        migShow: (m.migrations || []).length ? "flex" : "none",
        // Option cards the reply offers, each a button (logic/choiceCards.js); shown in place
        // of the reply's text, under its first line.
        choices: choiceCards(m.choices, (c) => this.orchChoice(c)),
        choiceIntro: choiceIntro(m.text),
        // The answer to "migrations" — rendered as the recent-runs list rather than prose.
        mgListShow: m.mgList ? "flex" : "none",
        // On the chat page the trace rail owns the route, so the in-answer copy of it starts
        // closed — the same steps twice on one screen made the answer harder to read, not
        // better evidenced. The console's dock has no rail, so there it stays open.
        stepsOpen: (s.ccStepsOpen || {})[i] === undefined ? stepsDefault : !!(s.ccStepsOpen || {})[i],
        toggleSteps: () => this.setState((p) => {
          const o = Object.assign({}, p.ccStepsOpen || {});
          const open = o[i] === undefined ? stepsDefault : !!o[i];
          o[i] = !open;
          return { ccStepsOpen: o };
        }),
        // Send this turn's run to the rail. Offered only where there is one to send.
        // An answer whose run is on record has one even when its stream trace was not kept.
        traceShow: ((m.trace || []).length || (m.role !== "you" && m.turnId)) && !s.ccBusy ? "inline-flex" : "none",
        traceSelected: s.ccTraceIdx === i,
        selectTrace: () => { this.setState({ ccTraceIdx: i }); if (m.turnId && typeof this.crLoadRun === "function") this.crLoadRun(m.turnId); },
        // Teach from this answer (logic/corrections.js): a rating, and a suggestion that opens
        // the drawer. Only once the turn is on record, which the completion's turn_id says.
        turnId: m.turnId || null,
        rerunShow: m.rerunOf ? "inline-flex" : "none",
        teachShow: m.role !== "you" && m.turnId && !s.ccBusy ? "flex" : "none",
        rating: (s.crRatings || {})[m.turnId] || null,
        rateUp: () => this.crRate(m.turnId, "up"),
        rateDown: () => this.crRate(m.turnId, "down"),
        // The one-line "why?" under a thumbs-down; the reason becomes a teaching (channel 5).
        whyShow: s.crWhy && s.crWhy.turnId === m.turnId ? "flex" : "none",
        whyText: s.crWhy && s.crWhy.turnId === m.turnId ? s.crWhy.text : "",
        whySet: (e) => this.crWhySet(e.target.value),
        whyKey: (e) => { if (isSendEnter(e)) { e.preventDefault(); this.crWhySend(); } if (e.key === "Escape") this.crWhySkip(); },
        whySend: () => this.crWhySend(),
        whySkip: () => this.crWhySkip(),
        suggest: () => { this.setState({ ccTraceIdx: i }); this.crLoadRun(m.turnId); this.crOpen(m.turnId, null, "suggestion"); }
      })),
      ccEditText: s.ccEditText,
      ccEditSet: (e) => this.ccEditSet(e.target.value),
      ccEditKey: (e) => {
        if (isSendEnter(e) && !e.shiftKey) { e.preventDefault(); this.ccEditRun(); }
        if (e.key === "Escape") this.ccEditCancel();
      },
      ccEditCancel: () => this.ccEditCancel(),
      ccEditRun: () => this.ccEditRun(),

      orchBusy: !!s.ccBusy,
      // What an OpenUI answer's buttons do here (openui/host.js). One object for the life of the
      // controller, so the answers below it never re-render because of it.
      // email(draft) opens a model-written email in the email card to edit and Approve & send
      // (emailHistory.js emOpenDraft, 28 Oct 2026); the card is drawn by the dock or the chat page.
      openuiHost: this._openuiHost || (this._openuiHost = { ask: (q) => this.askScoped(q), open: (t) => this.openuiOpen(t), email: (d) => this.emOpenDraft(d) }),
      orchChatHasAny: (s.ccChat || []).length > 0,
      orchChatReset: () => this.ccChatReset(),

      // The turn in progress, painted from the stream as steps and zones arrive.
      orchLiveShow: chatView && s.ccBusy && s.ccStream ? "block" : "none",
      orchLiveRich: (s.ccStream && s.ccStream.rich) || null,
      orchLiveLabel: (s.ccStream && s.ccStream.reasoning) || "Reading the graph…",

      // ── the trace rail ────────────────────────────────────────────────
      // The run's sequence of thoughts, beside the conversation rather than folded inside
      // the answer. While a turn runs this follows the stream; once it lands the rail keeps
      // showing that turn until another is picked, so the route stays readable after the
      // fact. Completed events only — the one still in flight is the rail's live row, which
      // avoids showing "Running list_certificates…" twice.
      ...(() => {
        const chat = s.ccChat || [];
        // The newest traced answer, and the one on screen: the same rule crEnsureRun loads
        // the run of (logic/corrections.js).
        const lastIdx = railTurnIndex(chat, null);
        const picked = railTurnIndex(chat, s.ccTraceIdx);
        const busy = !!s.ccBusy;
        const src = busy ? ((s.ccStream && s.ccStream.trace) || []) : (picked >= 0 ? (chat[picked].trace || []) : []);
        const secs = (n) => (n / 1000).toFixed(n < 10000 ? 1 : 0) + " s";

        const rows = src
          // A tool still running is the live row, not a completed one.
          .filter((e) => !(busy && e.kind === "tool" && e.running))
          .map((e, i) => {
            if (e.kind === "step") {
              const st = e.step || {};
              const n = (st.queries || []).reduce((a, q) => a + (Number(q.matched_rows) || 0), 0);
              return {
                key: "e" + i, icon: TRACE_ICON[st.stage] || "ph-check-circle", mono: false,
                title: st.label || st.stage || "Step",
                detail: st.detail || "",
                meta: n ? n + (n === 1 ? " row" : " rows") : "",
                parts: (st.parts || []).slice(0, 4).map((p, j) => ({ key: j, text: p.text || p.id || "", scope: p.scope || "" })),
                issues: (st.issues || []).slice(0, 3)
              };
            }
            if (e.kind === "tool") {
              return {
                key: "e" + i, icon: "ph-wrench", mono: true,
                title: e.tool, detail: "",
                meta: typeof e.ranMs === "number" ? secs(e.ranMs) : "",
                parts: [], issues: []
              };
            }
            if (e.kind === "switch") {
              return {
                key: "e" + i, icon: "ph-arrows-left-right", mono: false,
                title: "Handed to " + e.to,
                detail: e.from ? "from " + e.from : "",
                meta: "", parts: [], issues: []
              };
            }
            return {
              key: "e" + i, icon: "ph-lightbulb", mono: false,
              title: e.label || "Thinking", detail: e.text || "",
              meta: "", parts: [], issues: []
            };
          });

        // Once a turn is on record, its queries hang under the tool rows and each row can be
        // corrected (logic/corrections.js). Unchanged while the turn runs or when unknown.
        const railRows = busy ? rows : this.crAugmentRows(rows, picked >= 0 ? chat[picked] : null);
        const elapsed = busy
          ? (s.ccTick ? s.ccTick + " s" : "")
          : (picked >= 0 && typeof chat[picked].ms === "number" ? secs(chat[picked].ms) : "");
        // The question this trace belongs to, so a replayed run says which one it was.
        let forQ = "";
        if (!busy && picked > 0 && chat[picked - 1] && chat[picked - 1].role === "you") forQ = chat[picked - 1].text;
        if (busy) { for (let i = chat.length - 1; i >= 0; i -= 1) { if (chat[i].role === "you") { forQ = chat[i].text; break; } } }

        return {
          // The stored run can be all there is: a re-run's own trace is one note, and a trace
          // shed to fit the browser's storage is none.
          orchTraceShow: chatView && (busy || railRows.length > 0),
          orchTraceRows: railRows,
          orchTraceLive: busy,
          orchTraceLiveLabel: (s.ccStream && s.ccStream.reasoning) || "Reading the graph…",
          orchTraceElapsed: elapsed,
          orchTraceTitle: busy ? "Working" : "Run trace",
          orchTraceFor: forQ,
          orchTraceCount: railRows.length + (busy ? 1 : 0),
          // Which turn's trace is on screen, as one value the rail can key its swap
          // animation on — distinct from orchTraceRows, which also changes shape as a
          // live run's rows grow (that growth should not replay the swap).
          orchTraceKey: busy ? "live" : (picked >= 0 ? "turn-" + picked : "empty"),
          // Only offered once a past turn is pinned, so it never appears on the live run.
          orchTraceUnpinShow: !busy && typeof s.ccTraceIdx === "number" && s.ccTraceIdx !== lastIdx,
          // "Follow latest": drop the pin and bring the newest turn back into view — clearing
          // the pin alone would do nothing visible while the reader is still scrolled up.
          orchTraceUnpin: () => {
            this.setState({ ccTraceIdx: null });
            if (typeof window === "undefined" || !window.scrollTo) return;
            const reduce = !!(window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches);
            window.scrollTo({ top: document.documentElement.scrollHeight, behavior: reduce ? "auto" : "smooth" });
          },
          orchTraceStop: () => this.ccStop(),
          // The scroll-spy's write path (Chat.jsx): which traced turn is currently under the
          // rail's focus line becomes the one the rail shows, the same state a manual "Show
          // the run" click sets — so scrolling and clicking can never disagree with each other.
          orchTraceFollow: (i) => { if (this.state.ccTraceIdx !== i) this.setState({ ccTraceIdx: i }); }
        };
      })(),

      // Stop a turn in flight. Only offered while one is running.
      orchStopShow: chatView && s.ccBusy ? "inline-flex" : "none",
      orchStop: () => this.ccStop(),

      // Documents and photos staged for the next question. The backend routes by type:
      // CSV/Excel to the migration flow, PDF/Word/images to doc-rag indexing.
      orchAttachShow: chatView ? "flex" : "none",
      // The attach BUTTON, as distinct from the tray of files already staged above:
      // orchAttachShow answers "is this the chat view", this also answers "may this
      // account add data at all" (logic/auth.js's accountCanIngest).
      orchAttachPickShow: chatView && accountCanIngest(s) ? "flex" : "none",
      orchFiles: (s.ccFiles || []).map((f, i) => ({
        key: i,
        name: f.name,
        size: f.size < 1024 ? f.size + " B" : f.size < 1048576 ? Math.round(f.size / 1024) + " KB" : (f.size / 1048576).toFixed(1) + " MB",
        isImage: /^image\//.test(f.type || ""),
        icon: /^image\//.test(f.type || "") ? "ph-image" : /csv|sheet|excel/i.test(f.type || f.name) ? "ph-table" : "ph-file-text",
        drop: () => this.ccDropFile(i)
      })),
      orchFileCount: (s.ccFiles || []).length,
      // The tray itself, shown whenever something is staged. Not orchAttachShow: that asks
      // "is this the chat view", and Home with the chat closed is not — so a file staged
      // from the Home bar got its building card but never its name.
      orchTrayShow: (s.ccFiles || []).length ? "flex" : "none",
      // A staged spreadsheet is a migration. Sending it with nothing typed starts the run
      // here and opens its first gate in the transcript; this is the same thing with a
      // button on it, for a reader who has typed a question and wants the file migrated
      // rather than asked about.
      orchMigrateShow: (s.ccFiles || []).some(isSpreadsheet) ? "flex" : "none",
      orchMigrateHere: () => this.mgStartFromChat(),
      // ── the held document this composer is answering (logic/chatCases.js) ──
      // Shown whenever a case is open, because the next sentence goes somewhere other than
      // the orchestrator and the reader must never have to guess which.
      ...(() => {
        const open = !!s.ccCaseId;
        const doc = docLabel(s.ccCaseDoc);
        return {
          ccCaseShow: open ? "flex" : "none",
          // A case this chat opened takes the next message. One found on the server is only
          // offered: the label says so, and "Answer it here" is what points the composer at it.
          ccCaseLabel: !open ? "" : (s.ccCaseOffered ? "A document is still held — " : "Answering a held document — ") + doc,
          ccCaseQuestion: !open ? "" : s.ccCaseOffered
            ? ((s.ccCaseQuestion ? s.ccCaseQuestion + " " : "") + "Your messages still go to the orchestrator; choose Answer it here to reply to this instead.")
            : (s.ccCaseQuestion || ""),
          ccCaseTakeShow: open && s.ccCaseOffered ? "inline-block" : "none",
          ccCaseTake: () => this.ccCaseTake(),
          ccCaseDrop: () => this.ccCaseClear()
        };
      })(),
      // The same gate the controls are hidden behind, applied where the files actually
      // arrive. Hiding a control is a statement about the screen; this is the one place
      // every attach point funnels through, so a stale render, a re-opened dock or a
      // control that got drawn before /me answered cannot stage a file the account is not
      // allowed to send. The input is still cleared, so nothing sits half-picked.
      orchPickFiles: (e) => {
        if (accountCanIngest(s)) this.ccAddFiles(e.target.files);
        e.target.value = "";
      },
      // ── which building an attachment is FILED against (logic/chatBuilding.js) ──
      // Shown only when files are staged: a question with no attachment is not a filing.
      // Without a building the backend indexes the file and skips validation entirely, so
      // nothing reaches the ingestion audit trail and the document binds to nothing — which
      // is a consequence worth stating rather than a default worth hiding.
      ...(() => {
        // ASKED FOR A SPREADSHEET TOO, AND HERE IS WHY.
        //
        // It is tempting to read this as a question about documents only — a migration's
        // rows land in plenum_cafm through the gates, not "filed against a building". On
        // 22 Sep 2026 it was hidden for a tray of only spreadsheets on exactly that
        // reasoning, and the reasoning was wrong: svc-deepagents' batch worker calls
        // bind_and_log(building_id), record_ingestion_audit(building_id=…) and
        // record_usage(building_id=…) for EVERY file it drives, spreadsheets included
        // (workers/ingest_batch_worker.py). Without a building a migration binds to
        // nothing and leaves no audit row — the same consequence a document has.
        const sheets = (s.ccFiles || []).filter(isSpreadsheet);
        const docFiles = (s.ccFiles || []).filter((f) => !isSpreadsheet(f));
        const staged = (s.ccFiles || []).length > 0;
        // What is actually at stake differs by what is staged, so the warning says the
        // true consequence rather than one sentence stretched over both.
        const kind = docFiles.length && sheets.length ? "both" : sheets.length ? "sheets" : "docs";
        const chosenId = this.cbFilingBuildingId();
        const acct = s.account || {};
        // A list read for another company is never offered: filing against one of its
        // buildings would bind this company's upload to someone else's (cbEnsureBuildings
        // re-reads it when the picker opens).
        const all = Array.isArray(acct.buildings) && (acct.buildingsOrg || null) === (s.viewOrgId || null)
          ? acct.buildings : [];
        const chosen = chosenId ? (all.find((b) => b.id === chosenId) || null) : null;
        const q = String(s.cbQuery || "").trim().toLowerCase();
        // Searched on code as well as name: three buildings called "MixedUse 004" is normal
        // in this data, and a list of identical names cannot be chosen from.
        const matches = (q
          ? all.filter((b) => String(b.name || "").toLowerCase().includes(q)
            || String(b.building_code || "").toLowerCase().includes(q))
          : all).slice(0, 60);
        return {
          cbShow: staged ? "flex" : "none",
          cbChosen: !!chosenId,
          cbLabel: chosenId
            ? "Filing against " + (chosen ? chosen.name : (s.cbBuildingName || s.declFor || "a building"))
              + (chosen && chosen.building_code ? " · " + chosen.building_code : "")
            : "No building selected",
          cbWarn: chosenId
            ? (kind === "sheets"
                ? "The migration is recorded against this building — the ingest is bound to it and the audit trail names it."
                : "Each file is checked against this building before it is bound. Anything that does not belong is held and put back to you as a question.")
            : (kind === "sheets"
                ? "No building selected — the migration still runs and its rows still land in the Hoist Graph, but it binds to no building and leaves no row in the ingestion audit trail."
                : kind === "both"
                  ? "No building selected — the documents will be indexed and searchable but not validated, and neither they nor the migration will be filed against a building or recorded in the audit trail."
                  : "No building selected — the documents will be indexed and searchable, but not validated, not filed against a building, and not recorded in the audit trail."),
          cbPickerOpen: !!s.cbPickerOpen && staged,
          cbQuery: s.cbQuery || "",
          cbOpen: () => this.cbOpenPicker(),
          cbClose: () => this.cbClosePicker(),
          cbSetQuery: (e) => this.cbSetQueryText(e),
          cbClear: () => this.cbClearBuilding(),
          cbHoist: () => this.cbHoistNew(),
          cbEmpty: matches.length === 0,
          cbLoading: !!s.cbLoading,
          cbEmptyText: s.cbLoading
            ? "Loading this company's buildings…"
            : "No building matches that. Check the code, or hoist a new one.",
          cbMatches: matches.map((b) => ({
            id: b.id,
            name: b.name || "(unnamed)",
            code: b.building_code || "",
            on: b.id === chosenId,
            pick: () => this.cbPickBuilding(b.id, b.name)
          }))
        };
      })(),
      closeOrch: () => this.closeOrch(),
      // The top-bar icon opens the dock beside a page; on the chat page the page is already the
      // orchestrator, so it just puts the caret in the composer.
      openOrch: () => (s.view === "chat" ? this.ccOpenChat() : this.setState({ orchOpen: true })),
      fInputs: s.flow === "inputs",
      fiTitle: s.fLabel,
      fiFields: (spec0 && spec0.inputs || []).map((fd) => ({
        label: fd.label, ph: fd.ph || "", value: s.fiVals[fd.key] || "",
        isText: fd.type !== "select" ? "flex" : "none",
        isSelect: fd.type === "select" ? "flex" : "none",
        inputType: fd.type === "date" ? "date" : "text",
        options: fd.options || [],
        set: (e) => { const v = e.target.value; this.setState((p) => ({ fiVals: Object.assign({}, p.fiVals, { [fd.key]: v }) })); }
      })),
      fiContinue: () => {
        if (!spec0) return;
        const m = spec0.mail(s.fiVals, s.fSubject || "the flagged item", s.fVendor || "the responsible vendor");
        this.setState({ flow: "email", emKind: spec0.k, emKicker: m.kicker, emTo: m.to, emSubject: m.subject, emBody: m.body });
        this.emCheckHistory();
      },

      // Ingest documents: a real upload against the orchestrator (deepAgentsApi.runStatefulWithFiles
      // via ccAsk/askScoped), not a canned completion message. Files ride the same tray the
      // composer's attach button stages (ccFiles/orchFiles below) — attach from either place
      // and it is there for both, since it is one upload waiting on one send.
      // The dock's Ingest documents card. Gated at the flow rather than inside the card:
      // an account that may not add data has no use for a building picker with nothing to
      // attach under it, and `flow` survives a reload, so the card could otherwise come
      // back on screen after the toggle was turned off.
      fIngest: s.flow === "ingest" && accountCanIngest(s),
      iBuilding: s.declFor || "",
      // Opened from Upload on a Compliance "Not on record" type: the certificate it is for.
      iExpect: s.ingExpect || "",
      iBuildingOpts: this.iBuildingRows().map((b) => b.name),
      // The dropdown is a list of names because that is what a person picks from. The id
      // is resolved here, once, from the same rows the list came from — so the thing that
      // gets sent is the key and the thing on screen is the name.
      setIBuilding: (e) => this.setState({
        declFor: e.target.value, declForId: this.iBuildingIdFor(e.target.value)
      }),
      iClasses: ["Certificates and statutory evidence", "Contracts and framework agreements", "Asset registers and PPM schedules", "Meter data and consent — MPAN / MPRN", "Invoices and service charge records"],
      iCanRun: (s.ccFiles || []).length > 0 && !!s.declFor,
      iHint: !this.iBuildingRows().length ? "No buildings to file against yet — hoist a building first, then ingest its documents."
        : !(s.ccFiles || []).length ? "Attach at least one document first — certificates, contracts, asset registers, meter data or invoices."
        : !s.declFor ? "Choose which building this is for."
        : "",
      iRun: () => {
        if (!(s.ccFiles || []).length) return this.flash("Attach at least one document first — certificates, contracts, asset registers, meter data or invoices.");
        if (!s.declFor) return this.flash("Choose which building this is for.");
        const n = (s.ccFiles || []).length;
        const expect = s.ingExpect ? " It is the " + s.ingExpect + " the register has no record of." : "";
        this.setState({ flow: null, flowDone: "", ingExpect: "" });
        this.askScoped("Ingest " + n + (n === 1 ? " document" : " documents") + " for " + s.declFor + "." + expect);
      },

      fBooking: s.flow === "booking", fPick: s.flow === "pick", fNew: s.flow === "new",
      // The dock's email card, unless the chat page draws this draft under its answer (it is the
      // same draft; one card for it is enough when the dock is open over the page).
      fEmail: s.flow === "email" && !(s.view === "chat" && emChatPlace(s) !== null), fDone: !!s.flowDone, fDoneText: s.flowDone,
      fDoneTone: emDoneTone(s.flowDone),
      // The chat page's email card (screens/Chat.jsx): the transcript index it goes under, -1 for
      // the end, null for none. Then, once it has closed, what its send did, in the same place —
      // only while that outcome is still the last thing a flow reported.
      emChatAt: emChatPlace(s),
      emChatReceipt: s.view === "chat" && !s.flow && s.emReceipt && s.flowDone && s.flowDone === s.emReceipt.text
        ? { at: s.emReceipt.at >= 0 && s.emReceipt.at < (s.ccChat || []).length ? s.emReceipt.at : -1, text: s.flowDone, tone: emDoneTone(s.flowDone) }
        : null,
      // Cancel on a draft opened from an investigation goes back to that investigation; anywhere
      // else it closes the card. Either way nothing stays armed for the next email.
      // A draft that is sending is not cancelled from under itself — the send decides where the
      // dock goes. The investigation branch clears flowDone: a "Not sent" belonged to the draft.
      // A Decision-queue draft's item, wording and sample mark go with it.
      fCancel: () => this.setState((p) => (p.emSending ? {}
        : Object.assign(p.emFromInv && p.inv && p.flow === "email"
          ? { flow: "investigate", flowDone: "", emFromInv: false }
          : { flow: null, flowDone: "", emFromInv: false },
          { emQueueItemId: null, emSentLabel: "", emSentNote: "", emSample: false, emAt: null, emReceipt: null }))),
      fNewVendor: () => this.setState({ flow: "new" }),

      bk: {
        vendor: bkVendor, vendorMeta: "Accreditation current · LEIA register · 4.2 first-time fix",
        scope: "Statutory inspection and certificate issue — " + (s.fSubject || "flagged obligation"),
        date: s.bkDate, window: s.bkWindow, locked: s.bkLocked ? "true" : "",
        note: s.bkLocked ? "Dates fetched from the vendor's earliest available slot. Edit to override." : "Editing — set the date and window you want, then approve.",
        editLabel: s.bkLocked ? "Edit" : "Lock",
        setDate: (e) => this.setState({ bkDate: e.target.value }),
        setWindow: (e) => this.setState({ bkWindow: e.target.value }),
        edit: () => this.setState((p) => ({ bkLocked: !p.bkLocked })),
        approve: () => this.setState({
          flow: "email", bkLocked: true,
          emKind: "booking", emKicker: "Booking instruction · draft",
          emTo: (bkVendor === "Apex Lifts" ? "ops@apexlifts.co.uk" : "ops@" + bkVendor.toLowerCase().replace(/[^a-z]/g, "") + ".co.uk"),
          emSubject: "Booking instruction — " + (s.fSubject || "statutory inspection") + ", " + s.bkDate,
          emBody: "Dear " + bkVendor + ",\n\nPlease attend to carry out the statutory inspection and certificate issue for " + (s.fSubject || "the obligation named below") + ".\n\nDate: " + s.bkDate + "\nWindow: " + s.bkWindow + "\n\nAccess will be arranged for the window above. Please confirm attendance by return, and upload the satisfactory certificate on completion — it is ingested directly into our compliance record.\n\nThis instruction is issued under the existing framework agreement at contracted rates.\n\nKind regards,\nPlanum Technologies"
        }, () => this.emCheckHistory())
      },

      vendorPool: VENDOR_POOL.concat(s.vendors).map((v) => ({
        name: v.name, spec: v.spec, acc: v.acc,
        pick: () => this.setState({
          flow: "email",
          emKind: "booking", emKicker: "Booking instruction · draft",
          emTo: v.email || "ops@" + v.name.toLowerCase().replace(/[^a-z]/g, "") + ".co.uk",
          emSubject: "Booking instruction — " + (s.fSubject || "statutory inspection") + ", " + s.bkDate,
          emBody: "Dear " + v.name + ",\n\nYou have been assigned as the responsible contractor for " + (s.fSubject || "the obligation named below") + ", replacing the previously appointed vendor.\n\nDate: " + s.bkDate + "\nWindow: " + s.bkWindow + "\n\nYour accreditation has been verified as " + v.acc + ". Please confirm attendance by return, and upload the satisfactory certificate on completion — it is ingested directly into our compliance record.\n\nThis instruction is issued under the existing framework agreement at contracted rates.\n\nKind regards,\nPlanum Technologies",
          fVendor: v.name
        }, () => this.emCheckHistory())
      })),
      poolEmpty: VENDOR_POOL.concat(s.vendors).length === 0,

      nvFields: [
        { label: "Name", key: "name", ph: "Northgate Lift Services Ltd" },
        { label: "Email", key: "email", ph: "ops@northgate.co.uk" },
        { label: "Vendor ID", key: "id", ph: "V-0142" },
        { label: "Phone", key: "phone", ph: "+44 20 7946 0821" }
      ].map((f) => ({
        label: f.label, ph: f.ph, value: s.nv[f.key],
        set: (e) => { const v = e.target.value; this.setState((p) => ({ nv: Object.assign({}, p.nv, { [f.key]: v }) })); }
      })),
      nvSpec: s.nvSpec,
      setNvSpec: (e) => this.setState({ nvSpec: e.target.value }),
      specOpts: ["Lifts — LOLER", "Gas — Gas Safe", "Electrical — NICEIC", "Water hygiene — L8", "Fire safety", "HVAC and refrigeration", "Building fabric"],
      fCreateVendor: () => {
        const v = { name: s.nv.name || "Unnamed contractor", spec: s.nvSpec, acc: "Pending verification", email: s.nv.email || "ops@contractor.com" };
        this.setState((p) => ({
          vendors: p.vendors.concat([v]), flow: "email",
          nv: { name: "", email: "", id: "", phone: "" },
          emKind: "quote", emKicker: "Quote request · draft", emTo: v.email,
          emSubject: "Request for quotation — " + s.nvSpec.split(" — ")[0].toLowerCase() + " works",
          emBody: "Dear " + v.name + ",\n\nYou have been added to the Planum Technologies contractor register for " + s.nvSpec + ".\n\nWe would like to invite a quotation for statutory inspection and remedial works at the property named in the attached scope. Please confirm your accreditation reference and earliest available attendance date with your price.\n\nQuotations received within five working days will be considered for immediate award.\n\nKind regards,\nPlanum Technologies"
        }));
        this.emCheckHistory();
        this.flash(v.name + " created — accreditation pending verification.");
      },

      em: {
        kicker: s.emKicker, to: s.emTo, subject: s.emSubject, body: s.emBody,
        // Sent against an Approvals card item (a queued renewal, a Decision-queue card): the card
        // says so, as the send records itself on that item.
        queued: !!s.emQueueItemId,
        // A renewal the service addressed to the default PM address because it found no vendor
        // contact (to_is_fallback, 28 Oct 2026): the card says so above the To line. Only for the
        // certificate whose draft came back that way, so it never carries onto another email.
        toFallback: s.flow === "email" && s.emKind === "renewal" && !!s.emToFallback && s.emToFallback === s.emCertId,
        // A Cc line, for a model-written draft only: emCc is never carried onto a vendor email.
        canCc: s.emKind === "draft", cc: s.emCc || "",
        setCc: (e) => this.setState({ emCc: e.target.value }),
        // Already sent: the note, and the switch between the reminder and a fresh request.
        prevShow: s.flow === "email" && s.emPrev && s.emPrev.count ? "block" : "none",
        prevNote: historyNote(s.emPrev),
        prevIsReminder: !!s.emReminder,
        prevSwitchLabel: s.emReminder ? "Send as a new request instead" : "Make it a reminder",
        prevSwitch: () => (s.emReminder ? this.emUseOriginal() : this.emUseReminder()),
        setTo: (e) => this.setState({ emTo: e.target.value }),
        setSubject: (e) => this.setState({ emSubject: e.target.value }),
        setBody: (e) => this.setState({ emBody: e.target.value }),
        // Evidence requests carry the generated pack. It is a blob built in the browser,
        // so it is offered as an attachment to open rather than a server-side link.
        packShow: s.emKind === "evidence" && this._ccPack ? "flex" : "none",
        packName: (this._ccPack && this._ccPack.name) || "",
        packSize: this._ccPack ? this._ccPack.kb + " KB" : "",
        openPack: () => { if (this._ccPack) window.open(this._ccPack.url, "_blank"); },
        // The one control in this app that reaches a person outside it, so it reports what
        // actually happened and nothing more.
        //
        // It used to be a bare setState: no request was made, and the transcript then said
        // "Evidence request sent to <address>. Affected invoice lines are held pending the
        // reply." A PM reading that would wait for a reply from a contractor who had never
        // been written to, and treat an invoice hold as something the vendor had been told
        // about. The truthful wording for exactly this case already existed one branch
        // away — "Nothing has left the platform" — but the spec's own `done` string matched
        // first and claimed the send.
        //
        // Now it posts the draft and reads the reply's `status`, not its `ok`: the sender
        // answers ok=true for a dry run as well as a real send, so "sent" and "queued but
        // not delivered" are only distinguishable there.
        sendBusy: !!s.emSending,
        // A draft from a sample card (shown before the live queue answers) states facts no record
        // holds; it is shown for its shape and never sent, whatever address is typed.
        sample: !!s.emSample,
        send: async () => {
          if (s.emSending) return;
          if (s.emSample) {
            return this.setState({ flowDone: "Not sent — this draft comes from a sample card shown before the live queue loaded, so there is no real record behind it. Open the card again once the queue is live." });
          }
          const to = (s.emTo || "").trim();
          if (!to) return this.flash("An address is needed before this can be sent.");
          const kind = s.emKind;
          const subject = s.emSubject || "";
          // The task this draft belongs to. A send takes seconds, and the reader may start
          // something else meanwhile; the outcome then goes to a toast, not over that task.
          const task0 = this.state.orchTask ? this.state.orchTask.id : null;
          const seq = (this._sendSeq = (this._sendSeq || 0) + 1);
          this.setState({ emSending: true });
          // A Decision-queue draft the compliance engine wrote is sent against its queue item, so
          // the item records that its email went (and to whom) the way the Approvals card's send
          // always did.
          const queueItemId = s.emQueueItemId || null;
          let res = null, err = null;
          try {
            res = await opsApi.sendEmail(Object.assign({ to, subject, body: s.emBody || "" },
              queueItemId ? { queue_item_id: queueItemId } : {},
              // A support email copies the asker, so Plenum's reply reaches them. Only a support
              // draft: emCc is never carried onto a vendor or contractor email.
              // A model-written draft (emOpenDraft) carries the Cc its answer showed, editable in the card.
              (kind === "support" || kind === "draft") && s.emCc ? { cc: s.emCc } : {}));
          } catch (e) {
            err = e;
          }
          const status = String((res && res.status) || "").toLowerCase();
          // The backend answers HTTP 200 for a refused draft ({ok:false, error}: no subject,
          // an address without "@") and for a transport that threw ({status:"failed"});
          // neither is a thrown error here. Only "sent", "dry_run" and "handoff" are
          // outcomes. Everything else is a problem, and a problem keeps the draft on screen
          // so it can be corrected and the same message tried again.
          const failed = !err && !!res && (res.ok === false || status === "failed");
          const sent = !err && !failed && status === "sent";
          const dry = !err && !failed && status === "dry_run";
          const handoff = !err && !failed && status === "handoff";
          const unconfirmed = !err && !failed && !sent && !dry && !handoff;
          // The request remembers it went to Plenum — only once it really has.
          if (sent && kind === "support" && s.emSupportId && typeof this.supMarkEmailed === "function") this.supMarkEmailed(s.emSupportId);
          const problem = err
            ? ((err && err.message) || "the mail service did not answer")
            : failed ? ((res && res.error && scrubInternal(String(res.error))) || "the mail service reported a failure")
            : null;
          // A handoff keeps the draft too: a mailto is a URL, mail clients cut long ones
          // short, and nothing has been confirmed sent until the reader presses send there.
          const keepDraft = !!problem || unconfirmed || handoff;
          // A draft whose queue item names a deleted vendor is refused whatever address is typed
          // (12 Oct 2026): retrying cannot work, so it says to dismiss the item.
          const vendorGone = (err && err.reason === "vendor_deleted") || (failed && res && res.reason === "vendor_deleted");
          const outcome = vendorGone
            ? "Not sent. This vendor was deleted — dismiss the item instead."
            : problem
            ? "Not sent — " + String(problem).replace(/\.\s*$/, "") + ". The draft is unchanged; correct it or retry."
            : unconfirmed
              ? "Not confirmed — the mail service reported \"" + (status || "no status")
                + "\" rather than delivery. The draft is unchanged; retry, or check the email log."
              : dry
                ? "Recorded for " + to + " but NOT delivered: the platform is in dry-run "
                  + "mode. It is in the email log with everything it would have sent."
                : handoff
                  ? "Opened in your mail client, addressed to " + to + " — the platform is in "
                    + "handoff mode and sends nothing itself. "
                    + "Press send there. The draft stays here in case your client cut the body short."
                  : null;   // sent: the spec's own wording is accurate once the mail has really gone
          // Handoff: the backend built the mailto; the reader's own client takes it from here.
          if (handoff && res.handoff && res.handoff.mailto_uri && typeof window !== "undefined") {
            window.location.href = res.handoff.mailto_uri;
          }
          // The Assets page's work-order and inspection requests are emails and nothing else
          // (Hussain, 28 Sep 2026: email only), so the confirmation says exactly that. It fell
          // through to "Extension request sent to …" before — the wording of another flow.
          const about = s.fSubject ? " about " + s.fSubject : "";
          // A Decision-queue draft brings its own confirmation (queueDraft.js): what it was, and
          // what the send did and did not change in Hoistra. Without it every flow below that has
          // no wording of its own would end on the extension request's "marked as contested".
          const requestSent = s.emSentLabel
            ? (s.emReminder ? "Reminder" : s.emSentLabel) + " sent to " + to + about + ". " + (s.emSentNote || "It is recorded in the email log.")
            : kind === "wo"
            ? "Work order request sent to " + to + about + ". It is recorded in the email log. No work-order record was created in Hoistra."
            : kind === "inspect"
              ? "Inspection request sent to " + to + about + ". It is recorded in the email log. No inspection or work-order record was created in Hoistra."
              : kind === "records"
                ? "Records request sent to " + to + about + ". It is recorded in the email log. No work-order record was created in Hoistra."
                : kind === "investigate" ? "Sent to " + to + "." : null;
          // The queue item's card re-reads, so it can say its email went out — whichever task
          // the reader is on by now.
          if (!keepDraft && queueItemId && typeof this.queueRefresh === "function") {
            Promise.resolve(this.queueRefresh({ silent: true })).catch(() => {});
          }
          if ((this.state.orchTask ? this.state.orchTask.id : null) !== task0) {
            if (this._sendSeq === seq) this.setState({ emSending: false });
            this.flash((subject ? subject + ": " : "") + (outcome || requestSent || ("Sent to " + to + ".")));
            return;
          }
          // A draft opened from an investigation's actions returns to the investigation, with
          // what happened to it added to the thread — decided from the state as it is NOW, not
          // as it was before the send: a dock closed while the mail was going stays closed.
          this.setState((prev) => {
            const backToInv = !keepDraft && !!prev.inv && !!prev.orchOpen && (kind === "investigate" || !!prev.emFromInv);
            // A draft drawn on the chat page leaves what its send did where it was (emChatReceipt),
            // as the card closes (28 Oct 2026).
            const pagePlace = keepDraft || backToInv ? null : emChatPlace(prev);
            const doneText = backToInv ? "" : (outcome || requestSent || (
              spec0 && spec0.done && spec0.k === kind ? spec0.done(s.fiVals, s.fLabel, s.fSubject)
              : kind === "renewal" ? "Renewal email sent to " + to + "."
              : kind === "quote" ? "Quote request sent to " + to + ". The reply is watched and a scorecard opens on award."
              : kind === "booking" ? "Booking instruction sent to " + to + ". Work order raised for " + s.bkDate + " and the certificate is expected on completion."
              : "Extension request sent to " + to + ". The obligation is marked as contested pending their reply."));
            // A sent renewal is no longer a draft to reopen (28 Oct 2026): the next press of its
            // offer asks the service again instead of the remembered draft and its old queue item.
            const sentKey = !keepDraft && kind === "renewal" && prev.emCertId ? prev.emCertId + ":renewal_email" : "";
            return {
            emSending: false,
            ccOfferDrafts: sentKey && (prev.ccOfferDrafts || {})[sentKey]
              ? Object.fromEntries(Object.entries(prev.ccOfferDrafts).filter(([k]) => k !== sentKey))
              : prev.ccOfferDrafts,
            emReceipt: pagePlace === null ? (keepDraft ? prev.emReceipt : null) : { at: pagePlace, text: doneText },
            emFromInv: keepDraft ? prev.emFromInv : false,
            // A draft still on screen keeps its item, so its retry is recorded against it too.
            emQueueItemId: keepDraft ? prev.emQueueItemId : null,
            emSentLabel: keepDraft ? prev.emSentLabel : "",
            emSentNote: keepDraft ? prev.emSentNote : "",
            // An approved evidence request is remembered against the certificate so its row
            // stops offering the same request again — but only once it has genuinely gone.
            ccRequested: sent && kind === "evidence" && s.emCertId
              ? Object.assign({}, prev.ccRequested || {}, { [s.emCertId]: true })
              : prev.ccRequested,
            // A problem or a handoff leaves the composer open; a confirmed outcome closes it.
            flow: keepDraft ? prev.flow : (backToInv ? "investigate" : null),
            inv: backToInv
              ? Object.assign({}, prev.inv, {
                  replies: (prev.inv.replies || []).concat([prev.inv.live ? {
                    you: "Send — " + subject,
                    bot: outcome || requestSent || ("Sent to " + to + "."),
                    tag: outcome ? "" : "sent · "
                  } : {
                    you: "Send the email",
                    bot: outcome || ("Sent to " + to + ". The reply lands on this case; a "
                      + "document attached to it is ingested and bound to the asset record "
                      + "automatically.")
                  }])
                })
              : prev.inv,
            flowDone: doneText
            };
          });
        }
      },

      // Recent tasks. De-duplicated by label (asking the same thing three times used to
      // fill the list with itself), stamped with a real elapsed time, and clickable: a
      // row re-runs the instruction it names. Only the compliance console can re-ask,
      // so elsewhere a row just reopens the dock on that task.
      orchRecent: (() => {
        // Every session is a question worth re-asking, not just the ones this dock
        // raised — filtering on kind === "task" hid all five of the seeded ones, which
        // is why the list read empty. `task` carries the raw instruction when the dock
        // recorded it; a seeded row's label IS the question.
        const seen = {};
        return mySessions
          .filter((q) => q !== s.orchTask)
          .filter((q) => { const k = q.task || q.label; if (seen[k]) return false; seen[k] = 1; return true; })
          .slice(0, 6)
          .map((q) => {
            const question = q.task || q.label;
            const canAsk = chatView;
            return {
              label: q.label,
              when: ago(q.at),
              hint: canAsk ? "Re-run" : "Open",
              click: () => (canAsk ? this.askNew(question) : this.ask(question, q.k || null))
            };
          });
      })(),
      orchHasRecent: mySessions.some((q) => q !== s.orchTask),

      // The composer's button becomes Stop while a turn is running.
      orchSendBusy: !!s.ccBusy && chatView,
      orchSendIcon: (s.ccBusy && chatView) ? "ph-stop-circle" : "ph-arrow-right",
      orchSendBg: (s.ccBusy && chatView) ? "var(--st-risk)" : "var(--color-accent)",
      orchSendTitle: (s.ccBusy && chatView) ? "Stop this answer" : "Send",
      orchSendClick: () => ((s.ccBusy && chatView) ? this.ccStop() : this.orchSubmitNow()),
      // A conversation's answer still streaming is not "Complete" (17 Nov 2026): a question has
      // no task steps, so the step count alone called it done the moment it was asked.
      orchLiveDot: (s.orchTask && s.orchDone < s.orchTask.steps.length) || (chatView && s.ccBusy) ? "block" : "none",
      orchStatus: chatView && s.ccBusy ? "Answering" + (s.ccTick ? " · " + s.ccTick + " s" : "…") + " · stored as a session when it lands"
        : !s.orchTask ? "Idle — instruct it below, or trigger any action on the page." : (s.orchDone < s.orchTask.steps.length ? "Running · step " + (s.orchDone + 1) + " of " + s.orchTask.steps.length : "Complete · logged to the Activity Log and stored as a session"),
      navOpen: s.navOpen, navClosed: !s.navOpen,
      toggleNav: () => this.setState((p) => ({ navOpen: !p.navOpen })),
      closeNav: () => this.setState({ navOpen: false }),
      newQuery: () => this.newQuery(),
      newSpace: () => this.spNewToggle(),
      // Hoist a building: the dock card (logic/buildingsCrud.js), wired to POST /api/energy/buildings.
      addBuilding: () => this.bcOpenForm(),
      // Ingest documents on its own — for a building that already exists, not only the one
      // just hoisted. A fresh panel, same as opening any other task; nothing preselected.
      ingestDocuments: () => {
        this.ccChatReset();
        this.orchWith('Ingest documents', this.ctxLabel(), 'ingest', { declFor: '', ingExpect: '' });
      },
      allSessions: () => this.openSessions(null),

      /* Spaces: the four engines with their live figures, then the saved spaces from svc-udr
         (spacesLive.js). Sessions: every conversation and task, newest first, with a real
         elapsed time (sessions.js). Both open where they came from. */
      navSpaces: spm.builtin.map((b) => ({
        key: b.key, name: b.name, n: b.badge, icon: b.icon, tone: toneColor(b.tone), title: b.live ? b.kpis.map((k) => k.label + " " + k.value).join(" · ") : "Waiting for the engine to answer",
        active: s.view === "space" && s.spaceKey === b.key,
        click: () => this.openSpace(b.key),
        drop: (ids) => fileMany(ids, b.key)
      })).concat([{
        // Support: the requests themselves, not a place to file other sessions in.
        key: SUPPORT_SPACE_KEY, name: spm.support.name, n: spm.support.open ? spm.support.open + " open" : "", icon: spm.support.icon,
        tone: spm.support.open ? "var(--color-accent)" : "var(--color-neutral-500)",
        title: spm.support.total ? spm.support.open + " open · " + spm.support.resolved + " resolved" : "Your support requests — none yet",
        active: (s.view === "space" && s.spaceKey === SUPPORT_SPACE_KEY) || (s.view === "chat" && this.supIsOn()),
        click: () => this.openSpace(SUPPORT_SPACE_KEY)
      }]).concat(spm.custom.map((c) => ({
        key: c.id, name: c.name, n: c.sessions ? String(c.sessions) : "", icon: "ph-folder-simple", tone: "var(--color-neutral-500)", title: "Saved space" + (c.sessions ? " · " + c.sessions + (c.sessions === 1 ? " session" : " sessions") : ""),
        active: s.view === "space" && s.spaceKey === c.id,
        click: () => this.openSpace(c.id),
        drop: (ids) => fileMany(ids, c.id)
      }))),
      navSpaceNew: !!s.spNew,
      navSpaceName: s.spNewName || "",
      setNavSpaceName: (e) => this.spNewSet(e.target.value),
      navSpaceKey: (e) => { if (e.key === "Enter") this.spCreate(); if (e.key === "Escape") this.spNewCancel(); },
      navSpaceCreate: () => this.spCreate(),
      navSpaceCancel: () => this.spNewCancel(),
      navSpaceBusy: !!s.spBusy,
      navSpaceCanCreate: spm.savedLive && !s.spBusy,
      navSpaceNote: spm.savedLive ? (spm.custom.length ? "" : "No saved spaces yet — add one with +.")
        : s.spLoading ? "Loading saved spaces…"
        : s.spError ? "Saved spaces unavailable — they could not be reached." : "",
      navSpaceNoteTip: s.spError || "",

      // The navigator's Sessions as the Hoistra v2 prototype draws them (14 Dec 2026): a row of
      // category chips, All and then one per space with its count; each session carries its
      // category as a tag that files it; the folder button adds a category. A category IS a
      // space (spaceTargets, fileMany, the New space form): nothing is kept twice.
      ...(() => {
        const catOf = (q) => spaceTargets.find((sp) => inSpace(q, sp)) || null;
        const filt = s.navSessFilter && spaceTargets.some((sp) => sp.key === s.navSessFilter) ? s.navSessFilter : null;
        const shown = filt ? mySessions.filter((q) => inSpace(q, spaceTargets.find((sp) => sp.key === filt))) : mySessions;
        return {
          navSessChips: [{ key: null, label: "All", n: mySessions.length }]
            .concat(spaceTargets.map((sp) => ({ key: sp.key, label: sp.name, n: mySessions.filter((q) => inSpace(q, sp)).length })))
            .map((ch) => Object.assign(ch, { on: filt === ch.key, pick: () => this.setState({ navSessFilter: ch.key }) })),
          navSessions: shown.slice(0, 8).map((q) => {
            const cat = catOf(q);
            return {
              id: q.id,
              label: q.title || q.label,
              when: ago(q.at),
              icon: sessionIcon(q),
              active: q.kind === "chat" && s.sessionId === q.id && s.view === "chat",
              click: () => this.openSession(q.id),
              remove: (e) => { if (e && e.stopPropagation) e.stopPropagation(); this.deleteSession(q.id); },
              // The tag: the space it is filed in (or the engine space that answered it), and
              // a pick that files it. "Unsorted" takes it out of its space.
              cat: cat ? cat.name : "Unsorted", catKey: q.spaceId || "",
              catOpts: [{ v: "", l: "Unsorted" }].concat(spaceTargets.map((sp) => ({ v: sp.key, l: sp.name }))),
              setCat: (e) => fileMany([q.id], e.target.value || null)
            };
          }),
          navSessionsEmpty: !mySessions.length,
          navSessFilterEmpty: !!mySessions.length && !shown.length,
          navSessFilterName: filt ? (spaceTargets.find((sp) => sp.key === filt) || {}).name : "",
          navSessionsMore: "All sessions · " + mySessions.length
        };
      })(),

      // Section badges are the spaces' live figures (the number off the badge) and the live
      // site count; nothing shows until its source has answered.
      //
      // Admin view shows none of these — Buildings, Compliance, Vendors, Energy, Assets,
      // Maintenance are all User-view reports. Admin view's own nav is navAdmin below
      // (Integrations, Users & access, Audit trail); the two are mutually exclusive on
      // s.role, never a mix of both lists at once.
      navSections: s.role === "admin" ? [] : [
        { label: "Buildings", icon: "ph-buildings", key: "buildings_user", count: "" },
        { label: "Compliance", icon: "ph-shield-check", key: "compliance", count: spm.byKey.compliance.count === null ? "" : capCount(spm.byKey.compliance.badge.split(" ")[0]) },
        // Vendors is a notification count: vendors needing action (blocked or below 80), each once.
        { label: "Vendors", icon: "ph-chart-line-up", key: "vendors", count: spm.byKey.vendors.actionRequired === null || spm.byKey.vendors.actionRequired === undefined ? "" : capCount(spm.byKey.vendors.actionRequired) },
        { label: "Energy", icon: "ph-lightning", key: "energy", count: spm.byKey.energy.count === null ? "" : capCount(spm.byKey.energy.badge.split(" ")[0]) },
        { label: "Assets", icon: "ph-cube", key: "assets", count: this.asVals(s).asThreatN > QUEUE_MAX ? capCount(this.asVals(s).asThreatN) : this.asVals(s).asThreatN },
        { label: "Maintenance", icon: "ph-wrench", key: "ops", count: spm.byKey.ops.count === null ? "" : capCount(spm.byKey.ops.badge.split(" ")[0]) },
        { label: "Value Ledger", icon: "ph-coins", key: "ledger", count: "" }
      ].map((n) => {
        const active = (s.view === "module" && s.module === n.key)
          || ((s.view === "buildings" || s.view === "bld") && n.key === "buildings_user")
          || (s.view === "cc" && n.key === "compliance")
          || ((s.view === "vp" || s.view === "vh") && n.key === "vendors")
          || (s.view === "ledger" && n.key === "ledger");
        return {
          key: n.key, label: n.label, icon: n.icon, count: n.count || "", show: n.count ? "flex" : "none",
          color: active ? "var(--color-accent)" : "var(--color-neutral-300)",
          chip: active ? "var(--color-accent-900)" : "transparent",
          click: () => {
            if (n.key === "buildings_user") { window.scrollTo(0, 0); return this.setState({ view: "buildings", role: "user", navOpen: true, detail: null }); }
            if (n.key === "compliance") { window.scrollTo(0, 0); return this.setState({ view: "cc", navOpen: true, detail: null }); }
            if (n.key === "vendors") { window.scrollTo(0, 0); return this.setState({ view: "vp", navOpen: true, detail: null }); }
            if (n.key === "ledger") return this.ledgerOpen();
            return this.openModule(n.key);
          }
        };
      }),

      isReport: s.signedIn && s.view === "report",
      // No card picked → the grid of every card ("cards, easy to view"); a picked card →
      // the single-card detail page (the original CustomReport layout, per-card now).
      reportGridMode: s.signedIn && s.view === "report" && !s.reportKey,
      openReportsGrid: () => { this.setState({ view: "report", reportKey: null, navOpen: true, detail: null, queueOpen: false, paletteOpen: false }); if (typeof window !== "undefined" && window.scrollTo) window.scrollTo(0, 0); },
      isSessions: s.signedIn && s.view === "sessions",
      isSpace: s.signedIn && s.view === "space",
      isAssets: s.signedIn && s.view === "module" && s.module === "assets",
      isMaint: s.signedIn && s.view === "module" && s.module === "ops",
      isInsp: s.signedIn && s.view === "insp",

      // The Sessions page: every conversation and task in this browser, grouped by day,
      // searchable, filterable by space; a row reopens, deletes or files its session.
      sessionsPage: (() => {
        const filter = s.sessionsFilter || null;
        const groups = shapeSessionList(mySessions, { query: s.sessionsQuery, space: filter, owner: myEmail });
        const chips = [{ key: null, label: "All" }]
          .concat(spm.builtin.map((b) => ({ key: b.key, label: b.name })))
          .concat([{ key: SUPPORT_SPACE_KEY, label: spm.support.name }])
          .concat(spm.custom.map((c) => ({ key: c.id, label: c.name })));
        const chats = mySessions.filter((r) => r.kind !== "task").length;
        return {
          count: mySessions.length + (mySessions.length === 1 ? " session" : " sessions") + " — "
            + chats + (chats === 1 ? " conversation, " : " conversations, ") + (mySessions.length - chats) + (mySessions.length - chats === 1 ? " task" : " tasks")
            + (typeof s.sessionsServerCount !== "number" ? "."
              : s.sessionsServerComplete ? ". Full history read from the server."
              : ". The newest " + s.sessionsServerCount + " were read from the server — the rest could not be read just now."),
          // Spaces as drop targets: drag a session (or the selection) onto one to file it there;
          // pick one to list only its sessions.
          spaces: [{ key: null, name: "All sessions", icon: "ph-stack", count: mySessions.length, all: true }]
            .concat(spaceTargets.filter((t) => t.builtin).map((t) => ({ key: t.key, name: t.name, icon: t.icon, builtin: t.builtin, count: mySessions.filter((r) => inSpace(r, t)).length })))
            // Support lists the requests; nothing is dropped into it.
            .concat([{ key: SUPPORT_SPACE_KEY, name: spm.support.name, icon: spm.support.icon, builtin: true, noDrop: true, count: spm.support.total }])
            .concat(spaceTargets.filter((t) => !t.builtin).map((t) => ({ key: t.key, name: t.name, icon: t.icon, builtin: t.builtin, count: mySessions.filter((r) => inSpace(r, t)).length })))
            .map((t) => Object.assign(t, { on: (filter || null) === t.key, pick: () => this.setState({ sessionsFilter: t.key }) })),
          unfiledCount: mySessions.filter((r) => !r.spaceId).length,
          fileMany: fileMany,
          deleteMany: (ids) => { this.deleteSessions(ids); this.flash((ids.length === 1 ? "Session" : ids.length + " sessions") + " deleted."); },
          openSpace: (key) => this.openSpace(key),
          newSpace: {
            open: !!s.spNew, name: s.spNewName || "", busy: !!s.spBusy, canCreate: spm.savedLive && !s.spBusy,
            toggle: () => this.spNewToggle(), set: (e) => this.spNewSet(e.target.value), create: () => this.spCreate(),
            key: (e) => { if (e.key === "Enter") this.spCreate(); if (e.key === "Escape") this.spNewCancel(); },
            cancel: () => this.spNewCancel(),
            note: spm.savedLive ? "" : (s.spLoading ? "Loading saved spaces…" : "Saved spaces could not be reached — the built-in spaces still work.")
          },
          query: s.sessionsQuery || "",
          setQuery: (e) => this.setState({ sessionsQuery: e.target.value }),
          chips: chips.map((c) => ({ label: c.label, on: filter === c.key, pick: () => this.setState({ sessionsFilter: c.key }) })),
          groups: dayGroups(groups),
          empty: !groups.length,
          emptyText: mySessions.length ? "Nothing matches." : "No sessions yet. Ask anything from the home bar — every conversation lands here.",
          newQuery: () => this.newQuery()
        };
      })(),

      // A space page: a built-in engine with its live figures, or a saved space; then the
      // sessions filed there and an ask bar that starts a new one in it.
      spacePage: (() => {
        const e = this.spaceEntry(s.spaceKey);
        if (!e) {
          return {
            missing: true, name: "", kicker: "Space", icon: "ph-folder-simple", kpis: [], groups: [], empty: true,
            emptyText: s.spLoading ? "Loading saved spaces…" : s.spError ? "Saved spaces unavailable — they could not be reached." : "This space is not on record any more.",
            back: () => this.openSessions(null)
          };
        }
        // Support: every request this account raised, narrowed to open or resolved; New support
        // request and the ask bar both open the orchestrator in a fresh support session.
        if (e.support) {
          const filter = s.supFilter === "open" || s.supFilter === "resolved" ? s.supFilter : null;
          const sg = shapeSessionList(mySessions, { space: SUPPORT_SPACE_KEY, status: filter, owner: myEmail });
          return {
            missing: false, isCustom: false, isSupport: true,
            kicker: "Space · Support", name: e.name, icon: e.icon,
            badge: e.badge, badgeColor: e.open ? "var(--color-accent)" : "var(--color-neutral-500)",
            live: true,
            sourceNote: "Every support request you have raised, open or resolved. Kept in this browser.",
            kpis: e.kpis.map((k) => ({ label: k.label, value: String(k.value) })),
            openLabel: "New support request",
            openPage: () => this.openSupport({ fresh: true }),
            statusFilters: [[null, "All", e.total], ["open", "Open", e.open], ["resolved", "Resolved", e.resolved]].map((f) => ({
              label: f[1], n: f[2], on: filter === f[0], pick: () => this.setState({ supFilter: f[0] })
            })),
            ask: s.spaceAsk || "",
            setAsk: (ev) => this.setState({ spaceAsk: ev.target.value }),
            askKey: (ev) => { if (isSendEnter(ev)) this.spaceAskRun(); },
            askRun: () => this.spaceAskRun(),
            askPh: "Describe what you need help with — it opens a new support request",
            groups: dayGroups(sg),
            empty: !sg.length,
            emptyText: e.total
              ? (filter === "open" ? "Nothing open. Every request you raised has been resolved." : "No resolved requests yet.")
              : "No support requests yet. Ask how something works, or describe what went wrong, and it is listed here.",
            spaces: spaceTargets,
            fileMany: fileMany,
            deleteMany: (ids) => { this.deleteSessions(ids); this.flash((ids.length === 1 ? "Request" : ids.length + " requests") + " deleted."); },
            back: () => this.openSessions(null)
          };
        }
        const groups = shapeSessionList(mySessions, { space: e.custom ? e.id : e.key, owner: myEmail });
        return {
          missing: false,
          isCustom: !!e.custom,
          kicker: e.custom ? "Space · saved" : "Space · " + e.page,
          name: e.name,
          icon: e.icon,
          badge: e.custom ? (e.sessions ? e.sessions + (e.sessions === 1 ? " session filed" : " sessions filed") : "Nothing filed yet") : e.badge,
          badgeColor: toneColor(e.tone),
          live: !!e.live,
          sourceNote: e.custom
            ? "Created " + (e.createdAt ? fmtDateTime(e.createdAt) : "—") + (e.createdBy ? " by " + e.createdBy : "")
            : (e.live ? "Live figures" : "Waiting for the engine to answer"),
          kpis: e.kpis.map((k) => ({ label: k.label, value: String(k.value) })),
          openLabel: e.custom ? "" : "Open " + e.page,
          openPage: () => this.openSpacePage(e.key),
          renaming: !!s.spRenaming,
          renameText: s.spRenameText || "",
          startRename: () => this.setState({ spRenaming: true, spRenameText: e.name }),
          setRename: (ev) => this.setState({ spRenameText: ev.target.value }),
          renameKey: (ev) => { if (ev.key === "Enter") this.spRename(e.id, s.spRenameText); if (ev.key === "Escape") this.setState({ spRenaming: false, spRenameText: "" }); },
          saveRename: () => this.spRename(e.id, s.spRenameText),
          cancelRename: () => this.setState({ spRenaming: false, spRenameText: "" }),
          remove: () => this.spDelete(e.id),
          busy: !!s.spBusy,
          ask: s.spaceAsk || "",
          setAsk: (ev) => this.setState({ spaceAsk: ev.target.value }),
          askKey: (ev) => { if (isSendEnter(ev)) this.spaceAskRun(); },
          askRun: () => this.spaceAskRun(),
          askPh: e.custom ? "Ask something to file in " + e.name + "…" : "Ask about " + e.name.toLowerCase() + " — the answer is filed here",
          groups: dayGroups(groups),
          empty: !groups.length,
          emptyText: e.custom ? "Nothing filed here yet. Ask below, or drag a session here from the Sessions page." : "No conversations with this engine yet. Ask below.",
          // The same row options as the Sessions page: move a session to another space, take it
          // out of this one, delete it.
          spaces: spaceTargets,
          fileMany: fileMany,
          deleteMany: (ids) => { this.deleteSessions(ids); this.flash((ids.length === 1 ? "Session" : ids.length + " sessions") + " deleted."); },
          back: () => this.openSessions(null)
        };
      })(),

      // The conversation page's header: which session this is and where it is filed.
      // Which conversation the chat page shows: a new one is read from its end (useFollowBottom).
      chatSessionId: s.sessionId || "",
      chatSessionTitle: (() => { const rec = mySessions.find((x) => x.id === s.sessionId); return rec ? rec.title : (supV.supOn ? "Support" : ""); })(),
      chatSessionMeta: (() => {
        const rec = mySessions.find((x) => x.id === s.sessionId);
        if (!rec) return "";
        const sp = rec.spaceId ? spm.byKey[rec.spaceId] : null;
        return ["Asked from " + rec.page, sp ? "filed in " + sp.name : null, ago(rec.at)].filter(Boolean).join(" · ");
      })(),
      // Built-in spaces too: a session filed in one from the Sessions page read "Not in a space" here.
      chatCanFile: !!s.sessionId,
      chatFileValue: (() => { const rec = mySessions.find((x) => x.id === s.sessionId); return (rec && rec.spaceId) || ""; })(),
      chatFileOptions: [{ value: "", label: "Not in a space" }]
        .concat(spm.builtin.map((b) => ({ value: b.key, label: b.name })))
        .concat(spm.custom.map((c) => ({ value: c.id, label: c.name }))),
      chatFileTo: (e) => { if (s.sessionId) this.fileSession(s.sessionId, e.target.value || null); },
      isCC: s.signedIn && s.view === "cc" && ccOn,
      ccScan: () => this.ccRunScan(),
      ccLastRun: s.ccScanning ? "scanning…" : s.ccLastScan ? fmtTime(s.ccLastScan) + " · scan" : s.ccLoadedAt ? fmtTime(s.ccLoadedAt) + " · register read" : (s.ccLoading ? "loading…" : "not yet · seed data"),
      ccLive: !!s.ccLive,
      ccSourceLabel: s.ccScanning ? "Scanning the register…" : s.ccLive ? "Live" + (s.ccError ? " · refresh failed" : "") : s.ccLoading ? "Connecting…" : "Seed data · backend unreachable",
      ccSourceDot: s.ccScanning ? "var(--color-accent)" : s.ccLive ? (s.ccError ? "var(--st-warn)" : "var(--st-ok)") : s.ccLoading ? "var(--color-neutral-500)" : "var(--st-warn)",
      ccSourceDetail: s.ccScanMsg || s.ccError || "",
      ccRetryShow: !s.ccLoading && !s.ccScanning && (!s.ccLive || !!s.ccError) ? "inline" : "none",
      ccRetry: () => this.ccRetryNow(),
      ccPanelOpen: s.ccPanel,
      ccPanelLabel: s.ccPanel ? "− Close" : "+ Add scope",
      ccTogglePanel: () => this.setState((p) => ({ ccPanel: !p.ccPanel })),
      ccClear: () => this.setState({ ccCountries: [], ccStates: [], ccBuildings: [], ccTile: null }),
      ccSummary: cc.nCountries + (cc.nCountries === 1 ? " country · " : " countries · ")
        + cc.bs.length + (cc.bs.length === 1 ? " building · " : " buildings · ")
        + cc.vs.length + (cc.vs.length === 1 ? " vendor · " : " vendors · ")
        + cc.certs.length + (cc.certs.length === 1 ? " certificate" : " certificates"),

      nyViews: [["building", "Building view"], ["vendor", "Vendor view"]].map((v) => ({
        label: v[1],
        bg: s.nyView === v[0] ? "var(--color-surface)" : "transparent",
        fg: s.nyView === v[0] ? "var(--color-text)" : "var(--color-neutral-500)",
        pick: () => this.setState({ nyView: v[0] })
      })),
      nyItems: cc.needs,

      ccChips: cc.chips,
      ccCols: cc.cols,
      ccTiles: cc.tiles,
      ccPins: cc.pins,
      // The runway is a picture of counts, so it states them: the lapsed zone is labelled
      // with how many sit in it, and each legend key carries the number of dots it
      // explains. Both come from cc.pinCounts, derived from the same rows as the pins.
      ccTicks: [{ label: "lapsed · " + cc.pinCounts.lapsed, color: "var(--st-risk)" }].concat(runwayTicks().map((l) => ({ label: l, color: "var(--color-neutral-500)" }))),
      ccLegend: [
        { label: "solid — lapsed or blocked · " + cc.pinCounts.risk, bg: "var(--st-risk)", border: "0" },
        { label: "ring — expiring within 90 days · " + cc.pinCounts.warn, bg: "var(--color-surface)", border: "2.5px solid var(--st-warn)" },
        { label: "current · " + cc.pinCounts.ok, bg: "var(--st-ok)", border: "0" },
        { label: "shaded band = next 90 days · " + cc.pinCounts.band, bg: "var(--color-divider)", border: "0" },
        { label: cc.pinCounts.total + (cc.pinCounts.total === 1 ? " certificate plotted" : " certificates plotted"), bg: "transparent", border: "1px dashed var(--color-divider)" }
      ],

      ccCols2: s.ccPivot === "matrix" ? "minmax(0,1fr)" : "repeat(auto-fit,minmax(360px,1fr))",
      ccIsMatrix: s.ccPivot === "matrix",
      ccIsList: s.ccPivot !== "matrix",
      // Buildings or the matrix. Vendors moved to the Vendors page (7 Oct 2026); a session still
      // holding the old "vendors" pivot reads as buildings.
      ccListTitle: s.ccPivot === "matrix" ? "Requirement matrix" : "Buildings in scope",
      ccPivots: [["buildings", "Buildings"], ["matrix", "Matrix"]].map((p) => ({
        label: p[1],
        bg: (s.ccPivot === "matrix" ? "matrix" : "buildings") === p[0] ? "var(--color-surface)" : "transparent",
        fg: (s.ccPivot === "matrix" ? "matrix" : "buildings") === p[0] ? "var(--color-text)" : "var(--color-neutral-500)",
        pick: () => this.setState({ ccPivot: p[0], ccTab: 0 })
      })),
      ccRows: cc.rows,
      ccMxCols: "minmax(180px,1.4fr) repeat(" + cc.mxTypes.length + ", 62px)",
      ccMxHead: cc.mxShort.map((sh, i) => ({ label: sh, tip: cc.mxTypes[i] })),
      ccMxRows: cc.mxRows,
      ccMxLegend: ["ok", "warn", "risk", "gap", "na"].map((k) => Object.assign({ label: cc.mxLabel[k], glyph: cc.mxGlyph[k] }, MK[k])),

      ccCrumb: cc.crumb,
      ccFocusName: cc.focus ? cc.focus.name : "",
      ccFacts: cc.facts,
      ccTabs: cc.tabs,
      ccPaneCerts: s.ccTab === 0,
      ccPaneVendors: s.ccTab === 1,
      ccPaneServed: false,
      ccPaneGaps: s.ccTab === 2,
      ccServedRows: cc.servedRows,
      ccServedEmpty: cc.servedRows.length ? "none" : "block",
      ccCertRows: cc.certRows,
      ccCertEmpty: cc.certRows.length ? "none" : "block",
      ccVendorRows: cc.vendorRows,
      ccVendorEmpty: cc.vendorRows.length ? "none" : "block",
      ccGapRows: cc.gapRows,
      ccFocused: cc.queueOpenCC, ccBrowse: !cc.queueOpenCC,
      ccScopeNote: "within " + cc.ccScopeNote,
      qTitle: cc.qTitle, qHint: cc.qHint, qCount: cc.qCount,
      qModeCerts: cc.qModeCerts, qModeBuildings: cc.qModeBuildings, qModeGaps: cc.qModeGaps,
      qBuildingRows: cc.qBuildingRows, qGapRows: cc.qGapRows,
      qItems: cc.qItems, qEmpty: cc.qEmpty, closeCCQueue: cc.closeCCQueue,
      // The report page reads the card in view (reports.js / api/routes/reports.py's
      // card_to_dict). Status is explicit: pending (never run), running, ready, or failed —
      // and a failed refresh keeps the last good run visible in the history strip.
      report: (() => {
        const next = rep && rep.next_run_at ? fmtDateTime(rep.next_run_at) : null;
        return {
          title: rep ? rep.name : "",
          kicker: rep ? "Asks “" + rep.prompt + "”" + (rep.source_page ? ", pinned from " + rep.source_page : "") + "." : "",
          lastRun: !rep ? ""
            : rep.status === "running" ? "Refreshing now…"
            : rep.last_run_at ? "Last refreshed " + fmtDateTime(rep.last_run_at)
            : rep.last_tried_at ? "Last attempt failed " + fmtDateTime(rep.last_tried_at)
            : "First refresh pending",
          meta: !rep ? "" : (rep.refresh_label || "") + (next && rep.status !== "running" ? " · next " + next : "") + " · refreshed by the server, not this browser",
          runAt: repRun ? fmtDateTime(repRun.ran_at) : "",
          runMs: repRun && typeof repRun.duration_ms === "number" ? Math.round(repRun.duration_ms / 1000) + " s" : "",
          tools: repRun && (repRun.tool_calls || []).length ? repRun.tool_calls.map((t) => (t && t.tool) || t).join(" · ") : "",
          // `status`, `answer` and `rich` used to live here for the single prose block the
          // page rendered. ReportCards reads the run itself now (reportBlocks below), so
          // nothing consumed them — and building `rich` re-ran overdueBars() over every
          // certificate a second time on every render to populate a key no one read.
          runs: rep ? (rep.runs || []).map((r, k) => ({
            label: fmtDateTime(r.ran_at) + (r.error || r.ok === false ? " · failed" : ""),
            active: k === (s.reportRunIdx || 0),
            pick: () => this.setState({ reportRunIdx: k })
          })) : []
        };
      })(),
      // The answer, as cards. Each one can go in the tray and come back; the tray is the
      // side panel beside the grid. Hiding never touches the answer itself — Export still
      // writes every section — so nothing is ever actually lost.
      ...(() => {
        const all = this.rpRunCards(repRun);
        const hidden = rep ? hiddenFor(s.reportHidden, s.account, rep.id) : [];
        const isHidden = (c) => hidden.indexOf(c.key) > -1;
        const shown = all.filter((c) => !isHidden(c));
        // Order the tray the way the answer orders the cards, not the order they were hidden
        // — a reader looking for what they put away is looking for where it used to sit.
        const away = all.filter(isHidden);
        // A key in the hidden set with no card behind it: the section was in a previous
        // refresh and this one does not have it. Kept in storage (it may come back) but
        // shown in the tray as gone, so the count never lies about what can be restored.
        const orphans = hidden.filter((k) => !all.some((c) => c.key === k));
        return {
          reportBlocks: shown.map((c) => ({
            key: c.key, kind: c.kind, title: c.title, span: c.span, data: c.data,
            open: (s.reportOpenBlocks || []).indexOf(c.key) > -1,
            toggleOpen: (e) => { if (e && e.stopPropagation) e.stopPropagation(); this.rcToggleOpen(c.key); },
            hide: (e) => { if (e && e.stopPropagation) e.stopPropagation(); this.rcHide(c.key); }
          })),
          reportBlocksEmpty: all.length > 0 && shown.length === 0,
          reportHasBlocks: all.length > 0,
          reportTrayOpen: !!s.reportTrayOpen,
          reportTrayCount: away.length + orphans.length,
          toggleReportTray: () => this.rcToggleTray(),
          restoreAllReportBlocks: () => this.rcRestoreAll(),
          reportTrayItems: away.map((c) => ({
            key: c.key, title: c.title || "Untitled section", kind: c.kind, gone: false,
            restore: () => this.rcRestore(c.key)
          })).concat(orphans.map((k) => ({
            key: k, title: k.replace(/^[a-z]+:/, "").replace(/-/g, " "), kind: "gone", gone: true,
            restore: () => this.rcRestore(k)
          })))
        };
      })(),
      reportPending: !!rep && !repRun && rep.status !== "running",
      reportRunning: !!rep && rep.status === "running",
      reportReady: !!repRun && !repRun.error && repRun.ok !== false,
      reportFailed: !!repRun && (!!repRun.error || repRun.ok === false),
      reportFailedText: repRun && repRun.error ? scrubInternal(String(repRun.error)) : "",
      reportHasRuns: !!rep && (rep.runs || []).length > 1,
      runReport: () => { if (rep) this.rpRunCard(rep.id); },
      exportReport: () => { if (rep) this.rpExport(rep.id, s.reportRunIdx || 0); },
      // Server-side and permanent, so the first click only arms it (reports.js's rpArm).
      deleteReport: () => {
        if (!rep) return;
        if (s.rpArmed !== "detail:" + rep.id) return this.rpArm("detail:" + rep.id);
        return this.rpDeleteCard(rep.id);
      },
      deleteReportLabel: rep && s.rpArmed === "detail:" + rep.id ? "Click again to delete" : "Delete",
      deleteReportTitle: rep && s.rpArmed === "detail:" + rep.id
        ? "This removes the card and its refresh history for good"
        : "Delete this track card",
      deleteReportArmed: !!rep && s.rpArmed === "detail:" + rep.id,

      reportsLoading: s.reportsLoading,
      reportsError: s.reportsError,

      reportMenu: s.reportMenu,
      reportName: s.reportName,
      setReportName: (e) => this.setState({ reportName: e.target.value }),
      // Opening goes through rpOpenBuilder so the newest conversation is already picked (8 Oct 2026).
      toggleReportMenu: () => (this.state.reportMenu
        ? this.setState({ reportMenu: false, reportName: "", reportQuery: "", reportSrcId: null, reportQuestion: null, reportPageSrc: null })
        : this.rpOpenBuilder(null)),
      cancelReport: () => this.setState({ reportMenu: false, reportName: "", reportPageSrc: null }),
      // From a session's ⋯ menu: the builder opens with that session chosen.
      openReportFor: (id) => this.setState({ reportPageSrc: null }, () => this.rpOpenBuilder(id)),
      createReport: () => this.rpCreate(),
      reportCadences: (s.reportPresets || []).map((c, k) => ({
        label: c.label,
        tick: k === s.reportCad ? "ph-radio-button" : "ph-circle",
        color: k === s.reportCad ? "var(--color-accent)" : "var(--color-neutral-500)",
        chip: k === s.reportCad ? "var(--color-accent-900)" : "transparent",
        pick: () => this.setState({ reportCad: k })
      })),
      reportDaysShow: ((s.reportPresets || [])[s.reportCad] || {}).pick_days ? "flex" : "none",
      reportDays: DAYS.map((d, k) => {
        const on = s.reportDays.indexOf(k) > -1;
        return {
          label: d.charAt(0),
          title: d,
          bg: on ? "var(--color-accent)" : "transparent",
          fg: on ? "var(--accent-ink)" : "var(--color-neutral-400)",
          edge: on ? "var(--color-accent)" : "var(--color-divider)",
          pick: () => this.setState((p) => ({
            reportDays: p.reportDays.indexOf(k) > -1 ? p.reportDays.filter((x) => x !== k) : p.reportDays.concat([k]).sort()
          }))
        };
      }),
      reportTime: s.reportTime,
      setReportTime: (e) => this.setState({ reportTime: e.target.value }),
      reportCadenceNote: "The server re-asks the question on this schedule — no browser tab needs to stay open. The first answer is ready shortly after you create it.",
      // Sources: every session — conversations and tasks — newest first, searchable (7 Oct 2026;
      // it used to offer the newest five conversations only). A report re-asks one question; a
      // conversation's is its own, a task's is a status question about it, and either can be
      // reworded before the card is made (reportQuestionFor, logic/reports.js).
      ...(() => {
        const q = String(s.reportQuery || "").trim().toLowerCase();
        const kind = s.reportFilter || "all";
        const madeFrom = {};
        myCards.forEach((c) => { if (c && c.source_session_id) madeFrom[c.source_session_id] = true; });
        // A page's "Schedule track" (actions.js) puts that page first, as a source of its own.
        const pageSrc = pageSource(s);
        const all = pageSrc ? [pageSrc].concat(mySessions) : mySessions;
        const shown = all.filter((r) => (kind === "all" || r.kind === "page" || (kind === "tasks" ? r.kind === "task" : r.kind !== "task"))
          && (!q || String(r.title || "").toLowerCase().indexOf(q) > -1));
        const cur = all.find((r) => r.id === s.reportSrcId) || null;
        const n = (x) => x.length;
        return {
          reportSources: shown.map((r) => {
            const on = !!cur && r.id === cur.id;
            const asked = questionCount(r);
            return {
              id: r.id, label: r.title || r.label, on: on, task: r.kind === "task",
              icon: sessionIcon(r),
              meta: r.kind === "page" ? "This page · asks its own question each refresh"
                : [r.kind === "task" ? "Task" : (asked ? asked + (asked === 1 ? " question" : " questions") : "Conversation"),
                  r.page ? "from " + r.page : "", ago(r.at)].filter(Boolean).join(" · "),
              hasReport: !!madeFrom[r.id],
              pick: () => this.setState({ reportSrcId: r.id, reportQuestion: reportQuestionFor(r), reportName: "" })
            };
          }),
          reportSourcesEmpty: !all.length,
          reportNoMatch: !!all.length && !shown.length,
          reportQuery: s.reportQuery || "",
          setReportQuery: (e) => this.setState({ reportQuery: e.target.value }),
          reportFilters: [["all", "All", n(all)], ["chats", "Conversations", n(all.filter((r) => r.kind !== "task"))], ["tasks", "Tasks", n(all.filter((r) => r.kind === "task"))]]
            .map(([k, label, count]) => ({ key: k, label: label, count: count, on: kind === k, pick: () => this.setState({ reportFilter: k }) })),
          reportPicked: !!cur,
          reportPickedTask: !!cur && cur.kind === "task",
          reportPickedPage: !!cur && cur.kind === "page",
          reportQuestion: cur ? (s.reportQuestion !== undefined && s.reportQuestion !== null ? s.reportQuestion : reportQuestionFor(cur)) : "",
          setReportQuestion: (e) => this.setState({ reportQuestion: e.target.value }),
          reportNamePh: cur ? (cur.kind === "page" ? cur.page + " track" : (cur.title || "Track name")) : "Track name",
          reportCanCreate: !!cur && !!String((s.reportQuestion !== undefined && s.reportQuestion !== null ? s.reportQuestion : reportQuestionFor(cur)) || "").trim()
        };
      })(),

      navReports: (s.role === "admin" ? [] : myCards).map((c) => {
        const active = s.view === "report" && s.reportKey === c.id;
        const armed = s.rpArmed === "nav:" + c.id;
        return {
          name: c.name,
          badge: armed ? "Delete?" : cardStatusBadge(c),
          color: active ? "var(--color-accent)" : "var(--color-neutral-300)",
          chip: active ? "var(--color-accent-900)" : "transparent",
          click: () => this.rpOpen(c.id),
          // The list is where a person actually looks at their reports, so it is where
          // deleting one belongs — no need to open it first. Armed, then confirmed.
          armed: armed,
          removeColor: armed ? "var(--st-risk)" : "var(--color-neutral-500)",
          removeTitle: armed ? "Click again to delete " + c.name + " for good" : "Delete " + c.name,
          remove: (e) => {
            if (e && e.stopPropagation) e.stopPropagation();
            if (!armed) return this.rpArm("nav:" + c.id);
            return this.rpDeleteCard(c.id);
          }
        };
      }),

      // The grid every report card renders in — "cards, easy to view", with a checkbox per
      // card so several can be picked at once and removed together. Feeds both the sidebar's
      // header click (into a grid view) and the top of the single-card detail page.
      // Empty means no REPORTS, not no cards: a report whose cards have all been deleted
      // still has to render, or the only thing that can delete it is off the screen.
      reportGridEmpty: !myReports.length,
      // No cards because the read failed is not "no report cards yet" — say which it is.
      reportGridFailed: !myReports.length && !!s.reportsError,
      reportGridFailText: "Your track cards could not be read (" + (s.reportsError || "") + "). They are not gone — this page could not reach them. Refresh to try again.",
      reportSelectedCount: (s.reportSelected || []).length,
      reportAnySelected: (s.reportSelected || []).length > 0,
      reportAllSelected: myCards.length > 0 && (s.reportSelected || []).length === myCards.length,
      toggleSelectAllReports: () => this.setState((p) => ({
        reportSelected: (p.reportSelected || []).length === myCards.length ? [] : myCards.map((c) => c.id)
      })),
      deleteSelectedReports: () => {
        if (s.rpArmed !== "bulk") return this.rpArm("bulk");
        return this.rpDeleteSelected();
      },
      deleteSelectedLabel: s.rpArmed === "bulk"
        ? "Click again to delete " + (s.reportSelected || []).length
        : "Delete selected",
      deleteSelectedArmed: s.rpArmed === "bulk",
      clearReportSelection: () => { this.rpDisarm(); this.rpClearSelection(); },

      // The reports themselves — the containers the cards sit in. The backend has always had
      // two levels (a report holds cards) but nothing here ever showed the outer one, which
      // left DELETE /api/reports/{id} unreachable and an emptied report impossible to clear.
      reportGroups: myReports.map((r) => {
        const cards = r.cards || [];
        const armed = s.rpArmed === "report:" + r.id;
        return {
          id: r.id,
          name: r.name,
          count: cards.length + (cards.length === 1 ? " card" : " cards"),
          armed: armed,
          cardIds: cards.map((c) => c.id),
          deleteLabel: armed
            ? (cards.length ? "Click again — deletes " + cards.length + " card" + (cards.length === 1 ? "" : "s") : "Click again to delete")
            : "Delete track",
          deleteTitle: armed
            ? "This deletes the track and every card on it, for good"
            : "Delete this whole track" + (cards.length ? " and its " + cards.length + " card" + (cards.length === 1 ? "" : "s") : ""),
          remove: (e) => {
            if (e && e.stopPropagation) e.stopPropagation();
            if (!armed) return this.rpArm("report:" + r.id);
            return this.rpDeleteReport(r.id);
          }
        };
      }),
      reportCards: myCards.map((c) => {
        const run = (c.runs || [])[0] || c.latest_run || null;
        const failed = run && (run.error || run.ok === false);
        // Scrubbed before it is cut, so a cut never leaves half an internal name behind.
        const snippet = scrubInternal(run && !failed ? String(run.answer || "") : (failed ? String(run.error || "") : "")).slice(0, 140);
        return {
          id: c.id,
          name: c.name,
          prompt: c.prompt,
          badge: cardStatusBadge(c),
          statusColor: c.status === "error" ? "var(--st-risk)" : c.status === "running" ? "var(--color-accent)" : c.status === "paused" ? "var(--color-neutral-500)" : "var(--st-ok)",
          snippet: snippet,
          lastRun: c.status === "running" ? "Refreshing now…" : c.last_run_at ? fmtDateTime(c.last_run_at) : "Not run yet",
          active: s.view === "report" && s.reportKey === c.id,
          selected: (s.reportSelected || []).indexOf(c.id) > -1,
          reportId: c.report_id,
          open: () => this.rpOpen(c.id),
          toggleSelect: (e) => { if (e && e.stopPropagation) e.stopPropagation(); this.rpToggleSelect(c.id); },
          runNow: (e) => { if (e && e.stopPropagation) e.stopPropagation(); this.rpRunCard(c.id); },
          armed: s.rpArmed === "grid:" + c.id,
          removeColor: s.rpArmed === "grid:" + c.id ? "var(--st-risk)" : "var(--color-neutral-400)",
          removeTitle: s.rpArmed === "grid:" + c.id ? "Click again to delete for good" : "Delete this card",
          remove: (e) => {
            if (e && e.stopPropagation) e.stopPropagation();
            if (s.rpArmed !== "grid:" + c.id) return this.rpArm("grid:" + c.id);
            return this.rpDeleteCard(c.id);
          }
        };
      }),

      // The Decision queue, live: pending approvals (compliance + vendor), open energy
      // anomalies and maintenance decisions owed, ranked by consequence (queueLive.js).
      // Seed cards only until any of those reads answers. A card opens the page it is about
      // and the dock with the email that resolves it (queueDraft.js).
      // An instance's queue holds its own modules only (queueModel scopes the live one; qPool
      // the seed); a chip the instance does not offer reads as All.
      queuePreview: qPool.slice(0, 3).map((d) => ({
        title: d.title, meta: d.meta, money: d.money, icon: d.icon,
        color: t(d.tone).color, bg: t(d.tone).bg, click: () => this.queueOpenItem(d)
      })),
      // Filtered by the drawer's "Show" chips (queueLive.filterQueue). The badge keeps the
      // unfiltered total — it is what is waiting, not what this view is showing.
      // What is on screen: Critical (the P1s, at most CRITICAL_MAX), or every open decision from
      // Home's "Decisions owed to you" — one list either way, in the model's order (priority, then age).
      queueTitle: s.queueAll ? "Decisions owed to you" : "Critical",
      queueItems: qShown.map(qCard),
      queueListLabel: s.queueAll
        ? "All · " + qShown.length
        : "P1 · " + qShown.length + (p1Of(filterQueue(qPool, qFilter)).length > qShown.length ? " of " + p1Of(filterQueue(qPool, qFilter)).length + ", oldest first" : ""),
      queueListShow: qlm.live && qShown.length ? "block" : "none",
      // From Critical to the rest, and back; only when there is a rest to see.
      queueSwitchShow: qlm.live && (s.queueAll || decisionsOf(qPool).length > criticalOf(qPool).length) ? "inline-flex" : "none",
      queueSwitchLabel: s.queueAll ? "Back to Critical" : (qlm.more ? "The " + decisionsOf(qPool).length + " most urgent decisions" : "All " + decisionsOf(qPool).length + " decisions owed"),
      queueSwitch: () => this.setState((p) => ({ queueAll: !p.queueAll })),
      // Snoozed urgent items, shown apart on request; counted nowhere.
      queueSnoozedItems: s.queueShowSnoozed ? filterQueue(qSnoozedPool, qFilter).map(qCard) : [],
      // Counted from the cards that chip would put on screen in this view (Critical, or every
      // decision); a module with nothing in it is not offered, unless it is the one picked (so
      // the way back to All is never lost).
      queueFilterOpts: queueFiltersFor(instReports).map((f) => {
        const n = qInMode(filterQueue(qPool, f)).length;
        return { f: f, n: n };
      }).filter((x) => x.f === "All" || x.n > 0 || x.f === qFilter).map(({ f, n }) => {
        const on = qFilter === f;
        return {
          label: f, n: String(n),
          fg: on ? "var(--color-accent)" : (n ? "var(--color-neutral-400)" : "var(--color-neutral-600)"),
          border: on ? "var(--color-accent)" : "var(--color-divider)",
          bg: on ? "var(--color-accent-900)" : "transparent",
          pick: () => this.queueSetFilter(f)
        };
      }),
      // Not read yet: say so, and offer Retry once a read has failed. Never "nothing is waiting"
      // about a queue nobody read, and never the HTTP error itself.
      queueStateShow: qlm.live ? "none" : "block",
      queueStateText: qlm.live ? ""
        : s.homeError ? "The decision queue could not be read, so what is waiting is unknown — not none."
        : "Reading the decision queue…",
      queueRetryShow: !qlm.live && s.homeError && !s.homeLoading ? "inline-flex" : "none",
      queueRetry: () => this.queueRefresh({ silent: true }),
      // Snoozed cards: how many, that it is this browser only, and a way to see them.
      queueSnoozedShow: qlm.live && qSnoozedPool.length ? "flex" : "none",
      queueSnoozedNote: qSnoozedPool.length + " snoozed until tomorrow · in this browser only",
      queueSnoozedToggleLabel: s.queueShowSnoozed ? "Hide snoozed" : "Show snoozed",
      queueToggleSnoozed: () => this.setState((p) => ({ queueShowSnoozed: !p.queueShowSnoozed })),
      // The schedule and channels are settings, not triage: behind a button in the header.
      queueSettingsShow: s.queueSettingsOpen ? "flex" : "none",
      queueSettingsPressed: !!s.queueSettingsOpen,
      queueSettingsToggle: () => this.setState((p) => ({ queueSettingsOpen: !p.queueSettingsOpen })),
      // Live with nothing waiting is a fact worth stating; an empty drawer says nothing.
      queueEmptyShow: qlm.live && !qShown.length ? "block" : "none",
      // Critical can be empty while lower-priority decisions wait: say so, and where they are.
      queueEmptyNote: !s.queueAll && qOwedHere
        ? "No P1 decision" + (qFilter !== "All" ? " in " + qFilter : "") + " is waiting — "
          + qOwedHere + (qOwedHere === 1 ? " lower-priority decision is" : " lower-priority decisions are") + " in Decisions owed."
        : qFilter !== "All"
        ? "Nothing in " + qFilter + " is waiting on you."
        : "Nothing is waiting on you" + (qSnoozedPool.length ? " apart from what you snoozed." : " — no pending approval, open anomaly or maintenance decision on your buildings."),

      // Hoist Crons. Live: what the engines raised (approvals queue) and detected (energy
      // anomalies), newest first, grouped by day. Seed until the backend answers, and the
      // header says which it is.
      cronsLive: hmLive && hm.crons.length > 0,
      cronsLabel: hmLive && hm.crons.length > 0 ? "Live" : (s.homeLoading ? "Loading" : "Seed"),
      cronsDot: hmLive && hm.crons.length > 0 ? "var(--st-ok)" : "var(--color-neutral-600)",
      cronsTip: hmLive && hm.crons.length > 0
        ? hm.crons.length + " entries from the engines" + (s.homeLoadedAt ? " · read " + fmtTime(s.homeLoadedAt) : "")
        : (s.homeError ? "Operations backend unreachable — " + s.homeError : "Seed feed until the operations backend answers"),
      crons: (() => {
        const gone = s.cronsGone || [];
        if (hmLive && hm.crons.length) {
          const out = [];
          let day = null;
          hm.crons.filter((c) => !gone.includes(c.id)).slice(0, 80).forEach((c) => {
            if (c.day !== day) { day = c.day; out.push({ sep: true, day: day }); }
            out.push({ id: c.id, text: c.text, agent: c.agent, t: c.t, dot: t(c.tone).color, action: c.action, live: c });
          });
          return out;
        }
        const order = ["Today", "Yesterday", "31 Aug"];
        const live = CRONS.filter((c) => !gone.includes(c.text));
        const out = [];
        order.forEach((day) => {
          const rows = live.filter((c) => (c.day || "Today") === day).sort((a, b) => b.t.localeCompare(a.t));
          if (!rows.length) return;
          out.push({ sep: true, day });
          rows.forEach((r) => out.push(r));
        });
        return out;
      })().map((c, i) => ({
        isSep: c.sep ? "flex" : "none", isRow: c.sep ? "none" : "grid", day: c.day || "",
        text: c.text || "", agent: c.agent || "", t: c.t || "", dot: c.dot || "transparent", action: c.action || "",
        op: !c.sep && s.cronPulse === i ? "0.5" : "1",
        actShow: c.action ? "block" : "none",
        noneShow: c.sep || c.action ? "none" : "inline",
        tip: c.sep ? c.day : c.text + (c.action ? " — " + c.action : " — no action needed") + " · " + c.agent + " " + c.t,
        // A live row opens the record behind it (read-only); a seed row plays its script.
        act: () => c.sep ? null
          : c.live ? this.setState({ detail: this.cronDetail(c.live), queueOpen: false })
          : (c.action ? this.orch(c.action, c.agent) : this.flash(c.text)),
        dismiss: () => this.setState((p) => ({ cronsGone: p.cronsGone.concat([c.id || c.text]) }))
      })),


      // Each card's subtitle is what its engine actually reports (spacesLive.js) — never a
      // constant, so an empty register reads as waiting, not as 118 obligations.
      spaces: spm.builtin.map((b) => ({
        name: b.name, key: b.key, icon: b.icon, badge: b.badge, tone: b.tone,
        sub: b.live ? b.kpis.slice(0, 2).map((k) => k.label.toLowerCase() + " " + k.value).join(" · ") : "waiting for the engine to answer",
        color: toneColor(b.tone), bg: b.tone && b.tone !== "none" ? t(b.tone).bg : "transparent",
        click: () => this.openSpace(b.key)
      })),

      pnl: D.pnl.map((r) => ({ ...r, color: t(r.tone).color })),

      answer: answer || { scope: "", title: "", takeaway: "", caveat: "", rowHead: [], chain: [] },
      answerMetrics: answer ? answer.metrics.map((m) => ({ ...m, color: t(m.tone).color })) : [],
      answerRows: answer ? answer.rows.map((r) => ({
        c0: r[0], c1: r[1], c2: r[2], c3: r[3],
        color: r[2].includes("Lapsed") || r[2].includes("Statutory") || r[2].startsWith("£3") ? TONE.risk.color : TONE.warn.color,
        click: () => { const d = D.decisions.find((x) => x.title.includes(r[0]) || x.meta.includes(r[0])); if (d) this.detailFromDecision(d); else this.flash("Opening the record for " + r[0] + "."); }
      })) : [],
      answerActions: answer ? mkActions(answer.actions) : [],
      refinements: answer ? [
        { label: "Narrow this to my three worst buildings", run: () => this.orch("Narrow to three worst buildings", "Query") },
        { label: "Show me what this cost last quarter", run: () => this.orch("Fetch previous quarter", "Query") },
        { label: "Pin this as a weekly run", run: () => this.orch("Pin as weekly run", "Query") }
      ] : [],

      mod: mod || { name: "", head: [] },
      // Every card opens what it counts (cardLinks, 23 Nov 2026).
      modMetrics: !mod ? [] : withCardLinks(modKey, modKey === "energy"
        ? this.enVals(s).enScopeCards
        : modKey === "assets" ? this.asVals(s).asCards
        : modKey === "ops" ? this.mxVals(s).mxCards
        : D.answers[mod.answer].metrics.map((m) => ({ ...m, color: t(m.tone).color })), this),
      modFilters: mod ? mod.filters.map((f) => ({
        label: f,
        border: f === s.filter ? "var(--color-accent)" : "var(--color-divider)",
        fg: f === s.filter ? "var(--color-accent)" : "var(--color-neutral-400)",
        bg: f === s.filter ? "var(--color-accent-900)" : "transparent",
        // Assets asks the condition engine to apply a band chip rather than sifting its own
        // copy, so the chip's count is the portfolio's and not the loaded page's. Other
        // modules keep the plain local filter — there is no engine behind their chips.
        click: () => {
          this.setState({ filter: f });
          if (modKey === "assets" && this.asCondSetFilter) this.asCondSetFilter(f);
        }
      })) : [],
      // askNew (askScoped in a new session), never ask() directly: a suggested question is the same question the bar
      // above it sends, so it must land in the same place. Calling ask() here sent it to the
      // seed answer page and took the whole screen over, on pages whose own ask bar docked.
      modAsks: mod ? mod.asks.map((a) => ({ label: a, run: () => this.askNew(a) })) : [],
      modBars: this.bars(modKey).map((b) => Object.assign({ groupShow: "none", rowShow: "flex", invShow: "none", group: "", groupMeta: "", investigate: null }, b)),
      modRows: this.rows(modKey, s.filter).map((r) => Object.assign({ groupShow: "none", rowShow: "table-row", invShow: "none", group: "", groupMeta: "", groupSum: "", investigate: null }, r)),
      modInvHead: modKey === "energy" ? "table-cell" : "none",

      detail: detail ? { ...detail, color: t(detail.tone).color } : { chain: [], color: "var(--color-accent)" },
      // DetailDrawer's scrim and its own × both fire this — neither had a handler behind it,
      // so the drawer opened by every cron row / anomaly / certificate could only be
      // dismissed with Escape (core.js's keydown handler). Same `detail: null` every other
      // dismissal in this file already uses (toggleQueue, goHome, the nav clicks above).
      closeDetail: () => this.setState({ detail: null, anReasonOpen: false, anReason: "", anActMsg: "" }),
      // A live anomaly's drawer (energy.js anomalyDetailLive): the reason Mark expected asks for,
      // and what the save said.
      anReasonShow: !!(detail && detail.anomaly && s.anReasonOpen),
      anReason: s.anReason || "",
      setAnReason: (e) => this.setState({ anReason: e.target.value }),
      anReasonSave: () => this.enAnomalyAct(detail && detail.anomaly, "mark_expected", s.anReason || ""),
      anReasonCancel: () => this.setState({ anReasonOpen: false, anReason: "", anActMsg: "" }),
      anActMsg: detail ? (s.anActMsg || "") : "",
      anActBusy: !!s.anActBusy,
      detailFields: detail ? (detail.fields || []).map((f) => ({
        l: f.l, v: f.v,
        fg: f.editable ? "var(--color-accent)" : "var(--color-neutral-200)",
        underline: f.editable ? "dashed" : "solid transparent",
        cursor: f.editable ? "pointer" : "default",
        icon: f.editable ? "ph-pencil-simple" : "ph-lock-simple",
        iconOp: f.editable ? "1" : "0.3",
        edit: () => f.editable ? this.orch("Edit " + f.l.toLowerCase(), detail.title) : this.flash(f.l + " is a fixed parameter you cannot change.")
      })) : [],
      detailActions: detail ? mkActions(detail.actions || []) : [],
      // The refinement box's click had no handler either. Every other "accept this
      // suggestion" moment in the app (Answer.jsx's refinements, a queue action) turns the
      // suggestion into a task the same way: opens the dock, logs it as a session, plays the
      // chain — nothing here writes anything on its own, same as clicking any other action.
      acceptRefinement: () => detail && this.orch(detail.refinement, detail.title)
    };

    // Inspection reports is a page of its own, and openInsp keeps whichever module was open: its rows
    // and its Ask bar came only when that was Maintenance (15 Dec 2026 pre-push check - opened from the
    // Ops Brain home card, the page was empty and its Ask did nothing).
    if (s.view === "insp" && modKey !== "ops") Object.assign(vals, this.mxVals(s), this.mxLiveVals(s));
    if (mod) {
      const en = modKey === "energy" ? this.enVals(s) : null;
      if (en) {
        // Same rule as the general chips above — the energy page swaps in its own scoped
        // questions, not a different destination for them.
        vals.modAsks = en.enAsks.map((a) => ({ label: a, run: () => this.askNew(a) }));
        vals.abChips = en.enAsks.map((a) => ({ label: a, run: () => this.askNew(a) }));
      }
      if (modKey === "assets") Object.assign(vals, this.asVals(s), this.iotVals(s));
      if (modKey === "ops") {
        Object.assign(vals, this.mxVals(s), this.mxLiveVals(s));
        // The filter row is the backend's, and it is exhaustive: every state and every
        // module, each with its count, 0 included. Picking one re-reads with state=/source=
        // rather than narrowing rows on the client while the counts above still describe
        // the whole queue.
        vals.modFilters = vals.mxFilterOpts;
      }
      vals.mod = {
        ...mod,
        // Maintenance without Compliance: its triggers are named without the certificate.
        blurb: modKey === "ops" && !ccOn ? String(mod.blurb || "").replace(", a certificate expiring", "") : mod.blurb,
        sideTitle: en ? en.enSideTitle : mod.sideTitle,
        sideFoot: en ? en.enSideFoot : mod.sideFoot,
        // "Re-read inspection reports" re-reads them: the panel computes live on every read,
        // so this is the read. It does NOT call POST /inspection-intelligence/read — that
        // endpoint only stamps the run into plenum_cafm.inspection_read_runs, and nothing on
        // this page writes to the database.
        scan: () => modKey === "assets"
          ? (this.asCondLoad(), this.asLiveRetryNow())
          : modKey === "ops" ? this.mxLiveRetryNow()
          // Energy joins them: the scan is a deterministic run of the detection rules, not
          // a question for a model to route. See energyLive.js enRunScan.
          : modKey === "energy" ? this.enRunScan()
          : this.orch(mod.scanLabel, mod.name),
        export: () => this.orch(mod.exportLabel, mod.name)
      };
    }
    // Hoist vendors (logic/vendorHoist.js): its page, the Vendors page's way in, and the
    // conversation in the dock. Before the instance layer, which narrows the ask bars.
    Object.assign(vals, this.vhVals(s));
    // The Compliance Graph report (logic/hoistGraph.js); its navigator entry is placed by the
    // Compliance Engine below.
    Object.assign(vals, this.hgVals(s));
    // The instance picker and the instance's user view (logic/instances.js) — last, so the
    // reports, spaces, home cards and ask bars it narrows are the finished ones.
    Object.assign(vals, this.instVals(s, vals));
    // Close the loop (logic/actions.js): every finding on the page carries its action.
    this.ctaVals(vals, s);
    return this.cvt(vals);
  }
};
