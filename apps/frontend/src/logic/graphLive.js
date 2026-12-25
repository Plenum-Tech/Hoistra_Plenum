import { energyApi } from '../api/energy.js';
import { isStaleScope } from '../api/client.js';
import { GRAPH } from './constants.js';
import { graphTree, branchesOf, floorTies, placeHubs, branchRing, fan, placeShared } from './graphCanvas.js';

// graphLive — real numbers for the four panels that used to compute their own.
//
// The Hoist Graph diagram, the hierarchy tree, the export table and the documents list all
// drew from two things compiled into the bundle: a seed array of nine buildings, and a
// formula that invented each building's child counts from its floor count and area. What they
// read now:
//
//   the portfolio        GET /api/energy/buildings          (already loaded for the table)
//   per-building counts  graph_counts on each row           (counted, per FK, per building)
//   the other registers  GET /api/energy/graph/registers    (leasing, finance, staff, ...)
//   what is on a floor   GET /api/energy/buildings/{id}/floors
//   per-table counts     GET /api/energy/graph/tables       (counted, plus history)
//   a building's rows    GET /api/energy/buildings/{id}/graph
//
// Where each thing is drawn is worked out in graphCanvas.js from those counts.
//
// Three states, never two. A figure the graph counted is a number. A figure it counted as
// none is a zero. A figure nobody counted — a table absent from this deployment, a rollup
// that does not report that branch — is "?" and says why. The formula could not tell those
// apart, which is how a building with no meters and a building whose meters nobody has
// counted both came out as "4 meters".
//
// Two things the old panels showed have no source at all and are therefore gone rather than
// re-derived: the vector-similarity badges (no service reachable from here holds them) and
// document file sizes (plenum_cafm.documents records no size). Both are reported as absent
// where they used to be shown, so the space reads as unavailable rather than empty.

// Diagram node id → the table it actually is.
export const NODE_TABLE = {
  portfolio: "portfolios", site: "sites", location: "locations", pack: "regulation_packs",
  building: "buildings", floor: "floors", space: "spaces", asset: "assets",
  equipment: "equipment", meter: "meters", document: "documents",
  certificate: "compliance_certificates", vendor: "vendors", contract: "contracts",
  invoice: "invoices", workorder: "work_orders"
};

// Diagram node id → the key it is counted under on a building's graph_counts.
// `space` is absent on purpose: spaces sit directly on the row, not in counts.
const NODE_COUNT = {
  floor: "floors", asset: "assets", document: "documents", contract: "contracts",
  equipment: "equipment", meter: "meters", workorder: "work_orders",
  certificate: "certificates", invoice: "invoices"
};

const NUM = (n) => String(n).replace(/\B(?=(\d{3})+(?!\d))/g, ",");

export const graphLiveMethods = {

  // ── the portfolio ──────────────────────────────────────────────────────────

  // Live buildings, in the order the register returned them.
  glBuildings() { return this.bldData(); },

  // The building the graph panels are focused on. `gBuilding` holds a NAME, which was safe
  // when the names were compiled in and is not now: a saved selection can name a building
  // this deployment does not have. Falling back to the first live one keeps the panel
  // populated instead of blank.
  glSelected() {
    const rows = this.glBuildings();
    if (!rows.length) return null;
    // Two buildings can carry one name; the key says which of them was pressed.
    return rows.find((b) => b.key === this.state.gBuildingKey)
      || rows.find((b) => b.name === this.state.gBuilding) || rows[0];
  },

  // Put the graph on a building, by its id: a row of the table, or the scope bar's building.
  // The register may be reading (a scope change reads it again); the id is enough to find it then.
  glPick(id) {
    const b = this.glBuildings().find((x) => x.id === id || x.buildingId === id || x.key === id);
    const floors = b && (this.state.glFloors || {})[b.buildingId];
    this.setState((p) => Object.assign(
      { gBuildingKey: b ? b.key : id, gChild: "asset", gTable: "building" },
      b ? { gBuilding: b.name } : null,
      // Floors that failed to read are asked for again when the building is picked again.
      floors && floors.error ? { glFloors: Object.assign({}, p.glFloors, { [b.buildingId]: undefined }) } : null
    ));
  },

  // ── counts ─────────────────────────────────────────────────────────────────

  // One branch of one building: how many, and whether anybody counted.
  glCount(b, nodeId) {
    if (!b) return { n: 0, counted: false, why: "No building selected." };
    if (nodeId === "space") {
      const n = b.spaces;
      return typeof n === "number"
        ? { n: n, counted: true, why: "" }
        : { n: 0, counted: false, why: "Spaces are not counted on this row." };
    }
    if (nodeId === "floor" && typeof b.floors === "number" && b.floorsSource !== "floors_table") {
      // The floor count on the row is a survey, not a count of floor rows. Saying so keeps
      // it out of the same sentence as the counted branches.
      const c = (b.counts || {}).floors;
      if (typeof c !== "number") {
        return { n: b.floors, counted: true, surveyed: true,
          why: "Recorded on the building row — no floor rows on record." };
      }
    }
    const reg = this.glRegister(nodeId);
    if (reg) {
      const p = this.state.glRegs;
      if ((p.uncounted || []).indexOf(nodeId) > -1) {
        // Too many to count in time, though the service can still say which buildings have some.
        const some = ((p.present || {})[nodeId] || []).indexOf(b.buildingId) > -1;
        return { n: 0, counted: false, some, why: some ? "Some on record, too many to count just now." : "Could not be counted just now." };
      }
      return { n: ((p.counts || {})[b.buildingId] || {})[nodeId] || 0, counted: true, why: "" };
    }
    const key = NODE_COUNT[nodeId];
    if (!key) return { n: 0, counted: false, why: "Not a branch of a building." };
    const n = (b.counts || {})[key];
    if (typeof n === "number") return { n: n, counted: true, why: "" };
    // A branch is reported per building only where it has rows, so a missing key is
    // ambiguous on its own: it means none, or it means the rollup never counted this
    // branch at all. The portfolio settles it. If ANY building carries a figure for this
    // branch the query ran and produced keys, so a building absent from it has none. If no
    // building carries one, nothing here can tell zero from uncounted, and it stays "?".
    return this.glBranchCounted(key)
      ? { n: 0, counted: true, why: "" }
      : { n: 0, counted: false, why: "Not counted anywhere in the portfolio — unknown rather than none." };
  },

  // Whether the rollup reports this branch for any building at all.
  glBranchCounted(key) {
    const cache = this._glBranch || (this._glBranch = {});
    const rows = this.glBuildings();
    // Recomputed when the register reloads; the row count is a cheap stamp for that.
    if (cache.n !== rows.length) { cache.n = rows.length; cache.seen = {}; cache.done = false; }
    if (!cache.done) {
      rows.forEach((b) => Object.keys(b.counts || {}).forEach((k) => { cache.seen[k] = true; }));
      cache.done = true;
    }
    return !!cache.seen[key];
  },

  // The same figure as text, for a label. "?" where nobody counted: an em-dash reads as none.
  glCountText(b, nodeId) {
    const c = this.glCount(b, nodeId);
    return c.counted ? NUM(c.n) : c.some ? "many" : "?";
  },

  // ── per-table counts and history ───────────────────────────────────────────

  async glLoadTables() {
    if (this._glTablesLoading) return;
    this._glTablesLoading = true;
    try {
      const res = await energyApi.graphTables();
      if (res && res.ok) this.setState({ glTables: res });
    } catch (e) {
      // The export panel falls back to "not counted"; a stale page beats a broken one.
    } finally {
      this._glTablesLoading = false;
    }
  },

  // ── the other registers ────────────────────────────────────────────────────

  // One of them by its table name, or null for the graph's own ten.
  glRegister(id) {
    const p = this.state.glRegs;
    return (p && (p.registers || []).find((r) => r.table === id)) || null;
  },

  // Called when the Buildings page opens, when the register is read again and when another
  // building is picked. One registers read per read of the buildings; one floors read per
  // building picked.
  glEnsure() {
    const s = this.state;
    if (!s.signedIn || !s.bldLive) return;
    // After this change is on the page: the box has to be drawn before it can be scrolled.
    if (this._glBoxEl) setTimeout(() => this.glCentre(), 60);
    if (this._glRegsFor !== s.bldLive && !this._glRegsLoading) this.glLoadRegisters();
    const b = this.glSelected();
    // this.state, not s: the registers read above may just have let the floors go.
    if (b && b.buildingId && !(this.state.glFloors || {})[b.buildingId]) this.glLoadFloors(b.buildingId);
  },

  async glLoadRegisters() {
    if (this._glRegsLoading) return;
    this._glRegsLoading = true;
    // The register was read again because something changed; the floors read before it may have too.
    if (this._glRegsFor && Object.keys(this.state.glFloors || {}).length) this.setState({ glFloors: {} });
    this._glRegsFor = this.state.bldLive;
    try {
      const res = await energyApi.graphRegisters();
      this.setState({ glRegs: res && res.ok ? res : null, glRegsError: !(res && res.ok) });
    } catch (e) {
      if (isStaleScope(e)) return; // another company's; the switch reads its own
      this.setState({ glRegsError: true });
    } finally {
      this._glRegsLoading = false;
    }
  },

  async glLoadFloors(buildingId) {
    const put = (v) => this.setState((p) => ({ glFloors: Object.assign({}, p.glFloors, { [buildingId]: v }) }));
    put({ loading: true });
    try {
      const res = await energyApi.buildingFloors(buildingId);
      put(res && res.ok ? res : { error: true });
    } catch (e) {
      if (isStaleScope(e)) return;
      put({ error: true });
    }
  },

  // One table as the database holds it: rows, columns, and the counts behind it.
  glTable(nodeId) {
    const reg = this.glRegister(nodeId);
    if (reg) {
      const counted = typeof reg.rows === "number";
      return {
        table: reg.table, rows: counted ? reg.rows : null, columns: (reg.columns || []).length,
        // Counted for your buildings, as they stand; no earlier figure is kept for these.
        versions: counted ? [{ label: "Current — live", rows: reg.rows, note: "every row on your buildings right now", current: true, delta: null }] : [],
        why: counted ? "" : "This record type could not be counted just now.", basis: ""
      };
    }
    const payload = this.state.glTables;
    const table = NODE_TABLE[nodeId] || nodeId;
    const found = payload && (payload.tables || []).find((t) => t.table === table);
    if (!found) {
      return {
        table: table, rows: null, columns: null, versions: [],
        why: payload
          ? "This record type is not in the database, so it has no rows to count."
          : "Reading the graph…",
        basis: (payload && payload.history_basis) || ""
      };
    }
    return {
      table: table, rows: found.rows, columns: found.columns,
      versions: found.versions || [],
      // The engine says why a table has no history; it is not re-derived here.
      why: found.error || found.why || "",
      basis: payload.history_basis || ""
    };
  },

  // ── the diagram ────────────────────────────────────────────────────────────

  // Every branch and every table that can hang off a building (graphCanvas.js).
  glTree(compliance) { return graphTree(this.state.glRegs, { compliance: compliance !== false }); },

  // The branches of one building: its own four, and of the rest only what it has records in.
  glBranches(b, tree) {
    if (!b) return [];
    const read = b.buildingId ? (this.state.glFloors || {})[b.buildingId] : null;
    return branchesOf(tree, (id) => { const c = this.glCount(b, id); return c.counted ? c.n > 0 : !!c.some; }, floorTies(read));
  },
  // The same for the building in focus, as the panels under the diagram list them. A table that
  // is on another branch already is not listed again under Floors.
  glMine(compliance) {
    return this.glBranches(this.glSelected(), this.glTree(compliance))
      .map((br) => Object.assign({}, br, { leaves: br.leaves.filter((l) => !l.tie) }));
  },

  // The branch names behind the two-letter codes, for the branches any building here has.
  glCodes(compliance) {
    const tree = this.glTree(compliance).filter((br) => !br.table);
    const rows = this.glBuildings();
    return tree.filter((br) => rows.some((b) => br.leaves.some((l) => this.glCount(b, l.id).n > 0)))
      .map((br) => " · " + br.glyph + " " + br.label.toLowerCase()).join("");
  },

  glHubs() { return placeHubs(this.glBuildings()).hubs; },

  // The diagram: circles, their names, and the lines between them. A hub for every building; its
  // branches around it; the picked branch of the picked building opened into its tables.
  glDiagram(compliance) {
    const s = this.state;
    const { hubs, w, h: height } = placeHubs(this.glBuildings());
    const sel = this.glSelected();
    const tree = this.glTree(compliance);
    const nodes = [], edges = [];
    const RAD = Math.PI / 180;
    // Names sit on the canvas's own colour, so a line passing behind one does not strike it out.
    const PLATE = "var(--color-surface)";
    const clampL = (l, width) => Math.max(6, Math.min(w - width - 6, l)) + "px";
    // Every field the canvas reads; only circles are drawn now, so the square and badge ones rest.
    const put = (n) => nodes.push(Object.assign({
      dash: "0", op: "1", glyph: "", glyphShow: "none", glyphSize: "10px", glyphFill: "transparent",
      glyphLeft: (n.cx - n.r) + "px", glyphTop: (n.cy - n.r) + "px", glyphW: (n.r * 2) + "px",
      align: "center", wrap: "nowrap", pe: "auto", font: "ui-monospace, monospace", fs: "10.5px",
      fg: "var(--color-text)", subFg: "var(--color-neutral-500)",
      circleR: n.r, rx: 0, ry: 0, rw: 0, rectOp: "0", hx: 0, hy: 0, hw: 0, haloOp: "0",
      bx: 0, by: 0, bOp: "0", bLeft: "-999px", bTop: "-999px", bText: ""
    }, n, { labelLeft: clampL(n.lx, n.lw), labelTop: n.ly + "px", labelW: n.lw + "px" }));
    const line = (x1, y1, x2, y2, r1, r2, look) => {
      const dx = x2 - x1, dy = y2 - y1, L = Math.sqrt(dx * dx + dy * dy) || 1;
      edges.push(Object.assign({ d: "M" + (x1 + (dx / L) * r1) + " " + (y1 + (dy / L) * r1) + " L" + (x2 - (dx / L) * r2) + " " + (y2 - (dy / L) * r2), dash: "0" }, look));
    };

    placeShared(hubs).forEach((sh) => {
      const mine = !!sel && sh.links.indexOf(sel.key) > -1;
      const shown = s.gTable === sh.id && mine;
      sh.links.forEach((key) => {
        const h = hubs.find((x) => x.key === key), on = !!sel && key === sel.key;
        // The hubs beside it, and the picked one wherever it is. Twenty lines to the far ends of
        // the canvas ran through buildings they have nothing to do with; pressing it shows all.
        if (!on && !shown && Math.hypot(h.cx - sh.cx, h.cy - sh.cy) > 700) return;
        line(h.cx, h.cy, sh.cx, sh.cy, h.r + 6, sh.r, { stroke: on ? "var(--color-accent)" : "var(--color-neutral-700)", w: on ? "2" : "1.3", dash: "3 6", op: on ? "0.9" : "0.5" });
      });
      put({
        cx: sh.cx, cy: sh.cy, r: sh.r, fill: mine ? "var(--color-accent-900)" : "var(--color-bg)",
        stroke: mine ? "var(--color-accent)" : "var(--color-neutral-700)", sw: mine ? "2" : "1.3",
        lx: sh.cx - sh.r + 6, ly: sh.cy - 18, lw: sh.r * 2 - 12, wrap: "normal", font: "var(--font-body)", fs: "11px",
        fg: mine ? "var(--color-text)" : "var(--color-neutral-300)",
        label: sh.label, sub: sh.sub + " · " + sh.links.length + " hubs", click: () => this.setState({ gTable: sh.id })
      });
    });

    hubs.forEach((h) => {
      const b = h.b, on = !!sel && h.key === sel.key;
      const r = on ? h.r + 6 : h.r;
      const pick = (more) => () => this.setState(Object.assign({ gBuilding: h.name, gBuildingKey: h.key }, more));
      const branches = this.glBranches(b, tree);
      const ring = branchRing(h, branches.length);
      put({
        cx: h.cx, cy: h.cy, r, fill: on ? "var(--color-accent)" : "var(--color-accent-900)", stroke: "var(--color-accent)", sw: on ? "2.6" : "1.6",
        lx: h.cx - r + 10, ly: h.cy - 24, lw: r * 2 - 20, wrap: "normal", font: "var(--font-body)", fs: on ? "13px" : "12px",
        fg: on ? "var(--accent-ink)" : "var(--color-text)", subFg: on ? "var(--accent-ink)" : "var(--color-neutral-500)",
        label: h.name,
        // The building's own key and its floor count as recorded, not as computed.
        sub: (b.code || b.id || "") + (typeof b.floors === "number" ? " · " + b.floors + "f" : ""),
        click: () => this.glPick(h.key)
      });
      branches.forEach((k, i) => {
        const a = ring.ang[i] * RAD;
        const cx = h.cx + Math.cos(a) * ring.sat, cy = h.cy - Math.sin(a) * ring.sat;
        const kOn = on && s.gChild === k.id;
        const rr = kOn ? 27 : on ? 23 : 18;
        const t = k.table ? GRAPH.find((g) => g.id === k.id) : null;
        const gathered = k.table ? 0 : k.leaves.reduce((n, l) => n + this.glCount(b, l.id).n, 0);
        line(h.cx, h.cy, cx, cy, r, rr, { stroke: "var(--color-accent)", w: kOn ? "2.2" : on ? "1.5" : "1.2", op: on ? "1" : "0.55" });
        put({
          cx, cy, r: rr, fill: kOn ? "var(--color-accent)" : "var(--color-bg)", stroke: "var(--color-accent)", sw: kOn ? "2.4" : on ? "1.5" : "1.2", op: on ? "1" : "0.66",
          glyph: k.glyph, glyphShow: "flex", glyphSize: on ? "10px" : "9px", glyphFill: kOn ? "var(--accent-ink)" : "var(--color-accent)",
          lx: cx - 66, ly: cy + rr + 5, lw: 132, pe: on ? "auto" : "none",
          label: on ? (t ? t.tbl : k.label.toLowerCase()) : "",
          // The relation, and beside it what this building actually has on that branch — "?"
          // where nobody counted it, which is not the same as none.
          plate: on ? PLATE : "",
          sub: on && !kOn ? (k.table ? k.rel + " · " + this.glCountText(b, k.id) : NUM(gathered) + (gathered === 1 ? " record" : " records")) : "",
          click: pick({ gChild: k.id, gTable: k.table ? k.id : k.leaves[0].id })
        });
        if (!kOn) return;
        const nameOf = (l) => (GRAPH.find((g) => g.id === l.id) || { tbl: l.id }).tbl;
        fan(h, ring, i, k.leaves.map(nameOf)).forEach((at, j) => {
          const sb = k.leaves[j];
          line(cx, cy, at.cx, at.cy, rr, 16, { stroke: "var(--color-accent)", w: "1.5", dash: "3 4", op: "0.9" });
          const tOn = s.gTable === sb.id; // the table the panels below are showing
          put({
            cx: at.cx, cy: at.cy, r: 16, fill: tOn ? "var(--color-accent)" : "var(--color-accent-900)", stroke: "var(--color-accent)", sw: "1.3", dash: tOn ? "0" : "3 3",
            glyph: sb.glyph, glyphShow: "flex", glyphSize: "9px", glyphFill: tOn ? "var(--accent-ink)" : "var(--color-accent)", plate: PLATE,
            lx: at.cx - 86, ly: at.cy + 21, lw: 172,
            label: nameOf(sb), sub: (sb.on ? sb.on + " · " : "") + (sb.tie ? NUM(sb.n) : this.glCountText(b, sb.id)),
            click: () => this.setState({ gTable: sb.id })
          });
        });
      });
    });
    return { gSize: { w, h: height }, gNodes: nodes, gEdges: edges };
  },

  // The canvas is wider and taller than its box, so the box follows what is picked: it opens on
  // the building in focus, glides to another when one is picked (a table row, the scope bar, a
  // hub), and leans towards a branch when it is opened, so its tables are in view. Reading the
  // register again moves nothing: only a new pick does.
  glBox() {
    if (!this._glBoxRef) this._glBoxRef = (el) => { this._glBoxEl = el; this._glAt = null; if (el) this.glCentre(); };
    return this._glBoxRef;
  },
  glCentre() {
    const el = this._glBoxEl, b = this.glSelected(), s = this.state;
    if (!el || !b) return;
    const h = this.glHubs().find((x) => x.key === b.key);
    if (!h) return;
    // Where the hub is counts too: narrowing the scope leaves fewer buildings, placed afresh.
    const at = [b.key, s.gChild || "", h.cx, h.cy].join("|");
    if (this._glAt === at) return;
    const moved = !!this._glAt;
    this._glAt = at;
    const branches = this.glBranches(b, this.glTree(true)), i = branches.findIndex((k) => k.id === s.gChild);
    const ring = branchRing(h, branches.length), a = i < 0 ? 0 : (ring.ang[i] * Math.PI) / 180;
    // How far the opened tables reach decides how far to lean.
    const lean = i < 0 ? 0 : branches[i].leaves.length > 4 ? 250 : 130;
    const left = h.cx + Math.cos(a) * lean - el.clientWidth / 2, top = h.cy - Math.sin(a) * lean - el.clientHeight / 2;
    const still = typeof window !== "undefined" && window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    if (typeof el.scrollTo === "function") el.scrollTo({ left, top, behavior: moved && !still ? "smooth" : "auto" });
    else { el.scrollLeft = left; el.scrollTop = top; }
  },

  glNote() {
    const n = this.glBuildings().length;
    if (!n) return this.bldIsLive() ? "No buildings on the register yet — nothing to draw." : "Reading the buildings…";
    return n + (n === 1 ? " building" : " buildings") + " on the register, all drawn."
      + (!this.state.glRegs && !this.state.glRegsError ? " Reading leasing, finance, staff and the other records…" : "")
      + (this.state.glRegsError ? " Leasing, finance, staff and the other records could not be read just now." : "");
  }
};
