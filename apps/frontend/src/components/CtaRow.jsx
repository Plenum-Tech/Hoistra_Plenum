import React from "react";

// The action buttons a finding carries (logic/actions.js ctaVals): the prototype's row of
// small outlined buttons, the first filled. Each is a real button; a click or a key on it never
// reaches the row it sits in, which opens the record.
export default function CtaRow({ acts, style }) {
  if (!acts || acts.ctaShow === "none" || !(acts.ctas || []).length) return null;
  const stop = (e) => e.stopPropagation();
  return (
    <div onClick={stop} onKeyDown={stop} style={Object.assign({ display: "flex", flexWrap: "wrap", gap: "6px", marginTop: "8px" }, style || {})}>
      {acts.ctas.map((k, i) => (
        <button key={i} type="button" className="cta-btn" onClick={k.run} title={k.tip}
          style={{ display: "inline-flex", alignItems: "center", gap: "5px", fontSize: "11px", padding: "4px 10px", borderRadius: "7px", border: "1px solid " + k.edge, background: k.bg, color: k.fg, cursor: "pointer", whiteSpace: "nowrap", fontFamily: "inherit", lineHeight: "1.4" }}>
          <i className={"ph " + k.icon} aria-hidden="true" style={{ fontSize: "11px" }}></i>
          <span>{k.label}</span>
        </button>
      ))}
    </div>
  );
}
