"""Any follow-up wording works (Hussain, 11 Dec 2026: "this should happen every time").

A list of phrases decided what was a follow-up ("those", "them", "what about ..."); "list all of the
records" was not on it and was answered with the area cards. Now, whenever the conversation already has an
answer, the router reads the previous question and the start of its answer with the new message, and says
whether the message depends on them (`followup`). When it does, the turn is a follow-up: the agent gets the
previous turn, and a follow-up is never asked back.
"""
from __future__ import annotations

import asyncio
import json
import sys
from types import SimpleNamespace

import pytest

from src.agents import agent_router
from src.agents.orchestrator import DeepAgentOrchestrator

PREV = {"question": "What is the value of the unpaid invoices?",
        "answer": "$32,000.00 is the value of the unpaid invoices at Maple Residential (B-751). This covers 5 unpaid invoice records."}


def _fake_router(monkeypatch, reply: dict) -> dict:
    seen: dict = {}

    class _Messages:
        async def create(self, **kw):
            seen.update(kw)
            return SimpleNamespace(content=[SimpleNamespace(type="text", text=json.dumps(reply))],
                                   usage=SimpleNamespace(input_tokens=1, output_tokens=1))

    class _Client:
        def __init__(self, **kw):
            self.messages = _Messages()

    monkeypatch.setitem(sys.modules, "anthropic", SimpleNamespace(AsyncAnthropic=_Client))
    monkeypatch.setattr(agent_router, "llm_routing_enabled", lambda: True)
    monkeypatch.setattr(agent_router.settings, "anthropic_api_key", "test-key", raising=False)
    monkeypatch.setattr(agent_router, "_catalogue", lambda space=None: ("- udr: records\n- compliance: certificates", {"udr", "compliance"}))
    monkeypatch.setattr(agent_router.llm_cost, "record", lambda *a, **k: None)
    return seen


def test_the_router_is_told_to_judge_follow_ups_and_asked_for_the_flag():
    assert "followup" in agent_router._SCHEMA["properties"]
    assert "followup" in agent_router._SCHEMA["required"]
    assert "PREVIOUS QUESTION" in agent_router._PROMPT and "followup" in agent_router._PROMPT


def test_the_router_reports_a_follow_up(monkeypatch):
    seen = _fake_router(monkeypatch, {"agent": "udr", "also": [], "reason": "the records just answered", "followup": True})
    out = asyncio.run(agent_router.select_agent("list all of the records",
                                                "PREVIOUS QUESTION: What is the value of the unpaid invoices?", space="full"))
    assert out["agent"] == "udr" and out["followup"] is True
    assert "PREVIOUS QUESTION: What is the value of the unpaid invoices?" in seen["messages"][0]["content"]


def test_a_clarify_that_is_a_follow_up_says_so(monkeypatch):
    _fake_router(monkeypatch, {"agent": "clarify", "also": [], "reason": "which records", "followup": True})
    out = asyncio.run(agent_router.select_agent("list all of the records", "PREVIOUS QUESTION: x", space="full"))
    assert out.get("clarify") is True and out["followup"] is True


def test_a_new_question_is_not_a_follow_up(monkeypatch):
    _fake_router(monkeypatch, {"agent": "compliance", "also": [], "reason": "certificates", "followup": False})
    out = asyncio.run(agent_router.select_agent("Which certificates expire next month?", "PREVIOUS QUESTION: x", space="full"))
    assert out["followup"] is False


def _step(monkeypatch, message: str) -> dict:
    from src.agents import orchestrator as orch_mod

    async def last_turn(sid):
        return dict(PREV)
    monkeypatch.setattr(orch_mod.chat_threads, "last_turn", last_turn)
    orch = DeepAgentOrchestrator.__new__(DeepAgentOrchestrator)
    return asyncio.run(orch._conversation_step("s1", message, None, {}))


def test_after_an_answer_the_router_always_sees_the_previous_turn(monkeypatch):
    step = _step(monkeypatch, "why is it so high?")
    assert step["kind"] == "route"
    assert step["router_context"].startswith("PREVIOUS QUESTION: What is the value of the unpaid invoices?")
    assert "PREVIOUS ANSWER" in step["router_context"] and "$32,000.00" in step["router_context"]


def test_the_routers_follow_up_makes_the_turn_a_follow_up(monkeypatch):
    step = _step(monkeypatch, "why is it so high?")
    promoted = DeepAgentOrchestrator._promote_followup(step, {"agent": "udr", "followup": True})
    assert promoted["kind"] == "followup"
    assert "PREVIOUS ANSWER" in promoted["context"] and "$32,000.00" in promoted["previous_answer"]


def test_a_new_question_stays_a_new_question(monkeypatch):
    step = _step(monkeypatch, "Which certificates expire next month?")
    assert DeepAgentOrchestrator._promote_followup(step, {"agent": "compliance", "followup": False})["kind"] == "route"
    assert DeepAgentOrchestrator._promote_followup(step, None)["kind"] == "route"
