package write

import (
	"context"
	"fmt"

	"hoistra/engine/internal/cell"
	"hoistra/engine/internal/pystr"
	"hoistra/engine/internal/resolve"
	"hoistra/engine/internal/rules"
)

// truthyStr is `str(v or "")`: "" for any falsy value.
func truthyStr(v cell.Cell) string {
	if !v.Truthy() {
		return ""
	}
	return v.PyStr()
}

// tableMemo remembers, for one source table, the lookups that found nothing. write_node resolves
// every row of a table before it inserts any of them, so within that pass nothing it looks up can
// appear: a miss stays a miss. Python's ReferenceResolver keeps reference misses the same way
// (begin_table, 29 Oct 2026); its section and meter lookups still repeat, with the same answers.
type tableMemo struct {
	section map[[2]string]bool
	meter   map[string]bool
	ref     map[[3]string]bool // value: the miss was two matches, not none
}

func newTableMemo() *tableMemo {
	return &tableMemo{section: map[[2]string]bool{}, meter: map[string]bool{}, ref: map[[3]string]bool{}}
}

func memoKey(s string) string { return pystr.Lower(pystr.Strip(s)) }

// section is write_node._section_for.
func (w *writer) section(ctx context.Context, m *tableMemo, building cell.Cell, hint string) string {
	b := truthyStr(building)
	if b == "" || hint == "" {
		return ""
	}
	k := [2]string{b, memoKey(hint)}
	if m.section[k] {
		return ""
	}
	id, ok := w.res.Section(ctx, b, hint)
	if !ok {
		m.section[k] = true
	}
	return id
}

// meterFind is MeterResolver.find.
func (w *writer) meterFind(ctx context.Context, m *tableMemo, hint string) string {
	k := memoKey(hint)
	if k == "" || m.meter[k] {
		return ""
	}
	id, ok := w.res.MeterFind(ctx, hint)
	if !ok {
		m.meter[k] = true
	}
	return id
}

// reference is ReferenceResolver.resolve. A remembered miss records the hint and, as in Python,
// costs no read.
func (w *writer) reference(ctx context.Context, m *tableMemo, column, hint, building string) string {
	bld := ""
	if ref, ok := w.spec.Reference(column); ok && ref.WithinBuilding {
		bld = memoKey(building)
	}
	k := [3]string{column, memoKey(hint), bld}
	if k[1] == "" {
		return ""
	}
	if ambiguous, missed := m.ref[k]; missed {
		if ambiguous {
			w.res.RefAmbiguous = append(w.res.RefAmbiguous, column+"="+hint)
		} else {
			if w.res.RefUnresolved[column] == nil {
				w.res.RefUnresolved[column] = map[string]bool{}
			}
			w.res.RefUnresolved[column][hint] = true
		}
		return ""
	}
	before := len(w.res.RefAmbiguous)
	id, ok := w.res.Reference(ctx, column, hint, building)
	if !ok {
		m.ref[k] = len(w.res.RefAmbiguous) > before
	}
	return id
}

// resolveRows is the second half of write_node's per-row pass: building, section, floor, meter and
// reference links, for every row of the table, before any of it is inserted.
func (w *writer) resolveRows(ctx context.Context, p *tablePlan) []*rules.Row {
	spec := &w.spec
	t := p.dest
	memo := newTableMemo()
	out := make([]*rules.Row, len(p.norm))
	for i, raw := range p.src.rows {
		safe := p.norm[i].Copy()
		hint := ""
		filed := spec.FilesUnderBuilding(t, w.defaultBuilding)
		if spec.IsBuildingHintTable(t) || filed {
			hint, _ = rules.BuildingHint(spec, raw)
		}
		// p.cols, not p.resolveCols: a column prepare added this run (building_id on a table
		// filed under the selected building) is linked like one that was already there.
		if filed && p.cols["building_id"] && !rules.LooksLikeUUID(safe.Get("building_id")) {
			bid := ""
			if hint != "" {
				bid, _ = w.res.Building(ctx, hint)
			}
			if bid == "" && spec.IsBuildingViaAsset(t) {
				bid, _ = w.res.AssetBuilding(ctx, pystr.Strip(truthyStr(safe.Get("asset_id"))))
			}
			if bid == "" {
				bid = w.defaultBuilding
			}
			if bid != "" {
				safe.Set("building_id", cell.Of(bid))
				w.buildingsLinked++
			} else {
				safe.Pop("building_id")
			}
		}
		if t != "building_sections" && p.resolveCols["section_id"] && !rules.LooksLikeUUID(safe.Get("section_id")) {
			sh, _ := rules.SectionHint(spec, raw)
			if sid := w.section(ctx, memo, safe.Get("building_id"), sh); sid != "" {
				safe.Set("section_id", cell.Of(sid))
			} else {
				safe.Pop("section_id")
			}
		}
		if t == "building_sections" && p.resolveCols["floor_id"] && !rules.LooksLikeUUID(safe.Get("floor_id")) {
			fh, _ := rules.FloorHint(spec, raw)
			if fid, ok := w.res.Floor(ctx, truthyStr(safe.Get("building_id")), fh); ok {
				safe.Set("floor_id", cell.Of(fid))
			} else {
				safe.Pop("floor_id")
			}
		}
		if t == "energy_meters" {
			if !rules.LooksLikeUUID(safe.Get("id")) {
				if mh, _ := rules.MeterHint(spec, raw); mh != "" {
					if known := w.meterFind(ctx, memo, mh); known != "" {
						safe.Set("id", cell.Of(known))
						w.metersMatched++
					}
				}
			}
			if v := safe.Get("is_sub_meter"); v.IsNone() || (v.K == cell.Str && v.S == "") {
				safe.Set("is_sub_meter", cell.OfBool(rules.IsSubMeterFor(spec, raw)))
			}
			if !safe.Get("meter_type").Truthy() {
				safe.Set("meter_type", cell.Of(rules.MeterTypeFor(spec, raw)))
			}
		}
		for _, ref := range spec.References {
			col := ref.Column
			if !p.resolveCols[col] || !ref.AppliesTo(t) {
				continue
			}
			if rules.LooksLikeUUID(safe.Get(col)) {
				// An id the row carries is written as it stands — unless it names a retired vendor,
				// which keeps its id after a delete. Dropped and reported, as write_node does.
				if !w.res.Linkable(ctx, col, safe.Get(col).PyStr()) {
					safe.Pop(col)
				}
				continue
			}
			rid := ""
			if rh, _ := rules.ReferenceHint(spec, col, raw); rh != "" {
				rid = w.reference(ctx, memo, col, rh, truthyStr(safe.Get("building_id")))
			}
			if rid != "" {
				safe.Set(col, cell.Of(rid))
			} else {
				safe.Pop(col)
			}
		}
		popGenerated(p, safe)
		if t == "meter_readings" && !rules.LooksLikeUUID(safe.Get("meter_id")) {
			mh, _ := rules.MeterHint(spec, raw)
			mid, mbid := "", ""
			// A reference the run's meter register gives to a supply number is that meter; one
			// it gives to two supplies is not guessed at (reported as ambiguous, row unplaced).
			ambiguous := false
			if a, ok := w.meterAlias(mh); ok && mh != "" {
				if a == "" {
					ambiguous = true
					w.res.MeterAmbiguous = append(w.res.MeterAmbiguous, pystr.Lower(pystr.Strip(mh)))
				} else {
					mh = a
				}
			}
			if mh != "" && !ambiguous {
				mpan, mprn := rules.SupplyNumbers(spec, raw)
				if hint != "" {
					mbid, _ = w.res.Building(ctx, hint)
				}
				if mbid == "" {
					mbid = w.defaultBuilding
				}
				sh, _ := rules.SectionHint(spec, raw)
				sid := w.section(ctx, memo, cell.Of(mbid), sh)
				mid, _ = w.res.MeterResolve(ctx, mh, resolve.MeterSpec{BuildingID: mbid,
					MeterType: rules.MeterTypeFor(spec, raw), MPAN: mpan, MPRN: mprn, SectionID: sid,
					IsSubMeter: rules.IsSubMeterFor(spec, raw)})
			}
			if mid != "" {
				safe.Set("meter_id", cell.Of(mid))
				w.metersLinked++
			} else {
				if !w.unlinkedReported {
					w.unlinkedReported = true
					w.logf("warning", unlinkedMessage(t, mh, hint, mbid))
				}
				safe.Pop("meter_id")
			}
		}
		out[i] = safe
		w.progress("resolve", t, i+1, len(p.norm))
	}
	return out
}

// unlinkedMessage is the one warning write_node logs for a reading it cannot place.
func unlinkedMessage(table, mh, hint, mbid string) string {
	r := func(s string) string {
		if s == "" {
			return "None"
		}
		return pyRepr(s)
	}
	why := ""
	switch {
	case mh == "":
		why = "No reference in the row"
	case mbid == "":
		why = "No building, so a meter cannot be created"
	default:
		why = "Lookup and create both returned nothing"
	}
	return fmt.Sprintf("[Node 9] %s: no meter for this row, so meter_id is null and the row cannot be written — "+
		"meter reference %s, building hint %s, resolved building %s. %s", table, r(mh), r(hint), r(mbid), why)
}

// popGenerated is write_node's db_generated_cols: a column the database computes (GENERATED ALWAYS
// AS ... STORED) is never sent - a value for it fails the row (11 Dec 2026).
func popGenerated(p *tablePlan, safe *rules.Row) {
	for c, ci := range p.colInfo {
		if ci != nil && ci.Generated {
			safe.Pop(c)
		}
	}
}
