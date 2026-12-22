"""A risk a person records is a Value Ledger line (21 Dec 2026).

"LOLER lapse avoided, £85k" could not be shown: the ledger's Penalties · insurance category
had one source, the LL97 penalty a rating computes, and nothing computes a penalty that was
avoided. No pack holds a penalty figure, so the platform must not derive one. A person records
the risk with where the figure comes from; the ledger reads it at its own status.
"""
from __future__ import annotations

import asyncio
import inspect
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest

from src.engines import value_risk as risk
from src.engines.value_lines import shape_lines

ORG, BLD = uuid4(), uuid4()


class _Session:
    """Answers the one read each write makes, and keeps what was written."""

    def __init__(self, read=("row",)):
        self.read, self.wrote, self.committed = read, [], 0

    async def execute(self, sql, params=None):
        q = " ".join(str(sql).split())
        if q.startswith("SELECT"):
            self.asked = (q, params)
            return SimpleNamespace(first=lambda: self.read)
        self.wrote.append((q, params))
        return SimpleNamespace(first=lambda: None)

    async def commit(self):
        self.committed += 1


@pytest.fixture()
def audit(monkeypatch):
    wrote = []

    async def fake(_session, **kw):
        wrote.append(kw)
    monkeypatch.setattr(risk, "write_audit", fake)
    return wrote


GOOD = dict(organization_id=ORG, building_id=BLD, title="LOLER lapse avoided on Lift Asset-4471",
            amount_gbp="85,000", basis="Insurer's stated exposure", evidence_ref="LOLER-4471-26",
            actor="Asha Rao")


def _record(session=None, **over):
    session = session or _Session()
    return asyncio.run(risk.record_risk_line(session, **{**GOOD, **over})), session


def test_a_risk_is_recorded_with_its_figure_its_basis_and_who_said_so(audit):
    out, session = _record()
    assert out["ok"] is True and out["status"] == "detected" and out["line_id"].startswith("RSK-")
    sql, p = session.wrote[0]
    assert sql.startswith("INSERT INTO plenum_cafm.value_risk_lines")
    assert (p["org"], p["bld"]) == (ORG, BLD)
    assert str(p["amount"]) == "85000.00" and p["basis"] == "Insurer's stated exposure"
    assert p["ref"] == "LOLER-4471-26" and p["actor"] == "Asha Rao" and p["status"] == "detected"
    assert p["decided_by"] is None and p["note"] is None
    assert session.committed == 1
    assert audit[0]["action_type"] == "value.risk.record" and audit[0]["actor"] == "Asha Rao"
    assert audit[0]["organization_id"] == ORG


@pytest.mark.parametrize("over,error", [
    ({"title": "  "}, "title_required"),
    ({"amount_gbp": None}, "amount_required"),
    ({"amount_gbp": "lots"}, "amount_required"),
    ({"amount_gbp": 0}, "amount_required"),
    ({"amount_gbp": -5}, "amount_required"),
    ({"amount_gbp": "nan"}, "amount_required"),
    ({"amount_gbp": 250_000_000}, "amount_too_large"),
    ({"basis": ""}, "basis_required"),
    ({"basis": None}, "basis_required"),
    ({"removed": True}, "note_required"),
    ({"removed": True, "outcome_note": "  "}, "note_required"),
])
def test_what_is_missing_is_refused_before_anything_is_read_or_written(audit, over, error):
    out, session = _record(**over)
    assert out["ok"] is False and out["error"] == error and out["message"]
    assert session.wrote == [] and session.committed == 0 and audit == []
    assert not hasattr(session, "asked")


def test_a_building_of_another_company_is_refused(audit):
    out, session = _record(_Session(read=None))
    assert out["error"] == "building_not_found"
    assert session.asked[1] == {"b": str(BLD), "o": str(ORG)}, "the building is asked for in the caller's company"
    assert session.wrote == [] and audit == []


def test_a_risk_already_removed_is_recorded_as_realised_with_what_removed_it(audit):
    out, session = _record(removed=True, outcome_note="Certificate renewed on 3 December")
    p = session.wrote[0][1]
    assert out["status"] == "realised" and p["status"] == "realised"
    assert p["note"] == "Certificate renewed on 3 December"
    assert p["decided_by"] == "Asha Rao" and p["decided_at"] is not None


def _decide(was, **kw):
    session = _Session(read=(was,) if was else None)
    line = uuid4()
    out = asyncio.run(risk.decide_risk_line(session, organization_id=ORG, line_id=line, actor="Asha Rao", **kw))
    return out, session, line


def test_removing_a_risk_needs_what_removed_it(audit):
    out, session, _ = _decide("detected", to="realised")
    assert out["error"] == "note_required" and session.wrote == [] and not hasattr(session, "asked")


@pytest.mark.parametrize("was", ["detected", "actioned"])
def test_a_standing_risk_is_removed_in_its_own_company(audit, was):
    out, session, line = _decide(was, to="realised", note="Certificate renewed")
    assert out["ok"] is True and out["status"] == "realised" and out["decided_by"] == "Asha Rao"
    sql, p = session.wrote[0]
    assert sql.startswith("UPDATE plenum_cafm.value_risk_lines") and "AND organization_id = :org" in sql
    assert (p["id"], p["org"], p["status"], p["note"]) == (line, ORG, "realised", "Certificate renewed")
    assert session.asked[1] == {"id": line, "org": ORG}
    assert audit[0]["action_type"] == "value.risk.realised"
    assert audit[0]["input_payload"]["from_status"] == was


def test_a_risk_can_be_taken_in_hand_first(audit):
    out, _, _ = _decide("detected", to="actioned")
    assert out["ok"] is True and out["status"] == "actioned"


@pytest.mark.parametrize("was,to,error", [
    ("realised", "realised", "already_settled"),
    ("realised", "actioned", "already_settled"),
    ("actioned", "actioned", "already_there"),
    ("detected", "detected", "stage_invalid"),
    ("detected", "verified", "stage_invalid"),
    (None, "realised", "not_found"),
])
def test_a_risk_only_moves_forward_and_a_removed_one_is_final(audit, was, to, error):
    out, session, _ = _decide(was, to=to, note="x")
    assert out["ok"] is False and out["error"] == error
    assert session.wrote == [] and session.committed == 0 and audit == []


# ── the routes ─────────────────────────────────────────────────────────────────────────────

def test_both_routes_ask_for_the_page_the_company_and_the_record():
    from src.api.routes import value as route
    for fn, own in ((route.record_risk_line, "access.assert_building(s, body.building_id"),
                    (route.decide_risk_line, 'access.assert_owned(session, s, "value_risk_lines", line_id')):
        src = inspect.getsource(fn)
        order = [src.index('access.assert_pages_all(s, "compliance")'), src.index("_risk_company(s, body.organization_id)"),
                 src.index(own), src.index("risk_svc.")]
        assert order == sorted(order), "the page, the company and the record are checked before anything is written"
        assert "actor=await _person_name(session, s.user_id)" in src


def test_a_superadmin_viewing_no_company_is_asked_to_choose_one(monkeypatch):
    from fastapi import HTTPException

    from src.api.routes import value as route
    monkeypatch.setattr(route.access, "organization_for", lambda s, requested: None)
    with pytest.raises(HTTPException) as exc:
        route._risk_company(SimpleNamespace(), None)
    assert exc.value.status_code == 400 and exc.value.detail["reason"] == "no_company"


def test_a_refusal_keeps_its_sentence_and_a_missing_record_is_not_found():
    from fastapi import HTTPException

    from src.api.routes import value as route
    assert route._risk_answer({"ok": True, "id": "x"}) == {"ok": True, "id": "x"}
    for error, code in (("basis_required", 400), ("not_found", 404), ("building_not_found", 404)):
        with pytest.raises(HTTPException) as exc:
            route._risk_answer({"ok": False, "error": error, "message": "Say so."})
        assert exc.value.status_code == code
        assert exc.value.detail == {"ok": False, "error": "Say so.", "reason": error}


def test_a_caller_without_the_compliance_page_does_not_see_risk_lines():
    from src.api.routes import value as route
    assert '"risk": "compliance"' in inspect.getsource(route.value_ledger_lines)


# ── the ledger line ────────────────────────────────────────────────────────────────────────

def test_a_risk_is_a_line_of_its_own_category_at_its_own_status():
    out = shape_lines({"risk": [
        {"id": "r1", "what": "LOLER lapse avoided on Lift Asset-4471", "status": "realised", "amount": 85000,
         "basis": "Insurer's stated exposure", "ref": "LOLER-4471-26", "note": "certificate renewed",
         "owner": "Asha Rao", "building": "Bishopsgate Tower", "building_id": "b1"},
        {"id": "r2", "what": "Fire door survey overdue", "status": "detected", "amount": 4000,
         "basis": "Quoted fine", "note": "ignored while it stands", "building": None},
        {"id": "r3", "what": "Odd status", "status": "verified", "amount": 10, "basis": ""},
        {"id": "r4", "what": "No money", "status": "detected", "amount": 0, "basis": "x"},
    ]})
    got = {x["id"]: x for x in out["lines"]}
    a = got["RSK-r1"]
    assert (a["cat"], a["stage"], a["amount"], a["owner"]) == ("risk", "realised", 85000.0, "Asha Rao")
    assert a["where"] == "Bishopsgate Tower"
    assert a["evidence"] == {"type": "certificate", "ref": "LOLER-4471-26"}
    assert a["basis"] == "Insurer's stated exposure · removed: certificate renewed"
    assert a["confidence"] == 2, "a stated figure is never High"
    b = got["RSK-r2"]
    assert b["stage"] == "detected" and b["basis"] == "Quoted fine" and b["where"] == "Building not recorded"
    assert b["evidence"]["ref"] == "Risk record"
    assert got["RSK-r3"]["stage"] == "detected", "nothing here is verified, whatever the row says"
    assert got["RSK-r3"]["basis"] == "stated figure"
    assert "RSK-r4" not in got


def test_a_database_without_the_table_still_answers_and_names_what_it_could_not_read():
    out = shape_lines({"risk": {"error": "relation does not exist"},
                       "energy": [{"id": "a1", "what": "x", "amount": 5, "status": "open"}]})
    assert out["unread"] == ["risk"] and [x["id"] for x in out["lines"]] == ["EN-a1"]


def test_the_ledger_reads_risk_lines_inside_the_company_and_the_buildings_in_view():
    from src.engines import value_lines
    src = inspect.getsource(value_lines.read_value_lines)
    read = src[src.index('raw["risk"]'):src.index("# Actual spend by building")]
    assert "FROM plenum_cafm.value_risk_lines k" in read
    assert 'org.replace("organization_id", "k.organization_id")' in read and "{bpred_k}" in read
    assert 'access.building_predicate(building_ids, "k.building_id"' in src


def test_the_table_is_bounded_to_a_company_and_a_building_and_needs_a_basis():
    sql = (Path(__file__).resolve().parents[2] / "migrations" / "value_risk_lines.sql").read_text("utf-8")
    assert "CREATE TABLE IF NOT EXISTS plenum_cafm.value_risk_lines" in sql
    for need in ("id              uuid PRIMARY KEY", "organization_id uuid NOT NULL", "building_id     uuid NOT NULL",
                 "basis           text NOT NULL", "CHECK (amount_gbp > 0)",
                 "CHECK (status IN ('detected', 'actioned', 'realised'))"):
        assert need in sql, need
