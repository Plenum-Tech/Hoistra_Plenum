// VendorAbnBox — the vendor's ABN above its accreditations, with a link to its page on ABN
// Lookup and what the platform's own check there said. `v` is logic/vendorAbn.js's abnVals.
import React from 'react';

const small = { fontSize: "11.5px", padding: "4px 12px", borderRadius: "6px", background: "none", fontFamily: "inherit", cursor: "pointer", whiteSpace: "nowrap" };

export default function VendorAbnBox({ v }) {
  if (!v) return null;
  return (
    <div role="group" aria-label="Australian Business Number" style={{ display: "flex", alignItems: "center", flexWrap: "wrap", gap: "8px 14px", padding: "11px 16px", borderBottom: "1px solid var(--color-divider)" }}>
      <span title="Australian Business Number" style={{ fontSize: "9.5px", letterSpacing: "0.08em", textTransform: "uppercase", color: "var(--color-neutral-500)" }}>{"ABN"}</span>
      {v.editing ? (
        <form onSubmit={(e) => { e.preventDefault(); v.save(); }} style={{ display: "flex", alignItems: "center", flexWrap: "wrap", gap: "8px" }}>
          <input autoFocus value={v.text} onChange={v.set} inputMode="numeric" maxLength={20} aria-label="ABN" aria-invalid={!!v.error} placeholder="11 digits"
            style={{ width: "150px", padding: "5px 9px", borderRadius: "6px", border: "1px solid " + (v.error ? "var(--st-risk)" : "var(--color-divider)"), background: "var(--color-bg)", color: "inherit", fontFamily: "inherit", fontSize: "12.5px", fontVariantNumeric: "tabular-nums" }} />
          <button type="submit" className="hv23" disabled={v.busy} style={{ ...small, border: "1px solid var(--color-accent)", color: "var(--color-accent)" }}>{v.busy ? "Saving…" : "Save"}</button>
          <button type="button" className="hv23" onClick={v.cancel} style={{ ...small, border: "1px solid var(--color-divider)", color: "var(--color-neutral-400)" }}>{"Cancel"}</button>
        </form>
      ) : (
        <>
          <span style={{ fontSize: "12.5px", fontVariantNumeric: "tabular-nums", color: v.abn ? "var(--color-text)" : "var(--color-neutral-500)" }}>{v.abn || v.empty}</span>
          {v.url ? (
            <a className="hv6" href={v.url} target="_blank" rel="noopener noreferrer" title="Opens this business's own page on ABN Lookup" style={{ display: "inline-flex", alignItems: "center", gap: "4px", fontSize: "11.5px", fontWeight: 500, color: "var(--color-accent)", textDecoration: "none" }}>
              {"Check online"}<i className="ph ph-arrow-square-out" aria-hidden="true" style={{ fontSize: "12px" }}></i>
            </a>
          ) : null}
          {v.check ? (
            <button type="button" className="hv6" onClick={v.check} disabled={v.busy} title="Look this ABN up on ABN Lookup now" style={{ ...small, padding: 0, border: "none", color: "var(--color-accent)", cursor: v.busy ? "wait" : "pointer" }}>{v.busy ? "Checking…" : "Check now"}</button>
          ) : null}
          {v.edit ? (
            <button type="button" className="hv6" onClick={v.edit} style={{ ...small, padding: 0, border: "none", color: "var(--color-neutral-400)" }}>{v.editLabel}</button>
          ) : null}
        </>
      )}
      {v.chip && !v.editing ? (
        <span style={{ flexBasis: "100%", fontSize: "11.5px", lineHeight: 1.45, color: "var(--color-neutral-400)", overflowWrap: "anywhere" }}>
          <span style={{ fontWeight: 500, color: v.chipColor }}>{v.chip}</span>
          {v.message ? ". " + v.message : ""}{v.when ? ". " + v.when : ""}
        </span>
      ) : null}
      {v.error ? <span role="alert" style={{ flexBasis: "100%", fontSize: "11.5px", color: "var(--st-risk)" }}>{v.error}</span> : null}
    </div>
  );
}
