"""Each section of the property records has a tool of its own name (agents/property_reports.py, 14 Dec 2026).

The tool sends a report's NAME to svc-udr's `GET /api/property-records/<section>`, which runs the
checked query kept there. These hold the names to svc-udr's catalogue, the request to that route,
and the tools to the agent that answers these questions.
"""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from src.agents import meta_tools, page_access as PA
from src.agents import property_reports as pr

UDR_CATALOGUE = Path(__file__).resolve().parents[2] / "svc-udr" / "src" / "services" / "property_reports.json"
TOOLS = {t.name: t for t in pr.PROPERTY_REPORT_TOOLS}


class _Resp:
    def __init__(self, body): self._body = body
    def json(self): return self._body


def test_one_tool_for_each_section_named_after_it():
    assert len(TOOLS) == len(pr.SECTIONS) == 14
    for s in pr.SECTIONS:
        assert s["tool"] == "property_" + s["section"].replace("-", "_")
        assert s["api"] == "/api/property-records/" + s["section"]
    assert {"property_leasing", "property_rent_owed", "property_top_risks"} <= set(TOOLS)


def test_the_names_are_the_ones_the_database_service_keeps():
    theirs = json.loads(UDR_CATALOGUE.read_text(encoding="utf-8"))
    assert [(s["section"], s["tool"], s["api"]) for s in theirs] == [(s["section"], s["tool"], s["api"])
                                                                      for s in pr.SECTIONS]
    for mine, other in zip(pr.SECTIONS, theirs):
        assert [(r["id"], r["name"], r["building_filter"]) for r in mine["reports"]] == \
               [(r["id"], r["name"], r["building_filter"]) for r in other["reports"]], mine["section"]
    assert sum(len(s["reports"]) for s in pr.SECTIONS) == 85
    assert "sql" not in json.dumps(pr.SECTIONS), "the SQL stays in the database service"


def test_a_tool_lists_every_report_it_runs():
    for s in pr.SECTIONS:
        text = TOOLS[s["tool"]].description
        for r in s["reports"]:
            assert f"- {r['name']}: " in text, (s["tool"], r["name"])
        assert set(TOOLS[s["tool"]].args) == {"report", "building"}


def test_it_asks_the_sections_route_for_the_report_by_name(monkeypatch):
    calls = []

    async def fake_request(method, base, path, **kw):
        calls.append((method, path, kw.get("params"), kw.get("service")))
        return _Resp({"rows": [{"building_code": "B-1"}], "count": 1})

    monkeypatch.setattr(pr, "_request", fake_request)
    out = asyncio.run(TOOLS["property_rent_owed"].ainvoke({"report": "delinquency"}))
    assert out == {"rows": [{"building_code": "B-1"}], "count": 1}
    asyncio.run(TOOLS["property_leasing"].ainvoke({"report": " stacking_plan ", "building": "B-1"}))
    asyncio.run(TOOLS["property_staff"].ainvoke({}))
    assert calls == [
        ("GET", "/api/property-records/rent-owed", {"report": "delinquency"}, "udr"),
        ("GET", "/api/property-records/leasing", {"report": "stacking_plan", "building": "B-1"}, "udr"),
        ("GET", "/api/property-records/staff", {}, "udr"),
    ]


def test_a_failed_call_is_an_answer_not_an_exception(monkeypatch):
    async def broken(*a, **kw):
        raise RuntimeError("connection refused")

    monkeypatch.setattr(pr, "_request", broken)
    out = asyncio.run(TOOLS["property_energy"].ainvoke({"report": "usage_by_category"}))
    assert out["ok"] is False and out["category"] == "service_down"


def test_the_catalogue_and_the_records_agent_hold_them(monkeypatch):
    from src.agents import orchestrator

    assert set(TOOLS) <= {t.name for t in orchestrator.TOOL_CATALOG}
    assert all(orchestrator._TOOL_DOMAIN[name] == "udr" for name in TOOLS)
    assert not set(TOOLS) & {t.name for t in orchestrator.ALL_TOOLS}, "bound to the records agent, not the main loop"

    built = []

    def record(llm, *, tools, prompt=None, pre_model_hook=None, **kw):
        built.append([getattr(t, "name", str(t)) for t in tools])
        return {"agent": len(built) - 1}

    monkeypatch.setattr(meta_tools, "create_react_agent", record)
    runner = meta_tools._TaskRunner("sk-test", "gpt-4o-mini")
    udr_tools = built[runner._agents["udr"]["agent"]]
    assert set(TOOLS) <= set(udr_tools) and "udr_execute_select" in udr_tools


@pytest.mark.parametrize("who, allowed", [
    (None, True),                                                        # a background job
    (SimpleNamespace(is_admin=True, access_role=None), True),
    (SimpleNamespace(is_admin=False, access_role="consultant"), False),  # the route is an administrator's
    (SimpleNamespace(is_admin=False, access_role=None), False),
])
def test_only_an_administrator_is_handed_them(monkeypatch, who, allowed):
    monkeypatch.setattr(PA, "_caller", lambda: who)
    for tool in pr.PROPERTY_REPORT_TOOLS:
        assert PA.tool_tags(tool) == (PA.ANY,)
        assert PA._udr_role_allows(tool) is allowed, tool.name


def test_the_skill_names_every_tool():
    skill = (Path(__file__).resolve().parents[1] / "skills" / "udr" / "property-records.md").read_text("utf-8")
    assert all(f"`{name}`" in skill for name in TOOLS)
