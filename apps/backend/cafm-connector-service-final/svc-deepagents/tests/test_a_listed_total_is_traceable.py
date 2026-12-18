"""A total of rows a result lists is traceable; an invented or averaged figure is not (15 Dec 2026).

"How many work orders are overdue, by trade?" read five trades (14, 9, 6, 3, 2). The answer said
"the total across trades is not provided", because 34 appeared in no result and verify() refused it.
"""
from src.agents import planner


def _results(rows):
    return {"t1": {"tool": "udr_execute_select", "output": {"ok": True, "rows": rows}, "ok": True}}


ROWS = [{"trade": "HVAC", "overdue": 14, "cost": 1200.5}, {"trade": "Electrical", "overdue": 9, "cost": 800},
        {"trade": "Plumbing", "overdue": 6, "cost": 99.5}, {"trade": "Lifts", "overdue": 3, "cost": 0},
        {"trade": "Fire", "overdue": 2, "cost": 0}]


def test_a_column_total_and_a_row_count_are_traceable():
    out = planner.verify("**34 work orders** are overdue across 5 trades, costing **£2,100.00**.", _results(ROWS))
    assert out["ok"], out


def test_an_invented_or_averaged_figure_is_still_refused():
    assert planner.verify("**35 work orders** are overdue.", _results(ROWS))["unmatched"] == ["35"]
    # 34 / 5 = 6.8 is an average, not a total of the rows.
    assert planner.verify("On average **6.8** per trade.", _results(ROWS))["unmatched"] == ["6.8"]
    assert planner.verify("**68%** are HVAC or Electrical.", _results(ROWS))["unmatched"] == ["68%"]


def test_a_figure_written_in_a_result_is_traceable_as_before():
    assert planner.verify("HVAC has **14** overdue.", _results(ROWS))["ok"]


def test_a_result_given_as_json_text_is_read_too():
    import json
    res = {"t1": {"tool": "x", "output": json.dumps({"rows": ROWS}), "ok": True}}
    assert planner.verify("**34** overdue.", res)["ok"]


def test_a_sum_of_a_schemas_figures_proves_nothing():
    """15 Dec 2026, live: "102 pending invoices" passed as a sum of figures in the table descriptions
    the records agent read first; the records held 35."""
    res = {
        "t1": {"tool": "table_card", "output": {"columns": [
            {"column_name": "status", "null_count": 60}, {"column_name": "amount", "null_count": 42}]}, "ok": True},
        "t2": {"tool": "udr_execute_select", "output": {"rows": [
            {"building": "Maple Residential", "pending": 5}, {"building": "Varick Commons", "pending": 9},
            {"building": "Larkspur Exchange", "pending": 21}]}, "ok": True},
    }
    assert planner.verify("**102 pending invoices**.", res)["unmatched"] == ["102"]
    assert planner.verify("**35 pending invoices**.", res)["ok"]


def test_an_id_or_year_column_is_never_added_up():
    rows = [{"building_id": 40, "year": 2025, "n": 1}, {"building_id": 60, "year": 2026, "n": 2}]
    res = {"t1": {"tool": "udr_execute_select", "output": {"rows": rows}, "ok": True}}
    assert planner.verify("**100** buildings.", res)["unmatched"] == ["100"]


def test_a_round_figure_is_not_traced_by_its_leading_digit():
    res = {"t1": {"tool": "udr_execute_select", "output": {"rows": [{"building": "A", "n": 1}]}, "ok": True}}
    assert planner.verify("**100** work orders.", res)["unmatched"] == ["100"]
    dec = {"t1": {"tool": "x", "output": {"amount": 1200.5}, "ok": True}}
    assert planner.verify("**£1,200.50** charged.", dec)["ok"]
