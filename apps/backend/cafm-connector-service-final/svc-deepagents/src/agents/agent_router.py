"""Pick the agent for a question by reading it — before any keyword table gets a say.

The orchestrator asks two keyword layers first and its own model last. "What accreditations
must a contractor hold to do regulated work in the UK?" matched both tables at once —
`contractor` in the contract-performance list, `accreditation` in the compliance list — and a
tie-break sent a statutory-pack question to the contract agent. The model that could have
read the sentence was third in line and never reached.

This puts a reading model first. Its catalogue is the `description` of every routable
SKILL.md, so the routing table and the agent's contract still come from one file, and adding
a skill adds a route with no code change.

Same three guards as the skill router, because a routing miss must not become a broken turn:
the chosen name is validated against the agents that exist; an unknown name is logged and
falls back; any failure falls back to today's keyword table, so the worst case is the current
behaviour rather than a new one.
"""
from __future__ import annotations

import json
import os
import re
import time

import structlog

from . import activity_log, spaces

from ..config import DEFAULT_COMPLIANCE_SUMMARY_MODEL, settings
from .phase2_intents import (Phase2AgentId, certain_engine, names_property_records, records_alongside,
                             resolve_phase2_engine)
from .skills import routable_skills
from . import llm_cost

log = structlog.get_logger(__name__)

_FLAG = "ORCHESTRATOR_LLM_ROUTING"

#: Agents that answer a turn by themselves through _invoke_phase2_engine. Any other agent the
#: router names is handed to the orchestrator loop, which already knows how to task() it.
PHASE2_ENGINES: frozenset[str] = frozenset(
    {"compliance", "contract_performance", "energy_intelligence", "wo_engine"}
)


def llm_routing_enabled() -> bool:
    """Feature flag. Off means the keyword tables route, which is today's behaviour."""
    return str(os.getenv(_FLAG, "")).strip().lower() in {"1", "true", "yes", "on"}


#: The sentence the app's Support opens its page context with (apps/frontend/src/logic/
#: support.js supportContext). That context carries the Hoistra guide and the rule not to ask
#: which data area a question is about, but the router reads the question first: "Is there an
#: API or webhooks?", one of Support's own suggested questions, names no register and was asked
#: back with the router's reason (7 Oct 2026). Changing the sentence there breaks this.
SUPPORT_SESSION_MARK = "This is a Hoistra support session"


def is_support_session(context_note: str | None) -> bool:
    return (context_note or "").lstrip().startswith(SUPPORT_SESSION_MARK)


_PROMPT = (
    "You route one question to the agent that should answer it. You are not answering it.\n\n"
    "Read the question for what it is ASKING, not for the words it contains. A question "
    "mentioning a contractor is about contract performance only if it asks about that "
    "contractor's work, SLAs, invoices or scorecard; if it asks what a contractor must HOLD "
    "to do regulated work, it is a statutory compliance question. Decide from meaning.\n\n"
    # 12 Nov 2026: "Which contracts come up for renewal in the next 90 days?" went to compliance
    # ("renewal"), which holds no contract and answered that the system has no contract register.
    "What is being renewed decides it: a CONTRACT that ends, expires or comes up for renewal is a "
    "contract question (its dates are on the contract), never a compliance one; compliance renews "
    "certificates and accreditations.\n\n"
    # 4 Dec 2026: "How many leases expire in 2027, by month?" was answered from the certificate
    # register. The owner's property records have registers of their own, and udr reads them.
    "The same goes for the owner's own property records, which udr holds: a lease that expires or "
    "comes up for renewal, a tenant, rent and what is unpaid or delinquent, a lettable unit and "
    "whether it is vacant, a budget line and its actual, a loan and its debt service, an insurance "
    "policy the OWNER holds on a building with its renewal date, claims and the cover a loan "
    "requires, property tax and its appeal dates, ownership, a valuation, a building violation, "
    "staff with their rota, hours and overtime, a capital project, a utility bill or the price per "
    "kWh, and whether a vendor invoice is paid. None of these is a certificate. A CONTRACTOR'S "
    "insurance is: that one is compliance.\n\n"
    "Choose exactly one agent from the catalogue. List a second agent under also ONLY when "
    "the question cannot be answered in full without that agent's own data — two registers "
    "the answer must join. A question one agent answers completely has an empty also, even "
    "if the page the user is on shows other things: also costs a second agent run, and a "
    "half-relevant one buries the answer under a paragraph nobody asked for. If nothing "
    "fits, return clarify.\n\n"
    "You cannot see the data. CONTEXT describes the page the user is on — not the register: "
    "the buildings, assets or vendors it names are what that page happens to show, and its "
    "counts may be older than the records. Never decide that a building, asset, vendor or any "
    "other record does or does not exist; finding it is the agent's job. A question naming "
    "something CONTEXT does not mention goes to the agent whose register holds that kind of "
    "record, never to clarify.\n\n"
    # 11 Dec 2026 (Hussain: any follow-up wording should work): "list all of the records" after an answer
    # was not on the phrase list and was asked back which area. The router reads the turn before.
    "CONTEXT may begin with PREVIOUS QUESTION and PREVIOUS ANSWER: the conversation so far. Set "
    "followup true when the QUESTION cannot be understood without them - it points at what was just "
    "answered (\"list all of the records\", \"why?\", \"sort them by vendor\", \"and for the other building?\", "
    "\"break it down\", \"what about last year\") - and route it to the agent whose register answered "
    "the previous question; never return clarify for a follow-up whose subject the previous turn "
    "gives. Set followup false for a question that stands on its own, even in the same "
    "conversation.\n\n"
    "Return JSON only: {\"agent\": \"<id or clarify>\", \"also\": [ids], "
    "\"reason\": \"one short sentence\", \"followup\": true|false}."
)

_SCHEMA = {
    "type": "object",
    "properties": {
        "agent": {"type": "string"},
        "also": {"type": "array", "items": {"type": "string"}},
        "reason": {"type": "string"},
        "followup": {"type": "boolean"},
    },
    "required": ["agent", "also", "reason", "followup"],
    "additionalProperties": False,
}


def _catalogue(space: str | None = None) -> tuple[str, set[str]]:
    """The agents this space may use. A space it has not heard of keeps every agent."""
    skills = [s for s in routable_skills() if spaces.allows(space, s.agent)]
    lines = [f"- {s.agent}: {s.description}" for s in skills]
    return "\n".join(lines), {s.agent for s in skills}


def agent_for_question(question: str, llm_choice: str | None = None) -> str | None:
    """The engine to answer with, preferring words that are plainly there over a reading of them.

    The model's choice was used as given, so when it answered "compliance" for a question about
    work-order deviations, nothing disagreed and the turn ran on certificates (30 Oct 2026).

    The keyword resolver only speaks when the question names a domain, and certain_engine only
    returns an engine when one domain beats every other clearly. So this overrides a contradicting
    model only where the question is explicit - "which work orders breached sla" is work orders
    whatever else it mentions - and leaves every open question ("how are things looking", "which
    buildings are at risk") to the model, which reads them far better than a keyword table.
    """
    sure = certain_engine(question or "")
    if sure and llm_choice and llm_choice != sure and llm_choice in PHASE2_ENGINES:
        log.info("agent_router.deterministic_override", question=(question or "")[:120],
                 llm=llm_choice, chose=sure)
        return sure
    return llm_choice or sure


_BLOCKED = re.compile(r"\bblock(?:ed|s|ing)?\b", re.IGNORECASE)
_VENDOR_WORD = re.compile(r"\b(?:vendors?|contractors?|suppliers?)\b", re.IGNORECASE)
_CERT_WORD = re.compile(r"certificat|accredit|insur|lapse|expir|licen|renew", re.IGNORECASE)


_WARRANTY_WORD = re.compile(r"\bwarrant(?:y|ies)\b", re.IGNORECASE)


def property_records_agent(question: str | None, chosen: str | None, known: set[str]) -> str | None:
    """The agent for a question about the owner's property records: the records agent (udr), whatever
    was chosen, because which register holds a lease, a budget line or a loan is known from the words.

    Asked the stakeholder questions on 4 Dec 2026 the model asked back on "How many renewal are expiring
    each month/quarter/year?", sent the land assessments to the document reader and "which equipment
    repairs are above budget" to the work-order engine. One exception: the warranty schedule is the
    work-order engine's own read, so a warranty question it was given stays with it. A space that does
    not have the records agent keeps the choice it was given."""
    if "udr" not in known or not names_property_records(question):
        return chosen
    if chosen == "wo_engine" and _WARRANTY_WORD.search(question or ""):
        return chosen
    return "udr"


def with_records_alongside(question: str | None, agent: str | None, also: list[str], known: set[str]) -> list[str]:
    """`also` with the records agent added when a specialist answers a question whose facts only the
    records agent reads (phase2_intents.records_alongside). Never added twice, never to itself, and
    never in a space without the records agent."""
    out = [a for a in also]
    if agent and agent != "udr" and "udr" in known and "udr" not in out and records_alongside(question):
        out.append("udr")
    return out


def _asks_blocked_vendors(question: str) -> bool:
    """A question about which vendors are blocked, and about nothing compliance alone holds."""
    return bool(_BLOCKED.search(question) and _VENDOR_WORD.search(question) and not _CERT_WORD.search(question))


def _out_of_module(space: str | None, engine: str | None, source: str) -> dict | None:
    """The answer when the question belongs to a module this space does not have.

    No engine runs and no record is read: the point of a space is that its data is its own.
    """
    said = spaces.refusal(space, engine)
    if not said:
        return None
    log.info("agent_router.out_of_module", space=space, engine=engine)
    return {"agent": None, "also": [], "reason": said, "source": source,
            "out_of_module": said, "wanted": engine}


async def select_agent(question: str, context_note: str | None = None,
                       space: str | None = None) -> dict:
    """Decide which agent owns this question.

    Returns ``{"agent": str | None, "also": [...], "reason": str, "source": str}`` where
    ``source`` is ``"llm"``, ``"keyword"`` (fell back) or ``"disabled"``. ``agent`` is None
    when nothing should short-circuit and the orchestrator loop should run as it does today.
    """
    space = space if space is not None else spaces.current()
    if is_support_session(context_note):
        # The orchestrator loop answers: it has the guide in the context and every tool for a
        # question about the user's own records. Never one engine, never asked back.
        return {"agent": None, "also": [], "source": "support",
                "reason": "a support session: answered from the Hoistra guide and the user's records"}
    # A question that plainly names a module this space does not have is refused here, before
    # any model reads it (2 Nov 2026): in Ops Brain the model chose the general loop for "Which
    # certificates expire next month?", the loop read the register through the generic table
    # tools, and the gate below - applied only to an engine the model names - let it through.
    _named = certain_engine(question or "")
    # Which vendors are blocked is on the vendor record, which a space's Vendors module shows (Ops
    # Brain's page counts them): there it is the vendors engine's, not refused as compliance. A
    # question that also names certificates, accreditations or insurance stays compliance's.
    if (_named in (None, "compliance") and not spaces.allows(space, "compliance")
            and spaces.allows(space, "contract_performance") and _asks_blocked_vendors(question or "")):
        log.info("agent_router.blocked_vendors_to_vendors_engine", space=space)
        return {"agent": "contract_performance", "also": [], "source": "keyword",
                "reason": "which vendors are blocked is on the vendor record, which this space's Vendors module shows"}
    _outside = _out_of_module(space, _named, "keyword") if _named else None
    if _outside:
        return _outside
    if not llm_routing_enabled():
        eng = resolve_phase2_engine(user_message=question, context_note=context_note)
        return _out_of_module(space, eng, "disabled") or {
            "agent": eng, "also": [], "reason": "llm routing disabled", "source": "disabled"}

    api_key = (getattr(settings, "anthropic_api_key", "") or "").strip()
    catalogue, known = _catalogue(space)
    if not api_key or not known:
        eng = resolve_phase2_engine(user_message=question, context_note=context_note)
        return _out_of_module(space, eng, "keyword") or {
            "agent": eng, "also": [], "reason": "router unavailable", "source": "keyword"}

    model = (getattr(settings, "compliance_summary_model", "") or DEFAULT_COMPLIANCE_SUMMARY_MODEL).strip()
    _user = (
        f"AGENTS:\n{catalogue}\n\n"
        + (f"CONTEXT:\n{context_note.strip()[:600]}\n\n" if context_note else "")
        + f"QUESTION:\n{(question or '').strip()[:1000]}"
    )
    _t0 = time.perf_counter()
    try:
        import anthropic

        client = anthropic.AsyncAnthropic(api_key=api_key)
        _t0 = time.perf_counter()
        message = await client.messages.create(
            model=model,
            max_tokens=400,
            output_config={"effort": "low", "format": {"type": "json_schema", "schema": _SCHEMA}},
            system=_PROMPT,
            messages=[
                {
                    "role": "user",
                    "content": (
                        f"AGENTS:\n{catalogue}\n\n"
                        + (f"CONTEXT:\n{context_note.strip()[:600]}\n\n" if context_note else "")
                        + f"QUESTION:\n{(question or '').strip()[:1000]}"
                    ),
                }
            ],
        )
        raw = next(
            (b.text for b in (message.content or []) if getattr(b, "type", "") == "text"), ""
        )
        chosen = json.loads(raw)
        llm_cost.record(
            "agent_router",
            model,
            llm_cost.usage_from_anthropic(message.usage),
            (time.perf_counter() - _t0) * 1000,
            effort="low",
            agent=str(chosen.get("agent") or ""),
            reason=str(chosen.get("reason") or "")[:200],
        )
    except Exception as exc:  # noqa: BLE001 — routing must never break the turn
        log.warning("agent_router.failed", error=str(exc)[:200])
        activity_log.fire_exchange(
            agent="agent_router", stage="router", system=_PROMPT, user=_user, error=str(exc),
            model=model, latency_ms=(time.perf_counter() - _t0) * 1000,
        )
        eng = resolve_phase2_engine(user_message=question, context_note=context_note)
        return _out_of_module(space, eng, "keyword") or {
            "agent": eng, "also": [], "reason": f"router failed: {type(exc).__name__}", "source": "keyword"}

    activity_log.fire_exchange(
        agent="agent_router", stage="router", system=_PROMPT, user=_user, output=chosen,
        model=model, latency_ms=(time.perf_counter() - _t0) * 1000, usage=message.usage,
        params={"effort": "low", "max_tokens": 400, "schema": "agent"},
        summary_out=f"agent: {chosen.get('agent')} — {str(chosen.get('reason') or '')[:200]}",
    )

    agent = str(chosen.get("agent") or "").strip()
    followup = bool(chosen.get("followup"))
    also = [str(a).strip() for a in (chosen.get("also") or []) if str(a).strip() in known]
    reason = str(chosen.get("reason") or "")[:200]

    # The owner's property records are the records agent's (property_records_agent).
    if property_records_agent(question, None if agent == "clarify" else agent, known) == "udr" and agent != "udr":
        log.info("agent_router.property_records", was=agent)
        reason = (reason + " | the owner's property records are the records agent's")[:200]
        agent, also = "udr", [a for a in also if a != "udr"]

    if agent == "clarify":
        # The model could not place it. That is an answer, not a failure — the orchestrator
        # loop asks the user rather than a keyword table guessing on their behalf.
        log.info("agent_router.clarify", reason=reason)
        return {"agent": None, "also": also, "reason": reason, "source": "llm", "clarify": True, "followup": followup}
    if agent not in known:
        log.warning("agent_router.unknown_agent", named=agent, known=sorted(known))
        eng = resolve_phase2_engine(user_message=question, context_note=context_note)
        return _out_of_module(space, eng, "keyword") or {
            "agent": eng, "also": [], "reason": f"unknown agent {agent!r}", "source": "keyword"}

    # Words that are plainly there beat a reading of them (agent_for_question).
    _sure = agent_for_question(question, agent)
    if _sure and _sure != agent:
        reason = (reason + " | overridden: the question names " + _sure)[:200]
    agent, also = areas_after_override(agent, also, _sure, known)
    gated = _out_of_module(space, agent, "llm")
    if gated:
        return gated
    added = with_records_alongside(question, agent, also, known)
    # Alongside whenever the question is one the rule names and udr runs beside the specialist -
    # whoever put it there. 11 Dec 2026: the routing model had already named udr, so nothing was
    # "added", the flag stayed False and the answer led with the company-wide figures.
    alongside = agent != "udr" and "udr" in added and records_alongside(question)
    also = [a for a in added if spaces.allows(space, a)]
    log.info("agent_router.selected", agent=agent, also=also, reason=reason)
    return {"agent": agent, "also": also, "reason": reason, "source": "llm", "followup": followup,
            "records_alongside": alongside and "udr" in also}


def areas_after_override(agent: str, also: list[str], sure: str | None, known: set[str]) -> tuple[str, list[str]]:
    """(first area, the others) once the words of the question have had their say.

    When the question plainly names another engine, that engine goes first - and the area the router
    read stays in the turn as a second one (13 Nov 2026). "Which vendors are blocked at Bishopsgate
    Tower, and do any of them have open work orders?" was read as compliance and also wo_engine;
    "work orders" made wo_engine the first, and compliance was dropped: the turn ran on one area and
    never fetched the block state from where it lives. An area is never listed beside itself."""
    if sure and sure != agent:
        also = [a for a in dict.fromkeys([agent, *also]) if a in known]
        agent = sure
    return agent, [a for a in dict.fromkeys(also) if a != agent]


def as_phase2_engine(agent: str | None) -> Phase2AgentId | None:
    """The engine id when the chosen agent answers turns by itself, else None."""
    return agent if agent in PHASE2_ENGINES else None  # type: ignore[return-value]
