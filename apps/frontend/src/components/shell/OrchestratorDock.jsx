// OrchestratorDock — the agent dock and its flows
// Ported from the Hoistra prototype template. `vals` is the view model from useHoistra().
import React, { useEffect, useRef } from 'react';
import { AnswerKey } from '../../openui/tableView.js';
import ChoiceCards from './ChoiceCards.jsx';
import ComplianceAnswer from './ComplianceAnswer.jsx';
import EmailComposer from './EmailComposer.jsx';
import HoistBuildingCard from './HoistBuildingCard.jsx';
import VendorHoistChat from './VendorHoistChat.jsx';
import { useFollowBottom } from './useFollowBottom.js';
import RunTrace from './RunTrace.jsx';
import CorrectionDrawer from './CorrectionDrawer.jsx';
import { useTraceSpy } from './useTraceSpy.js';
// Answers the orchestrator wrote as OpenUI, drawn with the Hoistra components (src/openui).
import LazyOpenUIAnswer from '../../openui/LazyOpenUIAnswer.jsx';
// Every other answer is Markdown, drawn with the same components (openui/fromMarkdown.js).
import AnyAnswer from '../../openui/AnyAnswer.jsx';
import { OpenUIHostContext } from '../../openui/host.js';

export default function OrchestratorDock({ vals }) {
  // The dock's transcript region scrolls on its own; follow the answer as it streams in,
  // and stop following while the reader has scrolled up.
  const scrollRef = useRef(null);
  const follow = useFollowBottom({ container: scrollRef, end: null, busy: vals.orchBusy, count: (vals.orchChat || []).length });
  // Full screen, the run's trace sits in a rail on the right (17 Nov 2026) and follows the answer
  // scrolled to, as the Chat page's rail does — measured in this region, not the window.
  const rail = !!vals.orchRail;
  useTraceSpy(vals.orchTraceFollow, [(vals.orchChat || []).length, vals.orchBusy, rail], { container: scrollRef, attr: "data-dock-turn", enabled: rail });
  // "Follow latest" on the rail: drop the pin and bring this region's newest turn into view.
  const unpin = () => {
    // orchTraceFollow(null) clears the pin; orchTraceUnpin would also scroll the window, which
    // here is the page hidden under the dock.
    if (typeof vals.orchTraceFollow === "function") vals.orchTraceFollow(null);
    const el = scrollRef.current;
    if (el) el.scrollTop = el.scrollHeight;
  };
  // A draft or card that opens sits above the conversation; bring it into view, even when it was
  // opened from a button at the bottom of a long answer. Declared after the follow, so it wins.
  useEffect(() => {
    const el = scrollRef.current;
    if (!vals.orchFlowKey || !el) return;
    follow.release();
    // At once, not smoothly (28 Oct 2026): a smooth climb from the bottom of a long answer sends
    // its first scroll events from within the follow's "near the bottom" band, which re-arms the
    // follow, and it glided the region straight back down past the draft that had just opened.
    el.scrollTop = 0;
    // An email draft that opens puts the cursor in its To line, the thing to check first.
    const to = typeof document !== "undefined" ? document.getElementById("emc-dock-to") : null;
    if (to && to.focus) to.focus({ preventScroll: true });
  }, [vals.orchFlowKey]); // eslint-disable-line react-hooks/exhaustive-deps
  return (
    <OpenUIHostContext.Provider value={vals.openuiHost}>
      {/* Drag the right edge to resize the dock. It opens at half the space beside the
          navigator, never goes below the flow's own width, and stops at a hard maximum.
          Double-click to go back to the half. */}
      <div
        onMouseDown={vals.orchResizeStart}
        onDoubleClick={vals.orchResizeReset}
        title={vals.orchAtMax ? "Maximum width — drag left to narrow it" : "Drag to resize · double-click to reset"}
        style={{ display: vals.orchResizeShow, position: "fixed", top: "0", bottom: "0", left: vals.orchHandleLeft, width: "6px", zIndex: "61", cursor: "col-resize", background: vals.orchHandleTint, opacity: "0.5" }}
      ></div>
      <div style={{ position: "fixed", top: "0", bottom: "0", left: vals.orchLeft, width: vals.orchWidth, boxSizing: "border-box", zIndex: "60", background: "var(--color-surface)", borderRight: "1px solid var(--color-divider)", display: "flex", flexDirection: "row", padding: vals.orchPad, overflow: "hidden", transition: "left 0.2s ease" }}>
        {/* The conversation column. Beside the page it is the whole dock; full screen it shares
            the row with the trace rail. */}
        <div style={{ flex: "1", minWidth: "0", display: "flex", flexDirection: "column" }}>
        {/* Only this region scrolls. The composer below is a footer, so the send / stop
            button stays put however long the answer grows. */}
        <div ref={scrollRef} style={{ flex: "1", minHeight: "0", overflowY: "auto", display: "flex", flexDirection: "column", margin: "0 -28px", padding: "0 28px" }}>
        <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between" }}>
          <div style={{ display: "flex", alignItems: "center", gap: "8px" }}>
            <span style={{ width: "7px", height: "7px", borderRadius: "50%", background: "var(--color-accent)", display: vals.orchLiveDot }}></span>
            <span style={{ fontSize: "10.5px", letterSpacing: "0.13em", textTransform: "uppercase", color: "var(--color-neutral-500)" }}>
              {"Ask. Run. Anything."}
            </span>
          </div>
          <div style={{ display: "flex", alignItems: "center", gap: "12px" }}>
            {/* Full screen: the dock fills the content area; pressed again, back beside the page. */}
            <button type="button" className="hv6" onClick={vals.orchFullToggle} title={vals.orchFullTitle} aria-label={vals.orchFullTitle} aria-pressed={!!vals.orchFull}
              style={{ font: "inherit", background: "transparent", border: "0", padding: "0", margin: "0", display: "flex", alignItems: "center", color: "var(--color-neutral-500)", cursor: "pointer" }}>
              <i className={`ph ${vals.orchFullIcon}`} style={{ fontSize: "15px" }}></i>
            </button>
            <i className="ph ph-x hv6" onClick={vals.closeOrch} style={{ fontSize: "15px", color: "var(--color-neutral-500)", cursor: "pointer" }}></i>
          </div>
        </div>
        <div style={{ fontSize: "15px", lineHeight: "1.35", marginTop: "16px" }}>
          {vals.orchTitle}
        </div>
        <div style={{ fontSize: "11px", color: "var(--color-neutral-500)", marginTop: "4px" }}>
          {vals.orchStatus}
        </div>
        {/* The four agents a task runs through, ticking in turn — the design's dock. Hidden
            where the dock is a conversation, which reports its own route per reply. */}
        <div style={{ display: vals.orchStepsShow, flexDirection: "column", gap: "0", marginTop: "18px" }}>
          {(vals.orchSteps || []).map((st, $index) => (
            <React.Fragment key={$index}>
              <div style={{ display: "grid", gridTemplateColumns: "16px 1fr", gap: "10px", padding: "9px 0", borderTop: "1px solid var(--color-divider)" }}>
                <i className={`ph ${st.icon}`} style={{ fontSize: "13px", color: st.dot, marginTop: "2px" }}></i>
                <div style={{ display: "flex", flexDirection: "column", gap: "3px" }}>
                  <span style={{ fontSize: "10.5px", padding: "1px 6px", borderRadius: "4px", background: "var(--color-accent-900)", color: "var(--color-accent-300)", alignSelf: "flex-start" }}>
                    {st.a}
                  </span>
                  <span style={{ fontSize: "11.5px", lineHeight: "1.5", color: st.fg }}>
                    {st.t}
                  </span>
                </div>
              </div>
            </React.Fragment>
          ))}
        </div>
        {/* Hoist / edit a building — the real form, as a dock flow (HoistBuildingCard.jsx). */}
        {vals.bcOpen ? <HoistBuildingCard vals={vals} /> : null}
        {/* Hoist a vendor — one question at a time (VendorHoistChat.jsx, logic/vendorHoist.js). */}
        {vals.fVhoist ? <VendorHoistChat vals={vals} /> : null}
        {vals.fUpdate ? (
          <>
            <div style={{ marginTop: "16px", padding: "12px", borderRadius: "9px", background: "var(--color-bg)", border: "1px solid var(--color-accent)" }}>
              <div style={{ fontSize: "9.5px", letterSpacing: "0.12em", textTransform: "uppercase", color: "var(--color-accent)" }}>
                {"Update the graph"}
              </div>
              {vals.ug.asking ? (
                <>
                  <div style={{ fontSize: "12px", lineHeight: "1.45", marginTop: "8px" }}>
                    {"What do you want to change?"}
                  </div>
                  <div style={{ fontSize: "10.5px", color: "var(--color-neutral-500)", lineHeight: "1.45", marginTop: "4px" }}>
                    {"Remove a record, replace a document with a newer one, or correct a value. Say it plainly."}
                  </div>
                  <textarea className="input" value={vals.ug.text} onChange={vals.ug.setText} rows="3" placeholder="Replace the EICR for AN Other House with the new one" style={{ width: "100%", boxSizing: "border-box", fontSize: "11.5px", lineHeight: "1.5", padding: "7px 8px", borderRadius: "6px", border: "1px solid var(--color-divider)", background: "var(--color-surface)", color: "var(--color-text)", fontFamily: "var(--font-body)", outline: "none", resize: "vertical", marginTop: "9px" }}></textarea>
                  <div style={{ display: "flex", flexDirection: "column", gap: "4px", marginTop: "8px" }}>
                    {(vals.ug.examples || []).map((e, $index) => (
                      <React.Fragment key={$index}>
                        <div className="hv4" onClick={e.pick} style={{ fontSize: "11px", padding: "6px 9px", borderRadius: "6px", border: "1px solid var(--color-divider)", color: "var(--color-neutral-400)", cursor: "pointer", lineHeight: "1.4" }}>
                          {e.label}
                        </div>
                      </React.Fragment>
                    ))}
                  </div>
                  <div style={{ display: "flex", gap: "6px", marginTop: "11px" }}>
                    <div className="hv7" onClick={vals.ug.parse} style={{ flex: "1", textAlign: "center", fontSize: "11.5px", padding: "6px", borderRadius: "7px", background: "var(--color-accent)", color: "var(--accent-ink)", cursor: "pointer" }}>
                      {"Work out what that means"}
                    </div>
                    <div className="hv11" onClick={vals.fCancel} style={{ fontSize: "11.5px", padding: "6px 10px", borderRadius: "7px", border: "1px solid var(--color-divider)", color: "var(--color-neutral-500)", cursor: "pointer" }}>
                      {"Cancel"}
                    </div>
                  </div>
                </>
              ) : null}
              {vals.ug.confirming ? (
                <>
                  <div style={{ fontSize: "11px", color: "var(--color-neutral-500)", lineHeight: "1.45", marginTop: "8px" }}>
                    {"You asked"}
                  </div>
                  <div style={{ fontSize: "11.5px", lineHeight: "1.5", marginTop: "3px", padding: "8px 10px", borderRadius: "7px", background: "var(--color-surface)" }}>
                    {"“"}{vals.ug.text}{"”"}
                  </div>
                  <div style={{ fontSize: "11px", color: "var(--color-neutral-500)", marginTop: "11px" }}>
                    {"Read as"}
                  </div>
                  <div style={{ display: "flex", flexDirection: "column", gap: "5px", marginTop: "6px" }}>
                    {(vals.ug.plan || []).map((p, $index) => (
                      <React.Fragment key={$index}>
                        <div style={{ display: "grid", gridTemplateColumns: "auto minmax(0,1fr)", gap: "8px", alignItems: "baseline", padding: "7px 10px", borderRadius: "7px", background: "var(--color-surface)" }}>
                          <span style={{ fontFamily: "ui-monospace,monospace", fontSize: "9.5px", padding: "2px 6px", borderRadius: "4px", background: p.tagBg, color: p.tagFg, whiteSpace: "nowrap" }}>
                            {p.tag}
                          </span>
                          <div style={{ minWidth: "0" }}>
                            <div style={{ fontSize: "11.5px", lineHeight: "1.4" }}>
                              {p.what}
                            </div>
                            <div style={{ fontFamily: "ui-monospace,monospace", fontSize: "10px", color: "var(--color-neutral-500)", marginTop: "2px" }}>
                              {p.where}
                            </div>
                          </div>
                        </div>
                      </React.Fragment>
                    ))}
                  </div>
                  <div style={{ display: "flex", alignItems: "center", gap: "9px", marginTop: "11px", padding: "9px 10px", borderRadius: "7px", border: "2px solid var(--marker)", background: "var(--marker-tint)" }}>
                    <i className="ph ph-file-text" style={{ fontSize: "15px", color: "var(--color-text)", flexShrink: "0" }}></i>
                    <div style={{ minWidth: "0", flex: "1" }}>
                      <div style={{ fontSize: "11.5px", overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                        {vals.ug.docName}
                      </div>
                      <div style={{ fontFamily: "ui-monospace,monospace", fontSize: "10px", color: "var(--color-neutral-300)", marginTop: "2px", overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                        {vals.ug.docMeta}
                      </div>
                    </div>
                    <span onClick={vals.ug.viewDoc} style={{ fontSize: "10.5px", color: "var(--color-text)", cursor: "pointer", whiteSpace: "nowrap", textDecoration: "underline" }}>
                      {"View"}
                    </span>
                  </div>
                  <div style={{ fontSize: "10.5px", color: "var(--color-neutral-500)", lineHeight: "1.45", marginTop: "9px" }}>
                    {vals.ug.consequence}
                  </div>
                  <div style={{ display: "flex", gap: "6px", marginTop: "11px" }}>
                    <div className="hv7" onClick={vals.ug.apply} style={{ flex: "1", textAlign: "center", fontSize: "11.5px", padding: "6px", borderRadius: "7px", background: "var(--color-accent)", color: "var(--accent-ink)", cursor: "pointer" }}>
                      {"Apply to the graph"}
                    </div>
                    <div className="hv4" onClick={vals.ug.back} style={{ fontSize: "11.5px", padding: "6px 10px", borderRadius: "7px", border: "1px solid var(--color-divider)", color: "var(--color-neutral-400)", cursor: "pointer" }}>
                      {"Reword"}
                    </div>
                    <div className="hv11" onClick={vals.fCancel} style={{ fontSize: "11.5px", padding: "6px 10px", borderRadius: "7px", border: "1px solid var(--color-divider)", color: "var(--color-neutral-500)", cursor: "pointer" }}>
                      {"Cancel"}
                    </div>
                  </div>
                </>
              ) : null}
            </div>
          </>
        ) : null}
        {vals.fIngest ? (
          <>
            <div style={{ marginTop: "16px", padding: "12px", borderRadius: "9px", background: "var(--color-bg)", border: "1px solid var(--color-accent)" }}>
              <div style={{ fontSize: "9.5px", letterSpacing: "0.12em", textTransform: "uppercase", color: "var(--color-accent)" }}>
                {"Ingest documents"}
              </div>
              {vals.iExpect ? (
                <div style={{ fontSize: "12px", color: "var(--color-text)", lineHeight: "1.45", marginTop: "8px" }}>
                  {"Upload the "}<strong style={{ fontWeight: 600 }}>{vals.iExpect}</strong>{" — required here and not on record."}
                </div>
              ) : null}
              <div style={{ display: "flex", flexDirection: "column", gap: "3px", marginTop: "10px" }}>
                <span style={{ fontSize: "9.5px", letterSpacing: "0.1em", textTransform: "uppercase", color: "var(--color-neutral-500)" }}>
                  {"Which building"}
                </span>
                <select className="input" value={vals.iBuilding} onChange={vals.setIBuilding} style={{ width: "100%", boxSizing: "border-box", fontSize: "11.5px", padding: "6px 8px", borderRadius: "6px", border: "1px solid var(--color-divider)", background: "var(--color-surface)", color: "var(--color-text)", fontFamily: "var(--font-body)", outline: "none" }}>
                  {/* A real blank choice — without one, the browser shows the first building
                      selected the moment the list has options, whether or not one was
                      actually picked, and "Start ingestion" would then refuse against a
                      dropdown that looks filled in. */}
                  <option value="" disabled>{"Choose a building…"}</option>
                  {(vals.iBuildingOpts || []).map((o, $index) => (
                    <React.Fragment key={$index}>
                      <option value={o}>
                        {o}
                      </option>
                    </React.Fragment>
                  ))}
                </select>
              </div>
              <div style={{ fontSize: "10.5px", color: "var(--color-neutral-500)", lineHeight: "1.45", marginTop: "10px" }}>
                {"Everything ingested carries that building's ID as a foreign key. Certificates, contracts, asset registers, meter data or invoices — the orchestrator routes each file by type."}
              </div>
              <label className="hv13" style={{ display: "flex", alignItems: "center", gap: "7px", marginTop: "10px", padding: "8px 10px", borderRadius: "7px", border: "1px dashed var(--color-divider)", cursor: "pointer" }}>
                <i className="ph ph-file-arrow-up" style={{ fontSize: "13px", color: "var(--color-accent)", flexShrink: "0" }}></i>
                <span style={{ fontSize: "11px", color: "var(--color-neutral-400)" }}>
                  {vals.orchFileCount ? vals.orchFileCount + (vals.orchFileCount === 1 ? " document attached — add another…" : " documents attached — add another…") : "Attach documents…"}
                </span>
                <input type="file" multiple accept=".pdf,.doc,.docx,.csv,.xls,.xlsx,image/*" onChange={vals.orchPickFiles} style={{ display: "none" }} />
              </label>
              {/* The staged files themselves show once, in the composer's tray below — this
                  card and the composer share one list, so showing it twice on screen at
                  once would just be the same files rendered in two places. */}
              {vals.iHint ? (
                <div style={{ fontSize: "10px", color: "var(--color-neutral-500)", lineHeight: "1.4", marginTop: "8px" }}>{vals.iHint}</div>
              ) : null}
              <div style={{ display: "flex", gap: "6px", marginTop: "11px" }}>
                <div className="hv7" onClick={vals.iRun} style={{ flex: "1", textAlign: "center", fontSize: "11.5px", padding: "6px", borderRadius: "7px", background: "var(--color-accent)", color: "var(--accent-ink)", cursor: vals.iCanRun ? "pointer" : "default", opacity: vals.iCanRun ? "1" : "0.5" }}>
                  {"Start ingestion"}
                </div>
                <div className="hv11" onClick={vals.fCancel} style={{ fontSize: "11.5px", padding: "6px 10px", borderRadius: "7px", border: "1px solid var(--color-divider)", color: "var(--color-neutral-500)", cursor: "pointer" }}>
                  {"Cancel"}
                </div>
              </div>
            </div>
          </>
        ) : null}
        {vals.fInputs ? (
          <>
            <div style={{ marginTop: "16px", padding: "12px", borderRadius: "9px", background: "var(--color-bg)", border: "1px solid var(--color-accent)" }}>
              <div style={{ fontSize: "9.5px", letterSpacing: "0.12em", textTransform: "uppercase", color: "var(--color-accent)" }}>
                {vals.fiTitle}
              </div>
              <div style={{ fontSize: "10.5px", color: "var(--color-neutral-500)", lineHeight: "1.45", marginTop: "6px" }}>
                {"The graph holds everything except the following. Supply these and the orchestrator drafts the communication."}
              </div>
              <div style={{ display: "flex", flexDirection: "column", gap: "7px", marginTop: "10px" }}>
                {(vals.fiFields || []).map((f, $index) => (
                  <React.Fragment key={$index}>
                    <div style={{ display: "flex", flexDirection: "column", gap: "3px" }}>
                      <span style={{ fontSize: "9.5px", letterSpacing: "0.1em", textTransform: "uppercase", color: "var(--color-neutral-500)" }}>
                        {f.label}
                      </span>
                      <input className="input" type={f.inputType} value={f.value} onChange={f.set} placeholder={f.ph} style={{ display: f.isText, width: "100%", boxSizing: "border-box", fontSize: "11.5px", padding: "6px 8px", borderRadius: "6px", border: "1px solid var(--color-divider)", background: "var(--color-surface)", color: "var(--color-text)", fontFamily: "var(--font-body)", outline: "none" }} />
                      <select className="input" value={f.value} onChange={f.set} style={{ display: f.isSelect, width: "100%", boxSizing: "border-box", fontSize: "11.5px", padding: "6px 8px", borderRadius: "6px", border: "1px solid var(--color-divider)", background: "var(--color-surface)", color: "var(--color-text)", fontFamily: "var(--font-body)", outline: "none" }}>
                        {(f.options || []).map((o, $index) => (
                          <React.Fragment key={$index}>
                            <option value={o}>
                              {o}
                            </option>
                          </React.Fragment>
                        ))}
                      </select>
                    </div>
                  </React.Fragment>
                ))}
              </div>
              <div style={{ display: "flex", gap: "6px", marginTop: "11px" }}>
                <div className="hv7" onClick={vals.fiContinue} style={{ flex: "1", textAlign: "center", fontSize: "11.5px", padding: "6px", borderRadius: "7px", background: "var(--color-accent)", color: "var(--accent-ink)", cursor: "pointer" }}>
                  {"Draft communication"}
                </div>
                <div className="hv11" onClick={vals.fCancel} style={{ fontSize: "11.5px", padding: "6px 10px", borderRadius: "7px", border: "1px solid var(--color-divider)", color: "var(--color-neutral-500)", cursor: "pointer" }}>
                  {"Cancel"}
                </div>
              </div>
            </div>
          </>
        ) : null}
        {vals.fBooking ? (
          <>
            <div style={{ marginTop: "16px", padding: "12px", borderRadius: "9px", background: "var(--color-bg)", border: "1px solid var(--color-accent)" }}>
              <div style={{ fontSize: "9.5px", letterSpacing: "0.12em", textTransform: "uppercase", color: "var(--color-accent)" }}>
                {"Booking request · draft"}
              </div>
              <div style={{ display: "flex", flexDirection: "column", gap: "8px", marginTop: "10px" }}>
                <div style={{ display: "flex", flexDirection: "column", gap: "3px" }}>
                  <span style={{ fontSize: "9.5px", letterSpacing: "0.1em", textTransform: "uppercase", color: "var(--color-neutral-500)" }}>
                    {"Vendor"}
                  </span>
                  <span style={{ fontSize: "12px" }}>
                    {vals.bk.vendor}
                  </span>
                  <span style={{ fontSize: "10px", color: "var(--color-neutral-500)", lineHeight: "1.4" }}>
                    {vals.bk.vendorMeta}
                  </span>
                </div>
                <div style={{ display: "flex", flexDirection: "column", gap: "3px" }}>
                  <span style={{ fontSize: "9.5px", letterSpacing: "0.1em", textTransform: "uppercase", color: "var(--color-neutral-500)" }}>
                    {"Scope"}
                  </span>
                  <span style={{ fontSize: "11.5px", lineHeight: "1.45" }}>
                    {vals.bk.scope}
                  </span>
                </div>
                <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: "7px" }}>
                  <div style={{ display: "flex", flexDirection: "column", gap: "3px", minWidth: "0" }}>
                    <span style={{ fontSize: "9.5px", letterSpacing: "0.1em", textTransform: "uppercase", color: "var(--color-neutral-500)" }}>
                      {"Date"}
                    </span>
                    <input className="input" type="date" value={vals.bk.date} onChange={vals.bk.setDate} disabled={vals.bk.locked} style={{ width: "100%", boxSizing: "border-box", fontSize: "11.5px", padding: "6px 7px", borderRadius: "6px", border: "1px solid var(--color-divider)", background: "var(--color-surface)", color: "var(--color-text)", fontFamily: "var(--font-body)", outline: "none" }} />
                  </div>
                  <div style={{ display: "flex", flexDirection: "column", gap: "3px", minWidth: "0" }}>
                    <span style={{ fontSize: "9.5px", letterSpacing: "0.1em", textTransform: "uppercase", color: "var(--color-neutral-500)" }}>
                      {"Window · 24h"}
                    </span>
                    <input className="input" value={vals.bk.window} onChange={vals.bk.setWindow} disabled={vals.bk.locked} style={{ width: "100%", boxSizing: "border-box", fontSize: "11.5px", padding: "6px 7px", borderRadius: "6px", border: "1px solid var(--color-divider)", background: "var(--color-surface)", color: "var(--color-text)", fontFamily: "ui-monospace,monospace", outline: "none" }} />
                  </div>
                </div>
                <span style={{ fontSize: "10px", color: "var(--color-neutral-500)", lineHeight: "1.4" }}>
                  {vals.bk.note}
                </span>
              </div>
              <div style={{ display: "flex", gap: "6px", marginTop: "11px" }}>
                <div className="hv7" onClick={vals.bk.approve} style={{ flex: "1", textAlign: "center", fontSize: "11.5px", padding: "6px", borderRadius: "7px", background: "var(--color-accent)", color: "var(--accent-ink)", cursor: "pointer" }}>
                  {"Approve"}
                </div>
                <div className="hv4" onClick={vals.bk.edit} style={{ fontSize: "11.5px", padding: "6px 10px", borderRadius: "7px", border: "1px solid var(--color-divider)", color: "var(--color-neutral-300)", cursor: "pointer" }}>
                  {vals.bk.editLabel}
                </div>
                <div className="hv11" onClick={vals.fCancel} style={{ fontSize: "11.5px", padding: "6px 10px", borderRadius: "7px", border: "1px solid var(--color-divider)", color: "var(--color-neutral-500)", cursor: "pointer" }}>
                  {"Cancel"}
                </div>
              </div>
            </div>
          </>
        ) : null}
        {vals.fPick ? (
          <>
            <div style={{ marginTop: "16px", padding: "12px", borderRadius: "9px", background: "var(--color-bg)", border: "1px solid var(--color-accent)" }}>
              <div style={{ fontSize: "9.5px", letterSpacing: "0.12em", textTransform: "uppercase", color: "var(--color-accent)" }}>
                {"Change contractor"}
              </div>
              <div style={{ fontSize: "10.5px", color: "var(--color-neutral-500)", lineHeight: "1.45", marginTop: "7px" }}>
                {"Accredited for this asset type in the Hoist Graph:"}
              </div>
              <div style={{ display: "flex", flexDirection: "column", gap: "5px", marginTop: "9px" }}>
                {(vals.vendorPool || []).map((v, $index) => (
                  <React.Fragment key={$index}>
                    <div className="hv14" onClick={v.pick} style={{ padding: "7px 9px", borderRadius: "7px", border: "1px solid var(--color-divider)", cursor: "pointer", display: "flex", flexDirection: "column", gap: "1px" }}>
                      <span style={{ fontSize: "11.5px" }}>
                        {v.name}
                      </span>
                      <span style={{ fontSize: "10px", color: "var(--color-neutral-500)" }}>
                        {v.spec}{" · "}{v.acc}
                      </span>
                    </div>
                  </React.Fragment>
                ))}
                {vals.poolEmpty ? (
                  <>
                    <div style={{ padding: "9px", borderRadius: "7px", background: "var(--st-warn-bg)", fontSize: "10.5px", color: "var(--st-warn)", lineHeight: "1.45" }}>
                      {"No accredited contractor in the database for this asset type. Enter a new one."}
                    </div>
                  </>
                ) : null}
              </div>
              <div style={{ display: "flex", gap: "6px", marginTop: "11px" }}>
                <div className="hv15" onClick={vals.fNewVendor} style={{ flex: "1", textAlign: "center", fontSize: "11.5px", padding: "6px", borderRadius: "7px", border: "1px solid var(--color-accent)", color: "var(--color-accent)", cursor: "pointer" }}>
                  {"New contractor"}
                </div>
                <div className="hv11" onClick={vals.fCancel} style={{ fontSize: "11.5px", padding: "6px 10px", borderRadius: "7px", border: "1px solid var(--color-divider)", color: "var(--color-neutral-500)", cursor: "pointer" }}>
                  {"Cancel"}
                </div>
              </div>
            </div>
          </>
        ) : null}
        {vals.fNew ? (
          <>
            <div style={{ marginTop: "16px", padding: "12px", borderRadius: "9px", background: "var(--color-bg)", border: "1px solid var(--color-accent)" }}>
              <div style={{ fontSize: "9.5px", letterSpacing: "0.12em", textTransform: "uppercase", color: "var(--color-accent)" }}>
                {"New contractor"}
              </div>
              <div style={{ display: "flex", flexDirection: "column", gap: "7px", marginTop: "10px" }}>
                {(vals.nvFields || []).map((f, $index) => (
                  <React.Fragment key={$index}>
                    <div style={{ display: "flex", flexDirection: "column", gap: "3px" }}>
                      <span style={{ fontSize: "9.5px", letterSpacing: "0.1em", textTransform: "uppercase", color: "var(--color-neutral-500)" }}>
                        {f.label}
                      </span>
                      <input className="input" value={f.value} onChange={f.set} placeholder={f.ph} style={{ width: "100%", boxSizing: "border-box", fontSize: "11.5px", padding: "6px 8px", borderRadius: "6px", border: "1px solid var(--color-divider)", background: "var(--color-surface)", color: "var(--color-text)", fontFamily: "var(--font-body)", outline: "none" }} />
                    </div>
                  </React.Fragment>
                ))}
                <div style={{ display: "flex", flexDirection: "column", gap: "3px" }}>
                  <span style={{ fontSize: "9.5px", letterSpacing: "0.1em", textTransform: "uppercase", color: "var(--color-neutral-500)" }}>
                    {"Specialisation"}
                  </span>
                  <select className="input" value={vals.nvSpec} onChange={vals.setNvSpec} style={{ width: "100%", boxSizing: "border-box", fontSize: "11.5px", padding: "6px 8px", borderRadius: "6px", border: "1px solid var(--color-divider)", background: "var(--color-surface)", color: "var(--color-text)", fontFamily: "var(--font-body)", outline: "none" }}>
                    {(vals.specOpts || []).map((o, $index) => (
                      <React.Fragment key={$index}>
                        <option value={o}>
                          {o}
                        </option>
                      </React.Fragment>
                    ))}
                  </select>
                </div>
              </div>
              <div style={{ display: "flex", gap: "6px", marginTop: "11px" }}>
                <div className="hv7" onClick={vals.fCreateVendor} style={{ flex: "1", textAlign: "center", fontSize: "11.5px", padding: "6px", borderRadius: "7px", background: "var(--color-accent)", color: "var(--accent-ink)", cursor: "pointer" }}>
                  {"Create vendor"}
                </div>
                <div className="hv11" onClick={vals.fCancel} style={{ fontSize: "11.5px", padding: "6px 10px", borderRadius: "7px", border: "1px solid var(--color-divider)", color: "var(--color-neutral-500)", cursor: "pointer" }}>
                  {"Cancel"}
                </div>
              </div>
            </div>
          </>
        ) : null}
        {/* The email draft (components/shell/EmailComposer.jsx, 28 Oct 2026): the same card the
            chat page draws under an answer, now with real buttons and labelled fields. The send
            and every label are unchanged; the result strip below (fDone) still reports it here. */}
        {vals.fEmail ? <EmailComposer em={vals.em} onCancel={vals.fCancel} variant="dock" /> : null}
        {vals.fInvestigate ? (
          <>
            <div style={{ marginTop: "16px", display: "flex", flexDirection: "column", gap: "10px" }}>
              <div style={{ alignSelf: "flex-end", maxWidth: "92%", padding: "9px 11px", borderRadius: "10px 10px 3px 10px", background: "var(--color-text)", color: "var(--color-bg)", fontSize: "12px", lineHeight: "1.45", textWrap: "pretty" }}>
                {vals.invQuery}
              </div>
              <div style={{ maxWidth: "96%", padding: "10px 11px", borderRadius: "10px 10px 10px 3px", background: "var(--color-surface)", boxShadow: "var(--shadow-sm)" }}>
                <div style={{ display: "flex", alignItems: "center", gap: "6px", fontSize: "9.5px", letterSpacing: "0.1em", textTransform: "uppercase", color: "var(--color-accent)" }}>
                  <i className="ph ph-cpu" style={{ fontSize: "11px" }}></i>
                  <span>
                    {"Orchestrator"}
                  </span>
                </div>
                <div style={{ fontSize: "12px", lineHeight: "1.45", marginTop: "5px", textWrap: "pretty" }}>
                  {vals.invPlan}
                </div>
                <div style={{ display: "flex", flexDirection: "column", gap: "4px", marginTop: "8px" }}>
                  {(vals.invSources || []).map((r, $index) => (
                    <React.Fragment key={$index}>
                      <div style={{ display: "grid", gridTemplateColumns: "13px minmax(0,1fr) auto", gap: "7px", alignItems: "baseline", opacity: r.op }}>
                        <i className={`ph ${r.icon}`} style={{ fontSize: "11px", color: r.fg }}></i>
                        <div style={{ minWidth: "0", fontSize: "10.5px", color: "var(--color-neutral-400)", lineHeight: "1.35" }}>
                          <span style={{ fontFamily: "ui-monospace,monospace", fontSize: "10px", color: "var(--color-accent)" }}>
                            {r.tbl}
                          </span>
                          {" · "}{r.what}
                        </div>
                        <span style={{ fontFamily: "ui-monospace,monospace", fontSize: "9.5px", color: r.gap, whiteSpace: "nowrap" }}>
                          {r.n}
                        </span>
                      </div>
                    </React.Fragment>
                  ))}
                </div>
                <div style={{ display: "flex", alignItems: "center", gap: "6px", marginTop: "8px", fontSize: "10px", color: "var(--color-neutral-500)" }}>
                  <span style={{ display: vals.invLive, width: "5px", height: "5px", borderRadius: "50%", background: "var(--color-accent)", animation: "pendingBlink 1.2s ease-in-out infinite", flexShrink: "0" }}></span>
                  <span style={{ color: vals.invStatusFg }}>
                    {vals.invStatus}
                  </span>
                </div>
              </div>
              {vals.invStage1 ? (
                <>
                  <div style={{ maxWidth: "96%", padding: "10px 11px", borderRadius: "10px 10px 10px 3px", background: "var(--color-surface)", boxShadow: "var(--shadow-sm)", animation: "fadeUp 0.25s ease both" }}>
                    <div style={{ display: "flex", alignItems: "center", gap: "6px", fontSize: "9.5px", letterSpacing: "0.1em", textTransform: "uppercase", color: "var(--color-neutral-500)" }}>
                      <i className="ph ph-database" style={{ fontSize: "11px" }}></i>
                      <span>
                        {"Worker · evidence"}
                      </span>
                    </div>
                    <div style={{ display: "flex", flexDirection: "column", gap: "6px", marginTop: "7px" }}>
                      {(vals.invFindings || []).map((f, $index) => (
                        <React.Fragment key={$index}>
                          <div style={{ padding: "7px 9px", borderRadius: "7px", background: "var(--color-bg)" }}>
                            <div style={{ fontSize: "11.5px", lineHeight: "1.45", textWrap: "pretty" }}>
                              {f.t}
                            </div>
                            <div style={{ display: "flex", alignItems: "center", gap: "6px", marginTop: "4px", flexWrap: "wrap" }}>
                              <span style={{ fontFamily: "ui-monospace,monospace", fontSize: "9.5px", color: "var(--color-neutral-500)" }}>
                                {f.src}
                              </span>
                              <span style={{ display: f.gapShow, fontFamily: "ui-monospace,monospace", fontSize: "9px", padding: "1px 5px", borderRadius: "4px", background: "var(--st-risk-bg)", color: "var(--st-risk)" }}>
                                {f.chip || "missing record"}
                              </span>
                              <span style={{ flex: "1" }}></span>
                              <span style={{ fontFamily: "ui-monospace,monospace", fontSize: "9.5px", color: f.confFg }}>
                                {f.conf}
                              </span>
                            </div>
                          </div>
                        </React.Fragment>
                      ))}
                    </div>
                  </div>
                </>
              ) : null}
              {vals.invStage2 ? (
                <>
                  <div style={{ maxWidth: "96%", padding: "10px 11px", borderRadius: "10px 10px 10px 3px", background: "var(--color-accent-900)", animation: "fadeUp 0.25s ease both" }}>
                    <div style={{ display: "flex", alignItems: "center", gap: "6px", fontSize: "9.5px", letterSpacing: "0.1em", textTransform: "uppercase", color: "var(--color-accent)" }}>
                      <i className="ph ph-cpu" style={{ fontSize: "11px" }}></i>
                      <span>
                        {"Orchestrator"}
                      </span>
                    </div>
                    <div style={{ fontSize: "12px", lineHeight: "1.45", marginTop: "5px", textWrap: "pretty" }}>
                      {vals.inv.cause}
                    </div>
                    <div style={{ fontFamily: "ui-monospace,monospace", fontSize: "10px", color: "var(--color-neutral-400)", marginTop: "6px" }}>
                      {vals.inv.costLine}
                    </div>
                    <div style={{ display: vals.invEscShow, marginTop: "8px", padding: "7px 9px", borderRadius: "7px", background: "var(--st-warn-bg)", gap: "7px", alignItems: "flex-start" }}>
                      <i className="ph ph-warning" style={{ fontSize: "12px", color: "var(--st-warn)", marginTop: "1px", flexShrink: "0" }}></i>
                      <span style={{ fontSize: "10.5px", lineHeight: "1.45", color: "var(--color-text)" }}>
                        {vals.invEscText}
                      </span>
                    </div>
                  </div>
                </>
              ) : null}
              {vals.invStage3 ? (
                <>
                  <div style={{ maxWidth: "96%", padding: "10px 11px", borderRadius: "10px 10px 10px 3px", background: "var(--color-surface)", boxShadow: "var(--shadow-sm)", animation: "fadeUp 0.25s ease both" }}>
                    <div style={{ display: "flex", alignItems: "center", gap: "6px", fontSize: "9.5px", letterSpacing: "0.1em", textTransform: "uppercase", color: "var(--color-accent)" }}>
                      <i className="ph ph-cpu" style={{ fontSize: "11px" }}></i>
                      <span>
                        {"Orchestrator"}
                      </span>
                    </div>
                    <div style={{ fontSize: "12px", lineHeight: "1.45", marginTop: "5px", textWrap: "pretty" }}>
                      {vals.invAskMsg}
                    </div>
                    <div style={{ display: "flex", flexDirection: "column", gap: "5px", marginTop: "8px" }}>
                      {(vals.invActions || []).map((a, $index) => (
                        <React.Fragment key={$index}>
                          <div className="hv13" role="button" tabIndex={a.cursor === "default" ? -1 : 0} onClick={a.click} onKeyDown={(e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); a.click(); } }} style={{ display: "grid", gridTemplateColumns: "15px minmax(0,1fr)", gap: "8px", alignItems: "start", padding: "7px 9px", borderRadius: "7px", border: `1px solid ${a.edge}`, background: "var(--color-bg)", cursor: a.cursor || "pointer", opacity: a.op }}>
                            <i className={`ph ${a.icon}`} style={{ fontSize: "13px", color: a.fg, marginTop: "1px" }}></i>
                            <div style={{ minWidth: "0" }}>
                              <div style={{ fontSize: "11.5px", lineHeight: "1.3" }}>
                                {a.l}
                              </div>
                              <div style={{ fontSize: "10px", color: "var(--color-neutral-500)", marginTop: "2px", lineHeight: "1.4" }}>
                                {a.s}
                              </div>
                            </div>
                          </div>
                        </React.Fragment>
                      ))}
                    </div>
                    <div style={{ display: "flex", gap: "6px", marginTop: "9px", flexWrap: "wrap" }}>
                      <div className="hv7" onClick={vals.invApproveAll} style={{ display: vals.invApproveShow || "block", fontSize: "11px", padding: "5px 10px", borderRadius: "7px", background: "var(--color-accent)", color: "var(--accent-ink)", cursor: "pointer" }}>
                        {"Approve all"}
                      </div>
                      <div className="hv16" onClick={vals.fCancel} style={{ fontSize: "11px", padding: "5px 10px", borderRadius: "7px", border: "1px solid var(--color-divider)", color: "var(--color-neutral-500)", cursor: "pointer" }}>
                        {"Not now"}
                      </div>
                    </div>
                  </div>
                </>
              ) : null}
              {(vals.invReplies || []).map((m, $index) => (
                <React.Fragment key={$index}>
                  {m.you ? (
                    <div style={{ alignSelf: "flex-end", maxWidth: "92%", padding: "8px 11px", borderRadius: "10px 10px 3px 10px", background: "var(--color-text)", color: "var(--color-bg)", fontSize: "11.5px", lineHeight: "1.4", animation: "fadeUp 0.2s ease both" }}>
                      {m.you}
                    </div>
                  ) : null}
                  <div style={{ maxWidth: "96%", padding: "8px 11px", borderRadius: "10px 10px 10px 3px", background: "var(--color-surface)", boxShadow: "var(--shadow-sm)", fontSize: "11.5px", lineHeight: "1.45", animation: "fadeUp 0.25s ease both", textWrap: "pretty" }}>
                    <span style={{ fontFamily: "ui-monospace,monospace", fontSize: "9.5px", color: "var(--color-accent)" }}>
                      {m.tag !== undefined ? m.tag : "queued · "}
                    </span>
                    {(m.lines || []).map((l, $i) => (
                      <div key={$i} style={{ marginTop: $i ? "5px" : "2px" }}>
                        <span style={{ fontFamily: "ui-monospace,monospace", fontSize: "9.5px", color: "var(--color-neutral-500)" }}>
                          {l.label + " · "}
                        </span>
                        {l.text}
                      </div>
                    ))}
                    {m.lines && m.lines.length && m.bot ? (
                      <div style={{ marginTop: "6px", fontWeight: "500" }}>{m.bot}</div>
                    ) : m.bot}
                    {m.note ? (
                      <div style={{ marginTop: "5px", fontSize: "10.5px", color: "var(--st-warn)" }}>{m.note}</div>
                    ) : null}
                  </div>
                </React.Fragment>
              ))}
            </div>
          </>
        ) : null}
        {vals.fValue ? (
          <>
            <div style={{ marginTop: "16px", padding: "12px", borderRadius: "9px", background: "var(--color-bg)", border: "1px solid var(--color-accent)" }}>
              <div style={{ fontSize: "9.5px", letterSpacing: "0.12em", textTransform: "uppercase", color: "var(--color-accent)" }}>
                {vals.pvTitle + " ledger"}
              </div>
              <div style={{ display: "flex", alignItems: "baseline", gap: "6px", marginTop: "8px" }}>
                <span style={{ fontSize: "22px", lineHeight: "1", color: "var(--st-ok)" }}>
                  {vals.pvTotal}
                </span>
                <span style={{ fontSize: "10.5px", color: "var(--color-neutral-500)" }}>
                  {"saved to date"}
                </span>
              </div>
              <div style={{ fontSize: "11px", color: "var(--color-neutral-400)", lineHeight: "1.5", marginTop: "6px" }}>
                {"A line counts only when a cost was detected, you approved an action, and the cost afterwards is measured or fixed by contract. Lines marked "}
                <span style={{ color: "var(--color-accent)" }}>
                  {"est."}
                </span>
                {" rest on a model; detection alone earns nothing."}
              </div>
              <div style={{ display: "flex", flexDirection: "column", gap: "10px", marginTop: "12px", maxHeight: "420px", overflowY: "auto" }}>
                {(vals.pvLedger || []).map((m, $index) => (
                  <React.Fragment key={$index}>
                    <div>
                      <div style={{ display: "flex", alignItems: "baseline", gap: "8px", paddingBottom: "5px", borderBottom: "1px solid var(--color-divider)" }}>
                        <span style={{ fontSize: "12px", flex: "1" }}>
                          {m.mod}
                        </span>
                        <span style={{ fontFamily: "ui-monospace,monospace", fontSize: "10px", color: "var(--color-neutral-500)" }}>
                          {m.detected}{" detected"}
                        </span>
                        <span style={{ fontFamily: "ui-monospace,monospace", fontSize: "11.5px", color: "var(--st-ok)" }}>
                          {m.saved}
                        </span>
                      </div>
                      <div style={{ display: "flex", flexDirection: "column", gap: "6px", marginTop: "6px" }}>
                        {(m.items || []).map((i, $index) => (
                          <React.Fragment key={$index}>
                            <div style={{ fontSize: "10.5px", lineHeight: "1.45" }}>
                              <div style={{ display: "flex", alignItems: "baseline", gap: "6px" }}>
                                <span style={{ flex: "1", minWidth: "0" }}>
                                  {i.what}
                                </span>
                                <span style={{ fontFamily: "ui-monospace,monospace", color: "var(--st-ok)", whiteSpace: "nowrap" }}>
                                  {i.saved}
                                </span>
                              </div>
                              <div style={{ color: "var(--color-neutral-500)" }}>
                                {i.action}{" · detected "}{i.detected}{" · "}{i.basis}{" "}
                                <span style={{ color: "var(--color-accent)", display: i.estShow }}>
                                  {i.est}
                                </span>
                              </div>
                            </div>
                          </React.Fragment>
                        ))}
                      </div>
                    </div>
                  </React.Fragment>
                ))}
              </div>
              <div style={{ display: "flex", gap: "6px", marginTop: "11px" }}>
                <div className="hv7" onClick={vals.fCancel} style={{ flex: "1", textAlign: "center", fontSize: "11.5px", padding: "6px", borderRadius: "7px", background: "var(--color-accent)", color: "var(--accent-ink)", cursor: "pointer" }}>
                  {"Done"}
                </div>
              </div>
            </div>
          </>
        ) : null}
        {/* What a flow left behind. A send that did not go ("Not sent", "Not confirmed") or went
            only part of the way (a dry run, a handoff) is no longer drawn with the green tick of a
            delivered one: renderVals' fDoneTone picks the colour (28 Oct 2026). */}
        {vals.fDone ? (
          <>
            <div role="status" style={{ marginTop: "16px", padding: "11px 12px", borderRadius: "9px", background: vals.fDoneTone === "ok" || !vals.fDoneTone ? "var(--st-ok-bg)" : vals.fDoneTone === "risk" ? "var(--st-risk-bg)" : "var(--st-warn-bg)", display: "flex", gap: "9px", alignItems: "flex-start" }}>
              <i className={`ph ${vals.fDoneTone === "risk" ? "ph-warning-circle" : vals.fDoneTone === "warn" ? "ph-info" : "ph-check-circle"}`} aria-hidden="true" style={{ fontSize: "14px", color: vals.fDoneTone === "risk" ? "var(--st-risk)" : vals.fDoneTone === "warn" ? "var(--st-warn)" : "var(--st-ok)", marginTop: "1px" }}></i>
              <span style={{ fontSize: "11px", lineHeight: "1.5", color: "var(--color-text)" }}>
                {vals.fDoneText}
              </span>
            </div>
          </>
        ) : null}
        {vals.orchChatShow ? (
          <>
            <div style={{ display: "flex", alignItems: "center", gap: "8px", marginTop: "18px" }}>
              <span style={{ fontSize: "10.5px", letterSpacing: "0.11em", textTransform: "uppercase", color: "var(--color-neutral-500)", flex: "1" }}>
                {"Conversation"}
              </span>
              <span className="hv11" onClick={vals.orchChatReset} style={{ fontSize: "10.5px", color: "var(--color-accent)", cursor: "pointer" }}>
                {"New thread"}
              </span>
            </div>
            <div style={{ display: "flex", flexDirection: "column", gap: "8px", marginTop: "10px" }}>
              {(vals.orchChat || []).map((m) => (
                <React.Fragment key={m.key}><AnswerKey.Provider value={vals.chatSessionId ? vals.chatSessionId + ":" + m.key : ""}>
                  {m.isYou ? (
                    <div style={{ alignSelf: m.editing ? "stretch" : "flex-end", maxWidth: m.editing ? "100%" : "92%", display: "flex", flexDirection: "column", alignItems: m.editing ? "stretch" : "flex-end", gap: "3px" }}>
                      {/* Editing happens in place: the bubble becomes a box with the
                          question, and re-running replaces the answer below it. */}
                      {m.editing ? (
                        <div style={{ border: "1px solid var(--color-accent)", borderRadius: "10px", background: "var(--color-bg)", padding: "10px 11px" }}>
                          <textarea className="input" value={vals.ccEditText} onChange={vals.ccEditSet} onKeyDown={vals.ccEditKey} rows="2" autoFocus style={{ width: "100%", boxSizing: "border-box", fontSize: "11.5px", lineHeight: "1.5", padding: "0", border: "none", background: "transparent", color: "var(--color-text)", fontFamily: "var(--font-body)", outline: "none", resize: "vertical" }}></textarea>
                          <div style={{ display: "flex", alignItems: "center", gap: "8px", marginTop: "10px" }}>
                            <span style={{ flex: "1", minWidth: "0", fontSize: "10px", color: "var(--color-neutral-500)" }}>
                              {"Runs as a new question at the end; this answer stays."}
                            </span>
                            <span className="hv11" onClick={vals.ccEditCancel} style={{ fontSize: "11px", color: "var(--color-neutral-500)", cursor: "pointer", whiteSpace: "nowrap" }}>
                              {"Cancel"}
                            </span>
                            <span className="hv7" onClick={vals.ccEditRun} style={{ fontSize: "11px", padding: "5px 11px", borderRadius: "7px", background: "var(--color-text)", color: "var(--color-bg)", cursor: "pointer", whiteSpace: "nowrap" }}>
                              {"Run again"}
                            </span>
                          </div>
                        </div>
                      ) : null}
                      <div style={{ display: m.bubbleShow, padding: "8px 11px", borderRadius: "10px 10px 3px 10px", background: "var(--color-text)", color: "var(--color-bg)", fontSize: "11.5px", lineHeight: "1.45", whiteSpace: "pre-wrap", animation: "fadeUp 0.2s ease both" }}>
                        {m.text}
                        <div style={{ display: m.filesShow, fontFamily: "ui-monospace,monospace", fontSize: "9.5px", opacity: "0.7", marginTop: "5px" }}>
                          {m.fileNames}
                        </div>
                      </div>
                      <span className="hv11" onClick={m.edit} title="Edit this question and ask again" style={{ display: m.editShow, alignItems: "center", gap: "4px", fontSize: "10px", color: "var(--color-neutral-500)", cursor: "pointer" }}>
                        <i className="ph ph-pencil-simple" style={{ fontSize: "10px" }}></i>
                        {"Edit"}
                      </span>
                    </div>
                  ) : (
                    <div data-dock-turn={rail && m.traceShow === "inline-flex" ? m.key : undefined} style={{ maxWidth: "96%", minWidth: "0", padding: "9px 11px", borderRadius: "10px 10px 10px 3px", background: m.bg, color: m.fg, boxShadow: "var(--shadow-sm)", fontSize: "11.5px", lineHeight: "1.5", textWrap: "pretty", animation: m.enter }}>
                      {/* Full screen, an answer can send its own run to the rail, as on the Chat page. */}
                      {rail ? (
                        <div style={{ display: m.traceShow === "inline-flex" ? "flex" : "none", justifyContent: "flex-end", marginBottom: "6px" }}>
                          <button type="button" className={m.traceSelected ? "rt-pick is-on" : "rt-pick"} style={{ display: "inline-flex" }} onClick={m.selectTrace}>
                            <i className="ph ph-path" style={{ fontSize: "10.5px" }}></i>
                            {m.traceSelected ? "In the trace" : "Show the run"}
                          </button>
                        </div>
                      ) : null}
                      {m.rich
                        ? <ComplianceAnswer rich={m.rich} ms={m.ms} open={m.stepsOpen} onToggle={m.toggleSteps} fallbackText={m.text} view={m.view} viewTail={m.viewTail} />
                        : m.isNote
                          ? <div style={{ display: "grid", gridTemplateColumns: "13px minmax(0,1fr)", gap: "7px", alignItems: "start" }}>
                              <i className={`ph ${m.error ? "ph-warning-circle" : "ph-check-circle"}`} style={{ fontSize: "12px", color: m.error ? "var(--st-risk)" : "var(--st-ok)", marginTop: "2px" }}></i>
                              <span>{m.text}</span>
                            </div>
                          : (m.choices || []).length
                            ? <ChoiceCards intro={m.choiceIntro} cards={m.choices} compact />
                            : m.view ? <LazyOpenUIAnswer text={m.view} tail={m.viewTail} fallbackText={m.text} /> : <AnyAnswer text={m.text} />}
                      {/* A failed answer: the server's message, small, and Retry (17 Nov 2026). */}
                      {m.errorDetail ? <div style={{ fontSize: "10px", color: "var(--color-neutral-400)", marginTop: "5px", fontFamily: "ui-monospace,monospace" }}>{"Details: " + m.errorDetail}</div> : null}
                      {m.retryShow ? (
                        <button type="button" className="hv13" onClick={m.retry} style={{ font: "inherit", display: "inline-flex", alignItems: "center", gap: "5px", marginTop: "8px", fontSize: "11px", padding: "4px 10px", borderRadius: "6px", border: "1px solid var(--color-divider)", background: "var(--color-surface)", color: "var(--color-text)", cursor: "pointer" }}>
                          <i className="ph ph-arrow-clockwise" aria-hidden="true"></i>{"Retry"}
                        </button>
                      ) : null}
                      <div style={{ display: m.interruptShow, fontSize: "10px", color: "var(--color-accent)", marginTop: "6px" }}>
                        {"Paused for approval before finishing."}
                      </div>
                      {/* A turn stopped, or cut off, after its answer had begun: what arrived is
                          shown above, and this says it is not the whole answer. */}
                      <div style={{ display: m.stoppedShow, fontSize: "10px", color: "var(--color-neutral-500)", marginTop: "6px" }}>
                        {m.stopNote}
                      </div>
                      <div style={{ display: m.toolsShow, fontFamily: "ui-monospace,monospace", fontSize: "9.5px", color: "var(--color-neutral-500)", marginTop: "7px", paddingTop: "6px", borderTop: "1px solid var(--color-divider)" }}>
                        {m.tools}
                      </div>
                      {/* The finished answer is being laid out (answer_view on its socket): a quiet
                          last line, under everything, so nothing above it moves when it comes or
                          goes (styles/answer.css). */}
                      {m.layingOut ? <div className="ans-laying is-line" role="status">{"Laying out…"}</div> : null}
                    </div>
                  )}
                </AnswerKey.Provider></React.Fragment>
              ))}
              {vals.orchBusy ? (
                <div style={{ maxWidth: "96%", minWidth: "0", padding: "9px 11px", borderRadius: "10px 10px 10px 3px", background: "var(--color-surface)", boxShadow: "var(--shadow-sm)", display: "flex", flexDirection: "column", gap: "9px" }}>
                  {/* Painted from the stream: the steps and the answer's zones appear as
                      the orchestrator produces them, not all at once at the end. */}
                  <div style={{ display: vals.orchLiveShow }}>
                    <ComplianceAnswer rich={vals.orchLiveRich} open={true} onToggle={() => {}} live />
                  </div>
                  <div style={{ display: "flex", alignItems: "center", gap: "7px" }}>
                  <i className="ph ph-circle-notch" style={{ fontSize: "12px", color: "var(--color-accent)" }}></i>
                  <span style={{ flex: "1", minWidth: "0", fontSize: "11px", color: "var(--color-neutral-500)", overflow: "hidden", textOverflow: "ellipsis" }}>
                    {vals.orchLiveLabel}
                  </span>

                  </div>
                </div>
              ) : null}
            </div>
          </>
        ) : null}
        </div>
        <div style={{ display: vals.orchAttachShow, flexWrap: "wrap", gap: "5px", marginTop: "14px" }}>
          {(vals.orchFiles || []).map((f) => (
            <React.Fragment key={f.key}>
              <span style={{ display: "inline-flex", alignItems: "center", gap: "6px", padding: "4px 8px", borderRadius: "7px", border: "1px solid var(--color-divider)", background: "var(--color-bg)", fontSize: "10.5px", maxWidth: "100%" }}>
                <i className={`ph ${f.icon}`} style={{ fontSize: "12px", color: "var(--color-accent)", flexShrink: "0" }}></i>
                <span title={String(f.name || "")} style={{ minWidth: "0", overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                  {f.name}
                </span>
                <span style={{ fontFamily: "ui-monospace,monospace", fontSize: "9px", color: "var(--color-neutral-500)", flexShrink: "0" }}>
                  {f.size}
                </span>
                <i className="ph ph-x hv21" onClick={f.drop} style={{ fontSize: "9px", cursor: "pointer", opacity: "0.6", flexShrink: "0" }}></i>
              </span>
            </React.Fragment>
          ))}
        </div>
        {/* A staged spreadsheet is a migration; its gates are answered in the Orchestrator. */}
        <div style={{ display: vals.orchMigrateShow || "none", alignItems: "center", gap: "8px", flexWrap: "wrap", marginTop: "8px", padding: "7px 10px", borderRadius: "8px", border: "1px solid var(--color-divider)", background: "var(--color-bg)" }}>
          <i className="ph ph-file-xls" style={{ fontSize: "13px", color: "var(--color-accent)", flexShrink: "0" }}></i>
          <span style={{ flex: "1", minWidth: "0", fontSize: "11px", lineHeight: "1.4", color: "var(--color-neutral-400)" }}>
            {"Spreadsheets run through the migration pipeline. Send with nothing typed and the run opens in the Orchestrator at its first gate."}
          </span>
          <label style={{ display: "inline-flex", alignItems: "center", gap: "5px", fontSize: "10px", color: "var(--color-neutral-500)", whiteSpace: "nowrap" }}>
            {"Source"}
            <input className="input" value={vals.mgCmms} onChange={vals.mgSetCmms} placeholder="Custom" aria-label="Source system"
              style={{ fontSize: "10.5px", padding: "3px 7px", width: "96px", borderRadius: "6px", border: "1px solid var(--color-divider)", background: "var(--color-surface)", color: "var(--color-text)", fontFamily: "var(--font-body)", outline: "none" }} />
          </label>
          <button type="button" className="hv13" onClick={vals.orchMigrateHere} style={{ font: "inherit", background: "transparent", margin: "0", fontSize: "10.5px", padding: "3px 9px", borderRadius: "6px", border: "1px solid var(--color-divider)", cursor: "pointer", whiteSpace: "nowrap", color: "inherit" }}>
            {"Migrate it"}
          </button>
        </div>
        <div style={{ display: "flex", gap: "6px", marginTop: "10px", alignItems: "stretch" }}>
          {vals.orchAttachPickShow === "none" ? null : (
            <label className="hv13" title="Attach documents or photos — CSV and Excel go to migration, PDF, Word and images are indexed for search" style={{ display: vals.orchAttachPickShow, width: "34px", flexShrink: "0", borderRadius: "7px", border: "1px solid var(--color-divider)", background: "var(--color-bg)", alignItems: "center", justifyContent: "center", cursor: "pointer" }}>
              <i className="ph ph-paperclip" style={{ fontSize: "14px", color: "var(--color-neutral-400)" }}></i>
              <input type="file" multiple accept=".pdf,.doc,.docx,.csv,.xls,.xlsx,image/*" onChange={vals.orchPickFiles} style={{ display: "none" }} />
            </label>
          )}
          {/* autoFocus: the dock mounts only while it is open (App.jsx), so the composer has the
              caret in the same commit that shows it. Focused 80 ms later, the first letters the
              reader typed went to the page ("hich vendors…", 27 Oct 2026). */}
          <input id="orch-composer" className="input" value={vals.orchQuery} onChange={vals.setOrchQuery} onKeyDown={vals.orchKey} placeholder={vals.orchPlaceholder} autoFocus style={{ flex: "1", minWidth: "0", fontSize: "12px", padding: "8px 10px", borderRadius: "7px", border: "1px solid var(--color-divider)", background: "var(--color-bg)", color: "var(--color-text)", fontFamily: "var(--font-body)", outline: "none" }} />
          <div className="hv7" onClick={vals.orchSendClick} title={vals.orchSendTitle} style={{ width: "34px", borderRadius: "7px", background: vals.orchSendBg, color: "var(--accent-ink)", display: "flex", alignItems: "center", justifyContent: "center", cursor: "pointer", flexShrink: "0" }}>
            <i className={`ph ${vals.orchSendIcon}`} style={{ fontSize: "13px" }}></i>
          </div>
        </div>
        <div style={{ fontSize: "10px", color: "var(--color-neutral-500)", lineHeight: "1.45", marginTop: "8px" }}>
          {"Every instruction is stored as a session, whichever page it was raised from."}
        </div>
        </div>
        {rail ? <RunTrace vals={vals} className="rt-dock" onUnpin={unpin} /> : null}
      </div>
      {/* The rail's Correct buttons open the drawer; it portals into <body>, over the dock. */}
      {rail ? <CorrectionDrawer vals={vals} /> : null}
    </OpenUIHostContext.Provider>
  );
}
