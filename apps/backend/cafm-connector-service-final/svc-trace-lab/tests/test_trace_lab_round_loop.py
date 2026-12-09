"""The round loop and the improvement memory (9 Dec 2026).

The correction loop took one step per click and each draft saw only the newest test. Two things were added, after
"Self-Improvement Memory Enables Continual Recursive Self-Improvement" (arXiv 2611.18856):

  * every instruction change is written down BEFORE its test with the problem it is for and the questions it is
    expected to fix, and every test is filed under it with the models it ran on (deepagents keeps the record);
  * `improve` runs draft -> test -> select -> record as rounds, keeping a change only when it is better.

The pure parts are tested here without a database. The loop itself runs on a throwaway Postgres with the model, the
chat turn and deepagents' store stubbed; it skips without TRACE_LAB_TEST_DB_URL.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy import text

from src.services import harness_memory
from tl_scratch import lab_scratch, main_scratch, requires_scratch  # noqa: F401
from trace_lab import agent, improve, labelling, loop, runs
from trace_lab.review_errors import Forbidden, Invalid
from trace_lab_m2_fixtures import principal

ORG = str(uuid.uuid4())
NOW = datetime.now(timezone.utc).replace(microsecond=0)
BEARER = "Bearer person-token"


# ── the selector: a rule, not a model ────────────────────────────────────────────────────────────

def test_a_change_is_kept_only_when_it_gains_a_question_and_loses_none():
    kept = improve.select(["R1-1"], {"R1-1": "passing", "R1-2": "fixed", "R1-3": "still_failing"})
    assert kept["keep"] and kept["gained"] == ["R1-2"] and not kept["all_pass"]
    same = improve.select(["R1-1"], {"R1-1": "passing", "R1-2": "still_failing"})
    assert not same["keep"] and "no more questions pass" in same["why"]
    worse = improve.select(["R1-1"], {"R1-1": "regressed", "R1-2": "fixed"})
    assert not worse["keep"] and worse["lost"] == ["R1-1"], "one fixed and one broken is not an improvement"
    assert improve.select([], {"R1-1": "fixed", "R1-2": "fixed"})["all_pass"]


def test_a_question_with_no_answer_is_neither_gained_nor_lost():
    v = improve.select(["R1-1"], {"R1-1": "no_answer", "R1-2": "fixed"})
    assert v["keep"] and v["lost"] == [] and v["unanswered"] == ["R1-1"]
    assert not v["all_pass"], "a loop does not stop as finished while a question went unanswered"
    assert not improve.select([], {"R1-1": "no_answer"})["keep"]


def test_a_round_is_credited_only_with_the_answers_it_asked_for():
    cmp = {"questions": [
        {"question": "R9-1", "from": "R4-2", "verdict": "fixed", "after": {"turn_id": "t-this-round"}},
        # this round's rerun of R9-2 failed, so its newest answer is an earlier round's
        {"question": "R9-2", "from": "R4-3", "verdict": "fixed", "after": {"turn_id": "t-earlier-round"}},
        {"question": "R9-3", "from": "R4-4", "verdict": "no_expected", "after": None},
    ]}
    got = improve.round_results(cmp, {"R9-1": "t-this-round"})
    assert got == {"R4-2": "fixed", "R4-3": "no_answer"}, "keyed by the question it was drafted from"


def test_the_same_wording_that_fixed_nothing_is_not_tested_again():
    now = {"chat_model": "gpt-6.1-terra", "writer_model": "claude-sonnet-5"}
    failed = {"what": "Blocked and at risk: answer them as two lists.", "tests": [
        {"run": "R47", "results": {"R41-5": "still_failing"}, "chat_model": "gpt-6.1-terra"}]}
    again = {"what": "Blocked and at risk:  answer them as two lists.", "earlier": [failed]}
    assert "fixed nothing" in improve.screened(again, now)
    assert improve.screened({"what": "Name the read and list each at-risk vendor with its reason.",
                             "earlier": [failed]}, now) is None, "a different wording is tested"
    worked = {**failed, "tests": [{"run": "R47", "results": {"R41-5": "fixed"}, "chat_model": "gpt-6.1-terra"}]}
    assert improve.screened({**again, "earlier": [worked]}, now) is None
    # Tested under the previous chat model: the same wording is worth asking again with today's.
    old = {**failed, "tests": [{"run": "R30", "results": {"R41-5": "still_failing"}, "chat_model": "gpt-5.6-terra"}]}
    assert improve.screened({**again, "earlier": [old]}, now) is None
    untested = {**failed, "tests": []}
    assert improve.screened({**again, "earlier": [untested]}, now) is None


def test_the_estimate_is_questions_times_rounds():
    assert improve.estimate(8, 3) == pytest.approx(8 * 3 * improve.USD_PER_QUESTION)


# ── what the agent says for the memory ───────────────────────────────────────────────────────────

MODE = {"name": "blocked_and_at_risk_conflated", "definition": "Mixes blocked and at-risk vendors."}


def test_a_change_is_filed_under_the_problem_the_agent_cites_else_the_modes_own():
    mem = {"problems": [{"code": "P2", "mode_lineage_id": "lin-other"}, {"code": "P5", "mode_lineage_id": "lin-1"}],
           "aliases": {"P6": "P5"}}
    assert agent._problem_for(mem, {"problem": "p2"}, lin="lin-1", mode=MODE) == {"problem": "P2"}
    assert agent._problem_for(mem, {"problem": "P6"}, lin="lin-9", mode=MODE) == {"problem": "P5"}, "a merged code"
    assert agent._problem_for(mem, {"problem": "P99"}, lin="lin-1", mode=MODE) == {"problem": "P5"}, \
        "a code that names nothing falls back to the failure mode's own entry, never to a problem called P99"
    named = agent._problem_for(mem, {"problem": "The answering document caps every list at four items."},
                               lin="lin-1", mode=MODE)
    assert named == {"problem_name": "The answering document caps every list at four items."}
    fresh = agent._problem_for({"problems": []}, {}, lin="lin-1", mode=MODE)
    assert fresh == {"problem_name": "blocked_and_at_risk_conflated: Mixes blocked and at-risk vendors."}


def test_a_prediction_names_only_questions_the_agent_was_shown():
    assert agent._predicted({"predicted": ["r41-5", "R99-9", 7]}, ["R41-5", "R41-6"]) == ["R41-5"]
    assert agent._predicted({}, ["R41-5", "R41-6"]) == ["R41-5", "R41-6"], "none named: all of them"


def test_a_test_is_kept_as_verdicts_and_stages_never_values():
    cmp = {"questions": [
        {"question": "R47-1", "from": "R41-5", "verdict": "still_failing",
         "lost": [{"raw": "WO-B-301-4533", "stage": "dropped_by_writer"}, {"raw": "7", "stage": "not_stated"}]},
        {"question": "R47-2", "from": None, "verdict": "fixed", "lost": []},
        {"question": "R47-3", "from": "R41-7", "verdict": "not_rerun", "lost": []},
    ]}
    results, lost = agent.test_outcome(cmp)
    assert results == {"R41-5": "still_failing", "R47-2": "fixed"}
    assert lost == {"R41-5": ["dropped_by_writer", "not_stated"]}
    assert "WO-B-301-4533" not in repr((results, lost)), "a company's record code never reaches the memory"


def test_the_refine_pass_is_given_the_record_and_asked_for_a_problem_and_a_prediction():
    block = agent._memory_block({"text": "IMPROVEMENT MEMORY - earlier changes\nP1 · a cause", "guidance": "HOW TO USE"},
                                ["R41-5", "R41-6"])
    assert block.startswith("FAILING QUESTIONS: R41-5, R41-6")
    assert "P1 · a cause" in block and "HOW TO USE" in block and "`predicted`" in block and "`problem`" in block
    assert "Nothing has been recorded yet" in agent._memory_block({}, ["R1-1"])
    assert set(agent.REFINE_SCHEMA["required"]) == {"doc", "title", "text", "why", "problem", "predicted"}
    assert "problem" not in agent.FIX_SCHEMA["properties"], "the first draft's reply is unchanged"


# ── the loop, on real lab rows ───────────────────────────────────────────────────────────────────

class Store:
    """deepagents' instruction store and improvement memory, as Trace Lab calls them. The record is assembled and
    rendered by deepagents' own (pure) functions, so the text the agent reads here is the text it reads in production."""

    def __init__(self):
        self.rows: dict[str, dict] = {}
        self.probs: list[dict] = []
        self.atts: list[dict] = []
        self.obs: list[dict] = []
        self.calls: list[tuple[str, str]] = []

    def memory(self) -> dict:
        mem = harness_memory.assemble([dict(p) for p in self.probs], [dict(a) for a in self.atts],
                                      [dict(o) for o in self.obs])
        return {"ok": True, **mem, "guidance": harness_memory.GUIDANCE,
                "text": harness_memory.render(mem, now=agent._settings_now())}

    async def __call__(self, method, path, authorization, body=None):
        self.calls.append((method, path))
        if authorization is None:
            raise Forbidden("signed_out", "Sign in again.")
        if (method, path) == ("POST", "/overlays"):
            oid = str(uuid.uuid4())
            self.rows[oid] = {"id": oid, "skill": body["skill"], "doc": body["doc"], "content": body["content"],
                              "status": "proposed", "evidence": body.get("evidence"), "created_by": "boss@plenum.test",
                              "created_at": f"2026-12-09T10:{len(self.rows):02d}:00"}
            return {"ok": True, "id": oid, "status": "proposed"}
        if (method, path) == ("GET", "/overlays"):
            return {"ok": True, "overlays": list(self.rows.values())}
        if (method, path) == ("GET", "/memory"):
            return self.memory()
        if (method, path) == ("POST", "/memory/attempts"):
            seq = harness_memory.seq_of(body.get("problem"))
            prob = next((p for p in self.probs if p["seq"] == seq), None) if seq else None
            if prob is None:
                key = harness_memory.name_key(body.get("problem_name") or "")
                assert key, "a change is filed under a problem"
                prob = next((p for p in self.probs if harness_memory.name_key(p["name"]) == key), None)
            if prob is None:
                prob = {"id": str(uuid.uuid4()), "seq": len(self.probs) + 1, "name": body["problem_name"],
                        "mode_lineage_id": body.get("mode"), "mode_name": body.get("mode_name"),
                        "spec_rule": body.get("spec_rule"), "merged_into": None, "opened_at": NOW}
                self.probs.append(prob)
            aid = str(uuid.uuid4())
            self.atts.append({"id": aid, "problem_id": prob["id"], "overlay_id": body.get("overlay_id"),
                              "source": body["source"], "skill": body.get("skill"), "doc": body.get("doc"),
                              "what": body.get("what"), "rationale": body.get("rationale"),
                              "predicted": harness_memory.clean_codes(body.get("predicted")), "expects": None,
                              "setting": body.get("setting"), "accepted": None,
                              "created_at": NOW + timedelta(minutes=len(self.atts))})
            return {"ok": True, "problem": harness_memory.problem_code(prob["seq"]), "attempt_id": aid}
        if (method, path) == ("POST", "/memory/observations"):
            att = next(a for a in self.atts if a["overlay_id"] == body["overlay_id"])
            res = harness_memory.clean_results(body.get("results"))
            passed, total = harness_memory.tally(res)
            self.obs.append({"id": str(uuid.uuid4()), "attempt_id": att["id"], "run": body.get("run"), "results": res,
                             "lost": harness_memory.clean_lost(body.get("lost")), "passed": passed, "total": total,
                             "metrics": None, "setting": body.get("setting"),
                             "recorded_at": NOW + timedelta(minutes=30 + len(self.obs))})
            return {"ok": True, "recorded": True}
        oid, action = path.split("/")[2], path.split("/")[3]
        self.rows[oid]["status"] = {"test": "testing", "live": "active", "drop": "rejected"}[action]
        for a in self.atts:
            if a["overlay_id"] == oid and action in ("live", "drop"):
                a["accepted"] = action == "live"
        return {"ok": True, "id": oid, "status": self.rows[oid]["status"]}


async def _turn(main, tid, *, uid, question, answer):
    async with main.begin() as conn:
        await conn.execute(text("""
            INSERT INTO plenum_cafm.agent_trace_turns
                (turn_id, session_id, organization_id, user_id, email, question, answer, route, started_at, ended_at,
                 latency_ms, llm_calls, tool_calls, input_tokens, output_tokens, models, tools, ok)
            VALUES (:tid, 's-1', CAST(:org AS uuid), CAST(:uid AS uuid), 'ann@a.test', :q, :a, 'single:compliance',
                    :at, :at, 1000, 1, 0, 10, 10, CAST('["m"]' AS jsonb), CAST('[]' AS jsonb), true)"""),
            {"tid": tid, "org": ORG, "uid": uid, "q": question, "a": answer, "at": NOW - timedelta(hours=1)})


@requires_scratch
async def test_two_rounds_the_second_reads_what_the_first_got_wrong_and_only_the_better_change_is_left(
        main_scratch, lab_scratch, monkeypatch):  # noqa: F811
    await _turn(main_scratch, "turn-floors", uid=str(uuid.uuid4()),
                question="How many floors does Bishopsgate Tower have?",
                answer="Bishopsgate Tower has 18 floors and 13 open work orders, and no vendor is blocked there.")
    await runs.sync_live(None)
    boss = await labelling.access(principal(None, "superadmin", email="boss@plenum.test"), None, all_companies_ok=True)
    code = (await runs.list_runs(boss))["runs"][0]["code"] + "-1"
    mode = await runs.save_mode(boss, name="wrong_floor_count", definition="States a floor count the records do not hold.")
    lin = mode["lineage_id"]
    await runs.set_cell(boss, code, mode=lin, value="positive")
    with pytest.raises(Invalid) as e:
        await improve.start(boss, lin, authorization=BEARER)
    assert e.value.reason == "no_regression", "the loop tests on the regression run: none yet"
    draft = await loop.draft_spec(boss)
    v = await loop.propose_spec(boss, rules=draft["rules"])
    await loop.decide(boss, "spec_version", v["id"], decision="approved")
    await runs.set_expected(boss, code, expected="Bishopsgate Tower has 22 floors.",
                            evidence={"spec_rule": "S-1", "values": ["22"],
                                      "data": "SELECT floors FROM buildings WHERE name = 'Bishopsgate Tower'"})
    made = await loop.make_regression(boss, lin, company=ORG, space="comp")

    store = Store()
    monkeypatch.setattr(agent, "_deepagents", store)
    monkeypatch.setattr(agent, "_skill_for", lambda qs: "compliance")
    from src.services import skill_overlays as so

    async def no_refresh(force=False):
        return None

    async def nothing_under_test():
        return {}

    monkeypatch.setattr(so, "_active", {})
    monkeypatch.setattr(so, "refresh", no_refresh)
    monkeypatch.setattr(so, "testing_texts", nothing_under_test)

    refine_prompts: list[str] = []

    async def model(system, prompt, schema, max_tokens):
        if "CURRENT TEXT OF THE DOCUMENT" not in prompt:
            return {"doc": "answering", "title": "Floors come from the register", "text": "first draft", "why": "w"}
        refine_prompts.append(prompt)
        assert schema is agent.REFINE_SCHEMA and system == agent.REFINE_SYSTEM
        if len(refine_prompts) == 1:
            return {"doc": "answering", "title": "Floors come from the register",
                    "text": "RULE-A: mention the building's floors.", "why": "The answer guessed the count.",
                    "problem": "The answering document never says where a floor count is read from.",
                    "predicted": [code]}
        return {"doc": "answering", "title": "Floors come from the register",
                "text": "RULE-B: read `floors` from the buildings register and state that figure only.",
                "why": "RULE-A named no read, so the answer still guessed.", "problem": "P1", "predicted": [code]}

    monkeypatch.setattr(agent, "_ask", model)

    from trace_lab import capture, orchestrator_host

    asked: list[dict] = []

    async def run_message(orch, **kw):
        asked.append(kw)
        texts = " ".join((kw.get("candidate") or {}).values())
        answer = "Bishopsgate Tower has 22 floors." if "RULE-B" in texts else "Bishopsgate Tower has 18 floors."
        return SimpleNamespace(answer=answer, error=None, turn_id=f"t-{len(asked)}", spans=[], cards=[], refused=[],
                               turn={"answer": answer})

    async def no_overlays():
        return 0

    monkeypatch.setattr(orchestrator_host, "assert_isolated", lambda: [])
    monkeypatch.setattr(orchestrator_host, "ensure_overlays_readonly", no_overlays)
    monkeypatch.setattr(orchestrator_host, "get_orchestrator", lambda: object())
    monkeypatch.setattr(orchestrator_host, "release_session", lambda sid: None)
    monkeypatch.setattr(capture, "run_message", run_message)

    state = await improve.start(boss, lin, rounds=3, authorization=BEARER)
    assert (state["run"], state["phase"], state["questions"], state["baseline"]) == (made["run"], "draft", 1, [])
    assert state["usd_estimate"] == pytest.approx(3 * improve.USD_PER_QUESTION) and not store.calls, "start asks nothing"

    steps = 0
    while state["phase"] != "done":
        state = await improve.step(boss, state, authorization=BEARER)
        steps += 1
        assert steps < 20
    assert state["outcome"] == "all_pass" and state["round"] == 2, "it stops as soon as every question passes"
    assert [h["kept"] for h in state["history"]] == [False, True]

    # Round 2's draft was given what round 1 tried, what it expected and what its test showed.
    assert "Nothing has been recorded yet" in refine_prompts[0]
    second = refine_prompts[1]
    assert "P1 · The answering document never says where a floor count is read from." in second
    assert "RULE-A: mention the building's floors." in second and f"Expected to fix: {code}" in second
    assert f"expected and STILL FAILING: {code}" in second and "0 of 1 pass" in second
    assert "HOW TO USE THE IMPROVEMENT MEMORY" in second

    # Each candidate was read by its own reruns only, and nothing was ever put under test or made live.
    assert "RULE-A" in " ".join(asked[0]["candidate"].values()) and "RULE-B" in " ".join(asked[1]["candidate"].values())
    assert "RULE-A" not in " ".join(asked[1]["candidate"].values()), "the next candidate replaces the last, not stacks"
    assert not any(p.endswith(("/test", "/live")) for _m, p in store.calls), "no approval is taken for a person"
    mine = [r for r in store.rows.values() if not r["evidence"]["trace_lab"].get("companion_of")]
    assert sorted(r["status"] for r in mine) == ["proposed", "rejected"]
    best = next(r for r in mine if r["status"] == "proposed")
    assert "RULE-B" in best["content"] and state["best"]["candidate"] == best["id"]

    # The record: one problem, two attempts, each with its test and the models it ran on.
    mem = store.memory()
    assert [p["code"] for p in mem["problems"]] == ["P1"] and mem["problems"][0]["mode_lineage_id"] == lin
    first, last = mem["problems"][0]["attempts"]
    assert first["accepted"] is False and first["observations"][0]["results"] == {code: "still_failing"}
    assert last["accepted"] is None and last["observations"][0]["results"] == {code: "fixed"}
    assert first["observations"][0]["lost"] == {code: ["not_stated"]}, "where the value was lost, never the value"
    assert set(last["observations"][0]["setting"]) >= {"chat_model", "writer_model", "space"}
    assert last["observations"][0]["setting"]["space"] == "comp"

    # The person deciding sees the same record on the change.
    seen = await agent.changes(boss, authorization=BEARER, with_memory=True)
    card = next(c for c in seen["proposed"] if c["id"] == best["id"])["memory"]
    assert card["problem"] == "P1" and card["predicted"] == [code] and card["tests"][0]["passed"] == 1
    assert len(card["earlier"]) == 1 and card["earlier"][0]["accepted"] is False

    with pytest.raises(Invalid):
        await improve.step(boss, {**state, "phase": "ask", "run": "R999"}, authorization=BEARER)
    assert (await improve.step(boss, state, authorization=BEARER))["phase"] == "done", "a finished loop stays finished"
