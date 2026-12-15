"""The answer check sees what the writer saw, and both know the scope bar (15 Dec 2026).

"how many buildings are there", asked with portfolio nnn + building ABC on the scope bar, was written
as "There is 1 building ... ABC (B-012). It has 25 floors and a gross area of 10,000 m²." and reached
the user as one line: the answer check (EL-UDR) was handed the turn's calls only, so the records
sub-agent's building row reached it as the one word `task`, and it removed the floors and the area as
unsupported. The writer, told nothing of the scope bar, had also called the scope "the selected
company".
"""
import ast
import inspect

from src.agents import final_answer, orchestrator, udr_response_evaluator

BAR_CONTEXT = ("You are on the Vendors page. The user has set a scope on the scope bar: portfolio nnn, building ABC. "
               "Answer only for that scope, and say which scope the answer covers. The reporting currency is AED. "
               "Write every amount exactly as the records give it, in its own currency, and never convert one.")


def test_the_scope_bar_setting_is_read_from_the_turn_context():
    assert orchestrator._bar_scope_of(BAR_CONTEXT) == "portfolio nnn, building ABC"
    # Currency alone sets no scope; no context, none.
    assert orchestrator._bar_scope_of("The user has set a scope on the scope bar. The reporting currency is AED.") == ""
    assert orchestrator._bar_scope_of(None) == ""


def test_the_writer_is_told_the_scope_bar_and_the_check_reads_it_as_the_request():
    prompt = final_answer._prompt("how many buildings are there", "", [], {}, bar="portfolio nnn, building ABC")
    assert "SCOPE BAR" in prompt and "portfolio nnn, building ABC" in prompt
    assert "SCOPE BAR" not in final_answer._prompt("how many buildings are there", "", [], {})
    token = orchestrator._turn_bar_scope.set("portfolio nnn, building ABC")
    try:
        assert orchestrator._with_bar_scope("how many buildings are there").endswith(
            "(Scope bar: every read was narrowed to portfolio nnn, building ABC.)")
    finally:
        orchestrator._turn_bar_scope.reset(token)
    assert orchestrator._with_bar_scope("how many buildings are there") == "how many buildings are there"


def test_a_sub_agents_own_results_are_evidence_for_the_check():
    row = '{"rows": [{"name": "ABC", "building_code": "B-012", "floors": 25, "gross_area_m2": 10000}]}'
    evidence = udr_response_evaluator._evidence([
        {"tool": "task", "input": {"agent": "udr"}, "output": "task"},
        {"tool": "answer_from_records", "output": row, "agent": "udr"},
    ])
    assert '\\"floors\\": 25' in evidence or '"floors": 25' in evidence


def test_every_answer_check_is_handed_the_sub_agents_results():
    tree = ast.parse(inspect.getsource(orchestrator))
    calls = [n for n in ast.walk(tree) if isinstance(n, ast.Call)
             and getattr(n.func, "id", None) == "evaluate_udr_response"]
    assert calls, "the answer check is called"
    for call in calls:
        kw = {k.arg: ast.unparse(k.value) for k in call.keywords}
        assert "trace.tool_outputs()" in kw["tool_calls"], kw["tool_calls"]
        assert kw["user_message"].startswith("_with_bar_scope("), kw["user_message"]
