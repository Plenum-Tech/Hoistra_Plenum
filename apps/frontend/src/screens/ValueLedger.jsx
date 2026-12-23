// ValueLedger — the Value Ledger track (Hoistra v2, 14 Dec 2026), laid out as the prototype
// draws it: the status line, four stage cards, then the Ledger, Finance view or QBR summary.
// Every figure is from logic/ledger.js, which reads the real value records; where a record
// does not exist (a budget, a month-end exposure history, hours saved) the place says so.
import React from 'react';

const CARD = { background: "var(--color-surface)", borderRadius: "12px", boxShadow: "var(--shadow-sm)" };
const KICK = { fontSize: "10px", letterSpacing: "0.12em", textTransform: "uppercase", color: "var(--color-neutral-500)" };
const MONO = { fontFamily: "ui-monospace,monospace" };
// Narrower than the prototype's, which has no open navigator beside it: at 1440 wide the
// eight columns fit without a sideways scroll.
const COLS = "100px minmax(200px,2.2fr) 128px 88px minmax(126px,1fr) 92px 108px 138px";
const BARE = { font: "inherit", margin: "0", cursor: "pointer" };
const EMPTY = { fontSize: "12px", color: "var(--color-neutral-500)", lineHeight: "1.5", marginTop: "14px" };

function Bars({ rows, tone }) {
  return (
    <div style={{ display: "flex", alignItems: "flex-end", gap: "7px", height: "130px", marginTop: "16px" }}>
      {rows.map((b, i) => (
        <div key={i} title={b.v} style={{ flex: "1", display: "flex", flexDirection: "column", alignItems: "center", justifyContent: "flex-end", gap: "5px", height: "100%" }}>
          <span style={{ ...MONO, fontSize: "9.5px", color: "var(--color-neutral-500)" }}>{b.v}</span>
          <div style={{ width: "100%", height: b.h, borderRadius: "4px 4px 2px 2px", background: b.last ? tone : "color-mix(in srgb, " + tone + " 40%, transparent)" }}></div>
          <span style={{ fontSize: "9.5px", color: "var(--color-neutral-500)" }}>{b.m}</span>
        </div>
      ))}
    </div>
  );
}

// A risk a person records for Penalties · insurance: nothing computes a penalty avoided, so the
// form asks for the figure and where it comes from. The service refuses an amount with no basis.
function RiskForm({ r }) {
  const f = r.f;
  const LABEL = { display: "flex", flexDirection: "column", gap: "5px", fontSize: "11px", color: "var(--color-neutral-400)", minWidth: "0" };
  const IN = { fontSize: "12px", padding: "7px 10px" };
  return (
    <div role="form" aria-label="Record a risk" style={{ ...CARD, marginTop: "12px", padding: "16px" }}>
      <div style={{ fontSize: "13px", fontWeight: "500" }}>{"Record a risk"}</div>
      <div style={{ fontSize: "11.5px", color: "var(--color-neutral-500)", marginTop: "4px", lineHeight: "1.5", maxWidth: "84ch" }}>
        {"For a penalty or an insurance exposure the platform cannot work out itself. The amount is your figure, so say where it comes from. It is listed as medium confidence and counts as delivered only once finance confirms it."}
      </div>
      <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit,minmax(220px,1fr))", gap: "12px", marginTop: "14px" }}>
        <label style={LABEL}>{"What the risk is"}
          <input className="input" autoFocus value={f.title} onChange={r.set("title")} placeholder="e.g. LOLER lapse avoided on Lift Asset-4471" style={IN} />
        </label>
        <label style={LABEL}>{"Building"}
          <select className="input" value={f.building} onChange={r.set("building")} style={IN}>
            <option value="">{"Choose a building"}</option>
            {r.buildings.map((b) => <option key={b.id} value={b.id}>{b.name}</option>)}
          </select>
        </label>
        <label style={LABEL}>{"Amount at risk (" + (r.sym || "£") + ")"}
          <input className="input" inputMode="decimal" value={f.amount} onChange={r.set("amount")} placeholder="e.g. 85000" style={IN} />
        </label>
        <label style={LABEL}>{"Evidence reference (optional)"}
          <input className="input" value={f.ref} onChange={r.set("ref")} placeholder="e.g. certificate LOLER-4471-26" style={IN} />
        </label>
      </div>
      <label style={{ ...LABEL, marginTop: "12px" }}>{"Where the figure comes from"}
        <input className="input" value={f.basis} onChange={r.set("basis")} placeholder="e.g. insurer's stated exposure if the lift runs without a current report" style={IN} />
      </label>
      <label style={{ display: "flex", alignItems: "center", gap: "8px", fontSize: "12px", marginTop: "12px" }}>
        <input type="checkbox" checked={!!f.removed} onChange={r.set("removed")} />
        <span>{"The risk is already removed (record it as Realised)"}</span>
      </label>
      {f.removed ? (
        <label style={{ ...LABEL, marginTop: "10px" }}>{"What removed it"}
          <input className="input" value={f.note} onChange={r.set("note")} placeholder="e.g. certificate renewed on 3 December" style={IN} />
        </label>
      ) : null}
      {r.msg ? <div role="status" style={{ marginTop: "10px", fontSize: "11.5px", color: r.msgBad ? "var(--st-risk)" : "var(--st-ok)" }}>{r.msg}</div> : null}
      <div style={{ display: "flex", gap: "8px", marginTop: "14px" }}>
        <button type="button" className="btn btn-primary" onClick={r.save} disabled={r.busy} style={{ fontSize: "12px", padding: "7px 14px" }}>{r.busy ? "Saving…" : "Record"}</button>
        <button type="button" className="btn btn-secondary" onClick={r.cancel} style={{ fontSize: "12px", padding: "7px 14px" }}>{"Cancel"}</button>
      </div>
    </div>
  );
}

export default function ValueLedger({ vals }) {
  return (
    <div style={{ flex: "1", display: "flex", justifyContent: "center", padding: "0 32px 80px" }}>
      <div style={{ width: "100%", maxWidth: "1180px", animation: "fadeUp 0.28s ease both" }}>
        <div style={{ display: "flex", alignItems: "flex-end", justifyContent: "space-between", flexWrap: "wrap", gap: "14px 24px", paddingTop: "26px" }}>
          <div style={{ minWidth: "0", flex: "1 1 420px" }}>
            <div style={{ fontSize: "10.5px", letterSpacing: "0.13em", textTransform: "uppercase", color: "var(--color-accent)" }}>{"Track · value ledger"}</div>
            <h1 style={{ fontSize: "32px", margin: "7px 0 0", lineHeight: "1.1", letterSpacing: "-0.02em", fontWeight: "500" }}>{"Value Ledger"}</h1>
            <p style={{ fontSize: "13px", color: "var(--color-neutral-400)", margin: "8px 0 0", maxWidth: "76ch", lineHeight: "1.55" }}>
              {"Every pound has an owner, evidence and a status. A saving moves from detected to actioned to realised, and is only counted as delivered once finance has confirmed it."}
            </p>
          </div>
          <div role="tablist" aria-label="Value Ledger views" style={{ display: "flex", gap: "4px", padding: "3px", borderRadius: "9px", border: "1px solid var(--color-divider)" }}>
            {(vals.lgTabs || []).map((t) => (
              <button key={t.key} type="button" role="tab" aria-selected={t.on} onClick={t.pick}
                style={{ ...BARE, fontSize: "12px", padding: "6px 13px", borderRadius: "7px", border: "none", background: t.on ? "var(--color-accent)" : "transparent", color: t.on ? "var(--accent-ink)" : "var(--color-neutral-400)" }}>{t.label}</button>
            ))}
          </div>
        </div>

        <div style={{ display: "flex", alignItems: "center", flexWrap: "wrap", gap: "8px 16px", marginTop: "16px", padding: "9px 14px", borderRadius: "9px", background: "var(--color-neutral-900)", fontSize: "11.5px", color: "var(--color-neutral-400)" }}>
          <span style={{ display: "flex", alignItems: "center", gap: "6px" }}><span style={{ width: "7px", height: "7px", borderRadius: "50%", background: vals.lgFinDot }}></span>{vals.lgFinance}</span>
          <span>{vals.lgFx}</span>
          <span>{vals.lgDedupe}</span>
          {vals.lgUnread ? <span style={{ color: "var(--st-warn)" }}>{vals.lgUnread}</span> : null}
          <div style={{ flex: "1" }}></div>
          {vals.lgConnectShow ? <button type="button" onClick={vals.lgConnect} style={{ ...BARE, padding: "0", border: "none", background: "none", color: "var(--color-accent)" }}>{"Connect finance system →"}</button> : null}
        </div>
        {vals.lgState ? <div role="status" style={EMPTY}>{vals.lgState}</div> : null}

        <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit,minmax(200px,1fr))", gap: "10px", marginTop: "16px" }}>
          {(vals.lgStages || []).map((g) => (
            <button key={g.key} type="button" className="home-card" onClick={g.pick} aria-pressed={g.on}
              style={{ ...BARE, ...CARD, textAlign: "left", color: "inherit", position: "relative", padding: "14px 16px 15px", border: "1.5px solid " + (g.on ? g.color : "transparent") }}>
              <div style={{ display: "flex", alignItems: "center", gap: "8px" }}>
                <span style={{ ...MONO, fontSize: "10px", color: "var(--color-neutral-500)" }}>{g.n}</span>
                <span style={{ fontSize: "13px", fontWeight: "500" }}>{g.label}</span>
                <div style={{ flex: "1" }}></div>
                <span style={{ fontSize: "10.5px", color: "var(--color-neutral-500)" }}>{g.count}</span>
              </div>
              <div style={{ fontSize: "30px", fontWeight: "600", letterSpacing: "-0.03em", lineHeight: "1", marginTop: "12px", color: g.color, fontVariantNumeric: "tabular-nums" }}>{g.total}</div>
              <div style={{ fontSize: "11px", color: "var(--color-neutral-500)", marginTop: "7px", lineHeight: "1.4" }}>{g.meaning}</div>
              <div style={{ height: "4px", borderRadius: "2px", background: "var(--color-neutral-900)", marginTop: "11px", overflow: "hidden" }}><div style={{ height: "100%", width: g.pct, background: g.color, borderRadius: "2px" }}></div></div>
            </button>
          ))}
        </div>

        {vals.lgIsLedger ? (
          <>
            <div style={{ display: "flex", alignItems: "center", gap: "7px", flexWrap: "wrap", marginTop: "22px" }}>
              {(vals.lgCats || []).map((c) => (
                <button key={c.key} type="button" onClick={c.pick} aria-pressed={c.on}
                  style={{ ...BARE, display: "flex", alignItems: "center", gap: "6px", fontSize: "11.5px", padding: "5px 11px", borderRadius: "20px", whiteSpace: "nowrap", border: "1px solid " + (c.on ? "var(--color-accent)" : "var(--color-divider)"), background: c.on ? "var(--color-accent)" : "transparent", color: c.on ? "var(--accent-ink)" : "var(--color-neutral-300)" }}>
                  <span>{c.label}</span><span style={{ ...MONO, fontSize: "10.5px", opacity: "0.75" }}>{c.v}</span>
                </button>
              ))}
              <div style={{ flex: "1" }}></div>
              <span style={{ fontSize: "11.5px", color: "var(--color-neutral-500)" }}>{vals.lgShownNote}</span>
              {vals.lgRisk ? null : (
                <button type="button" className="hv15" onClick={vals.lgRiskStart}
                  style={{ ...BARE, display: "inline-flex", alignItems: "center", gap: "5px", fontSize: "11.5px", padding: "5px 11px", borderRadius: "7px", border: "1px solid var(--color-accent)", background: "transparent", color: "var(--color-accent)", whiteSpace: "nowrap" }}>
                  <i className="ph ph-plus" aria-hidden="true" style={{ fontSize: "11px" }}></i><span>{"Record a risk"}</span>
                </button>
              )}
            </div>
            {vals.lgRisk ? <RiskForm r={vals.lgRisk} /> : null}
            <div style={{ ...CARD, marginTop: "12px", overflowX: "auto" }}>
              <div role="table" aria-label="Value ledger lines" style={{ minWidth: "980px" }}>
                <div role="row" style={{ display: "grid", gridTemplateColumns: COLS, gap: "12px", padding: "10px 16px", borderBottom: "1px solid var(--color-divider)", ...KICK }}>
                  <span>{"Stage"}</span><span>{"Line"}</span><span>{"Category"}</span><span>{"Owner"}</span><span>{"Evidence"}</span><span>{"Confidence"}</span><span style={{ textAlign: "right" }}>{"Claimed · verified"}</span><span>{"Next step"}</span>
                </div>
                {(vals.lgRows || []).map((r) => (
                  <React.Fragment key={r.id}>
                  <div role="row" style={{ display: "grid", gridTemplateColumns: COLS, gap: "12px", alignItems: "center", padding: "11px 16px", borderBottom: r.reasonOpen || r.msg ? "none" : "1px solid var(--color-divider)", fontSize: "12px" }}>
                    <span><span style={{ display: "inline-flex", alignItems: "center", gap: "5px", fontSize: "10.5px", padding: "2px 8px", borderRadius: "5px", border: "1px solid " + r.stColor, color: r.stColor, whiteSpace: "nowrap" }}><span style={{ width: "5px", height: "5px", borderRadius: "50%", background: r.stColor }}></span>{r.stage}</span></span>
                    <div style={{ minWidth: "0" }}>
                      <div title={r.what} style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>{r.what}</div>
                      <div title={r.where + " · " + r.basis} style={{ fontSize: "10.5px", color: "var(--color-neutral-500)", marginTop: "2px", overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>{r.where + " · " + r.basis}</div>
                    </div>
                    <span style={{ fontSize: "11px", color: "var(--color-neutral-400)" }}>{r.cat}</span>
                    <span style={{ fontSize: "11.5px", color: "var(--color-neutral-300)", overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>{r.owner}</span>
                    <button type="button" onClick={r.evOpen} title="Open the evidence" style={{ ...BARE, ...MONO, padding: "0", border: "none", background: "none", textAlign: "left", display: "inline-flex", alignItems: "center", gap: "5px", fontSize: "10.5px", color: "var(--color-accent)", minWidth: "0", overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                      <i className={"ph " + r.evIcon} aria-hidden="true" style={{ fontSize: "12px", flexShrink: "0" }}></i>{r.ev}
                    </button>
                    <span style={{ display: "flex", alignItems: "center", gap: "6px", fontSize: "11px", color: "var(--color-neutral-400)" }}>
                      <span aria-hidden="true" style={{ display: "flex", gap: "2px" }}>
                        {[1, 2, 3].map((n) => <span key={n} style={{ width: "6px", height: "10px", borderRadius: "1px", background: r.confN >= n ? "var(--color-text)" : "var(--color-neutral-800)" }}></span>)}
                      </span>{r.conf}
                    </span>
                    <div style={{ ...MONO, textAlign: "right", fontSize: "12px" }}>
                      <div style={{ color: "var(--color-text)" }}>{r.claimed}</div>
                      <div style={{ fontSize: "10.5px", color: r.isVerified ? "var(--st-ok)" : "var(--color-neutral-600)", marginTop: "2px" }}>{r.verified}</div>
                    </div>
                    <div>
                      {r.next ? (
                        <button type="button" className="hv15" onClick={r.next.run} style={{ ...BARE, display: "inline-flex", alignItems: "center", gap: "5px", fontSize: "11px", padding: "4px 10px", borderRadius: "7px", border: "1px solid var(--color-accent)", background: "transparent", color: "var(--color-accent)", whiteSpace: "nowrap" }}>
                          <i className={"ph " + r.next.icon} aria-hidden="true" style={{ fontSize: "11px" }}></i><span>{r.next.label}</span>
                        </button>
                      ) : (
                        <span style={{ display: "inline-flex", alignItems: "center", gap: "5px", fontSize: "11px", color: "var(--st-ok)" }}><i className="ph ph-seal-check" aria-hidden="true" style={{ fontSize: "13px" }}></i>{"Matched in ledger"}</span>
                      )}
                      {(r.acts || []).length ? (
                        <div style={{ display: "flex", flexWrap: "wrap", gap: "2px 8px", marginTop: "6px" }}>
                          {r.acts.map((a) => (
                            <button key={a.label} type="button" className="hv15" onClick={a.run} disabled={r.busy}
                              style={{ ...BARE, padding: "0", border: "none", background: "none", fontSize: "10.5px", color: r.busy ? "var(--color-neutral-500)" : "var(--color-accent)", textDecoration: "underline", textDecorationStyle: "dotted", textUnderlineOffset: "3px", whiteSpace: "nowrap" }}>
                              {a.label}
                            </button>
                          ))}
                        </div>
                      ) : null}
                    </div>
                  </div>
                  {r.reasonOpen ? (
                    <div style={{ display: "flex", gap: "8px", alignItems: "center", padding: "0 16px 10px", borderBottom: r.msg ? "none" : "1px solid var(--color-divider)" }}>
                      <input className="input" autoFocus value={r.reason} onChange={r.setReason}
                        onKeyDown={(e) => { if (e.key === "Enter") r.saveReason(); if (e.key === "Escape") r.cancelReason(); }}
                        placeholder={r.reasonHint} aria-label={r.reasonLabel}
                        style={{ flex: "1", fontSize: "12px", padding: "7px 10px" }} />
                      <button type="button" className="btn btn-primary" onClick={r.saveReason} disabled={r.busy} style={{ fontSize: "12px", padding: "7px 14px" }}>{r.busy ? "Saving…" : "Save"}</button>
                      <button type="button" className="btn btn-secondary" onClick={r.cancelReason} style={{ fontSize: "12px", padding: "7px 14px" }}>{"Cancel"}</button>
                    </div>
                  ) : null}
                  {r.msg ? (
                    <div role="status" style={{ padding: "0 16px 10px", fontSize: "11.5px", color: r.msgBad ? "var(--st-risk)" : "var(--st-ok)", borderBottom: "1px solid var(--color-divider)" }}>{r.msg}</div>
                  ) : null}
                  </React.Fragment>
                ))}
                {(vals.lgRows || []).length ? null : <div style={{ padding: "16px", fontSize: "12px", color: "var(--color-neutral-500)" }}>{vals.lgState || "No line matches this stage and category."}</div>}
                <div style={{ display: "grid", gridTemplateColumns: "minmax(0,1fr) auto", gap: "12px", padding: "12px 16px", fontSize: "12px", background: "var(--color-bg)" }}>
                  <span style={{ color: "var(--color-neutral-500)" }}>{"Totals for the lines shown · claimed counts every stage, verified only lines finance has matched"}</span>
                  <span style={MONO}>{vals.lgSumClaimed + " claimed · "}<span style={{ color: "var(--st-ok)" }}>{vals.lgSumVerified + " verified"}</span></span>
                </div>
              </div>
            </div>
          </>
        ) : null}

        {vals.lgIsFinance ? (
          <>
            <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit,minmax(340px,1fr))", gap: "12px", marginTop: "22px" }}>
              <div style={{ ...CARD, padding: "16px 18px" }}>
                <div style={{ display: "flex", alignItems: "baseline", justifyContent: "space-between", gap: "10px" }}><span style={{ fontSize: "13.5px", fontWeight: "500" }}>{"Opex avoided by month"}</span><span style={{ ...MONO, fontSize: "12px", color: "var(--st-ok)" }}>{vals.lgOpexTotal}</span></div>
                <div style={{ fontSize: "11px", color: "var(--color-neutral-500)", marginTop: "3px" }}>{"Realised and verified savings, by the month each line was raised"}</div>
                {vals.lgOpexEmpty ? <div style={EMPTY}>{"No line has been realised yet, so there is nothing to chart."}</div> : <Bars rows={vals.lgOpex || []} tone="var(--st-ok)" />}
              </div>
              <div style={{ ...CARD, padding: "16px 18px" }}>
                <div style={{ display: "flex", alignItems: "baseline", justifyContent: "space-between", gap: "10px" }}><span style={{ fontSize: "13.5px", fontWeight: "500" }}>{"Exposure"}</span><span style={{ ...MONO, fontSize: "12px", color: "var(--st-risk)" }}>{vals.lgExpNow}</span></div>
                <div style={{ fontSize: "11px", color: "var(--color-neutral-500)", marginTop: "3px" }}>{"Penalties at risk today · " + vals.lgExpNote}</div>
                <div style={EMPTY}>{"Only the current position is kept: no month-end history exists yet, so no trend is drawn."}</div>
              </div>
            </div>
            <div style={{ ...CARD, marginTop: "12px", padding: "16px 18px" }}>
              <div style={{ display: "flex", alignItems: "baseline", justifyContent: "space-between", gap: "10px", flexWrap: "wrap" }}><span style={{ fontSize: "13.5px", fontWeight: "500" }}>{"Spend by building"}</span><span style={{ fontSize: "11px", color: "var(--color-neutral-500)" }}>{"bar = invoiced actual · no budget ledger is connected, so there is no budget marker"}</span></div>
              {vals.lgSpendEmpty ? <div style={EMPTY}>{vals.lgSpendNote}</div> : (
                <div style={{ display: "flex", flexDirection: "column", gap: "10px", marginTop: "14px" }}>
                  {(vals.lgSpend || []).map((b, i) => (
                    <div key={i} style={{ display: "grid", gridTemplateColumns: "minmax(120px,180px) minmax(0,1fr) 150px", gap: "14px", alignItems: "center", fontSize: "12px" }}>
                      <span title={String(b.name || "")} style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>{b.name}</span>
                      <div style={{ position: "relative", height: "10px", borderRadius: "5px", background: "var(--color-neutral-900)" }}><div style={{ position: "absolute", left: "0", top: "0", bottom: "0", width: b.aPct, borderRadius: "5px", background: "oklch(0.64 0.14 252)" }}></div></div>
                      <span style={{ ...MONO, fontSize: "11px", textAlign: "right" }}>{b.actual}</span>
                    </div>
                  ))}
                </div>
              )}
            </div>
          </>
        ) : null}

        {vals.lgIsQbr ? (
          <div style={{ ...CARD, marginTop: "22px", padding: "28px 32px", maxWidth: "920px" }}>
            <div style={{ display: "flex", alignItems: "flex-start", justifyContent: "space-between", gap: "16px", flexWrap: "wrap" }}>
              <div>
                <div style={KICK}>{"Board summary"}</div>
                <div style={{ fontSize: "24px", fontWeight: "500", letterSpacing: "-0.02em", marginTop: "6px" }}>{vals.lgQbrTitle}</div>
                <div style={{ fontSize: "12px", color: "var(--color-neutral-500)", marginTop: "4px" }}>{vals.lgQbrScope}</div>
              </div>
              <button type="button" className="hv7" onClick={vals.lgExportQbr} style={{ ...BARE, display: "inline-flex", alignItems: "center", gap: "6px", fontSize: "12px", padding: "7px 13px", borderRadius: "8px", border: "none", background: "var(--color-accent)", color: "var(--accent-ink)" }}>
                <i className="ph ph-file-arrow-down" aria-hidden="true" style={{ fontSize: "13px" }}></i><span>{"Export board pack"}</span>
              </button>
            </div>
            <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit,minmax(150px,1fr))", gap: "0", marginTop: "22px", borderTop: "2px solid var(--color-text)", borderBottom: "1px solid var(--color-divider)" }}>
              {(vals.lgQbrKpis || []).map((k, i) => (
                <div key={i} style={{ padding: "14px 16px 16px 0" }}>
                  <div style={{ fontSize: "10.5px", color: "var(--color-neutral-500)" }}>{k.l}</div>
                  <div style={{ fontSize: "28px", fontWeight: "600", letterSpacing: "-0.03em", marginTop: "6px", color: k.color }}>{k.v}</div>
                  <div style={{ fontSize: "10.5px", color: "var(--color-neutral-500)", marginTop: "4px" }}>{k.s}</div>
                </div>
              ))}
            </div>
            <div style={{ ...KICK, marginTop: "22px" }}>{"Largest verified and realised lines"}</div>
            <div style={{ display: "flex", flexDirection: "column", marginTop: "8px" }}>
              {(vals.lgQbrTop || []).map((t) => (
                <div key={t.id} style={{ display: "grid", gridTemplateColumns: "minmax(0,1fr) 90px 100px", gap: "12px", padding: "9px 0", borderBottom: "1px solid var(--color-divider)", fontSize: "12.5px", alignItems: "center" }}>
                  <span style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>{t.what}</span>
                  <span style={{ fontSize: "10.5px", color: t.stColor }}>{t.stage}</span>
                  <span style={{ ...MONO, textAlign: "right" }}>{t.claimed}</span>
                </div>
              ))}
              {(vals.lgQbrTop || []).length ? null : <div style={{ fontSize: "12px", color: "var(--color-neutral-500)", padding: "9px 0" }}>{"No line has been realised yet."}</div>}
            </div>
            <div style={{ fontSize: "12.5px", lineHeight: "1.6", color: "var(--color-neutral-300)", marginTop: "18px", maxWidth: "80ch" }}>{vals.lgQbrNote}</div>
          </div>
        ) : null}
      </div>
    </div>
  );
}
