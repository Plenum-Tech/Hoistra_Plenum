// Navigator — rail / panel, role-scoped reports, sessions, new report
// Ported from the Hoistra prototype template. `vals` is the view model from useHoistra().
import React, { useEffect, useLayoutEffect, useRef, useState } from 'react';

// The navigator no longer lists spaces (15 Dec 2026), so a session is filed into one from its
// own row, not by dragging it onto the list. Since 24 Dec 2026 that is the row's ⋯ menu: the
// category select and the trash button that sat on every row drew the eye from the question.

// One session: the question on a single line. The time on the right gives way to a ⋯ button
// when the row is pointed at or reached by keyboard (styles/sessions.css, .nv-sess).
function NavSession({ q }) {
  const [open, setOpen] = useState(false);
  const more = useRef(null);
  // close(true) hands the focus back to the ⋯ button: Escape, not a click elsewhere.
  const close = (refocus) => { setOpen(false); if (refocus === true && more.current) more.current.focus(); };
  return (
    <div className={"nv-sess" + (q.active ? " is-active" : "") + (open ? " is-open" : "")} onClick={q.click}>
      <button type="button" className="nv-sess-open" title={String(q.label || "")}>
        <i className={`ph ${q.icon}`} aria-hidden="true"></i>
        <span className="nv-sess-label">{q.label}</span>
      </button>
      <span className="nv-sess-side">
        <span className="nv-sess-when" title={q.whenFull}>{q.when}</span>
        <button ref={more} type="button" className="nv-sess-more" aria-haspopup="menu" aria-expanded={open} aria-label={"Options for " + q.label} title="File or delete"
          onClick={(e) => { e.stopPropagation(); setOpen(!open); }}>
          <i className="ph ph-dots-three" aria-hidden="true"></i>
        </button>
      </span>
      {open ? <SessionMenu q={q} anchor={more.current} close={close} /> : null}
    </div>
  );
}

// A menu that floats over the rail: a session's ⋯ menu and the category picker both use it.
// The rail scrolls and is 248px wide, so the menu is placed against the window (position:
// fixed) from its button's own box, and opens upward when there is no room below it.
// `remeasure` is anything that changes when the menu's height does (a searched list).
const MENU_W = 216;
function NavMenu({ anchor, close, label, remeasure, children }) {
  const ref = useRef(null);
  const [pos, setPos] = useState(null);

  useLayoutEffect(() => {
    if (!anchor || !ref.current) return;
    const b = anchor.getBoundingClientRect();
    const h = ref.current.offsetHeight;
    const below = b.bottom + 4;
    setPos({
      left: Math.max(8, Math.min(b.right - MENU_W, window.innerWidth - MENU_W - 8)),
      top: below + h > window.innerHeight - 8 ? Math.max(8, b.top - h - 4) : below
    });
  }, [anchor, remeasure]);

  // Opened: the first thing in it takes the focus, so the arrow keys work at once.
  const placed = !!pos;
  useEffect(() => {
    if (!placed || !ref.current) return;
    const first = ref.current.querySelector('input, [role^="menuitem"]');
    if (first) first.focus({ preventScroll: true });
  }, [placed]);

  useEffect(() => {
    const out = (e) => { if (ref.current && !ref.current.contains(e.target) && !(anchor && anchor.contains(e.target))) close(); };
    // The rail scrolling moves the row away from its menu; the page scrolling does not.
    const scrolled = (e) => { if (anchor && e.target !== document && e.target.contains && e.target.contains(anchor)) close(); };
    const resized = () => close();
    document.addEventListener("mousedown", out);
    window.addEventListener("scroll", scrolled, true);
    window.addEventListener("resize", resized);
    return () => {
      document.removeEventListener("mousedown", out);
      window.removeEventListener("scroll", scrolled, true);
      window.removeEventListener("resize", resized);
    };
  });

  const onKey = (e) => {
    if (e.key === "Escape") { e.stopPropagation(); close(true); return; }
    if (e.key === "Tab") { close(); return; }
    if (e.key !== "ArrowDown" && e.key !== "ArrowUp") return;
    const items = Array.from(ref.current.querySelectorAll('input, [role^="menuitem"]'));
    if (!items.length) return;
    e.preventDefault();
    const i = items.indexOf(document.activeElement);
    items[e.key === "ArrowDown" ? (i + 1) % items.length : (i - 1 + items.length) % items.length].focus();
  };

  return (
    <div ref={ref} className="ss-menu nv-menu" role="menu" aria-label={label} onKeyDown={onKey} onClick={(e) => e.stopPropagation()}
      style={{ left: (pos ? pos.left : 0) + "px", top: (pos ? pos.top : 0) + "px", visibility: pos ? "visible" : "hidden" }}>
      {children}
    </div>
  );
}

// Past eight entries a list of categories gets a search box, as the scope bar's pickers do.
function useFind(all, nameOf) {
  const [find, setFind] = useState("");
  const needle = find.trim().toLowerCase();
  return {
    list: needle ? all.filter((c) => String(nameOf(c) || "").toLowerCase().includes(needle)) : all,
    box: all.length > 8
      ? <input className="nv-menu-find" value={find} onChange={(e) => setFind(e.target.value)} placeholder="Find a category" aria-label="Find a category" />
      : null
  };
}

// Which sessions the rail lists: all of them, or one category. It is a button in the Sessions
// heading that names what is showing, and a menu of every category with its count. (The
// categories were first a wrap of chips, then chips in a box that scrolled: neither could be
// read once there were many, 24 Dec 2026.)
function NavCatPicker({ chips }) {
  const [open, setOpen] = useState(false);
  const btn = useRef(null);
  const all = chips || [];
  const cur = all.find((c) => c.on) || all[0];
  if (!cur) return null;
  const close = (refocus) => { setOpen(false); if (refocus === true && btn.current) btn.current.focus(); };
  return (
    <>
      <button ref={btn} type="button" className={"nv-pick" + (cur.key ? " is-on" : "")} aria-haspopup="menu" aria-expanded={open}
        title="Choose which sessions to list" aria-label={"Showing " + (cur.key ? cur.label : "all sessions") + ". Choose a category."} onClick={() => setOpen(!open)}>
        <span className="nv-pick-label">{cur.label}</span>
        <span className="nv-pick-n">{cur.n}</span>
        <i className="ph ph-caret-down" aria-hidden="true"></i>
      </button>
      {open ? <CategoryMenu chips={all} anchor={btn.current} close={close} /> : null}
    </>
  );
}

function CategoryMenu({ chips, anchor, close }) {
  const { list, box } = useFind(chips, (c) => c.label);
  return (
    <NavMenu anchor={anchor} close={close} label="Sessions to list" remeasure={list.length}>
      <div className="ss-menu-head">{"Show"}</div>
      {box}
      <div className="nv-menu-list">
        {list.map((c) => (
          <button key={c.key || "all"} type="button" role="menuitemradio" aria-checked={c.on} className={"ss-menu-item" + (c.empty ? " is-empty" : "")} onClick={() => { close(); c.pick(); }}>
            <i className="ph ph-check" aria-hidden="true" style={{ color: "var(--color-accent)", visibility: c.on ? "visible" : "hidden" }}></i>
            <span className="nv-menu-name">{c.key ? c.label : "All sessions"}</span>
            <span className="nv-menu-n">{c.n}</span>
          </button>
        ))}
        {!list.length ? <div className="nv-menu-none">{"No category matches."}</div> : null}
      </div>
    </NavMenu>
  );
}

// A session's ⋯ menu: file it under a category, take it out of one, or delete it.
function SessionMenu({ q, anchor, close }) {
  const { list, box } = useFind(q.cats || [], (c) => c.name);
  const run = (fn) => () => { close(); fn(); };
  return (
    <NavMenu anchor={anchor} close={close} label={"Options for " + q.label} remeasure={list.length}>
      <div className="ss-menu-head">{"File under"}</div>
      {box}
      <div className="nv-menu-list">
        {list.map((c) => (
          <button key={c.key} type="button" role="menuitemradio" aria-checked={c.on} className="ss-menu-item" onClick={run(() => q.file(c.key))}>
            <i className={`ph ${c.icon}`} aria-hidden="true"></i>
            <span className="nv-menu-name">{c.name}</span>
            {c.on ? <i className="ph ph-check" aria-hidden="true" style={{ color: "var(--color-accent)" }}></i> : null}
          </button>
        ))}
        {!list.length ? <div className="nv-menu-none">{"No category matches."}</div> : null}
      </div>
      {q.filedName ? (
        <button type="button" role="menuitem" className="ss-menu-item" onClick={run(() => q.file(null))}>
          <i className="ph ph-folder-minus" aria-hidden="true"></i>
          <span className="nv-menu-name">{"Remove from " + q.filedName}</span>
        </button>
      ) : null}
      <div className="ss-menu-rule"></div>
      <button type="button" role="menuitem" className="ss-menu-item is-risk" title="Delete this session from this browser" onClick={run(() => q.remove())}>
        <i className="ph ph-trash" aria-hidden="true"></i>{"Delete"}
      </button>
    </NavMenu>
  );
}

export default function Navigator({ vals }) {
  return (
      <div style={{ position: "fixed", left: "0", top: "0", bottom: "0", width: "248px", zIndex: "50", background: "var(--color-surface)", borderRight: "1px solid var(--color-divider)", display: "flex", flexDirection: "column", overflow: "hidden", clipPath: vals.navClip, transition: "clip-path 0.22s cubic-bezier(0.22, 1, 0.36, 1)" }}>
        {/* Collapsed, the panel is clipped to its rail; this is the rail's own edge. */}
        {vals.navClosed ? <div aria-hidden="true" style={{ position: "absolute", top: "0", bottom: "0", left: "51px", width: "1px", background: "var(--color-divider)" }}></div> : null}
        {vals.navClosed ? (
          <>
            <div style={{ flex: "1", display: "flex", flexDirection: "column", alignItems: "center", gap: "3px", padding: "14px 0 16px", width: "52px" }}>
              <div className="hv5" onClick={vals.toggleNav} title="Open navigator" style={{ width: "34px", height: "34px", borderRadius: "8px", display: "flex", alignItems: "center", justifyContent: "center", cursor: "pointer", color: "var(--color-neutral-400)", marginBottom: "12px" }}>
                <i className="ph ph-sidebar-simple" style={{ fontSize: "18px" }}></i>
              </div>
              {(vals.navSections || []).map((n, $index) => (
                <React.Fragment key={$index}>
                  <div className="hv2" onClick={n.click} title={n.label} style={{ position: "relative", width: "34px", height: "34px", borderRadius: "8px", display: "flex", alignItems: "center", justifyContent: "center", cursor: "pointer", color: n.color, background: n.chip }}>
                    <i className={`ph ${n.icon}`} style={{ fontSize: "17px" }}></i>
                    <span style={{ position: "absolute", top: "0px", right: "-1px", minWidth: "14px", height: "14px", padding: "0 3px", borderRadius: "7px", background: "var(--color-accent)", color: "var(--accent-ink)", fontSize: "9px", lineHeight: "1", display: n.show, alignItems: "center", justifyContent: "center" }}>
                      {n.count}
                    </span>
                  </div>
                </React.Fragment>
              ))}
              <div style={{ flex: "1" }}></div>
              <div className="hv5" onClick={vals.toggleNav} title="Sessions and spaces" style={{ width: "34px", height: "34px", borderRadius: "8px", display: "flex", alignItems: "center", justifyContent: "center", cursor: "pointer", color: "var(--color-neutral-500)" }}>
                <i className="ph ph-clock-counter-clockwise" style={{ fontSize: "17px" }}></i>
              </div>
            </div>
          </>
        ) : null}
        {vals.navOpen ? (
          <>
            <div style={{ flex: "1", width: "248px", display: "flex", flexDirection: "column", overflowY: "auto", paddingBottom: "18px" }}>
              <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", padding: "16px 14px 12px" }}>
                <span style={{ fontSize: "10.5px", letterSpacing: "0.13em", textTransform: "uppercase", color: "var(--color-neutral-500)" }}>
                  {"Navigator"}
                </span>
                <i className="ph ph-sidebar-simple hv6" onClick={vals.toggleNav} title="Collapse" style={{ fontSize: "16px", color: "var(--color-neutral-500)", cursor: "pointer" }}></i>
              </div>
              <div className="hv7" onClick={vals.newQuery} style={{ margin: "0 12px 16px", padding: "9px 13px", borderRadius: "8px", background: "var(--color-accent)", color: "var(--accent-ink)", fontSize: "13px", display: "flex", alignItems: "center", gap: "8px", cursor: "pointer" }}>
                <i className="ph ph-plus" style={{ fontSize: "14px" }}></i>
                <span>
                  {"New query"}
                </span>
              </div>
              <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", padding: "0 14px 7px" }}>
                <span className="hv6" onClick={vals.openReportsGrid} title="All track cards" style={{ fontSize: "10.5px", letterSpacing: "0.11em", textTransform: "uppercase", color: "var(--color-neutral-500)", cursor: "pointer" }}>
                  {"Tracks"}
                </span>
                {/* A custom report shows only in the full platform (logic/instances.js), so an
                    instance does not offer to make one it would not list. */}
                {vals.navReportAdd ? (
                  <i className="ph ph-plus hv6" onClick={vals.toggleReportMenu} title="New track" style={{ fontSize: "12px", color: "var(--color-neutral-500)", cursor: "pointer" }}></i>
                ) : null}
              </div>
              {/* New report opens as a panel on the right (ReportBuilder.jsx, mounted in App.jsx) —
                  every session, searchable, with room to read which is which. */}
              {(vals.navSections || []).map((n, $index) => (
                <React.Fragment key={$index}>
                  <div className="hv2" onClick={n.click} style={{ display: "flex", alignItems: "center", gap: "10px", margin: "0 8px", padding: "7px 10px", borderRadius: "7px", cursor: "pointer", fontSize: "13px", color: n.color, background: n.chip }}>
                    <i className={`ph ${n.icon}`} style={{ fontSize: "15px" }}></i>
                    <span style={{ flex: "1" }}>
                      {n.label}
                    </span>
                    <span style={{ fontSize: "11px", color: "var(--color-accent)" }}>
                      {n.count}
                    </span>
                  </div>
                </React.Fragment>
              ))}
              {(vals.navReports || []).map((r, $index) => (
                <React.Fragment key={$index}>
                  <div className="hv2" onClick={r.click} style={{ display: "flex", alignItems: "center", gap: "10px", margin: "0 8px", padding: "7px 10px", borderRadius: "7px", cursor: "pointer", fontSize: "13px", color: r.color, background: r.armed ? "var(--st-risk-bg)" : r.chip }}>
                    <span title="Custom track" style={{ width: "15px", height: "15px", borderRadius: "4px", border: "1px solid currentColor", fontSize: "9.5px", lineHeight: "1", display: "flex", alignItems: "center", justifyContent: "center", flexShrink: "0" }}>
                      {"C"}
                    </span>
                    <span title={String(r.name || "")} style={{ flex: "1", overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                      {r.name}
                    </span>
                    <span style={{ fontSize: "10px", color: r.armed ? "var(--st-risk)" : "var(--color-neutral-500)", whiteSpace: "nowrap" }}>
                      {r.badge}
                    </span>
                    <button type="button" className="hv11" onClick={r.remove} title={r.removeTitle} style={{ font: "inherit", background: "transparent", border: "none", padding: "2px", margin: "0", cursor: "pointer", color: r.removeColor, display: "flex", flexShrink: "0" }}>
                      <i className="ph ph-trash" style={{ fontSize: "12px" }}></i>
                    </button>
                  </div>
                </React.Fragment>
              ))}
              {(vals.navAdmin || []).map((a, $index) => (
                <React.Fragment key={$index}>
                  <div className="hv2" onClick={a.click} style={{ display: "flex", alignItems: "center", gap: "10px", margin: "0 8px", padding: "7px 10px", borderRadius: "7px", cursor: "pointer", fontSize: "13px", color: a.color, background: a.chip }}>
                    <i className={`ph ${a.icon}`} style={{ fontSize: "15px" }}></i>
                    <span style={{ flex: "1" }}>
                      {a.label}
                    </span>
                    <span style={{ fontSize: "10px", color: "var(--color-neutral-500)" }}>
                      {a.badge}
                    </span>
                  </div>
                </React.Fragment>
              ))}
              {/* The Spaces list is gone from the navigator (15 Dec 2026, Hussain: "remove spaces"). The
                  spaces themselves stay: they are the Sessions categories below, and the folder button
                  there still adds one. */}
              {/* Sessions (reshaped 24 Dec 2026): each session is one line whose ⋯ menu files or
                  deletes it. The button in the heading names the category being listed and
                  opens the list of them; the folder button adds a category (a category is a
                  space). */}
              <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", padding: "20px 14px 7px" }}>
                <span style={{ fontSize: "10.5px", letterSpacing: "0.11em", textTransform: "uppercase", color: "var(--color-neutral-500)" }}>
                  {"Sessions"}
                </span>
                <span style={{ display: "flex", alignItems: "center", gap: "10px" }}>
                  <NavCatPicker chips={vals.navSessChips} />
                  <button type="button" className="hv6" onClick={vals.newSpace} title="Add a category" aria-label="Add a category" style={{ font: "inherit", background: "none", border: "none", padding: "0", cursor: "pointer", color: "var(--color-neutral-500)", display: "flex" }}>
                    <i className="ph ph-folder-plus" aria-hidden="true" style={{ fontSize: "13px" }}></i>
                  </button>
                </span>
              </div>
              {vals.navSpaceNew ? (
                <div style={{ display: "flex", alignItems: "center", gap: "6px", margin: "0 10px 8px" }}>
                  <input className="input" value={vals.navSpaceName} onChange={vals.setNavSpaceName} onKeyDown={vals.navSpaceKey} placeholder="Category name" autoFocus maxLength="120" disabled={!vals.navSpaceCanCreate} style={{ flex: "1", minWidth: "0", boxSizing: "border-box", fontSize: "12px", padding: "6px 9px", borderRadius: "6px", border: "1px solid var(--color-accent)", background: "var(--color-surface)", color: "var(--color-text)", fontFamily: "var(--font-body)", outline: "none" }} />
                  <div className="hv7" onClick={vals.navSpaceCanCreate ? vals.navSpaceCreate : undefined} title="Saves this space to your account" style={{ padding: "6px 9px", borderRadius: "6px", background: "var(--color-accent)", color: "var(--accent-ink)", fontSize: "11.5px", cursor: vals.navSpaceCanCreate ? "pointer" : "default", opacity: vals.navSpaceCanCreate ? "1" : "0.5" }}>
                    {vals.navSpaceBusy ? "…" : "Save"}
                  </div>
                  <i className="ph ph-x hv6" onClick={vals.navSpaceCancel} title="Cancel" style={{ fontSize: "12px", color: "var(--color-neutral-500)", cursor: "pointer" }}></i>
                </div>
              ) : null}
              {vals.navSessFilterEmpty ? (
                <div style={{ padding: "2px 18px 4px", fontSize: "10.5px", lineHeight: "1.4", color: "var(--color-neutral-500)" }}>
                  {"Nothing filed under " + vals.navSessFilterName + " yet. Use ⋯ on any session to file it here."}
                </div>
              ) : null}
              {vals.navSessionsEmpty ? (
                <div style={{ padding: "2px 18px 4px", fontSize: "10.5px", lineHeight: "1.4", color: "var(--color-neutral-500)" }}>
                  {"No sessions yet — every question you ask lands here."}
                </div>
              ) : null}
              {(vals.navSessions || []).map((q) => <NavSession key={q.id} q={q} />)}
              <div onClick={vals.allSessions} style={{ margin: "8px 8px 0", padding: "6px 10px", fontSize: "11.5px", color: "var(--color-accent)", cursor: "pointer" }}>
                {vals.navSessionsMore}
              </div>
            </div>
          </>
        ) : null}
      </div>
  );
}
