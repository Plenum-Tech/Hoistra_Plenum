// queueLive — the Decision queue drawer (the top bar's "N Pending"), shaped from the same
// live reads the pages already make. Nothing here fetches: the unified approvals queue and
// the energy anomalies arrive with the Home reads (homeLive.js), and the maintenance
// decisions with the Maintenance register (maintenanceLive.js) — all loaded once at mount.
//
//   approvals    GET /api/approvals?status=pending      compliance (A) and vendor (B) items
//   anomalies    GET /api/energy/anomalies              open ones only; an acknowledged
//                                                       anomaly is not waiting on anyone
//   decisions    GET /api/maintenance/decisions         blocked / awaiting / to raise
//
// Ranked by priority, then age (Home restructure, 14 Dec 2026): P1 first, then P2, P3, P4;
// within a priority the oldest leads, and an item with no date (a maintenance decision, a
// platform notice) follows the dated ones. The top bar's "Critical" is the P1 items, at
// most CRITICAL_MAX of them; user-defined prioritisation is meant to replace it later.
// A £ tag appears only where the record carries a figure — an approval with no priced
// payload shows its severity word instead, never an invented amount.
//
// Until any of the three reads answers, the drawer keeps the seed cards it always showed
// (the Home page's pattern), so a cold start reads as loading rather than as empty.
import { humanise, severityTone, fmtDateTime } from './homeLive.js';
import { opsApi } from '../api/opsIntelligence.js';
import { energyApi } from '../api/energy.js';
import { workOrderApi } from '../api/workOrder.js';
import { isStaleScope } from '../api/client.js';
import { addressLine } from './queueDraft.js';
import { platformNotices } from './platformNotices.js';
import { shapeDecision } from './maintenanceLive.js';
import { accountCanIngest } from './auth.js';
import { adminApi } from '../api/admin.js';
import { baseSubject } from './emailHistory.js';
import { instanceReports, instanceShowsModule } from './instances.js';

const num = (v) => (typeof v === "number" && isFinite(v) ? v : null);
const gbp = (v) => "£" + Math.round(v).toLocaleString("en-GB");
const AGENT = { A: "Compliance", B: "Vendors", C: "Energy", M: "Maintenance" };
const ICON = { Compliance: "ph-shield-check", Vendors: "ph-chart-line-up", Energy: "ph-lightning", Maintenance: "ph-wrench" };
const PRIORITY_RANK = { P1: 0, P2: 1, P3: 2, P4: 3 };

// P1 to P4 from the record's own priority or severity word — the platform's one definition
// (contract_performance/scoring.py _priority_key, maintenance/watch.py): P1 is p1, 1, highest,
// critical, urgent or emergency; P2 is p2, 2 or high; P4 is p4, 4, low, lowest or info; any
// other word, or none, is P3, the backend's default. "P1 — emergency" reads as P1.
const P_WORDS = { P1: ["p1", "1", "highest", "critical", "urgent", "emergency"], P2: ["p2", "2", "high"], P4: ["p4", "4", "low", "lowest", "info"] };
export function priorityOf(word) {
  const w = String(word || "").trim().toLowerCase().split(/[\s—–-]+/)[0];
  return Object.keys(P_WORDS).find((p) => P_WORDS[p].indexOf(w) > -1) || "P3";
}

// The consequence tag on an approvals card: the priced figure when the payload carries
// one, else the severity said plainly.
function approvalMoney(it) {
  const p = it.payload || {};
  const line = p.line || {};
  const delta = num(line.delta_gbp);
  if (delta !== null) return gbp(Math.abs(delta)) + " in dispute";
  const fin = num(p.financial_gbp);
  if (fin !== null) return gbp(fin) + "/yr";
  const sev = String(it.severity || "").trim();
  return sev ? humanise(sev) + " severity" : "Pending";
}

export function shapeLiveQueue(input, now) {
  const raw = input || {};
  const at = now || new Date();
  const items = [];

  // One card per underlying thing. The energy engine writes each anomaly twice — the
  // anomaly row, and an approvals-queue echo of it (enqueue_approval with
  // related_entity_type "energy_anomaly" and payload.anomaly_id) — so a queue that read
  // both showed the same meter twice with the engine's raw sentence on one of them. When
  // the anomalies read answered, the anomaly row is the record and the echo is dropped;
  // when it did not, the echo is all there is and it stays.
  const anomalyIds = {};
  if (raw.anomalies) (raw.anomalies.anomalies || []).forEach((a) => { if (a.id) anomalyIds[String(a.id)] = true; });

  // ── the unified approvals queue: compliance and vendor items ──
  if (raw.approvals) {
    (raw.approvals.items || []).forEach((it) => {
      const echoOf = String(((it.payload || {}).anomaly_id) || (it.related_entity_type === "energy_anomaly" && it.related_entity_id) || "");
      if (echoOf && anomalyIds[echoOf]) return;
      const module = AGENT[it.source_feature] || "Compliance";
      const ms = Date.parse(it.created_at);
      items.push({
        kind: "approval",
        module: module,
        priority: priorityOf(it.severity),
        icon: ICON[module],
        tone: severityTone(it.severity),
        title: it.summary || humanise(it.item_type),
        // An item whose email went out stays pending until it is decided; the card says the
        // email went, so the one already handled does not read as untouched. Only a status of
        // "sent" went out: the backend marks the item for a dry run too, and that reached nobody.
        meta: humanise(it.item_type) + " · raised " + fmtDateTime(it.created_at)
          + (!it.email_sent ? ""
            : it.email_sent_status === "sent" && it.email_sent_at
              ? " · email sent " + fmtDateTime(it.email_sent_at) + (it.email_sent_to ? " to " + it.email_sent_to : "")
              : it.email_sent_status === "dry_run" ? " · email recorded, not delivered (dry run)" : ""),
        money: approvalMoney(it),
        moneyValue: num((it.payload || {}).financial_gbp) || Math.abs(num(((it.payload || {}).line || {}).delta_gbp) || 0) || null,
        at: isNaN(ms) ? 0 : ms,
        key: "approval:" + it.id,
        item: it
      });
    });
  }

  // ── open energy anomalies: detected, priced, waiting for a person ──
  if (raw.anomalies) {
    // One card per meter and kind of anomaly (Bala, 21 Dec 2026: no repeated items). The
    // engine detects the same fault again in each period it persists, so one meter held up to
    // four open rows for one problem; the newest detection is the card, and says how often.
    const openOnes = (raw.anomalies.anomalies || []).filter((a) => String(a.status || "open").toLowerCase() === "open");
    const subject = (a) => String(a.meter_id || a.asset_id || a.building_id || a.id) + "|" + String(a.anomaly_type || "");
    const newest = {}, seen = {};
    openOnes.forEach((a) => {
      const k = subject(a);
      seen[k] = (seen[k] || 0) + 1;
      const was = newest[k];
      if (!was || (Date.parse(a.detected_at) || 0) > (Date.parse(was.detected_at) || 0)) newest[k] = a;
    });
    openOnes.forEach((a) => {
      if (newest[subject(a)] !== a) return;
      const times = seen[subject(a)];
      const pct = num(a.metric_pct), cost = num(a.financial_gbp);
      const ms = Date.parse(a.detected_at);
      items.push({
        kind: "anomaly",
        module: "Energy",
        // An anomaly carries a price, not a priority: P3, the default.
        priority: "P3",
        icon: ICON.Energy,
        tone: "warn",
        title: humanise(a.anomaly_type) + (a.meter_id ? " — meter " + a.meter_id : ""),
        meta: "Detected " + fmtDateTime(a.detected_at) +
          (pct !== null ? " · " + Math.round(pct) + "% above baseline" : "") +
          (times > 1 ? " · detected " + times + " times" : ""),
        money: cost !== null ? gbp(cost) + "/yr" : "Unpriced",
        moneyValue: cost,
        at: isNaN(ms) ? 0 : ms,
        key: "anomaly:" + a.id,
        item: a
      });
    });
  }

  // ── maintenance decisions owed: blocked, awaiting approval, to raise ──
  // Already shaped rows (maintenanceLive.shapeDecision); `d` is kept whole so the click
  // can open the exact detail the Maintenance page's own row opens.
  //
  // A "To raise" decision is not one of them (Bala, 21 Dec 2026: "nothing but only creating
  // work order … not required at all"). It is a pending approvals item handed back by the
  // maintenance read as an order that does not exist yet — no asset, no detail, a card that
  // read "—" — and the item is already in this queue under the module that raised it. An
  // energy anomaly's own card is where a work order is raised (today.js actionOf).
  (raw.decisions || []).forEach((d) => {
    if (d.state === "To raise") return;
    items.push({
      kind: "decision",
      module: "Maintenance",
      // The work order's own priority.
      priority: priorityOf(d.priority),
      icon: ICON.Maintenance,
      tone: d.state === "Blocked" || d.state === "Deviation" ? "risk" : "warn",
      title: (d.id && d.id !== "—" ? d.id + " — " : "") + d.asset,
      meta: d.b + " · " + d.detail,
      // The pill names the estimate when one is priced, else the state — "—" in a pill
      // would read as a figure somebody computed and found empty.
      money: d.estimated !== null ? d.est + " estimate" : d.state + (d.statutory ? " · statutory" : ""),
      moneyValue: d.estimated,
      at: 0,
      key: "decision:" + (d.id || d.asset + "·" + d.b + "·" + d.state),
      d: d
    });
  });

  // ── the platform's own: Hoist Score, crons, usage (platformNotices.js) — already shaped ──
  // They carry no priority word: a notice is P3, a figure or suggestion (`info`) P4.
  (raw.platform || []).forEach((n) => items.push(Object.assign({ priority: n.info ? "P4" : "P3" }, n)));

  // Priority, then age: oldest first, undated (at 0) after every dated item of that priority.
  items.sort((a, b) =>
    (PRIORITY_RANK[a.priority] - PRIORITY_RANK[b.priority])
    || ((a.at ? 0 : 1) - (b.at ? 0 : 1))
    || (a.at - b.at));

  const live = !!(raw.approvals || raw.anomalies || raw.decisionsAnswered);
  const byModule = {};
  items.forEach((i) => { byModule[i.module] = (byModule[i.module] || 0) + 1; });
  // The badge is what waits on someone: a suggestion or a figure (`info`) is listed, not counted.
  const pending = items.filter((i) => !i.info).length;
  return { live: live, count: live ? pending : null, items: items, byModule: byModule, at: at };
}

//: The drawer's "Show" filter. Fixed order and always all four, zero or not — a chip that
//: vanished when its module had nothing waiting would read as "this module is not wired",
//: when "Vendors 0" is the fact worth seeing.
export const QUEUE_FILTERS = ["All", "Energy", "Vendors", "Compliance", "Maintenance", "Platform"];

// The queue as an instance sees it: only its own modules' items, counted again (Hussain,
// 2 Nov 2026: a lapsed certificate is not Ops Brain's to decide). `reports` null keeps it all.
export function scopeQueue(model, reports) {
  if (!reports || !model) return model;
  const items = (model.items || []).filter((i) => instanceShowsModule(reports, i.module));
  const byModule = {};
  items.forEach((i) => { byModule[i.module] = (byModule[i.module] || 0) + 1; });
  return Object.assign({}, model, { items: items, byModule: byModule, count: model.live ? items.filter((i) => !i.info).length : null });
}

//: Home's "Decisions owed to you" and the badges count at most this many (Bala, 21 Dec 2026:
//: "I do not want to see more than 30 items at any point in time anywhere"). Home read 1,297
//: decisions owed, and a number that size reads as a platform nobody is on top of. The lists a
//: person opens to work through hold everything since 24 Dec 2026, QUEUE_PAGE at a time.
export const QUEUE_MAX = 30;
//: How many rows a full list opens with, and how many "Load more" adds (Bala, 24 Dec 2026:
//: "after 20, another 20").
export const QUEUE_PAGE = 20;
// The rows of a full list that are on screen, and what its button and its count say. Pure.
export function pageOf(list, shown) {
  const all = list || [];
  const n = Math.max(QUEUE_PAGE, shown || 0);
  const left = Math.max(0, all.length - n);
  return { rows: all.slice(0, n), more: left > 0, label: "Load " + Math.min(QUEUE_PAGE, left) + " more", next: n + QUEUE_PAGE,
    count: left ? n + " of " + all.length : String(all.length) };
}
//: A count for a badge: the number, or "30+" past the cap. "" stays "".
export function capCount(n) {
  if (n === null || n === undefined || n === "") return "";
  const v = typeof n === "number" ? n : parseInt(String(n).replace(/[^0-9]/g, ""), 10);
  if (!isFinite(v)) return String(n);
  return v > QUEUE_MAX ? QUEUE_MAX + "+" : String(v);
}

// The queue a person is shown: the QUEUE_MAX most pressing open items, and no more. Pure.
//
// Which ones: Critical first (the P1s, at most CRITICAL_MAX, as the pill counts them), then
// the modules in turn, each giving its next most pressing item, so the list is the top of
// every module and not thirty items from whichever raised the most. The model's own order
// (priority, then age) decides within a module and is the order of the result. A notice
// (`info`) takes a place only when the decisions leave one.
//
// A snoozed item is out of the running, so the next one comes up in its place; the snoozed
// ones ride along (the drawer lists them apart), themselves at most QUEUE_MAX. `more` says
// decisions wait behind the list, so a screen can say the list is the most urgent ones and
// never present thirty as the total.
export function shortlistQueue(model, snoozed, now) {
  if (!model || !model.live) return model;
  const t = typeof now === "number" ? now : Date.now();
  const sz = snoozed || {};
  const off = (i) => !!(sz[i.key] && sz[i.key] > t);
  const all = model.items || [];
  const open = all.filter((i) => !off(i));
  const decisions = decisionsOf(open);
  const keep = new Set(criticalOf(decisions));
  const lanes = {};
  decisions.forEach((d) => { if (!keep.has(d)) (lanes[d.module] = lanes[d.module] || []).push(d); });
  const names = Object.keys(lanes);
  for (let turn = 0; keep.size < QUEUE_MAX && names.some((m) => lanes[m].length > turn); turn++) {
    names.forEach((m) => { if (keep.size < QUEUE_MAX && lanes[m].length > turn) keep.add(lanes[m][turn]); });
  }
  open.filter((i) => i.info).forEach((n) => { if (keep.size < QUEUE_MAX) keep.add(n); });
  const parked = new Set(all.filter(off).slice(0, QUEUE_MAX));
  const items = all.filter((i) => keep.has(i) || parked.has(i));
  const byModule = {};
  items.forEach((i) => { byModule[i.module] = (byModule[i.module] || 0) + 1; });
  return Object.assign({}, model, {
    items: items, byModule: byModule,
    count: items.filter((i) => !i.info && !parked.has(i)).length,
    more: decisions.length > decisions.filter((d) => keep.has(d)).length,
    // The whole queue, for the lists that hold everything (View all, the action sheet).
    all: all
  });
}

// ── the archive (24 Dec 2026) ───────────────────────────────────────────
//: What a person put away for good. It is theirs, kept by the server for them in this company;
//: the item is not changed and stays pending for everyone else.

// A short stable digest of a string (cyrb53). Only ever compared with itself.
function digest(str) {
  let a = 0xdeadbeef, b = 0x41c6ce57;
  for (let i = 0; i < str.length; i++) {
    const ch = str.charCodeAt(i);
    a = Math.imul(a ^ ch, 2654435761); b = Math.imul(b ^ ch, 1597334677);
  }
  a = Math.imul(a ^ (a >>> 16), 2246822507) ^ Math.imul(b ^ (b >>> 13), 3266489909);
  b = Math.imul(b ^ (b >>> 16), 2246822507) ^ Math.imul(a ^ (a >>> 13), 3266489909);
  return (4294967296 * (2097151 & b) + (a >>> 0)).toString(36);
}

// What an archive is about: the thing, not the row. The engines raise the same thing again on a
// schedule, so an archive that named the row came undone overnight. An approval is the same
// thing by the server's own rule for a repeat (same module, kind and subject, then the same
// certificate or, where none is named, the same words); an anomaly is its meter and its kind,
// as one card already is; a decision is its work order.
export function archiveKey(d) {
  const it = (d && d.item) || {};
  if (d.kind === "anomaly") {
    return ["anomaly", it.meter_id || it.asset_id || it.building_id || it.id, it.anomaly_type || ""].join("|").slice(0, 400);
  }
  if (d.kind !== "approval") return String(d.key).slice(0, 400);
  const cert = (it.payload || {}).certificate_id;
  return ["approval", it.source_feature || "", it.item_type || "", it.related_entity_type || "", it.related_entity_id || "",
    cert ? "cert:" + cert : digest(String(it.summary || ""))].join("|").slice(0, 400);
}

// The queue without what this person archived, which rides along as `archived`. `rows` is
// key -> the priority it had then. An item that has since become more urgent is not archived any
// more (a certificate put away at P3 that has lapsed is a P1 nobody has seen), and says so. Pure.
export function splitArchived(model, rows) {
  if (!model || !model.live) return model;
  const kept = rows || {}, items = [], archived = [];
  (model.items || []).forEach((i) => {
    const was = i.info || i.kind === "platform" ? null : kept[archiveKey(i)];
    if (!was) items.push(i);
    else if (PRIORITY_RANK[i.priority] < PRIORITY_RANK[was]) {
      items.push(Object.assign({}, i, { meta: (i.meta ? i.meta + " · " : "") + "you archived this at " + was + "; it is now " + i.priority }));
    } else archived.push(i);
  });
  return Object.assign({}, model, { items: items, archived: archived });
}

// ── reading everything ──────────────────────────────────────────────────
//: The routes give at most this many rows at a time, newest first, and the queue ranks the
//: oldest first: without the later pages the most overdue items were the ones left out.
export const READ_PAGE = 500;
const READ_PAGES = 12;

// The rows after a first page, read until a page comes back short. `cut` says there may be more
// that were not read: a page failed, a server that does not page gave the same rows again, or
// the last page allowed was full. A read disowned by a company switch is thrown on. Pure but
// for `read({ limit, offset })`.
export async function pagesAfter(first, read) {
  const rows = [];
  if ((first || []).length < READ_PAGE) return { rows: rows, cut: false };
  const seen = new Set(first.map((r) => String(r.id)));
  for (let page = 1; page < READ_PAGES; page++) {
    let got;
    try { got = (await read({ limit: READ_PAGE, offset: page * READ_PAGE })) || []; }
    catch (e) { if (isStaleScope(e)) throw e; return { rows: rows, cut: true }; }
    const fresh = got.filter((r) => !seen.has(String(r.id)));
    fresh.forEach((r) => { seen.add(String(r.id)); rows.push(r); });
    if (got.length < READ_PAGE) return { rows: rows, cut: false };
    if (!fresh.length) return { rows: rows, cut: true };
  }
  return { rows: rows, cut: true };
}

// A first page and the rows read after it, each row once.
function joined(first, rest) {
  const seen = new Set();
  return (first || []).concat(rest || []).filter((r) => {
    const k = String(r.id);
    if (r.id !== undefined && r.id !== null && seen.has(k)) return false;
    seen.add(k);
    return true;
  });
}

// The drawer's "Show" chips an instance offers: none for a module it does not have.
export function queueFiltersFor(reports) {
  return QUEUE_FILTERS.filter((f) => f === "All" || instanceShowsModule(reports, f));
}

// The items the drawer shows under a filter. Pure.
export function filterQueue(items, filter) {
  if (!filter || filter === "All") return items || [];
  return (items || []).filter((i) => i.module === filter);
}

// When the next scheduled queue refresh fires, in ms from `now`. Pure, so the arithmetic
// is testable without timers. null = no schedule (On demand).
//   freq    On demand | 30 min | Hourly | Nightly 02:00 | Custom
//   custom  { cFreq, cDate, cTime } — read only when freq is Custom
// Daily / Weekly / Monthly are anchored on cDate + cTime and stepped forward to the first
// occurrence after `now`, so re-arming never pushes the run further away.
export function nextQueueDelay(freq, custom, now) {
  const at = now || new Date();
  const MIN = 60000;
  const hm = (v) => {
    const m = /^(\d{1,2}):(\d{2})$/.exec(String(v || "").trim());
    return m && Number(m[1]) < 24 && Number(m[2]) < 60 ? [Number(m[1]), Number(m[2])] : [2, 0];
  };
  const nextDaily = (hhmm) => {
    const [h, mi] = hm(hhmm);
    const next = new Date(at);
    next.setHours(h, mi, 0, 0);
    if (next <= at) next.setDate(next.getDate() + 1);
    return next - at;
  };
  if (freq === "30 min") return 30 * MIN;
  if (freq === "Hourly") return 60 * MIN;
  if (freq === "Nightly 02:00") return nextDaily("02:00");
  if (freq !== "Custom") return null;
  const c = custom || {};
  const fixed = { "Every 15 min": 15 * MIN, "Every 30 min": 30 * MIN, "Hourly": 60 * MIN, "Every 6 hours": 360 * MIN };
  if (fixed[c.cFreq]) return fixed[c.cFreq];
  if (c.cFreq !== "Weekly" && c.cFreq !== "Monthly") return nextDaily(c.cTime);
  const [h, mi] = hm(c.cTime);
  const d = /^(\d{4})-(\d{2})-(\d{2})$/.exec(String(c.cDate || ""));
  const next = d ? new Date(Number(d[1]), Number(d[2]) - 1, Number(d[3]), h, mi, 0, 0) : new Date(at);
  if (!d) next.setHours(h, mi, 0, 0);
  const day = next.getDate();
  for (let i = 0; next <= at && i < 1000; i++) {
    if (c.cFreq === "Weekly") next.setDate(next.getDate() + 7);
    else {
      // The anchor's day of month, clamped to shorter months (31 → 30 / 28).
      next.setDate(1);
      next.setMonth(next.getMonth() + 1);
      const last = new Date(next.getFullYear(), next.getMonth() + 1, 0).getDate();
      next.setDate(Math.min(day, last));
    }
  }
  return next - at;
}

//: What the queue remembers between visits — the schedule and channels are the reader's
//: own settings, like their saved reports, so they live in this browser. Wrapped: private
//: windows and blocked storage must not take the drawer down.
const QUEUE_PREFS_KEY = "hoistra.queue.v1";
export function loadQueuePrefs() {
  try {
    const d = JSON.parse(localStorage.getItem(QUEUE_PREFS_KEY) || "null") || {};
    const out = {};
    if (["On demand", "30 min", "Hourly", "Nightly 02:00", "Custom"].includes(d.freq)) out.freq = d.freq;
    if (typeof d.cFreq === "string") out.cFreq = d.cFreq;
    if (typeof d.cDate === "string") out.cDate = d.cDate;
    if (typeof d.cTime === "string") out.cTime = d.cTime;
    if (Array.isArray(d.channels)) out.channels = d.channels.filter((c) => ["In-platform", "Push"].includes(c));
    if (QUEUE_FILTERS.includes(d.queueFilter)) out.queueFilter = d.queueFilter;
    return out;
  } catch (e) { return {}; }
}
function saveQueuePrefs(s) {
  try {
    localStorage.setItem(QUEUE_PREFS_KEY, JSON.stringify({
      freq: s.freq, cFreq: s.cFreq, cDate: s.cDate, cTime: s.cTime, channels: s.channels,
      queueFilter: s.queueFilter
    }));
  } catch (e) { /* per-viewer convenience only */ }
}

// ── the pill, and snoozes (17 Nov 2026) ─────────────────────────────────
//: The queue holds urgent items only (Hussain, 17 Nov 2026: "only show the urgent ones … no count
//: mismatch"): lapsed, blocked or critical (risk tone), and never a figure or a suggestion (info).
export const isUrgent = (i) => !!i && i.tone === "risk" && !i.info;

//: Critical: the P1 decisions, oldest first, at most this many.
export const CRITICAL_MAX = 10;
//: The decisions in a pool (a notice marked `info` is listed, never owed) and the critical few.
export const decisionsOf = (items) => (items || []).filter((i) => i && !i.info);
export const p1Of = (items) => decisionsOf(items).filter((i) => i.priority === "P1");
export const criticalOf = (items) => p1Of(items).slice(0, CRITICAL_MAX);

//: What the pill says: how many P1 decisions are in Critical, from the open (not snoozed) ones.
//: Nothing read: "— Critical", never a number. Loud whenever a P1 is waiting.
//: `p1` is every open P1; `owed` every open decision. `snoozed` maps key -> until (ms).
export function queueBadge(model, snoozed, now) {
  const m = model || {};
  if (!m.live) return { total: null, p1: null, owed: null, urgent: null, snoozed: 0, text: "— Critical", hot: false };
  const t = typeof now === "number" ? now : Date.now();
  const sz = snoozed || {};
  const all = decisionsOf(m.items);
  const open = all.filter((i) => !(sz[i.key] && sz[i.key] > t));
  const crit = criticalOf(open);
  return {
    total: crit.length, p1: p1Of(open).length, owed: open.length, urgent: crit.length, snoozed: all.length - open.length,
    text: crit.length + " Critical",
    hot: crit.length > 0
  };
}

//: Snoozes are this browser's own (a person deferring their own view), kept per company so one
//: company's snooze never hides another's item. Stored as "<company>|<item key>" -> until (ms);
//: expired entries are dropped on read.
const QUEUE_SNOOZE_KEY = "hoistra.queue.snooze.v1";
export const SNOOZE_MS = 24 * 3600 * 1000;
export function loadQueueSnoozes(now) {
  const t = typeof now === "number" ? now : Date.now();
  try {
    const d = JSON.parse(localStorage.getItem(QUEUE_SNOOZE_KEY) || "null") || {};
    const out = {};
    Object.keys(d).forEach((k) => { if (typeof d[k] === "number" && d[k] > t) out[k] = d[k]; });
    return out;
  } catch (e) { return {}; }
}
function saveQueueSnoozes(all) {
  try { localStorage.setItem(QUEUE_SNOOZE_KEY, JSON.stringify(all || {})); } catch (e) { /* per-viewer convenience only */ }
}

// ── controller methods ──────────────────────────────────────────────────
export const queueLiveMethods = {
  // The company the snoozes belong to: the one being viewed, else the account's own.
  queueSnoozeOrg() {
    const s = this.state;
    return String(s.viewOrgId || (s.account && (s.account.organization_id || s.account.org_id)) || "me");
  },
  // This company's live snoozes, keyed by item key.
  queueSnoozesHere(now) {
    const t = typeof now === "number" ? now : Date.now();
    const pre = this.queueSnoozeOrg() + "|";
    const all = this.state.queueSnoozes || {};
    const out = {};
    Object.keys(all).forEach((k) => { if (k.indexOf(pre) === 0 && all[k] > t) out[k.slice(pre.length)] = all[k]; });
    return out;
  },
  queueSnooze(itemKey) {
    const k = this.queueSnoozeOrg() + "|" + itemKey;
    const next = Object.assign({}, loadQueueSnoozes(), this.state.queueSnoozes || {}, { [k]: Date.now() + SNOOZE_MS });
    this.setState({ queueSnoozes: next }, () => saveQueueSnoozes(next));
  },
  queueUnsnooze(itemKey) {
    const k = this.queueSnoozeOrg() + "|" + itemKey;
    const next = Object.assign({}, loadQueueSnoozes(), this.state.queueSnoozes || {});
    delete next[k];
    this.setState({ queueSnoozes: next }, () => saveQueueSnoozes(next));
  },

  // What this person archived in the company in view: key -> the priority it had. Null while no
  // server has said it keeps an archive, so nothing offers one.
  queueArchiveHere() {
    const a = this.state.queueArchive;
    return a && a.org === this.queueSnoozeOrg() ? a.rows : null;
  },
  // Quiet on failure: what was archived stays out of the way until a read says otherwise. A list
  // read before a press, or while one is being saved, does not hold it and is not taken.
  async queueArchiveLoad() {
    if (!this.state.signedIn) return;
    const org = this.queueSnoozeOrg(), saved = this._qArchSaves || 0;
    try {
      const r = await opsApi.queueArchive();
      if (org !== this.queueSnoozeOrg() || this._qArchSaving || saved !== (this._qArchSaves || 0)) return;
      const rows = {};
      ((r && r.items) || []).forEach((x) => { rows[x.key] = x.priority; });
      this.setState({ queueArchive: r && r.available ? { org: org, rows: rows } : null });
    } catch (e) { /* the last answer stands */ }
  },
  // A press on its way to the server; counted, so a list read around it is known to be older.
  async queueArchiveSave(send) {
    this._qArchSaving = (this._qArchSaving || 0) + 1;
    try { return await send(); }
    finally { this._qArchSaving -= 1; this._qArchSaves = (this._qArchSaves || 0) + 1; }
  },
  // One key put in or taken out, in the company it was pressed in.
  queueArchivePut(org, key, priority) {
    this.setState((p) => {
      if (!p.queueArchive || p.queueArchive.org !== org) return {};
      const rows = Object.assign({}, p.queueArchive.rows);
      if (priority) rows[key] = priority; else delete rows[key];
      return { queueArchive: { org: org, rows: rows } };
    });
  },
  // Off the list at once, and back on it if the server did not take it. A P1 is a life-safety or
  // statutory item, so it takes a second press.
  async queueArchiveItem(d) {
    const rows = this.queueArchiveHere();
    if (!rows) return;
    clearTimeout(this._qArmTimer);
    if (d.priority === "P1" && this.state.queueArmed !== d.key) {
      this.setState({ queueArmed: d.key });
      this._qArmTimer = setTimeout(() => this.setState((p) => (p.queueArmed === d.key ? { queueArmed: null } : {})), 6000);
      if (typeof this._qArmTimer.unref === "function") this._qArmTimer.unref();
      return;
    }
    const org = this.queueSnoozeOrg(), key = archiveKey(d), was = rows[key];
    this.setState({ queueArmed: null });
    this.queueArchivePut(org, key, d.priority);
    try {
      await this.queueArchiveSave(() => opsApi.queueArchiveAdd({ key: key, priority: d.priority }));
      this.flash("Archived. It stays pending for everyone else.");
    } catch (e) {
      if (isStaleScope(e)) return;
      this.queueArchivePut(org, key, was);
      this.flash("That could not be archived, so it is still in your list. Try again in a moment.");
    }
  },
  async queueRestoreItem(d) {
    const rows = this.queueArchiveHere();
    if (!rows) return;
    const org = this.queueSnoozeOrg(), key = archiveKey(d), was = rows[key];
    this.queueArchivePut(org, key, null);
    try {
      await this.queueArchiveSave(() => opsApi.queueArchiveRestore({ key: key }));
      this.flash("Back in your list.");
    } catch (e) {
      if (isStaleScope(e)) return;
      this.queueArchivePut(org, key, was);
      this.flash("That could not be brought back, so it is still archived. Try again in a moment.");
    }
  },

  // The rest of the queue, behind the first page each source gave: "home" is the approvals and
  // the anomalies, "mx" the work orders owed. In the background, so nothing on screen waits for
  // it; what was read last time stands until the new answer. Older than the first page by
  // definition, so none of it is announced as new.
  async queueReadRest(part) {
    const run = (this._qRest = this._qRest || {});
    const mine = (run[part] = (run[part] || 0) + 1);
    const s = this.state;
    let next;
    try {
      if (part === "mx") {
        const all = (s.mxRaw && s.mxRaw.decisionsAll) || {};
        const states = ["Blocked", "Deviation", "Awaiting approval"];
        const by = all.by_state || {};
        const have = (all.decisions || []).filter((d) => states.indexOf(d.state) > -1).length;
        if (states.reduce((n, k) => n + (by[k] || 0), 0) <= have) next = { decisions: null, cut: !!all.total_is_capped };
        else {
          const got = await Promise.allSettled(states.filter((k) => by[k]).map((k) => workOrderApi.maintenanceDecisions({ limit: READ_PAGE, state: k })));
          const stale = got.find((r) => r.status === "rejected" && isStaleScope(r.reason));
          if (stale) return;
          const ok = got.filter((r) => r.status === "fulfilled" && r.value).map((r) => r.value);
          const rows = ok.reduce((a, r) => a.concat(r.decisions || []), []);
          next = { decisions: ok.length === got.length ? rows : null,
            cut: ok.length < got.length || !!all.total_is_capped || ok.some((r) => (r.matched || 0) > (r.decisions || []).length) };
        }
      } else {
        const hr = s.homeRaw || {};
        const [ap, an] = await Promise.all([
          pagesAfter((hr.approvals && hr.approvals.items) || [], (q) => opsApi.approvals(q).then((r) => r && r.items)),
          pagesAfter((hr.anomalies && hr.anomalies.anomalies) || [], (q) => opsApi.anomalies(q).then((r) => r && r.anomalies))
        ]);
        next = { approvals: ap.rows, anomalies: an.rows, cut: ap.cut || an.cut };
      }
    } catch (e) { return; }
    if (run[part] !== mine) return;
    const nothing = !next.cut && !(next.decisions || []).length && !(next.approvals || []).length && !(next.anomalies || []).length;
    if (nothing && !(this.state.queueRest || {})[part]) return;
    this.setState((p) => ({ queueRest: Object.assign({}, p.queueRest || {}, { [part]: nothing ? null : next }) }));
    if (this._qSeen) (this.queueModel().all || []).forEach((i) => { this._qSeen[i.key] = true; });
  },

  // Shaped once per (homeRaw, mxRaw) pair — renderVals runs on every keystroke and the
  // approvals feed alone can be hundreds of rows.
  queueModel() {
    const s = this.state;
    const hr = s.homeRaw, mr = s.mxRaw;
    // Everything the platform notices read, so the memo turns over when any of it does.
    // The minute too, so "35 min ago" in a notice moves on rather than freezing in the memo.
    // The instance and role too: the queue holds only the instance's own modules (scopeQueue).
    // The snoozes too: the shortlist fills a snoozed item's place with the next one.
    const deps = [hr, mr, s.ccLive, s.cronJobs, s.cronLoadedAt, s.cronCanManage, s.usageRaw, s.account, s.viewOrgId, s.instance, s.role, s.queueSnoozes, s.queueArchive, s.queueRest, Math.floor(Date.now() / 60000)];
    const m = this._queueMemo;
    if (m && m.deps.length === deps.length && m.deps.every((d, i) => d === deps[i])) return m.model;
    const mx = this.mxModel();
    const hm = typeof this.homeModel === "function" ? this.homeModel() : null;
    const role = String((s.account && s.account.role) || "").toLowerCase();
    // Each source's first page with the rows read behind it (queueReadRest).
    const more = s.queueRest || {}, moreHome = more.home || {}, moreMx = more.mx || {};
    const model = shortlistQueue(splitArchived(scopeQueue(shapeLiveQueue({
      approvals: hr && hr.approvals ? Object.assign({}, hr.approvals, { items: joined(hr.approvals.items, moreHome.approvals) }) : null,
      anomalies: hr && hr.anomalies ? Object.assign({}, hr.anomalies, { anomalies: joined(hr.anomalies.anomalies, moreHome.anomalies) }) : null,
      // Every decision owed (mxRaw.decisionsAll), not the page's period: Critical is what
      // waits now. The page's own rows stand in only where that read did not answer.
      decisions: !mx.live ? []
        : moreMx.decisions ? moreMx.decisions.map(shapeDecision)
        : mr && mr.decisionsAll && Array.isArray(mr.decisionsAll.decisions) ? mr.decisionsAll.decisions.map(shapeDecision)
        : mx.decisions,
      decisionsAnswered: mx.live,
      platform: platformNotices({
        score: hm && hm.live ? hm.score : null,
        cronJobs: s.cronLoadedAt ? (s.cronJobs || []) : null,
        me: s.account && s.account.email,
        canManageCrons: !!s.cronCanManage,
        canIngest: accountCanIngest(s),
        isAdmin: role === "admin" || role === "superadmin",
        usage: (s.usageRaw && s.usageRaw.totals) || null,
        compliance: instanceShowsModule(instanceReports(s), "Compliance")
      })
    }), instanceReports(s)), this.queueArchiveHere()), this.queueSnoozesHere());
    // Some of a source could not be read, so the whole list may not be the whole queue.
    model.cut = !!(moreHome.cut || moreMx.cut);
    this._queueMemo = { deps: deps, model: model };
    return model;
  },

  // This month's credits for the Platform notice (admins: the route is admin-only). Quiet on
  // failure: the notice simply is not there.
  async usageLoad() {
    const role = String((this.state.account && this.state.account.role) || "").toLowerCase();
    if (!this.state.signedIn || (role !== "admin" && role !== "superadmin")) return;
    try { this.setState({ usageRaw: await adminApi.usage() }); } catch (e) { if (!isStaleScope(e)) this.setState({ usageRaw: null }); }
  },

  // What a card's draft is written from (queueDraft.js): the pending approvals, for the
  // engines' own drafts; the live compliance register — never the seed, whose names would
  // address a real email to a sample company; the Vendors page's directory; and the company
  // that signs it, as the Assets drafts are signed.
  queueDraftCtx() {
    const s = this.state;
    const vendors = {};
    (this.vpModel().vendors || []).forEach((v) => { if (v && v.id) vendors[v.id] = v.name; });
    return {
      approvals: joined(((s.homeRaw && s.homeRaw.approvals) || {}).items, ((s.queueRest && s.queueRest.home) || {}).approvals),
      certs: (s.ccLive && s.ccLive.certs) || [],
      vendors: vendors,
      sender: s.viewOrgName || (s.account && (s.account.organization_name || s.account.org_name)) || null
    };
  },

  // A card, acted on: its page opens, then the dock beside it with the draft (Hussain, 7 Oct
  // 2026). When the draft has no address the vendor's record is read for one, and only after
  // that does the log say whether this request already went out — the read can rewrite the
  // greeting, and the reminder check stands down once the body has changed under it.
  async queueRunPlan(plan) {
    const nav = plan.page === "cc" ? { view: "cc" }
      : plan.page === "vp" ? { view: "vp" }
      : { view: "module", module: plan.page, filter: "All" };
    if (typeof window !== "undefined" && window.scrollTo) window.scrollTo(0, 0);
    // An insight-card list left open on the Vendors page would cover the vendor the plan opens.
    const go = () => this.setState(Object.assign({ navOpen: true, detail: null, queueOpen: false, paletteOpen: false,
      vpQueue: null, vpQueueOpenId: null }, nav, plan.focus || {}));
    // A chat answer still streaming carries on in the dock: the task joins the conversation
    // rather than resetting it, which a task opened from the new page would do.
    if (this.state.ccBusy) { this.orch(plan.task, plan.ctx, plan.steps); go(); }
    else { go(); this.orch(plan.task, plan.ctx, plan.steps); }
    // The last draft's "already sent" note and reminder belong to that draft, not this one.
    this.setState(Object.assign({ flow: "email", flowDone: "", fSpec: null, emPrev: null, emOrig: null, emReminder: false },
      plan.draft));
    const task = this.state.orchTask ? this.state.orchTask.id : null;
    if (plan.lookup) await this.queueFillAddress(plan, task);
    if ((this.state.orchTask ? this.state.orchTask.id : null) !== task || this.state.flow !== "email") return;
    return this.emCheckHistory();
  },

  // The address a record holds for whoever the draft is to: the vendor's contact by id, or the
  // vendor on the anomaly's asset. It fills an empty To line only — never one the reader typed —
  // and the Worker line says where it came from or why there is none. A read that answers after
  // the reader moved to another task, or closed the draft, changes nothing.
  async queueFillAddress(plan, task) {
    const lk = plan.lookup;
    let found;
    try {
      if (lk.assetId) {
        const r = await energyApi.assetVendor(lk.assetId);
        const v = r && r.vendor;
        const ct = (r && r.contacts) || {};
        // A vendor record the read could not open is not an asset without a vendor.
        const unread = ((r && r.unreadable) || []).some((x) => /vendor record/.test(String(x)));
        found = v ? { vendor: v.name || null, email: ct.email || null, candidates: ct.candidates || [] }
          : unread ? { failed: true, vendor: null } : { noVendor: true };
      } else {
        const r = await opsApi.vendorContact(lk.vendorId);
        found = { vendor: (r && r.vendor && r.vendor.name) || lk.vendor || null,
          email: (r && r.email) || null, candidates: (r && r.candidates) || [] };
      }
    } catch (e) {
      // Only the route's own 404 (it carries a reason) means "not on a record you can see"; a bare
      // 404 is a server that does not have the route yet - the read failed, the vendor did not.
      found = e && e.status === 404 && e.reason ? { notFound: true, vendor: lk.vendor || null } : { failed: true, vendor: lk.vendor || null };
    }
    const st = this.state;
    // Still this draft? Another task, a closed card, or another draft opened in the same task (the
    // compliance chat's renewal offer opens one without a task) all leave the answer unused. A
    // reminder of this draft is still this draft.
    if (!st.orchTask || st.orchTask.id !== task || st.flow !== "email"
      || baseSubject(st.emSubject) !== baseSubject(plan.draft.emSubject)) return;
    const patch = {};
    if (found.email && !String(st.emTo || "").trim()) patch.emTo = found.email;
    // The asset read is what names an anomaly's vendor; the greeting takes the name unless the
    // reader has already changed the draft.
    if (found.vendor && st.emBody === plan.draft.emBody && st.emBody.indexOf("Hello,\n") === 0) {
      patch.emBody = "Hello " + found.vendor + " team,\n" + st.emBody.slice("Hello,\n".length);
      patch.fVendor = found.vendor;
    }
    // One record, shown in two places: the dock's task and its entry in the sessions list are
    // the same object, and Recent tasks tells the current task apart by that identity.
    const next = Object.assign({}, st.orchTask, {
      steps: st.orchTask.steps.map((x, i) => (i === 2 ? { a: x.a, t: plan.workerLead + " " + addressLine(found) } : x))
    });
    patch.orchTask = next;
    patch.sessions = (st.sessions || []).map((q) => (q && q.id === task ? next : q));
    this.setState(patch);
  },

  // Restore the saved schedule and channels, then arm the timer. Called from loadLiveData,
  // so a sign-in re-arms it the same way a reload does; idempotent.
  queueBoot() {
    const saved = loadQueuePrefs();
    if (Object.keys(saved).length) this.setState(saved);
    this.setState({ queueSnoozes: loadQueueSnoozes() });
    this.queueArchiveLoad();
    this.queueSchedule();
  },

  // Arm (or disarm) the refresh timer for the chosen cadence. One timeout, re-armed after
  // each fire, so a change of cadence never leaves a second timer running.
  queueSchedule() {
    clearTimeout(this._qTimer);
    this._qTimer = null;
    if (!this.state.signedIn) return;
    const delay = nextQueueDelay(this.state.freq, this.state, new Date());
    if (delay === null) return;
    // setTimeout overflows past 2^31-1 ms (~24.8 days) and fires at once — a monthly run
    // would then refresh in a tight loop. Anything beyond a day waits a day and re-plans.
    const DAY = 24 * 3600000;
    if (delay > DAY) {
      this._qTimer = setTimeout(() => this.queueSchedule(), DAY);
    } else {
      this._qTimer = setTimeout(async () => {
        await this.queueRefresh();
        this.queueSchedule();
      }, Math.max(delay, 60000));
    }
    // In Node (the test runner) a pending timer holds the process open after the suite
    // finishes; in a browser unref does not exist and the timer behaves as before.
    if (this._qTimer && typeof this._qTimer.unref === "function") this._qTimer.unref();
  },

  // Re-read the queue's sources and say what arrived. The reads are the pages' own
  // (homeLoad, mxLiveLoad — both GETs); nothing is fetched twice on the way in.
  // "New" means not yet reported to this reader — not "absent from the model a moment ago".
  // The Home and Maintenance loaders re-read on their own 15-minute cycle, so by the time a
  // scheduled tick fires the item is often already in the model; diffing against the model
  // would then never find anything and the notice would never be sent.
  queueSeenInit() {
    if (this._qSeen) return;
    const m = this.queueModel();
    if (!m.live) return;
    this._qSeen = {};
    (m.all || m.items).forEach((i) => { this._qSeen[i.key] = true; });
  },

  // Re-reads only what the drawer draws from: the approvals queue and the open anomalies,
  // patched into homeRaw. Re-running homeLoad here re-ran the compliance summary, the hoist
  // score and the value summary (a dozen aggregates) every tick of every open tab, for data
  // the drawer never shows. Maintenance decisions keep their page's own 15-minute cycle.
  async queueRefresh(opts) {
    this.queueSeenInit();
    this.queueArchiveLoad();
    const [ap, an] = await Promise.allSettled([opsApi.approvals(), opsApi.anomalies()]);
    // A read that outlived the company it was issued under: the other half may have landed
    // for the old company, and patching it into the new company's (reset) homeRaw would
    // show company A's queue under company B. Drop the whole tick, as homeLoad does.
    if ([ap, an].some((r) => r.status === "rejected" && isStaleScope(r.reason))) return this.queueModel();
    const patch = {};
    if (ap.status === "fulfilled" && ap.value) patch.approvals = ap.value;
    if (an.status === "fulfilled" && an.value) patch.anomalies = an.value;
    if (Object.keys(patch).length) {
      this.setState((p) => ({ homeRaw: Object.assign({}, p.homeRaw || {}, patch) }));
      this.queueReadRest("home");
    }
    const model = this.queueModel();
    if (!model.live) return model;
    if (!this._qSeen) { this.queueSeenInit(); return model; }
    // Only what waits on someone is announced: a figure or a suggestion (`info`) is listed, quietly.
    // Only what the queue shows is announced: urgent items (17 Nov 2026).
    const every = model.all || model.items;
    const fresh = every.filter((i) => !this._qSeen[i.key] && isUrgent(i));
    every.forEach((i) => { this._qSeen[i.key] = true; });
    if (!fresh.length || (opts && opts.silent)) return model;
    const line = fresh.length + (fresh.length === 1 ? " new urgent decision — " : " new urgent decisions — newest: ") + fresh[0].title;
    if (this.state.channels.includes("In-platform")) this.flash("Decision queue: " + line);
    // Browser push — only ever after the person granted it (queueToggleChannel).
    if (this.state.channels.includes("Push")) {
      try {
        if (typeof Notification !== "undefined" && Notification.permission === "granted") {
          new Notification("Hoistra — decision queue", { body: line });
        }
      } catch (e) { /* a blocked notification must not break the refresh */ }
    }
    return model;
  },

  queueSetFilter(f) {
    if (!QUEUE_FILTERS.includes(f)) return;
    this.setState({ queueFilter: f, queueShown: QUEUE_PAGE, queueArchShown: QUEUE_PAGE }, () => saveQueuePrefs(this.state));
  },

  queueSetFreq(o) {
    this.setState({ freq: o }, () => { saveQueuePrefs(this.state); this.queueSchedule(); });
  },

  queueSaveCustom() {
    // Saving IS the act: the timer is armed to the stated schedule. This used to hand the
    // words to the chat orchestrator, which scheduled nothing.
    this.setState({ freq: "Custom" }, () => {
      saveQueuePrefs(this.state);
      this.queueSchedule();
      const mins = nextQueueDelay("Custom", this.state, new Date());
      this.flash("Schedule saved — " + this.state.cFreq + " at " + this.state.cTime +
        (mins !== null ? " · next check " + (mins < 3600000 ? "in " + Math.round(mins / 60000) + " min" : "in " + Math.round(mins / 3600000) + "h") : ""));
    });
  },

  // The channels are honest about what exists. In-platform is the toast this app shows;
  // Push is the browser's own notification, granted by the person; Email and SMS have no
  // sending channel wired to this queue on any backend — offering them as selected would
  // promise a message nobody would ever send.
  queueToggleChannel(o) {
    const s = this.state;
    const on = s.channels.includes(o);
    if (on) {
      const next = s.channels.filter((c) => c !== o);
      return this.setState({ channels: next }, () => saveQueuePrefs(this.state));
    }
    if (o === "Email" || o === "SMS") {
      return this.flash("No " + (o === "Email" ? "email" : "SMS") + " notification channel is connected to the decision queue yet — nothing would be sent, so it stays off.");
    }
    if (o === "Push") {
      if (typeof Notification === "undefined") return this.flash("This browser does not support notifications.");
      const grant = (perm) => {
        if (perm !== "granted") return this.flash("Notifications are blocked in the browser, so Push stays off.");
        this.setState((p) => ({ channels: p.channels.concat(["Push"]) }), () => saveQueuePrefs(this.state));
      };
      try {
        if (Notification.permission === "granted") return grant("granted");
        return Notification.requestPermission().then(grant);
      } catch (e) { return this.flash("Notifications are blocked in the browser, so Push stays off."); }
    }
    this.setState((p) => ({ channels: p.channels.concat([o]) }), () => saveQueuePrefs(this.state));
  }
};
