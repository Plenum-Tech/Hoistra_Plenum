"""The five tables the 10 Dec 2026 synthetic property load added (B-751..B-754) reach the
record-question engine: building KPI snapshots, floorplans, expected against actual energy use,
staff overtime snapshots and monthly staff hours and headcount.

The same three rules as the 4 Dec tables (test_property_management_records_reach_the_engine.py):
a table not in AREAS is never a concept; a table without a description is a bare name to the model;
and the words a person uses have to reach it.
"""
from __future__ import annotations

from src.agents import ontology_qa as oq

NEW = ["building_kpi_snapshots", "floorplans", "usage_expectations",
       "staff_overtime_snapshots", "staff_monthly_summaries"]


def test_each_new_table_is_on_the_list_once():
    seen = [t for tables in oq.AREAS.values() for t in tables]
    assert [t for t in NEW if seen.count(t) != 1] == []


def test_none_is_shut_out_by_the_exclude_patterns():
    assert [t for t in NEW if oq.matches_any(t, oq.EXCLUDE)] == []


def test_each_has_a_description_the_model_can_choose_it_by():
    described = oq._table_descriptions()
    thin = [t for t in NEW
            if not all((described.get(t) or {}).get(k, "").strip() for k in ("purpose", "grain", "answers"))]
    assert thin == []


def test_no_concept_name_is_shared():
    names: dict[str, str] = {}
    for t in [t for tables in oq.AREAS.values() for t in tables]:
        name = oq.CONCEPT_NAMES.get(t) or "".join(w.capitalize() for w in oq.singular(t).split("_"))
        assert name not in names, f"{t} and {names[name]} would both be the concept {name}"
        names[name] = t


def test_the_words_a_person_uses_reach_the_new_records():
    for table, word in (("staff_monthly_summaries", "staff turnover"),
                        ("staff_monthly_summaries", "monthly overtime"),
                        ("staff_overtime_snapshots", "overtime to date"),
                        ("floorplans", "floor plan"),
                        ("usage_expectations", "expected consumption"),
                        ("building_kpi_snapshots", "portfolio snapshot"),
                        ("building_kpi_snapshots", "noi budget")):
        assert word in oq.SYNONYMS.get(table, []), f"{word!r} does not reach {table}"


def test_no_word_reaches_two_tables():
    owner: dict[str, str] = {}
    for table in NEW:
        for word in oq.SYNONYMS.get(table, []):
            others = [t for t, words in oq.SYNONYMS.items() if t != table and word in words]
            assert not others, f"{word!r} reaches {table} and {others}"


def test_the_altered_tables_describe_their_new_columns():
    described = oq._table_descriptions()
    for table, column in (("budget_actuals", "period_months"), ("units", "floorplan_id"),
                          ("capex_projects", "expected_annual_noi_benefit"),
                          ("subsidy_receivables", "potential_rental_income"),
                          ("inspection_deficiencies", "unit_code")):
        assert column in described[table]["purpose"], f"{table}.{column} is not described"


def test_the_cached_ontology_is_rebuilt():
    assert oq.BUILDER_VERSION == "11-svc1"
