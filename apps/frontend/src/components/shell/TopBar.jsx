// TopBar — logo, currency, Pending pill, tenant, account menu
// Ported from the Hoistra prototype template. `vals` is the view model from useHoistra().
import React from 'react';

export default function TopBar({ vals }) {
  // Beside the open dock the bar is narrow and wraps; the wrapped row lines up with the
  // controls above it on the right, not under the logo (17 Nov 2026). The spacer after the
  // logo still takes the first row's slack, so the first row is unchanged.
  return (
      <div style={{ display: "flex", alignItems: "center", justifyContent: "flex-end", flexWrap: "wrap", gap: "10px 18px", padding: "9px 26px", minHeight: "62px", boxSizing: "border-box", flexShrink: "0", borderBottom: "1px solid var(--color-divider)", position: "sticky", top: "0", background: "var(--color-bg)", zIndex: "40" }}>
        <div className="hv9" onClick={vals.goHome} style={{ display: "flex", alignItems: "center", gap: "11px", cursor: "pointer" }}>
          <div style={{ width: "26px", height: "26px", borderRadius: "7px", border: "1.5px solid var(--color-accent)", display: "flex", alignItems: "center", justifyContent: "center" }}>
            <div style={{ width: "9px", height: "9px", borderRadius: "50%", background: "var(--color-accent)" }}></div>
          </div>
          <span style={{ fontSize: "21px", fontWeight: "500", letterSpacing: "-0.015em" }}>
            {"Hoistra"}
          </span>
        </div>
        <div style={{ flex: "1" }}></div>
        {/* Critical (14 Dec 2026, was Pending): "3 Critical" — the P1 decisions, oldest first, at
            most 10. Filled and pulsing while any P1 waits; otherwise a quiet outline.
            "— Critical" until the queue has been read. */}
        <button type="button" className="hv7" onClick={vals.toggleQueue} title={vals.queueBadgeTitle} aria-label={"Critical decisions: " + vals.queueBadgeText}
          style={{ font: "inherit", margin: "0", animation: vals.queueBadgeHot ? "pendingBlink 2.4s ease-in-out infinite" : "none", display: "flex", alignItems: "center", gap: "8px", whiteSpace: "nowrap", flexShrink: "0", fontSize: "13px", padding: "8px 15px", borderRadius: "7px", cursor: "pointer",
            border: vals.queueBadgeHot ? "1px solid transparent" : "1px solid var(--color-divider)",
            background: vals.queueBadgeHot ? "var(--st-warn)" : "var(--color-surface)",
            color: vals.queueBadgeHot ? "var(--accent-ink)" : "var(--color-text)" }}>
          <i className="ph ph-warning-diamond" style={{ fontSize: "15px" }}></i>
          <span style={{ fontVariantNumeric: "tabular-nums" }}>
            {vals.queueBadgeText}
          </span>
        </button>
        <div style={{ width: "1px", height: "16px", background: "var(--color-divider)" }}></div>
        <div style={{ display: vals.tenantShow, alignItems: "center", gap: "6px", whiteSpace: "nowrap", flexShrink: "0", fontSize: "11px", color: "var(--color-neutral-500)" }}>
          <i className="ph ph-buildings" style={{ fontSize: "12px" }}></i>
          <span>
            {vals.tenant}
          </span>
        </div>
        {/* The instance picked at sign-in (logic/instances.js). Pressing it goes back to the
            picker. Shown in the user view and the admin view alike. */}
        {vals.instShow ? (
          <div className="hv4" role="button" tabIndex={0} onClick={vals.instSwitch} onKeyDown={(e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); vals.instSwitch(); } }} title={vals.instStatic ? "Your role" : "Switch instance"}
            style={{ display: "inline-flex", alignItems: "center", gap: "6px", whiteSpace: "nowrap", flexShrink: "1", minWidth: "0", maxWidth: "200px", overflow: "hidden", fontSize: "11px", padding: "4px 10px", borderRadius: "7px", border: "1px solid var(--color-divider)", color: "var(--color-neutral-300)", cursor: "pointer" }}>
            <i className="ph ph-squares-four" style={{ fontSize: "12px", flexShrink: "0" }}></i>
            <span style={{ overflow: "hidden", textOverflow: "ellipsis" }}>
              {vals.instName}
            </span>
          </div>
        ) : null}
        {/* Export everything this company holds. Admin and superadmin only, and only while
            the account is in Admin view — so it is not carried around by a superadmin
            reading the product as a user. Opens a preview rather than downloading on
            click: what is in the file, and what is deliberately not. */}
        <div className="hv2" onClick={vals.oxOpen} title="Export everything this company holds" style={{ display: vals.oxShow, alignItems: "center", gap: "6px", whiteSpace: "nowrap", flexShrink: "0", fontSize: "11px", padding: "5px 10px", borderRadius: "7px", cursor: "pointer", border: "1px solid var(--color-divider)", color: "var(--color-neutral-500)" }}>
          <i className="ph ph-download-simple" style={{ fontSize: "12px" }}></i>
          <span>{"Export"}</span>
        </div>
        {/* Support is the orchestrator in a support session (logic/support.js) — help topics,
            "did this sort it out?", and an email to Plenum when it did not. */}
        <button type="button" className={"sup-top" + (vals.supTopActive ? " is-on" : "")} onClick={vals.openSupportTop} title="Get help from the orchestrator, or email the Plenum team">
          <i className="ph ph-lifebuoy" aria-hidden="true"></i>
          <span>{"Support"}</span>
        </button>
        <i className="ph ph-cpu hv6" onClick={vals.openOrch} title="Open the orchestrator — ask anything beside this page" style={{ fontSize: "15px", color: "var(--color-neutral-500)", cursor: "pointer" }}></i>
        <div style={{ position: "relative", flexShrink: "0" }}>
          <div className="hv3" onClick={vals.toggleAcct} title={vals.acctName} style={{ width: "28px", height: "28px", borderRadius: "50%", background: vals.acctBg, color: vals.acctFg, display: "flex", alignItems: "center", justifyContent: "center", fontSize: "12.5px", cursor: "pointer", border: `1px solid ${vals.acctEdge}` }}>
            {vals.acctInitial}
          </div>
          {vals.acctOpen ? (
            <>
              <div style={{ position: "absolute", top: "36px", right: "0", zIndex: "70", width: "212px", borderRadius: "10px", background: "var(--color-surface)", boxShadow: "var(--shadow-lg)", overflow: "hidden", animation: "fadeUp 0.16s ease both" }}>
                <div style={{ padding: "11px 13px", borderBottom: "1px solid var(--color-divider)" }}>
                  <div style={{ fontSize: "12.5px", overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                    {vals.acctName}
                  </div>
                  <div style={{ fontSize: "10.5px", color: "var(--color-neutral-400)", marginTop: "1px", overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                    {vals.acctEmail}
                  </div>
                  <div style={{ fontSize: "10.5px", color: "var(--color-neutral-500)", marginTop: "2px" }}>
                    {vals.acctRole}{vals.acctOrgName ? " · " + vals.acctOrgName : ""}
                  </div>
                  {vals.instShow ? (
                    <div style={{ fontSize: "10.5px", color: "var(--color-accent)", marginTop: "2px", overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                      {vals.instLine}
                    </div>
                  ) : null}
                </div>
                {(vals.acctItems || []).map((a, $index) => (
                  <React.Fragment key={$index}>
                    <div className="hv2" onClick={a.click} style={{ display: "flex", alignItems: "center", gap: "9px", padding: "9px 13px", fontSize: "12.5px", color: a.fg, cursor: "pointer" }}>
                      <i className={`ph ${a.icon}`} style={{ fontSize: "14px", color: a.iconFg }}></i>
                      <span style={{ flex: "1" }}>
                        {a.label}
                      </span>
                      <i className="ph ph-check" style={{ fontSize: "12px", color: "var(--color-accent)", display: a.tickShow }}></i>
                    </div>
                  </React.Fragment>
                ))}
                <div className="hv10" onClick={vals.signOut} style={{ display: "flex", alignItems: "center", gap: "9px", padding: "9px 13px", fontSize: "12.5px", color: "var(--color-neutral-500)", cursor: "pointer", borderTop: "1px solid var(--color-divider)" }}>
                  <i className="ph ph-sign-out" style={{ fontSize: "14px" }}></i>
                  <span>
                    {"Sign out"}
                  </span>
                </div>
              </div>
            </>
          ) : null}
        </div>

        {/* The global scope bar (Hoistra v2 section 2, logic/scope.js): Portfolio, Country,
            Building, Period and Currency, the prototype's bar field for field. One setting for
            every page; Reset once Portfolio, Country or Building differs from its default. */}
        <div style={{ order: "99", flex: "1 1 100%", display: "flex", alignItems: "center", flexWrap: "wrap", gap: "6px 8px", padding: "8px 0 0", borderTop: "1px solid var(--color-divider)" }}>
          <span style={{ fontSize: "9.5px", letterSpacing: "0.13em", textTransform: "uppercase", color: "var(--color-neutral-500)", display: "flex", alignItems: "center", gap: "6px", marginRight: "4px" }}>
            <i className="ph ph-crosshair-simple" aria-hidden="true" style={{ fontSize: "12px" }}></i>{"Scope"}
          </span>
          {vals.scAnyOpen ? <div onClick={vals.scClose} style={{ position: "fixed", inset: "0", zIndex: "79" }}></div> : null}
          {(vals.scopeFields || []).map((f) => (
            <div key={f.key} style={{ position: "relative", zIndex: f.open ? "81" : "auto" }}>
              <button type="button" className="sc-trig" onClick={f.toggle} aria-expanded={f.open} aria-haspopup="listbox"
                style={{ font: "inherit", margin: "0", display: "flex", alignItems: "center", gap: "6px", padding: "4px 9px", borderRadius: "7px", border: "1px solid " + (f.edged ? "var(--color-accent)" : "var(--color-divider)"), background: f.open ? "var(--color-neutral-900)" : "var(--color-surface)", cursor: "pointer", whiteSpace: "nowrap" }}>
                <span style={{ fontSize: "10px", color: "var(--color-neutral-500)" }}>{f.label}</span>
                <span style={{ fontSize: "11.5px", color: "var(--color-text)", maxWidth: "170px", overflow: "hidden", textOverflow: "ellipsis" }}>{f.display}</span>
                <i className="ph ph-caret-down" aria-hidden="true" style={{ fontSize: "10px", color: "var(--color-neutral-500)", transform: f.open ? "rotate(180deg)" : "none", transition: "transform 0.15s ease" }}></i>
              </button>
              {f.open ? (
                <div style={{ position: "absolute", top: "calc(100% + 6px)", left: f.right ? "auto" : "0", right: f.right ? "0" : "auto", zIndex: "80", width: f.w, maxWidth: "calc(100vw - 24px)", background: "var(--color-surface)", border: "1px solid var(--color-divider)", borderRadius: "11px", boxShadow: "var(--shadow-lg)", overflow: "hidden", animation: "fadeUp 0.14s ease both" }}>
                  {f.search ? (
                    <div style={{ display: "flex", alignItems: "center", gap: "8px", padding: "9px 11px", borderBottom: "1px solid var(--color-divider)" }}>
                      <i className="ph ph-magnifying-glass" aria-hidden="true" style={{ fontSize: "13px", color: "var(--color-neutral-500)" }}></i>
                      <input className="input" autoFocus value={f.q} onChange={f.setQ} onKeyDown={f.onKey} placeholder={f.ph} aria-label={f.ph}
                        style={{ flex: "1", minWidth: "0", background: "transparent", border: "none", outline: "none", padding: "0", fontSize: "12.5px", color: "var(--color-text)", fontFamily: "var(--font-body)" }} />
                      <span style={{ fontFamily: "ui-monospace,monospace", fontSize: "9.5px", color: "var(--color-neutral-500)", border: "1px solid var(--color-divider)", borderRadius: "4px", padding: "1px 5px" }}>{"esc"}</span>
                    </div>
                  ) : null}
                  <div role="listbox" aria-label={f.label} style={{ maxHeight: "264px", overflowY: "auto", padding: "4px" }}>
                    {f.rows.map((o) => o.head ? (
                      <div key={o.key} style={{ padding: "9px 9px 4px", fontSize: "9.5px", letterSpacing: "0.12em", textTransform: "uppercase", color: "var(--color-neutral-500)" }}>{o.title}</div>
                    ) : (
                      <button key={o.key} type="button" role="option" aria-selected={o.on} className="sc-opt" onClick={o.pick}
                        style={{ font: "inherit", width: "100%", textAlign: "left", border: "none", display: "flex", alignItems: "center", gap: "9px", padding: "7px 9px", borderRadius: "7px", cursor: "pointer", background: o.on ? "var(--color-neutral-900)" : "transparent" }}>
                        {o.code ? <span style={{ fontFamily: "ui-monospace,monospace", fontSize: "10px", color: "var(--color-neutral-500)", minWidth: "28px" }}>{o.code}</span> : null}
                        <span style={{ flex: "1", minWidth: "0", fontSize: "12.5px", color: "var(--color-text)", overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>{o.l}</span>
                        <span style={{ fontSize: "10.5px", color: "var(--color-neutral-500)", whiteSpace: "nowrap" }}>{o.meta}</span>
                        <i className="ph ph-check" aria-hidden="true" style={{ fontSize: "12px", color: "var(--color-accent)", visibility: o.on ? "visible" : "hidden" }}></i>
                      </button>
                    ))}
                    {f.empty ? <div style={{ padding: "14px 10px", fontSize: "12px", color: "var(--color-neutral-500)" }}>{"No matches for “" + f.q + "”"}</div> : null}
                  </div>
                  {f.note ? <div style={{ padding: "8px 11px", borderTop: "1px solid var(--color-divider)", fontSize: "10.5px", lineHeight: "1.4", color: "var(--color-neutral-500)" }}>{f.note}</div> : null}
                </div>
              ) : null}
            </div>
          ))}
          {vals.scopeResetShow ? (
            <button type="button" onClick={vals.scopeReset} style={{ font: "inherit", fontSize: "11px", color: "var(--color-accent)", background: "none", border: "none", padding: "0", cursor: "pointer", marginLeft: "2px" }}>{"Reset"}</button>
          ) : null}
        </div>
        {/* The back path (Hoistra v2, 14 Dec 2026): Home › each page walked. A full row of its
            own under the bar; every crumb but the page you are on takes you back to it. */}
        {vals.trailShow ? (
          <nav aria-label="Back path" style={{ order: "100", flex: "1 1 100%", display: "flex", alignItems: "center", gap: "7px", flexWrap: "wrap", fontSize: "11px", padding: "0 0 2px" }}>
            <i className="ph ph-signpost" aria-hidden="true" style={{ fontSize: "11px", color: "var(--color-neutral-600)" }}></i>
            {(vals.trailItems || []).map((t, i) => (
              <React.Fragment key={i}>
                {i ? <span aria-hidden="true" style={{ color: "var(--color-neutral-700)" }}>{"›"}</span> : null}
                {t.here ? (
                  <span aria-current="page" style={{ color: "var(--color-text)", whiteSpace: "nowrap" }}>{t.label}</span>
                ) : (
                  <button type="button" className="hv13" onClick={t.go} style={{ font: "inherit", background: "none", border: "none", padding: "0", cursor: "pointer", color: "var(--color-neutral-500)", whiteSpace: "nowrap" }}>{t.label}</button>
                )}
              </React.Fragment>
            ))}
          </nav>
        ) : null}

        {/* ── What the export contains ───────────────────────────────────────
            The panel IS the answer to "is everything in there". Row counts per
            table on the left; on the right every table deliberately left out,
            each with its reason — credentials, platform reference data, and
            anything that cannot be filtered by company. The download is a
            second, explicit click. */}
        <div style={{ display: vals.oxPanelShow, position: "fixed", inset: "0", zIndex: "80", background: "rgba(8,14,13,0.44)", alignItems: "center", justifyContent: "center", padding: "24px" }} onClick={vals.oxClose}>
          <div onClick={(e) => e.stopPropagation()} style={{ width: "100%", maxWidth: "760px", maxHeight: "82vh", display: "flex", flexDirection: "column", background: "var(--color-surface)", borderRadius: "14px", boxShadow: "var(--shadow-lg,0 24px 60px rgba(0,0,0,.28))", overflow: "hidden" }}>
            <div style={{ padding: "20px 22px 10px", borderBottom: "1px solid var(--color-divider)" }}>
              <h2 style={{ margin: "0", fontSize: "18px", lineHeight: "1.25" }}>{"Export everything"}</h2>
              <div style={{ fontSize: "12px", color: "var(--color-neutral-500)", marginTop: "4px" }}>{vals.oxSubtitle}</div>
            </div>

            <div style={{ padding: "14px 22px", overflowY: "auto", flex: "1", fontSize: "13px", color: "var(--color-neutral-400)" }}>
              <div style={{ display: vals.oxLoadingShow }}>{"Counting what this company holds…"}</div>
              <div style={{ display: vals.oxErrorShow, color: "var(--st-warn)", fontSize: "12.5px" }}>{vals.oxError}</div>

              <div style={{ display: vals.oxReadyShow }}>
                <div style={{ fontSize: "13.5px", color: "var(--color-text)", marginBottom: "12px" }}>{vals.oxSummary}</div>

                <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit,minmax(300px,1fr))", gap: "18px" }}>
                  <div style={{ minWidth: "0" }}>
                    <div style={{ fontSize: "10.5px", letterSpacing: "0.09em", textTransform: "uppercase", color: "var(--color-neutral-500)", marginBottom: "7px" }}>{"In the file"}</div>
                    {(vals.oxTables || []).map((t, $i) => (
                      <div key={$i} style={{ display: "flex", alignItems: "baseline", gap: "9px", padding: "3px 0", opacity: t.dim, borderBottom: "1px solid var(--color-divider)" }}>
                        <span title={String(t.name || "")} style={{ fontFamily: "ui-monospace,monospace", fontSize: "11px", flex: "1", overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>{t.name}</span>
                        <span style={{ fontSize: "11px", color: "var(--color-text)" }}>{t.rows}</span>
                      </div>
                    ))}
                    <div style={{ display: vals.oxMoreShow, fontSize: "11px", color: "var(--color-neutral-500)", marginTop: "7px" }}>{vals.oxMore}</div>
                  </div>

                  <div style={{ minWidth: "0", display: vals.oxExcludedShow }}>
                    <div style={{ fontSize: "10.5px", letterSpacing: "0.09em", textTransform: "uppercase", color: "var(--color-neutral-500)", marginBottom: "7px" }}>{vals.oxExcludedHead}</div>
                    {(vals.oxExcluded || []).map((t, $i) => (
                      <div key={$i} style={{ padding: "5px 0", borderBottom: "1px solid var(--color-divider)" }}>
                        <div style={{ fontFamily: "ui-monospace,monospace", fontSize: "11px", color: "var(--color-neutral-300)" }}>{t.name}</div>
                        <div style={{ fontSize: "11px", color: "var(--color-neutral-500)", marginTop: "1px" }}>{t.why}</div>
                      </div>
                    ))}
                  </div>
                </div>

                {(vals.oxNotes || []).map((n, $i) => (
                  <div key={$i} style={{ fontSize: "11.5px", color: "var(--color-neutral-500)", marginTop: "10px", lineHeight: "1.5" }}>{n}</div>
                ))}
              </div>
            </div>

            <div style={{ padding: "13px 22px", borderTop: "1px solid var(--color-divider)", display: "flex", justifyContent: "flex-end", gap: "10px" }}>
              <div className="btn" onClick={vals.oxClose} style={{ fontSize: "12.5px", padding: "8px 15px", cursor: "pointer", color: "var(--color-neutral-400)" }}>{"Close"}</div>
              <div className="btn" onClick={vals.oxDownload} style={{ fontSize: "12.5px", padding: "8px 16px", cursor: vals.oxBusy ? "default" : "pointer", color: "var(--accent-ink)", background: "var(--color-accent)", borderRadius: "8px", opacity: vals.oxBusy ? "0.6" : "1" }}>{vals.oxDownloadLabel}</div>
            </div>
          </div>
        </div>
      </div>
  );
}
