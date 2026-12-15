"""The pre-push review of 15 Dec 2026, held as tests.

1. The final writer ends an answer with "Ask next: q · q". Those are follow-ups (chips), not what the
   answer says: the layout check and the completeness check read the answer without them.
2. The scope bar's country narrows what is READ. It never rides a write, never gates what a step may
   touch, and never narrows a superadmin's chat reads.
"""
from uuid import UUID

from src import http_client
from src.agents import answer_presenter, answer_spec, ontology_qa, plan_scope
from src.services import principal as P

A, B = UUID(int=1), UUID(int=2)
ME = {"id": str(UUID(int=99)), "email": "a@example.com", "organization_id": str(UUID(int=7)), "role": "admin"}


# ── 1. "Ask next:" is follow-ups ─────────────────────────────────────────────────────────────

def test_the_ask_next_line_is_split_from_the_answer():
    body, qs = answer_spec.split_ask_next("**3 lapsed.**\n\n| a | b |\n\nAsk next: Which expire next? · Who holds them?")
    assert body == "**3 lapsed.**\n\n| a | b |"
    assert qs == ["Which expire next?", "Who holds them?"]
    assert answer_spec.split_ask_next("**Ask next:** One? · Two?")[1] == ["One?", "Two?"]
    # Only a closing line is follow-ups: a sentence that starts with the words is the answer's.
    text = "Ask next week for the schedule. It is due Friday."
    assert answer_spec.split_ask_next(text) == (text, [])


def test_a_part_named_only_in_a_follow_up_is_still_not_answered():
    parts = ["How much energy did Kingsway House use last month", "which of its vendors are blocked"]
    answer = "**Kingsway House used 41,250 kWh in October 2026.**\n\nAsk next: Which vendors are blocked there?"
    assert answer_spec.uncovered(answer, parts) == ["which of its vendors are blocked"]


def test_a_layout_with_the_follow_ups_as_chips_is_not_refused_for_them():
    answer = ("**35 invoices are pending payment**, totalling **$116,997**.\n\n"
              "| Building | Invoices |\n|---|---:|\n| Maple Residential | 5 |\n| Varick Commons | 9 |\n| Larkspur Exchange | 8 |\n\n"
              "Ask next: Which pending invoices are overdue? · What are the largest unpaid invoices?")
    program = ('root = Answer([h, t, f])\n'
               'h = Headline("**35 invoices are pending payment**, totalling **$116,997**.")\n'
               't = Table(["Building", "Invoices"], [["Maple Residential", "5"], ["Varick Commons", "9"], ["Larkspur Exchange", "8"]])\n'
               'f = FollowUps(["Which pending invoices are overdue?", "What are the largest unpaid invoices?"])')
    view, why = answer_presenter.read(program, answer)
    assert view is not None, why


# ── 2. The country narrows reads only ────────────────────────────────────────────────────────

def test_the_country_rides_reads_only():
    assert http_client.scope_country_reads("GET", "/api/energy/anomalies")
    assert http_client.scope_country_reads("POST", "/api/tables/query/select?x=1")
    assert not http_client.scope_country_reads("POST", "/api/compliance/filings")
    assert not http_client.scope_country_reads("POST", "/api/work-orders/")
    assert not http_client.scope_country_reads("PATCH", "/api/vendors/1")


def test_uploads_and_migrations_never_carry_the_country():
    token = http_client.caller_scope_country.set("US")
    try:
        assert http_client.SCOPE_COUNTRY_HEADER not in http_client.caller_headers()
    finally:
        http_client.caller_scope_country.reset(token)


def test_a_step_may_touch_the_whole_allocation_not_only_the_country():
    p = P._from_me({"user": {**ME, "role": "user", "building_ids": [str(A), str(B)], "scope_building_ids": [str(B)]}})
    P.caller_principal.set(p)
    try:
        allowed = {b["id"] for b in plan_scope.build().allowed}
    finally:
        P.caller_principal.set(None)
    assert allowed == {str(A), str(B)}


def test_a_superadmins_chat_reads_are_not_narrowed_by_the_bar():
    p = P._from_me({"user": {**ME, "role": "superadmin", "building_ids": None, "scope_building_ids": [str(B)]}})
    assert p.building_ids is None and p.read_scoped is False


def test_a_country_with_none_of_your_buildings_says_so():
    p = P._from_me({"user": {**ME, "role": "user", "building_ids": [str(A)], "scope_building_ids": []}})
    try:
        ontology_qa.scope_settings(p)
        raise AssertionError("expected NotAllowed")
    except ontology_qa.NotAllowed as exc:
        assert "country chosen on the scope bar" in str(exc)
    q = P._from_me({"user": {**ME, "role": "user", "building_ids": [], "scope_building_ids": None}})
    try:
        ontology_qa.scope_settings(q)
        raise AssertionError("expected NotAllowed")
    except ontology_qa.NotAllowed as exc:
        assert "not allocated to any building" in str(exc)
