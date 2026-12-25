"""The whole decision queue can be read, and one person can put an item away for good (25 Dec 2026).

Bala and Aasim, 24 Dec 2026: the action sheet shows everything owed, twenty at a time, and an item
nobody is going to act on can be archived. Two things stood in the way on this side:

* the approvals and anomaly reads stopped at the newest 500, so the oldest items - the ones the
  queue ranks first - were the ones left out;
* a snooze lives in one browser for a day. An archive is the person's own, on every device, until
  they bring the item back. It never changes the item: that stays pending for everyone else.
"""
from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.dialects import postgresql

from src.db import get_session
from src.engines.auth import access
from src.shared import approvals, queue_archive as arch

ORG, ME = uuid4(), uuid4()
KEY = "approval|A|alert|compliance_certificate|c1|cert:c1"


# ── reading past the first page ──────────────────────────────────────────────

class _Reads:
    """Keeps the statement and answers it with ``rows``, honouring nothing: what the SQL asks
    for is read off the statement."""

    def __init__(self, rows=()):
        self.rows, self.statements = list(rows), []

    async def execute(self, stmt, *a, **k):
        self.statements.append(stmt)
        return SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: self.rows))


def _compiled(session):
    c = session.statements[0].compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": False})
    return " ".join(str(c).split()), c.params


def _limit_offset(session):
    stmt = session.statements[0]
    off = stmt._offset_clause
    return stmt._limit_clause.value, (off.value if off is not None else 0)


def test_the_second_page_of_the_queue_starts_where_the_first_ended():
    s = _Reads()
    asyncio.run(approvals.list_queue(s, organization_id=ORG, limit=500, offset=500))
    assert _limit_offset(s) == (500, 500)


def test_pages_cannot_overlap_items_raised_in_the_same_instant():
    s = _Reads()
    asyncio.run(approvals.list_queue(s, organization_id=ORG, limit=500, offset=500))
    sql, _ = _compiled(s)
    order = sql.split("ORDER BY", 1)[1]
    assert "created_at DESC" in order and ".id DESC" in order


def test_a_caller_held_to_some_pages_gets_the_page_of_what_they_may_see(monkeypatch):
    # Narrowed after the read, so the page is cut after the narrowing, never before it.
    rows = [SimpleNamespace(n=i, mine=i % 2 == 0) for i in range(10)]
    monkeypatch.setattr(approvals.page_filter, "approvals", lambda items, pages: [i for i in items if i.mine])
    s = _Reads(rows)
    scope = SimpleNamespace(pages=frozenset({"energy"}), restricted=False)
    out = asyncio.run(approvals.list_queue(s, organization_id=ORG, limit=2, offset=2, scope=scope))
    assert [i.n for i in out] == [4, 6]
    limit, offset = _limit_offset(s)
    assert offset == 0 and limit >= 3000


# ── the archive ──────────────────────────────────────────────────────────────

class _Archive:
    """One person's archive rows, as the three statements see them."""

    def __init__(self, exists=True, rows=()):
        self.exists, self.rows, self.wrote, self.committed = exists, list(rows), [], 0

    async def execute(self, sql, params=None):
        q = " ".join(str(sql).split())
        if "to_regclass" in q:
            return SimpleNamespace(scalar=lambda: "t" if self.exists else None)
        if q.startswith("SELECT"):
            self.asked = (q, params)
            return SimpleNamespace(mappings=lambda: SimpleNamespace(all=lambda: self.rows))
        self.wrote.append((q, params))
        return SimpleNamespace(rowcount=1)

    async def commit(self):
        self.committed += 1

    async def rollback(self):
        pass


@pytest.fixture()
def audit(monkeypatch):
    wrote = []

    async def fake(_session, **kw):
        wrote.append(kw)
    monkeypatch.setattr(arch, "write_audit", fake)
    return wrote


def _put(session, **over):
    kw = dict(organization_id=ORG, user_id=ME, key=KEY, priority="P2", actor="Asha Rao")
    return asyncio.run(arch.archive_item(session, **{**kw, **over}))


def test_an_item_is_archived_for_one_person_in_one_company(audit):
    s = _Archive()
    assert _put(s) == {"ok": True, "key": KEY, "priority": "P2"}
    sql, p = s.wrote[0]
    assert sql.startswith("INSERT INTO plenum_cafm.queue_archives")
    assert "ON CONFLICT (organization_id, user_id, item_key) DO UPDATE" in sql
    assert (p["org"], p["user"], p["key"], p["priority"]) == (str(ORG), str(ME), KEY, "P2")
    assert s.committed == 1


def test_who_put_it_away_and_at_what_priority_is_on_the_audit_log(audit):
    _put(_Archive())
    assert audit[0]["action_type"] == "approvals_queue.archive"
    assert audit[0]["actor"] == "Asha Rao" and audit[0]["organization_id"] == ORG
    assert audit[0]["detail"] == {"key": KEY, "priority": "P2"}


@pytest.mark.parametrize("over,error", [
    ({"key": "  "}, "key_required"),
    ({"key": "x" * 401}, "key_too_long"),
    ({"priority": "urgent"}, "priority_invalid"),
    ({"priority": None}, "priority_invalid"),
    ({"organization_id": None}, "no_company"),
])
def test_what_cannot_be_archived_writes_nothing(audit, over, error):
    s = _Archive()
    out = _put(s, **over)
    assert out["ok"] is False and out["error"] == error and out["message"]
    assert s.wrote == [] and audit == [] and s.committed == 0


def test_bringing_an_item_back_removes_only_the_persons_own_row(audit):
    s = _Archive()
    out = asyncio.run(arch.restore_item(s, organization_id=ORG, user_id=ME, key=KEY, actor="Asha Rao"))
    assert out == {"ok": True, "key": KEY}
    sql, p = s.wrote[0]
    assert sql.startswith("DELETE FROM plenum_cafm.queue_archives WHERE")
    for held in ("organization_id", "user_id", "item_key"):
        assert held in sql
    assert (p["org"], p["user"], p["key"]) == (str(ORG), str(ME), KEY)
    assert audit[0]["action_type"] == "approvals_queue.restore" and s.committed == 1


def test_the_list_is_the_callers_own():
    s = _Archive(rows=[{"key": KEY, "priority": "P2", "at": None}])
    out = asyncio.run(arch.list_archived(s, organization_id=ORG, user_id=ME))
    assert out == {"ok": True, "available": True, "items": [{"key": KEY, "priority": "P2", "archived_at": None}]}
    sql, p = s.asked
    assert "organization_id = CAST(:org AS uuid)" in sql and "user_id = CAST(:user AS uuid)" in sql
    assert (p["org"], p["user"]) == (str(ORG), str(ME))


def test_before_the_table_exists_it_says_so_and_writes_nothing(audit):
    # The migration runs at start-up; a service on an older database must not 500 the queue.
    s = _Archive(exists=False)
    assert asyncio.run(arch.list_archived(s, organization_id=ORG, user_id=ME)) == {
        "ok": True, "available": False, "items": []}
    out = _put(s)
    assert out["ok"] is False and out["error"] == "not_available"
    assert s.wrote == [] and audit == []


def test_the_migration_only_adds():
    sql = (Path(__file__).parents[2] / "migrations" / "queue_archives.sql").read_text()
    body = "\n".join(line for line in sql.splitlines() if not line.strip().startswith("--")).upper()
    assert "CREATE TABLE IF NOT EXISTS PLENUM_CAFM.QUEUE_ARCHIVES" in body
    for word in ("DROP ", "DELETE ", "UPDATE ", "ALTER ", "TRUNCATE "):
        assert word not in body, word


# ── over HTTP ────────────────────────────────────────────────────────────────

@pytest.fixture()
def client(monkeypatch):
    from src.api.routes import approvals as routes
    calls = []

    async def _no_name(_session, _user):
        return "Asha Rao"

    async def fake_list(_s, **kw):
        calls.append(("list", kw))
        return {"ok": True, "available": True, "items": []}

    async def fake_put(_s, **kw):
        calls.append(("put", kw))
        return ({"ok": True, "key": kw["key"], "priority": kw["priority"]} if kw["key"] != "gone"
                else {"ok": False, "error": "not_available", "message": "Not yet."})

    async def fake_back(_s, **kw):
        calls.append(("back", kw))
        return {"ok": True, "key": kw["key"]}

    async def fake_queue(_s, **kw):
        calls.append(("queue", kw))
        return []

    monkeypatch.setattr(routes, "person_name", _no_name)
    monkeypatch.setattr(routes.archive_svc, "list_archived", fake_list)
    monkeypatch.setattr(routes.archive_svc, "archive_item", fake_put)
    monkeypatch.setattr(routes.archive_svc, "restore_item", fake_back)
    monkeypatch.setattr(routes.approvals_svc, "list_queue", fake_queue)

    app = FastAPI()
    app.include_router(routes.router)
    app.dependency_overrides[routes.scope] = lambda: access.Scope(
        user_id=ME, role="user", organization_id=ORG, building_ids=None, can_ingest=False)

    async def _session():
        yield object()
    app.dependency_overrides[get_session] = _session
    with TestClient(app) as c:
        yield SimpleNamespace(http=c, calls=calls)


def test_the_routes_act_for_the_signed_in_person_only(client):
    assert client.http.get("/api/approvals/archive").json()["available"] is True
    assert client.http.post("/api/approvals/archive", json={"key": KEY, "priority": "P2"}).status_code == 200
    assert client.http.post("/api/approvals/archive/restore", json={"key": KEY}).status_code == 200
    for _name, kw in client.calls:
        assert (kw["organization_id"], kw["user_id"]) == (ORG, ME)
    # A user id in the body is not one the route reads.
    client.http.post("/api/approvals/archive", json={"key": KEY, "priority": "P2", "user_id": str(uuid4())})
    assert client.calls[-1][1]["user_id"] == ME


def test_another_companys_archive_is_refused(client):
    r = client.http.get(f"/api/approvals/archive?organization_id={uuid4()}")
    assert r.status_code == 403 and client.calls == []


def test_a_refusal_keeps_its_sentence(client):
    r = client.http.post("/api/approvals/archive", json={"key": "gone", "priority": "P2"})
    assert r.status_code == 503 and r.json()["detail"]["error"] == "Not yet."


def test_the_queue_route_takes_an_offset(client):
    assert client.http.get("/api/approvals?limit=500&offset=1000").status_code == 200
    assert client.calls[-1][1]["offset"] == 1000
    assert client.http.get("/api/approvals?offset=-1").status_code == 422


# ── energy anomalies page the same way ───────────────────────────────────────

def test_the_second_page_of_anomalies_starts_where_the_first_ended():
    from src.engines.energy import anomalies as anom
    s = _Reads()
    asyncio.run(anom.list_anomalies(s, organization_id=ORG, limit=500, offset=500))
    assert _limit_offset(s) == (500, 500)
    order = _compiled(s)[0].split("ORDER BY", 1)[1]
    assert "detected_at DESC" in order and ".id DESC" in order


def _anomaly_page(monkeypatch, *, restricted, query):
    from src.api.routes import energy as routes
    asked = []

    async def fake_list(_s, **kw):
        asked.append(kw)
        return [{"id": n, "building_id": "mine" if n % 2 == 0 else "other"} for n in range(10)]

    async def fake_narrow(_s, rows, _scope):
        return [r for r in rows if r["building_id"] == "mine"]

    monkeypatch.setattr(routes.anom_svc, "list_anomalies", fake_list)
    monkeypatch.setattr(routes.bld_svc, "restrict_by_site", fake_narrow)
    app = FastAPI()
    app.include_router(routes.router)
    app.dependency_overrides[routes.scope] = lambda: access.Scope(
        user_id=ME, role="user", organization_id=ORG, can_ingest=False,
        building_ids=(uuid4(),) if restricted else None)

    async def _session():
        yield object()
    app.dependency_overrides[get_session] = _session
    with TestClient(app) as c:
        return c.get("/api/energy/anomalies" + query).json(), asked[0]


def test_an_unrestricted_caller_reads_the_page_asked_for(monkeypatch):
    out, asked = _anomaly_page(monkeypatch, restricted=False, query="?limit=500&offset=500")
    assert (asked["limit"], asked["offset"]) == (500, 500) and out["count"] == 10


def test_a_caller_held_to_some_buildings_gets_a_page_of_their_own(monkeypatch):
    # Narrowing the newest 500 of the company left the older faults on their buildings out.
    out, asked = _anomaly_page(monkeypatch, restricted=True, query="?limit=2&offset=2")
    assert asked["offset"] == 0 and asked["limit"] >= 3000
    assert [a["id"] for a in out["anomalies"]] == [4, 6] and out["count"] == 2
