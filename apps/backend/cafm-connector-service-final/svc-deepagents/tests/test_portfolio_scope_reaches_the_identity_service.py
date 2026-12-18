"""The scope bar's portfolio (15 Dec 2026) travels like the country: on the caller's reads only, to
the identity service when the caller is resolved, and as part of who is asking (the cache key)."""
import asyncio

from src import http_client
from src.services import principal as P

PID = "11111111-1111-1111-1111-111111111111"
ME = {"user": {"id": "00000000-0000-0000-0000-000000000063", "email": "a@x.y", "organization_id": "00000000-0000-0000-0000-000000000007",
               "role": "user", "building_ids": ["00000000-0000-0000-0000-000000000001"], "scope_building_ids": []}}


class _Resp:
    def json(self):
        return ME


def test_only_a_portfolio_id_is_forwarded():
    assert P.scope_portfolio(PID) == PID
    assert P.scope_portfolio("all") is None and P.scope_portfolio(None) is None


def test_the_portfolio_goes_to_the_identity_service_and_into_the_cache_key(monkeypatch):
    sent = []

    async def fake(method, base, path, **kw):
        sent.append(kw.get("headers") or {})
        return _Resp()
    monkeypatch.setattr(P, "_request", fake)
    P._cache.clear()
    tok = http_client.caller_scope_portfolio.set(PID)
    try:
        p = asyncio.run(P.resolve("Bearer abc"))
        asyncio.run(P.resolve("Bearer abc"))          # same scope: cached
    finally:
        http_client.caller_scope_portfolio.reset(tok)
    assert sent[0].get(P.SCOPE_PORTFOLIO_HEADER) == PID and len(sent) == 1
    assert p.building_ids == ()                       # the portfolio held none of their buildings
    asyncio.run(P.resolve("Bearer abc"))              # no portfolio: a different caller
    assert len(sent) == 2 and P.SCOPE_PORTFOLIO_HEADER not in sent[1]
    P._cache.clear()


def test_writes_never_carry_the_portfolio():
    assert http_client.scope_country_reads("GET", "/api/x")
    assert not http_client.scope_country_reads("POST", "/api/compliance/filings")
    tok = http_client.caller_scope_portfolio.set(PID)
    try:
        assert http_client.SCOPE_PORTFOLIO_HEADER not in http_client.caller_headers()
    finally:
        http_client.caller_scope_portfolio.reset(tok)


def test_a_superadmin_viewing_a_company_is_scoped_for_that_company(monkeypatch):
    """15 Dec 2026: viewing Plenum Technologies as a superadmin, the bar narrowed nothing - the
    caller was resolved for their own company and a superadmin's scope was dropped."""
    acting = "00000000-0000-0000-0000-0000000000aa"
    body = {"user": {**ME["user"], "role": "superadmin", "building_ids": None,
                     "scope_building_ids": ["00000000-0000-0000-0000-000000000002"], "scope_organization_id": acting}}
    assert P._from_me(body).building_ids is None, "not for the company in view: not narrowed"
    held = P._from_me(body, acting).building_ids
    assert [str(b) for b in held] == ["00000000-0000-0000-0000-000000000002"]

    sent = []

    class R:
        def json(self):
            return body

    async def fake(method, base, path, **kw):
        sent.append(kw.get("headers") or {})
        return R()
    monkeypatch.setattr(P, "_request", fake)
    P._cache.clear()
    first = P._from_me({"user": {**body["user"], "scope_building_ids": None, "scope_organization_id": None}})
    tok = http_client.caller_scope_building.set("00000000-0000-0000-0000-000000000002")
    try:
        again = asyncio.run(P.for_company_in_view(first, "Bearer abc", acting))
    finally:
        http_client.caller_scope_building.reset(tok)
    assert sent and sent[0].get("X-Acting-Organization-Id") == acting and sent[0].get(P.SCOPE_BUILDING_HEADER)
    assert [str(b) for b in again.building_ids] == ["00000000-0000-0000-0000-000000000002"]
    # no bar: the caller as resolved, no second lookup
    assert asyncio.run(P.for_company_in_view(first, "Bearer abc", acting)) is first
    P._cache.clear()


def test_the_structured_query_path_reads_only_the_scoped_buildings_of_the_company_in_view():
    from src.agents import ontology_qa
    acting = "00000000-0000-0000-0000-0000000000aa"
    body = {"user": {**ME["user"], "role": "superadmin", "building_ids": None,
                     "scope_building_ids": ["00000000-0000-0000-0000-000000000002"], "scope_organization_id": acting}}
    p = P._from_me(body, acting)
    tok = http_client.caller_organization_id.set(acting)
    try:
        got = dict(ontology_qa.scope_settings(p))
    finally:
        http_client.caller_organization_id.reset(tok)
    assert got["app.udr_org"] == acting and got["app.udr_buildings"] == "00000000-0000-0000-0000-000000000002"
