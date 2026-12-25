// Today — the action sheet (Hoistra v2 section 6, 14 Dec 2026): each row is something to do,
// with the finding that triggered it underneath ("Do X · Because · Y"). The rows are the
// Decision queue's, all of them, twenty at a time (logic/today.js; Bala, 24 Dec 2026); the action
// asks the orchestrator, "See the finding" opens the page it is about, Archive takes the row off
// this person's list for good, and the tick is this visit's own progress.
import React from 'react';
import ArchivedList from '../components/shell/ArchivedList.jsx';

const BTN = { font: "inherit", margin: "0", cursor: "pointer", display: "inline-flex", alignItems: "center", gap: "6px", fontSize: "12px", padding: "6px 13px", borderRadius: "7px" };

export default function Today({ vals }) {
  return (
    <div style={{ flex: "1", display: "flex", justifyContent: "center", padding: "0 32px 80px" }}>
      <div style={{ width: "100%", maxWidth: "940px", animation: "fadeUp 0.28s ease both" }}>
        <div style={{ padding: "30px 0 0", display: "flex", alignItems: "flex-end", justifyContent: "space-between", flexWrap: "wrap", gap: "14px 24px" }}>
          <div style={{ minWidth: "0" }}>
            <div style={{ fontSize: "10.5px", letterSpacing: "0.13em", textTransform: "uppercase", color: "var(--color-accent)" }}>{"Today · " + vals.todayDateLabel}</div>
            <h1 style={{ fontSize: "clamp(30px,4vw,42px)", margin: "8px 0 0", lineHeight: "1.05", letterSpacing: "-0.03em", fontWeight: "500" }}>{vals.todayHeadline}</h1>
            <p style={{ fontSize: "13.5px", color: "var(--color-neutral-400)", margin: "10px 0 0", maxWidth: "62ch", lineHeight: "1.55" }}>
              {"Each one is something to do, with the finding that triggered it underneath. Tick it off when it's done."}
            </p>
          </div>
          <div style={{ display: "flex", flexDirection: "column", alignItems: "flex-end", gap: "6px", minWidth: "160px" }}>
            <span style={{ fontSize: "12px", color: "var(--color-neutral-400)" }}>
              <span style={{ fontSize: "22px", color: "var(--color-text)", fontWeight: "600" }}>{vals.todayDoneN}</span>{" of " + vals.todayN + " done"}
            </span>
            <div style={{ width: "160px", height: "6px", borderRadius: "3px", background: "var(--color-neutral-900)", overflow: "hidden" }}>
              <div style={{ height: "100%", width: vals.todayPct, background: "var(--color-accent)", borderRadius: "3px" }}></div>
            </div>
          </div>
        </div>
        {(vals.todayActs || []).length ? null : (
          <div role="status" style={{ marginTop: "24px", fontSize: "13px", color: "var(--color-neutral-400)" }}>{vals.queueStateText || "Nothing is waiting on you."}</div>
        )}
        <div style={{ display: "flex", flexDirection: "column", gap: "10px", marginTop: "24px" }}>
          {(vals.todayActs || []).map((a) => (
            <div key={a.key} style={{ display: "grid", gridTemplateColumns: "40px minmax(0,1fr)", gap: "14px", padding: "16px 18px", borderRadius: "12px", background: "var(--color-surface)", boxShadow: "var(--shadow-sm)", opacity: a.done ? "0.55" : "1" }}>
              <button type="button" onClick={a.toggle} title={a.done ? "Mark as not done" : "Mark done"} aria-pressed={a.done}
                style={{ font: "inherit", padding: "0", width: "32px", height: "32px", borderRadius: "50%", border: "1.5px solid " + (a.done ? "var(--color-accent)" : "var(--color-divider)"), background: a.done ? "var(--color-accent)" : "transparent", display: "flex", alignItems: "center", justifyContent: "center", cursor: "pointer", fontFamily: "ui-monospace,monospace", fontSize: "12px", color: a.done ? "var(--accent-ink)" : "var(--color-neutral-400)" }}>
                {a.done ? <i className="ph ph-check" aria-hidden="true" style={{ fontSize: "15px" }}></i> : a.n}
              </button>
              <div style={{ minWidth: "0" }}>
                <div style={{ display: "flex", alignItems: "center", gap: "8px", flexWrap: "wrap" }}>
                  <span style={{ fontSize: "10px", letterSpacing: "0.1em", textTransform: "uppercase", color: "var(--color-neutral-500)" }}>{a.module}{a.priority ? " · " + a.priority : ""}</span>
                  {a.money ? <span style={{ fontSize: "10.5px", padding: "2px 7px", borderRadius: "5px", color: a.color, background: a.bg }}>{a.money}</span> : null}
                </div>
                <div style={{ fontSize: "17px", lineHeight: "1.35", marginTop: "6px", textDecoration: a.done ? "line-through" : "none" }}>{a.act}</div>
                <div style={{ display: "flex", gap: "8px", marginTop: "8px", fontSize: "12px", lineHeight: "1.5", paddingLeft: "10px", borderLeft: "2px solid var(--color-divider)" }}>
                  <span style={{ color: "var(--color-neutral-500)", whiteSpace: "nowrap" }}>{"Because"}</span>
                  <span style={{ color: "var(--color-neutral-300)", minWidth: "0" }}>
                    {a.finding}
                    <span style={{ display: "block", fontSize: "11px", color: "var(--color-neutral-500)", marginTop: "2px" }}>{a.meta}</span>
                  </span>
                </div>
                <div style={{ display: "flex", gap: "7px", flexWrap: "wrap", marginTop: "12px" }}>
                  <button type="button" className="hv7" onClick={a.run} style={{ ...BTN, border: "1px solid var(--color-accent)", background: "var(--color-accent)", color: "var(--accent-ink)" }}>
                    <i className={"ph " + a.icon} aria-hidden="true" style={{ fontSize: "13px" }}></i>{a.cta}
                  </button>
                  <button type="button" className="hv13" onClick={a.see} style={{ ...BTN, border: "1px solid var(--color-divider)", background: "transparent", color: "var(--color-neutral-400)" }}>
                    {"See the finding"}
                  </button>
                  {a.archivable ? (
                    <button type="button" className="hv13" onClick={a.archive} title="Off your list for good; it stays pending for everyone else, and comes back if it becomes more urgent"
                      style={{ ...BTN, border: "1px solid var(--color-divider)", background: "transparent", color: "var(--color-neutral-400)" }}>
                      <i className="ph ph-archive" aria-hidden="true" style={{ fontSize: "13px" }}></i>{a.archiveLabel}
                    </button>
                  ) : null}
                </div>
              </div>
            </div>
          ))}
        </div>
        {(vals.todayActs || []).length ? (
          <div style={{ display: "flex", alignItems: "center", gap: "14px", flexWrap: "wrap", marginTop: "18px" }}>
            {vals.todayMoreShow ? (
              <button type="button" className="hv13" onClick={vals.todayMore} style={{ ...BTN, border: "1px solid var(--color-accent)", background: "transparent", color: "var(--color-accent)" }}>{vals.todayMoreLabel}</button>
            ) : null}
            <span role="status" style={{ fontSize: "12px", color: "var(--color-neutral-500)" }}>{vals.todayShownNote}</span>
          </div>
        ) : null}
        {vals.queueCutNote ? <div role="status" style={{ marginTop: "10px", fontSize: "12px", color: "var(--color-neutral-500)" }}>{vals.queueCutNote}</div> : null}
        <ArchivedList vals={vals} style={{ marginTop: "26px" }} />
      </div>
    </div>
  );
}
