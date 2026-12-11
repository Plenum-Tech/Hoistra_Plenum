"""The records agent answered for the sample building, and the answer the user read dropped it.

11 Dec 2026, on 5174. "What is the average work order completion time based on category?" was routed
wo_engine with udr alongside. The udr sub-agent returned the sample building's figures - HVAC 36 hours,
plumbing 8, electrical 4 - and the merged draft led with them. The final writer then kept only the
Work Orders engine's company-wide table (62.9 hours over 8,276 jobs): "a lookup is a short answer ...
one table" and nothing told it which half the question was about (turn-e82a840c2bf34d67).

"Generate the preventive maintenance schedule" (turn-02dab97aac114240) went further wrong: the udr
sub-agent rewrote the question as "... for all buildings" and asked the records engine, so neither half
was the sample building's (Harbor Hospital: E2 and E5 done, E3 and E4 pending, E1 overdue).

Three gaps, each closed here:
1. The router marked a turn "records alongside" only when IT added udr; when the routing model had
   already named udr, the flag stayed False and the routing note's lead instruction never fired.
2. task("udr") on such a turn now carries the scope in code: the building the question names, else every
   building of the company that holds the register (Hussain, 11 Dec 2026: "all buildings").
3. The final writer is told to lead with that building's figures, then the company-wide view.
"""
from __future__ import annotations

import asyncio
import json
import sys
from types import SimpleNamespace

from src.agents import final_answer, meta_tools
from src.http_client import turn_records_alongside

QUESTION = "What is the average work order completion time based on category?"


def _router(monkeypatch, chosen: dict):
    from src.agents import agent_router as ar

    class _M:
        async def create(self, **kw):
            return SimpleNamespace(content=[SimpleNamespace(type="text", text=json.dumps(chosen))],
                                   usage=SimpleNamespace(input_tokens=1, output_tokens=1))
    monkeypatch.setitem(sys.modules, "anthropic", SimpleNamespace(AsyncAnthropic=lambda **k: SimpleNamespace(messages=_M())))
    monkeypatch.setattr(ar, "llm_routing_enabled", lambda: True)
    monkeypatch.setattr(ar.settings, "anthropic_api_key", "k", raising=False)
    monkeypatch.setattr(ar, "_catalogue", lambda space=None: ("- wo_engine\n- udr", {"wo_engine", "udr"}))
    monkeypatch.setattr(ar.llm_cost, "record", lambda *a, **k: None)
    return ar


def test_the_router_marks_alongside_when_the_model_already_named_the_records_agent(monkeypatch):
    # The regression: the routing model returned also=["udr"] itself, so nothing was "added".
    ar = _router(monkeypatch, {"agent": "wo_engine", "also": ["udr"], "reason": "turnaround", "followup": False})
    out = asyncio.run(ar.select_agent(QUESTION, None, space="full"))
    assert out["also"] == ["udr"] and out["records_alongside"] is True


def test_the_router_does_not_mark_alongside_for_a_question_the_rule_does_not_name(monkeypatch):
    ar = _router(monkeypatch, {"agent": "wo_engine", "also": ["udr"], "reason": "two halves", "followup": False})
    out = asyncio.run(ar.select_agent("Which open work orders have spare parts on back order?", None, space="full"))
    assert out["records_alongside"] is False


def test_claiming_the_turn_sets_the_alongside_flag_and_clears_it():
    from src.agents.orchestrator import DeepAgentOrchestrator as O
    O._claim_turn_for_page_engines({"agent": "wo_engine", "also": ["udr"], "records_alongside": True})
    assert turn_records_alongside.get() is True
    O._claim_turn_for_page_engines({"agent": "wo_engine", "also": ["udr"]})
    assert turn_records_alongside.get() is False


class _Runner:
    def __init__(self):
        self.calls: list[tuple[str, str]] = []

    async def run(self, agent: str, prompt: str):
        self.calls.append((agent, prompt))
        return "ok"


def _task(monkeypatch, agent: str, flag: bool) -> str:
    runner = _Runner()
    monkeypatch.setattr(meta_tools, "_task_runner", runner)

    async def go():
        turn_records_alongside.set(flag)
        await meta_tools.task.ainvoke({"agent": agent, "prompt": QUESTION})
    asyncio.run(go())
    sent = runner.calls[0][1]
    if agent == "udr":  # the records agent's task starts with today's date (meta_tools._dated)
        assert sent.startswith("Today is "), sent[:60]
        sent = sent.split("\n\n", 1)[1]
    return sent


def test_the_records_task_is_scoped_to_the_named_building_else_every_building_on_an_alongside_turn(monkeypatch):
    prompt = _task(monkeypatch, "udr", True)
    assert prompt.startswith(QUESTION)
    assert "the building the question names" in prompt
    assert "every building of the company that holds these records" in prompt
    assert "sample" not in prompt  # no other company can see the sample buildings
    assert "answer_from_records" in prompt  # told not to hand it to the records engine


def test_other_tasks_and_other_turns_are_untouched(monkeypatch):
    assert _task(monkeypatch, "wo_engine", True) == QUESTION
    assert _task(monkeypatch, "udr", False) == QUESTION


def test_the_writer_is_told_to_lead_with_the_buildings_records_when_asked():
    prompt = final_answer._prompt(QUESTION, "draft", [], {}, lead=final_answer.RECORDS_ALONGSIDE_LEAD)
    assert "each building of the company that holds them" in prompt and "company-wide" in prompt
    assert "sample" not in final_answer.RECORDS_ALONGSIDE_LEAD
    assert final_answer.RECORDS_ALONGSIDE_LEAD.strip() in prompt


def test_the_writer_prompt_is_unchanged_without_it():
    assert final_answer.RECORDS_ALONGSIDE_LEAD.strip() not in final_answer._prompt(QUESTION, "draft", [], {})


def test_the_orchestrator_passes_the_lead_on_an_alongside_turn(monkeypatch):
    from src.agents.orchestrator import DeepAgentOrchestrator as O
    seen: dict = {}

    async def fake_write(question, draft, **kw):
        seen.update(kw)
        return "answer", {}
    monkeypatch.setattr(final_answer, "write", fake_write)
    self = SimpleNamespace(_planner_llm=None)

    async def go(flag):
        turn_records_alongside.set(flag)
        await O._final_answer(self, QUESTION, "draft", [])
        return seen.get("lead")
    assert asyncio.run(go(True)) == final_answer.RECORDS_ALONGSIDE_LEAD
    assert not asyncio.run(go(False))
