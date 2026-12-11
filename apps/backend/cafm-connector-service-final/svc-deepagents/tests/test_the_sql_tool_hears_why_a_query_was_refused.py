"""The records agent's SQL tool passes on why the database refused a query (11 Dec 2026), so the agent
can fix its SQL and run it again instead of telling the user the service failed."""
from __future__ import annotations

import asyncio

import httpx

from src.agents import udr_agent


def test_the_reason_reaches_the_agent(monkeypatch):
    async def refused(*a, **k):
        req = httpx.Request("POST", "http://udr/api/tables/query/select")
        resp = httpx.Response(400, request=req, json={"detail": "The database could not run this query: invalid UNION/INTERSECT/EXCEPT ORDER BY clause."})
        raise httpx.HTTPStatusError("400", request=req, response=resp)
    monkeypatch.setattr(udr_agent, "_request", refused)
    out = asyncio.run(udr_agent.udr_execute_select.ainvoke({"sql": "SELECT 1 UNION SELECT 2 ORDER BY 1+1", "params": {}}))
    assert "invalid UNION/INTERSECT/EXCEPT ORDER BY clause" in str(out.get("detail"))
