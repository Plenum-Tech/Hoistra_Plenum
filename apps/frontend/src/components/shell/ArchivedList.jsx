// What this person archived from their decision queue (logic/queueLive.js, 24 Dec 2026): how many,
// and on request each one with a way back. Shown under the Critical drawer's list and under the
// action sheet; counted nowhere.
import React from 'react';

const BTN = { font: "inherit", margin: "0", background: "transparent", cursor: "pointer", display: "inline-flex", alignItems: "center", gap: "5px", fontSize: "11.5px", padding: "5px 10px", borderRadius: "7px", border: "1px solid var(--color-divider)", color: "var(--color-neutral-300)", whiteSpace: "nowrap" };

export default function ArchivedList({ vals, style }) {
  if (!vals.queueArchivedShow) return null;
  const rows = vals.queueArchivedItems || [];
  return (
    <section aria-label="Archived decisions" style={{ display: "flex", flexDirection: "column", gap: "7px", ...style }}>
      <div style={{ display: "flex", alignItems: "center", gap: "10px", flexWrap: "wrap", fontSize: "11px", color: "var(--color-neutral-500)", padding: "2px" }}>
        <i className="ph ph-archive" aria-hidden="true"></i>
        <span style={{ flex: "1", minWidth: "0" }}>{vals.queueArchivedNote}</span>
        <button type="button" className="hv13" onClick={vals.queueToggleArchived} aria-expanded={rows.length > 0} style={BTN}>
          {vals.queueArchivedToggleLabel}
        </button>
      </div>
      {rows.map((d) => (
        <div key={d.key} style={{ display: "flex", alignItems: "center", gap: "12px", padding: "10px 14px", borderRadius: "10px", border: "1px solid var(--color-divider)" }}>
          <div style={{ flex: "1", minWidth: "0" }}>
            <div style={{ fontSize: "10px", letterSpacing: "0.09em", textTransform: "uppercase", color: "var(--color-neutral-500)" }}>{d.module}{d.priority ? " · " + d.priority : ""}</div>
            <div style={{ fontSize: "12.5px", lineHeight: "1.4", marginTop: "3px", overflowWrap: "anywhere" }}>{d.title}</div>
            <div style={{ fontSize: "11px", color: "var(--color-neutral-500)", marginTop: "2px", lineHeight: "1.45" }}>{d.meta}</div>
          </div>
          <button type="button" className="hv13" onClick={d.restore} aria-label={"Restore: " + d.title} style={{ ...BTN, color: "var(--color-text)" }}>
            <i className="ph ph-arrow-counter-clockwise" aria-hidden="true"></i>
            {"Restore"}
          </button>
        </div>
      ))}
      {vals.queueArchivedMoreShow ? (
        <button type="button" className="hv13" onClick={vals.queueArchivedMore} style={{ ...BTN, alignSelf: "center" }}>{vals.queueArchivedMoreLabel}</button>
      ) : null}
    </section>
  );
}
