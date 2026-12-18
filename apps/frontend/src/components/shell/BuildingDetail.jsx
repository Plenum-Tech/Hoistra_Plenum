// BuildingDetail — one building's graph counts, what it is costing and its property records.
// It was the section that opened under a row of the Buildings list; since 10 Dec 2026 it is the
// Overview tab of the building's own page (screens/BuildingPage.jsx). `g` is vals.bgFor(b).
import React from 'react';

export default function BuildingDetail({ vals, b }) {
  const g = vals.bgFor(b);
  return (
    <div style={{ padding: "18px 0 22px" }}>
      <div style={{ display: "flex", alignItems: "baseline", justifyContent: "space-between", flexWrap: "wrap", gap: "6px 18px", marginBottom: "14px" }}>
        <span style={{ fontSize: "13px", fontWeight: "600" }}>
          {g.totalText}
        </span>
        <span style={{ fontSize: "10.5px", color: g.error ? "var(--st-warn)" : "var(--color-neutral-500)", fontFamily: "ui-monospace,monospace" }}>
          {g.error ? ("Could not read the graph — " + g.error + ". The counts below are from the table.") : g.scopeNote}
        </span>
      </div>

      {/* the branches, as the graph is written */}
      <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit,minmax(240px,1fr))", gap: "14px" }}>
        {(g.branches || []).map((br) => (
          <div key={br.key} style={{ borderLeft: "2px solid var(--color-divider)", paddingLeft: "13px" }}>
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
              <div key={r.id} style={{ display: "flex", justifyContent: "space-between", gap: "10px", fontSize: "11px", marginTop: "3px" }}>
                <span title={String(r.label || "")} style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap", color: "var(--color-neutral-300)" }}>{r.label}</span>
                <span style={{ fontFamily: "ui-monospace,monospace", fontSize: "10px", color: "var(--color-neutral-500)", whiteSpace: "nowrap", flexShrink: "0" }}>{r.detail}</span>
              </div>
            ))}
            <div style={{ display: br.moreShow, fontSize: "10px", color: "var(--color-neutral-500)", marginTop: "3px", fontFamily: "ui-monospace,monospace" }}>
              {br.more}
            </div>
            {(br.children || []).map((c) => (
              <div key={c.key} style={{ marginTop: "9px", paddingLeft: "11px", borderLeft: "1px solid var(--color-divider)" }}>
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
                  <div key={r.id} style={{ display: "flex", justifyContent: "space-between", gap: "8px", fontSize: "10.5px", marginTop: "2px" }}>
                    <span title={String(r.label || "")} style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap", color: "var(--color-neutral-400)" }}>{r.label}</span>
                    <span style={{ fontFamily: "ui-monospace,monospace", fontSize: "9.5px", color: "var(--color-neutral-500)", whiteSpace: "nowrap", flexShrink: "0" }}>{r.detail}</span>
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

      {/* what the building is costing — ranked on the gap over contract */}
      <div style={{ display: g.cost.show, marginTop: "18px", borderTop: "1px solid var(--color-divider)", paddingTop: "14px" }}>
        <div style={{ display: "flex", alignItems: "baseline", justifyContent: "space-between", gap: "10px", flexWrap: "wrap" }}>
          <span style={{ fontSize: "11px", letterSpacing: "0.06em", textTransform: "uppercase", color: "var(--color-neutral-500)" }}>
            {"What it is costing"}
          </span>
          <span style={{ fontSize: "10.5px", color: "var(--color-neutral-500)" }}>
            {"Ranked on the gap over contract, not on billed — the biggest spender is usually the biggest asset."}
          </span>
        </div>
        {g.cost.loading ? (
          <div style={{ fontSize: "11px", color: "var(--color-neutral-500)", marginTop: "8px" }}>{"Reading invoice lines…"}</div>
        ) : null}
        {g.cost.error ? (
          <div style={{ fontSize: "11px", color: "var(--st-warn)", marginTop: "8px", lineHeight: "1.45" }}>{g.cost.error}</div>
        ) : null}
        {(g.cost.rows || []).length || g.cost.unattributed ? (
          <div style={{ marginTop: "8px", borderRadius: "8px", background: "var(--color-surface)", overflow: "hidden" }}>
            <div style={{ display: "grid", gridTemplateColumns: "minmax(0,1.6fr) 44px 48px 92px 104px 60px", gap: "10px", padding: "7px 12px", borderBottom: "1px solid var(--color-divider)", fontFamily: "ui-monospace,monospace", fontSize: "9.5px", letterSpacing: "0.08em", textTransform: "uppercase", color: "var(--color-neutral-500)" }}>
              <span>{"asset"}</span><span style={{ textAlign: "right" }}>{"WOs"}</span><span style={{ textAlign: "right" }}>{"lines"}</span><span style={{ textAlign: "right" }}>{"billed"}</span><span style={{ textAlign: "right" }}>{"over contract"}</span><span style={{ textAlign: "right" }}>{"flagged"}</span>
            </div>
            {(g.cost.rows || []).concat(g.cost.unattributed ? [g.cost.unattributed] : []).map((r) => (
              <div key={r.key} style={{ display: "grid", gridTemplateColumns: "minmax(0,1.6fr) 44px 48px 92px 104px 60px", gap: "10px", padding: "7px 12px", borderBottom: "1px solid var(--color-divider)", fontSize: "11px", fontVariantNumeric: "tabular-nums", alignItems: "baseline" }}>
                <span style={{ minWidth: "0", overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                  <span style={{ fontFamily: "ui-monospace,monospace", color: r.key === "unattributed" ? "var(--color-neutral-500)" : "var(--color-text)" }}>{r.asset}</span>
                  {r.name ? <span style={{ color: "var(--color-neutral-500)", marginLeft: "6px", fontSize: "10.5px" }}>{r.name}</span> : null}
                </span>
                <span style={{ textAlign: "right", color: "var(--color-neutral-400)" }}>{r.wos}</span>
                <span style={{ textAlign: "right", color: "var(--color-neutral-400)" }}>{r.lines}</span>
                <span style={{ textAlign: "right" }}>{r.billed}</span>
                <span style={{ textAlign: "right", color: r.overTone }}>{r.over}</span>
                <span style={{ textAlign: "right", color: "var(--color-neutral-400)" }}>{r.flagged}</span>
              </div>
            ))}
            <div style={{ display: g.cost.totalsShow, justifyContent: "space-between", gap: "12px", flexWrap: "wrap", padding: "8px 12px", fontSize: "10.5px", color: "var(--color-neutral-500)", fontVariantNumeric: "tabular-nums" }}>
              <span>{g.cost.totalWos}{" work orders · "}{g.cost.totalLines}{" invoice lines"}</span>
              <span>{"billed "}{g.cost.totalBilled}{" · over contract "}<span style={{ color: "var(--st-risk)" }}>{g.cost.totalOver}</span></span>
            </div>
          </div>
        ) : null}
        <div style={{ display: g.cost.noteShow, fontSize: "10.5px", color: "var(--color-neutral-500)", marginTop: "6px", lineHeight: "1.45", textWrap: "pretty" }}>
          {g.cost.note}
        </div>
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
