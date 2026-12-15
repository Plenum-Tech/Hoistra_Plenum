// PortfolioManager — an administrator's portfolios: create one, name its owner and reporting
// currency, tick its buildings; rename, refill or delete one (15 Dec 2026). Opened from the scope
// bar's Portfolio list ("Manage portfolios…"). Logic: logic/portfolios.js.
import React from 'react';

const LABEL = { fontSize: "10.5px", letterSpacing: "0.11em", textTransform: "uppercase", color: "var(--color-neutral-500)" };
const BTN = { fontFamily: "inherit", fontSize: "12.5px", padding: "7px 14px", borderRadius: "8px", cursor: "pointer" };
const INPUT = { width: "100%", boxSizing: "border-box", fontSize: "13px", padding: "8px 10px" };

export default function PortfolioManager({ vals }) {
  return (
    <>
      <div onClick={vals.pfClose} style={{ position: "fixed", inset: "0", background: "var(--scrim)", zIndex: "80" }}></div>
      <div role="dialog" aria-modal="true" aria-label="Manage portfolios"
        style={{ position: "fixed", top: "6vh", left: "50%", transform: "translateX(-50%)", width: "min(860px, 94vw)", maxHeight: "88vh", zIndex: "81",
          background: "var(--color-bg)", borderRadius: "12px", boxShadow: "var(--shadow-lg)", display: "flex", flexDirection: "column", overflow: "hidden" }}>
        <div style={{ display: "flex", alignItems: "center", gap: "12px", padding: "16px 20px", borderBottom: "1px solid var(--color-divider)" }}>
          <i className="ph ph-briefcase" aria-hidden="true" style={{ fontSize: "17px", color: "var(--color-accent)" }}></i>
          <div style={{ flex: "1" }}>
            <div style={{ fontSize: "15px" }}>{"Portfolios"}</div>
            <div style={{ fontSize: "11.5px", color: "var(--color-neutral-500)", marginTop: "3px" }}>
              {"A portfolio is a named group of your company's buildings. Picking one on the scope bar holds every page and the chat to its buildings."}
            </div>
          </div>
          <button type="button" onClick={vals.pfClose} aria-label="Close" style={{ background: "none", border: "none", cursor: "pointer", color: "var(--color-neutral-500)" }}>
            <i className="ph ph-x" style={{ fontSize: "16px" }} aria-hidden="true"></i>
          </button>
        </div>

        {vals.pfState ? (
          <div style={{ padding: "22px 20px", fontSize: "13px", lineHeight: "1.55", color: "var(--color-neutral-300)" }}>{vals.pfState}</div>
        ) : (
          <div style={{ display: "grid", gridTemplateColumns: "minmax(220px, 0.9fr) minmax(0, 1.4fr)", minHeight: "0", flex: "1" }}>
            <div style={{ borderRight: "1px solid var(--color-divider)", overflowY: "auto", padding: "14px 0" }}>
              <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", padding: "0 16px 10px" }}>
                <span style={LABEL}>{"Your portfolios"}</span>
                <button type="button" className="btn btn-primary" onClick={vals.pfNew} style={{ ...BTN, padding: "5px 11px", fontSize: "12px" }}>{"New portfolio"}</button>
              </div>
              {(vals.pfRows || []).map((r) => (
                <div key={r.id} style={{ display: "flex", alignItems: "center", gap: "8px", margin: "0 8px", padding: "8px 10px", borderRadius: "8px", background: r.on ? "var(--color-accent-900)" : "transparent" }}>
                  <button type="button" onClick={r.edit} style={{ flex: "1", minWidth: "0", textAlign: "left", background: "none", border: "none", cursor: "pointer", fontFamily: "inherit", padding: "0", color: r.on ? "var(--color-accent)" : "var(--color-text)" }}>
                    <div title={String(r.name || "")} style={{ fontSize: "13px", overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>{r.name}</div>
                    <div style={{ fontSize: "11px", color: "var(--color-neutral-500)", marginTop: "2px" }}>{r.meta}</div>
                  </button>
                  <button type="button" onClick={r.del} title={r.confirming ? "Press again to delete" : "Delete " + r.name}
                    style={{ ...BTN, padding: "4px 9px", fontSize: "11px", border: "1px solid " + (r.confirming ? "var(--st-risk)" : "var(--color-divider)"), background: r.confirming ? "var(--st-risk-bg)" : "transparent", color: r.confirming ? "var(--st-risk)" : "var(--color-neutral-500)" }}>
                    {r.confirming ? "Delete?" : <i className="ph ph-trash" aria-hidden="true"></i>}
                  </button>
                </div>
              ))}
              {!(vals.pfRows || []).length ? <div style={{ padding: "6px 16px", fontSize: "12px", color: "var(--color-neutral-500)" }}>{"No portfolios yet."}</div> : null}
              {vals.pfUnassigned ? <div style={{ padding: "12px 16px 0", fontSize: "11px", color: "var(--color-neutral-500)" }}>{vals.pfUnassigned}</div> : null}
            </div>

            <div style={{ overflowY: "auto", padding: "16px 20px", display: "flex", flexDirection: "column", gap: "12px" }}>
              {vals.pfEditing ? (
                <>
                  <span style={LABEL}>{vals.pfIsNew ? "New portfolio" : "Edit portfolio"}</span>
                  <label style={{ fontSize: "12px", color: "var(--color-neutral-400)" }}>{"Name"}
                    <input className="input" value={vals.pfName} onChange={vals.setPfName} maxLength="120" placeholder="e.g. US Residential Fund" autoFocus style={{ ...INPUT, marginTop: "5px" }} />
                  </label>
                  <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: "10px" }}>
                    <label style={{ fontSize: "12px", color: "var(--color-neutral-400)" }}>{"Owner entity"}
                      <input className="input" value={vals.pfOwner} onChange={vals.setPfOwner} maxLength="120" placeholder="e.g. Northbridge Holdings Ltd" style={{ ...INPUT, marginTop: "5px" }} />
                    </label>
                    <label style={{ fontSize: "12px", color: "var(--color-neutral-400)" }}>{"Reporting currency"}
                      <select className="input" value={vals.pfCurrency} onChange={vals.setPfCurrency} style={{ ...INPUT, marginTop: "5px" }}>
                        {(vals.pfCurrencies || []).map((c) => <option key={c.v} value={c.v}>{c.l}</option>)}
                      </select>
                    </label>
                  </div>
                  <div style={{ display: "flex", alignItems: "center", gap: "10px", marginTop: "4px" }}>
                    <span style={{ ...LABEL, flex: "1" }}>{"Buildings · " + vals.pfPickN + " chosen"}</span>
                    <input className="input" value={vals.pfQ} onChange={vals.setPfQ} placeholder="Search buildings" aria-label="Search buildings" style={{ ...INPUT, width: "220px" }} />
                  </div>
                  <div style={{ border: "1px solid var(--color-divider)", borderRadius: "8px", maxHeight: "300px", overflowY: "auto" }}>
                    {(vals.pfBuildings || []).map((b) => (
                      <label key={b.id} style={{ display: "flex", alignItems: "center", gap: "10px", padding: "8px 12px", borderBottom: "1px solid var(--color-divider)", cursor: "pointer", fontSize: "12.5px" }}>
                        <input type="checkbox" checked={b.on} onChange={b.toggle} />
                        <span style={{ flex: "1", minWidth: "0" }}>
                          {b.name}
                          <span style={{ fontSize: "11px", color: "var(--color-neutral-500)", marginLeft: "8px" }}>{b.meta}</span>
                        </span>
                        {b.other ? <span title="Choosing it moves it out of that portfolio: a building is in one" style={{ fontSize: "10.5px", color: "var(--st-warn)" }}>{b.other}</span> : null}
                      </label>
                    ))}
                    {vals.pfNoBuildings ? <div style={{ padding: "12px", fontSize: "12px", color: "var(--color-neutral-500)" }}>{vals.pfNoBuildings}</div> : null}
                  </div>
                  <div style={{ display: "flex", gap: "9px", justifyContent: "flex-end" }}>
                    <button type="button" className="btn btn-secondary" onClick={vals.pfCancel} style={BTN}>{"Cancel"}</button>
                    <button type="button" className="btn btn-primary" onClick={vals.pfSave} disabled={vals.pfBusy} style={BTN}>{vals.pfBusy ? "Saving…" : (vals.pfIsNew ? "Create portfolio" : "Save")}</button>
                  </div>
                </>
              ) : (
                <div style={{ fontSize: "12.5px", color: "var(--color-neutral-500)", lineHeight: "1.55", paddingTop: "8px" }}>
                  {"Choose a portfolio to edit its name, currency and buildings, or create a new one."}
                </div>
              )}
              {vals.pfMsg ? <div role="status" style={{ fontSize: "12px", color: vals.pfMsgBad ? "var(--st-risk)" : "var(--st-ok)" }}>{vals.pfMsg}</div> : null}
            </div>
          </div>
        )}
      </div>
    </>
  );
}
