"""GET /api/public-records/buildings/{building_id} reaches the register read (15 Dec 2026).

The handler's query parameter ``records`` (a bool) had the same name as the service module the
file imported as ``records``, so ``records.read(...)`` was called on True and every call
answered 500: "'bool' object has no attribute 'read'". The chat tool building_public_records
calls this route, so the question failed for every building.

No real database: get_session and current_principal are overridden, the ownership check and
the service's read are replaced, so what is pinned is the route's own work — that it calls the
read at all, and hands it ``include_records`` as a bool under the public name ``records``.
"""
from __future__ import annotations

from datetime import datetime, timezone
from unittest.mock import AsyncMock
from uuid import UUID

import pytest
from fastapi.testclient import TestClient

from src.api.routes import auth as auth_routes
from src.app import app
from src.db import get_session
from src.engines.auth import access
from src.engines.auth.tokens import Principal
from src.engines.public_records import service

ORG = UUID("11111111-1111-1111-1111-111111111111")
B1 = UUID("22222222-2222-2222-2222-222222222222")
ANSWER = {"ok": True, "identified": True, "building_id": str(B1), "registers": []}


@pytest.fixture
def client(monkeypatch):
    async def _session():
        yield AsyncMock()

    async def _principal():
        return Principal(user_id=UUID(int=2), email="a@example.com", organization_id=ORG,
                         session_id=None, issued_at=datetime.now(timezone.utc),
                         password_changed_at=0, role="admin", can_ingest=True, building_ids=None)

    calls: list[dict] = []

    async def _owned(session, s, table, row_id, **kw):
        return None

    async def _read(session, **kw):
        calls.append(kw)
        return ANSWER

    monkeypatch.setattr(access, "assert_owned", _owned)
    monkeypatch.setattr(service, "read", _read)
    app.dependency_overrides[get_session] = _session
    app.dependency_overrides[auth_routes.current_principal] = _principal
    try:
        yield TestClient(app), calls
    finally:
        app.dependency_overrides.clear()


def test_the_read_is_reached_and_records_are_included_by_default(client):
    c, calls = client
    r = c.get(f"/api/public-records/buildings/{B1}")
    assert r.status_code == 200, r.text
    assert r.json() == ANSWER
    assert len(calls) == 1
    assert calls[0]["include_records"] is True
    assert calls[0]["building_id"] == B1
    assert calls[0]["organization_id"] == ORG
    assert calls[0]["refresh_if_older_hours"] == 24


@pytest.mark.parametrize("sent,expected", [("false", False), ("true", True), ("0", False), ("1", True)])
def test_the_public_name_records_still_decides_what_is_included(client, sent, expected):
    c, calls = client
    r = c.get(f"/api/public-records/buildings/{B1}", params={"records": sent, "refresh_if_older_hours": 0})
    assert r.status_code == 200, r.text
    assert len(calls) == 1
    assert isinstance(calls[0]["include_records"], bool)
    assert calls[0]["include_records"] is expected
    assert calls[0]["refresh_if_older_hours"] == 0


def test_no_handler_parameter_hides_a_name_the_module_uses():
    """The fault's shape, for all three handlers: a parameter named like a module-level import."""
    import inspect

    from src.api.routes import public_records as route

    for name in ("building_public_records", "identify_building", "refresh_building"):
        handler = getattr(route, name)
        hidden = [p for p in inspect.signature(handler).parameters
                  if inspect.ismodule(getattr(route, p, None))]
        assert hidden == [], f"{name}: parameter(s) {hidden} hide a module imported by the route file"
