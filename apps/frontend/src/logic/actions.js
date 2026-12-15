// actions — close the loop on the module pages (Hoistra v2 section 6, 14 Dec 2026).
//
// The prototype's ctaVals(out, s): after every page's values are built, each list that shows a
// finding is decorated with the action that resolves it — a row in risk or warning gets
// buttons, a healthy row gets none. Ported to the lists the live pages draw (Energy ratings and
// buildings, Assets / Maintenance tables, PPM contracts, inspection reports, the Compliance
// register and its vendors, a vendor's scorecard, accreditations and held invoices, Buildings),
// plus the page's own actions beside its Ask bar.
//
// Every row button asks the orchestrator, in a new session, the same way a Today action does
// (today.js): "<action> — <what it is about>. What is needed to do this, and do it where you
// can." The orchestrator answers from the records and drafts what it can; nothing is written
// by the button itself.
//
// The page's own buttons (beside its Ask bar) are not questions about a finding, and the
// orchestrator has no tool for them: sent as that question, "Invite a vendor" came back asking
// which register was meant and "Schedule track" was refused as an administrator action
// (Hussain, 15 Dec 2026). Each now opens the place in the app that does it, or asks one
// concrete question the records answer:
//   Schedule track   the track builder, this page as its source, its question filled in
//   Add a vendor     Hoist a new vendor (administrators only; nobody else is offered it)
//   Connect data     the Integrations page
//   Audit pack       the certificates behind the page, as one table
//   Draft insurer note  a note from the certificates on record, for the person to send
//
// Integrations has no finding to act on (connections are not read yet, integrations.js) and
// the answer page carries its own actions (answerActions), so neither is decorated here.

import { ctaIcon } from "./today.js";
import { instanceReports, instanceShowsModule } from "./instances.js";

const ICONS = [[/renew|calendar/i, "ph-calendar-plus"], [/quote/i, "ph-receipt"], [/assign|invite/i, "ph-user-plus"],
  [/work order/i, "ph-wrench"], [/escalate|notify/i, "ph-megaphone"], [/audit|export/i, "ph-file-arrow-down"],
  [/share/i, "ph-share-network"], [/dispute|credit/i, "ph-receipt-x"], [/^accept/i, "ph-check"], [/^defer/i, "ph-clock"],
  [/^reject/i, "ph-x"], [/replace|swap/i, "ph-swap"], [/schedule/i, "ph-calendar"], [/connect/i, "ph-plugs-connected"],
  [/add a vendor/i, "ph-user-plus"], [/insurer/i, "ph-envelope-simple"],
  [/evidence/i, "ph-file-magnifying-glass"], [/plan/i, "ph-chart-line-up"]];
export const actIcon = (l) => (ICONS.find((x) => x[0].test(l)) || [0, ctaIcon(l)])[1];

// The question a button sends. Pure, so the words are tested.
export const actionAsk = (label, subject, vendor) =>
  label + " — " + subject + (vendor && subject.indexOf(vendor) < 0 ? " (vendor: " + vendor + ")" : "")
  + ". What is needed to do this, and do it where you can.";

// What a track made from a page asks on every refresh: the page's standing question. Editable in
// the builder before the track is made.
const TRACK_ASK = {
  Compliance: "Which certificates have lapsed or expire in the next 30 days, by building, and what is the cover now?",
  "Compliance Graph": "Which certificates have lapsed or expire in the next 30 days, by building, and what is the cover now?",
  Vendors: "Which vendors are under target or blocked this month, and what service credit can be claimed?",
  "Hoist vendors": "Which vendors named on certificates are not yet in the vendor list?",
  Energy: "Which buildings are over their energy benchmark, and which anomalies are still open?",
  Assets: "Which assets are in poor condition or at risk, and what is the value at risk?",
  Maintenance: "Which work orders are overdue, by priority, and which PPM contracts are behind plan?",
  "Inspection reports": "Which inspection recommendations are still open, and on which assets?",
  Buildings: "How does each building stand on compliance cover, energy and open work?"
};
export const trackQuestion = (page) => TRACK_ASK[page]
  || "What changed on the " + page + " page since the last refresh, and what needs action?";

// The two page buttons that are questions: concrete, so the answer is a reading of the records
// rather than a question back.
export const pageAsk = (label, subject) => (/^audit pack/i.test(label)
  ? "Build the audit pack for " + subject + ": every certificate by building, with its type, status, expiry date, verification result and whether the document is on file."
  : "Draft a note to our insurer about " + subject + ", from the certificates on record: what is in date, what has lapsed or expires within 30 days, and which renewals are booked.");

// The Compliance page's row buttons, asked as one concrete question each (15 Dec 2026, "make sure all
// the buttons on compliance page are working"): the open "What is needed to do this" form is what the
// router answered with a question back for "Invite a vendor". `s` is the row (a building, or a vendor
// with its name), `v` the vendor when the row names one.
const ROW_ASK = [
  [/^book renewals?$/i, (s) => "Which certificates at " + s + " have lapsed or expire in the next 60 days, who holds each one, and draft the renewal booking to each holder."],
  [/^request evidence from vendor$/i, (s, v) => "Which accreditations of " + (v || s) + " are missing, lapsed or not verified, and draft the evidence request to them."],
  [/^replace (blocked )?vendor$/i, (s, v) => "Why is " + (v || s) + " not eligible, which buildings and certificates does it cover, and which eligible vendors in the same trade could take over?"],
  [/^escalate$/i, (s, v) => "What is overdue or failing for " + s + (v && s.indexOf(v) < 0 ? " (vendor: " + v + ")" : "") + ", since when, and draft the escalation to the vendor."]
];
export const rowAsk = (label, subject, vendor) => {
  const hit = ROW_ASK.find((r) => r[0].test(String(label || "").trim()));
  return hit ? hit[1](subject, vendor) : actionAsk(label, subject, vendor);
};

// A risk or warning colour: the tone the pages already give a row that needs attention.
export const isBad = (c) => /st-risk|st-warn/.test(String(c || ""));

const MODULE_ACTS = { compliance: ["Book renewal", "Assign vendor"], vendors: ["Apply SLA credit", "Escalate"], energy: ["Create work order"] };

export const ctaMethods = {
  ctaRun(label, subject, vendor) {
    if (/^connect data/i.test(label)) {
      if (typeof window !== "undefined" && window.scrollTo) window.scrollTo(0, 0);
      return this.setState({ view: "integ", detail: null, queueOpen: false });
    }
    if (/^schedule track/i.test(label)) return this.rpOpenForPage(subject, trackQuestion(subject));
    if (/^add a vendor/i.test(label)) return this.vhStart(null);
    if (/^(audit pack|draft insurer note)/i.test(label)) return this.askNew(pageAsk(label, subject));
    return this.askNew(rowAsk(label, subject, vendor));
  },

  ctaVals(out, s) {
    const go = (l, sub, ven) => (e) => { if (e && e.stopPropagation) e.stopPropagation(); this.ctaRun(l, sub, ven); };
    const mk = (labels, sub, ven) => ({
      ctaShow: labels.length ? "flex" : "none",
      ctas: labels.map((l, i) => ({
        label: l, icon: actIcon(l), tip: l + " · " + sub, primary: i === 0,
        bg: i === 0 ? "var(--color-accent)" : "transparent", fg: i === 0 ? "var(--accent-ink)" : "var(--color-accent)",
        edge: "var(--color-accent)", run: go(l, sub, ven)
      }))
    });
    const A = (arr, f) => Array.isArray(arr) ? arr.map((x) => Object.assign({}, x, f(x))) : arr;
    const join = (...p) => p.filter((x) => x && x !== "—").join(" · ");

    // Energy: a rating off its standard; a building with no reading (connect its data); an anomaly.
    out.enRatings = A(out.enRatings, (r) => mk(isBad(r.color) ? ["Build improvement plan", "Create work order"] : [], r.l));
    out.enGroups = A(out.enGroups, (g) => ({
      buildings: A(g.buildings, (b) => Object.assign(mk(b.eui === "no reading" ? ["Connect data"] : [], b.name), {
        anomalies: A(b.anomalies, (a) => ({ woLabel: "Work order", wo: go("Create work order", join(a.asset, a.type, b.name)) }))
      }))
    }));

    // Assets / Maintenance / Energy tables: a row in risk or warning.
    out.modRows = A(out.modRows, (r) => mk(r.rowShow !== "none" && isBad(r.color) ? (MODULE_ACTS[s.module] || ["Create work order"]) : [], join(r.c0, r.c1)));

    // PPM contracts behind plan: missed visits earn a credit claim.
    out.mxPpm = A(out.mxPpm, (p) => mk(isBad(p.color) ? (parseInt(p.missed, 10) > 0 ? ["Apply SLA credit", "Escalate"] : ["Escalate"]) : [], join(p.contract, p.vendor), p.vendor));

    // Inspection reports: an open recommendation is decided here.
    out.inspRows = A(out.inspRows, (x) => mk(x.rec && x.rec !== "None" && x.recState === "open" ? ["Create work order", "Accept", "Defer", "Reject"] : [], join(x.asset, x.b, x.rec), x.vendor));

    // Compliance register: a building short of cover or carrying a flag; a vendor blocked or short.
    out.ccRows = A(out.ccRows, (r) => mk(isBad(r.covColor) || (r.tags && r.tags.length) ? ["Book renewals", "Audit pack"] : [], r.name));
    out.ccVendorRows = A(out.ccVendorRows, (v) => mk(/^blocked/i.test(String(v.block)) ? ["Replace blocked vendor", "Escalate"] : isBad(v.covColor) ? ["Request evidence from vendor"] : [], v.name, v.name));

    // Buildings: over its energy reference or a low Hoist Score.
    out.buildingRows = A(out.buildingRows, (b) => mk(isBad(b.euiColor) || isBad(b.scoreColor) ? ["Create work order", "Audit pack"] : ["Audit pack"], b.name));

    // A vendor's own page: a scorecard line under target, an accreditation it owes, a held invoice line.
    if (out.vp && typeof out.vp === "object" && !Array.isArray(out.vp)) {
      const vn = out.vp.name || "the vendor";
      out.vp = Object.assign({}, out.vp, {
        metrics: A(out.vp.metrics, (m) => mk(isBad(m.color) ? ["Apply SLA credit", "Escalate"] : [], vn + " · " + m.label, vn)),
        // A row that already offers "Request" (the email to the vendor) is not offered it twice.
        certs: A(out.vp.certs, (c) => {
          const ask = c.requestShow ? [] : ["Request evidence from vendor"];
          return mk(/lapsed|not on record|never|suspect|unverified|fail/i.test(String(c.status)) ? ask.concat(["Replace vendor"])
            : /expir/i.test(String(c.status)) ? ask.concat(["Add to calendar"]) : [], vn + " · " + c.name, vn);
        }),
        invoices: A(out.vp.invoices, (i) => mk(i.flag && !/disput|credit|approved/i.test(String(i.status)) ? ["Dispute invoice"] : [], join(vn, i.ref, i.line), vn))
      });
    }

    // The page's own actions, beside its Ask bar.
    const V = s.view, M = s.module;
    // Adding a vendor is Hoist vendors' flow, offered where that flow is (vendorHoist.js vhVals):
    // an administrator in User view, in an instance that shows Compliance. Its own page already
    // has the button.
    const canAdd = typeof this.vhCan === "function" && this.vhCan(s) && instanceShowsModule(instanceReports(s), "Compliance");
    const PA = V === "cc" || V === "hg" ? ["Audit pack", "Draft insurer note", "Schedule track"]
      : V === "vp" ? (canAdd ? ["Add a vendor", "Schedule track"] : ["Schedule track"])
      : V === "vh" ? ["Schedule track"]
      : V === "module" && M === "energy" ? ["Connect data", "Schedule track"]
      : V === "module" || V === "insp" ? ["Schedule track"]
      : V === "buildings" ? ["Audit pack", "Schedule track"] : [];
    out.pageActs = mk(PA, this.ctxLabel());
    out.pageActs.ctas.forEach((k) => { k.bg = "transparent"; k.fg = "var(--color-accent)"; k.primary = false; });
    return out;
  }
};
