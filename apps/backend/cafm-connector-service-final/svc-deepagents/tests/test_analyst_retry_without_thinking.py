"""The compliance analyst asked again without thinking when its first reply was all thinking (15 Dec 2026).

"Build the audit pack for Compliance: every certificate by building..." thought through all 6,000 output
tokens and wrote nothing, was asked again at low effort with 12,000 and thought through those too: 189 s,
$0.50, no cards. Thinking counts against max_tokens, so the second ask turns it off where the model allows.
"""
import ast
import inspect

from src.agents import orchestrator


def test_thinking_is_turned_off_the_way_each_model_spells_it():
    assert orchestrator._thinking_off("claude-sonnet-5") == {"type": "disabled"}
    assert orchestrator._thinking_off("claude-sonnet-5-5") == {"type": "between_tools"}
    # These cannot turn it off (a 400): lower effort is the only lever, so thinking stays adaptive.
    for m in ("claude-opus-5-5", "claude-fable-5-2", "claude-mythos-5-2"):
        assert orchestrator._thinking_off(m) is None


def test_the_second_ask_goes_without_thinking_only_when_the_first_wrote_nothing():
    src = inspect.getsource(orchestrator.OrchestratorAgent._claude_analyse_compliance) \
        if hasattr(orchestrator, "OrchestratorAgent") else inspect.getsource(orchestrator)
    tree = ast.parse(inspect.getsource(orchestrator))
    retries = [n for n in ast.walk(tree) if isinstance(n, ast.Call)
               and getattr(n.func, "attr", None) == "_claude_analyse_compliance"
               and any(k.arg == "_attempt" for k in n.keywords)]
    assert retries, "the analyst is asked a second time"
    kw = {k.arg: ast.unparse(k.value) for k in retries[0].keywords}
    assert kw["_no_think"] == "out_of_room and (not raw.strip())" or kw["_no_think"] == "out_of_room and not raw.strip()"
    assert "_thinking_off(model) if _no_think else None" in src
