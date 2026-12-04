"""Super Admin › Scheduled cards (1 Dec 2026).

A card set to refresh every hour re-asked one question 21 times in a day - each a paid model
run, each a new row on Sessions - and only its owner could stop it. These pin that the
platform operator, and only the operator, can list every company's cards with their cost and
pause, resume or remove any one of them; that each action is audited; and that the cadence
maths behind "runs a day" and the projected cost is right.
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from src.api.routes import auth as auth_routes
from src.app import app
from src.db import get_session
from src.engines.auth.tokens import Principal
from src.engines.reports import admin_cards as A
from src.models.reports import ReportCard
from test_c_report_cards import ORG, Recording


def principal(role):
    return Principal(user_id=uuid4(), email="op@example.com", organization_id=ORG, session_id=None,
                     issued_at=datetime.now(timezone.utc), password_changed_at=0, role=role,
                     can_ingest=False, building_ids=None)


@pytest.fixture
def client():
    yield TestClient(app)
    app.dependency_overrides.clear()


def wire(p, session):
    async def _s():
        yield session

    async def _p():
        return p
    app.dependency_overrides[get_session] = _s
    app.dependency_overrides[auth_routes.current_principal] = _p


def a_card(**kw):
    base = dict(id=uuid4(), report_id=uuid4(), owner_user_id=uuid4(), organization_id=ORG,
                name="Contract expiry by quarter", prompt="q", refresh={"every_minutes": 60},
                timezone="Asia/Dubai", position=0, enabled=True, status="ready")
    base.update(kw)
    return ReportCard(**base)


def audits(session):
    return [o for o in session.added if type(o).__name__ == "OpsAuditLog"]


# ── cadence maths ────────────────────────────────────────────────────────────

@pytest.mark.parametrize("refresh,per_day,label", [
    ({"every_minutes": 60}, 24.0, "Every 1 hr"),
    ({"every_minutes": 30}, 48.0, "Every 30 min"),
    ({"every_minutes": 1440}, 1.0, "Every day"),
    ({"every_minutes": 2880}, 0.5, "Every 2 days"),
    ({"daily_at": "02:00"}, 1.0, "Daily at 02:00"),
    ({"days": [4, 1], "time": "14:00"}, 2 / 7, "Mon, Thu at 14:00"),
    ({"monthly_day": 3, "time": "06:00"}, 1 / 30, "Monthly on day 3 at 06:00"),
    ({}, 0.0, "Not set"),
    (None, 0.0, "Not set"),
])
def test_runs_a_day_and_the_label_follow_the_cadence(refresh, per_day, label):
    assert A.runs_per_day(refresh) == pytest.approx(per_day)
    assert A.refresh_label(refresh) == label


# ── who may call ─────────────────────────────────────────────────────────────

@pytest.mark.parametrize("role", ["user", "admin"])
@pytest.mark.parametrize("method,path,body", [
    ("GET", "/api/superadmin/report-cards", None),
    ("PATCH", f"/api/superadmin/report-cards/{uuid4()}", {"enabled": False}),
    ("DELETE", f"/api/superadmin/report-cards/{uuid4()}", None),
])
def test_only_the_platform_operator_reaches_the_cards(client, role, method, path, body):
    s = Recording()
    wire(principal(role), s)
    r = client.request(method, path, json=body)
    assert r.status_code == 403, (role, method, r.status_code)
    assert s.statements == [], "refused before any read"


def test_an_unknown_or_removed_card_is_not_found(client):
    removed = a_card(removed_at=datetime.now(timezone.utc), enabled=False)
    for rows in ([], [removed]):
        wire(principal("superadmin"), Recording(rows))
        for method, body in (("PATCH", {"enabled": False}), ("DELETE", None)):
            r = client.request(method, f"/api/superadmin/report-cards/{uuid4()}", json=body)
            assert r.status_code == 404 and r.json()["detail"]["reason"] == "card_not_found"


# ── pause, resume, remove ────────────────────────────────────────────────────

def test_the_operator_pauses_a_card_someone_else_owns_and_it_is_audited(client):
    card = a_card()
    s = Recording([card])
    wire(principal("superadmin"), s)
    r = client.patch(f"/api/superadmin/report-cards/{card.id}", json={"enabled": False})
    assert r.status_code == 200 and r.json()["card"]["enabled"] is False
    assert card.enabled is False and card.status == "paused" and card.removed_at is None
    [log] = audits(s)
    assert log.action_type == "superadmin.report_card.paused" and log.actor == "op@example.com"
    assert log.organization_id == ORG and log.detail["was_enabled"] is True
    # The lookup is by id alone - no owner filter - and it never deletes anything.
    sql = " ".join(str(st) for st, _ in s.statements)
    assert "owner_user_id =" not in sql and "DELETE" not in sql


def test_resuming_schedules_the_next_refresh_from_now(client):
    card = a_card(enabled=False, status="paused", next_run_at=None)
    s = Recording([card])
    wire(principal("superadmin"), s)
    before = datetime.now(timezone.utc)
    r = client.patch(f"/api/superadmin/report-cards/{card.id}", json={"enabled": True})
    assert r.status_code == 200
    assert card.enabled is True and card.status == "pending" and card.next_run_at > before
    assert audits(s)[0].action_type == "superadmin.report_card.resumed"


def test_removing_is_soft_and_audited(client):
    card = a_card()
    s = Recording([card])
    wire(principal("superadmin"), s)
    r = client.delete(f"/api/superadmin/report-cards/{card.id}")
    assert r.status_code == 200 and r.json()["removed"] is True
    assert card.removed_at is not None and card.enabled is False
    assert audits(s)[0].action_type == "superadmin.report_card.removed"


# ── the list ─────────────────────────────────────────────────────────────────

class ListSession:
    """Answers the trace-table probe, the card rows and the cost rows."""
    def __init__(self, cards, costs, traces=True):
        self.cards, self.costs, self.traces, self.sql = cards, costs, traces, []

    class _R:
        def __init__(self, rows=None, scalar=None): self._rows, self._scalar = rows or [], scalar
        def mappings(self): return self
        def all(self): return self._rows
        def scalar(self): return self._scalar

    async def execute(self, stmt, params=None):
        q = str(stmt)
        self.sql.append((q, params))
        if "to_regclass" in q:
            return self._R(scalar=self.traces)
        if "FROM plenum_cafm.report_cards" in q:
            return self._R(self.cards)
        return self._R(self.costs)


def row(cid, **kw):
    base = dict(id=cid, name="n", prompt="q", organization_id=ORG, organization_name="Plenum Technologies",
                owner_user_id=uuid4(), owner_email="owner@example.com", report_name="My report",
                refresh={"every_minutes": 60}, timezone="UTC", enabled=True, status="ready",
                source_page="Home", last_run_at=None, next_run_at=None, last_error=None,
                created_at=datetime(2026, 11, 30, tzinfo=timezone.utc), removed_at=None)
    base.update(kw)
    return base


def test_the_list_carries_cost_and_projects_only_what_is_still_running():
    hourly, paused, fresh = uuid4(), uuid4(), uuid4()
    s = ListSession(
        cards=[row(hourly), row(paused, enabled=False, refresh={"daily_at": "02:00"}), row(fresh)],
        costs=[{"k": str(hourly)[:8], "runs": 20, "cost": 2.0, "costed": 20, "last_at": None},
               {"k": str(paused)[:8], "runs": 4, "cost": 0.4, "costed": 4, "last_at": None}])
    out = asyncio.run(A.list_all_cards(s))
    by = {c["id"]: c for c in out["cards"]}
    assert by[str(hourly)]["runs_30d"] == 20 and by[str(hourly)]["avg_cost_per_run_usd"] == 0.1
    assert by[str(hourly)]["projected_30d_usd"] == 72.0, "24 runs a day x $0.10 x 30 days"
    assert by[str(paused)]["projected_30d_usd"] == 0.0 and by[str(paused)]["next_run_at"] is None
    assert by[str(fresh)]["runs_30d"] == 0 and by[str(fresh)]["projected_30d_usd"] is None, "no costed run yet: unknown, not $0"
    t = out["totals"]
    assert (t["cards"], t["active"], t["paused"]) == (3, 2, 1)
    assert t["runs_per_day"] == 48.0 and t["cost_30d_usd"] == 2.4 and t["projected_30d_usd"] == 72.0
    # Removed cards are left out unless asked for; cost is read for the report- sessions only.
    assert "removed_at IS NULL" in s.sql[0][0]
    assert any(p and p.get("prefix") == "report-%" for _, p in s.sql)


def test_without_the_trace_table_cost_reads_as_unknown_not_zero():
    s = ListSession(cards=[row(uuid4())], costs=[], traces=False)
    out = asyncio.run(A.list_all_cards(s))
    c = out["cards"][0]
    assert out["costs_read"] is False and c["cost_30d_usd"] is None and c["runs_30d"] is None
    assert out["totals"]["cost_30d_usd"] is None
