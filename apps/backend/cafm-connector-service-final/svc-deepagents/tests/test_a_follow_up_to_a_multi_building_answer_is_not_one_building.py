""""How many invoices are pending?" was answered with a table of five buildings, B-741 first; "List
them" was then held to B-741 alone - the working set read the first building code off the answer
(15 Dec 2026, live)."""
from src.agents import thread_scope as ts

ANSWER = ("**35 invoices are unpaid** across the buildings in the payment records.\n\n"
          "| Building | Unpaid invoices |\n|---|---:|\n| B-741 Varick Commons | 9 |\n| B-742 Larkspur Exchange | 8 |\n"
          "| B-743 Bayou Crest Plaza | 8 |\n\nAsk next: Which are overdue?")


def test_an_answer_across_buildings_holds_no_single_building():
    ws = ts.derive(None, "How many invoices are pending?", ANSWER, [])
    assert not (ws or {}).get("building_code")


def test_an_answer_about_one_building_still_holds_it():
    one = "**9 invoices are unpaid** at B-741 Varick Commons; B741 has the largest share."
    ws = ts.derive(None, "How many invoices are unpaid at Varick Commons?", one, [])
    assert ws and ws.get("building_code") == "B-741"
