// BuildingPropertyTabs — the pieces of a building's property records on its page (10 Dec 2026):
// the snapshot read as plain statements (PropertySummary) and one tab's tables (PropertyTab).
// `p` is vals.bpFor(b) (logic/buildingProperty.js): every cell is already formatted and every
// empty table carries its own sentence.
//
// Not mounted since 25 Dec 2026: the page per building that held the tab strip is gone (a
// building's records open under its row again, and Leasing, Finance, Projects, Staff and
// Affordable do not belong on a building). Kept, with logic/buildingProperty.js and the
// property endpoint, for the Leasing and Finance preset tracks that are to replace the tabs.
import React from 'react';

const MONO = "ui-monospace,monospace";
const RULE = "1px solid var(--color-divider)";
const TONE = { good: "var(--st-ok)", bad: "var(--st-warn)" };
const CAPS = { fontSize: "10.5px", letterSpacing: "0.06em", textTransform: "uppercase", color: "var(--color-neutral-500)", fontWeight: "500" };

export function PropertySummary({ p }) {
  if (!p || !p.summary || !p.summary.length) return null;
  return (
    <section aria-label="Snapshot" style={{ marginTop: "18px" }}>
      <div style={{ display: "flex", alignItems: "baseline", gap: "10px", marginBottom: "10px" }}>
        <h2 style={{ fontSize: "14px", fontWeight: "600", margin: "0" }}>{"Snapshot"}</h2>
        {p.summaryAsOf ? <span style={{ fontSize: "12px", color: "var(--color-neutral-500)" }}>{"as of " + p.summaryAsOf}</span> : null}
      </div>
      <dl style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit,minmax(190px,1fr))", gap: "1px", margin: "0", border: RULE, borderRadius: "10px", background: "var(--color-divider)", overflow: "hidden" }}>
        {p.summary.map((s) => (
          <div key={s.label} style={{ padding: "14px 16px", minWidth: "0", background: "var(--color-surface)" }}>
            <dt style={CAPS}>{s.label}</dt>
            <dd style={{ margin: "6px 0 0", fontSize: "16px", fontWeight: "600", fontVariantNumeric: "tabular-nums", whiteSpace: "nowrap", overflow: "hidden", textOverflow: "ellipsis" }}>{s.value}</dd>
            {s.detail ? <dd style={{ margin: "3px 0 0", fontSize: "12px", color: "var(--color-neutral-500)" }}>{s.detail}</dd> : null}
          </div>
        ))}
      </dl>
    </section>
  );
}

function Table({ t }) {
  return (
    <section aria-label={t.label} style={{ border: RULE, borderRadius: "10px", background: "var(--color-surface)", overflow: "hidden", minWidth: "0" }}>
      <div style={{ padding: "11px 14px", display: "flex", justifyContent: "space-between", alignItems: "baseline", gap: "10px", borderBottom: t.rows.length ? RULE : "none" }}>
        <h3 style={{ fontSize: "13px", fontWeight: "600", margin: "0" }}>{t.label}</h3>
        {t.rows.length ? <span style={{ fontSize: "11.5px", color: "var(--color-neutral-500)", fontVariantNumeric: "tabular-nums" }}>{t.rows.length + (t.rows.length === 1 ? " row" : " rows")}</span> : null}
      </div>
      {t.rows.length ? (
        <div style={{ overflowX: "auto" }}>
          <table style={{ width: "100%", borderCollapse: "collapse", fontSize: "12px", fontVariantNumeric: "tabular-nums" }}>
            <thead>
              <tr style={{ background: "var(--color-neutral-900)" }}>
                {t.columns.map((c) => (
                  <th key={c.key} scope="col" style={Object.assign({}, CAPS, { textAlign: c.align, padding: "8px 14px", whiteSpace: "nowrap" })}>{c.label}</th>
                ))}
              </tr>
            </thead>
            <tbody>
              {t.rows.map((r, i) => (
                <tr key={i} style={{ borderTop: i ? RULE : "none" }}>
                  {r.map((v, j) => {
                    const variance = t.tones && t.columns[j].key === "variance";
                    return (
                      <td key={j} style={{ textAlign: t.columns[j].align, padding: "9px 14px", whiteSpace: String(v).length > 40 ? "normal" : "nowrap", maxWidth: "440px", lineHeight: "1.45",
                        color: variance ? (TONE[t.tones[i]] || "inherit") : v === "—" ? "var(--color-neutral-500)" : "inherit",
                        fontWeight: variance ? "600" : "400" }}>{v}</td>
                    );
                  })}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : null}
      {t.note ? <div style={{ padding: t.rows.length ? "9px 14px" : "0 14px 12px", fontSize: "12px", color: "var(--color-neutral-500)", borderTop: t.rows.length ? RULE : "none" }}>{t.note}</div> : null}
    </section>
  );
}

const PILL = {
  let: { background: "var(--color-neutral-900)", color: "var(--color-neutral-300)" },
  open: { background: "var(--color-accent-900)", color: "var(--color-accent-600)" },
  down: { background: "var(--color-neutral-800)", color: "var(--color-text)" },
  other: { background: "var(--color-neutral-900)", color: "var(--color-neutral-500)" }
};

function Stack({ stack }) {
  return (
    <section aria-label="Stacking plan" style={{ border: RULE, borderRadius: "10px", background: "var(--color-surface)", overflow: "hidden" }}>
      <div style={{ padding: "11px 14px", borderBottom: RULE, display: "flex", alignItems: "baseline", gap: "10px", flexWrap: "wrap" }}>
        <h3 style={{ fontSize: "13px", fontWeight: "600", margin: "0" }}>{"Stacking plan"}</h3>
        <span style={{ fontSize: "11.5px", color: "var(--color-neutral-500)" }}>{"monthly rent: prior / current or asking / proposed renewal"}</span>
      </div>
      {stack.map((f, i) => (
        <div key={f.floor} style={{ display: "grid", gridTemplateColumns: "72px 1fr", borderTop: i ? RULE : "none" }}>
          <div style={Object.assign({}, CAPS, { padding: "14px" })}>{"Floor " + f.floor}</div>
          <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill,minmax(190px,1fr))", gap: "10px", padding: "10px 14px 10px 0" }}>
            {f.units.map((u) => (
              <div key={u.code} style={{ border: RULE, borderRadius: "8px", padding: "9px 11px", fontSize: "12px", lineHeight: "1.5" }}>
                <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: "8px" }}>
                  <span style={{ fontFamily: MONO, fontWeight: "600", fontSize: "12.5px" }}>{u.code}</span>
                  <span style={Object.assign({ fontSize: "11px", padding: "1px 8px", borderRadius: "20px" }, PILL[u.kind] || PILL.other)}>{u.status || "—"}</span>
                </div>
                <div style={{ fontVariantNumeric: "tabular-nums", marginTop: "4px" }}>{u.rents}</div>
                <div style={{ color: "var(--color-neutral-500)" }}>{u.renewal === "—" ? "no renewal on record" : u.renewal}</div>
              </div>
            ))}
          </div>
        </div>
      ))}
    </section>
  );
}

export function PropertyTab({ p, tabKey }) {
  if (!p) return null;
  if (p.loading) return <div style={{ fontSize: "12.5px", color: "var(--color-neutral-500)", padding: "8px 0" }}>{"Reading the property records…"}</div>;
  if (p.error) {
    return (
      <div role="alert" style={{ fontSize: "12.5px", color: "var(--st-warn)", padding: "8px 0" }}>
        {p.error + " "}
        <button type="button" className="hv6" onClick={p.retry} style={{ background: "none", border: "none", padding: "0", color: "inherit", textDecoration: "underline", textUnderlineOffset: "2px", cursor: "pointer", font: "inherit" }}>{"Try again"}</button>
      </div>
    );
  }
  const tab = p.tabs.find((t) => t.key === tabKey);
  if (!tab) return null;
  if (!tab.count && !(tab.stack && tab.stack.length)) {
    return <div style={{ fontSize: "12.5px", color: "var(--color-neutral-500)", padding: "8px 0" }}>{"No " + tab.label.toLowerCase() + " records on file for this building."}</div>;
  }
  return (
    <div role="tabpanel" style={{ display: "flex", flexDirection: "column", gap: "14px", minWidth: "0" }}>
      {tab.stack ? <Stack stack={tab.stack} /> : null}
      {tab.tables.filter((t) => t.rows.length).map((t) => <Table key={t.label} t={t} />)}
      {tab.tables.some((t) => !t.rows.length) ? (
        <div style={{ fontSize: "12px", color: "var(--color-neutral-500)" }}>
          {"Nothing on record for: " + tab.tables.filter((t) => !t.rows.length).map((t) => t.label.toLowerCase()).join(", ") + "."}
        </div>
      ) : null}
    </div>
  );
}
