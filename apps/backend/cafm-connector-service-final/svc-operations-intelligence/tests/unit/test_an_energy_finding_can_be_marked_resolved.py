"""An energy finding can be marked resolved (21 Dec 2026).

The Value Ledger staged an anomaly as Realised when its status was ``resolved`` or ``closed``,
and nothing in the platform ever wrote either: the three actions stopped at acknowledged,
monitoring and expected, so on a ledger that was 99% energy the Realised card read nought
whatever had been fixed. A reader with no writer.

Resolved is a person's claim that the money or the risk is gone, with nothing able to check it
yet. So it needs a note of what was done, it is kept with who said so, a finding already
settled takes no further decision, and the next morning's scan - whose window still holds the
readings from before the fix - does not raise the same fault again.
"""
from __future__ import annotations

import asyncio
import inspect
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest

from src.engines.energy import anomalies as anom
from src.engines.value_lines import shape_lines
from src.models.energy import EnergyAnomaly


class _Session:
    def __init__(self, row):
        self.row, self.committed = row, 0

    async def get(self, _model, _id):
        return self.row

    async def commit(self):
        self.committed += 1


def _finding(status="acknowledged"):
    return SimpleNamespace(id=uuid4(), organization_id=uuid4(), status=status, pm_action=None,
                           pm_reason=None, acted_at=None, updated_at=None, acted_by=None)


@pytest.fixture()
def audit(monkeypatch):
    wrote = []

    async def fake(_session, **kw):
        wrote.append(kw)
    monkeypatch.setattr(anom, "write_audit", fake)
    return wrote


def _act(row, **kw):
    session = _Session(row)
    return asyncio.run(anom.act_on_anomaly(session, row.id if row else uuid4(), **kw)), session


def test_resolving_records_what_was_done_who_said_so_and_when(audit):
    row = _finding("acknowledged")
    before = datetime.now(timezone.utc)
    out, session = _act(row, action="resolve", reason="Boiler schedule corrected, WO-1042 closed",
                        actor="Asha Rao")
    assert out["ok"] is True and out["status"] == "resolved" and out["acted_by"] == "Asha Rao"
    assert (row.status, row.pm_action) == ("resolved", "resolve")
    assert row.pm_reason == "Boiler schedule corrected, WO-1042 closed"
    assert row.acted_by == "Asha Rao"
    assert row.acted_at >= before and session.committed == 1
    assert audit[0]["actor"] == "Asha Rao"
    assert audit[0]["action_type"] == "energy.anomaly.resolve"
    assert audit[0]["input_payload"]["from_status"] == "acknowledged"


@pytest.mark.parametrize("note", [None, "", "   "])
def test_a_resolution_with_no_note_is_refused_before_anything_is_read(audit, note):
    row = _finding("acknowledged")
    out, session = _act(row, action="resolve", reason=note, actor="Asha Rao")
    assert out == {"ok": False, "error": "note_required_for_resolve"}
    assert row.status == "acknowledged" and session.committed == 0 and audit == []


@pytest.mark.parametrize("status", ["open", "acknowledged", "monitoring", "expected"])
def test_any_live_finding_can_be_resolved(audit, status):
    row = _finding(status)
    out, _ = _act(row, action="resolve", reason="Valve replaced", actor="Asha Rao")
    assert out["ok"] is True and row.status == "resolved"


@pytest.mark.parametrize("status", ["resolved", "closed", "dismissed", "superseded"])
@pytest.mark.parametrize("action", ["acknowledge", "monitor", "resolve"])
def test_a_settled_finding_takes_no_further_decision(audit, status, action):
    """Acknowledging a resolved finding used to set it back to acknowledged: reopened, silently."""
    row = _finding(status)
    out, session = _act(row, action=action, reason="again", actor="Asha Rao")
    assert out == {"ok": False, "error": "already_settled", "status": status}
    assert row.status == status and session.committed == 0 and audit == []


def test_the_three_earlier_decisions_still_work_and_now_carry_a_name(audit):
    for action, status in (("acknowledge", "acknowledged"), ("monitor", "monitoring")):
        row = _finding("open")
        out, _ = _act(row, action=action, actor="Asha Rao")
        assert out["ok"] is True and row.status == status and row.acted_by == "Asha Rao"
    row = _finding("open")
    assert _act(row, action="mark_expected")[0] == {"ok": False, "error": "reason_required_for_mark_expected"}
    out, _ = _act(row, action="mark_expected", reason="Tenant fit-out")
    assert out["ok"] is True and row.status == "expected"
    assert row.acted_by is None, "no name is invented when the caller's could not be read"
    assert audit[-1]["actor"] == "pm"


def test_an_unknown_action_names_the_four(audit):
    out, _ = _act(_finding(), action="close")
    assert out["ok"] is False and "resolve" in out["error"]


def test_the_route_sends_the_callers_name():
    """The engine keeps whatever name it is handed; the test above cannot see whether one is."""
    from src.api.routes import energy as route
    src = inspect.getsource(route.act_anomaly)
    assert "actor=await _person_name(session, s.user_id)" in src

    class _S:
        def __init__(self, row):
            self.row = row

        async def execute(self, _q, params):
            assert params == {"id": str(UID)}
            return SimpleNamespace(first=lambda: self.row)

    UID = uuid4()
    name = lambda row: asyncio.run(route._person_name(_S(row), UID))  # noqa: E731
    assert name(("Asha Rao", "asha@example.com")) == "Asha Rao"
    assert name(("  ", "asha@example.com")) == "asha@example.com"
    assert name((None, None)) is None and name(None) is None, "a uuid is never a name"


def test_who_decided_is_a_column_no_read_selects():
    """Deferred, so a database the migration has not reached still lists its anomalies."""
    col = EnergyAnomaly.__mapper__.attrs["acted_by"]
    assert col.deferred is True
    from pathlib import Path
    sql = (Path(__file__).resolve().parents[2] / "migrations" / "energy_anomaly_acted_by.sql").read_text("utf-8")
    assert "ADD COLUMN IF NOT EXISTS acted_by text" in sql


# ── the next scan ──────────────────────────────────────────────────────────────────────────

NOW = datetime(2026, 12, 21, 9, 0, tzinfo=timezone.utc)


def test_a_window_that_reaches_back_before_the_fix_is_the_same_fault():
    assert anom._window_reaches_before(NOW - timedelta(days=34), NOW) is True
    assert anom._window_reaches_before(NOW - timedelta(seconds=1), NOW) is True


def test_a_window_that_begins_after_the_fix_is_a_new_event():
    assert anom._window_reaches_before(NOW, NOW) is False
    assert anom._window_reaches_before(NOW + timedelta(days=1), NOW) is False


def test_a_meter_nobody_resolved_anything_on_is_scanned_as_before():
    assert anom._window_reaches_before(NOW - timedelta(days=35), None) is False


def test_a_naive_timestamp_is_read_as_utc_not_refused():
    assert anom._window_reaches_before(datetime(2026, 12, 1), NOW) is True


def test_the_scan_asks_before_it_raises_and_only_about_resolved_findings():
    src = inspect.getsource(anom.scan_meter_anomalies)
    guard = src.index("_window_reaches_before(_new_window_start, resolved_at)")
    assert src.index("if overlapping:") < guard < src.index("row = EnergyAnomaly("), \
        "a live finding is folded first; the guard only stands before a NEW row"
    asked = src[src.index("resolved_at = ("):guard]
    assert 'EnergyAnomaly.status == "resolved"' in asked
    assert "EnergyAnomaly.meter_id == meter.id" in asked
    assert 'EnergyAnomaly.anomaly_type == hit["anomaly_type"]' in asked


# ── the ledger line ────────────────────────────────────────────────────────────────────────

def test_a_resolved_line_is_realised_and_says_what_was_done_and_by_whom():
    out = shape_lines({"energy": [
        {"id": "a1", "what": "baseline_drift", "meter_ref": "G1", "building": "One", "amount": 900,
         "status": "resolved", "owner": "Asha Rao", "note": "Boiler schedule corrected"},
        {"id": "a2", "what": "baseline_drift", "building": "Two", "amount": 500,
         "status": "acknowledged", "owner": "Asha Rao", "note": "looking into it"},
        {"id": "a3", "what": "asset_spike", "building": "Two", "amount": 100, "status": "resolved"},
    ]})
    got = {x["id"]: x for x in out["lines"]}
    assert got["EN-a1"]["stage"] == "realised" and got["EN-a1"]["owner"] == "Asha Rao"
    assert got["EN-a1"]["basis"] == "resolved · Boiler schedule corrected"
    assert got["EN-a2"]["stage"] == "actioned"
    assert got["EN-a2"]["basis"] == "measured excess, a year at the meter's tariff", \
        "a note on a line still in hand is not a resolution"
    assert got["EN-a3"]["basis"] == "measured excess, a year at the meter's tariff"


def test_the_ledger_reads_the_note_it_shows():
    from src.engines import value_lines
    src = inspect.getsource(value_lines.read_value_lines)
    assert "a.pm_reason AS note" in src and "p.owner, p.note" in src
