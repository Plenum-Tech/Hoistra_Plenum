// RegisterNumbersBox — a UK vendor's or building's numbers on official registers, each with what
// the register said. `v` is logic/registerNumbers.js's regNumVals.
import React from 'react';

const small = { fontSize: "11.5px", padding: "4px 12px", borderRadius: "6px", background: "none", fontFamily: "inherit", cursor: "pointer", whiteSpace: "nowrap" };
const link = { ...small, padding: 0, border: "none" };

export default function RegisterNumbersBox({ v, pad = "11px 16px" }) {
  if (!v) return null;
  return (
    <div role="group" aria-label="Official registers" style={{ padding: pad, borderBottom: "1px solid var(--color-divider)", display: "flex", flexDirection: "column", gap: "11px" }}>
      <span style={{ fontSize: "9.5px", letterSpacing: "0.08em", textTransform: "uppercase", color: "var(--color-neutral-500)" }}>{"Official registers"}</span>
      {v.unread ? <span style={{ fontSize: "12px", color: "var(--color-neutral-500)" }}>{"Could not be read just now"}</span> : null}
      {v.rows.map((r) => (
        <div key={r.key} role="group" aria-label={r.label} style={{ display: "grid", gridTemplateColumns: "minmax(120px,150px) minmax(0,1fr)", gap: "3px 14px", alignItems: "baseline", fontSize: "12.5px" }}>
          <span title={r.source} style={{ color: "var(--color-neutral-400)" }}>{r.label}</span>
          {r.editing ? (
            <form onSubmit={(e) => { e.preventDefault(); r.save(); }} style={{ display: "flex", alignItems: "center", flexWrap: "wrap", gap: "8px" }}>
              <input autoFocus value={r.text} onChange={r.set} maxLength={24} aria-label={r.label} aria-invalid={!!r.error} placeholder={r.hint}
                style={{ width: "210px", maxWidth: "100%", padding: "5px 9px", borderRadius: "6px", border: "1px solid " + (r.error ? "var(--st-risk)" : "var(--color-divider)"), background: "var(--color-bg)", color: "inherit", fontFamily: "inherit", fontSize: "12.5px" }} />
              <button type="submit" className="hv23" disabled={r.busy} style={{ ...small, border: "1px solid var(--color-accent)", color: "var(--color-accent)" }}>{r.busy ? "Checking…" : "Save and check"}</button>
              <button type="button" className="hv23" onClick={r.cancel} style={{ ...small, border: "1px solid var(--color-divider)", color: "var(--color-neutral-400)" }}>{"Cancel"}</button>
            </form>
          ) : (
            <span style={{ display: "flex", alignItems: "baseline", flexWrap: "wrap", gap: "4px 14px" }}>
              <span style={{ fontVariantNumeric: "tabular-nums", color: r.number ? "var(--color-text)" : "var(--color-neutral-500)" }}>{r.number || "Not saved yet"}</span>
              {r.chip ? <span style={{ fontSize: "11.5px", fontWeight: 600, color: r.chipColor }}>{r.chip}</span> : null}
              {r.url ? (
                <a className="hv6" href={r.url} target="_blank" rel="noopener noreferrer" title={"Opens " + r.source} style={{ fontSize: "11.5px", fontWeight: 500, color: "var(--color-accent)", textDecoration: "none" }}>
                  {"Check online"}
                </a>
              ) : null}
              {r.check ? <button type="button" className="hv6" onClick={r.check} disabled={r.busy} style={{ ...link, fontWeight: 500, color: "var(--color-accent)" }}>{r.busy ? "Checking…" : "Check now"}</button> : null}
              {r.edit ? <button type="button" className="hv6" onClick={r.edit} aria-label={r.editLabel + " " + r.label} style={{ ...link, color: "var(--color-neutral-400)" }}>{r.editLabel}</button> : null}
            </span>
          )}
          {r.error ? <span role="alert" style={{ gridColumn: 2, fontSize: "11.5px", color: "var(--st-risk)" }}>{r.error}</span> : null}
          {!r.editing && r.message ? <span style={{ gridColumn: 2, fontSize: "11.5px", lineHeight: "1.45", color: "var(--color-neutral-400)" }}>{r.message}{r.when ? " · " + r.when : ""}</span> : null}
        </div>
      ))}
    </div>
  );
}
