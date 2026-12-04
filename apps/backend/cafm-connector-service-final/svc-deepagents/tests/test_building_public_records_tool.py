"""A New York building's public records reach one tool (agents/public_records.py, 4 Dec 2026)."""
from __future__ import annotations

import asyncio

import pytest

from src.agents import planner
from src.agents import public_records as pr
from src.agents.skills import route


def test_the_compliance_engine_and_the_planner_hold_it():
    from src.agents.compliance_engine_agent import COMPLIANCE_ENGINE_TOOLS
    from src.agents.orchestrator import _TOOL_DOMAIN
    assert "building_public_records" in {t.name for t in COMPLIANCE_ENGINE_TOOLS}
    assert _TOOL_DOMAIN["building_public_records"] == "compliance"
    assert "building_public_records" in planner.PLAN_PROMPT and "building_public_records" in planner.TOOL_NOTES
    t = pr.building_public_records
    assert planner.catalogue_line(t.name, t.description, t.args)


@pytest.mark.parametrize("q", [
    "How does closing building violations compare across properties?",
    "What are the open DOB violations at the Empire State Building?",
    "What was the chain of ownership entity change?",
    "What is the assessed value of the Empire State Building?",
    "Is the Local Law 84 benchmarking filed for the Empire State Building?",
    "Does 1001 Pennsylvania Avenue meet BEPS?",
    "What building permits were issued at 1001 Pennsylvania Ave this year?",
    "What is the property tax on 1001 Pennsylvania Avenue?",
])
def test_public_record_questions_reach_compliance(q):
    assert route(q)["primary_agent"] == "compliance"


class _Resp:
    def __init__(self, body): self._body = body
    def json(self): return self._body


def test_it_reads_the_building_and_narrows_to_the_sources_asked(monkeypatch):
    calls = []

    async def fake_request(method, base, path, **kw):
        calls.append((method, path, kw.get("params")))
        return _Resp({"ok": True, "identified": True, "sources": {"ll84": {"summary": {}}, "acris": {"summary": {}}}})

    async def fake_resolve(name, bid):
        return "22222222-2222-4222-8222-222222222222", None

    monkeypatch.setattr(pr, "_request", fake_request)
    from src.agents import energy_intelligence_agent
    monkeypatch.setattr(energy_intelligence_agent, "_resolve_building", fake_resolve)
    out = asyncio.run(pr.building_public_records.ainvoke({"building_name": "Empire State Building", "sources": ["ll84"]}))
    assert calls == [("GET", "/api/public-records/buildings/22222222-2222-4222-8222-222222222222", {"refresh_if_older_hours": 24})]
    assert list(out["sources"]) == ["ll84"] and out["building"] == "Empire State Building"


def test_no_building_named_asks_for_one(monkeypatch):
    from src.agents import public_records
    monkeypatch.setattr(public_records, "scope_building", lambda: (None, None))
    out = asyncio.run(pr.building_public_records.ainvoke({}))
    assert out["ok"] is False and "Name the building" in out["error"]
