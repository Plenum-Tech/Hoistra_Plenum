"""A request for a report is a new question (15 Dec 2026).

The 85 stakeholder questions were asked one after another in the live chat. Two rules took four equipment
reports for part of the answer before them:

* "Generate a report of equipment warranties that are still active and those that have expired" contains
  "those", so it was a follow-up and was held to the one building of the previous answer (Varick Commons);
  the next three reports inherited that building's assets.
* "Generate a report of equipment installation permits." followed an answer whose own advice read "confirm
  the outcome", so it was taken as the user's reply, never routed, and answered by the certificate register
  that no permits exist.
"""
from __future__ import annotations

import pytest

from src.agents import domain_chooser
from src.agents import thread_scope as ts
from src.agents.orchestrator import DeepAgentOrchestrator

SELF_CONTAINED = [
    "Generate a report of equipment warranties that are still active and those that have expired.",
    "Generate a report of equipment that require inspection certificates - indicate those that have active "
    "inspection certificates and those that are expired.",
    "Generate report of equipment inspection deficiencies, those that have been resolves, and those still pending.",
    "Generate a report of equipment - include equipment warranties, inspection certificates, and installation "
    "permits that are still active and those that have expired. Seperate report between critical and non-critical systems.",
    "Generate a tracker of recertification due dates, including those that are complete and still pending.",
    "List the leases, marking the ones that expire this year.",
]

POINTS_BACK = [
    "out those which work orders we can't proceed bcoz of vendor compliance?",
    "Which of these save cost, with a corrective action plan?",
    "and the SLA breaches among them?",
    "Out of those that are overdue, which are critical?",
    "Of these which have no vendor?",
    "Which of those are still open?",
    "Show me those.",
]


@pytest.mark.parametrize("question", SELF_CONTAINED)
def test_those_that_names_its_own_set_and_is_not_a_follow_up(question):
    assert not ts.is_followup(question), question
    assert not ts.continues(question), question


@pytest.mark.parametrize("question", POINTS_BACK)
def test_those_alone_still_points_at_the_previous_answer(question):
    assert ts.is_followup(question), question


NEW_QUESTIONS = [
    "Generate a report of equipment installation permits.",
    "Provide energy usage by category (HVAC, Lighting, etc) based on a full month.",
    "Represent property actual costs vs. budgeted costs in terms of percentage of total actual costs vs. percentage of total budgeted cost",
    "By what percentage did cost per unit of energy increase year of year?",
    "Please generate the preventive maintenance schedule.",
    "Was the roof replaced before the purchase?",
    "What are the tax appeal due dates?",
]

REPLIES = ["Maple Residential", "yes, go ahead", "the second one", "bala@example.com", "B-741", "all of them", "confirm"]


@pytest.mark.parametrize("message", NEW_QUESTIONS)
def test_a_message_that_starts_like_a_question_is_routed_not_taken_as_the_reply(message):
    assert DeepAgentOrchestrator._STANDALONE.search(message), message


@pytest.mark.parametrize("message", REPLIES)
def test_a_bare_reply_is_still_a_reply(message):
    assert not DeepAgentOrchestrator._STANDALONE.search(message), message


def test_the_answer_that_caused_it_still_reads_as_asking_back():
    """The advice at the end of an answer can read as a question to the user; that is why the message
    after it has to be judged on its own wording."""
    answer = ("The equipment log records two pending deficiencies.\n\n**What to do**\n"
              "3. Arrange the overdue B-753 generator load test and confirm the outcome.")
    assert domain_chooser.asks_back(answer)
