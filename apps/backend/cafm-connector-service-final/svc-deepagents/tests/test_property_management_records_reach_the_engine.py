"""The property-management records (leases, rent ledger, budget, loans, staff and the rest, loaded
4 Dec 2026) are on the record-question engine's list, so a question about them is planned from the
ontology rather than left to hand-written SQL.

Three things have to hold for that, and each has cost an answer before:

  * a table the engine is not told about is never a concept (AREAS is a fixed list);
  * a table with no description gives the model a name and nothing else to choose it by;
  * a lease's tenant is a link. The builder treats a column named tenant_id as the company column
    and drops it, which is right for a multi-tenant key and wrong here: these tenants are the
    building's occupiers, each one a company's own record.

And one thing must NOT happen: a new table taking a link away from a table that already has it.
Two ways it can, both found by building the ontology from the live database before and after:

  * by name. `contract_id` reaches vendor_contracts only while that is the one table whose name ends
    in "contract"; work orders, planned visits and SLA parameters are linked through it.
  * by value. invoice_lines.invoice_ref is linked to the invoice by the codes the two tables share;
    invoice_payments carries the same references, and with it listed the builder pointed every
    invoice line at the payment record instead of the invoice.
"""
from __future__ import annotations

from src.agents import ontology_qa as oq

#: Every table of the load that the engine should plan against.
ON_THE_LIST = [
    "building_profiles", "units", "tenants", "leases", "tenant_ledger",
    "ownership_transfers", "acquisition_assessments", "property_valuations", "property_tax_assessments",
    "building_violations", "local_law_requirements",
    "gl_accounts", "budget_actuals", "invoice_payments", "insurance_policies", "insurance_claims",
    "loans", "loan_insurance_requirements", "capex_projects", "capex_project_assets",
    "utility_bills", "energy_tariff_history",
    "employees", "timesheets", "staff_shifts",
    "affordable_programs", "agency_inspections", "inspection_deficiencies", "tenant_recertifications",
    "subsidy_receivables", "affordable_inspection_rules",
]
#: Loaded, and deliberately NOT on the list: each would take a short reference name from the table
#: beside it, which is linked by that name today. They stay reachable through the table catalogue.
OFF_THE_LIST = {"energy_supply_contracts": "vendor_contracts"}


def _listed() -> dict[str, str]:
    return {t: area for area, tables in oq.AREAS.items() for t in tables}


def test_every_property_management_table_is_on_the_list_once():
    seen = [t for tables in oq.AREAS.values() for t in tables]
    missing = [t for t in ON_THE_LIST if t not in seen]
    assert not missing, f"not in AREAS: {missing}"
    twice = sorted({t for t in ON_THE_LIST if seen.count(t) > 1})
    assert not twice, f"listed in more than one area: {twice}"


def test_none_of_them_is_shut_out_by_the_exclude_patterns():
    shut = [t for t in ON_THE_LIST if oq.matches_any(t, oq.EXCLUDE)]
    assert not shut, f"matched by EXCLUDE: {shut}"


def test_each_has_a_description_the_model_can_choose_it_by():
    described = oq._table_descriptions()
    thin = [t for t in ON_THE_LIST
            if not all((described.get(t) or {}).get(k, "").strip() for k in ("purpose", "grain", "answers"))]
    assert not thin, f"no purpose, grain or answers in ontology_tables.json: {thin}"


def test_no_two_tables_on_the_list_get_the_same_concept_name():
    names: dict[str, str] = {}
    for t in _listed():
        name = oq.CONCEPT_NAMES.get(t) or "".join(w.capitalize() for w in oq.singular(t).split("_"))
        assert name not in names, f"{t} and {names[name]} would both be the concept {name}"
        names[name] = t


def test_the_words_a_person_uses_reach_the_new_records():
    for table, word in (("leases", "lease"), ("tenants", "tenant"), ("units", "suite"),
                        ("tenant_ledger", "delinquency"), ("budget_actuals", "budget"),
                        ("budget_actuals", "noi"), ("loans", "debt service"), ("employees", "headcount"),
                        ("staff_shifts", "rota"), ("timesheets", "overtime"), ("capex_projects", "capex"),
                        ("insurance_policies", "insurance policy"), ("property_valuations", "market value"),
                        ("building_violations", "violation")):
        assert word in oq.SYNONYMS.get(table, []), f"{word!r} does not reach {table}"


def test_a_table_that_would_take_contract_id_from_vendor_contracts_stays_off_the_list():
    listed = _listed()
    for mine, theirs in OFF_THE_LIST.items():
        assert mine not in listed, f"{mine} is in AREAS"
        assert theirs in listed
        # the reason: both names end in the same word, and the builder gives `<word>_id` to a table
        # only while it is the one table ending in that word
        assert oq.singular(mine).split("_")[-1] == oq.singular(theirs).split("_")[-1]


def test_a_lettable_unit_is_not_called_just_unit():
    # Asked live (4 Dec 2026) "by what percentage did the cost per unit of energy increase", the model
    # restricted the energy prices to the concept named Unit and counted them per suite.
    assert oq.CONCEPT_NAMES.get("units") == "LettableUnit"
    assert "unit" not in oq.SYNONYMS["units"], "the bare word is what a unit of energy is called too"
    assert "lettable unit" in oq.SYNONYMS["units"]


def test_the_payment_records_invoice_reference_does_not_take_the_invoice_lines_link():
    # invoice_payments repeats invoice_ref. Listed without this, the builder pointed every invoice line at
    # the payment record instead of the invoice ("shared codes"). The column is named as not a shared code,
    # so the payment record is on the list and the invoice line still finds its invoice.
    assert ("invoice_payments", "invoice_ref") in oq.NOT_A_SHARED_CODE
    listed = _listed()
    assert "invoice_payments" in listed and "invoice_verifications" in listed and "invoice_lines" in listed
    assert "unpaid invoice" in oq.SYNONYMS["invoice_payments"]


def test_a_foreign_key_named_like_the_company_column_links_when_it_points_at_a_companys_own_record():
    # leases.tenant_id -> tenants: tenants carries its own company column, so it is a record, not the company
    assert oq.fk_is_link("tenant_id", ["id", "org_id", "organization_id", "tenant_name"]) is True
    assert oq.fk_is_link("tenant_id", ["id", "organization_id"]) is True


def test_the_company_column_itself_is_still_not_a_link():
    # organization_id -> organizations: the table it points at has no company column of its own
    assert oq.fk_is_link("organization_id", ["id", "name", "country"]) is False
    assert oq.fk_is_link("org_id", ["id", "name"]) is False
    # a multi-tenant key pointing at a tenants table that IS the company register
    assert oq.fk_is_link("tenant_id", ["id", "name", "plan"]) is False


def test_an_ordinary_foreign_key_links_as_before():
    assert oq.fk_is_link("asset_id", ["id", "asset_name"]) is True
    assert oq.fk_is_link("unit_id", ["id", "organization_id", "building_id"]) is True
