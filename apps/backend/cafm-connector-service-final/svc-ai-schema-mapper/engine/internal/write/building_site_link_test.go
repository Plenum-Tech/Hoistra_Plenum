package write

import "testing"

// A building hoisted on the Buildings page before its workbook is uploaded is on record with no
// site: the site is in the workbook. Its Buildings row is then "already present" by building_code
// and skipped whole, so the building never learned the site the file names - and its country,
// currency and benchmark market are read through that link. 27 Nov 2026: three US buildings
// (B-741..B-743) ingested exactly yet read as GBP with no country; so had every hoisted UK one.

func siteAndBuilding(site string) []tbl {
	return []tbl{
		{"Sites", []string{"site_id", "site_name", "country_code"}, [][]any{{"S-101", "Harbour Point", "US"}}},
		{"Buildings", []string{"building_code", "name", "site_id"}, [][]any{{"B-101", "Harbour Point", site}}},
	}
}

var siteRouting = map[string]string{"Sites": "sites", "Buildings": "buildings"}

func TestAHoistedBuildingIsGivenTheSiteItsRowNames(t *testing.T) {
	e := newEnv(t, seedBuilding())
	e.mustRun(e.job("apply", siteRouting, siteAndBuilding("S-101")...))
	if got := e.str("SELECT site_id FROM plenum_cafm.buildings WHERE building_code = 'B-101'"); got != "S-101" {
		t.Fatalf("building site: %s", got)
	}
	if n := e.count("SELECT count(*) FROM plenum_cafm.buildings WHERE building_code = 'B-101'"); n != 1 {
		t.Fatalf("buildings coded B-101: %d", n)
	}
}

func TestASiteAlreadySetIsNeverReplaced(t *testing.T) {
	e := newEnv(t, seedBuilding(), "UPDATE plenum_cafm.buildings SET site_id = 'S-OLD' WHERE building_code = 'B-101'")
	e.mustRun(e.job("apply", siteRouting, siteAndBuilding("S-101")...))
	if got := e.str("SELECT site_id FROM plenum_cafm.buildings WHERE building_code = 'B-101'"); got != "S-OLD" {
		t.Fatalf("building site was replaced: %s", got)
	}
}

func TestASiteThatIsNotOnRecordIsNotLinked(t *testing.T) {
	e := newEnv(t, seedBuilding())
	e.mustRun(e.job("apply", map[string]string{"Buildings": "buildings"},
		tbl{"Buildings", []string{"building_code", "name", "site_id"}, [][]any{{"B-101", "Harbour Point", "S-NOWHERE"}}}))
	if got := e.str("SELECT site_id FROM plenum_cafm.buildings WHERE building_code = 'B-101'"); got != "<nil>" {
		t.Fatalf("linked a site that does not exist: %s", got)
	}
}

func TestAnotherCompanysBuildingIsNeverTouched(t *testing.T) {
	const other = "22222222-2222-4222-8222-222222222222"
	e := newEnv(t,
		"INSERT INTO plenum_cafm.organizations (id, name) VALUES ('"+other+"', 'Other Co') ON CONFLICT DO NOTHING",
		"INSERT INTO plenum_cafm.buildings (building_id, organization_id, name, building_code) VALUES "+
			"('00000000-0000-4000-8000-0000000b0999', '"+other+"', 'Theirs', 'B-101')")
	e.mustRun(e.job("apply", siteRouting, siteAndBuilding("S-101")...))
	if got := e.str("SELECT site_id FROM plenum_cafm.buildings WHERE building_id = '00000000-0000-4000-8000-0000000b0999'"); got != "<nil>" {
		t.Fatalf("another company's building was linked: %s", got)
	}
}
