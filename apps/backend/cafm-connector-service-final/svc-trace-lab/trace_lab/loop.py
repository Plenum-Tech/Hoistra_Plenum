"""The correction loop of the review page (3 Nov 2026, migration 0013).

    traces -> human notes -> failure modes -> the answer specification (SPEC.md) -> the prompt, skill or code
    correction -> regression runs -> a rerun, compared with what was answered before

Who decides what:

* People write the notes (step_labels, always under the signed-in person) and the labels (lab_label_cells source
  'manual').
* A coding agent may PROPOSE: a failure mode (a lab_failure_modes row written without a person, created_by null), a
  label (a lab_label_cells row with source 'coding_agent') or an expected answer (lab_expected_answers source
  'coding_agent'), and a specification version. None of it counts until a person decides: a failure mode or an
  expected answer is approved or rejected once (lab_reviews), and an agent's label is only ever a suggestion that a
  person accepts by setting the same value themselves.
* The specification in force is the newest APPROVED version. Its rules are numbered (S-1, S-2 ...) and each names the
  failure mode it guards against. It downloads as SPEC.md; the coding agent commits it and records each correction
  against the rule or mode it fixes (lab_corrections).
* An expected answer is derived from the approved specification and the company's records: its evidence names a rule
  of the specification in force (`spec_rule`) and the records it was read from (`data`). It is never the model's own
  earlier answer: one that repeats an answer recorded for the question is refused.
* A regression run of a failure mode holds the questions people marked positive for it, with their derived expected
  answers and the answer that was marked; asking them again adds the new answer beside the old one, and the
  comparison checks both against the expected values.

Every table is append-only; nothing here writes to Hoistra's database.
"""
from __future__ import annotations

import json
import re
import uuid
from datetime import datetime, timedelta, timezone
from difflib import SequenceMatcher
from typing import Any

import structlog
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from . import conversations, db, golden, grading, labelling, runs
from .annotations import _limits
from .review_errors import Forbidden, Invalid, NotFound

log = structlog.get_logger(__name__)

KINDS = ("failure_mode", "expected_answer", "spec_version")
DECISIONS = ("approved", "rejected")
CORRECTION_KINDS = ("prompt", "skill", "code", "data", "spec")
RULE_CODE = re.compile(r"^S-(\d{1,4})$")
RULES_MAX = 200
RULE_TEXT_MAX = 4000
INTRO_MAX = 20000
NOTE_MAX = 2000
REGRESSION_MAX = 50
RERUN_MAX = 5
#: The questions a failure mode lists on the Loop page (newest first), where their expected answers are added.
QUESTIONS_SHOWN = 20
#: How alike an expected answer may be to an answer recorded for its question before it is refused as a copy.
COPY_RATIO = 0.85
#: Browser events one person may send in a minute; more are dropped, never an error.
EVENTS_PER_MINUTE = 120
EVENT_KINDS = ("answer_shown", "error", "stopped")
SPEC_TITLE = "Hoistra answer specification"
#: Spaces a regression run may be asked in (agents/spaces.py keys).
SPACES = ("full", "ops", "comp", "assets")


def _iso(v: Any) -> str | None:
    return v.isoformat() if isinstance(v, datetime) else (str(v) if v is not None else None)


def _uuid(v: Any) -> str | None:
    try:
        return str(uuid.UUID(str(v))) if v not in (None, "") else None
    except ValueError:
        return None


def _json(v: Any) -> Any:
    if isinstance(v, str):
        try:
            return json.loads(v)
        except ValueError:
            return v
    return v


# ── decisions ──────────────────────────────────────────────────────────────────────────────────

async def _decisions(conn: Any, kind: str, ids: list[str]) -> dict[str, dict[str, Any]]:
    if not ids:
        return {}
    rows = (await conn.execute(text(
        "SELECT subject_id::text AS subject_id, decision, note, reviewer_email, created_at FROM tracelab.lab_reviews "
        "WHERE subject_kind = :kind AND subject_id = ANY(CAST(:ids AS uuid[]))"), {"kind": kind, "ids": ids})).mappings().all()
    return {r["subject_id"]: {"decision": r["decision"], "note": r.get("note"), "by": r.get("reviewer_email"),
                              "at": _iso(r["created_at"])} for r in rows}


async def _insert_decision(conn: Any, m: labelling.Member, kind: str, subject_id: str, decision: str,
                           note: str | None) -> None:
    try:
        async with conn.begin_nested():
            await conn.execute(text(
                "INSERT INTO tracelab.lab_reviews (subject_kind, subject_id, decision, note, reviewer_id, reviewer_email, "
                "reviewer_role) VALUES (:kind, CAST(:sid AS uuid), :decision, :note, CAST(:by AS uuid), :email, :role)"),
                {"kind": kind, "sid": subject_id, "decision": decision, "note": note, "by": m.user_id, "email": m.email,
                 "role": m.role})
    except IntegrityError:
        raise Invalid("already_decided", "Someone has already decided this proposal.") from None


# ── failure modes: what counts, and what is only proposed ─────────────────────────────────────────

async def _mode_rows(conn: Any) -> list[dict[str, Any]]:
    return [dict(r) for r in (await conn.execute(text(
        "SELECT coalesce(lineage_id, id)::text AS lineage_id, id::text AS id, name, definition, tombstone, "
        "created_by::text AS created_by, created_by_email, created_at FROM tracelab.lab_failure_modes "
        "ORDER BY created_at, id"))).mappings().all()]


async def resolve_modes(conn: Any) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """(live, proposed). A version counts when a person wrote it on the page, or a person approved it. The live mode of
    a lineage is its newest counting version (gone when that is a retirement); a newer version nobody has decided is a
    proposal beside it: a new mode, a change, or a retirement."""
    rows = await _mode_rows(conn)
    reviews = await _decisions(conn, "failure_mode", [r["id"] for r in rows if not r["created_by"]])
    by: dict[str, list[dict[str, Any]]] = {}
    for r in rows:
        by.setdefault(r["lineage_id"], []).append(r)
    live: list[dict[str, Any]] = []
    proposed: list[dict[str, Any]] = []
    for lin, versions in by.items():
        counting = [v for v in versions if v["created_by"] or reviews.get(v["id"], {}).get("decision") == "approved"]
        eff = counting[-1] if counting else None
        newest = versions[-1]
        pending = (newest if not newest["created_by"] and newest["id"] not in reviews
                   and (eff is None or newest["created_at"] >= eff["created_at"]) and newest is not eff else None)
        since = _iso(versions[0]["created_at"])
        if eff is not None and not eff["tombstone"]:
            live.append({"lineage_id": lin, "id": eff["id"], "name": eff["name"], "definition": eff.get("definition"),
                         "by": eff.get("created_by_email"), "at": _iso(eff["created_at"]), "since": since,
                         "status": "confirmed", "change_proposed": pending is not None, "_first": versions[0]["created_at"]})
        if pending is not None:
            kind = "retire" if pending["tombstone"] else ("change" if eff is not None and not eff["tombstone"] else "new")
            proposed.append({"lineage_id": lin, "id": pending["id"], "kind": kind, "name": pending.get("name"),
                             "definition": pending.get("definition"), "by": pending.get("created_by_email"),
                             "at": _iso(pending["created_at"]),
                             "current": None if eff is None or eff["tombstone"] else
                             {"name": eff["name"], "definition": eff.get("definition")}})
    live.sort(key=lambda x: (x.pop("_first"), x["lineage_id"]))
    proposed.sort(key=lambda x: x["at"] or "")
    return live, proposed


async def live_modes(conn: Any) -> list[dict[str, Any]]:
    return (await resolve_modes(conn))[0]


async def mode_owners(conn: Any) -> dict[str, str | None]:
    """Who made each failure mode: the person who wrote its lineage's first version (None: the coding agent's)."""
    out: dict[str, str | None] = {}
    for r in await _mode_rows(conn):
        out.setdefault(r["lineage_id"], r["created_by"])
    return out


async def visible_modes(conn: Any, m: labelling.Member | None, modes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The failure modes (live or proposed, each with its lineage_id) the caller sees (23 Nov 2026, Hussain: a
    consultant should not see other failure modes): a Hoistra consultant only the ones they made, which are theirs
    alone; anyone else every mode but a consultant's (labelling.hoistra_consultants). No caller: all of them."""
    if m is None or not modes:
        return modes
    owners = await mode_owners(conn)
    if getattr(m, "own_only", False):
        return [x for x in modes if owners.get(x["lineage_id"]) == m.user_id]
    private = await labelling.hoistra_consultants({o for o in owners.values() if o})
    if not private:
        return modes
    return [x for x in modes if owners.get(x["lineage_id"]) not in private]


# ── expected answers ─────────────────────────────────────────────────────────────────────────────

#: The current expected answer of question `q`: the newest one a person wrote or imported, or a coding agent's that a
#: person approved.
CURRENT_EXPECTED_WHERE = runs.CURRENT_EXPECTED_WHERE


def derivation(evidence: Any, rule_codes: set[str]) -> dict[str, Any]:
    """Whether an expected answer says what it was derived from: a rule of the specification in force and the records
    it was read from."""
    ev = _json(evidence)
    ev = ev if isinstance(ev, dict) else {}
    rule = str(ev.get("spec_rule") or "").strip().upper() or None
    data = ev.get("data") if ev.get("data") not in (None, "", [], {}) else ev.get("reference")
    data = data if data not in (None, "", [], {}) else None
    problems = []
    if not rule:
        problems.append("names no rule of the specification")
    elif rule not in rule_codes:
        problems.append(f"{rule} is not a rule of the approved specification")
    if data is None:
        problems.append("names no company records it was read from")
    return {"derived": not problems, "spec_rule": rule, "data": data, "problems": problems}


def _norm(s: Any) -> str:
    s = re.sub(r"[*_`#|>\-]+", " ", str(s or "").lower())
    return " ".join(s.split())


def copies(expected: str, answers: list[str]) -> bool:
    """True when the expected answer is, near enough, an answer the model gave for the question."""
    e = _norm(expected)
    if not e:
        return False
    for a in answers:
        a = _norm(a)
        if not a:
            continue
        if e == a or (len(e) >= 80 and e in a):
            return True
        sm = SequenceMatcher(None, e, a, autojunk=False)
        if sm.real_quick_ratio() >= COPY_RATIO and sm.quick_ratio() >= COPY_RATIO and sm.ratio() >= COPY_RATIO:
            return True
    return False


async def turn_answers(turn_ids: list[str]) -> dict[str, dict[str, Any]]:
    """{turn_id: {answer, cards}} for recorded answers: Trace Lab's own evidence (scenario, golden, regression and kept
    copies) first, then the chat's records, read-only."""
    ids = [t for t in dict.fromkeys(turn_ids) if t]
    out: dict[str, dict[str, Any]] = {}
    if not ids:
        return out
    async with db.lab_engine().connect() as conn:
        for r in (await conn.execute(text(
                "SELECT turn_id, turn FROM tracelab.evidence_turns WHERE turn_id = ANY(:ids)"), {"ids": ids})).mappings().all():
            t = _json(r["turn"]) or {}
            out[r["turn_id"]] = {"answer": str(t.get("answer") or t.get("final_answer") or ""),
                                 "cards": t.get("cards") or []}
    rest = [t for t in ids if t not in out and not t.startswith("browser:")]
    if rest:
        try:
            async with conversations._read() as conn:
                for r in (await conn.execute(text(
                        f"SELECT turn_id, answer FROM {conversations.TURNS} WHERE turn_id = ANY(:ids)"),
                        {"ids": rest})).mappings().all():
                    out[r["turn_id"]] = {"answer": str(r.get("answer") or ""), "cards": []}
        except Exception as exc:  # noqa: BLE001 - an unreadable record is an answer not seen, not a failure
            log.warning("loop.turn_answers_failed", error=str(exc)[:200])
    return out


async def question_turns(conn: Any, question_id: str) -> list[str]:
    return [r[0] for r in (await conn.execute(text(
        "SELECT turn_id FROM tracelab.lab_question_traces WHERE question_id = CAST(:q AS uuid) ORDER BY created_at, turn_id"),
        {"q": question_id})).all()]


async def refuse_copy(conn: Any, question_id: str, expected: str) -> None:
    answers = await turn_answers(await question_turns(conn, question_id))
    if copies(expected, [a["answer"] for a in answers.values()]):
        raise Invalid("copied_from_answer", "That is the answer the model gave. An expected answer is written from the "
                                            "specification and the company's records, not from the model's answer.")


# ── the specification ────────────────────────────────────────────────────────────────────────────

def _version_out(r: Any, review: dict[str, Any] | None) -> dict[str, Any]:
    return {"id": r["id"], "version": r["version_no"], "intro": r.get("intro"), "rules": _json(r["rules"]) or [],
            "body": r["body"], "source": r["source"], "by": r.get("created_by_email"), "at": _iso(r["created_at"]),
            "based_on": r.get("based_on"),
            "status": (review or {}).get("decision") or "proposed", "review": review}


async def _versions(conn: Any) -> list[dict[str, Any]]:
    rows = (await conn.execute(text(
        "SELECT id::text AS id, version_no, intro, rules, body, based_on::text AS based_on, source, created_by_email, "
        "created_at FROM tracelab.lab_spec_versions ORDER BY version_no DESC"))).mappings().all()
    reviews = await _decisions(conn, "spec_version", [r["id"] for r in rows])
    return [_version_out(r, reviews.get(r["id"])) for r in rows]


async def approved_spec(conn: Any) -> dict[str, Any] | None:
    return next((v for v in await _versions(conn) if v["status"] == "approved"), None)


def rule_codes(spec: dict[str, Any] | None) -> set[str]:
    return {str(r.get("code")).upper() for r in (spec or {}).get("rules") or [] if r.get("code")}


def render(version: int | None, intro: str | None, rules: list[dict[str, Any]], modes: dict[str, str],
           *, approved_by: str | None = None, approved_at: str | None = None) -> str:
    """SPEC.md: the rules people approved, each with the failure mode it guards against."""
    head = f"# {SPEC_TITLE}\n\n"
    head += (f"Version {version}" if version else "Draft") + (
        f" · approved {approved_at[:10]} by {approved_by}" if approved_by and approved_at else "") + "\n\n"
    head += ("Written from the failure modes people confirmed in Hoist Trace Lab. Expected answers are derived from "
             "these rules and the company's records, never from an answer the model gave.\n\n")
    if intro:
        head += intro.strip() + "\n\n"
    out = [head + "## Rules\n"]
    for r in rules:
        out.append(f"\n### {r['code']} · {r.get('title') or modes.get(r.get('mode_lineage_id') or '', '') or 'Rule'}\n\n"
                   f"{str(r.get('text') or '').strip()}\n")
        if r.get("mode_lineage_id"):
            out.append(f"\nFailure mode: {modes.get(r['mode_lineage_id'], 'retired mode')} (`{r['mode_lineage_id']}`)\n")
    return "".join(out)


async def spec_state(m: labelling.Member) -> dict[str, Any]:
    labelling.require_active(m)
    async with db.lab_engine().connect() as conn:
        versions = await _versions(conn)
    approved = next((v for v in versions if v["status"] == "approved"), None)
    return {"approved": approved, "pending": [v for v in versions if v["status"] == "proposed"],
            "history": versions}


async def spec_markdown(m: labelling.Member) -> str | None:
    labelling.require_active(m)
    async with db.lab_engine().connect() as conn:
        spec = await approved_spec(conn)
    return spec["body"] if spec else None


async def _positives(conn: Any, lineage: str | None = None, *, author: str | None = None) -> dict[str, list[str]]:
    """{mode lineage: [question ids]} that a PERSON marked positive (their newest value). Agents' suggestions never count.
    `author`: only that person's (a Hoistra consultant sees only their own marks, 23 Nov 2026)."""
    rows = (await conn.execute(text("""
        SELECT mode, question_id FROM (
          SELECT DISTINCT ON (c.question_id, c.mode_lineage_id, coalesce(c.author_id::text, c.author_email))
                 c.mode_lineage_id::text AS mode, c.question_id::text AS question_id, c.value
            FROM tracelab.lab_label_cells c
           WHERE c.source = 'manual' AND (CAST(:lin AS uuid) IS NULL OR c.mode_lineage_id = CAST(:lin AS uuid))
             AND (CAST(:author AS uuid) IS NULL OR c.author_id = CAST(:author AS uuid))
           ORDER BY c.question_id, c.mode_lineage_id, coalesce(c.author_id::text, c.author_email), c.created_at DESC, c.id DESC
        ) x WHERE value = 'positive'"""), {"lin": lineage, "author": author})).mappings().all()
    out: dict[str, list[str]] = {}
    for r in rows:
        out.setdefault(r["mode"], [])
        if r["question_id"] not in out[r["mode"]]:
            out[r["mode"]].append(r["question_id"])
    return out


async def draft_spec(m: labelling.Member) -> dict[str, Any]:
    """The next version to propose: the rules in force, and a new rule for each confirmed failure mode no rule covers yet,
    worded from the mode's definition. Nothing is stored; a person edits it and proposes it."""
    runs.require_taxonomist(m)
    async with db.lab_engine().connect() as conn:
        spec = await approved_spec(conn)
        modes = await visible_modes(conn, m, await live_modes(conn))
        pos = await _positives(conn)
    rules = [dict(r) for r in (spec or {}).get("rules") or []]
    covered = {r.get("mode_lineage_id") for r in rules}
    live_ids = {md["lineage_id"] for md in modes}
    for r in rules:
        if r.get("mode_lineage_id") and r["mode_lineage_id"] not in live_ids:
            r["mode_retired"] = True
    top = max([int(RULE_CODE.match(str(r.get("code"))).group(1)) for r in rules
               if RULE_CODE.match(str(r.get("code") or ""))] or [0])
    for md in modes:
        if md["lineage_id"] in covered:
            continue
        top += 1
        rules.append({"code": f"S-{top}", "mode_lineage_id": md["lineage_id"], "title": md["name"],
                      "text": ("An answer must not show this failure: "
                               + (md.get("definition") or md["name"]).strip().rstrip(".") + "."),
                      "new": True, "positives": len(pos.get(md["lineage_id"], []))})
    return {"based_on": spec["id"] if spec else None, "base_version": spec["version"] if spec else None,
            "intro": (spec or {}).get("intro"), "rules": rules}


def _clean_rules(rules: Any, live_ids: set[str]) -> list[dict[str, Any]]:
    if not isinstance(rules, list) or not rules:
        raise Invalid("no_rules", "A specification needs at least one rule.")
    if len(rules) > RULES_MAX:
        raise Invalid("too_many_rules", f"Keep the specification under {RULES_MAX} rules.")
    seen: set[str] = set()
    out = []
    for i, r in enumerate(rules, start=1):
        if not isinstance(r, dict):
            raise Invalid("bad_rule", f"Rule {i} is not readable.")
        code = str(r.get("code") or "").strip().upper()
        if not RULE_CODE.match(code):
            raise Invalid("bad_rule_code", f"Rule {i}: a rule code looks like S-1.")
        if code in seen:
            raise Invalid("duplicate_rule", f"{code} is used twice.")
        seen.add(code)
        body = runs._text(r.get("text"), RULE_TEXT_MAX, "rule", f"{code} has no text.")
        lin = _uuid(r.get("mode_lineage_id"))
        if r.get("mode_lineage_id") and lin not in live_ids and not r.get("mode_retired"):
            raise Invalid("mode_not_confirmed", f"{code} names a failure mode that is not confirmed.")
        out.append({"code": code, "mode_lineage_id": lin, "title": runs._opt(r.get("title"), 200, "title"), "text": body})
    return out


async def propose_spec(m: labelling.Member, *, rules: Any, intro: str | None = None,
                       based_on: str | None = None) -> dict[str, Any]:
    """A person proposes a version (from the draft, edited). It is the specification in force once approved."""
    runs.require_taxonomist(m)
    intro = runs._opt(intro, INTRO_MAX, "intro")
    async with db.lab_engine().begin() as conn:
        await _limits(conn)
        modes = await visible_modes(conn, m, await live_modes(conn))
        clean = _clean_rules(rules, {md["lineage_id"] for md in modes})
        names = {md["lineage_id"]: md["name"] for md in modes}
        body = render(None, intro, clean, names)
        row = (await conn.execute(text(
            "INSERT INTO tracelab.lab_spec_versions (intro, rules, body, based_on, source, created_by, created_by_email) "
            "VALUES (:intro, CAST(:rules AS jsonb), :body, CAST(:based AS uuid), 'manual', CAST(:by AS uuid), :email) "
            "RETURNING id::text AS id, version_no"),
            {"intro": intro, "rules": json.dumps(clean), "body": body, "based": _uuid(based_on), "by": m.user_id,
             "email": m.email})).mappings().one()
    return {"id": row["id"], "version": row["version_no"], "status": "proposed"}


# ── deciding proposals ──────────────────────────────────────────────────────────────────────────

async def proposals(m: labelling.Member) -> dict[str, Any]:
    """Everything waiting for a person: failure modes and specification versions (platform team and consultant decide),
    and expected answers of the questions the caller may see (curators decide)."""
    labelling.require_active(m)
    # The questions the caller sees: a Hoistra consultant's own only (runs._scope_q).
    where, p = runs._scope_q(m)
    async with db.lab_engine().connect() as conn:
        _live, modes = await resolve_modes(conn)
        _live, modes = await visible_modes(conn, m, _live), await visible_modes(conn, m, modes)
        versions = [v for v in await _versions(conn) if v["status"] == "proposed"]
        spec = await approved_spec(conn)
        rows = (await conn.execute(text(f"""
            SELECT e.id::text AS id, e.expected, e.expected_id, e.evidence, e.author_email, e.created_at,
                   r.run_no, q.seq_no, q.question, q.id::text AS question_id
              FROM tracelab.lab_expected_answers e JOIN tracelab.lab_questions q ON q.id = e.question_id
              JOIN tracelab.lab_runs r ON r.id = q.run_id
             WHERE e.source = 'coding_agent' AND {where}
               -- Drafted for a live question (auto_expected, 14 Nov 2026: from SPEC.md or the answer key; 19 Nov 2026:
               -- values read from the records): accepted on the session page, never in the Loop.
               AND coalesce(e.evidence->>'drafted_from', '') NOT IN ('SPEC.md', 'answer_key', 'records')
               AND NOT EXISTS (SELECT 1 FROM tracelab.lab_reviews v WHERE v.subject_kind = 'expected_answer'
                                AND v.subject_id = e.id)
               AND NOT EXISTS (SELECT 1 FROM tracelab.lab_expected_answers n WHERE n.question_id = e.question_id
                                AND n.created_at > e.created_at AND n.source <> 'coding_agent')
             ORDER BY e.created_at DESC LIMIT 200"""), p)).mappings().all()
        live_names = {md["lineage_id"]: md["name"] for md in _live}
        suggested = (await conn.execute(text(f"""
            SELECT DISTINCT ON (c.question_id, c.mode_lineage_id) c.id::text AS id, c.mode_lineage_id::text AS lineage,
                   c.created_at, r.run_no, q.seq_no, q.question
              FROM tracelab.lab_label_cells c JOIN tracelab.lab_questions q ON q.id = c.question_id
              JOIN tracelab.lab_runs r ON r.id = q.run_id
             WHERE c.source = 'coding_agent' AND c.value = 'positive' AND {where}
               AND NOT EXISTS (SELECT 1 FROM tracelab.lab_label_cells x WHERE x.question_id = c.question_id
                                AND x.mode_lineage_id = c.mode_lineage_id AND x.source = 'manual')
             ORDER BY c.question_id, c.mode_lineage_id, c.created_at DESC"""), p)).mappings().all()
    if getattr(m, "own_only", False):
        # A Hoistra consultant sees only their own marks (23 Nov 2026): the agent's suggested labels and expected
        # answers waiting in the Loop are not theirs, and a curator decides the expected answers anyway.
        rows, suggested = [], []
    labels = sorted(({"id": r["id"], "question": runs.question_code(r["run_no"], r["seq_no"]), "question_text": r["question"],
                      "mode": r["lineage"], "mode_name": live_names[r["lineage"]], "at": _iso(r["created_at"])}
                     for r in suggested if r["lineage"] in live_names), key=lambda x: x["at"] or "", reverse=True)
    codes = rule_codes(spec)
    expected = [{"id": r["id"], "question": runs.question_code(r["run_no"], r["seq_no"]), "question_text": r["question"],
                 "expected": r["expected"], "expected_id": r.get("expected_id"), "evidence": _json(r.get("evidence")),
                 "by": r.get("author_email"), "at": _iso(r["created_at"]),
                 "derivation": derivation(r.get("evidence"), codes)} for r in rows]
    return {"modes": modes, "spec": versions, "expected": expected, "labels": labels,
            "can_decide_modes": m.active and m.all_companies, "can_decide_expected": runs.can_curate(m)}


async def decide(m: labelling.Member, kind: str, subject_id: str, *, decision: str, note: str | None = None) -> dict[str, Any]:
    """A person approves or rejects one proposal. Final: a second decision is refused.

    Approving a proposed failure mode also accepts the labels the agent suggested for it (as the approver's own) and adds
    its rule to SPEC.md as a new version approved by the same person (Bala, 6 Nov 2026: one click where there were four).
    A suggested label ("label") on a confirmed mode is accepted or rejected here too."""
    if kind == "label":
        return await decide_label(m, subject_id, decision=decision)
    if kind not in KINDS:
        raise NotFound("proposal_not_found", "That proposal is not in Trace Lab.")
    if decision not in DECISIONS:
        raise Invalid("bad_decision", "Choose approve or reject.")
    sid = _uuid(subject_id)
    if sid is None:
        raise NotFound("proposal_not_found", "That proposal is not in Trace Lab.")
    note = runs._opt(note, NOTE_MAX, "note")
    if kind in ("failure_mode", "spec_version"):
        runs.require_taxonomist(m)
    else:
        runs.require_curator(m)
    async with db.lab_engine().begin() as conn:
        await _limits(conn)
        if (await _decisions(conn, kind, [sid])).get(sid):
            raise Invalid("already_decided", "Someone has already decided this proposal.")
        proposal = None
        if kind == "failure_mode":
            _live, pending = await resolve_modes(conn)
            proposal = next((x for x in pending if x["id"] == sid), None)
            if proposal is None:
                raise NotFound("proposal_not_found", "That failure mode is not waiting for a decision.")
        elif kind == "spec_version":
            versions = await _versions(conn)
            v = next((x for x in versions if x["id"] == sid), None)
            if v is None or v["status"] != "proposed":
                raise NotFound("proposal_not_found", "That specification version is not waiting for a decision.")
            if decision == "approved":
                live_ids = {md["lineage_id"] for md in await visible_modes(conn, m, await live_modes(conn))}
                for r in v["rules"]:
                    if r.get("mode_lineage_id") and r["mode_lineage_id"] not in live_ids and not r.get("mode_retired"):
                        raise Invalid("mode_not_confirmed",
                                      f"{r['code']} names a failure mode that is not confirmed any more.")
        else:
            where, p = runs._scope_q(m)
            row = (await conn.execute(text(
                "SELECT e.id::text AS id, e.expected, e.evidence, e.source, e.question_id::text AS question_id "
                "FROM tracelab.lab_expected_answers e JOIN tracelab.lab_questions q ON q.id = e.question_id "
                f"JOIN tracelab.lab_runs r ON r.id = q.run_id WHERE e.id = CAST(:sid AS uuid) AND {where}"),
                {**p, "sid": sid})).mappings().first()
            if row is None or row["source"] != "coding_agent":
                raise NotFound("proposal_not_found", "That expected answer is not waiting for a decision.")
            if decision == "approved":
                d = derivation(row["evidence"], rule_codes(await approved_spec(conn)))
                if not d["derived"]:
                    raise Invalid("not_derived", "An expected answer is approved only when it says which rule of the "
                                                 "approved specification and which company records it was derived "
                                                 "from: it " + "; ".join(d["problems"]) + ".")
                await refuse_copy(conn, row["question_id"], row["expected"])
        await _insert_decision(conn, m, kind, sid, decision, note)
        extra: dict[str, Any] = {}
        if proposal is not None and decision == "approved" and proposal["kind"] in ("new", "change"):
            lin = proposal["lineage_id"]
            extra["labels_accepted"] = await _accept_suggestions(conn, m, lin)
            extra["spec"] = await _add_rule(conn, m, lin, note=f"Added with failure mode {proposal.get('name') or ''}".strip())
            extra["mode"] = lin
    return {"kind": kind, "id": sid, "decision": decision, **extra}


async def _accept_suggestions(conn: Any, m: labelling.Member, lineage: str) -> int:
    """The agent's suggested positives for a mode become the approver's own labels: the approver has just read the note
    and agreed with the mode it came from. A question the approver has already labelled for this mode keeps that label."""
    rows = (await conn.execute(text("""
        SELECT DISTINCT c.question_id::text AS question_id FROM tracelab.lab_label_cells c
         WHERE c.mode_lineage_id = CAST(:lin AS uuid) AND c.source = 'coding_agent' AND c.value = 'positive'
           AND NOT EXISTS (SELECT 1 FROM tracelab.lab_label_cells x WHERE x.question_id = c.question_id
                            AND x.mode_lineage_id = c.mode_lineage_id AND x.source = 'manual'
                            AND coalesce(x.author_id::text, x.author_email) = coalesce(:uid, :email))"""),
        {"lin": lineage, "uid": m.user_id, "email": m.email})).mappings().all()
    for r in rows:
        await conn.execute(text(
            "INSERT INTO tracelab.lab_label_cells (question_id, mode_lineage_id, value, author_id, author_email, author_role) "
            "VALUES (CAST(:q AS uuid), CAST(:lin AS uuid), 'positive', CAST(:by AS uuid), :email, :role)"),
            {"q": r["question_id"], "lin": lineage, "by": m.user_id, "email": m.email, "role": m.role})
    return len(rows)


async def _add_rule(conn: Any, m: labelling.Member, lineage: str, *, note: str | None = None) -> dict[str, Any] | None:
    """A new specification version: the rules in force plus a rule for this confirmed mode, worded from its definition
    (as the draft words it), approved by the person who confirmed the mode. None when a rule already covers the mode.
    The rule can be reworded later with Draft next version."""
    spec = await approved_spec(conn)
    rules = [dict(r) for r in (spec or {}).get("rules") or []]
    if any(r.get("mode_lineage_id") == lineage for r in rules):
        return None
    modes = await visible_modes(conn, m, await live_modes(conn))
    names = {md["lineage_id"]: md["name"] for md in modes}
    md = next((x for x in modes if x["lineage_id"] == lineage), None)
    if md is None:
        raise NotFound("mode_not_found", "That failure mode is not confirmed in Trace Lab.")
    for r in rules:
        if r.get("mode_lineage_id") and r["mode_lineage_id"] not in names:
            r["mode_retired"] = True
    top = max([int(RULE_CODE.match(str(r.get("code"))).group(1)) for r in rules
               if RULE_CODE.match(str(r.get("code") or ""))] or [0])
    code = f"S-{top + 1}"
    rules.append({"code": code, "mode_lineage_id": lineage, "title": md["name"],
                  "text": ("An answer must not show this failure: "
                           + (md.get("definition") or md["name"]).strip().rstrip(".") + ".")})
    clean = _clean_rules(rules, set(names))
    intro = (spec or {}).get("intro")
    row = (await conn.execute(text(
        "INSERT INTO tracelab.lab_spec_versions (intro, rules, body, based_on, source, created_by, created_by_email) "
        "VALUES (:intro, CAST(:rules AS jsonb), :body, CAST(:based AS uuid), 'manual', CAST(:by AS uuid), :email) "
        "RETURNING id::text AS id, version_no"),
        {"intro": intro, "rules": json.dumps(clean), "body": render(None, intro, clean, names),
         "based": (spec or {}).get("id"), "by": m.user_id, "email": m.email})).mappings().one()
    await _insert_decision(conn, m, "spec_version", row["id"], "approved", runs._opt(note, NOTE_MAX, "note"))
    return {"id": row["id"], "version": row["version_no"], "code": code}


async def add_rule(m: labelling.Member, lineage_id: str) -> dict[str, Any]:
    """One click: a confirmed failure mode a person added by hand gets its rule in SPEC.md (a new approved version)."""
    runs.require_taxonomist(m)
    lin = _uuid(lineage_id)
    async with db.lab_engine().begin() as conn:
        await _limits(conn)
        out = await _add_rule(conn, m, lin or "", note="Added from the Loop page")
    if out is None:
        raise Invalid("already_in_spec", "This failure mode already has its rule in SPEC.md.")
    return out


async def decide_label(m: labelling.Member, cell_id: str, *, decision: str) -> dict[str, Any]:
    """A person accepts (positive) or rejects (negative) one label the agent suggested on a confirmed failure mode; the
    value is the person's own, exactly as if they had set it in Labels."""
    if decision not in DECISIONS:
        raise Invalid("bad_decision", "Choose approve or reject.")
    cid = _uuid(cell_id)
    if cid is None or getattr(m, "own_only", False):     # a consultant is shown no suggestions (proposals)
        raise NotFound("proposal_not_found", "That suggestion is not in Trace Lab.")
    labelling.require_active(m)
    where, p = runs._scope_q(m)
    async with db.lab_engine().connect() as conn:
        row = (await conn.execute(text(
            "SELECT c.mode_lineage_id::text AS lineage, r.run_no, q.seq_no, c.source, EXISTS (SELECT 1 FROM "
            "tracelab.lab_label_cells x WHERE x.question_id = c.question_id AND x.mode_lineage_id = c.mode_lineage_id "
            "AND x.source = 'manual') AS decided FROM tracelab.lab_label_cells c JOIN tracelab.lab_questions q "
            f"ON q.id = c.question_id JOIN tracelab.lab_runs r ON r.id = q.run_id WHERE c.id = CAST(:cid AS uuid) AND {where}"),
            {**p, "cid": cid})).mappings().first()
    if row is None or row["source"] != "coding_agent":
        raise NotFound("proposal_not_found", "That suggestion is not waiting for a decision.")
    if row["decided"]:
        raise Invalid("already_decided", "Someone has already labelled this question for this failure mode.")
    out = await runs.set_cell(m, runs.question_code(row["run_no"], row["seq_no"]), mode=row["lineage"],
                              value="positive" if decision == "approved" else "negative")
    return {"kind": "label", "id": cid, "decision": decision, "question": out["question"], "mode": row["lineage"]}


# ── corrections ─────────────────────────────────────────────────────────────────────────────────

async def list_corrections(m: labelling.Member, *, mode: str | None = None) -> list[dict[str, Any]]:
    labelling.require_active(m)
    async with db.lab_engine().connect() as conn:
        rows = (await conn.execute(text(
            "SELECT id::text AS id, mode_lineage_id::text AS mode, spec_rule, kind, reference, description, source, "
            "created_by_email, created_at FROM tracelab.lab_corrections "
            "WHERE CAST(:lin AS uuid) IS NULL OR mode_lineage_id = CAST(:lin AS uuid) ORDER BY created_at DESC LIMIT 500"),
            {"lin": _uuid(mode)})).mappings().all()
    return [{"id": r["id"], "mode": r.get("mode"), "spec_rule": r.get("spec_rule"), "kind": r["kind"],
             "reference": r["reference"], "description": r.get("description"), "source": r["source"],
             "by": r.get("created_by_email"), "at": _iso(r["created_at"])} for r in rows]


async def add_correction(m: labelling.Member, *, kind: str, reference: str, mode: str | None = None,
                         spec_rule: str | None = None, description: str | None = None) -> dict[str, Any]:
    """Record the change made for a failure mode or a rule: a commit, a pull request, a prompt or skill file."""
    runs.require_taxonomist(m)
    if kind not in CORRECTION_KINDS:
        raise Invalid("bad_kind", "Choose prompt, skill, code, data or spec.")
    reference = runs._text(reference, 500, "reference", "Name the change: a commit, a pull request or a file.")
    description = runs._opt(description, 2000, "description")
    lin = _uuid(mode)
    rule = (spec_rule or "").strip().upper() or None
    if not lin and not rule:
        raise Invalid("no_target", "Say which failure mode or rule this change corrects.")
    async with db.lab_engine().begin() as conn:
        await _limits(conn)
        if lin and not any(md["lineage_id"] == lin for md in await visible_modes(conn, m, await live_modes(conn))):
            raise NotFound("mode_not_found", "That failure mode is not confirmed in Trace Lab.")
        if rule and rule not in rule_codes(await approved_spec(conn)):
            raise Invalid("rule_not_found", f"{rule} is not a rule of the approved specification.")
        row = (await conn.execute(text(
            "INSERT INTO tracelab.lab_corrections (mode_lineage_id, spec_rule, kind, reference, description, source, "
            "created_by, created_by_email) VALUES (CAST(:lin AS uuid), :rule, :kind, :ref, :descr, 'manual', "
            "CAST(:by AS uuid), :email) RETURNING id::text AS id, created_at"),
            {"lin": lin, "rule": rule, "kind": kind, "ref": reference, "descr": description, "by": m.user_id,
             "email": m.email})).mappings().one()
    return {"id": row["id"], "mode": lin, "spec_rule": rule, "kind": kind, "reference": reference,
            "description": description, "at": _iso(row["created_at"])}


# ── regression runs ─────────────────────────────────────────────────────────────────────────────

def _expected_out(row: dict[str, Any] | None) -> dict[str, Any] | None:
    """An expected answer as the Loop page's form takes it: text, the records it was read from, its values and rule."""
    if not row:
        return None
    ev = _json(row.get("evidence"))
    ev = ev if isinstance(ev, dict) else {}
    values = ev.get("values") or []
    return {"text": row.get("expected") or "", "records": str(ev.get("data") or ""), "rule": ev.get("spec_rule"),
            "values": [str(v) for v in values] if isinstance(values, list) else [str(values)]}


async def _current_expected(conn: Any, question_id: str) -> dict[str, Any] | None:
    r = (await conn.execute(text(
        "SELECT e.id::text AS id, e.expected, e.expected_id, e.evidence, e.created_at FROM tracelab.lab_expected_answers e "
        f"WHERE e.question_id = CAST(:q AS uuid) AND {CURRENT_EXPECTED_WHERE} ORDER BY e.created_at DESC, e.id DESC LIMIT 1"),
        {"q": question_id})).mappings().first()
    return dict(r) if r else None


async def _newest_expected(conn: Any, q: dict[str, Any]) -> dict[str, Any] | None:
    """A regression question's expected answer: its own, or its source question's when that one is newer (6 Nov 2026).
    The copy is taken when the run is made, so an expected answer written or corrected on the source afterwards would
    otherwise never reach Compare, and the order a person did the steps in would decide the verdict."""
    own = await _current_expected(conn, q["id"])
    ref = str(q.get("scenario_ref") or "")
    if not runs.QUESTION_CODE.match(ref):
        return own
    src_id = (await conn.execute(text(
        "SELECT q.id::text FROM tracelab.lab_questions q JOIN tracelab.lab_runs r ON r.id = q.run_id "
        "WHERE 'R' || r.run_no || '-' || q.seq_no = :c"), {"c": ref.upper()})).scalar()
    src = await _current_expected(conn, src_id) if src_id else None
    if src and (own is None or src["created_at"] > own["created_at"]):
        return src
    return own


async def make_regression(m: labelling.Member, lineage_id: str, *, company: str | None = None,
                          space: str = "full") -> dict[str, Any]:
    """A run of the questions people marked positive for a confirmed failure mode, in one company, each with its derived
    expected answer (when it has one) and the answer that was marked, ready to be asked again after a correction."""
    runs.require_curator(m)
    if space not in SPACES:
        raise Invalid("bad_space", "Choose the instance to ask in: full, ops, comp or assets.")
    lin = _uuid(lineage_id)
    org = _uuid(company) if m.all_companies else m.org
    if org is None:
        raise Invalid("company_required", "Choose the company whose questions make up the regression run.")
    async with db.lab_engine().begin() as conn:
        await _limits(conn)
        modes = {md["lineage_id"]: md for md in await visible_modes(conn, m, await live_modes(conn))}
        if lin not in modes:
            raise NotFound("mode_not_found", "That failure mode is not confirmed in Trace Lab.")
        spec = await approved_spec(conn)
        rule = next((r for r in (spec or {}).get("rules") or [] if r.get("mode_lineage_id") == lin), None)
        if rule is None:
            raise Invalid("not_in_spec", "Add this failure mode to the specification and have the version approved "
                                         "first: expected answers are derived from its rule.")
        codes = rule_codes(spec)
        qids = (await _positives(conn, lin)).get(lin, [])
        rows = (await conn.execute(text(
            "SELECT q.id::text AS id, q.question, q.followups, q.role, q.intent, r.run_no, q.seq_no "
            "FROM tracelab.lab_questions q JOIN tracelab.lab_runs r ON r.id = q.run_id "
            "WHERE q.id = ANY(CAST(:ids AS uuid[])) AND coalesce(q.organization_id, r.organization_id) = CAST(:org AS uuid) "
            "ORDER BY q.asked_at DESC NULLS LAST, r.run_no DESC, q.seq_no DESC"), {"ids": qids, "org": org})).mappings().all()
        picked, seen = [], set()
        for r in rows:
            key = " ".join(r["question"].lower().split())
            if key in seen:
                continue
            seen.add(key)
            picked.append(dict(r))
            if len(picked) >= REGRESSION_MAX:
                break
        if not picked:
            raise Invalid("no_positives", "Nobody has marked a question of this company positive for this failure mode.")
        made = await runs._insert_run(conn, m, kind="synthetic", org=org, source="regression",
                                      title=f"Regression · {modes[lin]['name']} · {rule['code']}"[:runs.TITLE_MAX])
        with_expected = 0
        for seq, q in enumerate(picked, start=1):
            origin = runs.question_code(q["run_no"], q["seq_no"])
            row = {"question": q["question"], "followups": _json(q.get("followups")), "role": q.get("role"),
                   "intent": q.get("intent"), "scenario_ref": origin}
            new_id = await runs._insert_question(conn, m, run_id=made["id"], seq=seq, row=row, org=org, source="regression")
            exp = await _current_expected(conn, q["id"])
            if exp and derivation(exp.get("evidence"), codes)["derived"]:
                ev = _json(exp.get("evidence")) or {}
                await runs._insert_expected(conn, m, question_id=new_id, expected=exp["expected"],
                                            expected_id=exp.get("expected_id"),
                                            evidence={**ev, "copied_from": origin}, source="manual")
                with_expected += 1
            turns = await question_turns(conn, q["id"])
            if turns:
                await conn.execute(text(
                    "INSERT INTO tracelab.lab_question_traces (question_id, turn_id, organization_id, source, created_by, "
                    "created_by_email) VALUES (CAST(:q AS uuid), :t, CAST(:org AS uuid), 'manual', CAST(:by AS uuid), "
                    ":email)"), {"q": new_id, "t": turns[-1], "org": org, "by": m.user_id, "email": m.email})
        await conn.execute(text(
            "INSERT INTO tracelab.lab_regression_runs (run_id, mode_lineage_id, spec_version_id, spec_rule, space, "
            "created_by, created_by_email) VALUES (CAST(:run AS uuid), CAST(:lin AS uuid), CAST(:spec AS uuid), :rule, "
            ":space, CAST(:by AS uuid), :email)"),
            {"run": made["id"], "lin": lin, "spec": spec["id"], "rule": rule["code"], "space": space, "by": m.user_id,
             "email": m.email})
    return {"run": runs.run_code(made["run_no"]), "questions": len(picked), "with_expected": with_expected,
            "mode": lin, "spec_rule": rule["code"], "space": space}


async def _regression_row(conn: Any, run_id: str) -> dict[str, Any] | None:
    r = (await conn.execute(text(
        "SELECT mode_lineage_id::text AS mode, spec_rule, space, spec_version_id::text AS spec_version_id, created_at "
        "FROM tracelab.lab_regression_runs WHERE run_id = CAST(:r AS uuid)"), {"r": run_id})).mappings().first()
    return dict(r) if r else None


class NotSafe(RuntimeError):
    def __init__(self, problems: list[str]) -> None:
        super().__init__("; ".join(problems))
        self.problems = problems


async def rerun(m: labelling.Member, code: str, *, start: int = 0, count: int = RERUN_MAX,
                authorization: str | None = None,
                extra: dict[tuple[str, str], str] | None = None) -> dict[str, Any]:
    """Ask a regression run's questions again, a few per request (each is a real chat turn and costs money). Each new
    answer is kept in Trace Lab's evidence and linked to its question beside the answer it is compared with."""
    from . import capture, orchestrator_host, scenario_store

    runs.require_curator(m)
    count = max(1, min(int(count or RERUN_MAX), RERUN_MAX))
    start = max(0, int(start or 0))
    async with db.lab_engine().connect() as conn:
        run = await runs._run_row(conn, m, code)
        reg = await _regression_row(conn, run["id"])
        if reg is None:
            raise Invalid("not_regression", "Only a regression run is asked again from here.")
        qs = [dict(r) for r in (await conn.execute(text(
            "SELECT id::text AS id, seq_no, question FROM tracelab.lab_questions WHERE run_id = CAST(:r AS uuid) "
            "ORDER BY seq_no"), {"r": run["id"]})).mappings().all()]
    org = run["organization_id"]
    batch = qs[start:start + count]
    if not batch:
        return {"asked": 0, "next_start": None, "total": len(qs), "results": []}
    problems = orchestrator_host.assert_isolated()
    if problems:
        raise NotSafe(problems)
    await orchestrator_host.ensure_overlays_readonly()
    orchestrator = orchestrator_host.get_orchestrator()
    mm = labelling.for_org(m, org)
    asker = labelling.company_view(mm.principal, org)
    # The instruction changes a person approved but has not made live are read by THIS rerun only (Bala, 5 Nov
    # 2026): the agents everyone else talks to keep the live text until a person makes the change live.
    from . import agent as _agent

    candidate = await _agent.under_test()
    if extra:
        # A round loop's candidate (improve.py, 9 Dec 2026): text nobody has approved for testing, read by this
        # rerun only, over whatever is under test for the same document. It never reaches the store's testing state.
        candidate = {**(candidate or {}), **extra}
    results = []
    for q in batch:
        sid = f"regression-{uuid.uuid4().hex[:12]}"
        qcode = runs.question_code(run["run_no"], q["seq_no"])
        try:
            ct = await capture.run_message(orchestrator, question=q["question"], session_id=sid, page_context=None,
                                           principal=asker, organization_id=org, authorization=authorization,
                                           space=reg["space"], candidate=candidate or None)
            tid = scenario_store.turn_id_for(sid, str(getattr(ct, "turn_id", "") or sid))
            turn = dict(getattr(ct, "turn", None) or {})
            turn.setdefault("answer", getattr(ct, "answer", "") or "")
            item = {"turn_id": tid, "turn": turn, "spans": list(getattr(ct, "spans", None) or []),
                    "cards": list(getattr(ct, "cards", None) or []), "refused": list(getattr(ct, "refused", None) or []),
                    "result": {"scenario_id": qcode, "space": reg["space"], "engine": None, "role": None, "style": None,
                               "difficulty": None, "in_module": True, "gate_ok": None}}
            async with db.lab_engine().begin() as conn:
                await _limits(conn)
                await scenario_store._evidence(conn, org, tid, item)
                await conn.execute(text(
                    "INSERT INTO tracelab.lab_question_traces (question_id, turn_id, organization_id, source, created_by, "
                    "created_by_email) VALUES (CAST(:q AS uuid), :t, CAST(:org AS uuid), 'manual', CAST(:by AS uuid), "
                    ":email) ON CONFLICT (question_id, turn_id) DO NOTHING"),
                    {"q": q["id"], "t": tid, "org": org, "by": m.user_id, "email": m.email})
            results.append({"question": qcode, "turn_id": tid, "ok": not getattr(ct, "error", None),
                            "error": getattr(ct, "error", None)})
        except Exception as exc:  # noqa: BLE001 - one question must not end the batch
            log.warning("loop.rerun_question_failed", question=qcode, error=str(exc)[:300])
            results.append({"question": qcode, "ok": False, "error": str(exc)[:300]})
        finally:
            orchestrator_host.release_session(sid)
    nxt = start + len(batch)
    filed: list[str] = []
    if nxt >= len(qs) and not extra:
        # The last question has been asked: the run's result is filed in the improvement memory under the change it
        # tested, with the models it ran on (9 Dec 2026). Before this a result existed only while Compare was open.
        try:
            filed = await _agent.record_test(m, await compare(m, code), authorization=authorization)
        except Exception as exc:  # noqa: BLE001 - the answers are saved; only the memory entry is missing
            log.warning("loop.test_not_filed", run=code, error=str(exc)[:200])
    return {"asked": len(batch), "next_start": nxt if nxt < len(qs) else None, "total": len(qs), "results": results,
            "under_test": sorted(f"skills/{k[0]}/{k[1]}.md" for k in (candidate or {})), "filed_under": filed}


def _items(expected: dict[str, Any] | None) -> list[dict[str, Any]]:
    """The values an answer must carry: the derived evidence's `values` when given, else read from the expected text."""
    if not expected:
        return []
    ev = _json(expected.get("evidence")) or {}
    vals = ev.get("values") if isinstance(ev, dict) else None
    try:
        if isinstance(vals, list) and vals:
            return golden.parse_expected_values("; ".join(str(v) for v in vals))
    except ValueError:
        return []
    return _facts(str(expected.get("expected") or ""))


#: A record code written in an expected answer: WO-B-301-4533, B-301-LIFT-4471, LOLER-B-301-4471.
_CODE = re.compile(r"\b[A-Z][A-Z0-9]*(?:-[A-Z0-9]+){2,}\b")


def _facts(sentence: str) -> list[dict[str, Any]]:
    """The checkable facts of an expected answer written as a sentence: its record codes and its dates (4 Nov 2026:
    R35-1's sentence became one item no answer could contain, and a fixed answer read "still failing"). A count of
    days is left out: it changes every day."""
    items: list[dict[str, Any]] = []
    for code in dict.fromkeys(_CODE.findall(sentence)):
        items.append({"raw": code, "kind": "code", "value": code})
    for d, _a, _b in golden.dates_in(sentence):
        if not any(i["kind"] == "date" and i["value"] == d.isoformat() for i in items):
            items.append({"raw": d.isoformat(), "kind": "date", "value": d.isoformat()})
    return items


def _verdict(before: str | None, after: str | None, *, answered: bool = True) -> str:
    """`answered` False: the rerun saved no answer (it ran out of time or failed), which says nothing about the
    correction - "no answer", never "still failing" (6 Nov 2026)."""
    if after is None:
        return "not_rerun"
    if not answered:
        return "no_answer"
    if after == "all_found":
        return "passing" if before == "all_found" else "fixed"
    return "regressed" if before == "all_found" else "still_failing"


#: Where an expected value went missing on its way to the answer (10 Nov 2026). R42, R44, R45 and R46 came back Still
#: failing for four different reasons and each took a person reading the rerun's steps to find which.
LOST_STAGES = ("not_in_data", "not_stated", "dropped_by_writer", "removed_in_review", "lost_at_the_end", "said_anyway")
#: Figures an answer works out from the rows (a count, a total, a share): no read carries them, so one that is missing
#: is the answer's to state, never a data gap (R47, 10 Nov 2026).
_FIGURES = ("number", "money", "percent")
_REVISION = ("analyst_revision", "revision")
_DATA_KINDS = ("tool", "stage", "db_query", "retrieval", "span")


def _is_figure(item: dict[str, Any]) -> bool:
    """A count, total or share - "7", "seven", "£4,200", "12%" - which an answer works out rather than reads."""
    if item.get("kind") in _FIGURES:
        return True
    v = grading.words_to_digits(str(item.get("value") or "")).strip().replace(",", "")
    return bool(re.fullmatch(r"[£$€]?\d+(?:\.\d+)?%?", v))


def _text_of(v: Any) -> str:
    return v if isinstance(v, str) else json.dumps(v, default=str) if v is not None else ""


def _has(item: dict[str, Any], text_: str) -> bool:
    return bool(grading.check_values([{**item, "negate": False}], text_, [])["items"][0]["ok"])


def where_lost(items: list[dict[str, Any]], spans: list[dict[str, Any]], answer: str,
               cards: list[dict[str, Any]] | None) -> list[dict[str, str]]:
    """Each expected value the final answer misses (or a must-not value it says) and the first step it is lost at:
    the reads (`tool` steps), the step that wrote the answer (the analyst, else the last model call before any
    review), the review's revision, then the final answer."""
    steps = sorted(spans or [], key=lambda x: x.get("seq") or 0)
    # What the answer read: every data step - a tool call, a pipeline stage (the compliance pipeline's 'fetch'), a query.
    tools = "\n".join(_text_of(x.get("output")) for x in steps if x.get("kind") in _DATA_KINDS)
    review_at = next((i for i, x in enumerate(steps) if x.get("name") == "review"), len(steps))
    # The step that wrote the answer: the last analyst call before any review (a first reply can be unreadable and asked
    # again), else the last model call before it.
    writer = next((x for x in reversed(steps[:review_at]) if x.get("name") == "analyst"), None) or next(
        (x for x in reversed(steps[:review_at]) if x.get("kind") in ("llm", "generation")), None)
    revision = next((x for x in steps if x.get("name") in _REVISION), None)
    final = grading.check_values(items, answer or "", cards or []) if items else {"items": []}
    out = []
    for item, got in zip(items, final["items"]):
        if got.get("ok") is not False:
            continue
        if item.get("negate"):
            out.append({"raw": item.get("raw"), "stage": "said_anyway"})
            continue
        written = writer is not None and _has(item, _text_of(writer.get("output")))
        if not written and not _has(item, tools):
            stage = "not_stated" if _is_figure(item) else "not_in_data"
        elif not written:
            stage = "dropped_by_writer"
        elif revision is not None and not _has(item, _text_of(revision.get("output"))):
            stage = "removed_in_review"
        else:
            stage = "lost_at_the_end"
        out.append({"raw": item.get("raw"), "stage": stage})
    return out


async def _steps_of(turn_id: str) -> list[dict[str, Any]]:
    """A rerun's steps as Trace Lab keeps them (name, kind, output), read-only."""
    async with db.lab_engine().connect() as conn:
        rows = (await conn.execute(text(
            "SELECT seq, span FROM tracelab.evidence_spans WHERE turn_id = :t ORDER BY seq"), {"t": turn_id})).mappings().all()
    out = []
    for r in rows:
        sp = _json(r["span"]) or {}
        out.append({"seq": r["seq"], "name": sp.get("name"), "kind": sp.get("kind"), "output": sp.get("output")})
    return out


async def compare(m: labelling.Member, code: str) -> dict[str, Any]:
    """Each question of a regression run: the answer people marked, the newest answer, and whether each carries the
    expected values; with what people say of the newest answer for the run's failure mode."""
    labelling.require_active(m)
    async with db.lab_engine().connect() as conn:
        run = await runs._run_row(conn, m, code)
        reg = await _regression_row(conn, run["id"])
        if reg is None:
            raise Invalid("not_regression", "Only a regression run is compared from here.")
        qs = [dict(r) for r in (await conn.execute(text(
            "SELECT id::text AS id, seq_no, question, scenario_ref FROM tracelab.lab_questions "
            "WHERE run_id = CAST(:r AS uuid) ORDER BY seq_no"), {"r": run["id"]})).mappings().all()]
        spec = await approved_spec(conn)
        codes = rule_codes(spec)
        expected = {q["id"]: await _newest_expected(conn, q) for q in qs}
        links = {q["id"]: await question_turns(conn, q["id"]) for q in qs}
        cells = (await conn.execute(text("""
            SELECT DISTINCT ON (c.question_id, coalesce(c.author_id::text, c.author_email))
                   c.question_id::text AS question_id, c.value
              FROM tracelab.lab_label_cells c JOIN tracelab.lab_questions q ON q.id = c.question_id
             WHERE q.run_id = CAST(:r AS uuid) AND c.mode_lineage_id = CAST(:lin AS uuid) AND c.source = 'manual'
             ORDER BY c.question_id, coalesce(c.author_id::text, c.author_email), c.created_at DESC, c.id DESC"""),
            {"r": run["id"], "lin": reg["mode"]})).mappings().all()
    answers = await turn_answers([t for ts in links.values() for t in ts])
    out, summary = [], {"fixed": 0, "passing": 0, "still_failing": 0, "regressed": 0, "no_answer": 0, "not_rerun": 0,
                        "no_expected": 0}
    for q in qs:
        exp = expected[q["id"]]
        items = _items(exp)
        ts = links[q["id"]]
        before_t, after_t = (ts[0] if ts else None), (ts[-1] if len(ts) > 1 else None)

        def check(t: str | None) -> dict[str, Any] | None:
            if t is None:
                return None
            a = answers.get(t) or {"answer": "", "cards": []}
            return {"turn_id": t, "answer": a["answer"][:4000],
                    "check": grading.check_values(items, a["answer"], a["cards"]) if items else None}
        before, after = check(before_t), check(after_t)
        if not items:
            verdict = "no_expected"
        else:
            verdict = _verdict((before or {}).get("check", {}).get("status") if before else None,
                               (after or {}).get("check", {}).get("status") if after else None,
                               answered=bool(after and str(after.get("answer") or "").strip()))
        summary[verdict] += 1
        # Where each missing value was lost in the rerun (10 Nov 2026), so the next draft starts from it.
        lost: list[dict[str, str]] = []
        if verdict in ("still_failing", "regressed") and after_t:
            try:
                a = answers.get(after_t) or {"answer": "", "cards": []}
                lost = where_lost(items, await _steps_of(after_t), a["answer"], a["cards"])
            except Exception as exc:  # noqa: BLE001 - a verdict without its diagnosis, never a broken compare
                log.warning("loop.where_lost_failed", error=str(exc)[:200])
        said = [c["value"] for c in cells if c["question_id"] == q["id"] and c["value"]]
        out.append({"question": runs.question_code(run["run_no"], q["seq_no"]), "text": q["question"],
                    "from": q.get("scenario_ref"), "expected": exp["expected"] if exp else None,
                    "derived": derivation((exp or {}).get("evidence"), codes)["derived"] if exp else False,
                    "before": before, "after": after, "verdict": verdict, "lost": lost,
                    "people": {"positive": said.count("positive"), "negative": said.count("negative")}})
    return {"run": runs.run_code(run["run_no"]), "mode": reg["mode"], "spec_rule": reg["spec_rule"],
            "space": reg["space"], "summary": summary, "questions": out}


# ── the loop at a glance ───────────────────────────────────────────────────────────────────────

async def overview(m: labelling.Member) -> dict[str, Any]:
    """Each confirmed failure mode and how far round the loop it is: people's positives, its rule in the approved
    specification, the corrections made for it, and its regression runs with their latest comparison."""
    labelling.require_active(m)
    where, p = runs._scope(m, "r")
    # The questions shown under each mode: a Hoistra consultant's own only (runs._scope_q).
    where_q, pq = runs._scope_q(m)
    own_only = getattr(m, "own_only", False)
    async with db.lab_engine().connect() as conn:
        live, proposed = await resolve_modes(conn)
        # The caller's modes only (visible_modes): a Hoistra consultant's are theirs alone.
        live, proposed = await visible_modes(conn, m, live), await visible_modes(conn, m, proposed)
        spec = await approved_spec(conn)
        # A Hoistra consultant: only the positives they set themselves.
        pos = await _positives(conn, author=m.user_id if own_only else None)
        all_ids = sorted({qid for ids in pos.values() for qid in ids})
        qrows = {r["id"]: dict(r) for r in (await conn.execute(text(
            f"SELECT q.id::text AS id, r.run_no, q.seq_no, q.question, "
            f"coalesce(q.organization_id, r.organization_id)::text AS company, "
            f"EXISTS (SELECT 1 FROM tracelab.lab_expected_answers e WHERE e.question_id = q.id AND {CURRENT_EXPECTED_WHERE}) "
            f"AS has_expected FROM tracelab.lab_questions q JOIN tracelab.lab_runs r ON r.id = q.run_id "
            f"WHERE q.id = ANY(CAST(:ids AS uuid[])) AND {where_q}"), {**pq, "ids": all_ids})).mappings().all()}
        if own_only:
            # Their positives count only on the questions they asked, as everything else they see.
            pos = {lin: [qid for qid in ids if qid in qrows] for lin, ids in pos.items()}
        # Each question's current expected answer, so the Loop page can open it for editing (10 Nov 2026: once saved
        # it could only be read from the question page, as raw JSON). A consultant's: their own or the agent's draft.
        current = {r["question_id"]: dict(r) for r in (await conn.execute(text(
            "SELECT DISTINCT ON (e.question_id) e.question_id::text AS question_id, e.expected, e.evidence "
            f"FROM tracelab.lab_expected_answers e WHERE e.question_id = ANY(CAST(:ids AS uuid[])) AND {CURRENT_EXPECTED_WHERE}"
            f"{runs.mine_expected_sql(m)} ORDER BY e.question_id, e.created_at DESC, e.id DESC"),
            {**runs.mine_params(m), "ids": list(qrows)})).mappings().all()}
        corr = (await conn.execute(text(
            "SELECT mode_lineage_id::text AS mode, spec_rule, count(*) AS n, max(created_at) AS last "
            "FROM tracelab.lab_corrections GROUP BY 1, 2"))).mappings().all()
        # A regression run has been asked again when one of its questions holds more than the answer it was made from.
        regs = (await conn.execute(text(
            f"SELECT g.mode_lineage_id::text AS mode, r.run_no, g.spec_rule, g.space, g.created_at, "
            "EXISTS (SELECT 1 FROM tracelab.lab_questions q JOIN tracelab.lab_question_traces t ON t.question_id = q.id "
            "WHERE q.run_id = r.id GROUP BY q.id HAVING count(*) > 1) AS rerun FROM "
            f"tracelab.lab_regression_runs g JOIN tracelab.lab_runs r ON r.id = g.run_id WHERE {where} "
            "ORDER BY g.created_at DESC"), p)).mappings().all()
    rules = {r.get("mode_lineage_id"): r for r in (spec or {}).get("rules") or []}
    out = []
    for md in live:
        lin = md["lineage_id"]
        rule = rules.get(lin)
        n_corr = sum(int(c["n"]) for c in corr if c["mode"] == lin or (rule and c["spec_rule"] == rule["code"]))
        mine = [{"run": runs.run_code(g["run_no"]), "spec_rule": g["spec_rule"], "space": g["space"],
                 "at": _iso(g["created_at"]), "rerun": bool(g["rerun"])} for g in regs if g["mode"] == lin]
        steps = {"annotated": bool(pos.get(lin)), "taxonomy": True, "spec": rule is not None,
                 "correction": n_corr > 0, "regression": bool(mine), "rerun": any(g["rerun"] for g in mine)}
        nxt = next((k for k in ("annotated", "spec", "correction", "regression", "rerun") if not steps[k]), None)
        mine_q = sorted((qrows[qid] for qid in pos.get(lin, []) if qid in qrows),
                        key=lambda r: (-r["run_no"], -r["seq_no"]))[:QUESTIONS_SHOWN]
        questions = [{"code": runs.question_code(r["run_no"], r["seq_no"]), "text": r["question"],
                      "has_expected": bool(r["has_expected"]), "company": r["company"],
                      "expected": _expected_out(current.get(r["id"]))} for r in mine_q]
        out.append({**md, "positives": len(pos.get(lin, [])), "rule": rule, "corrections": n_corr,
                    "regression_runs": mine, "steps": steps, "next": nxt, "questions": questions,
                    "companies": sorted({q["company"] for q in questions if q["company"]})})
    return {"spec": {"version": spec["version"], "at": spec["at"]} if spec else None, "modes": out,
            "waiting": {"modes": len(proposed)}}


# ── what the browser saw ────────────────────────────────────────────────────────────────────────

async def record_frontend_event(principal: Any, body: dict[str, Any]) -> dict[str, Any]:
    """One event from the Hoistra app in a person's browser. The company and person are the signed-in caller's, never
    the body's. Over EVENTS_PER_MINUTE a minute, events are dropped: the browser never waits on this or sees an error."""
    kind = str(body.get("kind") or "")
    if kind not in EVENT_KINDS:
        raise Invalid("bad_kind", "Unknown event.")
    uid = str(principal.user_id)
    org = str(principal.organization_id) if getattr(principal, "organization_id", None) else None

    def s(key: str, most: int) -> str | None:
        v = body.get(key)
        v = str(v).strip() if v is not None else ""
        return v[:most] or None

    def n(key: str) -> int | None:
        try:
            v = int(body.get(key))
        except (TypeError, ValueError):
            return None
        return v if 0 <= v <= 86_400_000 else None

    client_at = None
    try:
        client_at = datetime.fromisoformat(str(body.get("client_at")).replace("Z", "+00:00")) if body.get("client_at") else None
    except ValueError:
        client_at = None
    now = datetime.now(timezone.utc)
    if client_at is not None and (client_at.tzinfo is None or abs(client_at - now) > timedelta(days=2)):
        client_at = None
    async with db.lab_engine().begin() as conn:
        await _limits(conn)
        recent = (await conn.execute(text(
            "SELECT count(*) FROM tracelab.lab_frontend_events WHERE user_id = CAST(:u AS uuid) "
            "AND created_at > now() - interval '1 minute'"), {"u": uid})).scalar_one()
        if int(recent) >= EVENTS_PER_MINUTE:
            return {"kept": False}
        row = (await conn.execute(text(
            "INSERT INTO tracelab.lab_frontend_events (organization_id, user_id, email, kind, turn_id, session_id, question, "
            "view, instance, ms_first_text, ms_total, error, client_at) VALUES (CAST(:org AS uuid), CAST(:u AS uuid), "
            ":email, :kind, :turn, :session, :q, :view, :inst, :first, :total, :err, :at) RETURNING id::text"),
            {"org": org, "u": uid, "email": getattr(principal, "email", None), "kind": kind, "turn": s("turn_id", 200),
             "session": s("session_id", 200), "q": s("question", 4000), "view": s("view", 60),
             "inst": s("instance", 40), "first": n("ms_first_text"), "total": n("ms_total"), "err": s("error", 500),
             "at": client_at})).scalar_one()
    return {"kept": True, "id": row}


async def browser_events(conn: Any, turn_ids: list[str]) -> list[dict[str, Any]]:
    ids = [t for t in turn_ids if t and not t.startswith("browser:")]
    own = [t.split(":", 1)[1] for t in turn_ids if t and t.startswith("browser:")]
    own = [x for x in (_uuid(o) for o in own) if x]
    if not ids and not own:
        return []
    rows = (await conn.execute(text(
        "SELECT id::text AS id, kind, turn_id, view, instance, ms_first_text, ms_total, error, client_at, created_at "
        "FROM tracelab.lab_frontend_events WHERE turn_id = ANY(:ids) OR id = ANY(CAST(:own AS uuid[])) "
        "ORDER BY created_at DESC LIMIT 50"), {"ids": ids, "own": own})).mappings().all()
    return [{"id": r["id"], "kind": r["kind"], "turn_id": r.get("turn_id"), "view": r.get("view"),
             "instance": r.get("instance"), "ms_first_text": r.get("ms_first_text"), "ms_total": r.get("ms_total"),
             "error": r.get("error"), "at": _iso(r.get("client_at") or r["created_at"])} for r in rows]


def require_wide(m: labelling.Member) -> None:
    if not (m.active and m.all_companies):
        raise Forbidden("platform_only", "Only the platform team and the consultant can do this.")
