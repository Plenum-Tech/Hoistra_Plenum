// BuildingPage — one building on a page of its own (Hussain, 10 Dec 2026): ?page=building&id=<code>.
// Opened from a row of the Buildings list; the browser's Back, or "Buildings" here, returns to the
// list. One tab strip: Overview (the snapshot, the graph counts and what the building costs) and the
// property records - Leasing, Finance, Projects, Staff, Affordable. `vals.bdPage` is
// logic/buildingPage.js; `vals.bpFor(b)` is logic/buildingProperty.js.
import React from 'react';
import BuildingDetail from '../components/shell/BuildingDetail.jsx';
import { PropertySummary, PropertyTab } from '../components/shell/BuildingPropertyTabs.jsx';

const RULE = "1px solid var(--color-divider)";

function Fact({ children }) {
  return <span style={{ display: "inline-flex", alignItems: "center", gap: "6px", fontSize: "12px", padding: "3px 10px", borderRadius: "20px", background: "var(--color-neutral-900)", color: "var(--color-neutral-300)" }}>{children}</span>;
}

export default function BuildingPage({ vals }) {
  const page = vals.bdPage;
  if (!page) return null;
  const b = page.b;
  const p = b ? vals.bpFor(b) : null;
  const tabs = p ? [{ key: "overview", label: "Overview", count: 0 }].concat(p.tabs) : [];
  const selected = p && tabs.some((t) => t.key === p.selected) ? p.selected : "overview";
  const facts = b ? [b.country ? (b.flag ? b.flag + " " : "") + b.country : null, b.state, b.use].concat(p ? p.facts : []).filter(Boolean) : [];
  const seen = {};
  return (
    <div style={{ flex: "1", minWidth: "0", display: "flex", justifyContent: "flex-start", padding: "0 clamp(16px, 3vw, 32px) 80px" }}>
      <div style={{ width: "100%", minWidth: "0", maxWidth: "1480px", animation: "fadeUp 0.28s ease both" }}>
        <div style={{ padding: "24px 0 0" }}>
          <button type="button" className="hv6" onClick={vals.bdBack}
            style={{ display: "inline-flex", alignItems: "center", gap: "6px", fontSize: "12px", color: "var(--color-neutral-400)", cursor: "pointer", background: "none", border: "none", padding: "0", font: "inherit" }}>
            <i className="ph ph-arrow-left" aria-hidden="true" style={{ fontSize: "12px" }}></i>
            <span>{"Buildings"}</span>
          </button>
        </div>
        {!b ? (
          <div style={{ padding: "28px 0", fontSize: "13px", color: "var(--color-neutral-400)" }}>{page.note}</div>
        ) : (
          <>
            <header style={{ padding: "14px 0 16px" }}>
              <div style={{ display: "flex", alignItems: "baseline", gap: "12px", flexWrap: "wrap" }}>
                <h1 style={{ fontSize: "24px", fontWeight: "600", letterSpacing: "-0.01em", margin: "0", textWrap: "balance" }}>{b.name}</h1>
                <span style={{ fontFamily: "ui-monospace,monospace", fontSize: "12.5px", color: "var(--color-neutral-500)" }}>{b.idText}</span>
              </div>
              {facts.length ? (
                <div style={{ display: "flex", flexWrap: "wrap", gap: "6px", marginTop: "10px" }}>
                  {facts.filter((f) => (seen[f] ? false : (seen[f] = true))).map((f) => <Fact key={f}>{f}</Fact>)}
                </div>
              ) : null}
            </header>
            <div role="tablist" aria-label={b.name} style={{ display: "flex", gap: "2px", borderBottom: RULE, overflowX: "auto" }}>
              {tabs.map((t) => {
                const on = t.key === selected;
                return (
                  <button key={t.key} type="button" role="tab" aria-selected={on} className={on ? undefined : "hv6"} onClick={() => p.pick(t.key)}
                    style={{ background: "none", border: "none", borderBottom: on ? "2px solid var(--color-accent)" : "2px solid transparent", marginBottom: "-1px", padding: "9px 12px", font: "inherit", fontSize: "13px", fontWeight: on ? "600" : "400", color: on ? "var(--color-text)" : "var(--color-neutral-400)", cursor: "pointer", whiteSpace: "nowrap" }}>
                    {t.label}
                    {t.count ? <span style={{ marginLeft: "6px", fontSize: "11px", color: "var(--color-neutral-500)", fontVariantNumeric: "tabular-nums" }}>{t.count}</span> : null}
                  </button>
                );
              })}
            </div>
            <div style={{ paddingTop: "4px" }}>
              {selected === "overview" ? (
                <>
                  <PropertySummary p={p} />
                  <BuildingDetail vals={vals} b={b} />
                </>
              ) : (
                <div style={{ paddingTop: "18px" }}><PropertyTab p={p} tabKey={selected} /></div>
              )}
            </div>
          </>
        )}
      </div>
    </div>
  );
}
