// today — close the loop (Hoistra v2 section 6, 14 Dec 2026): every decision owed carries the
// action that resolves it, and Today lists them action first — "Do X · Because · Y".
//
// The list is the Decision queue's own (queueLive.js: pending approvals, open energy anomalies,
// maintenance decisions and the platform's notices, P1 first, then oldest), so Critical, the
// Home strip and the Today page are three views of one set and can never disagree. The page
// lists all of them, twenty and then twenty more (Bala, 24 Dec 2026); the strip steps ten at a time.
//
// An action is sent to the orchestrator as a question (askNew) — "Create a work order for …"
// with the finding behind it — so it is answered and carried out where every other request is,
// and recorded as a session. "See the finding" opens the page the item is about with the
// email that resolves it (core.queueOpenItem), as a queue card always has.
//
// Done is this visit's tick (state.todayDone, by item key), shared by the strip and the page.
// It marks the reader's own progress; the item leaves the list when its record is resolved.

import { pageOf } from './queueLive.js';

const fit = (str, n) => {
  const s = String(str || "");
  if (s.length <= n) return s;
  const cut = s.split(/ — | · |; /)[0];
  if (cut.length <= n) return cut;
  return s.slice(0, n).replace(/\s+\S*$/, "") + "…";
};

const ICONS = [[/renew/i, "ph-calendar-plus"], [/approve/i, "ph-check"], [/work order/i, "ph-wrench"], [/escalate/i, "ph-megaphone"],
  [/dispute|credit/i, "ph-receipt-x"], [/replace/i, "ph-swap"], [/review/i, "ph-magnifying-glass"]];
export const ctaIcon = (label) => (ICONS.find((x) => x[0].test(label)) || [0, "ph-arrow-right"])[1];

// The action a queue item calls for: the button's words, the sentence it stands for, and the
// question the orchestrator is asked. Pure; decided from the record's own kind and state.
export function actionOf(d) {
  const it = d || {};
  const title = String(it.title || "").trim();
  const type = String((it.item && it.item.item_type) || "").toLowerCase();
  // `lead` is the sentence up to the thing it is about, with its own joiner.
  let cta = "Review", lead = "Review: ";
  if (it.kind === "anomaly") { cta = "Create work order"; lead = "Raise a work order to investigate "; }
  else if (it.kind === "decision") {
    const state = (it.d && it.d.state) || "";
    if (state === "To raise") { cta = "Create work order"; lead = "Raise the work order for "; }
    else if (state === "Awaiting approval") { cta = "Approve work order"; lead = "Approve or reject "; }
    else { cta = "Escalate"; lead = state === "Blocked" ? "Unblock " : "Escalate "; }
  } else if (it.kind === "approval") {
    if (/blocked/.test(title.toLowerCase()) || /block/.test(type)) { cta = "Replace blocked vendor"; lead = "Replace or re-accredit the vendor: "; }
    else if (it.module === "Compliance") { cta = "Book renewal"; lead = "Book the renewal: "; }
    else if (/invoice/.test(type) || /invoice/i.test(title)) { cta = "Dispute invoice"; lead = "Dispute "; }
    else if (it.module === "Vendors") { cta = "Escalate"; lead = "Take it up with the vendor: "; }
    else { cta = "Create work order"; lead = "Raise a work order for "; }
  } else if (it.kind === "platform") { cta = "Open"; lead = ""; }
  const act = lead + title;
  return {
    cta: cta, icon: ctaIcon(cta), act: act,
    // What the orchestrator is asked. The finding and its detail go with it, so the answer
    // is about this record and not a guess at which one was meant.
    ask: cta + " — " + title + (it.meta ? " (" + it.meta + ")" : "") + ". What is needed to do this, and do it where you can."
  };
}

export const todayMethods = {
  // One action row from a queue item, with its handlers.
  todayAct(d, i, archiveOf) {
    const a = actionOf(d);
    const done = !!(this.state.todayDone || {})[d.key];
    const see = () => this.queueOpenItem(d);
    return {
      key: d.key, n: String(i + 1), module: d.module, priority: d.priority || "",
      act: a.act, sAct: fit(a.act, 64), finding: d.title,
      // The one-line reason on the strip: the action already names the finding, so the reason
      // is what is known about it (when it was raised, by how much) — the finding only if not.
      sWhy: fit(d.meta || d.title, 70), meta: d.meta || "",
      money: d.money || "", cta: a.cta, icon: a.icon, done: done,
      // A platform notice has no question to ask: its action is the place that acts on it.
      run: d.kind === "platform" ? see : () => this.askNew(a.ask),
      see: see,
      toggle: () => this.setState((p) => ({ todayDone: Object.assign({}, p.todayDone, { [d.key]: !done }) })),
      ...(archiveOf ? archiveOf(d) : {})
    };
  },

  // The Home strip and the Today page, from the queue's open decisions (already in the queue's
  // order). Only the rows on screen are built: this runs on every keystroke, over the whole queue.
  todayVals(s, pool, tone, archiveOf) {
    const all = pool || [], ticks = s.todayDone || {};
    const act = (d, i) => Object.assign(this.todayAct(d, i, archiveOf), { color: tone(d).color, bg: tone(d).bg });
    const batches = Math.max(1, Math.ceil(all.length / 10));
    const B = Math.min(s.upBatch || 0, batches - 1), b0 = B * 10;
    const batch = all.slice(b0, b0 + 10).map((d, j) => act(d, b0 + j)), bEnd = b0 + batch.length - 1;
    let ui = s.upIdx;
    if (ui === null || ui === undefined || ui < b0 || ui > bEnd) { const p = batch.findIndex((a) => !a.done); ui = b0 + (p > -1 ? p : 0); }
    const ua = batch[ui - b0] || null;
    const rest = all.length - (bEnd + 1);
    const page = pageOf(all, s.todayShown), doneN = all.filter((d) => ticks[d.key]).length;
    const go = () => { if (typeof window !== "undefined" && window.scrollTo) window.scrollTo(0, 0); this.setState({ view: "today", detail: null, queueOpen: false, todayShown: 0 }); };
    return {
      isToday: !!s.signedIn && s.view === "today",
      todayGo: go,
      upShow: all.length > 0,
      upCount: String(batch.length),
      upHead: B === 0 ? (batch.length === 1 ? "thing" : "things") + " to do today" : "more to do · " + (b0 + 1) + "–" + (bEnd + 1) + " of " + all.length,
      upPos: ua ? (ui - b0 + 1) + " of " + batch.length : "",
      upSegs: batch.map((a, j) => ({ key: a.key, on: b0 + j === ui, done: a.done, pick: () => this.setState({ upIdx: b0 + j }) })),
      up: ua,
      upDone: () => { if (!ua) return; ua.toggle(); if (!ua.done && ui < bEnd) this.setState({ upIdx: ui + 1 }); },
      upPrev: () => { if (ui > b0) this.setState({ upIdx: ui - 1 }); }, upPrevOn: ui > b0,
      upNext: () => { if (ui < bEnd) this.setState({ upIdx: ui + 1 }); }, upNextOn: ui < bEnd,
      upMoreShow: rest > 0, upMoreText: rest + " more to do", upMoreLabel: "Next " + Math.min(10, rest) + " →",
      upMore: () => this.setState({ upBatch: B + 1, upIdx: null }),
      upBackShow: B > 0, upBack: () => this.setState({ upBatch: B - 1, upIdx: null }),
      todayActs: page.rows.map(act),
      todayN: String(all.length), todayDoneN: String(doneN),
      todayPct: (all.length ? Math.round((doneN / all.length) * 100) : 0) + "%",
      todayHeadline: all.length + (all.length === 1 ? " thing" : " things") + " to do",
      todayDateLabel: new Date().toLocaleDateString("en-GB", { weekday: "long", day: "numeric", month: "long" }),
      todayShownNote: all.length ? "Showing " + page.count : "",
      todayMoreShow: page.more,
      todayMoreLabel: page.label,
      todayMore: () => this.setState({ todayShown: page.next })
    };
  }
};
