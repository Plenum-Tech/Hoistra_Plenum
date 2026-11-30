package write

import "testing"

// A building selected at upload files every row the file writes under that building, except
// company-wide master data. The Python writer has done this since 6 Oct 2026
// (write_node.files_under_building); the engine applied the selection to five tables only, so on
// 27 Nov 2026 three US building workbooks wrote 15 contracts and ~50 maintenance plans each with
// no building at all.

const vendorAcme = "00000000-0000-4000-8000-0000000c0001"

func seedVendor() string {
	return "INSERT INTO plenum_cafm.vendors (id, organization_id, vendor_name, vendor_code) VALUES ('" +
		vendorAcme + "', '" + org + "', 'Acme Mechanical', 'ACME')"
}

func (e *env) hasColumn(table, col string) bool {
	return e.count("SELECT count(*) FROM information_schema.columns WHERE table_schema = 'plenum_cafm' "+
		"AND table_name = $1 AND column_name = $2", table, col) == 1
}

func selectionTables() []tbl {
	return []tbl{
		{"Vendors", []string{"vendor_code", "vendor_name"}, [][]any{{"BETA", "Beta Electrical"}}},
		{"Contracts", []string{"contract_name", "vendor_code", "status"}, [][]any{{"Mechanical PM", "ACME", "active"}}},
		{"Parts", []string{"part_code", "part_name"}, [][]any{{"P-1", "AHU filter set"}}},
	}
}

var selectionRouting = map[string]string{"Vendors": "vendors", "Contracts": "vendor_contracts", "Parts": "spare_parts"}

func TestASelectedBuildingFilesContractsAndPartsUnderIt(t *testing.T) {
	e := newEnv(t, seedBuilding(), seedVendor())
	job := e.job("apply", selectionRouting, selectionTables()...)
	job.DefaultBuildingID = b101
	e.mustRun(job)

	if got := e.str("SELECT building_id::text FROM plenum_cafm.vendor_contracts WHERE contract_name = 'Mechanical PM'"); got != b101 {
		t.Fatalf("contract building: %s", got)
	}
	if got := e.str("SELECT vendor_id::text FROM plenum_cafm.vendor_contracts WHERE contract_name = 'Mechanical PM'"); got != vendorAcme {
		t.Fatalf("contract vendor: %s", got)
	}
	// spare_parts is an ORM-managed core table: the system column is kept, not dropped as unknown.
	if got := e.str("SELECT building_id::text FROM plenum_cafm.spare_parts WHERE part_code = 'P-1'"); got != b101 {
		t.Fatalf("part building: %s", got)
	}
	// Vendors are company-wide: never filed under one building.
	if e.hasColumn("vendors", "building_id") {
		if got := e.str("SELECT building_id::text FROM plenum_cafm.vendors WHERE vendor_code = 'BETA'"); got != "<nil>" {
			t.Fatalf("a vendor was filed under building %s", got)
		}
	}
	if n := e.count("SELECT count(*) FROM plenum_cafm.vendors WHERE vendor_code = 'BETA'"); n != 1 {
		t.Fatalf("vendor rows: %d", n)
	}
}

func TestWithoutASelectionAContractIsNotFiledUnderAnyBuilding(t *testing.T) {
	e := newEnv(t, seedBuilding(), seedVendor())
	e.mustRun(e.job("apply", selectionRouting, selectionTables()...))
	if n := e.count("SELECT count(*) FROM plenum_cafm.vendor_contracts WHERE contract_name = 'Mechanical PM'"); n != 1 {
		t.Fatalf("contract rows: %d", n)
	}
	if e.hasColumn("vendor_contracts", "building_id") {
		if got := e.str("SELECT building_id::text FROM plenum_cafm.vendor_contracts WHERE contract_name = 'Mechanical PM'"); got != "<nil>" {
			t.Fatalf("contract guessed a building: %s", got)
		}
	}
}

func TestAnOlderSpecWithNoCompanyWideListDoesNotWidenTheSelection(t *testing.T) {
	e := newEnv(t, seedBuilding(), seedVendor())
	job := e.job("apply", selectionRouting, selectionTables()...)
	job.DefaultBuildingID = b101
	job.Rules.CompanyWideTables = nil
	e.mustRun(job)
	if e.hasColumn("vendors", "building_id") {
		if got := e.str("SELECT building_id::text FROM plenum_cafm.vendors WHERE vendor_code = 'BETA'"); got != "<nil>" {
			t.Fatalf("a vendor was filed under building %s", got)
		}
	}
	if e.hasColumn("vendor_contracts", "building_id") {
		if got := e.str("SELECT building_id::text FROM plenum_cafm.vendor_contracts WHERE contract_name = 'Mechanical PM'"); got != "<nil>" {
			t.Fatalf("an older spec filed the contract under %s", got)
		}
	}
}
