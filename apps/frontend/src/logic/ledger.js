// ledger — the Value Ledger track (Hoistra v2, 14 Dec 2026).
//
// Every pound of platform value as one line with an owner, evidence and a stage:
//
//   detected   the platform found it          actioned   somebody decided
//   realised   the money or risk is gone      verified   a finance system confirmed it
//
// Only verified value counts as delivered. The lines are real records, read by
// GET /api/value/ledger (engines/value_lines.py) with the Home reads: priced energy anomalies,
// invoice lines flagged against the rate schedule, cost-variance alerts and repair-instead-of-
// replace recommendations, each staged from its own status. The NYC LL97 penalty the Exposure
// card shows is added here as a risk line (it is held in dollars; put into pounds at the
// reporting rate). No finance system writes a confirmation back yet, so nothing is verified:
// the page says so and a realised line stays realised.
//
// What the prototype drew from sample data and no record holds is not drawn: there is no
// hours line (nothing records hours saved), no budget marker (no budget ledger exists) and no
// month-end exposure history (only the current position is kept). Each says why in its place.
//
// shapeLedger() is pure; the methods are mixed into HoistraLogic.prototype.
import { money } from './homeLive.js';
import { CUR_OF, FX, FX_AS_OF } from './constants.js';
import { reportPdf } from './reportPdf.js';
import { opsApi } from '../api/opsIntelligence.js';

export const BLUE = "oklch(0.64 0.14 252)";
export const STAGES = [
  ["detected", "Detected", "Platform found it", "var(--color-neutral-400)"],
  ["actioned", "Actioned", "You decided", "var(--color-accent)"],
  ["realised", "Realised", "Money or risk removed", BLUE],
  ["verified", "Verified", "Finance has confirmed", "var(--st-ok)"]
];
export const CATS = { vendor: "Vendor overcharge · SLA", energy: "Energy saved", risk: "Penalties · insurance", capex: "Capex timing", hours: "Hours saved" };
const EV_ICON = { invoice: "ph-receipt", certificate: "ph-certificate", meter: "ph-gauge", workorder: "ph-wrench", timesheet: "ph-clock" };
const CONF = ["", "Low", "Medium", "High"];
const MONTHS = ["J", "F", "M", "A", "M", "J", "J", "A", "S", "O", "N", "D"];
const num = (v) => (typeof v === "number" && isFinite(v) ? v : 0);
const sum = (arr) => arr.reduce((a, x) => a + num(x.amount), 0);

// The ledger read and the LL97 read as one list of lines, with the totals per stage.
// `finance` false folds verified into realised: without a finance system nothing is verified.
export function shapeLedger(raw, ll97, now) {
  const r = raw || null;
  if (!r || !Array.isArray(r.lines)) return { answered: false, lines: [], tot: {}, all: 0 };
  const finance = !!r.finance_connected;
  const lines = r.lines.map((x) => Object.assign({}, x, { st: x.stage === "verified" && !finance ? "realised" : x.stage }));
  ((ll97 && ll97.ratings) || []).forEach((x) => {
    const usd = num((x.detail || {}).penalty_usd);
    if (x.scheme !== "ll97" || !(usd > 0) || num(x.months_of_data) < 3) return;
    lines.push({
      id: "LL97-" + x.id, cat: "risk", st: "detected", stage: "detected",
      what: "NYC LL97 emissions over the cap", where: (x.detail || {}).building_name || "Building not recorded",
      owner: null, evidence: { type: "meter", ref: "LL97 " + ((x.detail || {}).compliance_period || "") },
      amount: usd / FX.USD.r * (FX[r.currency] || FX.GBP).r, confidence: x.basis === "actual" ? 3 : 2,
      basis: "penalty at $268 a tonne over the cap" + (r.currency === "USD" ? "" : ", converted at the " + FX_AS_OF + " rate"),
      at: x.computed_at || null
    });
  });
  lines.sort((a, b) => num(b.amount) - num(a.amount));
  const tot = {};
  STAGES.forEach((g) => { tot[g[0]] = sum(lines.filter((x) => x.st === g[0])); });
  // Delivered never includes a capex estimate, whatever its stage.
  const delivered = sum(lines.filter((x) => x.st === "verified" && x.cat !== "capex"));
  const at = now || new Date();
  const yr = at.getFullYear();
  const byMonth = MONTHS.slice(0, at.getMonth() + 1).map((m, i) => ({
    m: m, v: sum(lines.filter((x) => (x.st === "realised" || x.st === "verified") && x.cat !== "capex" && x.at
      && new Date(x.at).getFullYear() === yr && new Date(x.at).getMonth() === i))
  }));
  return {
    answered: true, finance: finance, lines: lines, tot: tot, all: sum(lines), delivered: delivered,
    merged: num(r.merged_overlaps), unread: r.unread || [], capped: !!r.capped,
    byMonth: byMonth, spend: Array.isArray(r.spend_by_building) ? r.spend_by_building : [], spendUnread: !!r.spend_unread
  };
}

// What a line's next step is, by its stage.
export function nextStep(x, finance) {
  if (x.st === "detected") {
    const cta = x.cat === "vendor" ? (/^VAR-/.test(x.id) ? "Escalate" : "Dispute invoice") : "Create work order";
    return { label: cta, icon: "ph-arrow-right" };
  }
  if (x.st === "actioned") return { label: "Chase", icon: "ph-bell" };
  if (x.st === "realised") return { label: "Send to finance", icon: "ph-paper-plane-tilt", needsFinance: !finance };
  return null;
}

export const ledgerMethods = {
  ledgerModel() {
    const raw = this.state.homeRaw;
    const m = this._lgMemo;
    if (m && m.raw === raw) return m.model;
    const model = shapeLedger(raw && raw.ledger, raw && raw.ll97);
    this._lgMemo = { raw: raw, model: model };
    return model;
  },

  // Acknowledge / Monitor / Mark expected on an energy line: saved on the very anomaly the line
  // stands for (its id is EN-<anomaly id>), so the line itself moves to Actioned. Mark resolved,
  // offered once a line is Actioned, says the money or the risk is gone and moves it to Realised:
  // nothing can check that yet, so it is never sent without a note of what was done, and the
  // service keeps it with who said so. The line is moved here once the service has said so; the
  // reload that follows confirms it.
  async ledgerAct(lineId, action, reason) {
    if (this.state.lgActBusy) return false;
    const why = (reason || "").trim();
    if (action === "mark_expected" && !why) {
      this.setState({ lgActMsg: { id: lineId, text: "Say why this is expected — the reason is kept with the anomaly.", bad: true } });
      return false;
    }
    if (action === "risk_removed" && !why) {
      this.setState({ lgActMsg: { id: lineId, text: "Say what removed the risk — the note is kept with the line, beside your name.", bad: true } });
      return false;
    }
    if (action === "resolve" && !why) {
      this.setState({ lgActMsg: { id: lineId, text: "Say what was done to resolve it — the note is kept with the anomaly, beside your name.", bad: true } });
      return false;
    }
    this.setState({ lgActBusy: lineId, lgActMsg: null });
    try {
      const inv = /^INV-/.test(String(lineId));
      let to = "actioned", text = "", by = null;
      if (/^RSK-/.test(String(lineId))) {
        // A risk a person recorded: its removal is saved on the risk line itself.
        const r = await opsApi.decideRiskLine(String(lineId).replace(/^RSK-/, ""), "realised", why);
        if (!r || r.ok === false) throw new Error((r && r.error) || "the service refused it");
        if (typeof this.homeLoad === "function") this.homeLoad();
        by = r.decided_by || null;
        to = "realised";
        text = "Recorded. The risk is removed and this line is now Realised.";
      } else if (inv) {
        // An invoice line: the decision is saved on the invoice's verification. Dispute is
        // actioned, reject is realised (the overcharge is not paid), approve as charged means
        // there was no saving, so the line leaves the ledger.
        const x = ((this.state.homeRaw || {}).ledger || {}).lines.find((l) => l && l.id === lineId) || {};
        if (!x.verification_id || x.line_key == null) throw new Error("this line does not say which invoice it is on");
        const r = await opsApi.decideInvoiceLine(x.verification_id, x.line_key, action, why || null);
        if (!r || r.ok === false) throw new Error((r && r.error) || "the invoice service refused it");
        if (typeof this.homeLoad === "function") this.homeLoad();
        to = { challenge: "actioned", reject: "realised", approve: null }[action];
        text = { challenge: "Disputed. This line is now Actioned.", reject: "Rejected. This line is now Realised — the overcharge is not paid.",
          approve: "Approved as charged. It was not a saving, so it leaves the ledger." }[action];
      } else {
        const r = await this.enAnomalySave(String(lineId).replace(/^EN-/, ""), action, why);
        by = (r && r.acted_by) || null;
        if (action === "resolve") {
          to = "realised";
          text = "Resolved. This line is now Realised — it counts as delivered once finance confirms it.";
        } else {
          text = ({ acknowledge: "Acknowledged", monitor: "Put on monitoring", mark_expected: "Marked expected" }[action] || "Saved") + ". This line is now Actioned.";
        }
      }
      this.setState((p) => {
        const raw = p.homeRaw || {};
        const led = raw.ledger && Array.isArray(raw.ledger.lines)
          ? Object.assign({}, raw.ledger, { lines: raw.ledger.lines
            .filter((l) => !(l && l.id === lineId && to === null))
            .map((l) => l && l.id === lineId ? Object.assign({}, l, { stage: to }, by ? { owner: by } : {}) : l) })
          : raw.ledger;
        return { lgActBusy: null, lgReasonFor: null, lgReasonMode: null, lgReason: "", homeRaw: Object.assign({}, raw, { ledger: led }),
          // A line that left the ledger has no row to carry its message: the toast says it.
          lgActMsg: to === null ? null : { id: lineId, text: text, bad: false } };
      });
      if (to === null) this.flash(text);
      return true;
    } catch (e) {
      this.setState({ lgActBusy: null, lgActMsg: { id: lineId, text: "Not saved — " + ((e && e.message) || String(e)), bad: true } });
      return false;
    }
  },

  // Record a risk somebody has put a figure on (Penalties · insurance). Nothing computes a penalty
  // avoided, so a person says what it is, where, how much, and where the figure comes from; the
  // service refuses an amount with no basis. `removed` records it as already gone, with the note.
  ledgerRiskOpen() {
    this.setState({ lgRisk: { title: "", building: "", ref: "", amount: "", basis: "", removed: false, note: "" }, lgRiskMsg: null, lgTab: "ledger" });
  },
  ledgerRiskCancel() { this.setState({ lgRisk: null, lgRiskMsg: null }); },
  ledgerRiskSet(key, value) {
    if (!this.state.lgRisk) return;
    this.setState({ lgRisk: Object.assign({}, this.state.lgRisk, { [key]: value }), lgRiskMsg: null });
  },
  // A risk is stored in its building's own currency, like everything else about that building.
  ledgerRiskCurrency() {
    const cc = this.state.lgRisk && this.state.lgRisk.building && typeof this.scopeCountryOf === "function"
      ? this.scopeCountryOf(this.state.lgRisk.building) : null;
    return CUR_OF[cc] || this.heldCurrency();
  },
  async ledgerRiskSave() {
    const f = this.state.lgRisk;
    if (!f || this.state.lgRiskBusy) return false;
    const amount = Number(String(f.amount || "").replace(/[£$A,\s]/g, ""));
    const missing = !String(f.title || "").trim() ? "Say what the risk is."
      : !f.building ? "Choose the building."
      : !(amount > 0) ? "Give the amount at risk as a number above zero."
      : !String(f.basis || "").trim() ? "Say where the figure comes from. An amount with no basis is not recorded."
      : f.removed && !String(f.note || "").trim() ? "Say what removed the risk."
      : "";
    if (missing) { this.setState({ lgRiskMsg: { text: missing, bad: true } }); return false; }
    this.setState({ lgRiskBusy: true, lgRiskMsg: null });
    try {
      const r = await opsApi.recordRiskLine({
        building_id: f.building, title: String(f.title).trim(), amount_gbp: amount, basis: String(f.basis).trim(),
        evidence_ref: String(f.ref || "").trim() || null, removed: !!f.removed,
        outcome_note: f.removed ? String(f.note).trim() : null
      });
      if (!r || r.ok === false) throw new Error((r && r.error) || "the service refused it");
      this.setState({ lgRiskBusy: false, lgRisk: null, lgRiskMsg: null });
      this.flash("Recorded. The line is " + (r.status === "realised" ? "Realised" : "Detected") + " under Penalties · insurance.");
      if (typeof this.homeLoad === "function") this.homeLoad();
      return true;
    } catch (e) {
      this.setState({ lgRiskBusy: false, lgRiskMsg: { text: "Not saved — " + ((e && e.message) || String(e)), bad: true } });
      return false;
    }
  },

  ledgerOpen() {
    if (typeof window !== "undefined" && window.scrollTo) window.scrollTo(0, 0);
    this.setState({ view: "ledger", navOpen: true, detail: null, queueOpen: false });
  },

  // The board summary as a PDF, built in the browser like a track's export (reportPdf.js).
  ledgerExport(text) {
    if (typeof document === "undefined" || typeof window === "undefined" || !window.URL || !window.URL.createObjectURL) return this.flash("Export needs a browser.");
    const s = this.state;
    let bytes = null;
    try {
      bytes = reportPdf({ name: "Value Ledger — board summary", prompt: "Value delivered, by stage" }, { answer: text, ran_at: new Date().toISOString() }, [], {
        exportedAt: new Date(),
        exportedBy: (s.account && (s.account.full_name || s.account.email)) || "",
        company: (s.viewOrgId && s.viewOrgName) || (s.account && s.account.organization_name) || ""
      });
    } catch (e) { return this.flash("The PDF could not be made: " + ((e && e.message) || "unknown error") + "."); }
    const url = window.URL.createObjectURL(new Blob([bytes], { type: "application/pdf" }));
    const a = document.createElement("a");
    a.href = url; a.download = "value-ledger-board-summary.pdf";
    document.body.appendChild(a); a.click(); a.remove();
    setTimeout(() => window.URL.revokeObjectURL(url), 1000);
    this.flash("Saved " + a.download);
  },

  ledgerVals(s, exposure) {
    const L = this.ledgerModel();
    const fin = !!L.finance;
    const tab = s.lgTab || "ledger", fs = s.lgStage || "all", fc = s.lgCat || "all";
    const lines = L.lines;
    const shown = lines.filter((x) => (fs === "all" || x.st === fs) && (fc === "all" || x.cat === fc));
    const stage = (k) => STAGES.find((g) => g[0] === k) || STAGES[0];
    const pct = (v) => (L.all > 0 ? Math.round((v / L.all) * 100) : 0);
    const unread = !L.answered;
    const dash = (v) => (unread ? "—" : money(v));
    const go = (patch) => { if (typeof window !== "undefined" && window.scrollTo) window.scrollTo(0, 0); this.setState(Object.assign({ navOpen: true, detail: null, queueOpen: false }, patch)); };
    const evOpen = (x) => () => {
      const t = (x.evidence || {}).type;
      if (t === "invoice") return go(Object.assign({ view: "vp", vpTab: 4 }, x.vendor_id ? { vpVendor: x.vendor_id } : {}));
      if (t === "certificate") return go({ view: "cc" });
      if (t === "meter") return this.openModule("energy");
      if (t === "workorder") return this.openModule(x.cat === "capex" ? "assets" : "ops");
      return this.flash(((x.evidence || {}).ref || "Evidence") + " · attached to " + x.id + ".");
    };
    const omax = Math.max.apply(null, (L.byMonth || []).map((b) => b.v).concat([0]));
    const smax = Math.max.apply(null, (L.spend || []).map((b) => num(b.actual)).concat([0])) * 1.08;
    const acc = s.account || {};
    const company = (s.viewOrgId && s.viewOrgName) || acc.organization_name || "";
    const top = lines.filter((x) => (x.st === "verified" || x.st === "realised") && x.cat !== "capex").slice(0, 5);
    const kpis = [
      { l: "Value delivered (verified)", v: dash(L.delivered), s: fin ? "matched by finance" : "no finance system connected", color: "var(--st-ok)" },
      { l: "Realised, awaiting finance", v: dash(L.tot.realised), s: "money or risk removed", color: BLUE },
      { l: "In progress", v: dash(num(L.tot.actioned) + num(L.tot.detected)), s: "detected and actioned", color: "var(--color-text)" },
      { l: "Payback", v: "—", s: "a credit has no price on record", color: "var(--color-text)" }
    ];
    const cnt = (k) => lines.filter((x) => x.st === k).length;
    const isAre = (n, one, many) => n + " " + (n === 1 ? one : many);
    const note = unread ? "The value ledger has not been read yet."
      : (isAre(cnt("verified"), "line is", "lines are") + " verified against a finance ledger; "
        + isAre(cnt("realised"), "is", "are") + " realised" + (fin ? " and waiting for finance to match. " : ", and none can be verified until a finance system is connected. ")
        + isAre(cnt("actioned"), "has", "have") + " been actioned and " + isAre(cnt("detected"), "is", "are")
        + " detected and waiting for a decision, worth " + money(num(L.tot.detected)) + ". Capex lines are estimates and are never counted as delivered.");
    return {
      isLedger: !!s.signedIn && s.view === "ledger",
      ledgerOpen: () => this.ledgerOpen(),
      // ── the Home card ──
      pvDelivered: dash(L.delivered),
      pvStageBar: unread || !(L.all > 0) ? [] : STAGES.map((g) => ({ key: g[0], w: Math.max(2, pct(L.tot[g[0]])) + "%", bg: g[3], tip: g[1] + " · " + money(L.tot[g[0]]) })).filter((g, i) => num(L.tot[STAGES[i][0]]) > 0),
      pvDetectedOpen: dash(L.tot.detected),
      // ── the page ──
      lgState: unread ? (s.homeLoading ? "Reading the value ledger…" : "The value ledger has not been read yet — nothing is shown in its place.") : "",
      lgTabs: [["ledger", "Ledger"], ["finance", "Finance view"], ["qbr", "QBR summary"]].map((t) => ({ key: t[0], label: t[1], on: tab === t[0], pick: () => this.setState({ lgTab: t[0] }) })),
      lgIsLedger: tab === "ledger", lgIsFinance: tab === "finance", lgIsQbr: tab === "qbr",
      lgFinance: fin ? "Finance system connected" : "No finance system connected · nothing can be verified yet",
      lgFinDot: fin ? "var(--st-ok)" : "var(--st-warn)",
      lgConnectShow: !fin,
      lgConnect: () => go({ view: "integ" }),
      lgFx: "FX fixed at the " + FX_AS_OF + " rates",
      lgDedupe: "One saving, one line" + (L.merged ? " · " + L.merged + " overlapping " + (L.merged === 1 ? "claim" : "claims") + " merged" : ""),
      lgUnread: (L.unread || []).length ? "Not read: " + L.unread.join(", ") : "",
      lgStages: STAGES.map((g, i) => {
        const n = lines.filter((x) => x.st === g[0]).length;
        return { key: g[0], n: "0" + (i + 1), label: g[1], meaning: g[2], color: g[3], total: dash(L.tot[g[0]]),
          count: unread ? "" : n + (n === 1 ? " line" : " lines"), pct: pct(L.tot[g[0]]) + "%", on: fs === g[0],
          pick: () => this.setState({ lgStage: fs === g[0] ? "all" : g[0], lgTab: "ledger" }) };
      }),
      lgCats: [["all", "All"]].concat(Object.keys(CATS).map((k) => [k, CATS[k]])).map((c) => ({
        key: c[0], label: c[1], on: fc === c[0],
        // Hours has no source: a dash, not a zero somebody worked out.
        v: c[0] === "hours" ? "—" : dash(sum(lines.filter((x) => c[0] === "all" || x.cat === c[0]))),
        pick: () => this.setState({ lgCat: fc === c[0] ? "all" : c[0] })
      })),
      // The form for a risk a person records. Its buildings are the company's own list.
      lgRiskStart: () => this.ledgerRiskOpen(),
      lgRisk: s.lgRisk ? {
        f: s.lgRisk, busy: !!s.lgRiskBusy,
        buildings: (typeof this.scopeAllBuildings === "function" ? this.scopeAllBuildings() : [])
          .filter((b) => b && b.id).map((b) => ({ id: String(b.id), name: b.name || b.building_code || String(b.id) }))
          .sort((a, b) => a.name.localeCompare(b.name)),
        set: (key) => (e) => this.ledgerRiskSet(key, key === "removed" ? !!e.target.checked : e.target.value),
        save: () => this.ledgerRiskSave(), cancel: () => this.ledgerRiskCancel(),
        sym: FX[this.ledgerRiskCurrency()].s.trim(),
        msg: s.lgRiskMsg ? s.lgRiskMsg.text : "", msgBad: !!(s.lgRiskMsg && s.lgRiskMsg.bad)
      } : null,
      lgShownNote: shown.length + " of " + lines.length + " lines" + (fs !== "all" ? " · " + fs : "") + (L.capped ? " · the largest 400 are listed" : ""),
      lgRows: shown.map((x) => {
        const n = nextStep(x, fin);
        const subject = x.what + " · " + x.where;
        return {
          id: x.id, stage: stage(x.st)[1], stColor: stage(x.st)[3], what: x.what, where: x.where, basis: x.basis,
          cat: CATS[x.cat] || x.cat, owner: x.owner || "—",
          ev: (x.evidence || {}).ref || "—", evIcon: EV_ICON[(x.evidence || {}).type] || "ph-file", evOpen: evOpen(x),
          conf: CONF[x.confidence] || "—", confN: num(x.confidence),
          claimed: money(x.amount), verified: x.st === "verified" ? money(x.amount) + " verified" : "not verified", isVerified: x.st === "verified",
          next: n ? {
            label: n.label, icon: n.icon,
            run: () => {
              if (n.needsFinance) return this.flash("No finance system is connected, so this cannot be sent for confirmation yet.");
              return this.askNew(n.label + " — " + subject + " (" + money(x.amount) + ", " + x.basis + "). What is needed to do this, and do it where you can.");
            }
          } : null,
          // An energy line not yet acted on is decided here, on its own anomaly.
          acts: x.cat === "energy" && /^EN-/.test(x.id) && x.st === "detected" ? [
            { label: "Acknowledge", run: () => this.ledgerAct(x.id, "acknowledge") },
            { label: "Monitor", run: () => this.ledgerAct(x.id, "monitor") },
            { label: "Mark expected", run: () => this.setState({ lgReasonFor: x.id, lgReasonMode: "mark_expected", lgReason: "", lgActMsg: null }) }
          ]
          // A recorded risk that still stands: what is left to record is its removal.
          : /^RSK-/.test(x.id) && (x.st === "detected" || x.st === "actioned") ? [
            { label: "Mark removed", run: () => this.setState({ lgReasonFor: x.id, lgReasonMode: "risk_removed", lgReason: "", lgActMsg: null }) }
          ]
          // Once somebody has decided on it, the outcome is still to record: the fault fixed.
          : x.cat === "energy" && /^EN-/.test(x.id) && x.st === "actioned" ? [
            { label: "Mark resolved", run: () => this.setState({ lgReasonFor: x.id, lgReasonMode: "resolve", lgReason: "", lgActMsg: null }) }
          ]
          // A flagged invoice line: dispute it, reject it, or accept it as charged. Once
          // disputed, the outcome is still to record (rejected, or approved after all).
          : /^INV-/.test(x.id) && x.verification_id && x.line_key != null && (x.st === "detected" || x.st === "actioned") ? [
            ...(x.st === "detected" ? [{ label: "Mark disputed", run: () => this.ledgerAct(x.id, "challenge") }] : []),
            { label: "Mark rejected", run: () => this.ledgerAct(x.id, "reject") },
            { label: "Approve as charged", run: () => this.ledgerAct(x.id, "approve") }
          ] : [],
          busy: s.lgActBusy === x.id,
          reasonOpen: s.lgReasonFor === x.id,
          reason: s.lgReasonFor === x.id ? (s.lgReason || "") : "",
          setReason: (e) => this.setState({ lgReason: e.target.value }),
          // The one box asks for whichever note the chosen action needs.
          reasonHint: s.lgReasonMode === "resolve" ? "What was done? e.g. boiler schedule corrected, WO-1042 closed"
            : s.lgReasonMode === "risk_removed" ? "What removed the risk? e.g. certificate renewed on 3 December"
            : "Why is this expected? e.g. tenant fit-out raises the load",
          reasonLabel: s.lgReasonMode === "resolve" ? "What was done to resolve " + x.what
            : s.lgReasonMode === "risk_removed" ? "What removed the risk: " + x.what : "Reason " + x.what + " is expected",
          saveReason: () => this.ledgerAct(x.id, ["resolve", "risk_removed"].indexOf(s.lgReasonMode) >= 0 ? s.lgReasonMode : "mark_expected", s.lgReason || ""),
          cancelReason: () => this.setState({ lgReasonFor: null, lgReasonMode: null, lgReason: "", lgActMsg: null }),
          msg: s.lgActMsg && s.lgActMsg.id === x.id ? s.lgActMsg.text : "",
          msgBad: !!(s.lgActMsg && s.lgActMsg.id === x.id && s.lgActMsg.bad)
        };
      }),
      lgSumClaimed: money(sum(shown)), lgSumVerified: money(sum(shown.filter((x) => x.st === "verified"))),
      // ── Finance view ──
      lgOpexTotal: dash(sum((L.byMonth || []).map((b) => ({ amount: b.v })))) + " YTD",
      lgOpex: (L.byMonth || []).map((b, i, all) => ({ m: b.m, v: money(b.v), h: (omax > 0 ? Math.round((b.v / omax) * 78) : 0) + "%", last: i === all.length - 1 })),
      lgOpexEmpty: !(omax > 0),
      lgExpNow: exposure && exposure.answered ? exposure.total : "—",
      lgExpNote: exposure && exposure.answered ? exposure.note : "The exposure read has not answered yet.",
      lgSpend: (L.spend || []).map((b) => ({ name: b.building, actual: money(b.actual), aPct: (smax > 0 ? Math.round((num(b.actual) / smax) * 100) : 0) + "%" })),
      lgSpendEmpty: !(L.spend || []).length,
      lgSpendNote: L.spendUnread ? "Spend by building could not be read." : "No invoiced spend is recorded against a building in this period.",
      // ── QBR summary ──
      lgQbrTitle: "Value delivered" + (company ? " to " + company : ""),
      lgQbrScope: (s.scCountry && s.scCountry !== "all" ? "Scoped to " + s.scCountry + " · " : "") + "figures in the selected currency",
      lgQbrKpis: kpis,
      lgQbrTop: top.map((x) => ({ id: x.id, what: x.what + " · " + x.where, stage: stage(x.st)[1], stColor: stage(x.st)[3], claimed: money(x.amount) })),
      lgQbrNote: note,
      // In the reporting currency, like the page: cvt converts the pounds in the text.
      lgExportQbr: () => this.ledgerExport(this.cvt([
        "## Value Ledger — board summary", "",
        kpis.map((k) => "- **" + k.l + ":** " + k.v + " (" + k.s + ")").join("\n"), "",
        "### Largest verified and realised lines", "",
        top.length ? top.map((x) => "- " + x.what + " · " + x.where + " — " + stage(x.st)[1] + " — " + money(x.amount)).join("\n") : "None yet.", "",
        note
      ].join("\n")))
    };
  }
};
