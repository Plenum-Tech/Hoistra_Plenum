"""Three maintenance reads the records held but no tool answered (4 Dec 2026).

A property tester asked for work-order completion times and category shares, the planned maintenance
schedule done vs pending, inefficient equipment against missed planned visits, and expired warranties.
Her buildings held the data; the answers said "not available", and two warranty questions went to
compliance on the word "expired". These pin the tools, where they sit, and where the questions go.
"""
from __future__ import annotations

import asyncio

import pytest

from src.agents import maintenance_reads as mr
from src.agents import page_access, planner
from src.agents.skills import route

NAMES = ("work_order_turnaround", "ppm_schedule", "warranty_schedule")


def test_the_maintenance_engine_and_the_planner_hold_all_three():
    from src.agents.orchestrator import _TOOL_DOMAIN, PHASE2_ENGINE_TOOLS
    from src.agents.wo_engine_agent import MAINTENANCE_READ_TOOLS, WO_ENGINE_SUBAGENT_TOOLS
    for n in NAMES:
        assert n in {t.name for t in MAINTENANCE_READ_TOOLS}
        assert n in {t.name for t in WO_ENGINE_SUBAGENT_TOOLS}
        assert n in {t.name for t in PHASE2_ENGINE_TOOLS["wo_engine"]}
        assert _TOOL_DOMAIN[n] == "wo_engine"
        assert n in planner.PLAN_PROMPT and n in planner.TOOL_NOTES
        t = getattr(mr, n)
        assert planner.catalogue_line(t.name, t.description, t.args), "a read is plannable"


def test_each_read_follows_its_route_page():
    m = page_access.TOOL_PAGES if hasattr(page_access, "TOOL_PAGES") else None
    src = open(page_access.__file__, encoding="utf-8").read()
    for n in NAMES:
        assert f'"{n}"' in src, n
    if m is not None:
        assert m["work_order_turnaround"] == ("ops",) and m["ppm_schedule"] == ("ops",)


@pytest.mark.parametrize("q", [
    "What is the average work order completion time for all work orders?",
    "What is the average work order completion time based on category?",
    "What percentage of open work orders does each category represent?",
    "Generate the prevenantive maintenance schedule. Distinguish items that have been completed vs. items pending.",
    "Is there any correlation between inefficiently performing equipment and missed preventative maintenance?",
    "Which pieces of equipment have warranties that have expired?",
    "which equipment has unexpired warranties? Which equipment has expired warranties?",
    "Generate the equipment warranty expiration schedule.",
])
def test_the_testers_questions_reach_the_maintenance_engine(q):
    assert route(q)["primary_agent"] == "wo_engine"


def test_certificate_expiry_still_belongs_to_compliance():
    for q in ("Which compliance certificates have expired?", "Which vendor insurance certificates have expired?"):
        assert route(q)["primary_agent"] == "compliance", q


class _Resp:
    def __init__(self, body): self._body = body
    def json(self): return self._body


@pytest.fixture
def sent(monkeypatch):
    calls = []

    async def fake_request(method, base, path, **kw):
        calls.append((method, path, kw.get("params")))
        return _Resp({"ok": True, "totals": {}})

    async def fake_resolve(name, bid):
        return ("11111111-1111-4111-8111-111111111111", None) if (name or bid) else (None, None)

    monkeypatch.setattr(mr, "_request", fake_request)
    from src.agents import energy_intelligence_agent
    monkeypatch.setattr(energy_intelligence_agent, "_resolve_building", fake_resolve)
    return calls


def test_each_tool_calls_its_route_with_the_building_and_period(sent):
    asyncio.run(mr.work_order_turnaround.ainvoke({"building_name": "Larkspur Exchange", "period": "last_90_days"}))
    asyncio.run(mr.ppm_schedule.ainvoke({}))
    out = asyncio.run(mr.warranty_schedule.ainvoke({"building_name": "Larkspur Exchange"}))
    (m1, p1, a1), (m2, p2, a2), (m3, p3, a3) = sent
    assert (m1, p1) == ("GET", "/api/work-orders/turnaround")
    assert a1["building_id"] == "11111111-1111-4111-8111-111111111111" and a1["period_from"] and a1["period_to"]
    assert (p2, a2) == ("/api/maintenance/ppm-schedule", {})
    assert p3 == "/api/assets/warranties" and "period_from" not in a3
    assert out["scope"]["building"] == "Larkspur Exchange"


def test_a_failed_read_answers_instead_of_raising(monkeypatch):
    async def boom(*a, **k):
        raise RuntimeError("502 Bad Gateway")
    monkeypatch.setattr(mr, "_request", boom)
    out = asyncio.run(mr.ppm_schedule.ainvoke({}))
    assert out["ok"] is False and "502" in out["error"]


def test_the_warranty_tool_tells_the_model_how_to_say_none_are_recorded():
    d = " ".join(mr.warranty_schedule.description.lower().split())
    assert "never that nothing has expired" in d and "search_documents" in d
