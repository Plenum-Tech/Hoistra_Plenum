"""A short instruction that points at what was just answered is a follow-up (11 Dec 2026).

Asked "What is the value of the unpaid invoices?", chat answered "$32,000 ... This covers 5 unpaid invoice
records." The next message, "list all of the records", was read as a new question naming no area and
answered with the six-area cards (session f5f2e603): it has no "those"/"them" and does not start with
"what about" or "now list", so thread_scope.continues said no and the router never saw the previous turn.
"The records" is the thing just answered, and so is a bare "list"/"show"/"break it down" with no area of
its own.
"""
from __future__ import annotations

import pytest

from src.agents.thread_scope import continues

POINTS_AT_THE_LAST_ANSWER = [
    "list all of the records",
    "list all the records",
    "show me the records",
    "show the details",
    "give me the breakdown",
    "list the invoices behind it",
    "break it down",
    "show all of them",
    "list them",
    "itemise it",
]

A_NEW_QUESTION = [
    "list all buildings",
    "list all vendors",
    "show me the certificates expiring next month",
    "which work orders are open at Bishopsgate Tower?",
    "What is the value of the unpaid invoices?",
    "show me energy consumption for B-741 last month",
]


@pytest.mark.parametrize("message", POINTS_AT_THE_LAST_ANSWER)
def test_an_instruction_about_what_was_just_answered_continues_the_thread(message):
    assert continues(message), message


@pytest.mark.parametrize("message", A_NEW_QUESTION)
def test_a_question_with_its_own_subject_does_not(message):
    assert not continues(message), message
