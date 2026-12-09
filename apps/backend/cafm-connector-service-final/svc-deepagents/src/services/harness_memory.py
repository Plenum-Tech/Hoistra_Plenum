"""The improvement memory: what each instruction change was for, what it was expected to fix, and what happened.

Hoistra's harness is the set of instruction documents its agents read (services/skill_overlays.py holds the text
that is live or under test). Two labs change it: the Skill lab (agents/skill_lab.py) and Trace Lab's correction loop
(svc-trace-lab, agent.draft_fix). Until 9 Dec 2026 each change kept its text and one line of "why", and nothing else:
the next draft for the same failure saw only the newest test, a change made under one chat model said nothing once the
model was replaced (gpt-5.6-terra to gpt-6.1-terra on 23 Nov 2026), and the person approving saw a diff with no record
of what had been tried before.

This is the record that was missing, after "Self-Improvement Memory" (Yu et al., arXiv 2611.18856): a memory for
whoever changes the harness, not for the agents that answer. Hoistra's own build of the idea; no code is taken from it.

    problem   - one recurring fault in the harness, named by its cause ("the writer drops a list the document caps").
                Changes are grouped under the problem they address. Trace Lab's failure mode and SPEC rule are kept
                beside it when the change came from that loop.
    attempt   - one change made for a problem: the document, what changed, why, and the questions it was EXPECTED to
                fix, written before any test.
    observation - one test of an attempt: each question's verdict (fixed, passing, still failing, regressed), where a
                value was lost, and the SETTING it was measured in (chat model, writer model, instance, run). An
                attempt can be observed many times; the same change tested again after a model change is a new
                observation, never an overwrite.

The proposer reads all of it before drafting, and the person deciding reads the same record. A change that failed or
regressed stays in the record: that is the part the next draft most needs.

No company data is kept here. Questions are named by their Trace Lab code (R41-5), never their text, and a lost value
is kept as the stage it was lost at, never the value.
"""
from __future__ import annotations

import json
import re
import uuid
from datetime import datetime
from typing import Any

import structlog
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from .. import database
from ..config import settings

log = structlog.get_logger(__name__)

PROBLEMS = "plenum_cafm.harness_problems"
ATTEMPTS = "plenum_cafm.harness_attempts"
OBSERVATIONS = "plenum_cafm.harness_observations"

_DDL = [
    f"""
    CREATE TABLE IF NOT EXISTS {PROBLEMS} (
        id               UUID PRIMARY KEY,
        seq              INTEGER NOT NULL UNIQUE,
        name             TEXT NOT NULL,
        name_key         TEXT NOT NULL,
        mode_lineage_id  TEXT,
        mode_name        TEXT,
        spec_rule        TEXT,
        merged_into      UUID,
        opened_by        TEXT,
        opened_at        TIMESTAMPTZ NOT NULL DEFAULT now()
    )""",
    f"CREATE UNIQUE INDEX IF NOT EXISTS ux_harness_problems_name ON {PROBLEMS} (name_key) WHERE merged_into IS NULL",
    f"""
    CREATE TABLE IF NOT EXISTS {ATTEMPTS} (
        id           UUID PRIMARY KEY,
        problem_id   UUID NOT NULL,
        overlay_id   UUID,
        source       TEXT NOT NULL,
        skill        TEXT,
        doc          TEXT,
        what         TEXT,
        rationale    TEXT,
        predicted    JSONB NOT NULL DEFAULT '[]'::jsonb,
        expects      TEXT,
        setting      JSONB,
        accepted     BOOLEAN,
        decided_by   TEXT,
        decided_at   TIMESTAMPTZ,
        created_by   TEXT,
        created_at   TIMESTAMPTZ NOT NULL DEFAULT now()
    )""",
    f"CREATE UNIQUE INDEX IF NOT EXISTS ux_harness_attempts_overlay ON {ATTEMPTS} (overlay_id) "
    "WHERE overlay_id IS NOT NULL",
    f"CREATE INDEX IF NOT EXISTS ix_harness_attempts_problem ON {ATTEMPTS} (problem_id, created_at)",
    f"""
    CREATE TABLE IF NOT EXISTS {OBSERVATIONS} (
        id           UUID PRIMARY KEY,
        attempt_id   UUID NOT NULL,
        run          TEXT,
        results      JSONB NOT NULL DEFAULT '{{}}'::jsonb,
        lost         JSONB,
        passed       INTEGER,
        total        INTEGER,
        metrics      JSONB,
        setting      JSONB,
        recorded_by  TEXT,
        recorded_at  TIMESTAMPTZ NOT NULL DEFAULT now()
    )""",
    f"CREATE INDEX IF NOT EXISTS ix_harness_observations_attempt ON {OBSERVATIONS} (attempt_id, recorded_at)",
]

SOURCES = ("trace_lab", "skill_lab", "manual")
#: What one question did in a test. `fixed` and `passing` pass; `still_failing` and `regressed` fail; `no_answer` says
#: nothing about the change (the rerun saved no answer) and is kept so it is not read as a failure.
VERDICTS = ("fixed", "passing", "still_failing", "regressed", "no_answer")
_PASS, _FAIL = ("fixed", "passing"), ("still_failing", "regressed")
#: Where an expected value went missing (svc-trace-lab loop.LOST_STAGES). Only the stage is kept, never the value.
STAGES = ("not_in_data", "not_stated", "dropped_by_writer", "removed_in_review", "lost_at_the_end", "said_anyway")

NAME_MAX, WHAT_MAX, WHY_MAX, CODES_MAX = 240, 1200, 1200, 60
#: The most memory text put in front of a proposer. The paper gives the proposer the whole record; so does this, until
#: the record is larger than a prompt should carry, and then the oldest attempts are named but not spelled out.
RENDER_MAX = 30000
_CODE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,39}$")
_UUID = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")

#: How a proposer, and the person deciding, should read the record. Eight points, in Hoistra's words.
GUIDANCE = (
    "HOW TO USE THE IMPROVEMENT MEMORY\n"
    "1. It is earlier experience, not an order: you may choose a different change.\n"
    "2. Read the setting of every test: the skill, the run, and the chat and writer models it was measured with.\n"
    "3. Start from a problem already listed when it explains the failure in front of you, and cite its code (P3).\n"
    "4. Reuse the reasoning; reassess the change itself when the model or the questions have changed since its test.\n"
    "5. Revise, replace or override an earlier change when the evidence warrants it, and say which one and why.\n"
    "6. Do not draft again a direction that was tested and still failed unless something new justifies it; say what.\n"
    "7. Name a new problem only when none listed explains the failure: one sentence naming the CAUSE in the "
    "instructions or the lookup (what the agent was told, or not told), never the symptom in the answer.\n"
    "8. Weigh a test in the same skill and under the same models most; weigh it least when both differ."
)

_ready = False


def current_setting() -> dict[str, Any]:
    """The models an answer is produced with right now: what a test made now is a test OF."""
    return {"chat_model": (getattr(settings, "openai_model", "") or "").strip() or None,
            "writer_model": (getattr(settings, "compliance_summary_model", "") or "").strip() or None}


async def ensure_tables() -> bool:
    """Create the three tables once. A process that may not run DDL (Trace Lab reads this database read-only) still
    reads them when they exist. DDL is skipped altogether when all three are there: a restart takes no lock."""
    global _ready
    if _ready:
        return True
    try:
        async with database.AsyncSessionLocal() as s:
            have = (await s.execute(text(
                "SELECT to_regclass(:a) IS NOT NULL AND to_regclass(:b) IS NOT NULL AND to_regclass(:c) IS NOT NULL"),
                {"a": PROBLEMS, "b": ATTEMPTS, "c": OBSERVATIONS})).scalar() is True
            if not have:
                for ddl in _DDL:
                    await s.execute(text(ddl))
                await s.commit()
        _ready = True
    except Exception as exc:  # noqa: BLE001 - no memory is never a failed draft or a failed decision
        log.warning("harness_memory.ddl_failed", error=str(exc)[:200])
    return _ready


# ── pure helpers ──────────────────────────────────────────────────────────────────────────────────

def name_key(name: str) -> str:
    """Two problems are the same entry when their names read the same: case, spacing and end punctuation aside."""
    return re.sub(r"[\s.;:!]+$", "", " ".join(str(name or "").lower().split()))


def problem_code(seq: int) -> str:
    return f"P{int(seq)}"


def seq_of(code: str | None) -> int | None:
    m = re.fullmatch(r"\s*[Pp](\d{1,6})\s*", str(code or ""))
    return int(m.group(1)) if m else None


def clean_codes(codes: Any, *, allowed: set[str] | None = None) -> list[str]:
    """Question codes as given, in order, once each; anything that is not a code (a sentence, a value) is dropped,
    and so is a code outside `allowed` when that is given - a prediction can only name a question that was shown."""
    out: list[str] = []
    for c in codes if isinstance(codes, (list, tuple)) else []:
        c = str(c or "").strip()
        if _CODE.match(c) and c not in out and (allowed is None or c in allowed):
            out.append(c)
    return out[:CODES_MAX]


def clean_results(results: Any) -> dict[str, str]:
    """{question code: verdict}, with only the verdicts this record knows."""
    out: dict[str, str] = {}
    for k, v in (results or {}).items() if isinstance(results, dict) else []:
        k, v = str(k or "").strip(), str(v or "").strip()
        if _CODE.match(k) and v in VERDICTS:
            out[k] = v
    return dict(list(out.items())[:CODES_MAX * 2])


def clean_lost(lost: Any) -> dict[str, list[str]]:
    """{question code: [stage, ...]} - the stage a value was lost at, never the value itself."""
    out: dict[str, list[str]] = {}
    for k, v in (lost or {}).items() if isinstance(lost, dict) else []:
        stages = sorted({str(s) for s in (v if isinstance(v, (list, tuple)) else [v]) if str(s) in STAGES})
        if _CODE.match(str(k or "").strip()) and stages:
            out[str(k).strip()] = stages
    return out


def tally(results: dict[str, str]) -> tuple[int, int]:
    """(passed, total) over the questions that were answered."""
    passed = sum(1 for v in results.values() if v in _PASS)
    return passed, passed + sum(1 for v in results.values() if v in _FAIL)


def outcome(predicted: list[str], results: dict[str, str]) -> dict[str, list[str]]:
    """One test read against what was predicted, before the test, to be fixed.

    hit        predicted and fixed
    missed     predicted and still failing (or regressed)
    untested   predicted and not in this test, or no answer came back
    also_fixed fixed without having been predicted
    regressed  passed before the change and fails with it - the cost of the change
    """
    pred = list(predicted or [])
    return {
        "hit": [c for c in pred if results.get(c) == "fixed"],
        "missed": [c for c in pred if results.get(c) in _FAIL],
        "untested": [c for c in pred if results.get(c) in (None, "no_answer", "passing")],
        "also_fixed": [c for c, v in results.items() if v == "fixed" and c not in pred],
        "regressed": [c for c, v in results.items() if v == "regressed"],
    }


def same_setting(a: dict[str, Any] | None, b: dict[str, Any] | None) -> bool:
    """Whether two tests were made with the same models. A model not recorded on either side is not a difference."""
    a, b = a or {}, b or {}
    return all(not a.get(k) or not b.get(k) or a.get(k) == b.get(k) for k in ("chat_model", "writer_model"))


def _json(v: Any) -> Any:
    if isinstance(v, str):
        try:
            return json.loads(v)
        except ValueError:
            return None
    return v


def _day(v: Any) -> str:
    if isinstance(v, datetime):
        return f"{v.day} {v.strftime('%b %Y')}"
    return str(v or "")[:10]


def _setting_text(s: dict[str, Any] | None) -> str:
    s = s or {}
    bits = [f"chat model {s['chat_model']}" if s.get("chat_model") else "",
            f"writer model {s['writer_model']}" if s.get("writer_model") else "",
            f"instance {s['space']}" if s.get("space") else ""]
    return ", ".join(b for b in bits if b) or "setting not recorded"


def _status(a: dict[str, Any]) -> str:
    if a.get("accepted") is True:
        return "made live by a person"
    if a.get("accepted") is False:
        return "not accepted"
    return "waiting for a decision"


def render_observation(a: dict[str, Any], o: dict[str, Any], now: dict[str, Any] | None) -> str:
    results = o.get("results") or {}
    lost = o.get("lost") or {}
    head = f"    Test {o.get('run') or ''} on {_day(o.get('recorded_at'))} ({_setting_text(o.get('setting'))}): "
    if results:
        r = outcome(a.get("predicted") or [], results)
        bits = [f"{o.get('passed')} of {o.get('total')} pass"]

        def named(label: str, codes: list[str]) -> None:
            if codes:
                bits.append(label + " " + ", ".join(
                    c + (f" ({', '.join(lost[c])})" if lost.get(c) else "") for c in codes))
        named("fixed as expected:", r["hit"])
        named("expected and STILL FAILING:", r["missed"])
        named("fixed without being expected:", r["also_fixed"])
        named("REGRESSED:", r["regressed"])
        if r["untested"]:
            bits.append("expected but not shown by this test: " + ", ".join(r["untested"]))
        line = head + "; ".join(bits) + "."
    else:
        m = o.get("metrics") or {}
        line = head + (str(m.get("verdict") or "") or json.dumps(m, default=str)[:300]) + "."
    if now and not same_setting(o.get("setting"), now):
        line += " Measured with different models from today's: reassess before relying on it."
    return line


def render(memory: dict[str, Any], *, now: dict[str, Any] | None = None, limit: int = RENDER_MAX) -> str:
    """The whole record as a proposer reads it, newest problem first. Empty when nothing has been recorded."""
    problems = memory.get("problems") or []
    if not problems:
        return ""
    now = now if now is not None else current_setting()
    out = ["IMPROVEMENT MEMORY - earlier changes to the agents' instructions, grouped by the problem each was for: "
           "what was changed and why, what it was expected to fix, and what its tests showed.",
           f"Today's setting: {_setting_text(now)}."]
    used = sum(len(x) for x in out)
    skipped = 0
    for p in problems:
        tag = ", ".join(x for x in (f"failure mode {p['mode_name']}" if p.get("mode_name") else "",
                                    f"rule {p['spec_rule']}" if p.get("spec_rule") else "") if x)
        block = [f"\n{p['code']} · {p['name']}" + (f"  [{tag}]" if tag else "")]
        for i, a in enumerate(p.get("attempts") or [], start=1):
            lines = [f"  Attempt {i} · {_day(a.get('created_at'))} · skills/{a.get('skill')}/{a.get('doc')}.md · "
                     f"{_status(a)}",
                     f"    Changed: {a.get('what') or 'not recorded'}"]
            if a.get("rationale"):
                lines.append(f"    Why: {a['rationale']}")
            if a.get("predicted"):
                lines.append("    Expected to fix: " + ", ".join(a["predicted"]))
            elif a.get("expects"):
                lines.append(f"    Expected: {a['expects']}")
            obs = a.get("observations") or []
            lines += [render_observation(a, o, now) for o in obs] or ["    Never tested."]
            block += lines
        text_ = "\n".join(block)
        if skipped or used + len(text_) > limit:
            # Newest first, and once one does not fit every older one is left out too: a record with a hole in the
            # middle would read as if nothing had been tried there.
            skipped += 1
            continue
        out.append(text_)
        used += len(text_)
    if skipped:
        out.append(f"\n{skipped} older problem(s) are on record and not shown here for length.")
    return "\n".join(out)


# ── reading ───────────────────────────────────────────────────────────────────────────────────────

async def load() -> dict[str, Any]:
    """Every problem with its attempts and their tests. A problem merged into another is shown under that one and
    named in `aliases` ({"P6": "P5"}); nothing of it is dropped."""
    if not await ensure_tables():
        return {"problems": [], "aliases": {}}
    async with database.AsyncSessionLocal() as s:
        probs = [dict(r) for r in (await s.execute(text(
            f"SELECT id::text AS id, seq, name, mode_lineage_id, mode_name, spec_rule, merged_into::text AS merged_into, "
            f"opened_by, opened_at FROM {PROBLEMS} ORDER BY seq"))).mappings().all()]
        atts = [dict(r) for r in (await s.execute(text(
            f"SELECT id::text AS id, problem_id::text AS problem_id, overlay_id::text AS overlay_id, source, skill, doc, "
            f"what, rationale, predicted, expects, setting, accepted, decided_by, decided_at, created_by, created_at "
            f"FROM {ATTEMPTS} ORDER BY created_at, id"))).mappings().all()]
        obs = [dict(r) for r in (await s.execute(text(
            f"SELECT id::text AS id, attempt_id::text AS attempt_id, run, results, lost, passed, total, metrics, setting, "
            f"recorded_by, recorded_at FROM {OBSERVATIONS} ORDER BY recorded_at, id"))).mappings().all()]
    return assemble(probs, atts, obs)


def assemble(probs: list[dict[str, Any]], atts: list[dict[str, Any]], obs: list[dict[str, Any]]) -> dict[str, Any]:
    """Rows into the record. Pure, so the shape is tested without a database."""
    by_id = {p["id"]: p for p in probs}

    def root(pid: str) -> str:
        seen: set[str] = set()
        while by_id.get(pid, {}).get("merged_into") and pid not in seen:
            seen.add(pid)
            pid = by_id[pid]["merged_into"]
        return pid

    by_attempt: dict[str, list[dict[str, Any]]] = {}
    for o in obs:
        for k in ("results", "lost", "metrics", "setting"):
            o[k] = _json(o.get(k))
        by_attempt.setdefault(o["attempt_id"], []).append(o)
    grouped: dict[str, list[dict[str, Any]]] = {}
    for a in atts:
        a["predicted"] = _json(a.get("predicted")) or []
        a["setting"] = _json(a.get("setting"))
        a["observations"] = by_attempt.get(a["id"], [])
        grouped.setdefault(root(a["problem_id"]), []).append(a)
    aliases = {problem_code(p["seq"]): problem_code(by_id[root(p["id"])]["seq"])
               for p in probs if p.get("merged_into") and root(p["id"]) in by_id}
    out = []
    for p in probs:
        if p.get("merged_into"):
            continue
        out.append({**p, "code": problem_code(p["seq"]), "attempts": grouped.get(p["id"], [])})
    # Newest work first: the problem most recently attempted leads.
    out.sort(key=lambda p: max([str(a.get("created_at") or "") for a in p["attempts"]] + [str(p.get("opened_at") or "")]),
             reverse=True)
    return {"problems": out, "aliases": aliases}


def for_overlay(memory: dict[str, Any], overlay_id: str) -> dict[str, Any] | None:
    """The problem a change belongs to, with that change marked: what the person deciding on it is shown."""
    for p in memory.get("problems") or []:
        for a in p.get("attempts") or []:
            if a.get("overlay_id") == overlay_id:
                return {"problem": p["code"], "name": p["name"], "attempt": a,
                        "earlier": [x for x in p["attempts"] if x["id"] != a["id"]]}
    return None


# ── writing ───────────────────────────────────────────────────────────────────────────────────────

async def _problem_id(s: Any, *, code: str | None, name: str | None, mode: str | None, mode_name: str | None,
                      spec_rule: str | None, by: str | None) -> tuple[str, int] | None:
    """The entry a change is filed under: the one cited by code, else the one whose name reads the same, else a new
    one. The proposer decides whether its diagnosis matches a listed problem (by citing its code); identical names
    always land in one entry."""
    seq = seq_of(code)
    if seq is not None:
        row = (await s.execute(text(
            f"SELECT id::text, seq, merged_into::text FROM {PROBLEMS} WHERE seq = :q"), {"q": seq})).first()
        hops = 0
        while row is not None and row[2] and hops < 10:
            row = (await s.execute(text(
                f"SELECT id::text, seq, merged_into::text FROM {PROBLEMS} WHERE id = CAST(:i AS uuid)"),
                {"i": row[2]})).first()
            hops += 1
        if row is not None:
            return row[0], int(row[1])
    name = " ".join(str(name or "").split())[:NAME_MAX]
    key = name_key(name)
    if not key or seq_of(name) is not None:      # a bare code is a citation, never a problem's name
        return None
    row = (await s.execute(text(
        f"SELECT id::text, seq FROM {PROBLEMS} WHERE name_key = :k AND merged_into IS NULL"), {"k": key})).first()
    if row is not None:
        return row[0], int(row[1])
    pid = str(uuid.uuid4())
    row = (await s.execute(text(
        f"INSERT INTO {PROBLEMS} (id, seq, name, name_key, mode_lineage_id, mode_name, spec_rule, opened_by) "
        f"SELECT CAST(:id AS uuid), coalesce(max(seq), 0) + 1, :name, :key, :mode, :mode_name, :rule, :by FROM {PROBLEMS} "
        "RETURNING seq"),
        {"id": pid, "name": name, "key": key, "mode": mode, "mode_name": (mode_name or None), "rule": spec_rule,
         "by": by})).first()
    return pid, int(row[0])


async def record_attempt(*, problem: str | None = None, problem_name: str | None = None, mode: str | None = None,
                         mode_name: str | None = None, spec_rule: str | None = None, overlay_id: str | None = None,
                         source: str = "manual", skill: str | None = None, doc: str | None = None,
                         what: str | None = None, rationale: str | None = None, predicted: Any = None,
                         expects: str | None = None, setting: dict[str, Any] | None = None,
                         by: str | None = None) -> dict[str, Any] | None:
    """Write down a change BEFORE it is tested: the problem it is for, what it changes, why, and which questions it is
    expected to fix. Returns {problem, attempt_id}, or None when the memory is unavailable or nothing names the
    problem. One attempt per instruction change: recording the same change again returns the first record."""
    if source not in SOURCES or not await ensure_tables():
        return None
    oid = overlay_id if overlay_id and _UUID.match(str(overlay_id)) else None
    for _try in range(3):
        try:
            async with database.AsyncSessionLocal() as s:
                if oid:
                    seen = (await s.execute(text(
                        f"SELECT a.id::text, p.seq FROM {ATTEMPTS} a JOIN {PROBLEMS} p ON p.id = a.problem_id "
                        "WHERE a.overlay_id = CAST(:o AS uuid)"), {"o": oid})).first()
                    if seen is not None:
                        return {"problem": problem_code(seen[1]), "attempt_id": seen[0], "existing": True}
                found = await _problem_id(s, code=problem, name=problem_name, mode=mode, mode_name=mode_name,
                                          spec_rule=spec_rule, by=by)
                if found is None:
                    return None
                aid = str(uuid.uuid4())
                await s.execute(text(
                    f"INSERT INTO {ATTEMPTS} (id, problem_id, overlay_id, source, skill, doc, what, rationale, predicted, "
                    "expects, setting, created_by) VALUES (CAST(:id AS uuid), CAST(:p AS uuid), CAST(:o AS uuid), :src, "
                    ":skill, :doc, :what, :why, CAST(:pred AS jsonb), :expects, CAST(:setting AS jsonb), :by)"),
                    {"id": aid, "p": found[0], "o": oid, "src": source, "skill": skill, "doc": doc,
                     "what": (str(what or "").strip()[:WHAT_MAX] or None),
                     "why": (str(rationale or "").strip()[:WHY_MAX] or None),
                     "pred": json.dumps(clean_codes(predicted)), "expects": (str(expects or "").strip()[:WHY_MAX] or None),
                     "setting": json.dumps(setting or current_setting(), default=str), "by": by})
                await s.commit()
            return {"problem": problem_code(found[1]), "attempt_id": aid, "existing": False}
        except IntegrityError:
            continue        # two changes opened a problem at once: the second finds the first's entry
        except Exception as exc:  # noqa: BLE001
            log.warning("harness_memory.attempt_failed", error=str(exc)[:200])
            return None
    return None


async def record_observation(*, overlay_id: str | None = None, attempt_id: str | None = None, run: str | None = None,
                             results: Any = None, lost: Any = None, metrics: dict[str, Any] | None = None,
                             setting: dict[str, Any] | None = None, by: str | None = None) -> dict[str, Any] | None:
    """Write down one test of a change. The same run read twice with nothing changed is one observation."""
    if not await ensure_tables():
        return None
    res, where = clean_results(results), clean_lost(lost)
    if not res and not metrics:
        return None
    passed, total = tally(res)
    try:
        async with database.AsyncSessionLocal() as s:
            if attempt_id and _UUID.match(str(attempt_id)):
                aid = (await s.execute(text(f"SELECT id::text FROM {ATTEMPTS} WHERE id = CAST(:a AS uuid)"),
                                       {"a": attempt_id})).scalar()
            elif overlay_id and _UUID.match(str(overlay_id)):
                aid = (await s.execute(text(f"SELECT id::text FROM {ATTEMPTS} WHERE overlay_id = CAST(:o AS uuid)"),
                                       {"o": overlay_id})).scalar()
            else:
                aid = None
            if not aid:
                return None
            last = (await s.execute(text(
                f"SELECT run, results, setting FROM {OBSERVATIONS} WHERE attempt_id = CAST(:a AS uuid) "
                "ORDER BY recorded_at DESC, id DESC LIMIT 1"), {"a": aid})).first()
            use = setting or current_setting()
            if last is not None and res and last[0] == run and (_json(last[1]) or {}) == res \
                    and same_setting(_json(last[2]), use):
                return {"attempt_id": aid, "recorded": False}
            await s.execute(text(
                f"INSERT INTO {OBSERVATIONS} (id, attempt_id, run, results, lost, passed, total, metrics, setting, "
                "recorded_by) VALUES (CAST(:id AS uuid), CAST(:a AS uuid), :run, CAST(:res AS jsonb), CAST(:lost AS jsonb), "
                ":passed, :total, CAST(:metrics AS jsonb), CAST(:setting AS jsonb), :by)"),
                {"id": str(uuid.uuid4()), "a": aid, "run": (str(run)[:60] if run else None), "res": json.dumps(res),
                 "lost": json.dumps(where), "passed": passed if res else None, "total": total if res else None,
                 "metrics": json.dumps(metrics, default=str) if metrics else None,
                 "setting": json.dumps(use, default=str), "by": by})
            await s.commit()
        return {"attempt_id": aid, "recorded": True, "passed": passed, "total": total}
    except Exception as exc:  # noqa: BLE001
        log.warning("harness_memory.observation_failed", error=str(exc)[:200])
        return None


async def record_decision(overlay_id: str, *, accepted: bool, by: str | None) -> bool:
    """A person made the change live, or turned it down. Never raises: the decision itself has already been taken."""
    if not overlay_id or not _UUID.match(str(overlay_id)) or not await ensure_tables():
        return False
    try:
        async with database.AsyncSessionLocal() as s:
            res = await s.execute(text(
                f"UPDATE {ATTEMPTS} SET accepted = :acc, decided_by = :by, decided_at = now() "
                "WHERE overlay_id = CAST(:o AS uuid)"), {"acc": bool(accepted), "by": by, "o": overlay_id})
            await s.commit()
        return bool(getattr(res, "rowcount", 0))
    except Exception as exc:  # noqa: BLE001
        log.warning("harness_memory.decision_failed", error=str(exc)[:200])
        return False


async def merge(code: str, into: str) -> dict[str, Any] | None:
    """Two entries turned out to be one problem: `code` is filed under `into`. Its attempts and tests are kept and its
    code stays as an alias."""
    a, b = seq_of(code), seq_of(into)
    if a is None or b is None or a == b or not await ensure_tables():
        return None
    async with database.AsyncSessionLocal() as s:
        rows = {int(r[1]): r for r in (await s.execute(text(
            f"SELECT id::text, seq, merged_into::text FROM {PROBLEMS} WHERE seq IN (:a, :b)"),
            {"a": a, "b": b})).all()}
        if a not in rows or b not in rows or rows[a][2] or rows[b][2]:
            return None
        await s.execute(text(f"UPDATE {PROBLEMS} SET merged_into = CAST(:t AS uuid) WHERE id = CAST(:i AS uuid)"),
                        {"t": rows[b][0], "i": rows[a][0]})
        await s.commit()
    return {"merged": problem_code(a), "into": problem_code(b)}
