"""Saving a vendor's ABN (25 Dec 2026): who may, in which company, and what is refused."""
from __future__ import annotations

from datetime import datetime, timezone
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient

from src.api.routes import auth as auth_routes
from src.api.routes import compliance as routes
from src.app import app
from src.db import get_session
from src.engines.auth.tokens import Principal
from src.engines.compliance import vendor_abn as va

ORG = UUID("11111111-1111-5111-8111-111111111111")
VID = "5c1e2d3f-0000-4000-8000-00000000abcd"
ABN = "51824753556"


@pytest.fixture
def ask(monkeypatch):
    calls, answer = [], {"value": {"ok": True}}

    async def save(session, **kw):
        calls.append(kw)
        return answer["value"]

    async def _s():
        yield object()
    monkeypatch.setattr(routes.abn_svc, "save_abn", save)
    app.dependency_overrides[get_session] = _s

    def put(role, out=None):
        async def _p():
            return Principal(user_id=uuid4(), email="a@example.com", organization_id=ORG, session_id=None,
                             issued_at=datetime.now(timezone.utc), password_changed_at=0, role=role,
                             can_ingest=True, building_ids=None)
        app.dependency_overrides[auth_routes.current_principal] = _p
        answer["value"] = out or {"ok": True}
        return TestClient(app).put(f"/api/compliance/vendors/{VID}/abn", json={"abn": ABN})
    try:
        yield put, calls
    finally:
        app.dependency_overrides.clear()


def test_only_an_admin_saves_one_and_only_in_their_company(ask):
    put, calls = ask
    assert put("user").status_code == 403 and calls == []
    assert put("admin").status_code == 200
    assert calls[0]["organization_id"] == ORG and calls[0]["vendor_id"] == VID and calls[0]["abn"] == ABN


@pytest.mark.parametrize("reason,code", [("bad_abn", 400), ("vendor_not_found", 404), ("other_number", 409),
                                         ("vendor_deleted", 409), ("not_set_up", 503)])
def test_a_refusal_is_an_error_with_its_reason(ask, reason, code):
    r = ask[0]("admin", {"ok": False, "reason": reason, "error": "x"})
    assert r.status_code == code and r.json()["detail"]["reason"] == reason


class Session:
    """Answers the module's own statements; keeps what was written."""

    def __init__(self, number=None, kind="numeric"):
        self.number, self.kind, self.saved, self.committed = number, kind, [], False

    async def execute(self, stmt, params=None):
        sql, me = str(stmt), self

        class R:
            def scalar(self):
                return me.kind

            def mappings(self):
                return self

            def first(self):
                return {"id": VID, "name": "Aqua", "number": me.number}

            def all(self):
                if "register = 'abn'" in sql:      # what ABN Lookup last said: nothing yet
                    return []
                return [{"vendor_id": "a", "number": ABN}, {"vendor_id": "b", "number": "1234567"}]
        if "UPDATE" in sql:
            self.saved.append((params["number"], "AS numeric" in sql))
        return R()

    async def commit(self):
        self.committed = True


@pytest.fixture
def audit(monkeypatch):
    rows = []

    async def write(session, **kw):
        rows.append(kw["detail"])

    async def fine(*a, **k):
        return None
    monkeypatch.setattr(va, "write_audit", write)
    monkeypatch.setattr(va, "vendor_link_refusal", fine)
    return rows


async def save(s, abn):
    return await va.save_abn(s, organization_id=ORG, vendor_id=VID, abn=abn, user_id=None)


@pytest.mark.asyncio
async def test_it_is_saved_as_digits_and_recorded(audit):
    s = Session()
    out = await save(s, "51 824 753 556")
    assert out["abn"] == ABN and out["url"].endswith(ABN) and s.saved == [(ABN, True)] and s.committed
    assert audit == [{"vendor": {"id": VID, "name": "Aqua"}, "before": None, "after": ABN}]


@pytest.mark.asyncio
async def test_a_mistyped_abn_changes_nothing(audit):
    s = Session()
    assert (await save(s, "51824753557"))["reason"] == "bad_abn"
    assert s.saved == [] and audit == []


@pytest.mark.asyncio
async def test_another_countrys_company_number_is_never_wiped(audit):
    s = Session(number="1234567")
    assert (await save(s, ABN))["reason"] == "other_number"
    assert (await save(s, ""))["reason"] == "other_number" and s.saved == []


@pytest.mark.asyncio
async def test_a_database_without_the_column_says_so(audit):
    assert (await save(Session(kind=None), ABN))["reason"] == "not_set_up"
    assert (await va.list_abns(Session(kind=None), organization_id=ORG))["available"] is False


@pytest.mark.asyncio
async def test_the_list_holds_abns_only():
    out = await va.list_abns(Session(), organization_id=ORG)
    assert [v["vendor_id"] for v in out["vendors"]] == ["a"]
