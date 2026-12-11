"""A question about a lease, a loan, a budget or the owner's insurance is not a certificate question.

Asked in chat on 4 Dec 2026, "How many leases expire in 2027, by month?" was answered from the
certificate register: "This register has no lease records at all". The leases were on the platform.
Three things sent it there before the record-question engine was ever asked:

  * the compliance shortcut, which runs before routing and takes any question containing "expir"
    or "coverage";
  * the keyword table, where "expiry", "expired" and "renewal" are compliance words;
  * the router's catalogue, where nothing said the records agent holds leases, budgets or loans.

A lease expires and an insurance policy has coverage; neither is a certificate. These records have
registers of their own (leases, tenant_ledger, budget_actuals, loans, insurance_policies, employees
and the rest), so the words that name them stand the certificate routes down, exactly as a question
that names work orders already does.
"""
from __future__ import annotations

import asyncio

import pytest

from src.agents import agent_router
from src.agents.orchestrator import DeepAgentOrchestrator as O
from src.agents.phase2_intents import certain_engine, names_property_records, resolve_phase2_engine
from src.agents.skills import routable_skills

PROPERTY = [
    "How many leases expire in 2027, by month?",
    "Which tenants are moving out in December 2026 or January 2027?",
    "Which units are vacant at Larkspur Exchange?",
    "What is the current rent delinquency at Bayou Crest Plaza, by tenant?",
    "What is the renewal rate for each month for our leases?",
    "How many vendor invoices are unpaid for Varick Commons, and which are on hold?",
    "Show budget against actual for Bayou Crest Plaza for November 2026.",
    "Which budget lines at Larkspur Exchange have an unfavourable variance?",
    "What are the insurance renewal deadlines for Larkspur Exchange?",
    "Are there insurance coverage required by loan agreement that is not active?",
    "What are the past insurance claims topics, requested amounts, and received amounts?",
    "What are debt service amounts, interest rates, upcoming due dates, and remaining balances?",
    "What are the tax appeal due dates?",
    "What was the chain of ownership of Bayou Crest Plaza?",
    "What is the current market value of this property?",
    "Which capital projects are behind schedule?",
    "Which building violations are still open?",
    "What is the maintenance staff schedule this week at Varick Commons?",
    "Show staff members overtime usage per month.",
    "How many employees left in 2026, by staff category?",
    "Which pieces of equipment have warranties that have expired?",
    "By what percentage did the price per kWh change from 2025 to 2026 at Varick Commons?",
    # word for word from the stakeholder sheet
    "How many renewal are expiring each month/quarter/year?",
    "What is the renewal rate for each month?",
    "What assessments were made about the condition of the land prior to purchace?",
    "What was the remaining roof lifespan at the date of purchase?",
    "By what percentage did cost per unit of energy increase year of year?  Unit for example, is kw per hour. "
    "( I want to know if the increases actually match the energy contracts that we signed)",
    "What are  affordable housing inspection timelines?",
    "What percentage of reported inspection deficiencies from prior inspections have been completed?",
    "Generate a tracker of recertification due dates, including those that are complete and still pending.",
    "What percentage of rental income is potential rent income?",
    "What percentage of subsidies have not been yet received from subsidy agencies?",
    "How many employees per unit?",
    "Where are there staffing inefficiencies?",
    "What local compliance requirements are due this quarter?",
    "Which local law requirements are due this year?",
]

#: Still the certificate register's, word for word as before.
CERTIFICATE = [
    "which certificates expire next month?",
    "show expired certificates for buildings and at the vendor level",
    "which vendors have a lapsed insurance certificate?",
    "which accreditations are due for renewal?",
    "what is our compliance coverage by building?",
    "is the contractor's public liability insurance valid?",
    "which vendor has no insurance coverage on record?",
    "Are any lease-related certificates expired?",
    "which certificate renewals are expiring this quarter?",
]

#: Questions that name none of these records keep whatever route the keyword table gave them
#: (it reads the contract question as compliance; the router, which reads meaning, corrects that).
OTHER = [
    ("Which contracts come up for renewal in the next 90 days?", "compliance"),
    ("which vendors breached their SLA last month?", "contract_performance"),
    ("which buildings have the highest EUI?", "energy_intelligence"),
    ("show open work orders at Bishopsgate Tower", "wo_engine"),
]


@pytest.fixture(autouse=True)
def no_database_or_services(monkeypatch):
    """Nothing here may reach a database or a service: the test container's DB_URL is a live one."""
    from src import database
    from src.agents import activity_log

    def refuse(*a, **k):
        raise AssertionError("a routing test tried to reach the database")

    monkeypatch.setattr(database, "AsyncSessionLocal", refuse)
    monkeypatch.setattr(database, "_get_session_factory", refuse, raising=False)
    monkeypatch.setattr(activity_log, "fire", lambda **k: None)


@pytest.mark.parametrize("q", PROPERTY)
def test_a_question_about_the_owners_property_records_is_known_for_one(q):
    assert names_property_records(q), q


@pytest.mark.parametrize("q", CERTIFICATE)
def test_a_question_that_names_a_certificate_or_a_vendors_insurance_is_not(q):
    assert not names_property_records(q), q


@pytest.mark.parametrize("q", [q for q, _ in OTHER] + ["how are things looking?", "which assets are at risk?"])
def test_a_question_that_names_none_of_these_records_is_not(q):
    assert not names_property_records(q), q


@pytest.mark.parametrize("q", PROPERTY)
def test_the_keyword_table_does_not_claim_a_property_question_for_any_engine(q):
    assert resolve_phase2_engine(user_message=q) is None, q
    assert certain_engine(q) is None, q


@pytest.mark.parametrize("q", CERTIFICATE[:5])
def test_the_keyword_table_still_sends_a_certificate_question_to_compliance(q):
    assert resolve_phase2_engine(user_message=q) == "compliance", q


@pytest.mark.parametrize("q,engine", OTHER)
def test_other_questions_keep_their_engine(q, engine):
    assert resolve_phase2_engine(user_message=q) == engine, q


def test_the_page_the_user_is_on_does_not_decide_it():
    # only the question is read: a page context that mentions tenants must not stand a certificate question down
    assert resolve_phase2_engine(user_message="which certificates expire next month?",
                                 context_note="The user is on the Leasing page: tenants, leases, rent.") == "compliance"


def _shortcut(q):
    return asyncio.run(O._maybe_compliance_posture_shortcut(object.__new__(O), q, "s-test"))


@pytest.mark.parametrize("q", PROPERTY)
def test_the_compliance_shortcut_stands_down_for_a_property_question(q, monkeypatch):
    import src.agents.compliance_engine_agent as cea

    async def boom(*a, **k):
        raise AssertionError("the certificate register was read for a question about the owner's property records")

    monkeypatch.setattr(cea, "get_compliance_saved_space_summary", boom, raising=False)
    monkeypatch.setattr(O, "_fetch_compliance_table_direct", boom)
    assert _shortcut(q) is None


def test_the_router_is_told_what_expires_decides_it():
    said = " ".join(agent_router._PROMPT.lower().split())
    for word in ("lease", "insurance policy", "loan", "budget", "udr"):
        assert word in said, f"the router prompt does not mention {word!r}"


def test_the_records_agent_says_it_holds_these_registers():
    udr = next(s for s in routable_skills() if s.agent == "udr")
    said = udr.description.lower()
    for word in ("lease", "tenant", "rent", "budget", "loan", "insurance polic", "staff", "capital project",
                 "property tax", "ownership", "valuation", "violation", "unpaid invoice", "utility bill"):
        assert word in said, f"the records agent's description does not mention {word!r}"


# -- the router's own choice ------------------------------------------------------------------
# Asked all 78 stakeholder questions (4 Dec 2026), the model still asked back on "How many renewal are
# expiring each month/quarter/year?", sent the land assessments to the document reader, the budget
# question to the work-order engine and the recertification tracker to compliance. Which register
# holds a lease or a budget line is known from the words, so those words decide it.

KNOWN = {"udr", "compliance", "contract_performance", "energy_intelligence", "wo_engine", "doc_rag"}


@pytest.mark.parametrize("chosen", [None, "clarify", "doc_rag", "compliance", "contract_performance",
                                    "energy_intelligence", "wo_engine"])
def test_a_property_question_is_the_records_agents_whatever_the_model_chose(chosen):
    for q in ("How many renewal are expiring each month/quarter/year?",
              "What assessments were made about the condition of the land prior to purchace?",
              "What equipment repairs are above budget YTD?",
              "Generate a tracker of recertification due dates, including those that are complete and still pending."):
        assert agent_router.property_records_agent(q, chosen, KNOWN) == "udr", (q, chosen)


def test_the_warranty_schedule_stays_with_the_work_order_engine():
    q = "Which pieces of equipment have warranties that have expired?"
    assert agent_router.property_records_agent(q, "wo_engine", KNOWN) == "wo_engine"
    assert agent_router.property_records_agent(q, "compliance", KNOWN) == "udr"


@pytest.mark.parametrize("q,chosen", [("which certificates expire next month?", "compliance"),
                                      ("show open work orders at Bishopsgate Tower", "wo_engine"),
                                      ("how are things looking?", None),
                                      ("which buildings have the highest EUI?", "energy_intelligence")])
def test_any_other_question_keeps_the_models_choice(q, chosen):
    assert agent_router.property_records_agent(q, chosen, KNOWN) == chosen


def test_a_space_without_the_records_agent_keeps_the_models_choice():
    q = "How many leases expire in 2027, by month?"
    assert agent_router.property_records_agent(q, "compliance", KNOWN - {"udr"}) == "compliance"
