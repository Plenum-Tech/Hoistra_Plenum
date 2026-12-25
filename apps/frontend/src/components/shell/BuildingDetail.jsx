// BuildingDetail — one building's graph counts and records: floors, assets, documents and
// contracts. It is the section that opens under a row of the Buildings list. ("What it is
// costing", the cost-drivers table that sat below them, was taken out on 25 Dec 2026.) From 11 to
// 25 Dec 2026 it was the Overview tab of a page per building; that page is gone and the
// section is back under the row. `g` is vals.bgFor(b).
import React from 'react';

// A row of a branch: the record's name, then its facts. The facts are never squeezed, only
// capped at all of the row but 56px; the name takes what is left and is cut there. So
// "2027-01-17 · Overdue" and "WO-US-002-043 · Awaiting parts" stay whole, a long name is cut,
// and the name never vanishes. The whole of both is the row's tooltip.
const CUT = { minWidth: "0", overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" };
const NAME = Object.assign({ flex: "1 1 0" }, CUT);
const FACTS = Object.assign({ flex: "0 0 auto", maxWidth: "calc(100% - 56px)", fontFamily: "ui-monospace,monospace", color: "var(--color-neutral-500)" }, CUT);

export default function BuildingDetail({ vals, b }) {
  const g = vals.bgFor(b);
  return (
    <div style={{ padding: "18px 0 22px" }}>
      <div style={{ display: "flex", alignItems: "baseline", justifyContent: "space-between", flexWrap: "wrap", gap: "6px 18px", marginBottom: "14px" }}>
        <span style={{ fontSize: "13px", fontWeight: "600" }}>
          {b.name}{" — "}{g.totalText}
        </span>
        <span style={{ fontSize: "10.5px", color: g.error ? "var(--st-warn)" : "var(--color-neutral-500)", fontFamily: "ui-monospace,monospace" }}>
          {g.error ? ("Could not read the graph — " + g.error + ". The counts below are from the table.") : g.scopeNote}
        </span>
      </div>

      {/* the branches, as the graph is written. Every column and every row may shrink
          (minWidth 0) and a row's two halves each cut off with an ellipsis, so a long value
          can never run into the next column (25 Dec 2026: certificate rows did). */}
      <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit,minmax(240px,1fr))", gap: "14px" }}>
        {(g.branches || []).map((br) => (
          <div key={br.key} style={{ minWidth: "0", borderLeft: "2px solid var(--color-divider)", paddingLeft: "13px" }}>
            <div style={{ display: "flex", alignItems: "baseline", justifyContent: "space-between", gap: "10px" }}>
              <span style={{ fontSize: "11px", letterSpacing: "0.06em", textTransform: "uppercase", color: "var(--color-neutral-500)" }}>
                {br.label}
              </span>
              <span style={{ fontFamily: "ui-monospace,monospace", fontSize: "16px", fontVariantNumeric: "tabular-nums", color: br.tone }}>
                {br.countText}
              </span>
            </div>
            <div style={{ display: br.noteShow, fontSize: "10.5px", color: "var(--color-neutral-500)", lineHeight: "1.45", marginTop: "3px", textWrap: "pretty" }}>
              {br.note}
            </div>
            {(br.rows || []).map((r) => (
              <div key={r.id} title={r.title} style={{ display: "flex", alignItems: "baseline", gap: "10px", minWidth: "0", fontSize: "11px", marginTop: "3px" }}>
                <span style={Object.assign({}, NAME, { color: "var(--color-neutral-300)" })}>{r.label}</span>
                <span style={Object.assign({}, FACTS, { fontSize: "10px" })}>{r.detail}</span>
              </div>
            ))}
            <div style={{ display: br.moreShow, fontSize: "10px", color: "var(--color-neutral-500)", marginTop: "3px", fontFamily: "ui-monospace,monospace" }}>
              {br.more}
            </div>
            {(br.children || []).map((c) => (
              <div key={c.key} style={{ minWidth: "0", marginTop: "9px", paddingLeft: "11px", borderLeft: "1px solid var(--color-divider)" }}>
                <div style={{ display: "flex", alignItems: "baseline", justifyContent: "space-between", gap: "10px" }}>
                  <span style={{ fontSize: "10.5px", color: "var(--color-neutral-500)" }}>
                    {c.label}
                  </span>
                  <span style={{ fontFamily: "ui-monospace,monospace", fontSize: "12.5px", fontVariantNumeric: "tabular-nums", color: c.tone }}>
                    {c.countText}
                  </span>
                </div>
                <div style={{ display: c.noteShow, fontSize: "10px", color: "var(--color-neutral-500)", lineHeight: "1.4", marginTop: "2px", textWrap: "pretty" }}>
                  {c.note}
                </div>
                {(c.rows || []).map((r) => (
                  <div key={r.id} title={r.title} style={{ display: "flex", alignItems: "baseline", gap: "8px", minWidth: "0", fontSize: "10.5px", marginTop: "2px" }}>
                    <span style={Object.assign({}, NAME, { color: "var(--color-neutral-400)" })}>{r.label}</span>
                    <span style={Object.assign({}, FACTS, { fontSize: "9.5px" })}>{r.detail}</span>
                  </div>
                ))}
                <div style={{ display: c.moreShow, fontSize: "9.5px", color: "var(--color-neutral-500)", marginTop: "2px", fontFamily: "ui-monospace,monospace" }}>
                  {c.more}
                </div>
              </div>
            ))}
          </div>
        ))}
      </div>

      {/* what the counts above explain about the row */}
      {(g.notes || []).length ? (
        <div style={{ marginTop: "16px", display: "flex", flexDirection: "column", gap: "6px" }}>
          {g.notes.map((n, $i) => (
            <div key={$i} style={{ fontSize: "11.5px", color: n.tone, lineHeight: "1.5", textWrap: "pretty" }}>
              {n.text}
            </div>
          ))}
        </div>
      ) : null}
    </div>
  );
}
