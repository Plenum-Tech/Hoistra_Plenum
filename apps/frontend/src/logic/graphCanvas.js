// graphCanvas — what hangs off a building on the Hoist Graph, and where each circle goes.
//
// The diagram is the one it has always been (Hussain, 25 Dec 2026: "it should be like before"):
// a hub for a building, its branches as satellites around it, and the picked branch opened into
// the tables under it. Two things grew:
//
//   buildings  every one on the register has a hub; there were five hand-placed positions.
//   branches   leasing, finance, projects, staff, affordable, energy and the building's own
//              record join floors, assets, documents and contracts, on the buildings that have
//              them. A building with none of them looks exactly as it did.
//
// Pure: rows and counts in, positions out. graphLive.js gives each circle its look and its press.

// The graph's own branches, always drawn. `id` is the node id the page uses (constants.js
// GRAPH); `on` is the key that ties a table to its parent.
const CORE = {
  floors: { id: 'floor', label: 'Floors', glyph: 'FL', rel: ':HAS_FLOOR',
    leaves: [{ id: 'space', label: 'Spaces', glyph: 'SP', rel: ':CONTAINS_SPACE', on: 'FK floor_id' }] },
  assets: { id: 'asset', label: 'Assets', glyph: 'AS', rel: ':HAS_ASSET',
    leaves: [
      { id: 'equipment', label: 'Equipment', glyph: 'EQ', rel: ':HAS_EQUIPMENT', on: 'FK asset_id' },
      { id: 'meter', label: 'Meters', glyph: 'ME', rel: ':METERED_BY', on: 'FK asset_id' },
      { id: 'workorder', label: 'Work orders', glyph: 'WO', rel: ':ASSIGNED_TO', on: '2 FKs' }
    ] },
  documents: { id: 'document', label: 'Documents', glyph: 'DO', rel: ':HAS_DOC',
    leaves: [{ id: 'certificate', label: 'Certificates', glyph: 'CE', rel: ':EVIDENCES', on: 'FK document_id' }] },
  contracts: { id: 'contract', label: 'Contracts', glyph: 'CO', rel: ':UNDER_CONTRACT',
    leaves: [
      { id: 'workorder', label: 'Work orders', glyph: 'WO', rel: ':RAISED_UNDER', on: 'FK contract_id' },
      { id: 'invoice', label: 'Invoices', glyph: 'IN', rel: ':INVOICED_BY', on: 'FK vendor_id' }
    ] }
};
const ORDER = ['floors', 'assets', 'documents', 'contracts', 'leasing', 'finance', 'projects', 'staff', 'affordable', 'energy', 'record'];
// The Compliance module's own; an instance without that module does not show them.
const COMPLIANCE = { certificate: true, building_violations: true, regulatory_filings: true };
// The column that names a parent, where the child carries it.
const KEY_OF = {
  units: 'unit_id', leases: 'lease_id', energy_meters: 'meter_id', loans: 'loan_id',
  insurance_policies: 'policy_id', capex_projects: 'project_id', employees: 'employee_id',
  affordable_programs: 'program_id', agency_inspections: 'inspection_id'
};

export function glyphOf(label) {
  const words = String(label || '').split(/\s+/).filter(Boolean);
  return ((words.length > 1 ? words[0][0] + words[1][0] : (words[0] || '').slice(0, 2)) || '··').toUpperCase();
}

function linkOf(reg) {
  const cols = (reg.columns || []).map((c) => c.name);
  const key = KEY_OF[reg.parent];
  if (key && cols.indexOf(key) > -1) return 'FK ' + key;
  const own = ['building_id', 'asset_id', 'meter_id', 'building_code'].find((c) => cols.indexOf(c) > -1);
  return own ? 'FK ' + own : '';
}

// Every branch with every table that can hang off it, parents before their children. `payload`
// is the registers read, or null while it is not in: the graph's own four stand without it.
export function graphTree(payload, opts) {
  const cc = !opts || opts.compliance !== false;
  const regs = ((payload && payload.registers) || []).filter((r) => cc || !COMPLIANCE[r.table]);
  const label = {};
  ((payload && payload.groups) || []).forEach((g) => { label[g.key] = g.label; });
  return ORDER.map((key) => {
    const core = CORE[key];
    const mine = regs.filter((r) => r.group === key);
    if (!core && !mine.length) return null;
    const leaves = core ? core.leaves.filter((l) => cc || !COMPLIANCE[l.id]).map((l) => Object.assign({ parent: null }, l)) : [];
    const walk = (parent) => mine.filter((r) => (r.parent || null) === parent).forEach((r) => {
      leaves.push({ id: r.table, label: r.label, glyph: glyphOf(r.label), rel: '', on: linkOf(r), parent, register: r });
      walk(r.table);
    });
    walk(null);
    const name = core ? core.label : label[key] || key;
    return { key, id: core ? core.id : 'group:' + key, table: !!core, label: name, glyph: core ? core.glyph : glyphOf(name), rel: core ? core.rel : '', leaves };
  }).filter(Boolean);
}

// What is tied to a building's floors, beside its spaces: the kinds the floors read reports,
// each with how many of it stand on some floor.
const ON_FLOOR = [
  ['units', 'units', 'UN', 'units', 'floor label'], ['leases', 'leases', 'LE', 'leases', 'via units'],
  ['tenants', 'tenants', 'TE', 'tenants', 'via leases'], ['assets', 'asset', 'AS', 'assets', 'via sections'],
  ['work_orders', 'workorder', 'WO', 'work_orders', 'via assets'], ['energy_meters', 'energy_meters', 'EM', 'energy_meters', 'via sections']
];
export function floorTies(read) {
  const floors = (read && read.floors) || [];
  return ON_FLOOR.map(([key, id, glyph, label, on]) => ({
    id, glyph, label, on, rel: 'on a floor', parent: null, tie: true,
    n: floors.reduce((t, f) => t + ((f.counts || {})[key] || 0), 0)
  })).filter((x) => x.n > 0);
}

// The branches one building shows: its own four as they always were, and of the rest only what
// it has records in. `has(id)` answers whether it has any.
export function branchesOf(tree, has, ties) {
  return tree.map((b) => {
    const leaves = b.leaves.filter((l) => !l.register || has(l.id))
      .concat(b.key === 'floors' ? ties || [] : []);
    return b.table || leaves.length ? Object.assign({}, b, { leaves }) : null;
  }).filter(Boolean);
}

// ── where things go ────────────────────────────────────────────────────────────────────

const COLS = 3, COL_W = 920, ROW_H = 860, MARGIN = 640;
// The five hubs the diagram was drawn with, for their sizes and the way their branches lean.
const PATTERN = [
  { r: 62, sat: 176, ang: [96, 142, 188, 234] }, { r: 56, sat: 164, ang: [40, 86, 132, 356] },
  { r: 56, sat: 164, ang: [186, 232, 278, 324] }, { r: 58, sat: 170, ang: [30, 76, 122, 336] },
  { r: 54, sat: 200, ang: [242, 300, 358, 184] }
];

// Every building a hub, in three staggered columns, those held to one standard side by side.
export function placeHubs(rows) {
  const size = {};
  (rows || []).forEach((b) => { size[b.std] = (size[b.std] || 0) + (b.std && b.std !== '—' ? 1 : 0); });
  const order = (rows || []).slice().sort((a, b) => (size[b.std] || 0) - (size[a.std] || 0)
    || String(a.std).localeCompare(String(b.std)) || a.name.localeCompare(b.name));
  const cols = Math.min(COLS, Math.max(1, order.length));
  const hubs = order.map((b, i) => {
    const col = i % cols, row = Math.floor(i / cols), p = PATTERN[i % PATTERN.length];
    return { key: b.key, name: b.name, b, cx: MARGIN + col * COL_W, cy: MARGIN - 60 + row * ROW_H + (col % 2) * (ROW_H / 2), r: p.r, sat: p.sat, ang: p.ang };
  });
  return {
    hubs, w: MARGIN * 2 + (cols - 1) * COL_W,
    h: hubs.reduce((m, h) => Math.max(m, h.cy), 0) + MARGIN - 40
  };
}

// The angles a hub's branches sit at. Four keep the lean they were drawn with; more share the
// whole circle, a little further out so their names clear each other.
export function branchRing(hub, n) {
  if (n <= hub.ang.length) return { sat: hub.sat, ang: hub.ang.slice(0, n) };
  const start = 90;
  return { sat: n > 7 ? 216 : 196, ang: Array.from({ length: n }, (_, i) => (start + (i * 360) / n) % 360) };
}

// The room a circle's name takes under it, near enough to keep names off each other.
function nameBox(x, y, r, name) {
  const half = Math.max(String(name || '').length * 6.4 + 12, 124) / 2; // and the margin its plate keeps
  return { l: x - half, r: x + half, t: y + r + 5, b: y + r + 31 };
}
const meet = (a, b) => Math.min(a.r, b.r) - Math.max(a.l, b.l) > 2 && Math.min(a.b, b.b) - Math.max(a.t, b.t) > 2;
const over = (c, r, b) => Math.hypot(c.cx - Math.max(b.l, Math.min(c.cx, b.r)), c.cy - Math.max(b.t, Math.min(c.cy, b.b))) < r;

// The tables under the picked branch (`at` in `ring`), beyond it. Up to four sit on one arc round
// the building as they always did. More open out from the branch's own circle, so no line runs
// behind a branch beside it, and each slides along its line until its name is clear.
export function fan(hub, ring, at, names) {
  const RAD = Math.PI / 180, n = names.length, ang = ring.ang[at];
  const spot = (deg, d, from) => ({ cx: from.cx + Math.cos(deg * RAD) * d, cy: from.cy - Math.sin(deg * RAD) * d });
  if (n <= 4) {
    const step = n === 4 ? 36 : 48;
    return names.map((_, j) => spot(ang + (j - (n - 1) / 2) * step, ring.sat + 158, hub));
  }
  const branch = spot(ang, ring.sat, hub);
  const beside = ring.ang.map((x) => spot(x, ring.sat, hub));
  const placed = [];
  names.forEach((name, j) => {
    const deg = ang + (j - (n - 1) / 2) * (140 / (n - 1)), home = j % 2 ? 310 : 190;
    const clashes = (c) => {
      const box = nameBox(c.cx, c.cy, 16, name);
      return placed.filter((o) => meet(box, o.box) || over(o, 18, box) || over(c, 18, o.box)).length
        + beside.filter((o) => over(o, 25, box) || (o !== beside[at] && (meet(box, nameBox(o.cx, o.cy, 23, '')) || over(c, 18, nameBox(o.cx, o.cy, 23, ''))))).length;
    };
    let best = null;
    for (let d = 170; d <= 370; d += 10) {
      const c = spot(deg, d, branch), cost = clashes(c) * 1000 + Math.abs(d - home);
      if (!best || cost < best.cost) best = Object.assign(c, { cost });
    }
    placed.push(Object.assign(best, { box: nameBox(best.cx, best.cy, 16, name) }));
  });
  return placed.map((c) => ({ cx: c.cx, cy: c.cy }));
}

// A standard two or more buildings are held to: one circle between them, clear of every hub.
export function placeShared(hubs) {
  const by = {};
  hubs.forEach((h) => { const std = h.b.std; if (std && std !== '—') (by[std] = by[std] || []).push(h); });
  const taken = [];
  return Object.keys(by).filter((std) => by[std].length > 1).map((std) => {
    const mine = by[std];
    const mx = mine.reduce((t, h) => t + h.cx, 0) / mine.length, my = mine.reduce((t, h) => t + h.cy, 0) / mine.length;
    // The gaps between three hubs, the nearest to the middle of the ones it joins.
    const gaps = [];
    hubs.forEach((h) => {
      [[COL_W * 0.4, ROW_H / 2], [COL_W * 0.6, 0]].forEach(([dx, dy]) => gaps.push({ cx: h.cx + dx, cy: h.cy + dy }));
    });
    const room = (g) => hubs.every((h) => Math.hypot(h.cx - g.cx, h.cy - g.cy) > 330) && taken.every((t) => Math.hypot(t.cx - g.cx, t.cy - g.cy) > 200);
    const at = gaps.filter(room).sort((a, b) => Math.hypot(a.cx - mx, a.cy - my) - Math.hypot(b.cx - mx, b.cy - my))[0] || { cx: mx, cy: my };
    taken.push(at);
    return { id: 'pack', label: std, sub: 'pack', cx: at.cx, cy: at.cy, r: 46, links: mine.map((h) => h.key) };
  });
}
