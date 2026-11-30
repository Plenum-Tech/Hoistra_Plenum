package rules

import "testing"

// write_node.files_under_building, held against the Python tests of the same name
// (tests/test_every_table_keeps_its_building.py).
func TestFilesUnderBuilding(t *testing.T) {
	const b = "5b0c6f0e-1f7e-4b43-9d0b-2a3c6d1e9f10"
	s := &Spec{
		BuildingLinkedTables: []string{"assets", "work_orders", "energy_meters", "building_sections", "compliance_certificates"},
		CompanyWideTables: []string{"organizations", "buildings", "sites", "locations", "users", "roles", "permissions",
			"user_roles", "role_permissions", "technicians", "vendors", "vendor_contacts", "asset_categories"},
	}
	for _, tb := range s.BuildingLinkedTables {
		if !s.FilesUnderBuilding(tb, "") || !s.FilesUnderBuilding(tb, b) {
			t.Errorf("%s: the five building-linked tables are filed with or without a selection", tb)
		}
	}
	for _, tb := range []string{"vendor_contracts", "maintenance_plans", "spare_parts", "petty_cash"} {
		if !s.FilesUnderBuilding(tb, b) {
			t.Errorf("%s: with a building selected, a table that is not company-wide is filed under it", tb)
		}
		if s.FilesUnderBuilding(tb, "") {
			t.Errorf("%s: without a selection nothing is guessed at", tb)
		}
	}
	for _, tb := range []string{"vendors", "users", "buildings", "sites", "organizations", "asset_categories", "Vendors"} {
		if s.FilesUnderBuilding(tb, b) {
			t.Errorf("%s: company-wide master data is never filed under one building", tb)
		}
	}
	old := &Spec{BuildingLinkedTables: s.BuildingLinkedTables}
	if old.FilesUnderBuilding("vendors", b) || old.FilesUnderBuilding("vendor_contracts", b) {
		t.Error("a spec with no company_wide_tables (an older schema-mapper) must not widen the selection")
	}
	if !old.FilesUnderBuilding("assets", b) {
		t.Error("an older spec still files the five linked tables")
	}
}
