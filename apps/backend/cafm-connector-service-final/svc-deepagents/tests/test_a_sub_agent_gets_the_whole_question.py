"""The orchestrator cut the question short when it handed it to the sub-agent.

11 Dec 2026, on 5174 (turn-53981fec6f3e42c8). Asked "What percentage of reported inspection deficiencies
from prior inspections have been completed? Include both details and summary by category.", the loop
called task("udr", "What percentage of reported inspection deficiencies from prior inspections have been
completed?") - the second sentence gone, although the routing note says to pass the question unedited.
The records agent answered what it was given (60%, 3 of 5) and the details and the summary by category
never were read.

task() now restores the user's whole question when the records agent's prompt is only its first part.
A prompt the loop wrote itself - one part of a two-part question, or the question with context added - is
left alone, and so is any other agent's: a page engine given its own part of a two-part question must not
be handed the other part (11 Dec 2026, before the push). The records agent's task also starts with
today's date, which its recipes count from.
"""
from __future__ import annotations

import asyncio
import re

from src.agents import meta_tools, trace

DATED = re.compile(r"^Today is \d{4}-\d{2}-\d{2} \(\w+\)\.\n\n")

QUESTION = ("What percentage of reported inspection deficiencies from prior inspections have been completed? "
            "Include both details and summary by category.")


class _Runner:
    def __init__(self):
        self.calls: list[tuple[str, str]] = []

    async def run(self, agent: str, prompt: str):
        self.calls.append((agent, prompt))
        return "ok"


def _sent(monkeypatch, prompt: str, question: str | None = QUESTION, agent: str = "udr") -> str:
    runner = _Runner()
    monkeypatch.setattr(meta_tools, "_task_runner", runner)
    turn = None
    if question is not None:
        turn = trace.Turn("turn-test", "s")
        turn.question = question
    monkeypatch.setattr(trace, "current", lambda: turn)
    asyncio.run(meta_tools.task.ainvoke({"agent": agent, "prompt": prompt}))
    sent = runner.calls[0][1]
    if agent == "udr":
        assert DATED.match(sent), sent[:80]
        sent = DATED.sub("", sent, count=1)
    return sent


def test_a_question_cut_short_is_sent_whole(monkeypatch):
    cut = "What percentage of reported inspection deficiencies from prior inspections have been completed?"
    assert _sent(monkeypatch, cut) == QUESTION


def test_spacing_and_case_do_not_hide_the_cut(monkeypatch):
    cut = "what percentage of reported  inspection deficiencies from prior inspections have been completed?"
    assert _sent(monkeypatch, cut) == QUESTION


def test_the_whole_question_is_sent_as_it_is(monkeypatch):
    assert _sent(monkeypatch, QUESTION) == QUESTION


def test_a_prompt_the_loop_wrote_itself_is_left_alone(monkeypatch):
    own = "Count the deficiencies by category at Willow Affordable."
    assert _sent(monkeypatch, own) == own
    longer = QUESTION + " The sample building is B-754."
    assert _sent(monkeypatch, longer) == longer


def test_a_short_fragment_is_not_taken_for_the_question(monkeypatch):
    # A few words that happen to open the question are the loop's own instruction, not a cut.
    assert _sent(monkeypatch, "What percentage") == "What percentage"


def test_without_a_turn_nothing_changes(monkeypatch):
    cut = "What percentage of reported inspection deficiencies from prior inspections have been completed?"
    assert _sent(monkeypatch, cut, question=None) == cut


def test_a_page_engines_part_is_left_as_the_loop_wrote_it(monkeypatch):
    cut = "What percentage of reported inspection deficiencies from prior inspections have been completed?"
    assert _sent(monkeypatch, cut, agent="compliance") == cut
    assert _sent(monkeypatch, cut, agent="wo_engine") == cut


def test_the_records_task_starts_with_todays_date(monkeypatch):
    from datetime import date
    runner = _Runner()
    monkeypatch.setattr(meta_tools, "_task_runner", runner)
    monkeypatch.setattr(trace, "current", lambda: None)
    asyncio.run(meta_tools.task.ainvoke({"agent": "udr", "prompt": "How many leases expire this month?"}))
    today = date.today()
    assert runner.calls[0][1].startswith(f"Today is {today.isoformat()} ({today.strftime('%A')}).")
    assert meta_tools._dated("q", date(2027, 1, 4)) == "Today is 2027-01-04 (Monday).\n\nq"
