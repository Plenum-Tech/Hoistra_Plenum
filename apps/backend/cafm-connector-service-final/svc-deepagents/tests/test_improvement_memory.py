"""The improvement memory: what each instruction change was for, what it was expected to fix, and what happened.

Before 9 Dec 2026 a change to the agents' instructions kept its text and one line of "why". The next draft for the same
failure saw only the newest test, a result said nothing of the chat model it was measured with, and a change that
failed left no trace for whoever tried next. services/harness_memory.py is that record (after "Self-Improvement
Memory", arXiv 2611.18856).

The pure parts are tested without a database. The store itself runs on a throwaway Postgres named by
TRACE_LAB_TEST_DB_URL (the lab's scratch database) and is skipped without it.
"""
from __future__ import annotations

import asyncio
import os
import uuid
from datetime import datetime, timezone

import pytest

from src.services import harness_memory as hm

NOW = {"chat_model": "gpt-6.1-terra", "writer_model": "claude-sonnet-5"}
OLD = {"chat_model": "gpt-5.6-terra", "writer_model": "claude-sonnet-5"}


# ── names and codes ──────────────────────────────────────────────────────────────────────────

def test_two_names_that_read_the_same_are_one_problem():
    assert hm.name_key("The writer drops a capped list.") == hm.name_key("  the WRITER drops   a capped list ")
    assert hm.name_key("The writer drops a capped list") != hm.name_key("The reviewer removes a capped list")


def test_a_code_is_a_citation_never_a_name():
    assert hm.seq_of("P3") == 3 and hm.seq_of(" p12 ") == 12
    assert hm.seq_of("P3 again") is None and hm.seq_of("Problem 3") is None and hm.seq_of(None) is None


def test_only_question_codes_and_known_verdicts_are_kept():
    assert hm.clean_codes(["R41-5", "R41-5", "the lift question", "", "R41-6"]) == ["R41-5", "R41-6"]
    assert hm.clean_codes(["R41-5", "R9-9"], allowed={"R41-5"}) == ["R41-5"]
    assert hm.clean_results({"R41-5": "fixed", "R41-6": "amazing", "not a code!": "fixed"}) == {"R41-5": "fixed"}
    # A lost value is kept as the stage it was lost at; a value or a made-up stage never gets in.
    assert hm.clean_lost({"R41-5": ["dropped_by_writer", "WO-B-301-4533"], "R41-6": "not_in_data",
                          "R41-7": ["nonsense"]}) == {"R41-5": ["dropped_by_writer"], "R41-6": ["not_in_data"]}


# ── a test read against its prediction ───────────────────────────────────────────────────────

def test_a_test_is_read_against_what_was_predicted_before_it():
    out = hm.outcome(["R1-1", "R1-2", "R1-3"],
                     {"R1-1": "fixed", "R1-2": "still_failing", "R1-4": "fixed", "R1-5": "regressed", "R1-6": "passing"})
    assert out == {"hit": ["R1-1"], "missed": ["R1-2"], "untested": ["R1-3"], "also_fixed": ["R1-4"],
                   "regressed": ["R1-5"]}
    assert hm.tally({"a": "fixed", "b": "passing", "c": "still_failing", "d": "regressed", "e": "no_answer"}) == (2, 4), \
        "a question with no answer is not counted as a failure"


def test_a_model_not_recorded_is_not_a_difference():
    assert hm.same_setting(NOW, dict(NOW, space="comp"))
    assert not hm.same_setting(NOW, OLD)
    assert hm.same_setting({"chat_model": "gpt-6.1-terra"}, NOW) and hm.same_setting(None, NOW)


# ── the record, assembled and as a proposer reads it ─────────────────────────────────────────

def _rows():
    at = datetime(2026, 11, 10, 9, 0, tzinfo=timezone.utc)
    probs = [
        {"id": "p1", "seq": 1, "name": "The answering document caps every list at four.", "mode_lineage_id": "lin-1",
         "mode_name": "at_risk_list_dropped", "spec_rule": "S-13", "merged_into": None, "opened_at": at},
        {"id": "p2", "seq": 2, "name": "A duplicate of P1.", "mode_lineage_id": None, "mode_name": None,
         "spec_rule": None, "merged_into": "p1", "opened_at": at},
        {"id": "p3", "seq": 3, "name": "The planner looks a brand name up as the wrong certificate type.",
         "mode_lineage_id": None, "mode_name": None, "spec_rule": None, "merged_into": None, "opened_at": at},
    ]
    atts = [
        {"id": "a1", "problem_id": "p1", "overlay_id": "o1", "source": "trace_lab", "skill": "compliance",
         "doc": "answering", "what": "List every at-risk vendor.", "rationale": "The cap hid them.",
         "predicted": '["R41-5", "R41-6"]', "expects": None, "setting": OLD, "accepted": False,
         "created_at": datetime(2026, 11, 10, 10, 0, tzinfo=timezone.utc)},
        {"id": "a2", "problem_id": "p2", "overlay_id": "o2", "source": "trace_lab", "skill": "compliance",
         "doc": "answering", "what": "Scope the rule to the `at_risk` field.", "rationale": "Generic wording lost.",
         "predicted": ["R41-5"], "expects": None, "setting": NOW, "accepted": True,
         "created_at": datetime(2026, 11, 24, 10, 0, tzinfo=timezone.utc)},
        {"id": "a3", "problem_id": "p3", "overlay_id": None, "source": "skill_lab", "skill": "query-builder",
         "doc": "context-budget", "what": "Rewrote query-builder/context-budget.md", "rationale": "r",
         "predicted": [], "expects": "Fewer cut results.", "setting": NOW, "accepted": None,
         "created_at": datetime(2026, 11, 1, 10, 0, tzinfo=timezone.utc)},
    ]
    obs = [
        {"id": "x1", "attempt_id": "a1", "run": "R47", "results": {"R41-5": "still_failing", "R41-6": "fixed"},
         "lost": {"R41-5": ["dropped_by_writer"]}, "passed": 1, "total": 2, "metrics": None, "setting": OLD,
         "recorded_at": datetime(2026, 11, 10, 11, 0, tzinfo=timezone.utc)},
        {"id": "x2", "attempt_id": "a2", "run": "R52", "results": {"R41-5": "fixed", "R41-6": "regressed"},
         "lost": None, "passed": 1, "total": 2, "metrics": None, "setting": NOW,
         "recorded_at": datetime(2026, 11, 24, 11, 0, tzinfo=timezone.utc)},
    ]
    return probs, atts, obs


def test_a_merged_problem_is_shown_under_the_one_it_joined_and_loses_nothing():
    mem = hm.assemble(*_rows())
    assert [p["code"] for p in mem["problems"]] == ["P1", "P3"], "the problem attempted most recently leads"
    assert mem["aliases"] == {"P2": "P1"}
    assert [a["id"] for a in mem["problems"][0]["attempts"]] == ["a1", "a2"], "P2's attempt is kept, under P1"
    assert mem["problems"][0]["attempts"][0]["predicted"] == ["R41-5", "R41-6"], "stored JSON is read back as a list"


def test_a_proposer_reads_the_change_the_prediction_and_what_the_test_showed():
    text_ = hm.render(hm.assemble(*_rows()), now=NOW)
    assert "P1 · The answering document caps every list at four.  [failure mode at_risk_list_dropped, rule S-13]" in text_
    assert "Attempt 1 · 10 Nov 2026 · skills/compliance/answering.md · not accepted" in text_
    assert "Changed: List every at-risk vendor." in text_ and "Why: The cap hid them." in text_
    assert "Expected to fix: R41-5, R41-6" in text_
    assert "1 of 2 pass; fixed as expected: R41-6; expected and STILL FAILING: R41-5 (dropped_by_writer)." in text_
    assert "Attempt 2 · 24 Nov 2026 · skills/compliance/answering.md · made live by a person" in text_
    assert "REGRESSED: R41-6" in text_, "what a change broke stays in the record even when it was made live"
    assert "Never tested." in text_ and "Expected: Fewer cut results." in text_
    assert "Today's setting: chat model gpt-6.1-terra, writer model claude-sonnet-5." in text_


def test_a_test_made_with_other_models_says_so():
    text_ = hm.render(hm.assemble(*_rows()), now=NOW)
    old_line = next(line for line in text_.splitlines() if "Test R47" in line)
    new_line = next(line for line in text_.splitlines() if "Test R52" in line)
    assert "chat model gpt-5.6-terra" in old_line and "different models from today's" in old_line
    assert "different models" not in new_line


def test_an_empty_record_reads_as_nothing_and_a_long_one_says_what_it_left_out():
    assert hm.render({"problems": []}) == ""
    mem = hm.assemble(*_rows())
    short = hm.render(mem, now=NOW, limit=len(hm.render(mem, now=NOW)) - 20)
    assert "P1 ·" in short and "P3 ·" not in short and "1 older problem(s) are on record and not shown" in short


def test_the_person_deciding_is_shown_the_change_with_what_was_tried_before():
    mem = hm.assemble(*_rows())
    card = hm.for_overlay(mem, "o2")
    assert card["problem"] == "P1" and card["attempt"]["id"] == "a2" and [a["id"] for a in card["earlier"]] == ["a1"]
    assert hm.for_overlay(mem, "nope") is None


def test_the_guidance_has_the_eight_points_and_names_no_company():
    assert [line[:2] for line in hm.GUIDANCE.splitlines()[1:]] == [f"{i}." for i in range(1, 9)]
    assert "cite its code" in hm.GUIDANCE and "never the symptom" in hm.GUIDANCE


# ── the store, on a throwaway Postgres ───────────────────────────────────────────────────────

SCRATCH = os.environ.get("TRACE_LAB_TEST_DB_URL", "")
needs_db = pytest.mark.skipif(not SCRATCH, reason="TRACE_LAB_TEST_DB_URL is not set: the store needs a throwaway Postgres")


def _on_scratch(monkeypatch, coro_fn):
    """Run `coro_fn()` with the module's sessions on the scratch database, its tables dropped first."""
    assert "tracelab_scratch" in SCRATCH and ("localhost" in SCRATCH or "127.0.0.1" in SCRATCH), \
        "these tests drop tables: only the throwaway database"
    from sqlalchemy import text
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from sqlalchemy.pool import NullPool

    async def go():
        engine = create_async_engine(SCRATCH, poolclass=NullPool)
        async with engine.begin() as conn:
            await conn.execute(text("CREATE SCHEMA IF NOT EXISTS plenum_cafm"))
            for t in (hm.OBSERVATIONS, hm.ATTEMPTS, hm.PROBLEMS):
                await conn.execute(text(f"DROP TABLE IF EXISTS {t}"))
        monkeypatch.setattr(hm.database, "AsyncSessionLocal", async_sessionmaker(engine, expire_on_commit=False))
        monkeypatch.setattr(hm, "_ready", False)
        try:
            return await coro_fn()
        finally:
            await engine.dispose()

    return asyncio.run(go())


@needs_db
def test_a_change_is_filed_tested_decided_and_read_back(monkeypatch):
    o1, o2, o3 = (str(uuid.uuid4()) for _ in range(3))

    async def story():
        first = await hm.record_attempt(problem_name="The answering document caps every list at four.", mode="lin-1",
                                        mode_name="at_risk_list_dropped", spec_rule="S-13", overlay_id=o1,
                                        source="trace_lab", skill="compliance", doc="answering",
                                        what="List every at-risk vendor.", rationale="The cap hid them.",
                                        predicted=["R41-5", "R41-6", "not a code!"], setting=OLD, by="boss@plenum.test")
        assert first["problem"] == "P1" and not first["existing"]
        # The same change recorded twice is one attempt.
        again = await hm.record_attempt(problem_name="anything", overlay_id=o1, source="trace_lab")
        assert again == {"problem": "P1", "attempt_id": first["attempt_id"], "existing": True}
        # Cited by code, and named the same but typed differently: both land in P1.
        cited = await hm.record_attempt(problem="p1", overlay_id=o2, source="trace_lab", skill="compliance",
                                        doc="answering", what="Scope it to `at_risk`.", predicted=["R41-5"], setting=NOW)
        typed = await hm.record_attempt(problem_name="  the ANSWERING document caps every list at four ",
                                        source="manual", skill="compliance", doc="review", what="Keep the list.")
        assert cited["problem"] == typed["problem"] == "P1"
        other = await hm.record_attempt(problem_name="The planner looks a brand up as the wrong certificate type.",
                                        overlay_id=o3, source="trace_lab", skill="compliance", doc="planner")
        assert other["problem"] == "P2"
        # A code that names nothing, with no name to fall back on, files nothing; so does a bare code as a name.
        assert await hm.record_attempt(problem="P99", source="manual") is None
        assert await hm.record_attempt(problem_name="P7", source="manual") is None
        assert await hm.record_attempt(problem_name="x", source="somewhere-else") is None

        seen = await hm.record_observation(overlay_id=o1, run="R47", setting=dict(OLD, space="comp"),
                                           results={"R41-5": "still_failing", "R41-6": "fixed"},
                                           lost={"R41-5": ["dropped_by_writer", "WO-B-301-4533"]})
        assert seen["recorded"] and (seen["passed"], seen["total"]) == (1, 2)
        same = await hm.record_observation(overlay_id=o1, run="R47", setting=dict(OLD, space="comp"),
                                           results={"R41-6": "fixed", "R41-5": "still_failing"})
        assert same["recorded"] is False, "the same run read twice is one test"
        # The same run and the same verdicts under a new chat model is a new test: that is the point of the setting.
        after_switch = await hm.record_observation(overlay_id=o1, run="R47", setting=NOW,
                                                   results={"R41-5": "still_failing", "R41-6": "fixed"})
        assert after_switch["recorded"]
        assert await hm.record_observation(overlay_id=str(uuid.uuid4()), run="R1", results={"R1-1": "fixed"}) is None
        assert await hm.record_observation(overlay_id=o1, run="R1", results={}) is None, "nothing to record"

        assert await hm.record_decision(o1, accepted=False, by="boss@plenum.test")
        assert await hm.record_decision(o2, accepted=True, by="boss@plenum.test")
        assert not await hm.record_decision(str(uuid.uuid4()), accepted=True, by="x"), "no such change: nothing marked"
        assert not await hm.record_decision("not-a-uuid", accepted=True, by="x")

        mem = await hm.load()
        p1 = next(p for p in mem["problems"] if p["code"] == "P1")
        assert (p1["mode_name"], p1["spec_rule"]) == ("at_risk_list_dropped", "S-13") and len(p1["attempts"]) == 3
        a1 = next(a for a in p1["attempts"] if a["overlay_id"] == o1)
        assert a1["predicted"] == ["R41-5", "R41-6"] and a1["accepted"] is False and a1["decided_by"] == "boss@plenum.test"
        assert [o["setting"]["chat_model"] for o in a1["observations"]] == ["gpt-5.6-terra", "gpt-6.1-terra"]
        assert a1["observations"][0]["lost"] == {"R41-5": ["dropped_by_writer"]}, "the stage, never the record code"
        text_ = hm.render(mem, now=NOW)
        assert "expected and STILL FAILING: R41-5 (dropped_by_writer)" in text_ and "WO-B-301-4533" not in text_

        merged = await hm.merge("P2", "P1")
        assert merged == {"merged": "P2", "into": "P1"} and await hm.merge("P2", "P1") is None
        mem = await hm.load()
        assert [p["code"] for p in mem["problems"]] == ["P1"] and mem["aliases"] == {"P2": "P1"}
        assert len(mem["problems"][0]["attempts"]) == 4, "the merged problem's attempt came with it"
        # A change cited under the merged code is filed under the problem it joined.
        late = await hm.record_attempt(problem="P2", source="manual", what="One more.")
        assert late["problem"] == "P1"
        # A restart finds the tables and runs no DDL.
        monkeypatch.setattr(hm, "_ready", False)
        monkeypatch.setattr(hm, "_DDL", ["THIS IS NOT SQL"])
        assert await hm.ensure_tables() and len((await hm.load())["problems"]) == 1

    _on_scratch(monkeypatch, story)


# ── the producers: every decision and every measured rewrite reaches the record ──────────────

def _admin():
    from types import SimpleNamespace
    return SimpleNamespace(is_admin=True, email="boss@plenum.test", organization_id=None)


@pytest.mark.parametrize("route,store_fn,accepted", [
    ("live_overlay", "go_live", True), ("drop_overlay", "drop", False),
])
def test_a_decision_on_a_change_is_a_decision_on_its_attempt(monkeypatch, route, store_fn, accepted):
    from src.api.routes import skill_lab as routes

    marked = []

    async def moved(overlay_id, *, by):
        return {"id": overlay_id, "skill": "compliance", "doc": "answering", "status": "x"}

    async def decision(overlay_id, *, accepted, by):
        marked.append((overlay_id, accepted, by))
        return True

    monkeypatch.setattr(routes.skill_overlays, store_fn, moved)
    monkeypatch.setattr(routes.harness_memory, "record_decision", decision)
    asyncio.run(getattr(routes, route)("o-1", principal=_admin()))
    assert marked == [("o-1", accepted, "boss@plenum.test")]


@pytest.mark.parametrize("route,approve", [("approve", True), ("reject", False)])
def test_a_skill_lab_review_is_recorded_too(monkeypatch, route, approve):
    from src.api.routes import skill_lab as routes

    marked = []

    async def review(overlay_id, *, approve, by):
        return {"id": overlay_id, "skill": "query-builder", "doc": "context-budget", "status": "x"}

    async def decision(overlay_id, *, accepted, by):
        marked.append((overlay_id, accepted))
        return True

    monkeypatch.setattr(routes.skill_overlays, "review", review)
    monkeypatch.setattr(routes.harness_memory, "record_decision", decision)
    asyncio.run(getattr(routes, route)("o-2", principal=_admin()))
    assert marked == [("o-2", approve)]


def test_a_decision_that_was_refused_marks_nothing(monkeypatch):
    from fastapi import HTTPException

    from src.api.routes import skill_lab as routes

    marked = []

    async def refused(overlay_id, *, by):
        return None

    async def decision(overlay_id, *, accepted, by):
        marked.append(overlay_id)

    monkeypatch.setattr(routes.skill_overlays, "go_live", refused)
    monkeypatch.setattr(routes.harness_memory, "record_decision", decision)
    with pytest.raises(HTTPException):
        asyncio.run(routes.live_overlay("o-3", principal=_admin()))
    assert marked == []


def test_a_measured_rewrite_is_filed_whether_or_not_it_won(monkeypatch):
    from src.agents import skill_lab

    filed, tests = [], []

    async def attempt(**kw):
        filed.append(kw)
        return {"problem": "P4", "attempt_id": str(uuid.uuid4()), "existing": False}

    async def observation(**kw):
        tests.append(kw)
        return {"recorded": True}

    monkeypatch.setattr(skill_lab.harness_memory, "record_attempt", attempt)
    monkeypatch.setattr(skill_lab.harness_memory, "record_observation", observation)
    cur = {"questions": 4, "score": 0.91, "input_tokens": 52000.0, "usd": 0.12}
    prop = {"questions": 4, "score": 0.93, "input_tokens": 41000.0, "usd": 0.10}
    won = str(uuid.uuid4())
    asyncio.run(skill_lab._remember(
        skill="query-builder", doc="context-budget", run_id="0f" * 16, overlay_id=won, passed_rule=True, by="a@b.test",
        proposal={"problem": "P4", "rationale": "Compact after each register read.", "expects": "Fewer cut results."},
        metrics=skill_lab.measured(cur, prop, "as complete (0.93 vs 0.91) on 21% fewer tokens")))
    assert filed[0]["problem"] == "P4" and filed[0]["overlay_id"] == won and filed[0]["source"] == "skill_lab"
    assert filed[0]["problem_name"].startswith("query-builder/context-budget"), "a fallback, never an entry named P4"
    assert filed[0]["expects"] == "Fewer cut results."
    assert tests[0]["metrics"]["proposed"]["input_tokens"] == 41000.0 and "21% fewer" in tests[0]["metrics"]["verdict"]

    asyncio.run(skill_lab._remember(
        skill="query-builder", doc="context-budget", run_id="0f" * 16, overlay_id=None, passed_rule=True, by=None,
        proposal={"problem": "Results are compacted before the answer has used them.", "rationale": "r", "expects": "e"},
        metrics={"verdict": "v"}))
    assert filed[1]["problem"] is None and filed[1]["problem_name"].startswith("Results are compacted")


def test_the_skill_lab_proposer_is_given_the_record_and_asked_which_problem(monkeypatch):
    from src.agents import skill_lab

    seen = {}

    async def ask(system, prompt, schema, **kw):
        seen.update(prompt=prompt, schema=schema)
        return {"document": "d", "rationale": "r", "problem": "P1", "expects": "e"}

    monkeypatch.setattr(skill_lab, "_ask_json", ask)
    asyncio.run(skill_lab.propose("CURRENT", [], "IMPROVEMENT MEMORY - earlier changes\nP1 · a cause"))
    assert "P1 · a cause" in seen["prompt"] and "HOW TO USE THE IMPROVEMENT MEMORY" in seen["prompt"]
    assert {"problem", "expects"} <= set(seen["schema"]["required"])
    asyncio.run(skill_lab.propose("CURRENT", []))
    assert "IMPROVEMENT MEMORY" not in seen["prompt"].split("EVIDENCE")[1], "no record yet: nothing is invented"
