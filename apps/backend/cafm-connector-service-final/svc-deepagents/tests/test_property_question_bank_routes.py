"""The property question bank (Hussain, 10 Dec 2026) reaches an agent that can read its answer.

85 stakeholder questions about the four sample buildings (B-751 Maple Residential, B-752 Cedar Office,
B-753 Harbor Hospital, B-754 Willow Affordable). Two routing rules carry them:

* names_property_records - the question names a register only the records agent (udr) reads: budget
  variances, revenue sources, upgrades, installation permits, useful life, equipment risk, compliance
  attainment across properties. udr answers it.
* records_alongside - the question belongs to a specialist (work orders, planned maintenance, equipment
  certificates, energy by category, inefficient equipment, top risks) whose tools cannot see every fact
  the answer needs: the hours a job took to close, an equipment log's inspection date for plant with no
  certificate type, an end-use meter's expected kWh. The specialist answers and udr runs alongside it
  (Hussain chose this over moving the question, so other buildings keep the specialist's answer).
"""
from __future__ import annotations

import pytest

from src.agents.agent_router import with_records_alongside
from src.agents.phase2_intents import names_property_records, records_alongside

NOW_THE_RECORDS_AGENTS = [
    "What are the highest unfavorable variances, including amounts and notes with reasons for variances?",
    "What are highest favorable variances, including amounts and notes with reasons for variances?",
    "What potential additional revenue sources have not been maximized?",
    "Generate a report of equipment installation permits.",
    "What unit or building upgrades would improve the value of the property?",
    "What equipment is creating the most risk? What is the value of this risk?",
    "Which pieces of equipment will need replacement in the next 5 years?",
    "Which critical systems are near the end of their useful life.",
    "Which non-critical systems are near the end of their useful life.",
    "How does compliance attainment compare across properties?",
]

SPECIALIST_WITH_RECORDS_ALONGSIDE = [
    "Provide energy usage by category (HVAC, Lighting, etc) based on a full month.",
    "Generate a report of equipment that require inspection certificates - indicate those that have active inspection certificates and those that are expired.",
    "Generate a report of equipment - include equipment warranties,  inspection certificates, and installation permits that are still active and those that have expired.",
    "What is the average work order completion time for all work orders?",
    "What is the average work order completion time based on category?",
    "What percentage of total work orders does each category represent?",
    "What percentage of open work orders does each category represent?",
    "Which equiment is currently performing ineffeciently?",
    "Is there any correlation between inefficiently performing equipment and missed compliance?",
    "Generate the prevenantive maintenance schedule. Distinguish items that have been completed vs. items pending.",
    "What are the top risks?",
]

UNCHANGED = [
    "Which certificates expire next month?",
    "Which work orders breached SLA this month?",
    "How many open work orders are there at B-741?",
    "Show me the EUI for Bishopsgate Tower",
    "Which vendors are blocked?",
]


@pytest.mark.parametrize("question", NOW_THE_RECORDS_AGENTS)
def test_a_question_only_the_records_hold_goes_to_the_records_agent(question):
    assert names_property_records(question), question


@pytest.mark.parametrize("question", SPECIALIST_WITH_RECORDS_ALONGSIDE)
def test_a_specialist_question_keeps_its_specialist_and_gets_the_records_agent_alongside(question):
    assert records_alongside(question), question


@pytest.mark.parametrize("question", UNCHANGED)
def test_other_questions_route_as_before(question):
    assert not records_alongside(question), question
    assert not names_property_records(question), question


KNOWN = {"udr", "wo_engine", "compliance", "energy_intelligence", "contract_performance"}


def test_alongside_adds_the_records_agent_once_and_keeps_the_specialist():
    q = "What is the average work order completion time based on category?"
    assert with_records_alongside(q, "wo_engine", [], KNOWN) == ["udr"]
    assert with_records_alongside(q, "wo_engine", ["udr"], KNOWN) == ["udr"]
    assert with_records_alongside(q, "udr", [], KNOWN) == []


def test_alongside_is_not_added_where_the_space_has_no_records_agent():
    q = "What percentage of open work orders does each category represent?"
    assert with_records_alongside(q, "wo_engine", [], {"wo_engine"}) == []


def test_alongside_leaves_an_unrelated_question_alone():
    assert with_records_alongside("Which certificates expire next month?", "compliance", [], KNOWN) == []


def test_the_records_agent_runs_with_the_property_recipes():
    from src.agents.skills import agent_system_prompt
    prompt = agent_system_prompt("udr")
    assert "Property records — how to answer the stakeholder questions" in prompt
    # the rules the question bank depends on
    for rule in ("renewal offered", "hours to close", "inspection_expiry", "period_months",
                 "capacity_unit", "the date at the top of your task"):
        assert rule in prompt, rule
    # the old limits that would have refused these answers are gone
    assert "Every unit loaded is an office suite or a retail" not in prompt
    assert "no agency inspections or deficiencies" not in prompt


def test_the_specialists_know_the_records_agent_runs_beside_them():
    from src.agents.skills import agent_system_prompt
    assert "equipment log" in agent_system_prompt("compliance")
    assert "the hours it took are written in its description" in agent_system_prompt("wo_engine")
    assert "whole-building meter is not a category" in agent_system_prompt("energy_intelligence")


def test_the_records_agent_answers_the_named_building_else_every_building_before_asking_the_engine():
    # 11 Dec 2026, before the push (Hussain: "all buildings"): no building named = every building of the
    # company that holds the register, one line each - never the sample buildings alone.
    from src.agents.skills import agent_system_prompt
    prompt = agent_system_prompt("udr")
    assert prompt.index("Property records come first") < prompt.index("Order: `answer_from_records` first")
    flat = " ".join(prompt.split())
    assert "for every building of the company that holds that register, one line per building" in flat


def test_the_records_agent_never_asks_which_building_for_the_property_registers():
    # 11 Dec 2026: "How many renewal are expiring each month/quarter/year?" came back as "I'll need the
    # specific building or portfolio scope ... for example Maple Residential" - the default named and
    # then asked about instead of used.
    from src.agents.skills import agent_system_prompt
    prompt = agent_system_prompt("udr")
    assert "Never ask which building or portfolio" in prompt
    assert "a renewal with no certificate or contract named is a lease renewal" in prompt


def test_grouped_and_dated_property_questions_go_to_sql_not_the_records_engine():
    # 11 Dec 2026: the records engine read "renewal expiring" as the lease's renewal flag and counted 0.
    from src.agents.skills import agent_system_prompt
    prompt = agent_system_prompt("udr")
    assert "goes straight to `udr_execute_select` with the recipe's SQL" in prompt
    assert "from `CURRENT_DATE`" in prompt


# 11 Dec 2026, live run: five of the bank's questions were answered by the planner, which calls tools
# directly and never runs the records agent's skill - occupancy came from unit counts company-wide, the
# work-order hours and PM schedule from the company-wide maintenance tools, the deficiencies from a
# lookup that needs a link these records do not carry.
def test_property_and_alongside_questions_are_not_planned():
    from src.agents import planner
    assert not planner.needs_plan(
        "Generate a report of equipment that require inspection certificates - indicate those that have "
        "active inspection certificates and those that are expired.", {"agent": "compliance", "also": ["udr"]})
    assert not planner.needs_plan(
        "What percentage of reported inspection deficiencies from prior inspections have been completed? "
        "Include both details and summary by category.", {"agent": "udr", "also": []})
    assert not planner.needs_plan("How do occupancy rates compare across properties?", {"agent": "udr", "also": ["energy_intelligence"]})


def test_other_two_area_questions_are_still_planned():
    from src.agents import planner
    assert planner.needs_plan("Which certificates lapse next month and which open work orders are on those assets?",
                              {"agent": "compliance", "also": ["wo_engine"]})


def test_compliance_with_the_records_agent_alongside_runs_both():
    from src.agents.orchestrator import DeepAgentOrchestrator as O
    q = "generate a report of equipment that require inspection certificates - indicate those that have active inspection certificates and those that are expired."
    engine, note = O._decide_dispatch({"agent": "compliance", "also": ["udr"]}, q)
    assert engine is None and note
    assert O._decide_dispatch({"agent": "compliance", "also": ["wo_engine"]}, "which certificates lapse next month?")[0] == "compliance"


def test_the_property_registers_are_read_with_sql_first():
    from src.agents.skills import agent_system_prompt
    assert "do not start with `answer_from_records`" in " ".join(agent_system_prompt("udr").split())


def test_the_router_marks_a_records_agent_it_added_alongside(monkeypatch):
    import asyncio, json, sys
    from types import SimpleNamespace
    from src.agents import agent_router as ar

    class _M:
        async def create(self, **kw):
            return SimpleNamespace(content=[SimpleNamespace(type="text", text=json.dumps(
                {"agent": "wo_engine", "also": [], "reason": "work orders", "followup": False}))],
                usage=SimpleNamespace(input_tokens=1, output_tokens=1))
    monkeypatch.setitem(sys.modules, "anthropic", SimpleNamespace(AsyncAnthropic=lambda **k: SimpleNamespace(messages=_M())))
    monkeypatch.setattr(ar, "llm_routing_enabled", lambda: True)
    monkeypatch.setattr(ar.settings, "anthropic_api_key", "k", raising=False)
    monkeypatch.setattr(ar, "_catalogue", lambda space=None: ("- wo_engine\n- udr", {"wo_engine", "udr"}))
    monkeypatch.setattr(ar.llm_cost, "record", lambda *a, **k: None)
    out = asyncio.run(ar.select_agent("What is the average work order completion time based on category?", None, space="full"))
    assert out["also"] == ["udr"] and out["records_alongside"] is True


def test_with_the_records_agent_alongside_the_answer_leads_with_the_sample_building():
    from src.agents.orchestrator import DeepAgentOrchestrator as O
    note = O._routing_note({"agent": "wo_engine", "also": ["udr"], "records_alongside": True}, carry_engine=True)
    assert "Lead the answer with the `udr` task's figures" in note
    plain = O._routing_note({"agent": "wo_engine", "also": ["udr"]}, carry_engine=True)
    assert "Lead the answer with the `udr` task's figures" not in plain


def test_the_records_agent_fixes_a_refused_query_and_retries():
    from src.agents.skills import agent_system_prompt
    assert "A refused query is yours to fix" in agent_system_prompt("udr")


def test_the_compliance_shortcut_stands_down_when_the_records_agent_runs_alongside(monkeypatch):
    """11 Dec 2026 (5174): "Generate a report of equipment that require inspection certificates ..." was
    answered by the compliance shortcut before the router ran - 23 certificates across the company from
    the register, no equipment log, so the chiller's inspection (held only there) and Harbor Hospital's
    E1-E5 never reached the answer. The router sends it to compliance with the records agent alongside."""
    import asyncio
    import src.agents.compliance_engine_agent as cea
    from src.agents.orchestrator import DeepAgentOrchestrator as O

    async def boom(*a, **k):
        raise AssertionError("the certificate register answered a records-alongside question on its own")

    monkeypatch.setattr(cea, "get_compliance_saved_space_summary", boom, raising=False)
    monkeypatch.setattr(O, "_fetch_compliance_table_direct", boom)
    for q in ("Generate a report of equipment that require inspection certificates - indicate those that have "
              "active inspection certificates and those that are expired.",
              "enerate a report of equipment that require inspection certificates - indicate those that have "
              "active inspection certificates and those that are expired"):
        assert asyncio.run(O._maybe_compliance_posture_shortcut(object.__new__(O), q, "s-test")) is None


#: 11 Dec 2026: questions NOT in the bank, asked the way a property manager would. The routing model sent
#: all but the first to the records agent; the first went to doc_rag. Words now decide them, not a reading.
NEW_RECORDS_QUESTIONS = [
    "What did the environmental assessment find before acquisition?",
    "Which units are down and why?",
    "Which residents declined to renew?",
    "How many apartments does Maple Residential have?",
    "How much CAM is outstanding?",
    "Who is behind on payments?",
    "What is the oldest invoice not yet paid?",
    "How did repairs and maintenance spend compare to plan in Q3?",
    "What is the total actual spend year to date versus plan?",
    "Which expense line went most over plan?",
    "Which property has the best occupancy?",
    "When does the liability policy renew?",
    "Who owned the building before us?",
    "What was the purchase price of Maple Residential?",
    "What does the porter's schedule look like this week?",
    "When is the next agency inspection due?",
]

STILL_NOT_RECORDS = [
    "Which work orders are past due at Bishopsgate Tower?",
    "Which contractor invoices breached the contract rate?",
    "What is the PPM schedule for next week at Colmore Lantern?",
    "Which certificates expire next month?",
]


@pytest.mark.parametrize("question", NEW_RECORDS_QUESTIONS)
def test_a_new_property_question_goes_to_the_records_agent_by_its_words(question):
    assert names_property_records(question), question


@pytest.mark.parametrize("question", STILL_NOT_RECORDS)
def test_the_new_words_do_not_take_other_questions(question):
    assert not names_property_records(question), question


#: 11 Dec 2026 ("whatever is asked"): a question that NAMES one of the four sample buildings gets that
#: building's records, whichever engine owns the topic - the chiller's inspection, the hours each job took
#: and the end-use meters are only in the records the records agent reads. A question that names no
#: building is answered as asked, by its engine, as before.
NAMES_A_SAMPLE_BUILDING = [
    "When does the chiller's inspection expire at Harbor Hospital?",
    "How many work orders are still open at Harbor Hospital?",
    "Which planned maintenance visits are overdue at B-753?",
    "How much electricity did lighting use last month at Maple Residential?",
    "Which equipment at Harbor Hospital uses more energy than expected?",
    "What are the biggest risks at Willow Affordable?",
]

NAMES_NO_BUILDING_OR_ANOTHER = [
    "Which planned maintenance visits are overdue?",
    "How much electricity did lighting use last month?",
    "How many work orders are still open at Bishopsgate Tower?",
    "How many work orders are still open at Cedar Court?",
    "When is the boiler inspection due at Willow House?",
    "Which assets at Maple Lodge need replacement?",
    "When does the lift inspection expire at Harbour Point?",
]


@pytest.mark.parametrize("question", NAMES_A_SAMPLE_BUILDING)
def test_a_question_naming_a_sample_building_gets_its_records_alongside(question):
    assert records_alongside(question), question


@pytest.mark.parametrize("question", NAMES_NO_BUILDING_OR_ANOTHER)
def test_a_question_naming_no_sample_building_is_answered_as_asked(question):
    assert not records_alongside(question), question


def test_the_writer_labels_the_second_part_with_its_own_scope():
    from src.agents.final_answer import RECORDS_ALONGSIDE_LEAD
    lead = " ".join(RECORDS_ALONGSIDE_LEAD.split())
    assert "the building the question names" in lead and "labelled with the scope it covers" in lead
