"""The round loop: draft a change, test it, keep it only if it is better, write down what happened, and go again.

Until 9 Dec 2026 the correction loop took one step per click: a person asked for a draft, approved it for testing,
asked the questions again, read Compare, and asked for another draft. Each draft saw only the newest test. This module
runs those steps as rounds, after the recursive self-improvement loop of "Self-Improvement Memory Enables Continual
Recursive Self-Improvement" (Yu et al., arXiv 2611.18856) - Hoistra's own build of the method, no code taken from it.

One round, for one confirmed failure mode with an approved rule and a regression run:

    draft    the agent reads the improvement memory (every earlier change, what it was expected to fix and what its
             tests showed) and proposes one change, naming its problem and the questions it expects to fix
    screen   a draft that reads the same as an earlier attempt which was tested with these models and fixed nothing
             is turned down before any question is asked: the same wording is not paid for twice
    ask      the regression run's questions are asked again with the candidate text - read by these reruns only
    select   a rule, not a model: the candidate is kept when at least one more question passes than with the best so
             far and none that passed now fails. Otherwise the best so far stands.
    record   the result is filed in the improvement memory under the candidate, kept or not

It stops when every question passes, when the rounds are used up, or when the only values still missing were never
in the data the answer read (no instruction fixes that: it is a code change).

What it never does: nothing it drafts is read by the agents people talk to. The candidate is not put under test in
the store; it is passed to the lab's own reruns in memory. When the loop ends, the best candidate is left as a
PROPOSAL and the others are rejected. A person approves it and makes it live exactly as before.

The loop is stepped by the browser, one step per request, like the reruns it is made of (each question is a real chat
turn in the person's name, and no request may run for minutes). The state travels with the browser; every id in it is
checked against the lab's own rows on each step, so a changed state can only name things the person could already act
on. Nothing new is stored in Trace Lab's database.
"""
from __future__ import annotations

from difflib import SequenceMatcher
from typing import Any

import structlog
from sqlalchemy import text

from . import agent, db, labelling, loop, runs
from .review_errors import Invalid, NotFound

log = structlog.get_logger(__name__)

ROUNDS_DEFAULT, ROUNDS_MAX = 3, 5
#: What one re-asked question costs, for the estimate shown before a loop starts: the measured $0.09 average chat
#: question, rounded up to cover the long ones (23 Nov - 7 Dec 2026: mean $0.105, 90th percentile about $0.20).
USD_PER_QUESTION = 0.20
#: A draft this close in wording to an attempt that fixed nothing is the same attempt.
SAME_WORDING = 0.92
PHASES = ("draft", "ask", "select", "done")
_PASS = ("fixed", "passing")
_ANSWERED = ("fixed", "passing", "still_failing", "regressed")


# ── pure parts ─────────────────────────────────────────────────────────────────────────────────

def select(best_passing: list[str], results: dict[str, str]) -> dict[str, Any]:
    """The selector. `best_passing`: the questions that pass with the best text so far (at the start, with the text
    as it was). `results`: this candidate's verdict per question. Kept only when it gains a question and loses none.
    A question with no answer is neither: it cannot be counted as gained, and it does not count as lost."""
    best = set(best_passing)
    passing = sorted(k for k, v in results.items() if v in _PASS)
    gained = sorted(set(passing) - best)
    lost = sorted(k for k in best if results.get(k) in ("still_failing", "regressed"))
    failing = sorted(k for k, v in results.items() if v in ("still_failing", "regressed"))
    unanswered = sorted(k for k, v in results.items() if v == "no_answer")
    keep = bool(gained) and not lost
    if keep:
        why = f"{len(gained)} more question(s) pass and none that passed now fails"
    elif lost:
        why = f"{len(lost)} question(s) that passed now fail: " + ", ".join(lost)
    else:
        why = "no more questions pass than with the best so far"
    return {"keep": keep, "why": why, "passing": passing, "gained": gained, "lost": lost, "failing": failing,
            "unanswered": unanswered, "all_pass": not failing and not unanswered and bool(passing)}


def round_results(cmp: dict[str, Any], asked: dict[str, str]) -> dict[str, str]:
    """Each question's verdict FOR THIS ROUND, under the code it was drafted from. Compare reads a question's newest
    answer; when this round's rerun saved none (it failed or timed out), the newest answer is an earlier round's, and
    counting it would credit this candidate with another's result - so it is `no_answer`."""
    out: dict[str, str] = {}
    for q in cmp.get("questions") or []:
        key = str(q.get("from") or q.get("question") or "").strip()
        verdict = q.get("verdict")
        if not key or verdict in ("no_expected", None):
            continue
        mine = asked.get(str(q.get("question")))
        if not mine or (q.get("after") or {}).get("turn_id") != mine or verdict not in _ANSWERED:
            out[key] = "no_answer"
        else:
            out[key] = verdict
    return out


def baseline(cmp: dict[str, Any]) -> list[str]:
    """The questions whose marked answer already carried every expected value: what a change must not break."""
    out = []
    for q in cmp.get("questions") or []:
        check = ((q.get("before") or {}).get("check") or {})
        if check.get("status") == "all_found":
            out.append(str(q.get("from") or q.get("question")))
    return sorted(out)


def screened(candidate: dict[str, Any] | None, now: dict[str, Any]) -> str | None:
    """Why a draft is turned down before it is tested, or None. `candidate` is what the memory holds for it
    (agent._memory_of): its own text and the earlier attempts at the same problem with their tests."""
    if not candidate or not str(candidate.get("what") or "").strip():
        return None
    mine = " ".join(str(candidate["what"]).lower().split())
    for e in candidate.get("earlier") or []:
        theirs = " ".join(str(e.get("what") or "").lower().split())
        if not theirs or SequenceMatcher(None, mine, theirs).ratio() < SAME_WORDING:
            continue
        for t in e.get("tests") or []:
            same_models = all(not t.get(k) or not now.get(k) or t.get(k) == now.get(k)
                              for k in ("chat_model", "writer_model"))
            fixed = any(v == "fixed" for v in (t.get("results") or {}).values())
            if same_models and t.get("results") and not fixed:
                return (f"It reads the same as an earlier attempt that was tested in {t.get('run') or 'a run'} with "
                        "these models and fixed nothing.")
    return None


def estimate(questions: int, rounds: int) -> float:
    return round(questions * rounds * USD_PER_QUESTION, 2)


# ── the lab's rows ─────────────────────────────────────────────────────────────────────────────

async def _regression_of(lin: str) -> str | None:
    """The mode's newest regression run, by code."""
    async with db.lab_engine().connect() as conn:
        row = (await conn.execute(text(
            "SELECT r.run_no FROM tracelab.lab_regression_runs g JOIN tracelab.lab_runs r ON r.id = g.run_id "
            "WHERE g.mode_lineage_id = CAST(:m AS uuid) ORDER BY g.created_at DESC LIMIT 1"), {"m": lin})).first()
    return runs.run_code(row[0]) if row else None


async def _candidate_texts(m: labelling.Member, overlay_id: str, lin: str, authorization: str | None
                           ) -> dict[tuple[str, str], str]:
    """The candidate's text and its reviewer clause, read from the store. Only a change of this mode that is still a
    proposal can be a candidate."""
    rows = (await agent._deepagents("GET", "/overlays", authorization)).get("overlays") or []
    out: dict[tuple[str, str], str] = {}
    for o in rows:
        c = agent._change_out(o)
        if c.get("mode") != lin or c.get("status") != "proposed":
            continue
        if c["id"] == overlay_id or c.get("companion_of") == overlay_id:
            out[(o["skill"], o["doc"])] = o.get("content") or ""
    if not out:
        raise NotFound("not_found", "That candidate is no longer a proposal for this failure mode.")
    return out


def _say(state: dict[str, Any], text_: str) -> None:
    state.setdefault("log", []).append({"round": state.get("round"), "text": text_})


# ── start and step ─────────────────────────────────────────────────────────────────────────────

async def start(m: labelling.Member, lineage_id: str, *, rounds: int = ROUNDS_DEFAULT,
                authorization: str | None = None) -> dict[str, Any]:
    """Begin a loop for one failure mode. Asks no model and no question: it says what the loop will run on and what
    it may cost, and the first `step` drafts."""
    runs.require_taxonomist(m)
    runs.require_curator(m)
    lin = loop._uuid(lineage_id)
    rounds = max(1, min(int(rounds or ROUNDS_DEFAULT), ROUNDS_MAX))
    code = await _regression_of(lin)
    if code is None:
        raise Invalid("no_regression", "Build the regression run for this failure mode first: the loop tests each "
                                       "change on its questions.")
    cmp = await loop.compare(m, code)
    with_expected = [q for q in cmp.get("questions") or [] if q.get("verdict") != "no_expected"]
    if not with_expected:
        raise Invalid("no_expected", "None of the regression run's questions has an expected answer, so no change "
                                     "could be told from another.")
    total = len(cmp.get("questions") or [])
    return {"mode": lin, "run": code, "rounds": rounds, "round": 1, "phase": "draft", "candidate": None, "start": 0,
            "asked": {}, "best": None, "baseline": baseline(cmp), "questions": total,
            "checkable": len(with_expected), "usd_estimate": estimate(total, rounds), "asked_total": 0,
            "setting": agent._settings_now(), "space": cmp.get("space"), "spec_rule": cmp.get("spec_rule"),
            "history": [], "log": [], "outcome": None}


async def step(m: labelling.Member, state: dict[str, Any], *, authorization: str | None = None) -> dict[str, Any]:
    """One step of the loop: a draft, up to five questions, or a selection. Returns the state to send back."""
    runs.require_taxonomist(m)
    runs.require_curator(m)
    state = dict(state or {})
    lin = loop._uuid(str(state.get("mode") or ""))
    if state.get("phase") not in PHASES:
        raise Invalid("bad_state", "That is not a loop this page started.")
    if state["phase"] == "done":
        return state
    if state.get("run") != await _regression_of(lin):
        raise Invalid("bad_state", "The failure mode has a newer regression run: start the loop again.")
    state["rounds"] = max(1, min(int(state.get("rounds") or ROUNDS_DEFAULT), ROUNDS_MAX))
    state["round"] = max(1, min(int(state.get("round") or 1), state["rounds"]))
    if state["phase"] == "draft":
        return await _draft(m, state, lin, authorization)
    if state["phase"] == "ask":
        return await _ask(m, state, lin, authorization)
    return await _select(m, state, lin, authorization)


async def _draft(m: labelling.Member, state: dict[str, Any], lin: str, authorization: str | None) -> dict[str, Any]:
    try:
        fix = await agent.draft_fix(m, lin, authorization=authorization, supersede=False)
    except Invalid as exc:
        if getattr(exc, "reason", None) == "data_gap":
            _say(state, "Stopped: the values still missing were never in the data the answers read. That is a code "
                        "change, not an instruction change.")
            return await _finish(m, state, "needs_code_change", authorization)
        raise
    state.update(candidate=fix.get("id"), start=0, asked={}, phase="ask")
    _say(state, f"Drafted a change to {fix.get('path')} for problem {fix.get('problem') or 'not filed'}; expected to "
                f"fix {', '.join(fix.get('predicted') or []) or 'not stated'}.")
    # Screen before paying for any question: the same wording that fixed nothing is not tested again.
    mem = await agent._memory(authorization)
    reason = screened(agent._memory_of(mem, str(fix.get("id"))), agent._settings_now())
    if reason:
        _say(state, "Turned down before testing. " + reason)
        state["history"].append({"round": state["round"], "candidate": fix.get("id"), "path": fix.get("path"),
                                 "kept": False, "screened": True, "why": reason})
        await _reject(m, str(fix.get("id")), authorization)
        return await _next_round(m, state, authorization)
    return state


async def _ask(m: labelling.Member, state: dict[str, Any], lin: str, authorization: str | None) -> dict[str, Any]:
    extra = await _candidate_texts(m, str(state.get("candidate") or ""), lin, authorization)
    out = await loop.rerun(m, state["run"], start=int(state.get("start") or 0), count=loop.RERUN_MAX,
                           authorization=authorization, extra=extra)
    asked = dict(state.get("asked") or {})
    for r in out.get("results") or []:
        if r.get("ok") and r.get("turn_id"):
            asked[str(r["question"])] = str(r["turn_id"])
    state["asked"] = asked
    state["asked_total"] = int(state.get("asked_total") or 0) + int(out.get("asked") or 0)
    if out.get("next_start") is None:
        state["phase"] = "select"
    else:
        state["start"] = out["next_start"]
    return state


async def _select(m: labelling.Member, state: dict[str, Any], lin: str, authorization: str | None) -> dict[str, Any]:
    cmp = await loop.compare(m, state["run"])
    results = round_results(cmp, dict(state.get("asked") or {}))
    best = state.get("best") or None
    verdict = select((best or {}).get("passing") or state.get("baseline") or [], results)
    cand = str(state.get("candidate") or "")
    # Filed whether it is kept or not: a change that fixed nothing is what the next draft most needs to read.
    await agent.record_test(m, cmp, authorization=authorization, overlay_ids=[cand], results=results)
    state["history"].append({"round": state["round"], "candidate": cand, "kept": verdict["keep"], "why": verdict["why"],
                             "passing": len(verdict["passing"]), "of": len([v for v in results.values() if v != "no_answer"]),
                             "gained": verdict["gained"], "lost": verdict["lost"], "unanswered": verdict["unanswered"]})
    if verdict["keep"]:
        if best and best.get("candidate") and best["candidate"] != cand:
            await _reject(m, best["candidate"], authorization)
        state["best"] = {"candidate": cand, "passing": verdict["passing"], "round": state["round"]}
        _say(state, f"Kept: {verdict['why']} ({len(verdict['passing'])} pass).")
    else:
        await _reject(m, cand, authorization)
        _say(state, f"Not kept: {verdict['why']}.")
    if verdict["keep"] and verdict["all_pass"]:
        _say(state, "Every question passes.")
        return await _finish(m, state, "all_pass", authorization)
    # A tested change after which every missing value was never in the data the answer read: another wording
    # cannot put it there. The first draft may still fix a wrong lookup, so this is judged only after a test.
    stages = [s for k, v in agent.test_outcome(cmp)[1].items() if results.get(k) in ("still_failing", "regressed")
              for s in v]
    if stages and all(s == "not_in_data" for s in stages):
        _say(state, "Stopped: after this change the values still missing were never in the data the answers read. "
                    "That is a code change, not an instruction change.")
        return await _finish(m, state, "needs_code_change", authorization)
    return await _next_round(m, state, authorization)


async def _next_round(m: labelling.Member, state: dict[str, Any], authorization: str | None) -> dict[str, Any]:
    if int(state["round"]) >= int(state["rounds"]):
        return await _finish(m, state, "rounds_used", authorization)
    state.update(round=int(state["round"]) + 1, phase="draft", candidate=None, start=0, asked={})
    return state


async def _finish(m: labelling.Member, state: dict[str, Any], outcome: str, authorization: str | None) -> dict[str, Any]:
    best = state.get("best") or None
    state.update(phase="done", outcome=outcome, candidate=None)
    if best:
        _say(state, "The best change is waiting as a proposal. Nothing is live: approve it for testing and make it "
                    "live as usual.")
    else:
        _say(state, "No change was better than the text as it is. Nothing was proposed.")
    return state


async def _reject(m: labelling.Member, overlay_id: str, authorization: str | None) -> None:
    try:
        await agent.reject_change(m, overlay_id, authorization=authorization)
    except Exception as exc:  # noqa: BLE001 - it stays a proposal for a person to reject
        log.warning("improve.reject_failed", change=overlay_id, error=str(exc)[:200])
