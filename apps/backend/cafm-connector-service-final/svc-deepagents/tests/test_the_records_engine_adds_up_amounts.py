"""The record-question engine adds up a number as well as counting rows.

It could only count. Asked "What is the value of the unpaid invoices?" or "what is the current rent
delinquency?" it returned the rows themselves, capped at the first page, and the answer was written
from whatever fitted: 3,880 rent charges do not fit. A total has to be one SQL sum, as a count is
one SQL count (4 Dec 2026).

A plan may now carry "sum" beside or instead of "count_by":

    "aggregate": {"count_by": [{"concept": "Building", "attribute": "name"}],
                  "sum": [{"concept": "BudgetActual", "attribute": "actual_amount"}]}

The number added is the focus record's own, each record once whatever it is joined to, and only a
numeric attribute can be added. A plan with no "sum" is compiled exactly as it was.
"""
from __future__ import annotations

import asyncio
import json

from src.agents import ontology_qa as oq

ONTO = {
    "schema": "plenum_scoped",
    "concepts": {
        "BudgetActual": {"table": "budget_actuals", "key": "id", "label": "account_name",
                         "attributes": {"id": "id", "account_name": "account_name", "category": "category",
                                        "budget_amount": "budget_amount", "actual_amount": "actual_amount",
                                        "period_month": "period_month", "building_id": "building_id"}},
        "Building": {"table": "buildings", "key": "building_id", "label": "name", "hub": True,
                     "attributes": {"building_id": "building_id", "name": "name"}},
    },
    "relations": {
        "BUDGET_ACTUAL_BUILDING": {"from": "BudgetActual", "to": "Building", "cardinality": "many_to_one",
                                   "join": ["from.building_id = to.building_id"]},
    },
    "derived": {},
}
TYPES = {("budget_actuals", "id"): "uuid", ("budget_actuals", "account_name"): "character varying",
         ("budget_actuals", "category"): "character varying", ("budget_actuals", "budget_amount"): "numeric",
         ("budget_actuals", "actual_amount"): "numeric", ("budget_actuals", "period_month"): "date",
         ("budget_actuals", "building_id"): "uuid", ("buildings", "building_id"): "uuid", ("buildings", "name"): "text"}


def onto():
    o = oq.Ontology(json.loads(json.dumps(ONTO)))
    o.col_types = dict(TYPES)
    return o


def plan(aggregate, constraints=()):
    return oq.normalise_plan({
        "question_type": "count",
        "focus": {"concept": "BudgetActual", "match": None, "states": [], "filters": []},
        "constraints": [{"concept": c, "match": None, "via": [], "states": [], "filters": []} for c in constraints],
        "include": [], "aggregate": aggregate})


class Reader:
    """Answers the engine's reads without a database and keeps the SQL."""

    def __init__(self, rows=None):
        self.sql, self.rows = [], rows or []

    async def fetch(self, sql, p, label=""):
        self.sql.append((label, sql))
        return list(self.rows) if label == "aggregate" else [{"n": 0}]


def run(p, rows=None):
    r = Reader(rows)
    out = asyncio.run(oq.execute_plan(r, onto(), p))
    return out, next(s for label, s in r.sql if label == "aggregate")


BY_BUILDING = [{"concept": "Building", "attribute": "name"}]
ACTUAL = [{"concept": "BudgetActual", "attribute": "actual_amount"}]


def test_a_sum_of_the_focus_records_own_number_is_a_valid_plan():
    assert oq.validate_plan(onto(), plan({"count_by": BY_BUILDING, "sum": ACTUAL}, ["Building"])) == []
    assert oq.validate_plan(onto(), plan({"sum": ACTUAL})) == []


def test_only_a_number_can_be_added_up():
    errors = oq.validate_plan(onto(), plan({"sum": [{"concept": "BudgetActual", "attribute": "account_name"}]}))
    assert errors and "not a number" in errors[0]


def test_only_the_focus_records_own_number_can_be_added_up():
    errors = oq.validate_plan(onto(), plan({"sum": [{"concept": "Building", "attribute": "name"}]}, ["Building"]))
    assert errors and "focus" in errors[0]


def test_an_attribute_the_record_does_not_have_is_sent_back():
    errors = oq.validate_plan(onto(), plan({"sum": [{"concept": "BudgetActual", "attribute": "amount_owed"}]}))
    assert errors and "amount_owed" in errors[0]


def test_a_total_by_group_is_one_sql_sum_over_each_record_once():
    out, sql = run(plan({"count_by": BY_BUILDING, "sum": ACTUAL}, ["Building"]),
                   rows=[{"Building_name": "Varick Commons", "count": 11, "sum_actual_amount": 123.45}])
    assert out["kind"] == "aggregate"
    assert 'sum(x."m0") AS "sum_actual_amount"' in sql
    assert "SELECT DISTINCT f.\"id\" AS __k" in sql, "each focus record is counted and added once"
    assert 'GROUP BY x."g0"' in sql
    assert "count(*) AS count" in sql
    assert out["rows"][0]["sum_actual_amount"] == 123.45


def test_a_grand_total_needs_no_grouping():
    _, sql = run(plan({"sum": ACTUAL + [{"concept": "BudgetActual", "attribute": "budget_amount"}]}))
    assert 'sum(x."m0") AS "sum_actual_amount"' in sql and 'sum(x."m1") AS "sum_budget_amount"' in sql
    assert "GROUP BY" not in sql


def test_a_plan_that_only_counts_is_compiled_as_it_was():
    _, sql = run(plan({"count_by": BY_BUILDING}, ["Building"]))
    assert "sum(" not in sql
    assert sql.startswith('SELECT "j1"."name" AS "Building_name", count(DISTINCT f."id") AS count')
    assert sql.endswith('GROUP BY "j1"."name" ORDER BY count DESC LIMIT 500')


def test_the_answer_is_told_the_totals_are_exact():
    result = {"kind": "aggregate", "paths": [], "sums": ["actual_amount"],
              "rows": [{"Building_name": "Varick Commons", "count": 11, "sum_actual_amount": 123.45}]}
    out = oq.evidence(onto(), "what did each building spend?", plan({"count_by": BY_BUILDING, "sum": ACTUAL}, ["Building"]),
                      result, [])
    said = json.dumps(out)
    assert "sum_actual_amount" in said
    assert "totals" in said.lower()


def test_grouping_a_ranking_keeps_the_sum_the_plan_asked_for():
    p = plan({"sum": ACTUAL}, ["Building"])
    oq.ensure_grouping(onto(), p, "which buildings spent the most, by building?")
    assert p["aggregate"]["sum"] == ACTUAL


def test_the_planner_is_told_how_to_ask_for_a_total():
    assert '"sum"' in oq.PLAN_SCHEMA
    guide = " ".join(oq.PLAN_GUIDE.split()).lower()
    assert "sum" in guide and "total" in guide


# -- three readings that went wrong on the live run of the 78 stakeholder questions ----------------

UNITS = {
    "schema": "plenum_scoped",
    "concepts": {
        "Employee": {"table": "employees", "key": "id", "label": "full_name",
                     "attributes": {"id": "id", "full_name": "full_name", "building_id": "building_id"}},
        "LettableUnit": {"table": "units", "key": "id", "label": "unit_name", "synonyms": ["unit", "units", "suite"],
                         "attributes": {"id": "id", "unit_name": "unit_name", "building_id": "building_id"}},
        "Building": {"table": "buildings", "key": "building_id", "label": "name", "hub": True,
                     "attributes": {"building_id": "building_id", "name": "name"}},
    },
    "relations": {
        "EMPLOYEE_BUILDING": {"from": "Employee", "to": "Building", "cardinality": "many_to_one",
                              "join": ["from.building_id = to.building_id"]},
        "LETTABLE_UNIT_BUILDING": {"from": "LettableUnit", "to": "Building", "cardinality": "many_to_one",
                                   "join": ["from.building_id = to.building_id"]},
    },
    "derived": {},
}


def _count_plan(focus):
    return oq.normalise_plan({"question_type": "count", "focus": {"concept": focus, "match": None, "states": [], "filters": []},
                              "constraints": [], "include": [], "aggregate": None})


def test_per_unit_is_a_rate_not_a_breakdown_by_lettable_unit():
    o = oq.Ontology(json.loads(json.dumps(UNITS)))
    for q in ("How many employees per unit?",
              "By what percentage did cost per unit of energy increase year of year?"):
        p = _count_plan("Employee")
        assert oq.ensure_grouping(o, p, q) == [], q
        assert p["aggregate"] is None and p["constraints"] == [], q


def test_a_breakdown_by_building_is_still_grouped():
    o = oq.Ontology(json.loads(json.dumps(UNITS)))
    p = _count_plan("Employee")
    assert oq.ensure_grouping(o, p, "how many employees per building?")
    assert p["aggregate"]["count_by"] == [{"concept": "Building", "attribute": "name"}]


def test_a_question_about_records_that_are_not_held_is_said_to_be_not_on_record():
    o = onto()                                       # no subsidy, recertification or deficiency concept: the tables are empty
    for q in ("What percentage of subsidies have not been yet received from subsidy agencies?",
              "Generate a tracker of recertification due dates, including those that are complete and still pending.",
              "What percentage of reported inspection deficiencies from prior inspections have been completed?"):
        said = oq.not_on_record(o, q)
        assert said and "not on record" in said.lower(), q


def test_once_the_records_exist_the_question_is_planned_as_usual():
    d = json.loads(json.dumps(ONTO))
    d["concepts"]["SubsidyReceivable"] = {"table": "subsidy_receivables", "key": "id", "label": "agency",
                                          "attributes": {"id": "id", "agency": "agency"}}
    o = oq.Ontology(d)
    assert oq.not_on_record(o, "What percentage of subsidies have not been yet received?") is None
    assert oq.not_on_record(onto(), "What is the budget against actual year to date?") is None


def test_the_planner_is_told_how_to_rank_by_an_amount():
    guide = " ".join(oq.PLAN_GUIDE.split()).lower()
    assert "highest" in guide and "largest total first" in guide


# -- the third live run of the 78 questions (4 Dec 2026) ---------------------------------------------

def test_a_date_can_be_counted_by_month_quarter_or_year():
    # "How many renewals are expiring each month/quarter/year?" was counted by the day: 74 groups.
    for by in ("month", "quarter", "year"):
        p = plan({"count_by": [{"concept": "BudgetActual", "attribute": "period_month", "by": by}]})
        assert oq.validate_plan(onto(), p) == [], by
        _, sql = run(p)
        assert "date_trunc('" + by + "', " in sql and '"period_month")::date' in sql, by
        assert "ORDER BY 1" in sql, "a calendar breakdown reads in date order"


def test_a_total_by_month_reads_in_date_order_too():
    p = plan({"count_by": [{"concept": "BudgetActual", "attribute": "period_month", "by": "month"}], "sum": ACTUAL})
    _, sql = run(p)
    assert "date_trunc('month', " in sql and '"period_month")::date' in sql
    assert sql.endswith("ORDER BY 1 LIMIT 500")


def test_only_a_date_is_counted_by_month():
    p = plan({"count_by": [{"concept": "BudgetActual", "attribute": "account_name", "by": "month"}]})
    errors = oq.validate_plan(onto(), p)
    assert errors and "not a date" in errors[0]
    p = plan({"count_by": [{"concept": "BudgetActual", "attribute": "period_month", "by": "fortnight"}]})
    assert oq.validate_plan(onto(), p)


def test_the_planner_is_told_it_can_count_by_month():
    assert '"by"' in oq.PLAN_SCHEMA
    assert "month" in " ".join(oq.PLAN_GUIDE.split()).lower()


def test_this_property_names_no_building():
    # "What is the current market value of this property?" came back "Could not find 'this property'".
    p = plan(None, ["Building"])
    p["constraints"][0]["match"] = "this property"
    notes = oq.drop_unnamed_places(p)
    assert p["constraints"][0]["match"] is None
    assert notes and "every building" in notes[0]
    for words in ("the property", "this building", "our property", "This Property"):
        p = plan(None, ["Building"])
        p["constraints"][0]["match"] = words
        oq.drop_unnamed_places(p)
        assert p["constraints"][0]["match"] is None, words
    p = plan(None, ["Building"])
    p["constraints"][0]["match"] = "Varick Commons"
    assert oq.drop_unnamed_places(p) == [] and p["constraints"][0]["match"] == "Varick Commons"


def test_employees_per_unit_is_counted_per_building_beside_the_units():
    # The model restricted the employees to the lettable units itself, and every suite came back with 46.
    o = oq.Ontology(json.loads(json.dumps(UNITS)))
    p = oq.normalise_plan({"question_type": "count",
                           "focus": {"concept": "Employee", "match": None, "states": [], "filters": []},
                           "constraints": [{"concept": "LettableUnit", "match": None, "via": [], "states": [], "filters": []}],
                           "include": [], "aggregate": {"count_by": [{"concept": "LettableUnit", "attribute": "unit_name"}]}})
    denominator = oq.per_unit_rate(o, p, "How many employees per unit?")
    assert [c["concept"] for c in p["constraints"]] == ["Building"]
    assert p["aggregate"]["count_by"] == [{"concept": "Building", "attribute": "name"}]
    assert denominator["focus"]["concept"] == "LettableUnit"
    assert denominator["aggregate"]["count_by"] == [{"concept": "Building", "attribute": "name"}]
    assert oq.validate_plan(o, p) == [] and oq.validate_plan(o, denominator) == []


def test_a_plan_that_is_not_about_lettable_units_is_left_alone():
    o = oq.Ontology(json.loads(json.dumps(UNITS)))
    p = _count_plan("Employee")
    assert oq.per_unit_rate(o, p, "How many employees per building?") is None
    assert oq.per_unit_rate(o, p, "How many employees per unit?") is None   # nothing restricted to units
    q = oq.normalise_plan({"question_type": "count",
                           "focus": {"concept": "LettableUnit", "match": None, "states": [], "filters": []},
                           "constraints": [], "include": [], "aggregate": None})
    assert oq.per_unit_rate(o, q, "rent per unit?") is None


def test_under_and_over_budget_reach_the_budget_records():
    for word in ("underbudget", "overbudget", "under budget", "over budget"):
        assert word in oq.SYNONYMS["budget_actuals"], word


def test_staffing_inefficiency_is_read_from_overtime():
    guide = " ".join(oq.PLAN_GUIDE.split()).lower()
    assert "staffing" in guide and "overtime_hours" in guide
