package write

import "testing"

// Uploaded with no building selected (the Migration page, a chat attachment with nothing picked),
// a workbook for ONE building still names it: its Buildings sheet has one row. Rows that name no
// building of their own - contracts, plans, parts - are filed under that building, exactly as if
// it had been selected. Two or more buildings in the sheet, or one not on record, and nothing is
// guessed.

func TestWithNoSelectionTheOneBuildingTheFileNamesIsUsed(t *testing.T) {
	e := newEnv(t, seedBuilding(), seedVendor())
	tables := append([]tbl{{"Buildings", []string{"building_code", "name"}, [][]any{{"B-101", "Harbour Point"}}}},
		selectionTables()...)
	routing := map[string]string{"Buildings": "buildings"}
	for k, v := range selectionRouting {
		routing[k] = v
	}
	e.mustRun(e.job("apply", routing, tables...))
	if got := e.str("SELECT building_id::text FROM plenum_cafm.vendor_contracts WHERE contract_name = 'Mechanical PM'"); got != b101 {
		t.Fatalf("contract building: %s", got)
	}
	if got := e.str("SELECT building_id::text FROM plenum_cafm.spare_parts WHERE part_code = 'P-1'"); got != b101 {
		t.Fatalf("part building: %s", got)
	}
}

func TestTwoBuildingsInTheFileAreNotGuessedBetween(t *testing.T) {
	e := newEnv(t, seedBuilding(), seedVendor(),
		"INSERT INTO plenum_cafm.buildings (building_id, organization_id, name, building_code) VALUES "+
			"('00000000-0000-4000-8000-0000000b0102', '"+org+"', 'Ashgrove Court', 'B-102')")
	tables := append([]tbl{{"Buildings", []string{"building_code", "name"},
		[][]any{{"B-101", "Harbour Point"}, {"B-102", "Ashgrove Court"}}}}, selectionTables()...)
	routing := map[string]string{"Buildings": "buildings"}
	for k, v := range selectionRouting {
		routing[k] = v
	}
	e.mustRun(e.job("apply", routing, tables...))
	if e.hasColumn("vendor_contracts", "building_id") {
		if got := e.str("SELECT building_id::text FROM plenum_cafm.vendor_contracts WHERE contract_name = 'Mechanical PM'"); got != "<nil>" {
			t.Fatalf("guessed between two buildings: %s", got)
		}
	}
}

func TestASelectionAlwaysOutranksTheFile(t *testing.T) {
	const b102 = "00000000-0000-4000-8000-0000000b0102"
	e := newEnv(t, seedBuilding(), seedVendor(),
		"INSERT INTO plenum_cafm.buildings (building_id, organization_id, name, building_code) VALUES "+
			"('"+b102+"', '"+org+"', 'Ashgrove Court', 'B-102')")
	tables := append([]tbl{{"Buildings", []string{"building_code", "name"}, [][]any{{"B-101", "Harbour Point"}}}},
		selectionTables()...)
	routing := map[string]string{"Buildings": "buildings"}
	for k, v := range selectionRouting {
		routing[k] = v
	}
	job := e.job("apply", routing, tables...)
	job.DefaultBuildingID = b102
	e.mustRun(job)
	if got := e.str("SELECT building_id::text FROM plenum_cafm.vendor_contracts WHERE contract_name = 'Mechanical PM'"); got != b102 {
		t.Fatalf("contract building: %s, want the selected one", got)
	}
}
