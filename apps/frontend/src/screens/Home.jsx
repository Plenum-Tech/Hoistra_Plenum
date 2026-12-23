// Home — query-first home
// Ported from the Hoistra prototype template. `vals` is the view model from useHoistra().
import React from 'react';
import { splitFigure } from '../logic/homeFigure.js';

// One Home card (14 Dec 2026, from the Hoistra v2 prototype): a dot, the title, one line
// under it, then its figure. A card that opens something is a button for the keyboard too.
function Card({ dot, title, sub, open, hidden, children }) {
  const act = open ? {
    role: "button", tabIndex: 0, onClick: open,
    onKeyDown: (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); open(); } }
  } : {};
  return (
    <div className={open ? "home-card" : undefined} {...act} style={{ display: hidden ? "none" : "flex", flexDirection: "column", minWidth: "0", padding: "12px 15px 13px", borderRadius: "14px", background: "var(--color-surface)", boxShadow: "var(--shadow-sm)", cursor: open ? "pointer" : "default", transition: "box-shadow 0.15s ease" }}>
      <div style={{ display: "flex", alignItems: "center", gap: "8px" }}>
        <span style={{ width: "7px", height: "7px", borderRadius: "50%", alignSelf: "flex-start", marginTop: "4px", background: dot, flexShrink: "0" }}></span>
        <span style={{ fontSize: "12.5px", fontWeight: "500", lineHeight: "1.25" }}>{title}</span>
        <div style={{ flex: "1" }}></div>
        {open ? <i className="ph ph-arrow-up-right" aria-hidden="true" style={{ fontSize: "13px", color: "var(--color-neutral-500)" }}></i> : null}
      </div>
      <div title={sub} style={{ fontSize: "10.5px", color: "var(--color-neutral-500)", marginTop: "2px", lineHeight: "1.35" }}>{sub}</div>
      {children}
    </div>
  );
}

// The small square buttons on the things-to-do strip.
const ICON_BTN = { font: "inherit", padding: "0", width: "26px", height: "26px", borderRadius: "7px", display: "flex", alignItems: "center", justifyContent: "center", cursor: "pointer", background: "transparent", border: "1px solid var(--color-divider)", color: "var(--color-neutral-400)" };

// The money cards' blue (Hoistra v2, 14 Dec 2026): on Home only; green still means "on track" elsewhere.
const MONEY = "oklch(0.64 0.14 252)";

export default function Home({ vals }) {
  return (
      <div style={{ flex: "1", display: "flex", flexDirection: "column", alignItems: "center", padding: "0 32px 80px" }}>
        <div style={{ width: "100%", maxWidth: "1080px", display: "flex", flexDirection: "column" }}>
          {/* An instance home (logic/instances.js): its own four cards in place of the full
              platform's card row. Each card opens the
              report its figure comes from. A consultant (homeQueryOnly) has no row at all: their
              Home is the question box only (25 Nov 2026). */}
          {/* An instance Home (Hoistra v2 prototype, 15 Dec 2026): "Hi <name>," with the period, the
              buildings in view and the critical decisions, then the instance's four cards drawn as
              the full platform's are. */}
          {vals.isInstHome && !vals.homeQueryOnly ? (
            <div style={{ padding: "48px 0 0", display: "flex", alignItems: "flex-end", justifyContent: "space-between", flexWrap: "wrap", gap: "12px 24px" }}>
              <div style={{ minWidth: "0" }}>
                <h1 style={{ fontSize: "clamp(34px,4.4vw,48px)", lineHeight: "0.95", margin: "0", letterSpacing: "-0.035em", fontWeight: "500" }}>
                  {vals.instHello}<span style={{ color: "var(--color-accent)" }}>{","}</span>
                </h1>
                <div style={{ fontSize: "13px", color: "var(--color-neutral-400)", marginTop: "8px", lineHeight: "1.5" }}>{vals.instGreet}</div>
              </div>
              <span style={{ fontSize: "10px", letterSpacing: "0.14em", textTransform: "uppercase", color: "var(--color-neutral-400)", padding: "5px 10px", borderRadius: "20px", border: "1px solid var(--color-divider)" }}>{vals.instPeriod}</span>
            </div>
          ) : null}
          {vals.homeQueryOnly ? null : vals.isInstHome ? (
          <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit,minmax(200px,1fr))", gap: "10px", marginTop: "16px" }}>
            {(vals.instHomeCards || []).map((c, $index) => {
              const f = splitFigure(c.v);
              return (
                <Card key={$index} dot={c.color} title={c.l} sub={c.s} open={c.click}>
                  <div style={{ marginTop: "9px" }}>
                    <div style={{ display: "flex", alignItems: "baseline", gap: "3px", color: c.color, fontWeight: "600", letterSpacing: "-0.035em", fontVariantNumeric: "tabular-nums", lineHeight: "1", whiteSpace: "nowrap" }}>
                      {f.sym ? <span style={{ fontSize: "14px", fontWeight: "500", letterSpacing: "0", color: "var(--color-neutral-400)", alignSelf: "flex-start", marginTop: "3px" }}>{f.sym}</span> : null}
                      <span style={{ fontSize: "34px" }}>{f.n}</span>
                      {f.u ? <span style={{ fontSize: "17px", fontWeight: "500" }}>{f.u}</span> : null}
                    </div>
                  </div>
                </Card>
              );
            })}
          </div>
          ) : (
          // Full platform (Home restructure, 14 Dec 2026, from the Hoistra v2 prototype): Hoist
          // Score, Exposure, Decisions owed, Portfolio P&L and Platform value, one card each.
          // The Hoist Crons block is gone; a cron that needs someone reaches Critical through
          // platformNotices.js.
          <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit,minmax(170px,1fr))", gap: "10px", marginTop: "16px" }}>
            <Card dot="var(--color-accent)" title="Hoist Score" sub="Share of the portfolio the graph holds" open={vals.scoreOpen} hidden={vals.homeTiles && vals.homeTiles.score === false}>
              <div title={vals.hoistScoreNote} style={{ position: "relative", width: "92px", height: "92px", alignSelf: "center", marginTop: "8px" }}>
                <svg viewBox="0 0 120 120" width="92" height="92" aria-hidden="true" style={{ display: "block" }}>
                  <circle cx="60" cy="60" r="50" fill="none" stroke="var(--color-neutral-900)" strokeWidth="11"></circle>
                  <circle cx="60" cy="60" r="50" fill="none" stroke="var(--color-accent)" strokeWidth="11" strokeLinecap="round" strokeDasharray={vals.hoistScoreDash} strokeOpacity={/^0\.0 /.test(vals.hoistScoreDash || "") ? 0 : 1} transform="rotate(-90 60 60)"></circle>
                </svg>
                <div style={{ position: "absolute", inset: "0", display: "flex", flexDirection: "column", alignItems: "center", justifyContent: "center" }}>
                  <span style={{ fontSize: "30px", fontWeight: "600", letterSpacing: "-0.04em", lineHeight: "1", fontVariantNumeric: "tabular-nums" }}>
                    {vals.hoistScore.value}
                  </span>
                  <span style={{ fontSize: "9.5px", color: "var(--color-neutral-500)", marginTop: "2px" }}>
                    {"of 100"}
                  </span>
                </div>
              </div>
            </Card>
            <Card dot="var(--st-risk)" title="Exposure at risk" sub={vals.expNote} open={vals.expOpen} hidden={vals.homeTiles && vals.homeTiles.exposure === false}>
              <span style={{ fontSize: "34px", fontWeight: "600", letterSpacing: "-0.035em", lineHeight: "1", marginTop: "12px", fontVariantNumeric: "tabular-nums", whiteSpace: "nowrap", color: vals.expTone }}>
                {vals.expTotal}
              </span>
              <span style={{ fontSize: "10px", color: "var(--color-neutral-500)", marginTop: "6px" }}>
                {"Fines and penalties if nothing changes"}
              </span>
            </Card>
            <Card dot="var(--color-accent)" title="Decisions owed to you" sub={vals.owedSub} open={vals.openOwed}>
              <span style={{ fontSize: "44px", fontWeight: "600", letterSpacing: "-0.045em", lineHeight: "1", marginTop: "10px", color: "var(--color-accent)", fontVariantNumeric: "tabular-nums" }}>
                {vals.owedN}
              </span>
              <div aria-hidden="true" style={{ display: "flex", flexWrap: "wrap", gap: "3px", marginTop: "9px" }}>
                {(vals.owedCells || []).map((c) => (
                  <span key={c.key} style={{ width: "8px", height: "8px", borderRadius: "2px", background: c.bg }}></span>
                ))}
              </div>
            </Card>
            <Card dot={MONEY} title={"Portfolio P&L · " + (vals.periodShort || "YTD")} sub={vals.pnlNote} open={vals.pnlOpen} hidden={vals.homeTiles && vals.homeTiles.pnl === false}>
              <div style={{ display: "flex", alignItems: "baseline", gap: "6px", marginTop: "9px" }}>
                <span style={{ fontSize: "22px", lineHeight: "1", fontVariantNumeric: "tabular-nums", color: MONEY }}>
                  {vals.pnlSaved}
                </span>
                <span style={{ fontSize: "10px", color: "var(--color-neutral-500)" }}>
                  {vals.pnlSavedWord || "saved to date"}
                </span>
              </div>
              <div style={{ display: "flex", flexDirection: "column", gap: "2px", marginTop: "10px" }}>
                <div style={{ display: "grid", gridTemplateColumns: "1fr 52px 52px", gap: "7px", alignItems: "baseline" }}>
                  <span style={{ fontSize: "9px", letterSpacing: "0.08em", textTransform: "uppercase", color: "var(--color-neutral-500)" }}>
                    {"Head"}
                  </span>
                  <span style={{ fontSize: "9px", letterSpacing: "0.08em", textTransform: "uppercase", color: "var(--color-neutral-500)", textAlign: "right" }}>
                    {"Budget"}
                  </span>
                  <span style={{ fontSize: "9px", letterSpacing: "0.08em", textTransform: "uppercase", color: "var(--color-neutral-500)", textAlign: "right" }}>
                    {"Actual"}
                  </span>
                </div>
                {(vals.pnlTop || []).map((r, $index) => (
                  <React.Fragment key={$index}>
                    <div style={{ display: "grid", gridTemplateColumns: "1fr 52px 52px", gap: "7px", alignItems: "baseline" }}>
                      <span style={{ fontSize: "9.5px", color: "var(--color-neutral-400)", overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                        {r.head}
                      </span>
                      <span style={{ fontSize: "9.5px", fontFamily: "ui-monospace,monospace", textAlign: "right", color: "var(--color-neutral-500)" }}>
                        {r.budget}
                      </span>
                      <span style={{ fontSize: "9.5px", fontFamily: "ui-monospace,monospace", textAlign: "right", color: r.color }}>
                        {r.actual}
                      </span>
                    </div>
                  </React.Fragment>
                ))}
              </div>
            </Card>
            <Card dot={MONEY} title="Platform value" sub={vals.pvSub} open={vals.pvOpen} hidden={vals.homeTiles && vals.homeTiles.value === false}>
              <span style={{ fontSize: "34px", fontWeight: "600", letterSpacing: "-0.035em", lineHeight: "1", marginTop: "9px", fontVariantNumeric: "tabular-nums", whiteSpace: "nowrap", color: MONEY }}>
                {vals.pvDelivered}
              </span>
              {/* The four stages, detected to verified (logic/ledger.js); an empty track until a line is priced. */}
              <div style={{ display: "flex", gap: "2px", height: "5px", borderRadius: "3px", overflow: "hidden", background: "var(--color-neutral-900)", marginTop: "10px" }}>
                {(vals.pvStageBar || []).map((g) => <div key={g.key} title={g.tip} style={{ width: g.w, flexGrow: "1", background: g.bg }}></div>)}
              </div>
              <div style={{ display: "flex", flexDirection: "column", gap: "5px", marginTop: "10px", fontSize: "10.5px" }}>
                <div style={{ display: "flex", justifyContent: "space-between", gap: "8px" }}>
                  <span style={{ color: "var(--color-neutral-400)" }}>{"Detected, not actioned"}</span>
                  <span style={{ fontWeight: "600", fontVariantNumeric: "tabular-nums" }}>{vals.pvDetectedOpen}</span>
                </div>
                <div title={vals.pvCostTip} style={{ display: "flex", justifyContent: "space-between", gap: "8px" }}>
                  <span style={{ color: "var(--color-neutral-400)" }}>{"Platform cost"}</span>
                  <span style={{ fontWeight: "600", fontVariantNumeric: "tabular-nums" }}>{vals.pvCost}</span>
                </div>
                <div title={vals.pvCostTip} style={{ display: "flex", justifyContent: "space-between", gap: "8px" }}>
                  <span style={{ color: "var(--color-neutral-400)" }}>{"Payback"}</span>
                  <span style={{ fontWeight: "600", color: MONEY }}>{vals.pvPayback}</span>
                </div>
              </div>
            </Card>
          </div>
          )}
          <div style={{ padding: vals.isInstHome ? "44px 0 0" : "64px 0 0", display: "flex", flexDirection: "column", gap: vals.isInstHome ? "7px" : "9px", alignItems: "center", textAlign: "center" }}>
            {vals.isInstHome ? (
              <div style={{ fontSize: "10.5px", letterSpacing: "0.13em", textTransform: "uppercase", color: "var(--color-accent-300)" }}>
                {vals.instKicker}
              </div>
            ) : null}
            <h1 style={{ fontSize: "37px", margin: "0", lineHeight: "1.1" }}>
              {"Ask. Run. Anything."}
            </h1>
            {vals.isInstHome ? (
              <div title={vals.heroLive ? "From the live register" : "The live register has not answered yet"} style={{ display: "flex", alignItems: "center", justifyContent: "center", flexWrap: "wrap", gap: "6px 14px", fontSize: "15px", letterSpacing: "0.02em", color: "var(--color-neutral-400)", marginTop: "4px" }}>
                {(vals.instTitleLine || []).map((l, $index) => (
                  <span key={$index}>{l}</span>
                ))}
              </div>
            ) : null}
            <div title={vals.heroLive ? "From the live register" : "Seed portfolio — the live register has not answered yet"} style={{ display: vals.isInstHome ? "none" : "flex", alignItems: "center", justifyContent: "center", flexWrap: "wrap", gap: "6px 10px", fontSize: "15px", letterSpacing: "0.02em", color: "var(--color-neutral-400)", marginTop: "4px" }}>
              {(vals.heroStats || []).map((h, $index) => (
                <React.Fragment key={$index}>
                  {$index > 0 ? (
                    <span style={{ opacity: "0.4" }}>
                      {"·"}
                    </span>
                  ) : null}
                  <span style={{ fontWeight: "400" }}>
                    {h}
                  </span>
                </React.Fragment>
              ))}
            </div>
          </div>
          <div style={{ marginTop: "26px", position: "relative", width: "100%", maxWidth: "760px", alignSelf: "center" }}>
            <div style={{ display: "flex", alignItems: "center", gap: "12px", padding: "15px 18px", borderRadius: "12px", background: "var(--color-surface)", boxShadow: "var(--shadow-md)", borderBottom: "2px solid var(--color-accent)" }}>
              <i className="ph ph-sparkle" style={{ fontSize: "17px", color: "var(--color-accent)" }}></i>
              <input className="input" value={vals.query} onChange={vals.setQuery} onKeyDown={vals.onKey} placeholder={vals.homePh} style={{ flex: "1", background: "transparent", border: "none", fontSize: "16px", color: "var(--color-text)", padding: "0", outline: "none", fontFamily: "var(--font-body)" }} />
              {/* Hidden outright for an account whose "Can ingest" is off — asking a
                  question is not ingesting, so only this control goes. */}
              {vals.canIngest ? (
                <label className="hv13" title="Ingest a document — attach a contract, certificate or invoice and file it against a building" style={{ display: "flex", alignItems: "center", gap: "6px", padding: "6px 10px", borderRadius: "8px", border: "1px solid var(--color-divider)", cursor: "pointer", flexShrink: "0" }}>
                  <i className="ph ph-paperclip" style={{ fontSize: "15px", color: "var(--color-neutral-400)" }}></i>
                  <span style={{ fontSize: "12px", color: "var(--color-neutral-300)", whiteSpace: "nowrap" }}>{"Ingest"}</span>
                  <input type="file" multiple accept=".pdf,.doc,.docx,.csv,.xls,.xlsx,image/*" onChange={vals.orchPickFiles} style={{ display: "none" }} />
                </label>
              ) : null}
              <div className="btn btn-primary" onClick={vals.runQuery} style={{ fontSize: "12px", padding: "7px 15px", cursor: "pointer", whiteSpace: "nowrap" }}>
                {"Run"}
              </div>
            </div>
            <div style={{ display: vals.orchTrayShow || "none", flexWrap: "wrap", gap: "6px", marginTop: "9px" }}>
              {(vals.orchFiles || []).map((f) => (
                <React.Fragment key={f.key}>
                  <span style={{ display: "inline-flex", alignItems: "center", gap: "6px", padding: "5px 9px", borderRadius: "7px", border: "1px solid var(--color-divider)", background: "var(--color-surface)", fontSize: "11.5px", maxWidth: "260px" }}>
                    <i className={`ph ${f.icon}`} style={{ fontSize: "12px", color: "var(--color-accent)", flexShrink: "0" }}></i>
                    <span title={String(f.name || "")} style={{ minWidth: "0", overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>{f.name}</span>
                    <span style={{ fontFamily: "ui-monospace,monospace", fontSize: "9.5px", color: "var(--color-neutral-500)", flexShrink: "0" }}>{f.size}</span>
                    <button type="button" className="hv21" onClick={f.drop} title={"Remove " + f.name} style={{ background: "none", border: "none", padding: "0", display: "flex", opacity: "0.6", cursor: "pointer", flexShrink: "0" }}>
                      <i className="ph ph-x" style={{ fontSize: "10px" }}></i>
                    </button>
                  </span>
                </React.Fragment>
              ))}
            </div>
            <div style={{ display: vals.cbShow || "none", flexDirection: "column", gap: "7px", marginTop: "9px", padding: "9px 11px", borderRadius: "9px", border: "1px solid " + (vals.cbChosen ? "var(--color-divider)" : "var(--st-warn)"), background: vals.cbChosen ? "var(--color-surface)" : "var(--st-warn-bg)", textAlign: "left" }}>
              <div style={{ display: "flex", alignItems: "center", gap: "9px", flexWrap: "wrap" }}>
                <i className={`ph ${vals.cbChosen ? "ph-buildings" : "ph-warning"}`} style={{ fontSize: "14px", color: vals.cbChosen ? "var(--color-accent)" : "var(--st-warn)", flexShrink: "0" }}></i>
                <span style={{ flex: "1", minWidth: "0", fontSize: "12px", fontWeight: vals.cbChosen ? "500" : "400", overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                  {vals.cbLabel}
                </span>
                <button type="button" className="hv13" onClick={vals.cbOpen} style={{ background: "none", fontSize: "11px", padding: "4px 10px", borderRadius: "6px", border: "1px solid var(--color-divider)", cursor: "pointer", whiteSpace: "nowrap", color: "inherit" }}>
                  {vals.cbChosen ? "Change" : "Choose a building"}
                </button>
                {vals.cbChosen ? (
                  <button type="button" className="hv21" onClick={vals.cbClear} title="File against no building" style={{ background: "none", border: "none", padding: "0", display: "flex", opacity: "0.6", cursor: "pointer" }}>
                    <i className="ph ph-x" style={{ fontSize: "11px" }}></i>
                  </button>
                ) : (
                  <button type="button" className="hv13" onClick={vals.cbHoist} style={{ background: "none", fontSize: "11px", padding: "4px 10px", borderRadius: "6px", border: "1px solid var(--color-divider)", cursor: "pointer", whiteSpace: "nowrap", color: "inherit" }}>
                    {"Hoist a new one"}
                  </button>
                )}
              </div>
              <span style={{ fontSize: "10.5px", color: "var(--color-neutral-500)", lineHeight: "1.45" }}>
                {vals.cbWarn}
              </span>
              {vals.cbPickerOpen ? (
                <div style={{ display: "flex", flexDirection: "column", gap: "5px", marginTop: "2px", padding: "8px", borderRadius: "8px", border: "1px solid var(--color-divider)", background: "var(--color-bg)" }}>
                  <input className="input" autoFocus value={vals.cbQuery} onChange={vals.cbSetQuery}
                    onKeyDown={(e) => { if (e.key === "Escape") vals.cbClose(); }}
                    placeholder="Search by name or code" style={{ fontSize: "12px", padding: "6px 9px" }} />
                  <div style={{ display: "flex", flexDirection: "column", maxHeight: "188px", overflowY: "auto" }}>
                    {(vals.cbMatches || []).map((b) => (
                      <React.Fragment key={b.id}>
                        <button type="button" className="hv13" onClick={b.pick} style={{ display: "flex", alignItems: "center", gap: "8px", padding: "6px 8px", borderRadius: "6px", cursor: "pointer", textAlign: "left", border: "none", color: "inherit", background: b.on ? "var(--color-accent-900)" : "transparent" }}>
                          <span title={String(b.name || "")} style={{ flex: "1", minWidth: "0", fontSize: "12px", overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>{b.name}</span>
                          <span style={{ fontFamily: "ui-monospace,monospace", fontSize: "9.5px", color: "var(--color-neutral-500)", flexShrink: "0" }}>{b.code}</span>
                        </button>
                      </React.Fragment>
                    ))}
                    {vals.cbEmpty ? (
                      <span style={{ padding: "8px", fontSize: "11px", color: "var(--color-neutral-500)" }}>
                        {vals.cbEmptyText || "No building matches that. Check the code, or hoist a new one."}
                      </span>
                    ) : null}
                  </div>
                </div>
              ) : null}
            </div>
            <div style={{ display: "flex", flexWrap: "wrap", gap: "7px", marginTop: "11px", alignItems: "center", justifyContent: "center" }}>
              <span style={{ fontSize: "10.5px", letterSpacing: "0.1em", textTransform: "uppercase", color: "var(--color-neutral-600)", marginRight: "3px" }}>
                {"Pinned runs"}
              </span>
              {(vals.pinned || []).map((p, $index) => (
                <React.Fragment key={$index}>
                  <div className="hv17" onClick={p.run} style={{ fontSize: "12px", padding: "5px 11px", borderRadius: "20px", border: "1px solid var(--color-divider)", color: "var(--color-neutral-300)", cursor: "pointer" }}>
                    {p.label}
                  </div>
                </React.Fragment>
              ))}
            </div>
          </div>
          {/* Close the loop (Hoistra v2 section 6, logic/today.js): the things to do today, one at
              a time — the action, the finding behind it, and its button. Not for a consultant,
              whose Home is the question box only. */}
          {vals.upShow && vals.up && !vals.homeQueryOnly ? (
            <div style={{ marginTop: "64px", width: "100%", maxWidth: "680px", alignSelf: "center" }}>
              <div style={{ display: "flex", alignItems: "center", gap: "14px", marginBottom: "10px" }}>
                <button type="button" onClick={vals.todayGo} style={{ font: "inherit", padding: "0", border: "none", background: "none", display: "flex", alignItems: "center", gap: "8px", cursor: "pointer", whiteSpace: "nowrap", color: "inherit" }}>
                  <span style={{ minWidth: "22px", height: "22px", padding: "0 7px", boxSizing: "border-box", borderRadius: "11px", background: "var(--color-accent)", color: "var(--accent-ink)", fontSize: "12px", fontWeight: "600", display: "flex", alignItems: "center", justifyContent: "center", fontVariantNumeric: "tabular-nums" }}>{vals.upCount}</span>
                  <span style={{ fontSize: "15px", fontWeight: "500", letterSpacing: "-0.01em" }}>{vals.upHead}</span>
                </button>
                <div style={{ display: "flex", gap: "3px", flex: "1", minWidth: "60px" }}>
                  {(vals.upSegs || []).map((g) => (
                    <button key={g.key} type="button" onClick={g.pick} aria-label="Show this action" style={{ flex: "1", height: "3px", padding: "0", border: "none", borderRadius: "2px", cursor: "pointer", background: g.on ? "var(--color-text)" : g.done ? "var(--color-accent)" : "var(--color-neutral-800)" }}></button>
                  ))}
                </div>
                <button type="button" onClick={vals.todayGo} style={{ font: "inherit", padding: "0", border: "none", background: "none", fontSize: "10.5px", color: "var(--color-accent)", cursor: "pointer", whiteSpace: "nowrap" }}>{"Open action sheet →"}</button>
              </div>
              <div style={{ display: "flex", alignItems: "center", gap: "12px", minHeight: "54px", boxSizing: "border-box", padding: "6px 10px 6px 13px", borderRadius: "10px", background: "var(--color-surface)", boxShadow: "var(--shadow-sm)", borderLeft: "3px solid " + vals.up.color }}>
                <div style={{ flex: "1 1 auto", minWidth: "0", textAlign: "left" }}>
                  <div style={{ display: "flex", alignItems: "baseline", gap: "7px", minWidth: "0" }}>
                    <span style={{ fontFamily: "ui-monospace,monospace", fontSize: "9.5px", color: "var(--color-neutral-500)", whiteSpace: "nowrap", flexShrink: "0" }}>{vals.upPos}</span>
                    <span title={vals.up.act} style={{ fontSize: "12.5px", lineHeight: "1.3", whiteSpace: "nowrap", overflow: "hidden", textOverflow: "ellipsis", minWidth: "0", textDecoration: vals.up.done ? "line-through" : "none" }}>{vals.up.sAct}</span>
                  </div>
                  <div title={vals.up.finding} style={{ fontSize: "10.5px", color: "var(--color-neutral-500)", marginTop: "3px", overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                    <span style={{ color: "var(--color-neutral-600)" }}>{"Because · "}</span>{vals.up.sWhy}
                  </div>
                </div>
                <div style={{ display: "flex", alignItems: "center", gap: "5px", flexShrink: "0" }}>
                  <button type="button" className="hv7" onClick={vals.up.run} style={{ font: "inherit", display: "inline-flex", alignItems: "center", gap: "5px", fontSize: "11px", padding: "5px 10px", borderRadius: "7px", border: "none", background: "var(--color-accent)", color: "var(--accent-ink)", cursor: "pointer", whiteSpace: "nowrap" }}>
                    <i className={"ph " + vals.up.icon} aria-hidden="true" style={{ fontSize: "11px" }}></i>{vals.up.cta}
                  </button>
                  <button type="button" onClick={vals.upPrev} title="Previous action" aria-label="Previous action" disabled={!vals.upPrevOn} style={Object.assign({}, ICON_BTN, { opacity: vals.upPrevOn ? "1" : "0.35" })}><i className="ph ph-caret-left" aria-hidden="true" style={{ fontSize: "12px" }}></i></button>
                  <button type="button" onClick={vals.up.see} title={"See this finding in " + vals.up.module} aria-label="See the finding" style={ICON_BTN}><i className="ph ph-arrow-square-out" aria-hidden="true" style={{ fontSize: "12px" }}></i></button>
                  <button type="button" onClick={vals.upDone} title={vals.up.done ? "Mark as not done" : "Mark done"} aria-pressed={vals.up.done} style={Object.assign({}, ICON_BTN, vals.up.done ? { background: "var(--color-accent)", color: "var(--accent-ink)", border: "1px solid var(--color-accent)" } : {})}><i className="ph ph-check" aria-hidden="true" style={{ fontSize: "12px" }}></i></button>
                  <button type="button" onClick={vals.upNext} title="Next action" aria-label="Next action" disabled={!vals.upNextOn} style={Object.assign({}, ICON_BTN, { opacity: vals.upNextOn ? "1" : "0.35" })}><i className="ph ph-caret-right" aria-hidden="true" style={{ fontSize: "12px" }}></i></button>
                </div>
              </div>
              <div style={{ display: "flex", alignItems: "center", gap: "10px", marginTop: "7px", fontSize: "10.5px" }}>
                {vals.upBackShow ? <button type="button" onClick={vals.upBack} style={{ font: "inherit", padding: "0", border: "none", background: "none", color: "var(--color-neutral-400)", cursor: "pointer" }}>{"← Previous 10"}</button> : null}
                <div style={{ flex: "1" }}></div>
                {vals.upMoreShow ? <span style={{ color: "var(--color-neutral-500)" }}>{vals.upMoreText}</span> : null}
                {vals.upMoreShow ? <button type="button" onClick={vals.upMore} style={{ font: "inherit", padding: "3px 8px", borderRadius: "6px", border: "1px solid var(--color-accent)", background: "transparent", color: "var(--color-accent)", cursor: "pointer" }}>{vals.upMoreLabel}</button> : null}
              </div>
            </div>
          ) : null}
          <div style={{ display: "none" }}>
            <div>
              <div style={{ display: "flex", flexDirection: "column", gap: "8px" }}>
                {(vals.queuePreview || []).map((d, $index) => (
                  <React.Fragment key={$index}>
                    <div className="hv1" onClick={d.click} style={{ display: "flex", gap: "12px", padding: "13px 14px", borderRadius: "10px", background: "var(--color-surface)", boxShadow: "var(--shadow-sm)", cursor: "pointer", alignItems: "flex-start" }}>
                      <i className={`ph ${d.icon}`} style={{ fontSize: "15px", marginTop: "1px", color: d.color }}></i>
                      <div style={{ flex: "1", minWidth: "0" }}>
                        <div style={{ fontSize: "13px", lineHeight: "1.35" }}>
                          {d.title}
                        </div>
                        <div style={{ fontSize: "11px", color: "var(--color-neutral-500)", marginTop: "3px" }}>
                          {d.meta}
                        </div>
                      </div>
                      <div style={{ fontSize: "11px", padding: "3px 8px", borderRadius: "5px", whiteSpace: "nowrap", color: d.color, background: d.bg }}>
                        {d.money}
                      </div>
                    </div>
                  </React.Fragment>
                ))}
              </div>
            </div>
          </div>
        </div>
      </div>
  );
}
