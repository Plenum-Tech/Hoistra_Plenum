package write

import "testing"

// A meter register that names each meter by its own reference and carries the utility's supply
// number beside it: the meter is written under the supply number (a meter is identified by it),
// and the readings, which name the reference, used to find nothing - so a second, undescribed
// meter was created for them at the database's default tariff, and the described one stayed
// empty. 27 Nov 2026: two such twins on every building workbook (B-304..B-306, B-741..B-743),
// gas priced at 0.28 instead of 0.0324.

func meterRegister() []tbl {
	return []tbl{
		{"Energy_Meters", []string{"meter_ref", "building_code", "meter_type", "mpan", "mprn", "is_sub_meter", "tariff_gbp_per_kwh"},
			[][]any{
				{"PT-B-101-E0", "B-101", "electricity", "702415938", nil, "false", "0.262"},
				{"PT-B-101-G1", "B-101", "gas", nil, "40918273", "false", "0.0495"},
				{"PT-B-101-E-F02", "B-101", "electricity", "PT-B-101-E-F02", nil, "true", "0.262"},
			}},
		{"Meter_Readings", []string{"meter_ref", "building_code", "meter_type", "reading_at", "consumption_kwh", "period_minutes"},
			[][]any{
				{"PT-B-101-E0", "B-101", "electricity", "2026-11-26T00:00:00Z", "75", "30"},
				{"PT-B-101-E0", "B-101", "electricity", "2026-11-26T00:30:00Z", "74", "30"},
				{"PT-B-101-G1", "B-101", "gas", "2026-11-26T00:00:00Z", "40", "30"},
				{"PT-B-101-E-F02", "B-101", "electricity", "2026-11-26T00:00:00Z", "9", "30"},
			}},
	}
}

var meterRouting = map[string]string{"Energy_Meters": "energy_meters", "Meter_Readings": "meter_readings"}

func TestReadingsThatNameAMetersOwnReferenceLandOnThatMeter(t *testing.T) {
	e := newEnv(t, seedBuilding())
	e.mustRun(e.job("apply", meterRouting, meterRegister()...))
	if n := e.count("SELECT count(*) FROM plenum_cafm.energy_meters WHERE building_id = '" + b101 + "'"); n != 3 {
		t.Fatalf("meters: %d, want the 3 in the register and no twins", n)
	}
	if n := e.count("SELECT count(*) FROM plenum_cafm.meter_readings r JOIN plenum_cafm.energy_meters m ON m.id = r.meter_id " +
		"WHERE m.mpan = '702415938'"); n != 2 {
		t.Fatalf("readings on the described electricity meter: %d", n)
	}
	if got := e.str("SELECT m.tariff_gbp_per_kwh::text FROM plenum_cafm.meter_readings r JOIN plenum_cafm.energy_meters m " +
		"ON m.id = r.meter_id WHERE m.mprn = '40918273' LIMIT 1"); got != "0.049500" {
		t.Fatalf("gas readings priced at %s, not the register's tariff", got)
	}
	if n := e.count("SELECT count(*) FROM plenum_cafm.meter_readings r JOIN plenum_cafm.energy_meters m ON m.id = r.meter_id " +
		"WHERE m.mpan = 'PT-B-101-E-F02'"); n != 1 {
		t.Fatalf("readings on the sub-meter: %d", n)
	}
}

func TestAReferenceTwoMetersShareIsNotGuessedAt(t *testing.T) {
	e := newEnv(t, seedBuilding())
	tables := meterRegister()
	tables[0].rows = append(tables[0].rows, []any{"PT-B-101-E0", "B-101", "electricity", "999000111", nil, "false", "0.262"})
	e.mustRun(e.job("apply", meterRouting, tables...))
	// PT-B-101-E0 names two supplies: its readings are not put on either of them.
	for _, mpan := range []string{"702415938", "999000111"} {
		if n := e.count("SELECT count(*) FROM plenum_cafm.meter_readings r JOIN plenum_cafm.energy_meters m ON m.id = r.meter_id "+
			"WHERE m.mpan = $1", mpan); n != 0 {
			t.Fatalf("an ambiguous reference was placed on %s: %d readings", mpan, n)
		}
	}
}
