"""Phase 2 Orchestrator intent keywords — single source of truth (PRD v1.2).

Tool agents registered with the Orchestrator:

| Tool Agent (PRD)              | Code agent id           | Feature |
|-------------------------------|-------------------------|---------|
| compliance-engine             | compliance              | A       |
| contract-performance-engine   | contract_performance    | B       |
| energy-intelligence-engine    | energy_intelligence     | C       |

Intent keyword lists below must stay byte-for-byte aligned with the PRD table.
"""
from __future__ import annotations

import re

from typing import Literal

Phase2AgentId = Literal["compliance", "contract_performance", "energy_intelligence", "wo_engine"]

# PRD names ↔ code agent ids
PHASE2_AGENT_REGISTRY: dict[str, Phase2AgentId] = {
    "compliance-engine": "compliance",
    "contract-performance-engine": "contract_performance",
    "energy-intelligence-engine": "energy_intelligence",
}

# Exact PRD intent keyword lists (order preserved for prompt display)
COMPLIANCE_INTENT_KEYWORDS: tuple[str, ...] = (
    "certificate",
    "cert",
    "certs",
    "expiry",
    "cert due",
    "inspection",
    "LOLER",
    "EICR",
    "gas safety",
    "compliance",
    "accreditation",
    "Gas Safe",
    "NICEIC",
    "lapsed",
    "renewal",
    "statutory",
    "fire risk",
    "vendor cert",
    "building cert",
    "blocked",
    "vendor accreditation",
    "not on record",
    "remedial",
    "insurance risk",
    "expired",
)

CONTRACT_PERFORMANCE_INTENT_KEYWORDS: tuple[str, ...] = (
    "SLA",
    "contractor",
    "performance",
    "KPI",
    "PPM completion rate",
    "vendor score",
    "first fix",
    "recall",
    "invoice",
    "overrun",
    "contract breach",
    # Added beyond the PRD table: the words a property manager actually types. Measured on
    # 16 Sep 2026, eight of ten realistic vendor questions matched nothing above — "performing"
    # is not "performance", and a bare "score" or "overcharge" was absent — so on the fallback
    # path (LLM routing unavailable) they reached the general orchestrator with every tool
    # bound, and came back answered from the certificate register.
    #
    # Each is deliberately the LONGER form: "capped" not "cap", which fires on "capacity";
    # "overcharge" not "charge", which is in every invoice sentence. A keyword table that
    # widens carelessly starts taking another engine's questions.
    "performing",
    "scorecard",
    "overcharge",
    "overbilling",
    "overpay",
    "capped",
    "day rate",
    "hourly rate",
    "labour rate",
    "cost variance",
    "contract terms",
    "commit them to",
    # Added 16 Sep 2026 from a second live run. "PPM compliance" scored for COMPLIANCE — the
    # word is in it — and "compare Gough and Kelly's PPM compliance to Apex's" was answered
    # from the certificate register: Gas Safe, EPA 608, public liability. None of those is PPM
    # compliance. `ppm_compliance_pct` lives on vendor_monthly_scorecards and nowhere else, so
    # the two-word phrase must outweigh the one-word "compliance"; bare "ppm" carries the
    # single-word cases and still loses to a real certificate question, where "certificate"
    # and "lapsed" score alongside "compliance".
    "PPM compliance",
    "ppm",
    # "Does trend_delta agree with the scores?" matched nothing at all and fell through to the
    # generic agent, which answered in prose with no card. trend_delta is a scorecard column.
    "trend_delta",
    "trend",
)

ENERGY_INTELLIGENCE_INTENT_KEYWORDS: tuple[str, ...] = (
    "energy",
    "meter",
    "consumption",
    "kWh",
    "spike",
    "anomaly",
    "EUI",
    "NABERS",
    "carbon",
    "EPC",
    "smart meter",
    "utility",
    "electricity",
    "benchmark",
)

#: Work orders and who maintains what. Until 5 Oct 2026 the fallback had no list for wo_engine,
#: so when the model router was unavailable "who maintains the boiler" or "how many work orders
#: are open" reached no engine. It loses every tie to the three above: a question that names a
#: certificate, an SLA or energy belongs to that engine even when it also says maintenance.
WO_ENGINE_INTENT_KEYWORDS: tuple[str, ...] = (
    "work order", "work orders", "ppm", "planned maintenance", "preventive maintenance",
    "maintenance", "maintains", "maintained by", "who maintains", "who services", "services the",
    "serviced", "servicing", "service history", "last serviced", "looks after", "breakdown",
    "repair", "repairs", "technician", "backlog", "decisions owed", "needs my decision",
    "repair or replace", "end of life", "repurchase",
    # An inspection REPORT's recommendations are work to be done, and Ops Brain counts them on
    # its home page ("RECOMMENDATIONS OPEN - from 144 inspection reports"). The bare word
    # "inspection" belongs to compliance, where a LOLER or EICR inspection is a statutory duty,
    # so these are phrases rather than a word: the matcher scores a longer phrase higher, and
    # "which inspection recommendations were never actioned" is maintenance, not a certificate.
    # Without this the question is routed to compliance, which Ops Brain does not have, and the
    # space refuses a chip it offers on its own home page (1 Nov 2026).
    # A deviation FROM the maintenance plan is maintenance. "ppm" alone sits in this list and in
    # contract performance's, and the tie went to contract performance, so "show the ppm
    # deviations" reached a different engine from "planned maintenance deviations" -- the same
    # question, decided by which word the person happened to use (30 Oct 2026). PPM COMPLETION
    # against a contract stays contract performance; its keyword is the longer phrase.
    "ppm deviation", "ppm deviations", "deviation from plan", "deviations from plan",
    "schedule deviation", "schedule deviations", "deviating from",
    "inspection recommendation", "inspection recommendations",
    "inspection report", "inspection reports", "recommendations were never actioned",
    "recommendation was never actioned", "never actioned",
)

PHASE2_INTENT_BY_AGENT: dict[Phase2AgentId, tuple[str, ...]] = {
    "compliance": COMPLIANCE_INTENT_KEYWORDS,
    "contract_performance": CONTRACT_PERFORMANCE_INTENT_KEYWORDS,
    "energy_intelligence": ENERGY_INTELLIGENCE_INTENT_KEYWORDS,
    "wo_engine": WO_ENGINE_INTENT_KEYWORDS,
}


def format_keyword_list(keywords: tuple[str, ...]) -> str:
    return ", ".join(keywords)


def format_phase2_intent_table() -> str:
    """Markdown table for Orchestrator system prompt routing."""
    rows = [
        (
            "`compliance`",
            "A",
            format_keyword_list(COMPLIANCE_INTENT_KEYWORDS),
        ),
        (
            "`contract_performance`",
            "B",
            format_keyword_list(CONTRACT_PERFORMANCE_INTENT_KEYWORDS),
        ),
        (
            "`energy_intelligence`",
            "C",
            format_keyword_list(ENERGY_INTELLIGENCE_INTENT_KEYWORDS),
        ),
    ]
    lines = [
        "| Agent | Feature | Intent keywords |",
        "|-------|---------|-----------------|",
    ]
    for agent, feature, kws in rows:
        lines.append(f"| {agent} | {feature} | {kws} |")
    return "\n".join(lines)


def _normalize(text: str) -> str:
    # "work-order" and "work_order" read as "work order" (2 Nov 2026: the feedback's own wording,
    # "work-order deviations", matched no keyword and was left to the model).
    return " ".join(re.sub(r"[-_/]+", " ", (text or "").lower()).split())


#: A work order named by its code - WO00000359, WO-1184, "wo 1184" - is about that work order. It
#: weighs as much as two phrases, so "WO00000359 status and SLA" is the work-order engine's though
#: it also says SLA (2 Nov 2026).
WO_CODE = re.compile(r"\bwo[-_ ]?\d{3,}\b", re.IGNORECASE)
WO_CODE_WEIGHT = 2.0


#: A deterministic winner this far clear of the runner-up is reading words that are actually
#: there, not guessing. Below it the question is genuinely open and the model's reading wins.
CERTAIN_MARGIN = 1.0

#: Records the owner keeps about the property itself, each with a register of its own since 4 Dec 2026
#: (leases, tenant_ledger, budget_actuals, loans, insurance_policies, employees, capex_projects ...).
#: None of them is any engine's: the record-question engine answers them. The words matter because
#: the keyword table reads "expiry", "expired" and "renewal" as compliance, "invoice" as contract
#: performance and "schedule" as work orders - and a lease expires, an invoice is unpaid, staff have
#: a schedule. Asked "How many leases expire in 2027, by month?", chat answered from the certificate
#: register that it held no leases.
_PROPERTY_RECORDS = re.compile(
    r"\b(?:leas(?:e|es|ed|ing)|tenants?|tenanc(?:y|ies)|rent|rents|rental|rent roll|delinquen\w*|arrears|"
    r"renewal rates?|renewals? (?:are |is )?expiring|"
    r"mov(?:e|es|ing)[- ]?(?:in|out)s?|stacking plan|floor ?plans?|vacan(?:t|cy|cies)|occupancy rates?|"
    r"lettable units?|"
    r"budget(?:s|ed)?|underbudget|overbudget|noi|net operating income|expenditures?|"
    r"local laws?|local law requirements?|local compliance requirements?|"
    r"cap[- ]?ex|capital projects?|reforecasts?|"
    r"loans?|mortgages?|debt service|debt|lenders?|"
    r"(?:property )?tax (?:appeals?|assessments?|protests?)|property tax(?:es)?|"
    r"chain of ownership|ownership|owning entity|market value|valuations?|apprais(?:al|als|ed)|"
    r"roof (?:lifespan|life)|prior to purchas?e|prior to purchace|date of purchase|condition of the land|"
    r"(?:building )?violations?|"
    r"employees?|staff|staffing|headcount|turnover|overtime|timesheets?|rotas?|rosters?|payroll|"
    r"warrant(?:y|ies)|"
    r"utility bills?|(?:price|cost) per (?:kwh|unit of energy)|tariff history|supply contracts?|energy contracts?|"
    r"affordable housing|inspection deficienc(?:y|ies)|recertifications?|subsid(?:y|ies)|potential rent|"
    # 10 Dec 2026, the property question bank: registers only the records agent reads.
    r"(?:un)?favou?rable variances?|revenue sources?|(?:unit|building) upgrades?|improve the value|"
    r"installation permits?|useful life|need(?:s)? replacement|replacement in the next|"
    r"creating the most risk|value of (?:this|the) risk|compliance attainment|"
    r"unpaid invoices?|overdue invoices?|invoices? (?:are |is )?(?:unpaid|overdue|on hold)|accounts payable|"
    # 11 Dec 2026: new questions on the same registers, asked in other words (the routing model sent one
    # of them to doc_rag). Residents, down units, CAM, payments behind, spend against plan, occupancy,
    # the purchase and who owned it before, the porter's rota, the housing agency's inspection.
    r"residents?|apartments?|units? (?:are |is )?down|down units?|cam|common area maintenance|"
    r"behind on (?:rent|payments?)|past[- ]due (?:rent|balances?|amounts?)|"
    r"invoices? (?:not (?:yet )?paid|outstanding|awaiting payment)|oldest invoices?|"
    r"(?:spend|spending|expenses?|expense lines?|actuals?|costs?)(?:\W+\w+){0,5}?\W+"
    r"(?:vs\.?|versus|against|compared? to|over|under) (?:the )?plan|"
    r"(?:best|highest|lowest|worst|current|average) occupancy|occupancy (?:levels?|by)|"
    r"acquisitions?|acquired|purchase price|(?:bought|purchased) (?:the|this) (?:building|property)|"
    r"environmental (?:site )?assessments?|owned (?:the|this) (?:building|property)|(?:previous|prior) owners?|"
    r"porters?|janitors?|agency inspections?|housing authority)\b",
    re.IGNORECASE)
#: The owner's own insurance on a building: a policy, its renewal, a claim, cover a loan requires.
_OWNER_INSURANCE = re.compile(
    r"\b(?:property insurance|insurance (?:polic(?:y|ies)|claims?|renewals?|coverage|cover|premiums?|deadlines?)|"
    r"liability polic(?:y|ies)|flood (?:cover(?:age)?|insurance|polic(?:y|ies))|umbrella polic(?:y|ies))\b",
    re.IGNORECASE)
#: ... unless it is a contractor's, which is a certificate the compliance register holds.
_VENDOR_WORDS = re.compile(r"\b(?:vendors?|contractors?|suppliers?|subcontractors?)\b", re.IGNORECASE)
#: At the start of a word: a household "recertification" is not a certificate.
_CERTIFICATE_WORDS = re.compile(r"\bcertificat|\baccredit", re.IGNORECASE)


def names_property_records(message: str | None) -> bool:
    """Whether the question names the owner's property records - a lease, a tenant's rent, a budget,
    a loan, the owner's insurance, staff, a capital project, a tax appeal, ownership, a violation, a
    warranty, a utility bill or an unpaid invoice - and not a certificate.

    A question that names a certificate or an accreditation is the compliance register's whatever
    else it mentions ("are any lease-related certificates expired?")."""
    text = message or ""
    if not text or _CERTIFICATE_WORDS.search(text):
        return False
    if _PROPERTY_RECORDS.search(text):
        return True
    return bool(_OWNER_INSURANCE.search(text)) and not _VENDOR_WORDS.search(text)


#: Question shapes a specialist owns whose answer needs facts only the records agent reads (10 Dec 2026):
#: the hours a job took to close and its category share, an equipment log's inspection date, permit and
#: deficiency for plant with no certificate type, an end-use meter's expected kWh, planned-maintenance
#: visits completed against pending, and the risks spread across insurance, budget and the portfolio.
#: The specialist still answers; the records agent runs alongside it (Hussain's choice).
_RECORDS_ALONGSIDE = re.compile(
    r"\b(?:(?:work orders? )?completion time|percentage of (?:total |open |all )?work orders|"
    r"work orders? (?:does|do) each category|prev\w*ntive maintenance schedule|"
    r"inspection certificates?|installation permits?|equipment warrant(?:y|ies)|"
    r"ineff?[ie]cien\w*|energy usage by category|usage by category|top risks?)\b",
    re.IGNORECASE)


#: The four sample buildings that carry a full set of property records (loaded 10 Dec 2026 in Plenum
#: Technologies). Their equipment log, the hours each job took to close and their end-use meters are only
#: in the records the records agent reads. Full names and codes only (11 Dec 2026): "Maple", "Cedar" and
#: "Willow" alone are common building names, and another company's "Cedar Court" must keep its engine's
#: answer. Elsewhere a match only adds the records agent, which reads the asker's own company.
_SAMPLE_BUILDING = re.compile(
    r"\b(?:b-75[1-4]|maple residential|cedar office|harbou?r hospital|willow affordable)\b",
    re.IGNORECASE)
#: A topic a page engine owns, where a sample building's answer also needs its records.
_SHARED_TOPIC = re.compile(
    r"\b(?:work ?orders?|jobs?|ppm|planned maintenance|prev\w*ntive maintenance|maintenance (?:schedule|visits?|tasks?)|"
    r"inspections?|certificates?|permits?|warrant(?:y|ies)|deficienc(?:y|ies)|energy|electricity|kwh|usage|"
    r"consumption|lighting|hvac|meters?|risks?|equipment|assets?|chillers?|generators?|pumps?|elevators?|lifts?|"
    r"boilers?|replacement|useful life)\b",
    re.IGNORECASE)


def records_alongside(message: str | None) -> bool:
    """Whether the records agent should run alongside the specialist chosen for this question.

    The bank's phrasings (_RECORDS_ALONGSIDE), or - 11 Dec 2026, "whatever is asked" - a question that
    names one of the sample buildings on a topic a page engine owns: "When does the chiller's inspection
    expire at Harbor Hospital?" went to compliance alone, whose register holds no chiller certificate.
    A question that names no building, or another one, is answered by its engine as asked."""
    text = message or ""
    if not text:
        return False
    if _RECORDS_ALONGSIDE.search(text):
        return True
    return bool(_SAMPLE_BUILDING.search(text) and _SHARED_TOPIC.search(text))


def phase2_scores(message: str) -> dict:
    """Each engine's keyword score for this message. Empty when nothing matched."""
    msg = _normalize(message)
    if not msg:
        return {}
    scores: dict = {}
    for agent, keywords in PHASE2_INTENT_BY_AGENT.items():
        total = 0.0
        for kw in keywords:
            needle = _normalize(kw)
            if needle and needle in msg:
                total += 1.0 + 0.25 * max(0, len(needle.split()) - 1)
        if total:
            scores[agent] = total
    if WO_CODE.search(msg):
        scores["wo_engine"] = scores.get("wo_engine", 0.0) + WO_CODE_WEIGHT
    return scores


def certain_engine(message: str) -> "Phase2AgentId | None":
    """The engine the words plainly name, or None when the question is open.

    Certain means one engine's keywords beat every other by CERTAIN_MARGIN: the question says
    "work order" and "SLA breach", not "how are things". A question with no keywords at all, or
    two engines close together, is not certain and nothing here overrides a reading of it.
    """
    if names_property_records(message):
        return None
    scores = phase2_scores(message)
    if not scores:
        return None
    ranked = sorted(scores.items(), key=lambda kv: kv[1], reverse=True)
    if len(ranked) == 1:
        return ranked[0][0] if ranked[0][1] >= CERTAIN_MARGIN else None
    return ranked[0][0] if ranked[0][1] - ranked[1][1] >= CERTAIN_MARGIN else None


def match_phase2_agent(message: str) -> Phase2AgentId | None:
    """
    Return the best Phase 2 agent for a user message by keyword hit count.
    Prefer longer / multi-word phrases (scored higher). Tie-break: C < B < A
    only when counts equal — actually prefer highest score; ties return first
    of energy, contract, compliance in that check order so energy EPC can win
    over generic certificate when both fire... 

    Order of evaluation for ties: compliance, contract_performance, energy —
    but we score by number of distinct keyword hits weighted by phrase length.
    """
    msg = _normalize(message)
    if not msg:
        return None

    scores: dict[Phase2AgentId, float] = {
        "compliance": 0.0,
        "contract_performance": 0.0,
        "energy_intelligence": 0.0,
        "wo_engine": 0.0,
    }
    for agent, keywords in PHASE2_INTENT_BY_AGENT.items():
        for kw in keywords:
            needle = _normalize(kw)
            if needle and needle in msg:
                # Multi-word / longer phrases weigh more
                scores[agent] += 1.0 + 0.25 * max(0, len(needle.split()) - 1)
    if WO_CODE.search(msg):
        scores["wo_engine"] += WO_CODE_WEIGHT

    best_agent: Phase2AgentId | None = None
    best_score = 0.0
    # Prefer more specific agents on ties: energy > contract > compliance
    # when scores equal (EPC/energy vs compliance certificate ambiguity).
    # wo_engine last: it wins only with a strictly higher score.
    for agent in ("energy_intelligence", "contract_performance", "compliance", "wo_engine"):
        if scores[agent] > best_score:  # type: ignore[index]
            best_score = scores[agent]  # type: ignore[index]
            best_agent = agent  # type: ignore[assignment]
    return best_agent if best_score > 0 else None


# Pipeline / tool-name signals from single-door Feature A/B extracts
_COMPLIANCE_TOOL_HINTS = frozenset(
    {
        "extract_compliance_certificate",
        "upsert_compliance_certificate",
        "run_compliance_scan",
        "list_building_certificates",
        "list_vendor_accreditations",
        "verify_accreditation_now",
        "list_compliance_approvals",
        "decide_compliance_approval",
    }
)
_CONTRACT_TOOL_HINTS = frozenset(
    {
        "extract_contract_from_document",
        "extract_and_verify_invoice",
        "ingest_contract_parameters",
        "confirm_contract_parameters",
        "score_vendor_work_orders",
        "generate_vendor_scorecard",
        "verify_vendor_invoice",
        "list_contract_approvals",
        "decide_contract_approval",
    }
)
_ENERGY_TOOL_HINTS = frozenset(
    {
        "upsert_energy_meter",
        "pull_smart_meter_readings",
        "ingest_meter_readings",
        "compute_site_eui",
        "scan_energy_anomalies",
        "compute_building_rating",
        "get_ratings_position",
        "scan_chiller_efficiency",
        "generate_monthly_energy_report",
        "list_energy_approvals",
        "decide_energy_approval",
    }
)


def engines_from_tool_calls(tool_calls: list[dict] | None) -> list[Phase2AgentId]:
    """Map single-door / prior tool names to Phase 2 engines (order preserved)."""
    found: list[Phase2AgentId] = []
    seen: set[Phase2AgentId] = set()
    for tc in tool_calls or []:
        name = str((tc or {}).get("tool") or "").strip()
        if not name:
            continue
        engine: Phase2AgentId | None = None
        if name in _COMPLIANCE_TOOL_HINTS or name.startswith("extract_compliance"):
            engine = "compliance"
        elif name in _CONTRACT_TOOL_HINTS:
            engine = "contract_performance"
        elif name in _ENERGY_TOOL_HINTS or name.startswith("energy_"):
            engine = "energy_intelligence"
        if engine and engine not in seen:
            seen.add(engine)
            found.append(engine)
    return found


def resolve_phase2_engine(
    *,
    user_message: str | None = None,
    context_note: str | None = None,
    filenames: list[str] | None = None,
    tool_calls: list[dict] | None = None,
    detected_engines: list[Phase2AgentId] | None = None,
) -> Phase2AgentId | None:
    """
    Pick exactly one Phase 2 engine from extraction outcomes + user text.

    Priority:
      1. Explicit detected_engines from single-door (Feature A/B classifiers)
      2. Tool-call hints from the pipeline (extract_compliance_*, Feature B tools)
      3. Keyword match on message + filenames + context_note

    When multiple engines appear in (1)/(2), prefer the first explicit detection.
    Returns None when no Phase 2 engine should own the turn (use core orchestrator).
    """
    if detected_engines:
        return detected_engines[0]

    from_tools = engines_from_tool_calls(tool_calls)
    if from_tools:
        return from_tools[0]

    # The owner's property records are no engine's (see _PROPERTY_RECORDS). Only the question is
    # read for this: the page the user is on may mention tenants without the question being about them.
    if names_property_records(user_message):
        return None

    blob_parts = [
        user_message or "",
        context_note or "",
        " ".join(filenames or []),
    ]
    return match_phase2_agent(" ".join(blob_parts))
