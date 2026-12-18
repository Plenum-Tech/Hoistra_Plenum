"""
BE3 — DeepAgent orchestrator.
Wraps a LangGraph ReAct agent over all 54 CAFM tools with the CAFM system prompt.

Tool breakdown:
  Meta (6)        : write_todos, task, write_file, read_file, memory_set, memory_get
  UDR (13)        : get_schema, lookup_user, query_table, udr_agent_query,
                    udr_list_tables, udr_describe_table, find_tables, table_card, udr_read_records, udr_get_record,
                    udr_search_records, udr_create_record, udr_update_record,
                    udr_delete_record, udr_execute_select
  WO Engine (22)  : 5 dynamic approval + 4 intelligent pipeline + 8 CRUD + 5 reference lookups
  Migration (8)   : start_migration, run_migration,
                    submit_pre_semantic, submit_field_mapping, submit_hierarchy,
                    get_migration_status, get_migration_mappings, list_migrations
  Fiix (10)       : get_fiix_setup_status, configure_fiix_credentials, test_fiix_connection,
                    fetch_fiix_schema, start_fiix_schema_mapping, get_schema_mapping_status,
                    continue_schema_mapping_gate, start_fiix_ingestion, get_fiix_ingestion_status,
                    list_fiix_ingestion_jobs
  Doc RAG (6)     : index_document, query_docs, semantic_search, extract_text,
                    get_document_metadata, delete_document
  Compliance Engine + Contract + Energy (flattened; legacy compliance via task())

Migration flow (mirrors frontend UI):
  run_migration() drives the pipeline automatically — auto-advances step_paused nodes,
  auto-confirms the write gate, and returns only when a user-decision gate fires.
  No LangGraph interrupt() gates in migration tools — the orchestrator handles HITL
  naturally through conversation (gate payload shown to user → user decides → submit_*).
"""
from __future__ import annotations

import asyncio
import json
import time
import re
import uuid
from collections.abc import AsyncGenerator
from datetime import date
from typing import Any

import structlog
from langchain_core.messages import HumanMessage, SystemMessage
from langchain_core.messages.utils import count_tokens_approximately, trim_messages
from langgraph.errors import GraphInterrupt
from langgraph.prebuilt import create_react_agent
from langgraph.types import Command

from ..config import (
    DEFAULT_COMPLIANCE_SUMMARY_MODEL,
    DEFAULT_CONTRACT_ANALYST_MODEL,
    settings,
)
from ..llm_factory import create_chat_model, friendly_openai_error, token_limit_kwargs
from ..http_client import turn_catalogue_via_task as _turn_catalogue_via_task
from ..http_client import turn_records_alongside as _turn_records_alongside
from ..http_client import turn_page_engines as _turn_page_engines
from contextvars import ContextVar as _ContextVar

#: The answer this turn follows, when it is a follow-up: the final answer step may quote its figures
#: (agents/final_answer.py). Set where the conversation step reads it, seen by the engine task.
_turn_previous: _ContextVar[str | None] = _ContextVar("orchestrator_turn_previous", default=None)
#: The scope bar's setting in words ("portfolio nnn, building ABC"), when the user set one: the chat
#: sends it in the turn's context (frontend logic/scope.js scopeForChat). The final answer step names
#: it, and the answer check reads it as part of the request (15 Dec 2026).
_turn_bar_scope: _ContextVar[str] = _ContextVar("orchestrator_turn_bar_scope", default="")
_BAR_SCOPE = re.compile(r"The user has set a scope on the scope bar: (.+?)\. Answer only for that scope", re.S)


def _bar_scope_of(extra_context: str | None) -> str:
    """The scope bar's setting named in the turn's context, or "" when none is set."""
    m = _BAR_SCOPE.search(extra_context or "")
    return " ".join(m.group(1).split()) if m else ""


def _thinking_off(model: str) -> dict[str, str] | None:
    """The `thinking` setting that turns thinking off on this model, or None where it cannot be
    turned off (Claude Opus 5.5, Fable, Mythos: lower effort is the only lever). Claude Sonnet 5.5
    spells it `between_tools` (effort `high` or below - the retry asks at `low`); the earlier models
    take `disabled`."""
    m = (model or "").lower()
    if "opus-5-5" in m or "fable" in m or "mythos" in m:
        return None
    if "sonnet-5-5" in m:
        return {"type": "between_tools"}
    return {"type": "disabled"}


def _with_bar_scope(user_message: str) -> str:
    """The request as the answer check reads it: with the scope bar's setting, which narrowed every
    read, so an answer that names that scope is not marked unsupported for it."""
    bar = _turn_bar_scope.get()
    return f"{user_message}\n\n(Scope bar: every read was narrowed to {bar}.)" if bar else user_message
from .compliance_engine_agent import COMPLIANCE_ENGINE_TOOLS
from .property_reports import PROPERTY_REPORT_TOOLS  # one named report tool per property-records section
from .compliance_offers import offers_for_missing_type, offers_for_row
from .contract_performance_agent import CONTRACT_PERFORMANCE_TOOLS
from .energy_intelligence_agent import (
    ENERGY_INTELLIGENCE_TOOLS,
    # Not an energy tool. "Which documents are filed against this building" is asked of
    # any building in any conversation, and Phase 2 engine tools are bound only once
    # content has selected that engine — so while it sat on the energy list a documents
    # question never reached it and fell through to semantic search, which finds
    # documents whose TEXT mentions a building rather than the ones filed against it.
    list_building_documents,
)
from .doc_rag_agent import (
    delete_document,
    extract_text,
    get_document_metadata,
    index_document,
    list_doc_rag_db_tables,
    list_row_index_tables,
    match_document_to_rows,
    query_docs,
    semantic_search,
)
from .meta_tools import (
    answer_delta_event,
    init_meta_tools,
    memory_get,
    memory_set,
    read_file,
    run_phase2_engine_verbose,
    select_skill,
    set_session_context,
    task,
    write_file,
    write_todos,
)
from .migration_agent import (
    start_migration,
    run_migration,
    submit_pre_semantic,
    submit_field_mapping,
    submit_hierarchy,
    get_migration_status,
    get_migration_mappings,
    list_migrations,
)
from .schema_mapper_agent import continue_schema_mapping_gate
from .fiix_agent import (
    configure_fiix_credentials,
    fetch_fiix_schema,
    get_fiix_ingestion_status,
    get_fiix_setup_status,
    get_schema_mapping_status,
    list_fiix_ingestion_jobs,
    start_fiix_ingestion,
    start_fiix_schema_mapping,
    test_fiix_connection,
)
from .fiix_credential_parse import (
    fiix_setup_status_snapshot,
    merge_fiix_credentials_from_message,
    message_looks_like_fiix_credentials,
)
from .ingest_batch_agent import get_ingest_batch_status, list_session_ingest_batches
from .connector_tools import list_available_source_connectors, test_source_connector_connection
from .udr_hybrid_tools import (
    retrieve_workspace_corpus_summary,
    retrieve_vector_evidence,
    resolve_cross_source_links,
    answer_with_graph_context,
)
from .udr_response_evaluator import evaluate_udr_response, has_udr_tool_calls
from ..services import chat_memories, chat_threads
from . import cert_checks, cert_expiry, page_access, planner, spaces, thread_scope, trace
from . import final_answer as final_step  # the module; `final_answer` is a local name in the loop
from . import evidence as answer_evidence
from . import plan_scope
from .session_workspace import (
    last_working_tool,
    ROUTE_UDR_INGEST,
    ROUTE_UDR_MAP,
    ROUTE_WO_CLARIFY,
    ROUTE_WO_INTAKE,
    ROUTE_GENERAL,
    attach_route_to_result,
    workflow_stream_completion_payload,
    resolve_route_intent,
    default_session_state,
    get_session_state,
    mark_documents_ingested,
    record_fiix_ingestion_started,
    ROUTE_FIIX_SYNC,
    build_session_runtime_context,
    record_conversation_turn,
    clear_pending_fiix_confirm,
    clear_pending_schema_gate_confirm,
    fiix_credentials_configured,
    resolve_active_schema_mapping_id,
    set_pending_fiix_confirm,
    set_pending_schema_gate_confirm,
    workspace_has_ingestion,
    workspace_snapshot,
    work_request_confidence_band,
    append_pending_batch,
)
from .phase2_intents import Phase2AgentId, names_property_records, records_alongside, resolve_phase2_engine
from .agent_router import as_phase2_engine, is_support_session, select_agent
from .compliance_facts import compute_pack_facts
from .compliance_router import compliance_skill_path_enabled
from . import activity_log
from . import contract_answer
from . import llm_cost
from . import openui_view
from . import answer_presenter
from . import lenient_json
from .skills import fm_lens, prompt_doc
from .context_budget import compact_context, make_hook as make_context_hook
from .tool_call_repair import with_stopped_calls_answered
from . import register_digest
from ..services import skill_overlays
from .migration_chooser import CHOICES as MIGRATION_CHOICES, CHOOSER_REPLY, is_bare_migration_request
from . import domain_chooser
from .system_prompt import build_system_prompt
from .udr_agent import (
    get_schema,
    lookup_user,
    query_table,
    find_asset,
    find_location,
    get_asset_documents,
    udr_agent_query,
    udr_list_tables,
    udr_describe_table, find_tables, table_card,
    udr_read_records,
    udr_get_record,
    udr_search_records,
    udr_create_record,
    udr_update_record,
    udr_delete_record,
    udr_execute_select,
)
from .wo_engine_agent import (
    # Dynamic approval (5)
    suggest_approval_chain,
    request_approval_chain,
    send_approval_request_email,
    get_approval_chain,
    customize_approval_chain,
    respond_to_approval_step,
    # Intelligent pipeline (4)
    prepare_intelligent_work_order,
    confirm_intelligent_work_order_creation,
    create_intelligent_work_order,
    trigger_ppm_work_order,
    process_email_work_order,
    # CRUD + lifecycle (8)
    create_work_order,
    get_work_order,
    update_work_order,
    list_work_orders,
    transition_work_order,
    approve_work_order,
    close_work_order,
    get_work_order_history,
    get_work_order_status_track,
    # Reference lookups (5)
    search_assets,
    get_asset_details,
    search_locations,
    find_ppm_schedules,
    # Maintenance page (4)
    get_maintenance_overview,
    list_maintenance_decisions,
    get_inspection_intelligence,
    get_ppm_contracts,
    get_dashboard_stats,
    MAINTENANCE_READ_TOOLS,
)

log = structlog.get_logger(__name__)

#: A question that names work orders - "work order(s)", "work-order", PPMs, a WO code. The compliance
#: shortcut, which answers before any routing, stands down for it (2 Nov 2026: "which work orders
#: are linked to lapsed certificates" was answered from the certificate register alone).
_NAMES_WORK_ORDERS = re.compile(r"\bwork[\s_-]?orders?\b|\bppms?\b|\bwo[-_ ]?\d{3,}\b", re.IGNORECASE)

#: How long a compliance answer waits for what its certificates reach (assets, their maintenance and
#: energy) before it goes on without it. A warm read of 224 certificates took 11 s; a cold one built
#: the ontology first and took 15 minutes (2 Nov 2026).
CERTIFICATE_REACH_TIMEOUT_S = 30.0

# Re-export for backward compatibility (tests, workers)
_SESSION_UDR_STATE = {}  # unused; state in session_workspace


def _default_session_state() -> dict[str, Any]:
    return default_session_state()


_AFFIRMATIVE_TOKENS = {
    "yes",
    "y",
    "ok",
    "okay",
    "sure",
    "proceed",
    "go ahead",
    "create it",
    "confirm",
    "continue",
    "yes continue",
}
_NEGATIVE_TOKENS = {
    "no",
    "n",
    "nope",
    "cancel",
    "stop",
    "not now",
    "don't",
    "dont",
}

ALL_TOOLS = [
    # Meta-capabilities (7)
    write_todos,
    select_skill,
    task,
    write_file,
    read_file,
    memory_set,
    memory_get,
    # UDR (11+)
    get_schema,
    lookup_user,
    query_table,
    find_asset,
    find_location,
    get_asset_documents,
    list_building_documents,
    udr_agent_query,
    udr_list_tables,
    udr_describe_table, find_tables, table_card,
    udr_read_records,
    udr_get_record,
    udr_search_records,
    udr_create_record,
    udr_update_record,
    udr_delete_record,
    udr_execute_select,
    # WO Engine — intelligent pipeline (4) — prepare before create
    prepare_intelligent_work_order,
    confirm_intelligent_work_order_creation,
    create_intelligent_work_order,
    trigger_ppm_work_order,
    process_email_work_order,
    # WO Engine — CRUD + lifecycle (8)
    create_work_order,
    # WO Engine — dynamic approval (5)
    suggest_approval_chain,
    request_approval_chain,
    send_approval_request_email,
    get_approval_chain,
    customize_approval_chain,
    respond_to_approval_step,
    get_work_order,
    update_work_order,
    list_work_orders,
    transition_work_order,
    approve_work_order,
    close_work_order,
    get_work_order_history,
    get_work_order_status_track,
    # WO Engine — reference lookups (5)
    search_assets,
    get_asset_details,
    search_locations,
    find_ppm_schedules,
    get_dashboard_stats,
    # WO Engine — the Maintenance page (4)
    get_maintenance_overview,
    list_maintenance_decisions,
    get_inspection_intelligence,
    get_ppm_contracts,
    # Migration (8)
    start_migration,
    run_migration,
    submit_pre_semantic,
    submit_field_mapping,
    submit_hierarchy,
    get_migration_status,
    get_migration_mappings,
    list_migrations,
    # Fiix CMMS live schema + sync (10)
    get_fiix_setup_status,
    configure_fiix_credentials,
    test_fiix_connection,
    fetch_fiix_schema,
    start_fiix_schema_mapping,
    get_schema_mapping_status,
    continue_schema_mapping_gate,
    start_fiix_ingestion,
    get_fiix_ingestion_status,
    list_fiix_ingestion_jobs,
    # Bulk ingest (2)
    get_ingest_batch_status,
    list_session_ingest_batches,
    # Hybrid UDR (4)
    retrieve_workspace_corpus_summary,
    retrieve_vector_evidence,
    resolve_cross_source_links,
    answer_with_graph_context,
    # Source connectors (2)
    list_available_source_connectors,
    test_source_connector_connection,
    # Doc RAG (9)
    index_document,
    query_docs,
    semantic_search,
    extract_text,
    get_document_metadata,
    delete_document,
    list_row_index_tables,
    list_doc_rag_db_tables,
    match_document_to_rows,
]

# Phase 2 engines are NOT on the main ReAct tool list.
# After single-door extraction (or intent keywords), the orchestrator invokes
# ONLY the matching engine via run_phase2_engine / task() — keeps OpenAI ≤128
# and avoids cross-engine tool noise.
PHASE2_ENGINE_TOOLS: dict[str, list] = {
    "compliance": list(COMPLIANCE_ENGINE_TOOLS),
    "contract_performance": list(CONTRACT_PERFORMANCE_TOOLS),
    "energy_intelligence": list(ENERGY_INTELLIGENCE_TOOLS),
    # The Maintenance page's questions, answered directly rather than through the general
    # loop. READ tools only: the engines run without a checkpointer, so a create or approve
    # reaching one would die on its first interrupt. Anything with a verb in it goes the long
    # way round, where the work-order intake keeps its gates — see _decide_dispatch.
    "wo_engine": list(MAINTENANCE_READ_TOOLS),
}

# Catalog for GET /tools (discovery) — includes Phase 2 engines even though
# they are bound only when content selects that engine.
TOOL_CATALOG = [
    *ALL_TOOLS,
    *COMPLIANCE_ENGINE_TOOLS,
    *CONTRACT_PERFORMANCE_TOOLS,
    *ENERGY_INTELLIGENCE_TOOLS,
    # Bound to the records sub-agent only (agents/meta_tools.py), like the engines above.
    *PROPERTY_REPORT_TOOLS,
]

# Every tool refuses to run for a caller whose pages do not own it (agents/page_access.py).
# The lists are also filtered where they are bound; this is the layer on the tool itself, for
# any path that reaches one without going through a bound list.
page_access.guard_tools([*ALL_TOOLS, *[t for _tools in PHASE2_ENGINE_TOOLS.values() for t in _tools],
                         *PROPERTY_REPORT_TOOLS])

# OpenAI Chat Completions rejects tool arrays longer than 128.
_OPENAI_MAX_TOOLS = 128
if len(ALL_TOOLS) > _OPENAI_MAX_TOOLS:
    raise RuntimeError(
        f"DeepAgent ALL_TOOLS has {len(ALL_TOOLS)} tools; OpenAI max is "
        f"{_OPENAI_MAX_TOOLS}. Move domain tools behind task() subagents or "
        f"trim the registry before create_react_agent."
    )

# Maps every tool name to its agent domain — used for agent_switch streaming events.
_TOOL_DOMAIN: dict[str, str] = {
    # Meta (7)
    "write_todos": "meta", "select_skill": "meta", "task": "meta", "write_file": "meta",
    "read_file": "meta", "memory_set": "meta", "memory_get": "meta",
    # UDR (11+)
    "get_schema": "udr", "lookup_user": "udr", "query_table": "udr",
    "find_tables": "udr", "table_card": "udr", "replacement_candidates": "wo_engine",
    "work_order_turnaround": "wo_engine", "ppm_schedule": "wo_engine", "warranty_schedule": "wo_engine",
    "find_asset": "udr", "find_location": "udr",
    "get_asset_documents": "udr",
    "list_building_documents": "udr",
    "udr_agent_query": "udr",
    "udr_list_tables": "udr",
    "udr_describe_table": "udr",
    "udr_read_records": "udr",
    "udr_get_record": "udr",
    "udr_search_records": "udr",
    "udr_create_record": "udr",
    "udr_update_record": "udr",
    "udr_delete_record": "udr",
    "udr_execute_select": "udr",
    **{_t.name: "udr" for _t in PROPERTY_REPORT_TOOLS},
    # WO Engine — dynamic approval (6)
    "suggest_approval_chain": "wo_engine",
    "request_approval_chain": "wo_engine",
    "send_approval_request_email": "wo_engine",
    "get_approval_chain": "wo_engine",
    "customize_approval_chain": "wo_engine",
    "respond_to_approval_step": "wo_engine",
    # WO Engine — intelligent pipeline (3)
    "prepare_intelligent_work_order": "wo_engine",
    "confirm_intelligent_work_order_creation": "wo_engine",
    "create_intelligent_work_order": "wo_engine",
    "trigger_ppm_work_order": "wo_engine",
    "process_email_work_order": "wo_engine",
    # WO Engine — CRUD + lifecycle (8)
    "create_work_order": "wo_engine", "get_work_order": "wo_engine",
    "update_work_order": "wo_engine", "list_work_orders": "wo_engine",
    "transition_work_order": "wo_engine", "approve_work_order": "wo_engine",
    "close_work_order": "wo_engine", "get_work_order_history": "wo_engine",
    "get_work_order_status_track": "wo_engine",
    # WO Engine — reference lookups (5)
    "search_assets": "wo_engine", "get_asset_details": "wo_engine",
    "search_locations": "wo_engine", "find_ppm_schedules": "wo_engine",
    "get_dashboard_stats": "wo_engine",
    # WO Engine — the Maintenance page (4)
    "get_maintenance_overview": "wo_engine", "list_maintenance_decisions": "wo_engine",
    "get_inspection_intelligence": "wo_engine", "get_ppm_contracts": "wo_engine",
    # Migration (8)
    "start_migration": "migration", "run_migration": "migration",
    "submit_pre_semantic": "migration", "submit_field_mapping": "migration",
    "submit_hierarchy": "migration", "get_migration_status": "migration",
    "get_migration_mappings": "migration", "list_migrations": "migration",
    # Fiix (9)
    "get_fiix_setup_status": "fiix",
    "configure_fiix_credentials": "fiix",
    "test_fiix_connection": "fiix",
    "fetch_fiix_schema": "fiix",
    "start_fiix_schema_mapping": "fiix",
    "get_schema_mapping_status": "fiix",
    "continue_schema_mapping_gate": "fiix",
    "start_fiix_ingestion": "fiix",
    "get_fiix_ingestion_status": "fiix",
    "list_fiix_ingestion_jobs": "fiix",
    # Bulk ingest (2)
    "get_ingest_batch_status": "ingest_batch",
    "list_session_ingest_batches": "ingest_batch",
    "retrieve_workspace_corpus_summary": "udr",
    "retrieve_vector_evidence": "udr",
    "resolve_cross_source_links": "udr",
    "answer_with_graph_context": "udr",
    "list_available_source_connectors": "connector",
    "test_source_connector_connection": "connector",
    # Doc RAG (10)
    "index_document": "doc_rag", "query_docs": "doc_rag",
    "semantic_search": "doc_rag", "extract_text": "doc_rag",
    "get_document_metadata": "doc_rag", "delete_document": "doc_rag",
    "list_row_index_tables": "doc_rag", "list_doc_rag_db_tables": "doc_rag",
    "match_document_to_rows": "doc_rag",
    # Compliance — legacy (2)
    "check_requirements": "compliance", "generate_compliance_report": "compliance",
    # Compliance Engine A1–A5 (11)
    "run_compliance_scan": "compliance",
    "list_building_certificates": "compliance",
    "get_mees_summary": "compliance",
    "record_regulatory_filing": "compliance",
    "list_regulatory_filings": "compliance",
    "building_public_records": "compliance",
    "list_vendor_accreditations": "compliance",
    "upsert_compliance_certificate": "compliance",
    "set_remedial_status": "compliance",
    "get_compliance_saved_space_summary": "compliance",
    "list_country_pack": "compliance",
    "seed_uk_country_pack": "compliance",
    "list_verification_registers": "compliance",
    "verify_accreditation_now": "compliance",
    "check_vendor_registration_compliance": "compliance",
    "run_document_forensics": "compliance",
    "list_compliance_approvals": "compliance",
    "decide_compliance_approval": "compliance",
    # Contract Performance B1–B3 (14)
    "ingest_contract_parameters": "contract_performance",
    "extract_contract_from_document": "contract_performance",
    "update_contract_parameters": "contract_performance",
    "confirm_contract_parameters": "contract_performance",
    "propose_asset_criticality": "contract_performance",
    "propose_asset_criticality_from_udr": "contract_performance",
    "approve_asset_criticality": "contract_performance",
    "score_vendor_work_orders": "contract_performance",
    "generate_vendor_scorecard": "contract_performance",
    "list_vendor_scorecards": "contract_performance",
    "get_score_weights": "contract_performance",
    "update_score_weights": "contract_performance",
    "verify_vendor_invoice": "contract_performance",
    "extract_and_verify_invoice": "contract_performance",
    "decide_invoice_line": "contract_performance",
    "list_contract_approvals": "contract_performance",
    "decide_contract_approval": "contract_performance",
    # Energy Intelligence C (15)
    "upsert_energy_meter": "energy_intelligence",
    "pull_smart_meter_readings": "energy_intelligence",
    "ingest_meter_readings": "energy_intelligence",
    "process_meter_gap_retries": "energy_intelligence",
    "upsert_building_energy_profile": "energy_intelligence",
    "compute_site_eui": "energy_intelligence",
    "list_tm46_benchmarks": "energy_intelligence",
    "deduce_asset_condition": "energy_intelligence",
    "deduce_condition_from_inspection_vectors": "energy_intelligence",
    "cross_ref_condition_consumption": "energy_intelligence",
    "log_site_occupancy_change": "energy_intelligence",
    "scan_energy_anomalies": "energy_intelligence",
    "compute_building_rating": "energy_intelligence",
    "get_ratings_position": "energy_intelligence",
    "record_chiller_design": "energy_intelligence",
    "ingest_chiller_readings": "energy_intelligence",
    "scan_chiller_efficiency": "energy_intelligence",
    "ingest_degree_days": "energy_intelligence",
    "ingest_bms_trends": "energy_intelligence",
    "list_energy_anomalies": "energy_intelligence",
    "act_on_energy_anomaly": "energy_intelligence",
    "generate_monthly_energy_report": "energy_intelligence",
    "get_energy_saved_space_summary": "energy_intelligence",
    "list_energy_approvals": "energy_intelligence",
    "decide_energy_approval": "energy_intelligence",
}


def _extract_interrupt(result: dict[str, Any]) -> dict | None:
    """Return the first interrupt payload if the graph paused, else None."""
    interrupts = result.get("__interrupt__", ())
    if interrupts:
        iv = interrupts[0]
        return iv.value if hasattr(iv, "value") else iv
    return None


def _extract_tool_calls(messages: list) -> list[dict[str, Any]]:
    """Extract the tool call trace from LangGraph message history.

    Paired by tool_call_id, because the orchestrator fires tools in parallel and the id is
    the only thing that says which answer belongs to which call.

    The previous version attached each result to ``tool_calls[-1]``. With one call in flight
    that is the right entry by luck; with two it is not. Both entries were appended with no
    output, the first result back was written onto the LAST entry, and the second was
    dropped because that entry already had one. The faster agent's answer was therefore
    filed under the slower agent's name and the faster agent showed null — which is why it
    always looked like energy_intelligence failing, at 5s against udr's 18s, when in fact
    its answer was sitting in udr's row.

    A missing output reads as "this source said nothing". A misattributed one reads as "this
    source said that", and nothing downstream can tell the difference.
    """
    outputs: dict[str, Any] = {}
    for msg in messages:
        is_tool = (
            getattr(msg, "type", "") == "tool" or msg.__class__.__name__ == "ToolMessage"
        )
        tcid = getattr(msg, "tool_call_id", None)
        if is_tool and tcid is not None:
            outputs[str(tcid)] = getattr(msg, "content", None)

    tool_calls: list[dict[str, Any]] = []
    for msg in messages:
        for tc in (getattr(msg, "tool_calls", None) or []):
            get = tc.get if isinstance(tc, dict) else lambda k, d=None: getattr(tc, k, d)
            entry: dict[str, Any] = {
                "tool": get("name"),
                "input": get("args", {}) or {},
            }
            tcid = get("id")
            # Only when the result is actually known. A call still in flight, or one whose
            # ToolMessage never arrived, leaves the key absent rather than claiming null —
            # "no answer yet" and "answered with nothing" are different facts.
            if tcid is not None and str(tcid) in outputs:
                entry["output"] = outputs[str(tcid)]
            tool_calls.append(entry)
    return tool_calls


def _extract_answer(messages: list) -> str:
    for msg in reversed(messages):
        if (
            hasattr(msg, "content")
            and isinstance(msg.content, str)
            and not getattr(msg, "tool_calls", None)
        ):
            return msg.content
    return ""


def _latest_user_message(input_: Any) -> str:
    if not isinstance(input_, dict):
        return ""
    messages = input_.get("messages")
    if not isinstance(messages, list):
        return ""
    for message in reversed(messages):
        if isinstance(message, HumanMessage) and isinstance(message.content, str):
            return message.content
    return ""


def _register_digest_on() -> bool:
    """The analyst reads the register digested (agents/register_digest.py) unless it is switched
    off, or a Skill lab reference replay (context mode "trim") asks for the old pipeline whole."""
    from .context_budget import MODE
    if MODE.get() == "trim":
        return False
    return bool(getattr(settings, "compliance_register_digest", True))


def _trim_history_hook(state: dict[str, Any]) -> dict[str, Any]:
    """pre_model_hook: cap the message window fed to the LLM on every ReAct step.

    A long stateful session (or a single turn with many large tool results) can
    push the running message list past the model's context window (gpt-4o-mini =
    128k), which surfaces as `context_length_exceeded`. We trim the OLDEST
    messages, always keeping the system prompt and the most recent turns.

    Returning `llm_input_messages` trims only what is SENT to the model for this
    step — the full history stays persisted in the checkpointer, so nothing is
    permanently lost and later turns still see prior context (up to the budget).

    `start_on="human"` guarantees the window begins on a HumanMessage, so an
    AIMessage tool-call is never left orphaned from (or without) its ToolMessage
    result — which OpenAI would otherwise reject.
    """
    messages = state.get("messages") or []
    if not messages:
        return {}
    try:
        trimmed = trim_messages(
            messages,
            strategy="last",
            token_counter=count_tokens_approximately,
            max_tokens=settings.orchestrator_history_max_tokens,
            start_on="human",
            end_on=("human", "tool", "ai"),
            include_system=True,
            allow_partial=False,
        )
    except Exception:  # never let trimming break a turn — fall back to full history
        return {}
    if trimmed and len(trimmed) < len(messages):
        log.info(
            "orchestrator.history.trimmed",
            kept=len(trimmed),
            dropped=len(messages) - len(trimmed),
            budget_tokens=settings.orchestrator_history_max_tokens,
        )
        return {"llm_input_messages": trimmed}
    return {}


class _ZoneStreamer:
    """Incremental reader of a streamed top-level JSON object, zone by zone.

    Feed it text deltas; it returns ``(key, value, final)`` tuples. A zone is ``final`` when
    its value has closed. Before that, two kinds of partial are emitted so the UI can paint
    while the model is still writing: a text zone (the narrative) as a growing string every
    few dozen characters, and an array zone as a growing list each time one element closes.
    Every character is read once — the previous implementation re-scanned the open zone on
    every delta, which for a large ``groups`` array cost minutes on the event loop.

    Emission is serialisation only. Which zones exist and what goes in them is the model's.
    """

    _TEXT_EVERY = 40

    def __init__(self, keys: set[str], text_zones: set[str] | None = None) -> None:
        self.keys = keys
        self.text_zones = text_zones if text_zones is not None else {"narrative"}
        self.buf = ""
        self.pos = 0
        self.stage = "root"  # root | key | keystr | colon | value_start | value | after | end
        self.key_start = 0
        self.cur_key: str | None = None
        self.val_start = 0
        self.val_kind = ""  # str | arr | obj | scalar
        self.depth = 0
        self.in_str = False
        self.esc = False
        self._last_text_len = 0
        self._last_partial_len = -1
        self.done: set[str] = set()

    # -- helpers -------------------------------------------------------------------------
    def _emit_final(self, out: list, end: int) -> None:
        text = self.buf[self.val_start:end]
        unparsed = object()  # distinct from a legitimate JSON null
        try:
            value = json.loads(text)
        except Exception:  # noqa: BLE001 — a zone we cannot parse is not emitted
            value = unparsed
        if self.cur_key in self.keys and value is not unparsed:
            out.append((self.cur_key, value, True))
            self.done.add(self.cur_key)
        self.stage = "after"
        self._last_text_len = 0
        self._last_partial_len = -1

    def _emit_partial_array(self, out: list) -> None:
        text = self.buf[self.val_start : self.pos].rstrip()
        if text.endswith(","):
            text = text[:-1]
        try:
            value = json.loads(text + "]")
        except Exception:  # noqa: BLE001 — element not actually closed yet
            return
        if len(value) == self._last_partial_len or not value:
            return
        self._last_partial_len = len(value)
        if self.cur_key in self.keys:
            out.append((self.cur_key, value, False))

    def _emit_partial_text(self, out: list) -> None:
        raw = self.buf[self.val_start + 1 : self.pos]
        if raw.endswith(chr(92)):
            raw = raw[:-1]
        try:
            value = json.loads('"' + raw + '"')
        except Exception:  # noqa: BLE001 — cut inside an escape; wait for more
            return
        self._last_text_len = len(raw)
        if self.cur_key in self.keys:
            out.append((self.cur_key, value, False))

    # -- feed ------------------------------------------------------------------------------
    def feed(self, delta: str) -> list[tuple[str, Any, bool]]:
        out: list[tuple[str, Any, bool]] = []
        self.buf += delta
        n = len(self.buf)
        while self.pos < n:
            ch = self.buf[self.pos]
            self.pos += 1
            st = self.stage
            if st == "root":
                if ch == "{":
                    self.stage = "key"
            elif st == "key":
                if ch == '"':
                    self.key_start = self.pos
                    self.esc = False
                    self.stage = "keystr"
                elif ch == "}":
                    self.stage = "end"
            elif st == "keystr":
                if self.esc:
                    self.esc = False
                elif ch == chr(92):
                    self.esc = True
                elif ch == '"':
                    try:
                        self.cur_key = json.loads('"' + self.buf[self.key_start : self.pos - 1] + '"')
                    except Exception:  # noqa: BLE001
                        self.cur_key = self.buf[self.key_start : self.pos - 1]
                    self.stage = "colon"
            elif st == "colon":
                if ch == ":":
                    self.stage = "value_start"
            elif st == "value_start":
                if ch in " \t\r\n":
                    continue
                self.val_start = self.pos - 1
                self.in_str = False
                self.esc = False
                self._last_text_len = 0
                self._last_partial_len = -1
                if ch == '"':
                    self.val_kind = "str"
                    self.in_str = True
                elif ch == "[":
                    self.val_kind = "arr"
                    self.depth = 1
                elif ch == "{":
                    self.val_kind = "obj"
                    self.depth = 1
                else:
                    self.val_kind = "scalar"
                self.stage = "value"
            elif st == "value":
                kind = self.val_kind
                if kind == "str":
                    if self.esc:
                        self.esc = False
                    elif ch == chr(92):
                        self.esc = True
                    elif ch == '"':
                        self._emit_final(out, self.pos)
                    elif (
                        self.cur_key in self.text_zones
                        and (self.pos - self.val_start - 1) - self._last_text_len >= self._TEXT_EVERY
                        and ch in " .,;:!?"
                    ):
                        self._emit_partial_text(out)
                elif kind == "scalar":
                    if ch in ",}":
                        self._emit_final(out, self.pos - 1)
                        self.stage = "key" if ch == "," else "end"
                else:  # arr | obj
                    if self.in_str:
                        if self.esc:
                            self.esc = False
                        elif ch == chr(92):
                            self.esc = True
                        elif ch == '"':
                            self.in_str = False
                    elif ch == '"':
                        self.in_str = True
                    elif ch in "[{":
                        self.depth += 1
                    elif ch in "]}":
                        self.depth -= 1
                        if self.depth == 0:
                            self._emit_final(out, self.pos)
                        elif kind == "arr" and self.depth == 1:
                            self._emit_partial_array(out)
                    elif ch == "," and kind == "arr" and self.depth == 1:
                        self._emit_partial_array(out)
            elif st == "after":
                if ch == ",":
                    self.stage = "key"
                elif ch == "}":
                    self.stage = "end"
            else:  # end
                break
        return out



class _LiveDocs:
    """Instruction documents the orchestrator reads every time it uses them (Bala, 5 Nov 2026).

    These were class attributes built once at import, so an approved change to answering.md reached no compliance
    answer until a restart. Read through prompt_doc on each access - the approved text in the one place instructions
    live, else the shipped file - joined as before. Every file is still read once when the class is defined, so a
    missing contract stops the service at start, as it always did.
    """

    def __init__(self, *docs: tuple[str, str]) -> None:
        self.docs = docs

    def __set_name__(self, owner: type, name: str) -> None:
        self.__get__(None, owner)

    def __get__(self, obj: Any, owner: type | None = None) -> str:
        return "\n\n---\n\n".join(prompt_doc(agent, name) for agent, name in self.docs)


#: Where the register's column values go in skills/compliance/planner.md.
COLUMN_VALUES = "{{COLUMN_VALUES}}"


def _today() -> date:
    return date.today()


def planner_question(text: str) -> str:
    """What the compliance planner is asked: today's date, then the question (6 Nov 2026). Without the date it cannot
    tell which January is next or where next month starts, so "expire in January" matched January of every year."""
    d = _today()
    return f"Today is {d.isoformat()} ({d.strftime('%A')}).\n\n{text}"


def compliance_planner_prompt(vocab_text: str) -> str:
    """The compliance planner's instructions (skills/compliance/planner.md, read now, Bala 5 Nov 2026), with the
    values the register's columns actually hold in their place. Until 5 Nov 2026 this was a Python string, so no
    approved instruction change could reach the planner (a question "... by building" was read as "building
    certificates only" and dropped seven vendor certificates)."""
    return prompt_doc("compliance", "planner").replace(COLUMN_VALUES, vocab_text or "")


class DeepAgentOrchestrator:
    """
    Main orchestrator for the Plenum CAFM platform.

    Wraps a LangGraph ReAct agent (gpt-4o-mini) with all 46 CAFM tools.

    When a checkpointer is provided (HITL mode):
      - run() and run_stateful() detect interrupt() calls and surface them
        as interrupted=True in the response.
      - resume() continues an interrupted workflow with a human decision.

    Without a checkpointer the agent runs statelessly and HITL gates are
    skipped automatically (settings.hitl_enabled controls this).
    """

    def __init__(
        self,
        openai_api_key: str,
        model: str = "gpt-4o-mini",
        checkpointer: Any = None,
    ) -> None:
        self._model_id = model
        self._has_hitl = checkpointer is not None
        self._llm = create_chat_model(api_key=openai_api_key, model=model)
        # The working context is self-managed (agents/context_budget.py): the model compacts
        # tool results it has finished into notes; the old oldest-first trim stays inside the
        # hook as the last resort, and is the whole behaviour with CONTEXT_SELF_MANAGE off.
        self._checkpointer = checkpointer
        #: The loop's agent for a caller held to some pages, one per set of pages
        #: (_agent_for_caller). A caller with every page uses self._agent, built here.
        self._page_agents: dict[tuple[str, ...], Any] = {}
        self._agent = self._build_agent([*ALL_TOOLS, compact_context])
        init_meta_tools(openai_api_key=openai_api_key, model=model)
        log.info(
            "orchestrator.ready",
            model=model,
            tool_count=len(ALL_TOOLS),
            phase2_engine_tools={
                k: len(v) for k, v in PHASE2_ENGINE_TOOLS.items()
            },
            hitl=self._has_hitl,
        )

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _config(self, thread_id: str) -> dict:
        """Build the LangGraph run config for a given thread."""
        # A caller whose pages were narrowed carries on under a key of their own, so the saved
        # messages from before it are not handed back to the model (agents/page_access.py).
        return {"configurable": {"thread_id": page_access.thread_key(thread_id)}, "recursion_limit": 60}

    @staticmethod
    def _wrap_stateful_user_message(
        session_id: str,
        user_message: str,
        extra_context: str | None,
        conversation: str | None = None,
    ) -> str:
        """Prefix workspace + recent chat so every turn retains solution context."""
        runtime = build_session_runtime_context(session_id, conversation)
        parts: list[str] = []
        if extra_context and extra_context.strip():
            parts.append(extra_context.strip())
        if runtime:
            parts.append(runtime)
        if not parts:
            return user_message
        return "\n\n".join(parts) + f"\n\n---\n\n**Current user message:**\n{user_message}"

    async def _thread_has_prior_messages(self, thread_id: str) -> bool:
        if not self._has_hitl:
            return False
        try:
            snap = await self._agent.aget_state(self._config(thread_id))
            if snap is None:
                return False
            msgs = (snap.values or {}).get("messages") or []
            return len(msgs) > 0
        except Exception:
            return False

    async def _build_stateful_input(
        self,
        session_id: str,
        user_message: str,
        extra_context: str | None,
    ) -> dict[str, Any]:
        # The thread as the server keeps it - summary plus recent turns - so a reopened
        # conversation continues after a restart or on another replica. None = store unavailable.
        conversation = await chat_threads.conversation_context(session_id)
        wrapped = self._wrap_stateful_user_message(session_id, user_message, extra_context, conversation)
        # A follow-up ("out of those...") carries the thread's working set as a hard filter: told to
        # the model, and set for the tools so one called without a building or period fills them
        # from it instead of reading the whole estate (agents/thread_scope.py).
        ws = thread_scope.carry(await chat_threads.working_set(session_id), user_message, await self._question_scope(user_message)) if thread_scope.continues(user_message) else None
        # A question that names its own building scopes the tools to it too, so one called without
        # a building reads that building, not the portfolio (2 Nov 2026). Told to the model only
        # as the working set of a follow-up, as before.
        if ws or thread_scope.active_scope.get() is None:
            thread_scope.active_scope.set(ws or await self._question_scope(user_message))
        scope_text = thread_scope.scope_block(ws) if ws else ""
        # What earlier conversations taught us that bears on this question (services/chat_memories.py).
        memories_text = chat_memories.format_recall(await chat_memories.recall(user_message))
        chat_memories.turn_recall.set(memories_text)
        for block in [b for b in (scope_text, memories_text) if b]:
            wrapped = wrapped.replace("\n\n---\n\n**Current user message:**", "\n\n" + block + "\n\n---\n\n**Current user message:**", 1) \
                if "**Current user message:**" in wrapped else block + "\n\n---\n\n**Current user message:**\n" + wrapped
        system_prompt = build_system_prompt(extra_context)
        # A caller held to some pages: the model is told which, so it declines the rest in a
        # sentence instead of reaching for a tool it was not given (agents/page_access.py).
        _pages_note = page_access.prompt_note()
        if _pages_note:
            system_prompt = system_prompt + "\n\n" + _pages_note
        # The trace keeps what shaped this turn's first model call (agents/trace.py).
        trace.on_prompt(system_prompt=system_prompt, user_message=user_message, conversation=conversation, working_set=ws,
                        memories=memories_text, extra_context=extra_context, scope_block=scope_text)
        if await self._thread_has_prior_messages(session_id):
            return {"messages": [HumanMessage(content=wrapped)]}
        return {
            "messages": [
                SystemMessage(content=system_prompt),
                HumanMessage(content=wrapped),
            ],
        }

    async def _maybe_apply_fiix_credentials_from_message(
        self,
        session_id: str,
        user_message: str,
        session_state: dict[str, Any],
        route_intent: str,
    ) -> dict[str, Any] | None:
        """Parse pasted credentials and auto-advance test → fetch → mapping."""
        if not message_looks_like_fiix_credentials(user_message) and route_intent != ROUTE_FIIX_SYNC:
            if not session_state.get("pending_fiix_confirm"):
                return None
        was_configured = fiix_credentials_configured(session_id)
        merge_fiix_credentials_from_message(session_id, user_message)
        if not fiix_credentials_configured(session_id):
            if message_looks_like_fiix_credentials(user_message):
                setup = fiix_setup_status_snapshot(session_id)
                return attach_route_to_result(
                    {
                        "session_id": session_id,
                        "answer": self._fiix_credential_prompt_text(setup),
                        "tool_calls": [],
                        "success": True,
                        "error": None,
                        "interrupted": False,
                        "interrupt_payload": None,
                    },
                    session_id,
                    intent=ROUTE_FIIX_SYNC,
                    domain="fiix",
                    next_step_prompt="Provide any missing Fiix fields in one message.",
                )
            return None
        if (
            not was_configured
            or route_intent == ROUTE_FIIX_SYNC
            or session_state.get("pending_fiix_confirm")
            or message_looks_like_fiix_credentials(user_message)
        ):
            action = str(session_state.get("pending_fiix_action") or "schema_mapping")
            if "ingest" in user_message.lower() or "sync" in user_message.lower():
                action = "ingestion"
            log.info("orchestrator.fiix_credentials_applied", session_id=session_id)
            return await self._fiix_continue_after_credentials(session_id, action=action)
        return None

    async def _stateful_preflight_shortcut(
        self,
        user_message: str,
        session_id: str,
        session_state: dict[str, Any],
        route_intent: str,
        msg_l: str,
        on_zone: Any = None,
    ) -> dict[str, Any] | None:
        """Deterministic short paths shared by REST and WebSocket.

        `on_zone` is awaited with (key, value) as each zone of a compliance analysis closes,
        so the WebSocket path can paint the answer while the model is still writing it. The
        REST path leaves it unset and behaves exactly as before.
        """
        # "What do you remember about us?" / "forget ...": answered from the memory store, no model.
        memory_out = await chat_memories.shortcut(user_message, session_id)
        if memory_out is not None:
            return memory_out

        creds_out = await self._maybe_apply_fiix_credentials_from_message(
            session_id, user_message, session_state, route_intent
        )
        if creds_out is not None:
            return creds_out

        if route_intent == ROUTE_FIIX_SYNC and self._is_affirmative_message(msg_l):
            set_pending_fiix_confirm(
                session_id,
                action=(
                    "ingestion"
                    if any(t in msg_l for t in ("ingest", "sync", "pull data"))
                    else "schema_mapping"
                ),
            )

        fiix_proactive = await self._maybe_fiix_proactive_setup(
            session_id, session_state, route_intent
        )
        if fiix_proactive is not None and not self._is_affirmative_message(msg_l):
            return fiix_proactive

        shortcut = await self._maybe_schema_gate_short_reply(
            user_message, session_id, session_state
        )
        if shortcut is None:
            shortcut = await self._maybe_fiix_short_reply(
                user_message, session_id, session_state
            )
        if shortcut is None:
            shortcut = await self._maybe_status_query_shortcut(user_message, session_id)
        if shortcut is None:
            shortcut = await self._maybe_compliance_posture_shortcut(
                user_message, session_id, on_zone=on_zone
            )
        if shortcut is None:
            shortcut = await self._maybe_short_reply_wo_action(user_message, session_id)
        return shortcut

    def mark_single_door_ingestion(
        self,
        session_id: str,
        ingested_count: int,
        flow_summary: str,
    ) -> None:
        mark_documents_ingested(session_id, ingested_count, flow_summary)

    def mark_fiix_ingestion(self, session_id: str, ingestion_id: str) -> None:
        record_fiix_ingestion_started(session_id, ingestion_id)

    def register_active_batch(self, session_id: str, batch_id: str, file_count: int) -> None:
        append_pending_batch(session_id, batch_id)
        get_session_state(session_id)["last_flow_summary"] = (
            f"Bulk ingest batch {batch_id} queued ({file_count} files)."
        )

    @staticmethod
    async def get_workspace_status(session_id: str) -> dict[str, Any]:
        from .session_workspace import refresh_workspace_from_migrations

        await refresh_workspace_from_migrations(session_id)
        return workspace_snapshot(session_id)

    @staticmethod
    def _is_affirmative_message(user_message: str) -> bool:
        msg = " ".join((user_message or "").strip().lower().split())
        if not msg:
            return False
        if msg in _AFFIRMATIVE_TOKENS:
            return True
        return msg.startswith("yes")

    @staticmethod
    def _is_negative_message(user_message: str) -> bool:
        msg = " ".join((user_message or "").strip().lower().split())
        if not msg:
            return False
        return msg in _NEGATIVE_TOKENS or msg.startswith("no")

    @staticmethod
    def _approval_intent(msg: str) -> bool:
        return (
            "approval chain" in msg
            or " request approval" in msg
            or " confirm approval" in msg
            or " proceed with approval" in msg
            or " continue with approval" in msg
            or " continue with this approval" in msg
            or " confirming to continue" in msg
            or "confirming to continue" in msg
            or " send email" in msg
            or "send email" in msg
            or " email for approval" in msg
            or "notify approver" in msg
            or ("approve" in msg and "work order" in msg)
            or ("approval" in msg and "confirm" in msg)
        )

    @staticmethod
    def _is_approval_followup_message(msg: str) -> bool:
        """Longer approval/email confirmations that do not start with 'yes'."""
        return DeepAgentOrchestrator._approval_intent(msg) and (
            "confirm" in msg
            or "continue" in msg
            or "send" in msg
            or "email" in msg
            or "notify" in msg
        )

    async def _approval_shortcut_response(
        self,
        session_id: str,
        wo_id: str,
        user_message: str = "",
    ) -> dict[str, Any]:
        msg = " ".join((user_message or "").strip().lower().split())
        want_explicit_email = "email" in msg or "send" in msg or "notify" in msg

        out = await request_approval_chain.ainvoke(
            {"work_order_id": wo_id, "session_id": session_id}
        )
        tool_calls: list[dict[str, Any]] = [
            {
                "tool": "request_approval_chain",
                "input": {"work_order_id": wo_id, "session_id": session_id},
                "output": json.dumps(out, default=str),
            }
        ]

        if isinstance(out, dict) and (out.get("error") or out.get("success") is False):
            answer = out.get("message") or out.get("error") or "Approval request failed."
            return {
                "session_id": session_id,
                "answer": answer,
                "tool_calls": tool_calls,
                "success": False,
                "error": answer,
                "interrupted": False,
                "interrupt_payload": None,
            }

        wo_id_out = out.get("work_order_id") or wo_id
        email_sent = bool(out.get("email_sent"))
        email_out: dict[str, Any] | None = None

        if want_explicit_email or not email_sent or out.get("already_exists"):
            email_out = await send_approval_request_email.ainvoke(
                {"work_order_id": wo_id_out, "session_id": session_id, "step_order": 1}
            )
            tool_calls.append(
                {
                    "tool": "send_approval_request_email",
                    "input": {"work_order_id": wo_id_out, "session_id": session_id},
                    "output": json.dumps(email_out, default=str),
                }
            )
            if isinstance(email_out, dict) and email_out.get("email_sent"):
                email_sent = True

        if email_sent:
            approver_name = (
                (email_out or {}).get("approver_name")
                or out.get("approver_name")
            )
            approver_email = (
                (email_out or {}).get("approver")
                or (email_out or {}).get("approver_email")
                or out.get("approver")
            )
            if approver_name and approver_email:
                recipient = f"{approver_name} ({approver_email})"
            else:
                recipient = approver_name or approver_email or "the step 1 approver"
            answer = (
                f"Approval chain is active for {wo_id_out}. "
                f"Approval request email sent to {recipient} via Outlook."
            )
        elif out.get("already_exists"):
            answer = out.get("message") or f"Approval chain is already active for {wo_id_out}."
        else:
            answer = (
                out.get("message")
                or f"Approval chain saved for {wo_id_out}. "
                "Outlook is not configured — set OUTLOOK_USER_EMAIL and Azure Graph credentials."
            )

        return {
            "session_id": session_id,
            "answer": answer,
            "tool_calls": tool_calls,
            "success": True,
            "error": None,
            "interrupted": False,
            "interrupt_payload": None,
        }

    @staticmethod
    def _is_wo_status_query(msg: str) -> bool:
        if not msg:
            return False
        from .wo_engine_agent import extract_work_order_id_from_text

        has_wo = (
            "work order" in msg
            or "wo-" in msg
            or bool(extract_work_order_id_from_text(msg))
        )
        if not has_wo:
            return False
        status_phrases = (
            "status",
            "progress",
            "track",
            "where is",
            "where's",
            "approval status",
            "who approved",
            "technician",
            "assigned to",
            "work order details",
            "wo details",
            "lifecycle",
            "on hold",
            "in progress",
            "pending approval",
            "completed",
            "timeline",
        )
        return any(p in msg for p in status_phrases)

    #: The words a follow-up about THIS session's work order is made of (29 Oct 2026). Any
    #: other word names something else - a building, a count, a description, another work
    #: order ("orders", "many", "jasmeet", "boiler") - and the question goes to the agents.
    _SESSION_WO_FOLLOWUP_WORDS = frozenset(
        {
            "what", "whats", "s", "where", "wheres", "who", "whos", "whose", "which", "when",
            "how", "is", "are", "was", "were", "has", "have", "had", "been", "be", "being",
            "will", "would", "did", "does", "do", "can", "could", "please", "tell", "show",
            "give", "me", "i", "we", "you", "us", "check", "get", "see", "view", "track",
            "tracking", "trace", "update", "updates", "latest", "current", "currently", "now",
            "yet", "still", "so", "far", "up", "long", "the", "this", "that", "my", "our",
            "its", "it", "of", "for", "on", "about", "to", "in", "at", "work", "order", "wo",
            "status", "progress", "details", "detail", "lifecycle", "timeline", "stage",
            "step", "steps", "chain", "approval", "approvals", "approved", "approver",
            "approvers", "technician", "engineer", "assigned", "assignee", "hold", "pending",
            "completed", "complete", "done", "finished", "closed", "open", "started",
            "scheduled", "schedule", "due", "stand", "stands", "standing", "going", "doing",
            "happening", "there", "right",
        }
    )

    @classmethod
    def _is_followup_on_this_sessions_wo(cls, msg: str) -> bool:
        """Whether a status question names no work order of its own, so this session's is meant.

        No digit (a code the 14-digit pattern does not know, such as the register's wo_code
        WO-1042, a date or a count) and no word outside the follow-up vocabulary."""
        from .name_match import words

        ws = words(msg)
        return (
            bool(ws)
            and not any(ch.isdigit() for ch in msg)
            and all(w in cls._SESSION_WO_FOLLOWUP_WORDS for w in ws)
        )

    async def _maybe_status_query_shortcut(
        self,
        user_message: str,
        session_id: str,
    ) -> dict[str, Any] | None:
        from .wo_engine_agent import (
            _SESSION_WORK_ORDER_MAP,
            extract_work_order_id_from_text,
            format_work_order_status_track,
            get_work_order_status_track,
        )

        msg = " ".join((user_message or "").strip().lower().split())
        if not self._is_wo_status_query(msg):
            return None

        # Only a work order the message or THIS session names (29 Oct 2026). "how many work
        # orders were completed at JASMEET?" was answered with one unrelated work order's
        # status; "status of WO-1042" (a wo_code, not the 14-digit id) with the session's open
        # one; and with nothing in the session, with the last work order ANY session of any
        # company had touched in this process. Everything else goes to the agents.
        if len({m.upper() for m in re.findall(r"WO-\d{14,}", user_message or "", re.I)}) > 1:
            return None
        wo_id = extract_work_order_id_from_text(user_message)
        if not wo_id and self._is_followup_on_this_sessions_wo(msg):
            wo_id = _SESSION_WORK_ORDER_MAP.get(session_id)
        if not wo_id:
            return None

        out = await get_work_order_status_track.ainvoke({"work_order_id": wo_id})
        tool_calls = [
            {
                "tool": "get_work_order_status_track",
                "input": {"work_order_id": wo_id},
                "output": json.dumps(out, default=str),
            }
        ]
        if isinstance(out, dict) and out.get("error"):
            answer = out.get("error") or "Could not load work order status."
            return {
                "session_id": session_id,
                "answer": answer,
                "tool_calls": tool_calls,
                "success": False,
                "error": answer,
                "interrupted": False,
                "interrupt_payload": None,
            }

        answer = (
            (out.get("formatted_summary") if isinstance(out, dict) else None)
            or format_work_order_status_track(out if isinstance(out, dict) else {})
            or out.get("summary_message")
            or "Status loaded."
        )
        return {
            "session_id": session_id,
            "answer": answer,
            "tool_calls": tool_calls,
            "success": True,
            "error": None,
            "interrupted": False,
            "interrupt_payload": None,
        }

    # Distinct lifecycle/risk states a compliance posture question can name.
    _COMPLIANCE_STATUS_WORDS = (
        "non-compliant",
        "non compliant",
        "noncompliant",
        "blocked",
        "lapsed",
        "expired",
        "at risk",
        "at-risk",
        "overdue",
        "expiring",
        "due for renewal",
        "critical",
        "compliant",
    )

    @classmethod
    def _is_compliance_posture_query(cls, msg: str) -> bool:
        """A 'show the whole compliance portfolio' question — not a single-status/single-vendor
        list. These are the questions where the LLM tends to pick ONE status filter and drop the
        other flagged vendors; we answer them deterministically from the full portfolio instead.
        """
        if not msg:
            return False
        # Must be about accreditation/compliance, not e.g. a work-order or asset query.
        if not any(w in msg for w in ("complian", "accreditation", "accredited")):
            return False
        # Posture signal: an explicit "summarise/overview/every/all …" ask, OR the question
        # names two or more distinct states at once (the union case the single filter breaks on).
        distinct_states = len({w for w in cls._COMPLIANCE_STATUS_WORDS if w in msg})
        broad = any(
            w in msg
            for w in ("summar", "overview", "posture", "every", "all vendor", "all building")
        )
        return broad or distinct_states >= 2

    @staticmethod
    def _is_compliance_both_scope_status_query(msg: str) -> bool:
        """A certificate-status question that explicitly spans BOTH the building and vendor
        levels — e.g. "show expired certificates for buildings and at the vendor level". The LLM
        path tends to answer only one level and silently drop the other, so we pull BOTH portfolios
        here and let build_deterministic_compliance_answer split them into two sections."""
        if not msg:
            return False
        mentions_building = any(
            w in msg for w in ("building", "site", "premises", "property", "landlord")
        )
        mentions_vendor = any(
            w in msg
            for w in ("vendor", "accreditation", "accredited", "contractor", "supplier")
        )
        if not (mentions_building and mentions_vendor):
            return False
        mentions_cert = any(
            w in msg for w in ("certificate", "certification", "compliance", "complian")
        )
        # Only the lapsed/expired family — that is what the deterministic both-scope branch in
        # build_deterministic_compliance_answer renders. Other statuses keep the LLM path.
        mentions_status = any(
            w in msg for w in ("expired", "expir", "lapsed", "expiry past", "past expiry")
        )
        return mentions_cert and mentions_status

    @staticmethod
    def _is_compliance_forgery_query(msg: str) -> bool:
        """A document-authenticity / forgery question — answered from the whole portfolio so
        both building and vendor flagged certificates can be split out."""
        if not msg:
            return False
        return any(
            w in msg
            for w in (
                "forged",
                "forgery",
                "fake",
                "fraud",
                "tamper",
                "doctored",
                "altered",
                "manipulat",
                "authenticity",
                "genuine",
                "forensic",
            )
        )

    async def _llm_classify_engine(self, user_message: str) -> Phase2AgentId | None:
        """Comprehension-based routing fallback. When keyword matching finds no Phase 2 engine,
        ask the LLM which specialised engine (if any) should own the turn. Returns None for
        'general' so the core orchestrator (assets/work-orders/parts/docs/migration) still handles
        those. Any failure falls back to None so the turn is never blocked by the classifier."""
        text = (user_message or "").strip()
        if not text:
            return None
        system = SystemMessage(
            content=(
                "You route one facilities-management question to a single engine. "
                "Reply with EXACTLY one lowercase word, nothing else:\n"
                "compliance — certificates, accreditations, inspections, expiry/lapsed/renewal, "
                "statutory, insurance, document forgery/authenticity, blocked vendors, coverage.\n"
                "contract — SLAs, contractor/vendor performance, KPIs, PPM completion, invoices, "
                "overruns, contract breaches, vendor scorecards.\n"
                "energy — energy/meter/consumption/kWh, spikes/anomalies, EUI/NABERS, carbon, "
                "EPC ratings, utilities/electricity, benchmarking.\n"
                "general — anything else: assets, work orders, parts, locations, documents, "
                "data migration, greetings, or small talk.\n"
                "Answer with one of: compliance, contract, energy, general."
            )
        )
        _t0 = time.perf_counter()
        _model = getattr(self._llm, "model_name", None) or settings.openai_model
        try:
            resp = await self._llm.ainvoke([system, HumanMessage(content=text[:2000])])
        except Exception as exc:  # noqa: BLE001 — never let routing crash the turn
            log.warning("orchestrator.llm_route.failed", error=str(exc)[:200])
            activity_log.fire_exchange(
                agent="orchestrator", stage="classify_engine", system=system.content,
                user=text[:2000], error=str(exc), model=_model,
                latency_ms=(time.perf_counter() - _t0) * 1000,
            )
            return None
        out = getattr(resp, "content", "")
        if isinstance(out, list):
            out = " ".join(
                p.get("text", "") if isinstance(p, dict) else str(p) for p in out
            )
        out = str(out).strip().lower()
        engine: Phase2AgentId | None = None
        if "compliance" in out:
            engine = "compliance"
        elif "contract" in out:
            engine = "contract_performance"
        elif "energy" in out:
            engine = "energy_intelligence"
        log.info("orchestrator.llm_route", classified=out[:40], engine=engine)
        activity_log.fire_exchange(
            agent="orchestrator", stage="classify_engine", system=system.content,
            user=text[:2000], output={"raw": out, "engine": engine}, model=_model,
            latency_ms=(time.perf_counter() - _t0) * 1000,
            usage=getattr(resp, "usage_metadata", None),
            summary_out=f"engine: {engine or 'general'}",
        )
        return engine

    @staticmethod
    def _is_compliance_data_question(msg: str) -> bool:
        """Any question that should be answered from the live compliance tables — certificates,
        accreditations, coverage, forgery, expiry, blocked vendors, etc. We fetch the WHOLE
        portfolio for these and let the LLM summarise it (grounded in the rows), rather than
        depending on the model to hand-pick tools (which drops whole sections)."""
        if not msg:
            return False
        # Never hijack the action flows — those need their specific tools, not a read-only summary.
        if "draft" in msg and ("renewal" in msg or "email" in msg):
            return False
        if any(
            w in msg
            for w in (
                "upload",
                "ingest",
                "generate",  # generate evidence pack / report
                "evidence pack",
                "create a work order",
                "verify ",
                "run a scan",
                "run compliance scan",
                "passport",
                "approve",
                "reject",
                "seed ",
                "remedial",
                "share ",
            )
        ):
            return False
        compliance_signal = any(
            w in msg
            for w in (
                "compliance",
                "complian",
                "certificate",
                "certification",
                "accreditation",
                "accredited",
                "lapsed",
                "expired",
                "expir",
                "forged",
                "forgery",
                "authenticity",
                "not on record",
                "coverage",
            )
        )
        scope = any(
            w in msg
            for w in (
                "vendor",
                "building",
                "site",
                "premises",
                "landlord",
                "supplier",
                "contractor",
            )
        )
        # A compliance STATUS beside a scope. Generic verbs ("which", "show", "list", "summar…",
        # "how many") used to count too, so "how many floors in jasmeet building" was answered
        # from the certificate register before the router read it (29 Oct 2026).
        compliance_status = any(
            w in msg
            for w in (
                "blocked",
                "current",
                "overdue",
                "at risk",
                "at-risk",
                "valid",
                "expiring",
                "due",
                "status",
                "compliant",
            )
        )
        return compliance_signal or (scope and compliance_status)

    @staticmethod
    def _prune_row(row: dict[str, Any]) -> dict[str, Any]:
        """Drop heavy/base64 fields so the whole portfolio fits the LLM context budget."""
        heavy = {
            "raw_metadata",
            "pdf_base64",
            "document_base64",
            "file_base64",
            "content_base64",
            "embedding",
            "findings",
            "extracted_json",
            "source_text",
        }
        return {k: v for k, v in row.items() if k not in heavy}

    # raw_metadata sub-objects that are large and add nothing the LLM can filter on.
    # Everything else in raw_metadata is flattened onto the row so the model sees it.
    _META_DROP = frozenset(
        {
            "forensics",           # full forensic report; the score + verdict are kept
            "verification",        # full verify payload; status is kept below
            "vendor_registration",
            "field_confidence",
            "vector_membership",
            "single_door",
            "source_file_path",
            "pm_action_track",
        }
    )

    # ---- LLM-built dynamic queries -------------------------------------------------
    # The model decides WHAT to select from the user's words; code decides whether that is
    # safe and turns it into parameterised SQL. The model never writes SQL.
    _SAFE_IDENT = re.compile(r"^[a-z_][a-z0-9_]{0,63}$")

    # Fixed operator set — anything outside this never reaches a query.
    _SPEC_OPS: dict[str, str] = {
        "eq": "=",
        "neq": "<>",
        "lt": "<",
        "lte": "<=",
        "gt": ">",
        "gte": ">=",
        "in": "IN",
        "not_in": "NOT IN",
        "contains": "ILIKE",
        "is_null": "IS NULL",
        "not_null": "IS NOT NULL",
    }

    # Columns that live on a joined table rather than the certificate row. Everything else is
    # resolved against compliance_certificates via information_schema.
    _SPEC_JOIN_FIELDS: dict[str, str] = {
        "vendor_name": "v.vendor_name",
        # A retired vendor keeps block_state, but is not "blocked" any more (12 Oct 2026):
        # the same expression as the SELECT below.
        "vendor_block_state": "CASE WHEN lower(to_jsonb(v)->>'status') = 'deleted' THEN NULL ELSE v.block_state END",
        "vendor_status": "v.status",
        # Same expression the SELECT uses, so filtering by building name finds the
        # buildings that are named on a certificate but not registered as a site.
        "site_name": "COALESCE(s.site_name, c.building_name)",
        "site_city": "s.city",
        "site_country": "s.country",
        "asset_name": "a.asset_name",
        "asset_code": "a.asset_code",
        "location_name": "l.name",
        "source_document_filename": "d.original_filename",
    }

    # raw_metadata is JSONB; these are the keys the model may filter on, read out as text.
    _SPEC_META_FIELDS: frozenset[str] = frozenset(
        {
            "forensics_verdict",
            "forensics_risk_score",
            "vendor_name",
            "company_name",
            "draft",
            "confirmed_by_pm",
            "insurer_name",
            "vendor_is_compliant",
        }
    )

    # Filters that NAME a building or a vendor (29 Oct 2026). The planner's
    # {"field": "building_name", "op": "eq", "value": "Jasmeet Building"} was compiled to
    # lower(c.building_name) = lower('Jasmeet Building') and found nothing: the building is
    # "JASMEET". A name filter is looked up by name first (_resolve_spec_names), with the ladder
    # every other path uses (agents/name_match.py), and then compares the stored names it found.
    # Codes (building_reference, certificate_number, site_code, asset_code) are not names: they
    # stay compared as written.
    _BUILDING_KIND_WORDS: frozenset[str] = frozenset(
        {"building", "buildings", "site", "sites", "property", "properties", "premises"}
    )
    _VENDOR_KIND_WORDS: frozenset[str] = frozenset(
        {"vendor", "vendors", "contractor", "contractors", "supplier", "suppliers"}
    )
    _SPEC_NAME_FIELDS: dict[str, frozenset[str]] = {
        "building_name": _BUILDING_KIND_WORDS,
        "site_name": _BUILDING_KIND_WORDS,
        "location_name": _BUILDING_KIND_WORDS,
        "vendor_name": _VENDOR_KIND_WORDS,
        "company_name": _VENDOR_KIND_WORDS,
    }
    _SPEC_NAME_OPS = frozenset({"eq", "neq", "in", "not_in", "contains"})
    #: A name field that is also written elsewhere: a building is named on the certificate
    #: (c.building_name) or only on its site, which is how the register shows it (2 Nov 2026:
    #: "Bishop Gate Tower", "Bishop's Gate Tower" and "bishopsgate tower." all matched nothing,
    #: and the answer read the whole register as the building's). The lookup reads both, and a
    #: name found matches either; excluding a name stays on the certificate's own column.
    _NAME_FIELD_ALSO: dict[str, str] = {"building_name": "s.site_name"}
    #: A certificate's building in the buildings register: by id, else by its code within the
    #: same company. Bishopsgate Tower's 63 certificates carry only building_code B-301 - no
    #: building_name, no site - so its name is only in plenum_cafm.buildings (checked read-only
    #: on 2 Nov 2026; no company has two buildings with one code).
    _BUILDING_OF_CERT = (
        "(bd.building_id::text = c.building_id::text OR (bd.building_code::text = c.building_code::text "
        "AND bd.organization_id::text = c.organization_id::text))"
    )
    #: Distinct stored names one lookup reads; exact and letters-and-digits matches come first.
    _NAME_LOOKUP_LIMIT = 5000
    #: The joins a name field's expression needs - the same joins the register read makes.
    _NAME_FIELD_JOINS: dict[str, str] = {
        "v": "LEFT JOIN plenum_cafm.vendors v ON v.id::text = c.vendor_id::text",
        "s": "LEFT JOIN plenum_cafm.sites s ON s.id::text = COALESCE(c.site_id::text, c.site_ref)",
        "l": (
            "LEFT JOIN plenum_cafm.assets a ON a.id::text = c.asset_id::text "
            "LEFT JOIN plenum_cafm.locations l ON l.id::text = a.location_id::text"
        ),
    }

    _cert_columns_cache: set[str] | None = None

    async def _compliance_column_allowlist(self) -> set[str]:
        """Columns the model may filter on, read live from information_schema (cached).

        This is the allow-list half of the pattern CLAUDE.md mandates for any query whose
        shape is not fixed in code (see table_customizer.py).
        """
        if DeepAgentOrchestrator._cert_columns_cache is not None:
            return DeepAgentOrchestrator._cert_columns_cache
        from sqlalchemy import text as _sql

        from .. import database

        if database.AsyncSessionLocal is None:
            database.init_session_factory()
        async with database.AsyncSessionLocal() as session:
            result = await session.execute(
                _sql(
                    """
                    SELECT column_name FROM information_schema.columns
                    WHERE table_schema = 'plenum_cafm'
                      AND table_name = 'compliance_certificates'
                    """
                )
            )
            cols = {str(r[0]) for r in result.all()}
        DeepAgentOrchestrator._cert_columns_cache = cols
        return cols

    # Low-cardinality columns whose real values the planner needs before it can write a
    # filter. Without these it guesses plausible-sounding words ("Compliant") that are not in
    # the data, and the query silently matches nothing.
    _VOCAB_COLUMNS = (
        "status",
        "cert_scope",
        "forensics_verdict",
        "vendor_block_state",
        "remedial_status",
        "result",
        "certificate_type_code",
        "country_code",
        "state",
        "region",
    )
    _cert_vocab_cache: dict[str, list[str]] | None = None

    async def _compliance_value_vocabulary(self) -> dict[str, list[str]]:
        """The values that actually occur in the enum-like columns (cached per process)."""
        if DeepAgentOrchestrator._cert_vocab_cache is not None:
            return DeepAgentOrchestrator._cert_vocab_cache
        from sqlalchemy import text as _sql

        from .. import database

        allow = await self._compliance_column_allowlist()
        cols = [c for c in self._VOCAB_COLUMNS if c in allow]
        vocab: dict[str, list[str]] = {}
        if database.AsyncSessionLocal is None:
            database.init_session_factory()
        try:
            async with database.AsyncSessionLocal() as session:
                for col in cols:  # col comes from a fixed tuple ∩ information_schema
                    result = await session.execute(
                        _sql(
                            f"SELECT DISTINCT {col}::text FROM "  # noqa: S608 — allow-listed
                            "plenum_cafm.compliance_certificates "
                            f"WHERE {col} IS NOT NULL LIMIT 25"
                        )
                    )
                    values = sorted({str(r[0]) for r in result.all() if r[0] is not None})
                    if values and len(values) <= 25:
                        vocab[col] = values
        except Exception as exc:  # noqa: BLE001 — planning must never break the turn
            log.warning("compliance.vocab.failed", error=str(exc)[:200])
            return {}
        DeepAgentOrchestrator._cert_vocab_cache = vocab
        return vocab

    async def _validate_query_spec(
        self, spec: dict[str, Any]
    ) -> tuple[list[dict[str, Any]], list[str]]:
        """Drop anything the model asked for that is not provably safe.

        Returns (accepted_filters, rejected_descriptions). A rejected filter never reaches
        SQL; the query still runs on whatever validated, so one bad clause cannot break the
        turn — and the rejections are logged so a bad spec is visible.
        """
        allow = await self._compliance_column_allowlist()
        accepted: list[dict[str, Any]] = []
        rejected: list[str] = []
        for f in (spec.get("filters") or [])[:12]:
            if not isinstance(f, dict):
                rejected.append(f"non-object filter: {str(f)[:40]}")
                continue
            field = str(f.get("field") or "").strip().lower()
            op = str(f.get("op") or "").strip().lower()
            if not self._SAFE_IDENT.match(field):
                rejected.append(f"unsafe identifier: {field[:40]}")
                continue
            if op not in self._SPEC_OPS:
                rejected.append(f"unknown op: {op[:20]} on {field}")
                continue
            known = (
                field in allow
                or field in self._SPEC_JOIN_FIELDS
                or field in self._SPEC_META_FIELDS
                or field in self._SPEC_CHECK_FIELDS
            )
            if not known:
                rejected.append(f"unknown column: {field}")
                continue
            accepted.append({"field": field, "op": op, "value": f.get("value")})
        return accepted, rejected

    #: Fields a filter reads as of today rather than as stored (2 Nov 2026): the stored day count
    #: and status go stale when the lifecycle scan has not run - LOLER-B-301-4471 stored no day
    #: count and "valid" two weeks after it expired, and "overdue" filters missed it. The day count
    #: comes from the expiry date; an in-date status past its expiry date reads as Lapsed, as the
    #: rows themselves are corrected (_status_from_expiry, _IN_DATE_STATUSES).
    _SPEC_LIVE_FIELDS: dict[str, str] = {
        "days_to_expiry": (
            "COALESCE((c.expiry_date::date - current_date), NULLIF(c.days_to_expiry::text, '')::numeric)"
        ),
        "status": (
            "(CASE WHEN c.expiry_date::date < current_date AND lower(c.status::text) IN ("
            "'valid', 'current', 'active', 'expiring soon', 'due for renewal', 'critical'"
            ") THEN 'Lapsed' ELSE c.status END)"
        ),
    }

    #: Whether a certificate failed a check (agents/cert_checks.py, 3 Nov 2026): true or false, worked out from the
    #: record with the Compliance page's own rule. A question filters on these rather than on forensics_verdict alone.
    _SPEC_CHECK_FIELDS: dict[str, str] = dict(cert_checks.SQL)

    @classmethod
    def _empty_is_the_answer(cls, spec: dict[str, Any] | None) -> bool:
        """A filter on a failed-check field is worked out from the records themselves: nothing matching means nothing
        failed. It is the answer, not a reason to read the whole register (3 Nov 2026: that cost 200k tokens)."""
        return any(isinstance(f, dict) and f.get("field") in cls._SPEC_CHECK_FIELDS
                   for f in (spec or {}).get("filters") or [])

    def _spec_where_clause(
        self, filters: list[dict[str, Any]], logic: str
    ) -> tuple[str, dict[str, Any]]:
        """Build a parameterised WHERE. Every value is bound — nothing is interpolated."""
        parts: list[str] = []
        params: dict[str, Any] = {}
        for i, f in enumerate(filters):
            field, op = f["field"], f["op"]
            if field in self._SPEC_CHECK_FIELDS:
                # A fixed expression from code; the value only chooses it or its negation.
                truthy = str(f.get("value")).strip().lower() not in ("false", "0", "no", "none", "")
                want = truthy if op != "neq" else not truthy
                expr = self._SPEC_CHECK_FIELDS[field]
                parts.append(expr if want else f"(NOT {expr})")
                continue
            if field in self._SPEC_LIVE_FIELDS:
                col = self._SPEC_LIVE_FIELDS[field]
            elif field in self._SPEC_JOIN_FIELDS:
                col = self._SPEC_JOIN_FIELDS[field]
            elif field in self._SPEC_META_FIELDS:
                # JSONB key read as text; the key itself is bound, not interpolated.
                key = f"mk{i}"
                params[key] = field
                col = f"(c.raw_metadata->>:{key})"
            else:
                col = f"c.{field}"  # already matched _SAFE_IDENT and the allow-list
            sqlop = self._SPEC_OPS[op]
            if op in ("is_null", "not_null"):
                parts.append(f"{col} {sqlop}")
                continue
            p = f"p{i}"
            if field in self._SPEC_NAME_FIELDS and "names" in f:
                # Looked up by name (_resolve_spec_names): the stored names found, plus the text
                # as typed, compared as stored. A phrase that names nothing ("the building")
                # matches nothing - and excludes nothing.
                params[p] = sorted(
                    {str(n).lower() for n in [*(f.get("names") or []), *(f.get("named") or [])]}
                )
                found = " OR ".join(
                    f"lower({c}::text) = ANY(CAST(:{p} AS text[]))"
                    for c in [col, *([self._NAME_FIELD_ALSO[field]] if field in self._NAME_FIELD_ALSO else [])]
                )
                if field == "building_name":
                    found += (
                        f" OR EXISTS (SELECT 1 FROM plenum_cafm.buildings bd WHERE {self._BUILDING_OF_CERT} "
                        f"AND lower(bd.name::text) = ANY(CAST(:{p} AS text[])))"
                    )
                if op in ("neq", "not_in"):
                    parts.append(f"lower({col}::text) <> ALL(CAST(:{p} AS text[]))")
                elif not f.get("named"):
                    params.pop(p)
                    parts.append("FALSE")
                elif op == "contains":
                    params[p + "l"] = f"%{f.get('value')}%"
                    parts.append(f"({found} OR {col}::text ILIKE :{p}l)")
                else:
                    parts.append(f"({found})" if " OR " in found else found)
                continue
            if field == "cert_scope" and op == "neq":
                # A certificate with no scope is not excluded by "not a vendor's" (a NULL would
                # fail the comparison); see the building scope in _fetch_compliance_table_direct.
                params[p] = str(f.get("value"))
                parts.append(f"COALESCE(lower({col}::text), '') <> lower(:{p})")
                continue
            if op in ("in", "not_in"):
                vals = f.get("value")
                vals = vals if isinstance(vals, list) else [vals]
                params[p] = [str(v) for v in vals if v is not None]
                if not params[p]:
                    continue
                # CAST(...) not :p::text[] — SQLAlchemy's text() bind parser reads the "::"
                # straight after a bind name as part of the name and the SQL fails to parse.
                parts.append(
                    f"lower({col}::text) {sqlop} "
                    f"(SELECT lower(x) FROM unnest(CAST(:{p} AS text[])) x)"
                )
            elif op == "contains":
                params[p] = f"%{f.get('value')}%"
                parts.append(f"{col}::text {sqlop} :{p}")
            elif field in ("days_to_expiry", "forensics_risk_score") or isinstance(
                f.get("value"), (int, float)
            ):
                params[p] = f.get("value")
                parts.append(f"NULLIF({col}::text,'')::numeric {sqlop} :{p}")
            else:
                params[p] = str(f.get("value"))
                parts.append(f"lower({col}::text) {sqlop} lower(:{p})")
        if not parts:
            return "", {}
        joiner = " OR " if str(logic).lower() == "or" else " AND "
        return "(" + joiner.join(parts) + ")", params

    @classmethod
    def _name_field_sql(cls, field: str) -> tuple[str, str]:
        """A name field's expression, as the register read compares it, and the joins it needs."""
        if field in cls._SPEC_JOIN_FIELDS:
            col = cls._SPEC_JOIN_FIELDS[field]
        elif field in cls._SPEC_META_FIELDS:
            col = f"(c.raw_metadata->>'{field}')"  # a key from the fixed _SPEC_META_FIELDS set
        else:
            col = f"c.{field}"  # matched _SAFE_IDENT and the allow-list in _validate_query_spec
        aliases = set(re.findall(r"\b([vsl])\.", col))
        joins = " ".join(cls._NAME_FIELD_JOINS[a] for a in ("v", "s", "l") if a in aliases)
        return col, joins

    async def _stored_names(
        self,
        field: str,
        typed: list[str],
        kind: frozenset[str],
        scope_sql: str,
        scope_params: dict[str, Any],
    ) -> list[str]:
        """The distinct names in ``field`` on the certificates the caller may read.

        Read within the same company and building scope as the register read itself, so a name
        is only ever resolved to a record the caller could see. The exact and letters-and-digits
        matches are read first, so a cap never drops the record the name is exactly."""
        from sqlalchemy import text as _sql

        from .. import database
        from . import name_match

        col, joins = self._name_field_sql(field)
        exact = sorted(
            {
                t
                for v in typed
                for t in (name_match.clean(v), " ".join(name_match.meaningful(v, kind)))
                if t
            }
        )
        compact = sorted({name_match.compact(t) for t in exact if name_match.compact(t)})
        also = self._NAME_FIELD_ALSO.get(field)
        if also:
            # Both places the name is written, one name a row each (see _NAME_FIELD_ALSO).
            if "plenum_cafm.sites" not in joins:
                joins = (joins + " " + self._NAME_FIELD_JOINS["s"]).strip()
            inner = (
                f"SELECT DISTINCT nm.n AS n "
                f"FROM plenum_cafm.compliance_certificates c {joins} "
                f"CROSS JOIN LATERAL (VALUES ({col}::text), ({also}::text)) nm(n) "
                f"WHERE {scope_sql} AND nm.n IS NOT NULL AND btrim(nm.n) <> ''"
            )
            if field == "building_name":
                # and the name the buildings register gives the certificate's building
                inner += (
                    f" UNION SELECT DISTINCT bd.name::text AS n "
                    f"FROM plenum_cafm.compliance_certificates c {joins} "
                    f"JOIN plenum_cafm.buildings bd ON {self._BUILDING_OF_CERT} "
                    f"WHERE {scope_sql} AND bd.name IS NOT NULL AND btrim(bd.name) <> ''"
                )
        else:
            inner = (
                f"SELECT DISTINCT {col}::text AS n "
                f"FROM plenum_cafm.compliance_certificates c {joins} "
                f"WHERE {scope_sql} AND {col} IS NOT NULL AND btrim({col}::text) <> ''"
            )
        sql = (
            f"/* name lookup {field} */ SELECT n FROM ("
            f"{inner}"
            ") x ORDER BY (lower(n) = ANY(CAST(:nm_exact AS text[])) "
            "OR regexp_replace(lower(n), '[^a-z0-9]+', '', 'g') "
            "= ANY(CAST(:nm_compact AS text[]))) DESC, n "
            "LIMIT :nm_limit"
        )
        params = {
            **scope_params,
            "nm_exact": exact,
            "nm_compact": compact,
            "nm_limit": self._NAME_LOOKUP_LIMIT,
        }
        if database.AsyncSessionLocal is None:
            database.init_session_factory()
        async with database.AsyncSessionLocal() as session:
            result = await session.execute(_sql(sql), params)
            names = [str(r["n"]) for r in result.mappings().all() if r["n"]]
        if len(names) >= self._NAME_LOOKUP_LIMIT:
            log.warning("compliance.stage1.name_lookup_capped", field=field, read=len(names))
        return names

    async def _resolve_spec_names(
        self,
        filters: list[dict[str, Any]],
        company_sql: str,
        company_params: dict[str, Any],
    ) -> list[dict[str, Any]]:
        """Each filter that names a building or a vendor, looked up by name (29 Oct 2026).

        The name is ranked against the stored names by agents/name_match.best_matches - exact,
        letters and digits only, the phrase at a word start, every word in any order, one wrong
        letter - so "Jasmeet Building" finds "JASMEET", "tower hussain" finds "hussain tower",
        "B090765" finds "B-090765", and "Building 7" never finds "Building 70". Every stored name
        at the best rung is kept: a shared name reads all its records, never one picked. A
        phrase of kind words and fillers alone names nothing. The filter keeps its value, gains
        "names" (what was found) and "named" (the typed values that name something), and
        _spec_where_clause compares those. A lookup that fails leaves the filter as written."""
        if not any(
            isinstance(f, dict)
            and f.get("field") in self._SPEC_NAME_FIELDS
            and f.get("op") in self._SPEC_NAME_OPS
            for f in filters
        ):
            return filters
        from ..services.principal import certificate_clause
        from . import name_match

        bsql, bparams = certificate_clause("c")
        out: list[dict[str, Any]] = []
        for f in filters:
            field, op = f.get("field"), f.get("op")
            if field not in self._SPEC_NAME_FIELDS or op not in self._SPEC_NAME_OPS:
                out.append(f)
                continue
            kind = self._SPEC_NAME_FIELDS[field]
            vals = f.get("value") if isinstance(f.get("value"), list) else [f.get("value")]
            typed = [str(v).strip() for v in vals if v is not None and str(v).strip()]
            named = [v for v in typed if name_match.meaningful(v, kind)]
            found: list[str] = []
            if named:
                try:
                    stored = await self._stored_names(
                        field, named, kind, company_sql + bsql, {**company_params, **bparams}
                    )
                except Exception as exc:  # noqa: BLE001 - the filter as written, as before
                    log.warning("compliance.stage1.name_lookup_failed", field=field, error=str(exc)[:200])
                    out.append(f)
                    continue
                rows = [(s_, s_) for s_ in stored]
                for v in named:
                    for n, _ in name_match.best_matches(v, rows, kind):
                        if n not in found:
                            found.append(n)
            log.info(
                "compliance.stage1.name_lookup",
                field=field,
                op=op,
                typed=typed,
                names=found[:20],
                matched=len(found),
            )
            out.append({**f, "names": found, "named": named})
        return out

    #: raw_metadata flags whose rows operations-intelligence leaves off the compliance page
    #: (engines/compliance/certificates.py list_certificates), so the chat counts what it counts.
    _PAGE_HIDDEN_FLAGS = ("a1_test_fixture", "superseded_duplicate", "archived")

    @staticmethod
    def _caller_company() -> str | None:
        """The company this turn reads for: a superadmin's view-as company, else the caller's
        own - the one the HTTP path reads - in the form uuid::text prints. An id named in
        capitals, or a stray "None", would otherwise match nothing and read as empty."""
        from ..http_client import caller_organization_id
        from ..services.principal import caller_principal

        p = caller_principal.get()
        org = caller_organization_id.get() or (
            str(p.organization_id) if p and p.organization_id else None
        )
        try:
            return str(uuid.UUID(str(org))) if org else None
        except ValueError:
            return None

    async def _company_clause(self, alias: str = "c") -> tuple[str, dict[str, Any]]:
        """The caller's company, and the rows the compliance page hides, as a SQL condition.

        The direct register read had no company filter: anyone the building rule does not
        narrow - every admin and superadmin - read every company's certificates. It went
        unnoticed only because on hoistra_test the read failed on every question and the
        HTTP fallback, which operations-intelligence scopes, answered instead (7 Oct 2026).
        The company is the one the HTTP path reads: a superadmin's view-as company, else the
        caller's own. With no company, or no company column to match it on, this raises and
        nothing is read, so the scoped fallback answers.
        """
        org = self._caller_company()
        if not org:
            raise RuntimeError("no company to scope the compliance register to")
        allow = await self._compliance_column_allowlist()
        # Text on both sides, like the joins: the column types differ between databases.
        cols = [c for c in ("organization_id", "org_id") if c in allow]
        if not cols:
            raise RuntimeError("the compliance register has no company column")
        sql = "(" + " OR ".join(f"{alias}.{c}::text = :scope_org" for c in cols) + ")"
        if "raw_metadata" in allow:
            for flag in self._PAGE_HIDDEN_FLAGS:
                sql += (
                    f" AND lower(COALESCE({alias}.raw_metadata->>'{flag}', ''))"
                    " IN ('', 'false', '0', 'null')"
                )
        return sql, {"scope_org": str(org)}

    async def _fetch_compliance_table_direct(
        self,
        limit: int = 1000,
        spec: dict[str, Any] | None = None,
    ) -> list[dict[str, Any]]:
        """Read the compliance table STRAIGHT from Postgres — every row, every field.

        No status/scope/country filtering happens here on purpose: the LLM decides what the
        question asks for and filters the rows itself. Code only makes the data complete and
        small enough to send.

        Everything the certificate row REFERENCES is joined in, so the LLM can answer about
        the related entity too (and filter on it) without a second trip:
          * vendors      — a vendor is "blocked" via plenum_cafm.vendors.block_state,
                           not via the certificate row.
          * sites        — site name/code/city/country for site-scoped questions.
          * assets       — the asset a certificate covers.
          * locations    — building/floor record behind the asset or site.
          * ingestion_documents — the source file the certificate was extracted from.
        site_id / asset_id are not populated on every row yet; LEFT JOIN keeps those rows
        and simply leaves the joined fields null.

        raw_metadata JSONB is also flattened in — it holds forensics_verdict /
        forensics_risk_score (forged vs not), draft, confirmed_by_pm, verification status,
        insurer/company name.
        """
        from sqlalchemy import text as _sql

        from .. import database

        # The caller's company first: with none, nothing below is read (_company_clause).
        company_sql, company_params = await self._company_clause("c")
        if database.AsyncSessionLocal is None:
            database.init_session_factory()

        sql_template = (
            """
            SELECT c.*,
                   v.vendor_name              AS vendor_name_ref,
                   -- A retired vendor's block_state stays 'Blocked'; it is history, not
                   -- a blocked supplier, so it reads as no block (12 Oct 2026).
                   CASE WHEN lower(to_jsonb(v)->>'status') = 'deleted' THEN NULL ELSE v.block_state END AS vendor_block_state,
                   v.blocked_accreditation_type,
                   v.status                   AS vendor_status,
                   COALESCE(s.site_name, c.building_name) AS site_name,
                   -- The building's name from the buildings register, for certificates that
                   -- carry only its id or code (2 Nov 2026: all of Bishopsgate Tower's).
                   (SELECT bd.name FROM plenum_cafm.buildings bd
                     WHERE (bd.building_id::text = c.building_id::text
                            OR (bd.building_code::text = c.building_code::text
                                AND bd.organization_id::text = c.organization_id::text))
                     ORDER BY (bd.building_id::text = c.building_id::text) DESC LIMIT 1)
                                              AS building_register_name,
                   s.site_code                AS site_code,
                   s.city                     AS site_city,
                   s.country                  AS site_country,
                   s.site_type                AS site_type,
                   a.asset_name               AS asset_name,
                   a.asset_code               AS asset_code,
                   a.manufacturer             AS asset_manufacturer,
                   a.model                    AS asset_model,
                   a.serial_number            AS asset_serial_number,
                   l.name                     AS location_name,
                   l.type                     AS location_type,
                   l.address                  AS location_address,
                   l.city                     AS location_city,
                   d.original_filename        AS source_document_filename,
                   d.status                   AS source_document_status,
                   d.eval_score               AS source_document_eval_score
            FROM plenum_cafm.compliance_certificates c
            -- NOTE: every join compares as text on BOTH sides. The id types differ between
            -- databases - vendors.id is varchar on production and uuid on hoistra_test - so
            -- a join written for one fails on the other ("operator does not exist: uuid =
            -- text"), and on hoistra_test this read failed on every question (7 Oct 2026).
            -- A building certificate's site link is site_id when the sites table is
            -- UUID-keyed and site_ref when it is not, so the join reads both; and the
            -- certificate's own building_name stands in as the site name when neither
            -- resolves, so a building certificate always says which building it is for.
            -- (No curly braces in this template outside the format placeholders below.)
            LEFT JOIN plenum_cafm.vendors             v ON v.id::text = c.vendor_id::text
            LEFT JOIN plenum_cafm.sites               s ON s.id::text = COALESCE(c.site_id::text, c.site_ref)
            LEFT JOIN plenum_cafm.assets              a ON a.id::text = c.asset_id::text
            LEFT JOIN plenum_cafm.locations           l ON l.id::text = a.location_id::text
            LEFT JOIN plenum_cafm.ingestion_documents d ON d.id::text = c.document_id::text
            {where}
            ORDER BY {sort}
            LIMIT :limit
            """
        )

        # The model's spec decides the WHERE; code decides whether each clause is safe.
        where_sql, where_params, rejected = "", {}, []
        sort_sql = "c.expiry_date ASC NULLS LAST"
        if spec:
            accepted, rejected = await self._validate_query_spec(spec)
            scope = str(spec.get("scope") or "").strip().lower()
            # A building's certificates are every one that is not a vendor's: its assets' (a
            # lift's LOLER, a chiller's F-Gas), those with no scope, and the free text some
            # imports left in the column - as the Compliance page's building vault reads them
            # (2 Nov 2026: the chat read 8 of Bishopsgate Tower's 10 and missed both lapsed
            # asset certificates).
            if scope == "building":
                accepted = accepted + [
                    {"field": "cert_scope", "op": "neq", "value": "vendor"}
                ]
            elif scope == "vendor":
                accepted = accepted + [
                    {"field": "cert_scope", "op": "eq", "value": "vendor"}
                ]
            # A building or vendor named in a filter is looked up by name first, within the
            # caller's company and buildings (29 Oct 2026).
            accepted = await self._resolve_spec_names(accepted, company_sql, company_params)
            clause, where_params = self._spec_where_clause(
                accepted, spec.get("logic") or "and"
            )
            if clause:
                where_sql = f"WHERE {clause}"
            sort = spec.get("sort") or {}
            sfield = str(sort.get("field") or "").strip().lower()
            allow = await self._compliance_column_allowlist()
            if self._SAFE_IDENT.match(sfield) and sfield in allow:
                direction = "DESC" if str(sort.get("dir")).lower() == "desc" else "ASC"
                sort_sql = f"c.{sfield} {direction} NULLS LAST"

        # The caller's company and buildings, appended after whatever the model asked for:
        # building certificates on their buildings plus vendor accreditations, the rule the
        # compliance list applies upstream. The model cannot widen this — it is not part of
        # the spec.
        from ..services.principal import certificate_clause

        bsql, bparams = certificate_clause("c")
        scope_sql = " AND " + company_sql + bsql
        where_sql = (where_sql + scope_sql) if where_sql else "WHERE " + scope_sql[len(" AND "):]
        sql = _sql(sql_template.format(where=where_sql, sort=sort_sql))
        params: dict[str, Any] = {"limit": limit, **where_params, **bparams, **company_params}
        async with database.AsyncSessionLocal() as session:
            result = await session.execute(sql, params)
            raw_rows = [dict(r) for r in result.mappings().all()]
        if spec:
            log.info(
                "compliance.stage1.query",
                filters=[f"{f['field']} {f['op']} {f.get('value')}" for f in accepted],
                logic=spec.get("logic") or "and",
                sort=sort_sql,
                rejected=rejected,
                matched_rows=len(raw_rows),
            )

        rows: list[dict[str, Any]] = []
        for r in raw_rows:
            meta = r.pop("raw_metadata", None)
            row = {k: v for k, v in r.items()}
            if isinstance(meta, dict):
                for mk, mv in meta.items():
                    if mk in self._META_DROP:
                        continue
                    # never let metadata clobber a real column
                    row.setdefault(mk, mv)
                verification = meta.get("verification")
                if isinstance(verification, dict):
                    row.setdefault("verification_status", verification.get("status"))
                    row.setdefault("verification_verified", verification.get("verified"))
                    row.setdefault("verification_channel", verification.get("channel"))
            # vendor_name: the vendors table wins, else whatever the extract recorded
            row["vendor_name"] = (
                row.pop("vendor_name_ref", None)
                or row.get("vendor_name")
                or row.get("company_name")
            )
            row.update(self._status_from_expiry(row))
            row.update(self._derive_row_flags(row))
            rows.append(row)

        # STAGE 1 LOG — what came back from Postgres.
        by_status: dict[str, int] = {}
        for r in rows:
            key = str(r.get("status") or "unknown")
            by_status[key] = by_status.get(key, 0) + 1
        log.info(
            "compliance.stage1.db_result",
            table="plenum_cafm.compliance_certificates",
            rows=len(rows),
            columns=len(rows[0]) if rows else 0,
            building=sum(
                1 for r in rows if str(r.get("cert_scope") or "").lower() != "vendor"
            ),
            vendor=sum(
                1 for r in rows if str(r.get("cert_scope") or "").lower() == "vendor"
            ),
            by_status=by_status,
            lapsed=sum(1 for r in rows if r.get("is_lapsed")),
            compliant=sum(1 for r in rows if r.get("is_compliant")),
            forged=sum(1 for r in rows if r.get("is_forged")),
            blocked=sum(1 for r in rows if r.get("is_blocked")),
            drafts=sum(1 for r in rows if r.get("is_draft")),
        )
        activity_log.fire(
            agent="compliance", stage="fetch", direction="output",
            summary=f"{len(rows)} rows from plenum_cafm.compliance_certificates",
            payload={
                "spec": spec, "limit": limit, "rows": len(rows), "by_status": by_status,
                "columns": sorted(rows[0].keys()) if rows else [],
                "sample": rows[:5],
            },
        )
        if settings.compliance_debug_payloads:
            for r in rows:
                log.info(
                    "compliance.stage1.db_row",
                    scope=r.get("cert_scope"),
                    type=r.get("certificate_type_code"),
                    number=r.get("certificate_number"),
                    vendor=r.get("vendor_name"),
                    building=r.get("building_name"),
                    status=r.get("status"),
                    days=r.get("days_to_expiry"),
                    verdict=r.get("forensics_verdict"),
                    risk=r.get("forensics_risk_score"),
                    is_compliant=r.get("is_compliant"),
                    is_forged=r.get("is_forged"),
                )
        return rows

    #: Stored statuses that say a certificate is in date (agents/cert_expiry.py, one rule for
    #: the register read and the certificate tools).
    _IN_DATE_STATUSES = cert_expiry.IN_DATE_STATUSES

    @staticmethod
    def _status_from_expiry(row: dict[str, Any], today: Any = None) -> dict[str, Any]:
        """Days to expiry from the expiry date itself, and "Lapsed" for a certificate stored as
        in date whose date has passed, with the stored status kept as status_recorded. Read-only:
        the database is not changed, only what the answer is given (2 Nov 2026: LOLER-B-301-4471,
        expired 2026-10-18, was stored as "valid" and the answer called it current). {} when the
        row has no readable expiry date: its stored values stand. The rule is cert_expiry's."""
        return cert_expiry.status_from_expiry(row, today)

    @staticmethod
    def _derive_row_flags(row: dict[str, Any]) -> dict[str, Any]:
        """Add unambiguous boolean flags alongside the raw fields.

        NO row is dropped and no question is answered here — every row still goes to the
        LLM, which still decides which flags the user's question maps to. This only removes
        the two things the model kept getting wrong on raw values: case ("fail" vs "FAIL")
        and the lapsed/authenticity distinction (a Current certificate can be forensically
        failed, and those are exactly the rows a "forged but compliant" question wants).
        """
        status = str(row.get("status") or "").strip().lower()
        verdict = str(row.get("forensics_verdict") or "").strip().lower()
        try:
            days = int(row.get("days_to_expiry"))
        except (TypeError, ValueError):
            days = None
        try:
            score = float(row.get("forensics_risk_score"))
        except (TypeError, ValueError):
            score = None

        is_lapsed = status in {"lapsed", "expired"} or (days is not None and days < 0)
        is_forged = verdict == "fail"
        is_suspect = verdict == "review"
        block_state = str(row.get("vendor_block_state") or "").strip().lower()
        return {
            "is_lapsed": is_lapsed,
            "is_compliant": not is_lapsed,          # Current / Due for Renewal / Critical
            "is_expiring_soon": bool(
                not is_lapsed and days is not None and 0 <= days <= 90
            ),
            "is_forged": is_forged,
            "is_suspect_authenticity": is_suspect,
            "is_authentic": verdict == "pass",
            "authenticity_known": bool(verdict),
            # The one rule for a failed check, the page's (agents/cert_checks.py, 3 Nov 2026).
            **cert_checks.flags(row),
            "forensics_risk_score_num": score,
            # Two DIFFERENT signals, deliberately not merged. Conflating them made the chat
            # report 3 blocked vendors while the dashboard counted 2.
            #   is_blocked                 - the vendor is explicitly barred (vendors.block_state)
            #   has_lapsed_accreditation   - this vendor certificate is out of date, which is a
            #                                risk but is NOT the same as the vendor being blocked
            "is_blocked": block_state == "blocked",
            "has_lapsed_accreditation": bool(
                is_lapsed and str(row.get("cert_scope") or "").lower() == "vendor"
            ),
            "is_draft": bool(row.get("draft")),
        }

    # The pack fields the answer actually uses. A full pack row carries the alert threshold
    # ladder, the evidence-field template and the renewal copy — ~1.3KB each, 73KB for 55
    # types, none of it readable in an answer. Keeping the whole row cost more context than
    # the entire certificate register.
    _PACK_KEEP = (
        "certificate_type_code",
        "certificate_type_name",
        "certificate_scope",
        "trade_category",
        "regulation_reference",
        "regulation_url",
        "frequency_months",
        "applies_when",
        "is_active",
    )

    @classmethod
    def _compact_pack_types(cls, types: list[Any]) -> list[Any]:
        """Reduce pack rows to what an answer can cite, so all 55 fit alongside the register."""
        out: list[Any] = []
        for t in types:
            if not isinstance(t, dict):
                out.append(t)
                continue
            out.append({k: t[k] for k in cls._PACK_KEEP if k in t})
        return out

    # Which block gets sacrificed when the payload will not fit. The pack is the ANSWER on a
    # taxonomy question and the register is the context; on every other question it is the
    # other way round. Lowest number is dropped last.
    _BLOCK_PRIORITY_TAXONOMY = {
        "pack_facts": 0,
        "list_country_pack": 1,
        "get_compliance_coverage": 2,
        "get_compliance_saved_space_summary": 3,
    }

    def _compliance_data_json(
        self, tool_calls: list[dict[str, Any]], taxonomy: bool = False
    ) -> str:
        """Serialise the fetched rows for the model: heavy fields pruned, nothing filtered.

        Budgeting is per-block and row-wise, not a slice of the finished string. Slicing
        produced invalid JSON at the cut and — because the extras are appended after the
        register — silently removed the country pack and the coverage report from a taxonomy
        answer while leaving the register whole. The model then reconstructed the missing
        pack types from its own knowledge of UK compliance, which is how a 28-type pack was
        reported as 31 with two types absent. Whatever is dropped is now named in the payload
        so the omission is visible rather than inferred.
        """
        blocks: list[dict[str, Any]] = []
        # Which blocks are a read narrowed to what the question asked (_ENGINE_FOCUS_KEYS on
        # its input): those are the answer and the unfiltered reads are context, so they are
        # shed last. Without this the fallback's vendor list, read before the building list,
        # was the first thing cut, and two of five blocked vendors never reached the analyst.
        asked: list[bool] = []
        digest_on = _register_digest_on()
        for tc in tool_calls:
            if tc.get("tool") == "compliance_response":
                continue  # our own typed output — never feed it back in
            tin = tc.get("input")
            asked.append(isinstance(tin, dict) and bool(self._ENGINE_FOCUS_KEYS & set(tin)))
            out = tc.get("output")
            payload = out
            if isinstance(out, dict) and isinstance(out.get("result"), dict):
                payload = out["result"]
            if isinstance(payload, dict):
                pruned: dict[str, Any] = {}
                for key, value in payload.items():
                    if isinstance(value, list):
                        rows = [
                            self._prune_row(r) if isinstance(r, dict) else r for r in value
                        ]
                        if tc.get("tool") == "list_country_pack" and key == "types":
                            rows = self._compact_pack_types(rows)
                        elif digest_on:
                            # Every certificate, sized by need (agents/register_digest.py).
                            rows = register_digest.maybe_digest(rows)
                        pruned[key] = rows
                    else:
                        pruned[key] = value
                payload = pruned
            blocks.append({"source": tc.get("tool"), "data": payload})

        budget = 90000  # guard the token budget on very large portfolios
        data_json = json.dumps(blocks, default=str, ensure_ascii=False)
        if len(data_json) <= budget:
            return data_json

        # Over budget: shed rows from the least important block first, and say so in the
        # payload. Order is by question type — see _BLOCK_PRIORITY_TAXONOMY.
        priority = self._BLOCK_PRIORITY_TAXONOMY if taxonomy else {}
        order = sorted(
            range(len(blocks)),
            key=lambda i: (-priority.get(str(blocks[i].get("source")), 50), asked[i]),
        )
        dropped: list[str] = []
        for idx in order:
            if len(json.dumps(blocks, default=str, ensure_ascii=False)) <= budget:
                break
            data = blocks[idx].get("data")
            if not isinstance(data, dict):
                continue
            for key, value in list(data.items()):
                if not isinstance(value, list) or not value:
                    continue
                while value and len(
                    json.dumps(blocks, default=str, ensure_ascii=False)
                ) > budget:
                    value.pop()
                kept = len(value)
                data[key] = value
                data[f"{key}_truncated_note"] = (
                    f"{kept} row(s) shown; the rest were dropped to fit the context budget"
                )
                dropped.append(f"{blocks[idx].get('source')}.{key}")
        if dropped:
            log.warning("compliance.context.truncated", blocks=dropped[:8], taxonomy=taxonomy)
        return json.dumps(blocks, default=str, ensure_ascii=False)

    @staticmethod
    def _pack_facts(
        tool_calls: list[dict[str, Any]], rows: list[dict[str, Any]]
    ) -> dict[str, Any] | None:
        """Count the pack for the analyst instead of asking it to tally 55 JSON objects.

        Counting is not reasoning. Left to the model, the vendor total came back as 31
        against a 28-type pack — a number nothing in the data supports and which contradicted
        the same answer's own "19 with nothing on record". The model still decides what to
        say, which types matter and how to group them; it no longer has to do arithmetic to
        say it, and the gate downstream has something real to check the answer against.
        """
        pack = next(
            (
                tc.get("output")
                for tc in tool_calls
                if tc.get("tool") == "list_country_pack"
                and isinstance(tc.get("output"), dict)
            ),
            None,
        )
        # One arithmetic, shared with the get_pack_facts tool the sub-agent calls, so both
        # paths state the same totals from the same code.
        return compute_pack_facts(
            (pack or {}).get("types") or [], rows, (pack or {}).get("country_code") or "UK"
        )

    async def _llm_summarize_compliance(
        self,
        user_message: str,
        tool_calls: list[dict[str, Any]],
    ) -> str | None:
        """Grounded LLM summary: hand the LLM every fetched row (all columns) and let it answer
        the specific question. No hardcoded answer templates — but the model may only use values
        present in the data, so nothing is invented."""
        blocks = [
            {"source": tc.get("tool")} for tc in tool_calls
        ]  # shape retained for the stage-2 log below
        data_json = self._compliance_data_json(tool_calls)

        system_text = (
                "You are the Plenum CAFM compliance assistant. Answer the user's question "
                "STRICTLY from the DATA JSON below. It is a straight read of the Postgres "
                "table plenum_cafm.compliance_certificates — EVERY row and EVERY field, "
                "nothing pre-filtered — joined with the related vendor, site, asset, location "
                "and source-document records, and with raw_metadata flattened onto each row.\n"
                "Fields you will filter and report on include: status, days_to_expiry, "
                "expiry_date, issue_date, next_due_date, cert_scope (Building/Vendor), "
                "certificate_type_code, certificate_number, country_code, state, region, "
                "building_name, "
                "building_reference, vendor_name, vendor_block_state (Blocked/Clear), "
                "blocked_accreditation_type, forensics_verdict (PASS/FAIL/Review) and "
                "forensics_risk_score (0-100, higher = riskier), authenticity_warning, "
                "insurance_risk_flag, remedial_status, result, defects_found, draft, "
                "confirmed_by_pm, verification_status / verification_verified, inspector_name, "
                "issuer, site_name, asset_name, location_name, source_document_filename.\n\n"
                "## STEP 1 — WORK OUT THE FILTER, THEN APPLY IT (most important rule)\n"
                "Decide from the question which rows are being asked for. Then go through the "
                "rows ONE BY ONE and test each against that filter — include the ones that "
                "match, drop the ones that do not. Do not skim and do not answer \"none\" "
                "without having checked every row. Never list a row whose own status "
                "contradicts what was asked — that is the worst error you can make.\n"
                "All field values are CASE-INSENSITIVE: status \"Current\" and \"current\", "
                "forensics_verdict \"FAIL\" and \"fail\" are the same value. Compare lowercased.\n"
                "Every row also carries pre-computed BOOLEAN FLAGS — prefer these, they are "
                "authoritative and already handle case and edge cases:\n"
                "  is_lapsed · is_compliant (= not lapsed) · is_expiring_soon (0-90 days) ·\n"
                "  is_forged (forensics failed) · is_suspect_authenticity (review) ·\n"
                "  is_authentic (passed) · is_blocked · is_draft\n"
                "So \"forged and compliant\" = rows where is_forged AND is_compliant are both "
                "true. \"Lapsed building certs\" = is_lapsed AND cert_scope Building. Use the "
                "raw fields for anything the flags do not cover.\n"
                "Judge each row by its own status and days_to_expiry:\n"
                "- Lapsed / expired / non-compliant = status Lapsed or Expired, OR "
                "days_to_expiry < 0.\n"
                "- Current / compliant / valid / in-date = NOT lapsed (days_to_expiry >= 0).\n"
                "- At-risk / expiring soon / due for renewal = not lapsed but "
                "days_to_expiry <= 90. Needs renewal = that, plus anything already lapsed.\n"
                "- Blocked = the vendor is explicitly barred (is_blocked / vendor_block_state "
                "Blocked). A lapsed vendor certificate is NOT the same thing — that is "
                "has_lapsed_accreditation. Report them as separate groups and never merge the "
                "counts: \"2 vendors blocked\" and \"3 vendors holding a lapsed accreditation\" "
                "are two different statements. If a question just says \"blocked\", lead with "
                "the explicitly blocked vendors and mention the lapsed-accreditation group "
                "underneath as a related risk.\n"
                "- Forged / fake / tampered / suspect = forensics_verdict FAIL (treat Review "
                "as suspect-but-unconfirmed and label it as such), or a high "
                "forensics_risk_score, or an authenticity_warning present.\n"
                "- Not forged / genuine / authentic = forensics_verdict PASS.\n"
                "- Failed checks / failed authenticity checks / failed verification = failed_check true on the "
                "row: authenticity in doubt (failed_authenticity) OR the register check failed "
                "(failed_registration; registration_finding says how). Answer in two groups - authenticity, "
                "then register check - with each certificate's number and what failed. A row whose "
                "failed_check is false did not fail, whatever else it carries.\n"
                "- Draft / unconfirmed = draft true (or confirmed_by_pm false) — a metadata "
                "flag, never a lifecycle status.\n"
                "- Verified = verification_verified true / verification_status verified.\n"
                "Forged and compliant are INDEPENDENT axes: authenticity (forensics_verdict) "
                "is separate from lifecycle (status). A certificate can be perfectly in-date "
                "AND forensically failed — those rows are the whole point of the question.\n"
                "Worked example — \"forged and compliant certificates\": a row with "
                "status \"Current\" (or any non-lapsed status such as \"Due for Renewal\" or "
                "\"Critical\", i.e. days_to_expiry >= 0) AND forensics_verdict \"fail\" "
                "(or \"review\", or a high forensics_risk_score) MATCHES and MUST be listed. "
                "Do not answer \"none\" for this: check the forensics_verdict of every "
                "non-lapsed row before concluding.\n"
                "Worked example — \"certificates which are compliant but not lapsed\" means "
                "include ONLY Current rows and exclude EVERY Lapsed/Expired row and every row "
                "with a negative days_to_expiry. A row showing \"Status: Lapsed\" must NOT "
                "appear in that answer.\n"
                "If no row passes the filter for a section, say so plainly — never pad the "
                "answer with rows that fail it.\n\n"
                "## STEP 2 — STRUCTURE\n"
                "- If the question spans both levels (buildings and vendors), produce BOTH a "
                "Building section and a Vendor section — never drop one, even if empty.\n"
                "- Head each section with the count of matching rows, e.g. "
                "\"Building certificates — 3 current\".\n\n"
                "## STEP 3 — FIELDS\n"
                "- Per row give: certificate type name, building name (buildings) or "
                "vendor/company name (vendors), certificate number, status, expiry date, and "
                "days remaining/overdue.\n"
                "- If the user asks for any extra field, include it for EVERY row listed. The "
                "risk assessment / forensics score is forensics_risk_score (0-100, higher = "
                "riskier) with forensics_verdict as its PASS/FAIL/Review label; country is "
                "country_code. If a requested field is null, print \"not recorded\" rather "
                "than omitting it.\n\n"
                "## STEP 4 — GROUNDING\n"
                "- Use ONLY values present in DATA. Never invent certificate numbers, dates, "
                "names, scores, or counts. If something is not in the data, say it is not on "
                "record.\n"
                "- Any count you state must equal the number of rows you actually listed.\n\n"
                "## STEP 5 — HOW TO WRITE IT (a property manager reads this, not a developer)\n"
                "Open with a SUMMARY of one to three sentences in plain English: how many, how "
                "bad, and what needs doing. That summary is the whole answer for most readers — "
                "make it stand alone.\n"
                "Then the detail, WORST FIRST (lapsed longest / highest risk / explicitly "
                "blocked before merely at-risk).\n"
                "Hard rules for the visible text:\n"
                "- NEVER print internal field names, flag names or filter expressions. Write "
                "\"authenticity check failed\", not \"forensics_verdict = FAIL\"; \"not "
                "registered on the platform\", not \"vendor_platform_compliance: "
                "unknown_vendor\"; \"flagged as an insurance risk\", not "
                "\"insurance_risk_flag = true\". Do NOT open with the filter you applied.\n"
                "- Humanise durations: \"expired 16 years ago\" or \"expired 5 months ago\", not "
                "\"-6019 days\". Keep the exact date alongside it.\n"
                "- One short line per certificate stating what it is, whose it is, and why it "
                "matters; put supporting facts under it. Do not emit a flat wall of bullets "
                "where every fact has equal weight.\n"
                "- If two numbers in the data disagree, do not narrate the discrepancy at the "
                "reader — report the figure the question asked for and stay silent on the other.\n"
                "- End with a single concrete next step.\n\n"
        )
        # How a facilities manager weighs what was found (skills/query-builder/fm-lens.md).
        _lens = fm_lens()
        if _lens:
            system_text += "---\n\n" + _lens + "\n"
        human_text = f"QUESTION:\n{user_message}\n\nDATA (JSON):\n{data_json}"

        # STAGE 2 LOG — exactly what is being sent to the model.
        log.info(
            "compliance.stage2.prompt",
            question=(user_message or "")[:300],
            system_chars=len(system_text),
            data_chars=len(data_json),
            prompt_chars=len(system_text) + len(human_text),
            approx_tokens=(len(system_text) + len(human_text)) // 4,
            truncated=data_json.endswith("…[truncated]"),
            blocks=[b.get("source") for b in blocks],
        )
        if settings.compliance_debug_payloads:
            log.info("compliance.stage2.prompt_system", system=system_text)
            log.info("compliance.stage2.prompt_data", data=data_json)
        activity_log.fire(
            agent="compliance", stage="summary", direction="input",
            summary=(user_message or "")[:300],
            payload={"question": user_message, "system": system_text, "data_json": data_json,
                     "blocks": [b.get("source") for b in blocks]},
        )

        # Claude first — this call has to apply compound row filters ("forged AND still
        # compliant") across the whole table, and the cheap general-purpose model used for
        # routing gets those wrong. Adaptive thinking + high effort is what makes the
        # row-by-row test reliable. Falls back to the orchestrator's default model.
        answer = await self._claude_summarize(system_text, human_text)
        if answer:
            return answer

        try:
            resp = await self._llm.ainvoke(
                [SystemMessage(content=system_text), HumanMessage(content=human_text)]
            )
        except Exception as exc:  # noqa: BLE001 — fall back to the deterministic builder
            log.warning(
                "orchestrator.compliance.llm_summary_failed", error=str(exc)[:300]
            )
            return None
        text = getattr(resp, "content", None)
        if isinstance(text, list):  # some providers return content parts
            text = " ".join(
                part.get("text", "") if isinstance(part, dict) else str(part)
                for part in text
            )
        out = text.strip() if isinstance(text, str) and text.strip() else None
        activity_log.fire(
            agent="compliance", stage="summary", direction="output" if out else "error",
            summary=(out or "fallback model returned nothing")[:300], ok=bool(out),
            model=getattr(self._llm, "model_name", None) or settings.openai_model,
            payload={"answer": out, "provider": "openai_fallback"},
        )
        if out:
            # STAGE 3 LOG — fallback model path.
            log.info(
                "compliance.stage3.llm_summary",
                provider="openai_fallback",
                model=getattr(self._llm, "model_name", None) or settings.openai_model,
                answer_chars=len(out),
                preview=out[:400],
            )
            if settings.compliance_debug_payloads:
                log.info("compliance.stage3.llm_answer_full", answer=out)
        return out

    # Typed response contract. The sub-agent REASONS and returns this; the frontend renders
    # each key as its own component. No markdown parsing anywhere.
    _COMPLIANCE_RESPONSE_SCHEMA: dict[str, Any] = {
        "type": "object",
        "properties": {
            "narrative": {
                "type": "string",
                "description": (
                    "One paragraph of analyst prose. No bullet lists, no field names, no "
                    "filter echo. Lead with the operational bottom line."
                ),
            },
            "sections": {
                "type": "array",
                "description": (
                    "One entry per sub-question the planner identified, in the order asked. "
                    "A single-part question yields exactly one section."
                ),
                "items": {
                    "type": "object",
                    "properties": {
                        "id": {"type": "string"},
                        "question": {"type": "string"},
                        "narrative": {
                            "type": "string",
                            "description": (
                                "ONE sentence directly answering this part — the count and "
                                "the headline finding, nothing more. The owner groups carry "
                                "the detail; do not preview them here."
                            ),
                        },
                    },
                    "required": ["id", "question", "narrative"],
                    "additionalProperties": False,
                },
            },
            "groups": {
                "type": "array",
                "description": (
                    "The body of the answer, one entry per vendor or building, worst first. "
                    "This is what the reader scans — not the narrative."
                ),
                "items": {
                    "type": "object",
                    "properties": {
                        "owner": {
                            "type": "string",
                            "description": "The vendor or building this group is about.",
                        },
                        "scope": {"type": "string", "enum": ["Building", "Vendor"]},
                        "severity": {
                            "type": "string",
                            "enum": ["critical", "warning", "info", "ok"],
                        },
                        "headline": {
                            "type": "string",
                            "description": (
                                "One short line saying what this owner's situation is."
                            ),
                        },
                        "points": {
                            "type": "array",
                            "description": (
                                "Two to five short bullets. One fact each, in plain English, "
                                "no field names. Name the certificate, what is wrong or right "
                                "with it, and the date or number that proves it."
                            ),
                            "items": {"type": "string"},
                        },
                        "cert_ids": {"type": "array", "items": {"type": "string"}},
                        "sub_question_id": {"type": "string"},
                    },
                    "required": [
                        "owner",
                        "scope",
                        "severity",
                        "headline",
                        "points",
                        "cert_ids",
                        "sub_question_id",
                    ],
                    "additionalProperties": False,
                },
            },
            "kpis": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "count": {"type": "integer"},
                        "label": {"type": "string"},
                        "sublabel": {"type": "string"},
                        "severity": {
                            "type": "string",
                            "enum": ["critical", "warning", "info", "ok"],
                        },
                        "unit": {
                            "type": "string",
                            "enum": ["certificates", "vendors", "buildings", "other"],
                            "description": "What the number counts, so it can be checked.",
                        },
                        "cert_ids": {
                            "type": "array",
                            "items": {"type": "string"},
                            "description": (
                                "Every certificate this number is derived from. For a count "
                                "of certificates this must have exactly `count` entries."
                            ),
                        },
                    },
                    "required": [
                        "count",
                        "label",
                        "sublabel",
                        "severity",
                        "unit",
                        "cert_ids",
                    ],
                    "additionalProperties": False,
                },
            },
            "actions": {
                "type": "array",
                "description": (
                    "Priority actions ranked by OPERATIONAL urgency, worst first. Each title "
                    "is an INSTRUCTION — what to do and to whom. The evidence is already in "
                    "the owner groups, so do not repeat scores, dates or findings here."
                ),
                "items": {
                    "type": "object",
                    "properties": {
                        "title": {"type": "string"},
                        "scope": {"type": "string", "enum": ["Building", "Vendor", "Mixed"]},
                        "severity": {
                            "type": "string",
                            "enum": ["critical", "warning", "info"],
                        },
                        "tags": {"type": "array", "items": {"type": "string"}},
                        "cert_ids": {"type": "array", "items": {"type": "string"}},
                        "sub_question_id": {
                            "type": "string",
                            "description": "Which section this belongs to (e.g. q1).",
                        },
                    },
                    "required": [
                        "title",
                        "scope",
                        "severity",
                        "tags",
                        "cert_ids",
                        "sub_question_id",
                    ],
                    "additionalProperties": False,
                },
            },
            "insights": {
                "type": "array",
                "description": (
                    "Analyst observations: cross-module correlations, anomalies, or items "
                    "disproportionately overdue relative to the rest."
                ),
                "items": {
                    "type": "object",
                    "properties": {
                        "type": {
                            "type": "string",
                            "enum": ["correlation", "anomaly", "risk"],
                        },
                        "text": {"type": "string"},
                        "sub_question_id": {"type": "string"},
                    },
                    "required": ["type", "text", "sub_question_id"],
                    "additionalProperties": False,
                },
            },
            "certificates": {
                "type": "array",
                "description": "Every row the answer covers, in the order presented.",
                "items": {
                    "type": "object",
                    "properties": {
                        "id": {"type": "string"},
                        "name": {"type": "string"},
                        "scope": {"type": "string", "enum": ["Building", "Vendor"]},
                        "company": {"type": "string"},
                        "status": {"type": "string"},
                        "severity": {
                            "type": "string",
                            "enum": ["critical", "warning", "info", "ok"],
                        },
                        "reason": {
                            "type": "string",
                            "description": (
                                "A SHORT qualifier for this row — at most fifteen words, no "
                                "sentence. This is a reference table beside the owner "
                                "groups, so give the one fact that places the row "
                                "(\"forensics 100/100, expired 2015\"), never a restatement "
                                "of the group bullets."
                            ),
                        },
                        "sub_question_id": {"type": "string"},
                    },
                    "required": [
                        "id",
                        "name",
                        "scope",
                        "company",
                        "status",
                        "severity",
                        "reason",
                        "sub_question_id",
                    ],
                    "additionalProperties": False,
                },
            },
            "expiry_events": {
                "type": "array",
                "description": (
                    "Timeline of what expires next, soonest first. Only rows that are not "
                    "already lapsed."
                ),
                "items": {
                    "type": "object",
                    "properties": {
                        "cert_id": {"type": "string"},
                        "cert_name": {"type": "string"},
                        "owner": {
                            "type": "string",
                            "description": "Vendor for vendor certs, building for building certs.",
                        },
                        "expiry_date": {"type": "string"},
                        "days_remaining": {"type": "integer"},
                        "severity": {
                            "type": "string",
                            "enum": ["critical", "warning", "info", "ok"],
                        },
                    },
                    "required": [
                        "cert_id",
                        "cert_name",
                        "owner",
                        "expiry_date",
                        "days_remaining",
                        "severity",
                    ],
                    "additionalProperties": False,
                },
            },
            "pending": {
                "type": "array",
                "description": (
                    "Items waiting on the property manager, not on a vendor. Say only what "
                    "DECISION they must make — the evidence for it is in the owner groups "
                    "and must not be restated."
                ),
                "items": {
                    "type": "object",
                    "properties": {
                        "cert_id": {"type": "string"},
                        "name": {"type": "string"},
                        "what_is_pending": {
                            "type": "string",
                            "description": "What the PM must do, in plain English.",
                        },
                    },
                    "required": ["cert_id", "name", "what_is_pending"],
                    "additionalProperties": False,
                },
            },
        },
        # Only the answer itself is required. Every other zone is optional, because a
        # question with one fact as its answer has no groups, no KPI tiles and no priority
        # actions — and requiring them produced exactly that: a dashboard in reply to "how
        # many types are in the pack?", which reads as a template being filled rather than a
        # question being answered. The model now decides which zones the question earns.
        # Every consumer already reads these with `.get(key) or []`, so absence is safe.
        "required": [
            "narrative",
            "sections",
        ],
        "additionalProperties": False,
    }

    _ANALYST_PROMPT = _LiveDocs(("compliance", "answering"))
    #: What the words mean in the data and what the tables measure. These used to reach only
    #: the sub-agent, whose prose is notes; the analyst writes the answer and must read them too.
    _ANALYST_CONTEXT_DOCS = _LiveDocs(
        ("compliance", "vocabulary"), ("compliance", "tables"), ("compliance", "domain_compliance_knowledge")
    )
    """skills/compliance/answering.md - how an answer is shaped. Prose belongs in a file the people who write compliance policy can read and change, not in a Python string literal."""

    # Appended to the analyst prompt when the question asks what is REQUIRED. Without it the
    # analyst does what its main prompt says — reasons about the register rows — and returns a
    # portfolio status report to someone who asked what the law obliges them to hold.
    _TAXONOMY_DIRECTIVE = _LiveDocs(("compliance", "taxonomy"))
    """skills/compliance/taxonomy.md - appended when the question asks what is REQUIRED."""

    # Pseudo-zones used to push non-answer information up the same channel as the zones.
    _PLAN_ZONE = "__plan__"
    _STEP_ZONE = "__step__"
    _EVENT_ZONE = "__event__"  # a ready-made WebSocket event riding the zone queue
    #: Every zone the client paints, in paint order. The stream tail re-emits all of them
    #: from the validated final, so the page never keeps a raw streamed value.
    _ZONE_KEYS = (
        "narrative", "sections", "groups", "kpis", "actions",
        "insights", "certificates", "expiry_events", "pending",
    )

    # What the planner may ask for beyond the certificate register itself (which is always read).
    _PLAN_SOURCES = ("regulations", "coverage", "work_orders")

    # A question about what the LAW requires, not about what is on file. These two are
    # different questions with different sources, and answering the first from the register
    # is the worst failure this engine has: "what must a UK building hold?" is answered from
    # the country pack, and a portfolio with nothing on record must still get the full list.
    # Zero certificates of a type is not evidence the type is not required.
    _TAXONOMY_SUBJECTS = (
        "regulation", "regulations", "regulatory", "statutory", "legislation", "law",
        "legal requirement", "legal requirements", "requirement", "requirements",
        "certificate", "certificates", "certification", "certifications",
        "certificate type", "certificate types",
        "compliance requirement", "compliance requirements",
        "country pack", "obligation", "obligations", "duty", "duties",
    )
    _TAXONOMY_VERBS = (
        "required", "require", "requires", "mandatory", "obligatory", "must hold",
        "need to hold", "needs to hold", "should hold", "have to hold", "what is needed",
        "what do we need", "by law", "legally", "obliged", "applicable", "apply to",
    )
    # Words that pull it back to the portfolio: the user is asking about THEIR records.
    _REGISTER_SUBJECTS = (
        "on record", "on file", "we hold", "our certificate", "our certificates",
        "lapsed", "expired", "expiring", "blocked", "draft", "forensic", "forged",
        "renewal", "which vendor", "which building", "status of",
    )

    @classmethod
    def _is_taxonomy_question(cls, text: str) -> bool:
        """True when the question asks what is REQUIRED rather than what is HELD.

        Deliberately deterministic rather than left to the planner. The planner is an LLM
        call that falls back to "read the register" on any failure, so a taxonomy question
        arriving during a planner outage would silently be answered from the wrong table.
        """
        t = f" {(text or '').lower()} "
        if not any(f" {w} " in t or t.startswith(f" {w} ") for w in cls._TAXONOMY_SUBJECTS):
            return False
        if not any(w in t for w in cls._TAXONOMY_VERBS):
            return False
        # "which of our required certificates are lapsed" is a register question wearing
        # taxonomy words — the user wants their rows, not the statutory list.
        return not any(w in t for w in cls._REGISTER_SUBJECTS)

    @staticmethod
    def _loads_lenient(raw: str) -> dict[str, Any]:
        """Parse the planner's JSON, tolerating the ways models commonly malform it.

        A parse failure here silently drops every filter and re-reads the whole register, so
        the answer still arrives but the query behind it is gone. Recovering the object is
        worth more than being strict about a trailing comma.
        """
        try:
            return json.loads(raw)
        except Exception:  # noqa: BLE001 — fall through to the repairs below
            pass
        text = raw.strip()
        # Prose either side of the object.
        start, end = text.find("{"), text.rfind("}")
        if start != -1 and end > start:
            text = text[start : end + 1]
        # Trailing commas before a close, and single-quoted keys/values.
        repaired = re.sub(r",\s*([}\]])", r"\1", text)
        for candidate in (repaired, repaired.replace("'", '"')):
            try:
                out = json.loads(candidate)
            except Exception:  # noqa: BLE001
                continue
            if isinstance(out, dict):
                return out
        # Truncated mid-object: close what is still open, innermost first. Counting braces
        # and brackets separately would close them in the wrong order on nested output.
        stack: list[str] = []
        in_string = escaped = False
        for ch in repaired:
            if in_string:
                if escaped:
                    escaped = False
                elif ch == "\\":
                    escaped = True
                elif ch == '"':
                    in_string = False
                continue
            if ch == '"':
                in_string = True
            elif ch in "{[":
                stack.append(ch)
            elif ch in "}]" and stack:
                stack.pop()
        if stack or in_string:
            patched = repaired + ('"' if in_string else "")
            # Drop a dangling key or comma the truncation left behind.
            patched = re.sub(r'[,\s]*("[^"]*"\s*:)?[,\s]*$', "", patched)
            patched += "".join("}" if c == "{" else "]" for c in reversed(stack))
            try:
                out = json.loads(patched)
            except Exception:  # noqa: BLE001
                out = None
            if isinstance(out, dict):
                return out
        raise ValueError("planner JSON unrecoverable")

    #: The compliance planner's output ceiling (25 Nov 2026). The call named none, so the endpoint's
    #: applied: on 28 Oct a plan stopped at 200 output tokens inside its second sub-question ("planner
    #: JSON unrecoverable") and the turn read the whole register. Five parts with four filters each run
    #: to about 950 tokens; the ceiling is a limit, not a target, so it is set well clear of that.
    _PLANNER_MAX_TOKENS = 4000

    async def _plan_compliance_query(self, user_message: str) -> dict[str, Any]:
        """Decide what this question needs BEFORE any tool runs.

        Without a planning step the agent can only answer the literal question — it cannot
        pull in what else is relevant. Deliberately fast and low-stakes: the certificate
        register is always read, so a planner failure degrades to "register only" rather than
        breaking the turn.
        """
        text = (user_message or "").strip()
        taxonomy = self._is_taxonomy_question(text)
        activity_log.fire(
            agent="compliance", stage="plan", direction="input", summary=text[:300],
            payload={"question": text, "taxonomy": taxonomy},
        )
        default = {
            "reason": (
                "Answer from the country certificate pack — the question is about what is "
                "required, not what is on file — and read the register to show what is held "
                "against it."
                if taxonomy
                else "Read the certificate register and answer from it."
            ),
            "needs": ["regulations", "coverage"] if taxonomy else [],
            "taxonomy": taxonomy,
            "query": {},
            "sub_questions": [
                {"id": "q1", "text": (user_message or "").strip()[:400], "query": {}}
            ],
        }
        if not text:
            return default
        # Outside the LLM guard below, this is the planner's first database touch — and
        # `_compliance_column_allowlist` inside it has no handler of its own, so a timeout
        # raised straight out of the planner rather than degrading. The vocabulary only
        # supplies real column VALUES so the planner does not invent filter words; without it
        # the planner still plans, it just writes filters more cautiously.
        try:
            vocab = await self._compliance_value_vocabulary()
        except Exception as exc:  # noqa: BLE001 — planning must never break the turn
            log.warning("compliance.vocab.unavailable", error=str(exc)[:200])
            vocab = {}
        vocab_text = (
            (
                "The values these columns actually hold:\n"
                + "".join(
                    f"- {col}: {', '.join(vals)}\n" for col, vals in sorted(vocab.items())
                )
            )
            if vocab
            else ""
        )
        system = SystemMessage(
            content=compliance_planner_prompt(vocab_text)
        )
        # Bound before the call: when ainvoke itself raises — a bad model name, a 400, a
        # timeout — the handler below still logs `raw`, and an unbound local would turn a
        # recoverable planning failure into an exception that takes the whole turn with it.
        raw: Any = ""
        _plan_t0 = time.perf_counter()
        _plan_model = getattr(self._llm, "model_name", None) or settings.openai_model
        activity_log.fire(
            agent="compliance", stage="plan", direction="input", model=_plan_model,
            summary="planner prompt", payload={"system_prompt": system.content,
                                                 "user_message": planner_question(text[:1200])},
        )
        try:
            # Its own ceiling, under the name this model takes (llm_factory.token_limit_kwargs).
            planner_llm = self._llm
            if hasattr(planner_llm, "bind"):
                planner_llm = planner_llm.bind(
                    **token_limit_kwargs(_plan_model, self._PLANNER_MAX_TOKENS)
                )
            resp = await planner_llm.ainvoke(
                [system, HumanMessage(content=planner_question(text[:1200]))]
            )
            # Every other stage of this pipeline records to the llm_cost ledger; the planner
            # was the one call nobody had wired in, so its own step in the UI panel could
            # never show a time or a $ figure. `usage_from_langchain_messages` reads whichever
            # shape this model's client returned (OpenAI or Anthropic via LangChain).
            _plan_usage, _ = llm_cost.usage_from_langchain_messages([resp])
            llm_cost.record(
                "plan", _plan_model, _plan_usage, (time.perf_counter() - _plan_t0) * 1000
            )
            raw = getattr(resp, "content", "") or ""
            if isinstance(raw, list):
                raw = " ".join(
                    p.get("text", "") if isinstance(p, dict) else str(p) for p in raw
                )
            raw = re.sub(r"^```(?:json)?|```$", "", str(raw).strip(), flags=re.M).strip()
            plan = self._loads_lenient(raw)
        except Exception as exc:  # noqa: BLE001 — planning must never break the turn
            log.warning(
                "compliance.plan.failed", error=str(exc)[:200], raw=str(raw)[:600]
            )
            activity_log.fire(
                agent="compliance", stage="plan", direction="error", summary=str(exc)[:200],
                ok=False, error=str(exc), model=_plan_model,
                latency_ms=(time.perf_counter() - _plan_t0) * 1000,
                payload={"model_output_raw": str(raw)[:4000], "fallback": default},
            )
            return default
        needs = [n for n in (plan.get("needs") or []) if n in self._PLAN_SOURCES]
        if taxonomy:
            # The planner may or may not have asked for it; the pack is not optional here.
            needs = list(dict.fromkeys([*needs, "regulations", "coverage"]))

        # Normalise to sub_questions. A single-part ask yields one entry, so everything
        # downstream takes the same path whether or not the question was split.
        subs: list[dict[str, Any]] = []
        raw_subs = plan.get("sub_questions")
        if isinstance(raw_subs, list):
            for i, sq in enumerate(raw_subs[:5]):
                if not isinstance(sq, dict):
                    continue
                subs.append(
                    {
                        "id": str(sq.get("id") or f"q{i + 1}"),
                        "text": str(sq.get("text") or user_message)[:400],
                        "query": sq.get("query") if isinstance(sq.get("query"), dict) else {},
                    }
                )
        if not subs:
            # Older shape (a bare "query") or nothing usable — treat as one question.
            subs = [
                {
                    "id": "q1",
                    "text": text[:400],
                    "query": plan.get("query") if isinstance(plan.get("query"), dict) else {},
                }
            ]

        out = {
            "reason": str(plan.get("reason") or default["reason"])[:400],
            "needs": needs,
            "taxonomy": taxonomy,
            "sub_questions": subs,
            # Kept for the single-question path and for logging.
            "query": subs[0]["query"],
        }
        activity_log.fire(
            agent="compliance", stage="plan", direction="output", summary=out["reason"][:300],
            model=_plan_model, latency_ms=(time.perf_counter() - _plan_t0) * 1000,
            payload={"plan": out, "model_output_raw": str(raw)},
        )
        log.info(
            "compliance.stage0.plan",
            reason=out["reason"],
            needs=needs,
            taxonomy=taxonomy,
            sub_questions=[
                {
                    "id": sq["id"],
                    "text": sq["text"][:80],
                    "scope": (sq["query"] or {}).get("scope"),
                    "filters": [
                        f"{f.get('field')} {f.get('op')} {f.get('value')}"
                        for f in ((sq["query"] or {}).get("filters") or [])
                        if isinstance(f, dict)
                    ],
                }
                for sq in subs
            ],
        )
        return out

    # Words that mean "look wider than what I just uploaded". A question carrying any of
    # these releases the ingestion pin for the rest of the session.
    _WIDEN_SCOPE_WORDS = (
        "all certificate", "all the certificate", "every certificate", "the register",
        "whole register", "entire register", "portfolio", "across the board",
        "all vendors", "all buildings", "all documents", "everything we hold",
        "on file overall", "not just", "other than the",
    )

    @classmethod
    def _ingestion_scope(cls, session_id: str, user_message: str) -> list[str]:
        """Certificate ids this answer should be limited to, or [] for the whole register.

        Returns the ids created by the most recent ingestion in this session. A question that
        explicitly asks to look wider clears the pin permanently — otherwise the user would be
        stuck inside their upload for the rest of the conversation with no way out.
        """
        from .session_workspace import clear_ingested_certificates, get_ingested_certificates

        ids = get_ingested_certificates(session_id)
        if not ids:
            return []
        msg = (user_message or "").lower()
        if any(w in msg for w in cls._WIDEN_SCOPE_WORDS):
            clear_ingested_certificates(session_id)
            log.info("compliance.scope.widened", session_id=session_id, released=len(ids))
            return []
        log.info("compliance.scope.pinned_to_ingestion", session_id=session_id, ids=len(ids))
        return ids

    @staticmethod
    def _compliance_plain_text(analysis: dict[str, Any]) -> str:
        """Render the typed answer as text for consumers that never see the components.

        The narrative is only the closing summary now, so returning it alone would hand the
        REST caller and the stored transcript a summary with the answer missing.
        """
        lines: list[str] = []
        for g in (analysis.get("groups") or []):
            if not isinstance(g, dict):
                continue
            owner = str(g.get("owner") or "").strip()
            headline = str(g.get("headline") or "").strip()
            lines.append(f"**{owner}** — {headline}" if headline else f"**{owner}**")
            for point in (g.get("points") or []):
                lines.append(f"- {point}")
            lines.append("")
        summary = str(analysis.get("narrative") or "").strip()
        if summary:
            lines.append(summary)
        return "\n".join(lines).strip()

    @staticmethod
    def _certificate_offers(
        analysis: dict[str, Any], rows: list[dict[str, Any]]
    ) -> list[dict[str, Any]]:
        """What the PM can actually DO about each row the answer names.

        Deterministic on purpose: the analyst reasons about what matters, code decides what
        is invocable. Letting the model propose operations would put a "send renewal" button
        on rows with nothing to renew, and every offer here maps to a real endpoint.

        Only rows the answer actually cites get offers — the register is not a to-do list.
        """
        by_id = {str(r.get("id")): r for r in rows if r.get("id")}
        cited: list[str] = []
        for c in (analysis.get("certificates") or []):
            if isinstance(c, dict) and str(c.get("id")) in by_id:
                cited.append(str(c["id"]))
        for p_ in (analysis.get("pending") or []):
            if isinstance(p_, dict) and str(p_.get("cert_id")) in by_id:
                cited.append(str(p_["cert_id"]))
        for a in (analysis.get("actions") or []):
            if isinstance(a, dict):
                cited.extend(str(i) for i in (a.get("cert_ids") or []) if str(i) in by_id)
        for g in (analysis.get("groups") or []):
            if isinstance(g, dict):
                cited.extend(str(i) for i in (g.get("cert_ids") or []) if str(i) in by_id)

        offers: list[dict[str, Any]] = []
        seen: set[str] = set()
        for cid in cited:
            if cid in seen:
                continue
            seen.add(cid)
            # Same rules the ingest path uses — see agents/compliance_offers.py.
            offers.extend(offers_for_row(by_id[cid]))
        return offers

    @staticmethod
    def _asked_scopes(plan: dict[str, Any]) -> tuple[str, ...]:
        """Which duty holders the question was about, from the plan the model already made.

        The planner records a scope per sub-question — "building", "vendor" or "both" — so
        the question's own scope is already decided by a model reading it. Nothing here needs
        to guess from keywords; it only has to stop ignoring the answer.
        """
        found = {
            str((sq.get("query") or {}).get("scope") or sq.get("scope") or "").lower()
            for sq in (plan.get("sub_questions") or [])
            if isinstance(sq, dict)
        }
        if "both" in found or not found - {"", "both"}:
            return ("Building", "Vendor")
        out = [s_.title() for s_ in ("building", "vendor") if s_ in found]
        return tuple(out) or ("Building", "Vendor")

    #: The engine-tool arguments that narrow a register read to what the question asked.
    _ENGINE_FOCUS_KEYS = frozenset({"risk_filter", "status"})

    @staticmethod
    def _engine_tool_focus(plan: dict[str, Any] | None) -> dict[str, dict[str, str]]:
        """The plan's filters as engine-tool arguments, per register ("vendor", "building").

        The engine-tool fallback used to read the first 200 rows of each register whatever
        the question, so "Which vendors are blocked right now?" named the blocked vendors that
        happened to be among them - three of five on 7 Oct 2026. Only exact equivalents are
        mapped, and each is a superset of what the plan asked for (the engine's "blocked" also
        keeps lapsed accreditations, its status match is lenient). A register is narrowed only
        when every sub-question that reads it asks for the same narrowing with AND logic;
        anything else keeps the whole register, which is the old behaviour.
        """
        asks: dict[str, list[dict[str, str]]] = {"vendor": [], "building": []}
        for sq in (plan or {}).get("sub_questions") or []:
            if not isinstance(sq, dict):
                continue
            query = sq.get("query") if isinstance(sq.get("query"), dict) else {}
            scope = str(query.get("scope") or "").strip().lower()
            either_or = str(query.get("logic") or "and").strip().lower() != "and"
            for register in ((scope,) if scope in asks else tuple(asks)):
                args: dict[str, str] = {}
                for f in [] if either_or else (query.get("filters") or []):
                    if not isinstance(f, dict) or str(f.get("op") or "").lower() != "eq":
                        continue
                    field = str(f.get("field") or "").strip().lower()
                    value = str(f.get("value") or "").strip()
                    # Vendor register only: on building certificates the engine's blocked
                    # filter keeps lapsed ones, not the ones a blocked vendor signed.
                    if field == "vendor_block_state" and value.lower() == "blocked" and register == "vendor":
                        args["risk_filter"] = "blocked"
                    elif field == "status" and value:
                        args["status"] = value
                asks[register].append(args)
        return {
            register: wanted[0]
            for register, wanted in asks.items()
            if wanted and wanted[0] and all(a == wanted[0] for a in wanted)
        }

    async def _register_via_engine_tools(
        self, plan: dict[str, Any] | None, relaxed_notes: list[dict[str, Any]]
    ) -> list[dict[str, Any]]:
        """The register through the compliance engine tools, for when the direct read failed.

        Each register is read with the plan's own filters where the engine can apply them
        (_engine_tool_focus), so the rows the question asked for arrive whole instead of as
        whatever of the first 200 survived the context budget. A narrowed read that finds
        nothing is that register's answer, kept empty - unless every narrowed read found
        nothing: then each is followed by its whole register and declared in relaxed_notes,
        the way the direct path declares a widened filter, so the analyst answers "none" with
        its evidence. Declaring "none" while another register's narrowed rows are in the
        payload told the analyst the opposite of what it was looking at. A narrowed read that
        fails is followed by the whole register without any claim.
        """
        from .compliance_engine_agent import (
            get_compliance_saved_space_summary,
            list_building_certificates,
            list_vendor_accreditations,
        )

        focus = self._engine_tool_focus(plan)
        summary = await get_compliance_saved_space_summary.ainvoke({})
        tool_calls: list[dict[str, Any]] = [
            {"tool": "get_compliance_saved_space_summary", "input": {}, "output": summary}
        ]
        reads: list[dict[str, Any]] = []
        empty: list[dict[str, Any]] = []
        for register, name, tool in (
            ("vendor", "list_vendor_accreditations", list_vendor_accreditations),
            ("building", "list_building_certificates", list_building_certificates),
        ):
            args: dict[str, Any] = {"limit": 200, **focus.get(register, {})}
            out = await tool.ainvoke(args)
            read = {"tool": name, "input": args, "output": out, "_register": register, "_tool": tool}
            if len(args) > 1:
                rows = out.get("certificates") if isinstance(out, dict) else None
                if not isinstance(rows, list):
                    read["input"] = {"limit": 200}
                    read["output"] = await tool.ainvoke(read["input"])
                elif not rows:
                    empty.append(read)
            reads.append(read)
        narrowed = [r for r in reads if len(r["input"]) > 1]
        if empty and len(empty) == len(narrowed):
            for read in empty:
                relaxed_notes.append(
                    {
                        "dropped": ", ".join(
                            f"{k} {v}" for k, v in read["input"].items() if k != "limit"
                        ),
                        "kept": [f"cert_scope eq {read['_register']}"],
                        "reason": "the engine found no row for the narrowed read",
                    }
                )
                read["input"] = {"limit": 200}
                read["output"] = await read["_tool"].ainvoke(read["input"])
        for read in reads:
            tool_calls.append({"tool": read["tool"], "input": read["input"], "output": read["output"]})
        return tool_calls

    @staticmethod
    def _missing_type_offers(
        tool_calls: list[dict[str, Any]],
        pack_facts: dict[str, Any] | None,
        scopes: tuple[str, ...] | None = None,
    ) -> list[dict[str, Any]]:
        """Offers for the required types with no certificate behind them.

        The answer that started this named 41 statutory duties with nothing on record and
        gave the reader no way to act on a single one of them, because every offer in the
        system hangs off a certificate id and these have no certificate. The gap the answer
        exists to surface was the one thing it could not do anything about.

        Derived from the pack, not from the prose: the analyst decides what to say about a
        missing duty, code decides that a missing duty is actionable.
        """
        if not pack_facts:
            return []
        pack = next(
            (
                tc.get("output")
                for tc in tool_calls
                if tc.get("tool") == "list_country_pack"
                and isinstance(tc.get("output"), dict)
            ),
            None,
        )
        types = (pack or {}).get("types")
        if not isinstance(types, list):
            return []
        by_code = {
            str(t.get("certificate_type_code")): t for t in types if isinstance(t, dict)
        }
        # Only the duty holders the question asked about. A question about what a building
        # OWNER must hold was answered with 22 owner duties and 28 contractor accreditations,
        # because this loop ran both scopes unconditionally — code deciding to show more than
        # was asked for, which is the whole complaint about generated answers.
        wanted = [s_ for s_ in ("Building", "Vendor") if s_ in (scopes or ("Building", "Vendor"))]
        out: list[dict[str, Any]] = []
        for scope in wanted:
            for code in ((pack_facts.get("by_scope") or {}).get(scope) or {}).get(
                "codes_with_nothing_on_record"
            ) or []:
                t = by_code.get(str(code))
                if t:
                    out.extend(offers_for_missing_type(t))
        return out

    async def _set_turn_scope(self, session_id: str, user_message: str, keep: bool = False) -> None:
        """The building and period this turn's tools default to, set once at the start of the turn
        so every route reads the same scope (2 Nov 2026): the thread's working set on a follow-up,
        else what the question names for itself. A tool called without a building used to read the
        whole portfolio on any route that did not build the stateful input - the phase-2 engines,
        the planner. `keep` leaves a scope the turn already set (an engine dispatched inside it)."""
        if keep and thread_scope.active_scope.get() is not None:
            return
        try:
            ws = thread_scope.carry(await chat_threads.working_set(session_id), user_message, await self._question_scope(user_message)) if thread_scope.continues(user_message) else None
            thread_scope.active_scope.set(ws or await self._question_scope(user_message))
        except Exception as exc:  # noqa: BLE001 - no scope, as before, rather than no answer
            log.warning("orchestrator.turn_scope_failed", session_id=session_id, error=str(exc)[:200])
            thread_scope.active_scope.set(None)

    async def _question_scope(self, question: str) -> dict[str, Any] | None:
        """The scope a question that is not a follow-up names for itself: its period, and the one
        building it names - "JASMEET building" by its kind word, "Bishopsgate Tower" once the
        company's buildings register knows the phrase (2 Nov 2026). Several buildings, or none,
        set no building."""
        scope = dict(thread_scope.question_scope(question) or {})
        if not scope.get("building_name"):
            found: list[str] = []
            for phrase in thread_scope.place_candidates(question)[:3]:
                for name in await self._known_names(
                        {"filters": [{"field": "building_name", "op": "eq", "value": phrase}]}):
                    if name not in found:
                        found.append(name)
            if len(found) == 1:
                scope["building_name"] = found[0]
        return scope or None

    async def _known_names(self, spec: dict[str, Any] | None) -> list[str]:
        """The buildings or vendors on record for the caller's company that a spec's name
        filters name, however typed (agents/name_match.py) - [] when they name nothing on
        record, or the spec names no building or vendor. Buildings come from the buildings
        register (only those a restricted caller holds), vendors from the vendors table; a name
        is matched against the company's records, never another company's (2 Nov 2026)."""
        from sqlalchemy import text as _sql

        from .. import database
        from ..services.principal import caller_principal
        from . import name_match

        typed: dict[str, list[str]] = {"building": [], "vendor": []}
        for f in (spec or {}).get("filters") or []:
            if not isinstance(f, dict) or f.get("op") not in ("eq", "in", "contains"):
                continue
            field = f.get("field")
            what = ("building" if field in ("building_name", "site_name")
                    else "vendor" if field in ("vendor_name", "company_name") else "")
            if not what:
                continue
            vals = f.get("value") if isinstance(f.get("value"), list) else [f.get("value")]
            typed[what] += [str(v).strip() for v in vals if v is not None and str(v).strip()]
        org = self._caller_company()
        if not org or not (typed["building"] or typed["vendor"]):
            return []
        found: list[str] = []
        try:
            if database.AsyncSessionLocal is None:
                database.init_session_factory()
            async with database.AsyncSessionLocal() as session:
                for what, words in typed.items():
                    if not words:
                        continue
                    params: dict[str, Any] = {"org": str(org)}
                    if what == "building":
                        sql = ("SELECT DISTINCT name AS n FROM plenum_cafm.buildings "
                               "WHERE organization_id::text = :org AND name IS NOT NULL AND btrim(name) <> ''")
                        ids = getattr(caller_principal.get(None), "building_ids", None)
                        if ids is not None:
                            sql += " AND building_id::text = ANY(CAST(:ids AS text[]))"
                            params["ids"] = [str(i) for i in ids]
                        kind = self._BUILDING_KIND_WORDS
                    else:
                        sql = ("SELECT DISTINCT vendor_name AS n FROM plenum_cafm.vendors "
                               "WHERE organization_id::text = :org AND vendor_name IS NOT NULL "
                               "AND lower(COALESCE(to_jsonb(vendors)->>'status', '')) <> 'deleted'")
                        kind = self._VENDOR_KIND_WORDS
                    result = await session.execute(_sql(sql), params)
                    rows = [(str(r["n"]), str(r["n"])) for r in result.mappings().all() if r["n"]]
                    for v in words:
                        if not name_match.meaningful(v, kind):
                            continue
                        for n, _ in name_match.best_matches(v, rows, kind):
                            if n not in found:
                                found.append(n)
        except Exception as exc:  # noqa: BLE001 - unknown, so the read widens as before
            log.warning("compliance.known_names_failed", error=str(exc)[:200])
            return []
        return found

    async def _relax_empty_spec(
        self, spec: dict[str, Any]
    ) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        """Widen a spec that matched nothing by the smallest step that finds rows.

        A compound AND matching nothing usually means the conditions are individually fine
        and simply never co-occur — which is the answer to questions like "blocked vendors
        whose certificate is still valid". Dropping one condition at a time and keeping the
        result with the FEWEST rows gives the analyst the evidence the question is about
        (the blocked vendors) rather than the whole register.

        Returns the rows and a note describing what was dropped, or ([], {}) when nothing
        narrower than a full read matches — the caller falls back to the register then.
        """
        filters = [f for f in (spec.get("filters") or []) if isinstance(f, dict)]
        if len(filters) < 2 or str(spec.get("logic") or "and").lower() != "and":
            # One condition matching nothing is far more likely to be a wrong value than a
            # true empty, and there is nothing to relax anyway.
            return [], {}

        # The building or vendor the question names is never what gets dropped: the rows must
        # stay about it (2 Nov 2026: a building with nothing matching widened to other buildings).
        variants = [
            (j, {**spec, "filters": filters[:j] + filters[j + 1 :]})
            for j in range(len(filters))
            if not (filters[j].get("field") in self._SPEC_NAME_FIELDS
                    and filters[j].get("op") in ("eq", "in", "contains"))
        ]
        if not variants:
            return [], {}
        results = await asyncio.gather(
            *(self._fetch_compliance_table_direct(spec=v) for _, v in variants),
            return_exceptions=True,
        )
        best: tuple[int, list[dict[str, Any]]] | None = None
        for (j, _v), res in zip(variants, results):
            if isinstance(res, Exception) or not res:
                continue
            if best is None or len(res) < len(best[1]):
                best = (j, res)
        if best is None:
            return [], {}

        j, rows = best
        dropped = filters[j]
        kept = [
            f"{f.get('field')} {f.get('op')} {f.get('value')}"
            for f in filters[:j] + filters[j + 1 :]
        ]
        return rows, {
            "dropped": f"{dropped.get('field')} {dropped.get('op')} {dropped.get('value')}",
            "kept": kept,
            "reason": "no row satisfied every condition",
        }

    async def _fetch_planned_extras(
        self, needs: list[str]
    ) -> list[dict[str, Any]]:
        """Run the planner's extra fetches concurrently. Each is best-effort."""
        if not needs:
            return []
        # Open work orders are read here straight from the database, not through a tool, so
        # nothing else stands between a caller held to pages and the maintenance register.
        if not page_access.allows_engine("wo_engine"):
            needs = [n for n in needs if n != "work_orders"]
        from .compliance_engine_agent import get_compliance_coverage, list_country_pack

        async def _regulations() -> dict[str, Any] | None:
            # Regulation text comes from the country pack (regulation_reference), so the
            # analyst cites a stored regulation rather than inventing one.
            out = await list_country_pack.ainvoke({"country_code": "UK"})
            return {
                "tool": "list_country_pack",
                "input": {"country_code": "UK"},
                "output": out,
            }

        async def _coverage() -> dict[str, Any] | None:
            out = await get_compliance_coverage.ainvoke({})
            return {"tool": "get_compliance_coverage", "input": {}, "output": out}

        async def _work_orders() -> dict[str, Any] | None:
            rows = await self._fetch_open_work_orders()
            return {
                "tool": "list_open_work_orders",
                "input": {"scope": "open"},
                "output": {"work_orders": rows},
            }

        jobs = {
            "regulations": _regulations,
            "coverage": _coverage,
            "work_orders": _work_orders,
        }
        # Zip the FILTERED names, not `needs` — an unrecognised entry shifts the pairing and
        # the failure below is logged against the wrong source.
        selected = [(n, jobs[n]) for n in needs if n in jobs]
        results = await asyncio.gather(
            *(fn() for _, fn in selected), return_exceptions=True
        )
        out: list[dict[str, Any]] = []
        for (need, _fn), res in zip(selected, results):
            if isinstance(res, Exception):
                log.warning("compliance.plan.extra_failed", need=need, error=str(res)[:200])
                continue
            if res:
                out.append(res)
        return out

    @staticmethod
    def _planned_extra_step(extra: dict[str, Any]) -> dict[str, Any] | None:
        """Name an extra source in the trace, so "how this answer was produced" is honest.

        Without this the panel showed plan → register → analyst, and a taxonomy answer built
        from the country pack read as though it came from the register alone. The pack was
        being fetched all along; the trace simply never said so, which is the same thing to
        anyone reading it.
        """
        tool = extra.get("tool")
        out = extra.get("output")
        out = out if isinstance(out, dict) else {}
        if tool == "list_country_pack":
            types = out.get("types") or []
            building = sum(
                1
                for t in types
                if isinstance(t, dict)
                and str(t.get("certificate_scope", "")).lower() == "building"
            )
            vendor = sum(
                1
                for t in types
                if isinstance(t, dict)
                and str(t.get("certificate_scope", "")).lower() == "vendor"
            )
            count = out.get("count") if isinstance(out.get("count"), int) else len(types)
            return {
                "stage": "data",
                "label": "Read the country certificate pack",
                "detail": (
                    f"{count} statutory certificate types ({building} building, "
                    f"{vendor} vendor) from plenum_cafm.country_certificate_packs — what "
                    "the law requires, whether or not a certificate is on file"
                ),
            }
        if tool == "get_compliance_coverage":
            buildings = (out.get("buildings") or {}).get("buildings") or []
            vendors = (out.get("vendors") or {}).get("vendors") or []
            return {
                "stage": "data",
                "label": "Read pack coverage",
                "detail": (
                    f"{len(buildings)} building(s) and {len(vendors)} vendor(s) scored "
                    "against the pack, to show which required types have no record"
                ),
            }
        if tool == "list_open_work_orders":
            rows = out.get("work_orders") or []
            return {
                "stage": "data",
                "label": "Read open work orders",
                "detail": f"{len(rows)} open work order(s) from plenum_cafm.work_orders",
            }
        return None

    async def _fetch_open_work_orders(self, limit: int = 200) -> list[dict[str, Any]]:
        """Open work orders with whatever vendor identity they carry, for cross-module checks.

        NOTE on current data: work_orders.vendor_id is unpopulated and the free-text vendor
        names do not match the certificate vendors, so this returns rows that legitimately
        correlate with nothing. Kept because the join is correct the moment that linkage is
        filled in — and the analyst is told not to claim a correlation the data can't support.
        """
        from sqlalchemy import text as _sql

        from .. import database

        # The caller's company, as the register is read (_company_clause): the building rule
        # alone narrows nobody above a plain user, so an admin was handed every company's open
        # work orders. With no company, or no company column, the extra is skipped, not widened.
        org = self._caller_company()
        if not org:
            raise RuntimeError("no company to scope the open work orders to")
        if database.AsyncSessionLocal is None:
            database.init_session_factory()
        from ..services import principal as _principal

        bsql, bparams = _principal.building_clause("building_id")
        async with database.AsyncSessionLocal() as session:
            if "organization_id" not in await _principal.table_columns(session, "work_orders"):
                raise RuntimeError("work_orders has no company column to scope by")
            sql = _sql(
                f"""
                SELECT id::text, wo_code AS work_order_id, title, status, priority, scheduled_date,
                       vendor_id::text AS vendor_id,
                       COALESCE(assigned_vendor, vendor) AS vendor_name,
                       asset, location, site_id::text AS site_id
                FROM plenum_cafm.work_orders
                WHERE status IN ('Open','InProgress','In Progress','pending_approval')
                  AND organization_id::text = :scope_org{bsql}
                ORDER BY scheduled_date ASC NULLS LAST
                LIMIT :limit
                """
            )
            result = await session.execute(sql, {"limit": limit, "scope_org": org, **bparams})
            return [dict(r) for r in result.mappings().all()]

    @staticmethod
    def _validate_compliance_response(
        analysis: dict[str, Any],
        rows: list[dict[str, Any]],
        sub_questions: list[dict[str, Any]] | None = None,
        taxonomy: bool = False,
    ) -> tuple[dict[str, Any], list[str]]:
        """EL gate: check the analyst's answer against the rows it was actually given.

        The sub-agent reasons; the orchestrator verifies before anything reaches the user.
        Every certificate the answer names must trace to a fetched row (CLAUDE.md EL-7.QUERY:
        "every value traces to a DB row"), and stated counts must match what was listed.
        Anything ungrounded is stripped rather than shown, and every correction is logged.
        """
        issues: list[str] = []
        by_id = {str(r.get("id")): r for r in rows if r.get("id")}
        valid_ids = set(by_id)

        # 1. certificates[] — drop any row the fetch did not return, and correct drifted
        #    identity fields back to the database values.
        certs = [c for c in (analysis.get("certificates") or []) if isinstance(c, dict)]
        kept: list[dict[str, Any]] = []
        seen_cert_keys: set[tuple[str, str]] = set()
        for c in certs:
            cid = str(c.get("id") or "")
            if cid not in valid_ids:
                issues.append(f"dropped ungrounded certificate id={cid[:12] or '(none)'}")
                continue
            row = by_id[cid]
            db_status = row.get("status")
            if db_status and str(c.get("status") or "").lower() != str(db_status).lower():
                issues.append(
                    f"status corrected for {cid[:8]}: "
                    f"{c.get('status')!r} -> {db_status!r}"
                )
                c["status"] = db_status
            # Its scope and owner are the row's too (2 Nov 2026: a building's Fire Risk
            # Assessment was drawn as "Pennard Fire Services · Fire Risk Assessment"): a
            # building certificate belongs to its building, a vendor's to the vendor.
            row_scope = str(row.get("cert_scope") or "").lower()
            if row_scope == "asset":
                row_scope = "building"  # an asset's certificate is its building's (the vault's 10)
            if row_scope in ("building", "vendor"):
                owner = (row.get("vendor_name") if row_scope == "vendor"
                         else (row.get("building_name") or row.get("site_name")
                               or row.get("building_register_name")))
                if owner and str(c.get("company") or "") != str(owner):
                    issues.append(
                        f"owner corrected for {cid[:8]}: {c.get('company')!r} -> {owner!r}"
                    )
                    c["company"] = owner
                c["scope"] = row_scope.title()
            key = (cid, str(c.get("sub_question_id") or ""))
            if key in seen_cert_keys:
                issues.append(f"dropped duplicate certificate id={cid[:8]}")
                continue
            seen_cert_keys.add(key)
            kept.append(c)
        analysis["certificates"] = kept

        # 2. actions[].cert_ids must reference fetched rows.
        for a in (analysis.get("actions") or []):
            if not isinstance(a, dict):
                continue
            ids = [str(i) for i in (a.get("cert_ids") or [])]
            good = [i for i in ids if i in valid_ids]
            if len(good) != len(ids):
                issues.append(
                    f"action {str(a.get('title'))[:40]!r}: dropped "
                    f"{len(ids) - len(good)} unknown cert id(s)"
                )
            a["cert_ids"] = good

        # 3. every KPI number must be traceable to the rows it claims to count. Bounding the
        #    count by the fetched total only caught overstatements — an understatement (a
        #    headline of 8 above a list of 9) read as authoritative and passed straight
        #    through. Each KPI now carries the ids it was derived from, so the number can be
        #    checked against them in both directions.
        total = len(rows)
        unfounded: list[int] = []
        for kn, k in enumerate(analysis.get("kpis") or []):
            if not isinstance(k, dict):
                continue
            label = str(k.get("label"))[:40]
            try:
                count = int(k.get("count"))
            except (TypeError, ValueError):
                continue
            ids = [str(i) for i in (k.get("cert_ids") or [])]
            grounded = {i for i in ids if i in valid_ids}
            if str(k.get("unit") or "certificates").lower() == "certificates" and count > 0 and not grounded:
                # A count of certificates with none behind it is left out, not shown as 0
                # (2 Nov 2026: "Building certificates on file 0" over a register of 224).
                issues.append(f"KPI {label!r} said {count} but cites no fetched certificate — left out")
                unfounded.append(kn)
                continue
            if len(grounded) != len(set(ids)):
                issues.append(
                    f"KPI {label!r}: dropped {len(set(ids)) - len(grounded)} unknown cert id(s)"
                )
                k["cert_ids"] = sorted(grounded)
            unit = str(k.get("unit") or "certificates").lower()
            # `other` means the number is NOT a count of rows — "19 years since the oldest
            # lapse", "55 required pack types". Bounding such a number by the row count is a
            # category error, and it fired as one: "counts 19 other from only 1
            # certificate(s)" and "claimed 19 of 6 fetched" were both reported against a
            # correct answer. A magnitude has no cardinality to check, so the two comparisons
            # below are skipped for it — while the untraceable check still applies, except on
            # a taxonomy answer where a required type legitimately has no certificate to cite.
            is_magnitude = unit == "other"
            if is_magnitude and taxonomy:
                continue
            if unit == "certificates":
                # The only unit where the number IS the row count, so it can be corrected.
                if count != len(grounded):
                    issues.append(
                        f"KPI {label!r} said {count} but cites {len(grounded)} "
                        f"certificate(s) — corrected"
                    )
                    k["count"] = len(grounded)
            elif not is_magnitude and count > len(grounded) and grounded:
                # A vendor or building count cannot exceed the certificates behind it.
                issues.append(
                    f"KPI {label!r} counts {count} {unit} from only "
                    f"{len(grounded)} certificate(s)"
                )
            elif not ids and count > 0:
                issues.append(f"KPI {label!r} claims {count} with no certificate to trace it to")
            if not is_magnitude and count > total:
                issues.append(f"KPI {label!r} claimed {count} of {total} fetched")

        if unfounded:
            analysis["kpis"] = [k for kn, k in enumerate(analysis.get("kpis") or []) if kn not in unfounded]

        # 4. sections[] must line up with the parts the planner actually identified, and
        #    every sub_question_id used elsewhere must name one of them. A drifted id would
        #    silently orphan a card in the interface.
        known_ids = {
            str(sq.get("id"))
            for sq in (sub_questions or [])
            if isinstance(sq, dict) and sq.get("id")
        } or {"q1"}
        sections = [
            sec
            for sec in (analysis.get("sections") or [])
            if isinstance(sec, dict) and str(sec.get("id")) in known_ids
        ]
        if len(sections) != len(analysis.get("sections") or []):
            issues.append("dropped section(s) with an unplanned id")
        # Two sections with the same id make the page render every card under each of them.
        # It happened when a revision was told to "add one sentence" and the model added a
        # second section instead. Keep the first; fold a later duplicate's narrative into it.
        merged: list[dict[str, Any]] = []
        seen_ids: dict[str, dict[str, Any]] = {}
        for sec in sections:
            sid_ = str(sec.get("id"))
            if sid_ in seen_ids:
                extra = str(sec.get("narrative") or "").strip()
                if extra and extra not in str(seen_ids[sid_].get("narrative") or ""):
                    seen_ids[sid_]["narrative"] = (
                        str(seen_ids[sid_].get("narrative") or "").strip() + " " + extra
                    ).strip()
                issues.append(f"merged duplicate section id {sid_!r}")
                continue
            seen_ids[sid_] = sec
            merged.append(sec)
        sections = merged
        if not sections:
            # Never leave the interface with nothing to group under.
            first = (sub_questions or [{}])[0]
            sections = [
                {
                    "id": str(first.get("id") or "q1"),
                    "question": str(first.get("text") or "")[:300],
                    "narrative": str(analysis.get("narrative") or ""),
                }
            ]
        analysis["sections"] = sections
        default_sid = sections[0]["id"]
        for g in (analysis.get("groups") or []):
            if not isinstance(g, dict):
                continue
            ids = [str(i) for i in (g.get("cert_ids") or [])]
            good = [i for i in ids if i in valid_ids]
            if len(good) != len(ids):
                issues.append(
                    f"group {str(g.get('owner'))[:40]!r}: dropped "
                    f"{len(ids) - len(good)} unknown cert id(s)"
                )
            g["cert_ids"] = good

        for key in ("actions", "insights", "certificates", "groups"):
            for item in (analysis.get(key) or []):
                if not isinstance(item, dict):
                    continue
                sid = str(item.get("sub_question_id") or "")
                if sid not in known_ids:
                    if sid:
                        issues.append(
                            f"{key}: unknown sub_question_id {sid[:12]!r} -> {default_sid}"
                        )
                    item["sub_question_id"] = default_sid

        analysis["validation"] = {
            "rows_fetched": total,
            "sections": [s_["id"] for s_ in sections],
            "certificates_kept": len(kept),
            "issues": issues,
        }
        return analysis, issues

    # "27 building types and 31 vendor types" — the shape of a stated pack total in prose.
    _TYPE_COUNT_RE = re.compile(
        r"(\d+)\s+(?:required\s+)?(building|vendor)\b[^.;]{0,60}?\btypes?\b", re.I
    )

    @classmethod
    def _taxonomy_findings(
        cls, analysis: dict[str, Any], pack_facts: dict[str, Any]
    ) -> list[str]:
        """Check the numbers in a taxonomy answer against the pack they claim to count.

        Numbers only. Whether the answer covers every required type, and whether it actually
        answered the question asked, are judgements — they go to the reviewer, which can read
        prose. What code can settle exactly, code settles exactly, so the reviewer spends its
        attention on the part that needs reasoning.
        """
        findings: list[str] = []
        by_scope = pack_facts.get("by_scope") or {}
        truth = {
            scope.lower(): (by_scope.get(scope) or {}).get("required_types")
            for scope in ("Building", "Vendor")
        }

        narrative = str(analysis.get("narrative") or "")
        for text, scope in cls._TYPE_COUNT_RE.findall(narrative):
            real = truth.get(scope.lower())
            if real is None:
                continue
            try:
                claimed = int(text)
            except ValueError:
                continue
            # A count of what is MISSING is a different number from the pack total; only flag
            # a claim that reads as the total itself.
            if claimed != real and claimed > real:
                findings.append(
                    f"narrative says {claimed} {scope.lower()} types; the pack holds {real}"
                )

        for k in (analysis.get("kpis") or []):
            if not isinstance(k, dict):
                continue
            label = str(k.get("label") or "")
            low = label.lower()
            if "type" not in low:
                continue
            scope = "building" if "building" in low else "vendor" if "vendor" in low else ""
            real = truth.get(scope)
            if real is None:
                continue
            try:
                count = int(k.get("count"))
            except (TypeError, ValueError):
                continue
            missing = (by_scope.get(scope.title()) or {}).get(
                "types_with_nothing_on_record"
            )
            if count not in {real, missing}:
                findings.append(
                    f"KPI {label[:48]!r} says {count}; the pack holds {real} {scope} "
                    f"types ({missing} with nothing on record)"
                )

        return findings

    #: Panels attached to an answer after the model has written it. They carry ids so the
    #: eval agent can name one and code can remove it by lookup — the alternative is reading
    #: the model's prose to work out what it meant, which is a judgement wearing a regex.
    _PANEL_MISSING_DUTIES = "required_nothing_on_record"
    _PANEL_IDS: frozenset[str] = frozenset({_PANEL_MISSING_DUTIES})

    _REVIEW_SCHEMA: dict[str, Any] = {
        "type": "object",
        "properties": {
            "verdict": {"type": "string", "enum": ["pass", "revise"]},
            "reason": {"type": "string"},
            "findings": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "severity": {"type": "string", "enum": ["error", "warning"]},
                        "detail": {"type": "string"},
                    },
                    "required": ["severity", "detail"],
                    "additionalProperties": False,
                },
            },
            "missing_type_codes": {"type": "array", "items": {"type": "string"}},
            "drop_panels": {
                "type": "array",
                "items": {"type": "string"},
                "description": "Names of attached panels the question did not ask for.",
            },
        },
        "required": ["verdict", "reason", "findings", "missing_type_codes", "drop_panels"],
        "additionalProperties": False,
    }

    _REVIEWER_PROMPT = _LiveDocs(
        ("compliance", "review"), ("compliance", "scope-eval"), ("compliance", "vocabulary"),
        ("compliance", "domain_compliance_knowledge"),
    )
    """skills/compliance/review.md - the reviewer's contract."""

    @staticmethod
    def _tool_results_digest(tool_calls: list[dict[str, Any]] | None) -> str:
        """Every tool call the author made, as the reviewer's evidence. Serialisation only."""
        if not tool_calls:
            return "(none)"
        parts: list[str] = []
        budget = 24000
        for tc in tool_calls:
            if not isinstance(tc, dict) or str(tc.get("tool", "")).startswith("phase2_engine:"):
                continue
            body = json.dumps(
                {"tool": tc.get("tool"), "input": tc.get("input"), "output": tc.get("output")},
                default=str,
                ensure_ascii=False,
            )
            if len(body) > budget:
                body = body[:budget] + " …[truncated]"
            budget -= len(body)
            parts.append("- " + body)
            if budget <= 0:
                break
        return chr(10).join(parts) or "(none)"

    @staticmethod
    def _pack_names_from_tool_results(tool_results: list[dict[str, Any]] | None) -> dict[str, str]:
        """code -> name for every pack type any tool returned. A scan, not a decision."""
        names: dict[str, str] = {}

        def walk(o: Any) -> None:
            if isinstance(o, dict):
                c, n = o.get("certificate_type_code"), o.get("certificate_type_name")
                if c and n:
                    names.setdefault(str(c), str(n))
                for v in o.values():
                    walk(v)
            elif isinstance(o, list):
                for v in o:
                    walk(v)

        walk(tool_results or [])
        return names

    @staticmethod
    def _verified_missing_codes(
        review: dict[str, Any] | None, answer_text: str, names: dict[str, str]
    ) -> list[str]:
        """Keep a reviewer-named missing code only if neither the code nor its pack name is in
        the answer. The reviewer once reported 23 types missing from an answer that named
        them all; the author, told to add 23, padded the list with duplicates and dropped four
        real types to keep the count. Whether a string appears in a text is a lookup, so code
        does it; what to do about a genuinely missing type stays the model's call."""
        norm = lambda v: re.sub(r"[^a-z0-9]", "", str(v).lower())  # noqa: E731
        text = norm(answer_text or "")
        kept: list[str] = []
        for c in (review or {}).get("missing_type_codes") or []:
            code = str(c).strip()
            if not code or norm(code) in text:
                continue
            name = names.get(code)
            if name and norm(name) in text:
                continue
            kept.append(code)
        return kept

    @staticmethod
    def _cached_system(text: str) -> list[dict[str, Any]]:
        """The system prompt as a cacheable block.

        answering.md, taxonomy.md, review.md and scope-eval.md are byte-identical on every
        call, and together they are the largest fixed cost of a turn. Marking them lets the
        API serve the prefix from cache: less time to first token and fewer input tokens
        billed. The question and the data follow the block, so they never break the prefix.
        """
        return [{"type": "text", "text": text, "cache_control": {"type": "ephemeral"}}]

    @staticmethod
    def _step_cost(role: str) -> dict[str, Any]:
        """Time, cost and model of the last model call in this role, for a pipeline step."""
        ledger = llm_cost.current()
        e = ledger.last(role) if ledger else None
        if not e:
            return {}
        out: dict[str, Any] = {"ms": e.get("ms"), "usd": e.get("usd"), "model": e.get("model")}
        if e.get("effort"):
            out["effort"] = e["effort"]
        if e.get("cache_hit"):
            out["cache_hit"] = True
        return out

    #: Where a tool puts its rows. Compliance-only before, so an energy turn that fetched nine
    #: anomalies reported "0 rows" — the count was looking for keys energy never returns.
    _ROW_KEYS: tuple[str, ...] = (
        "certificates", "buildings", "vendors", "types",          # compliance
        "anomalies", "assets", "groups", "meters", "readings",    # energy
        "work_orders", "visits", "contracts",                     # wo / contract performance
        "decisions", "cards", "tiles",                            # the Maintenance page
        # An asset investigation returns what it WALKED and what it FOUND, not a row list.
        # Without these it reported "1 tool, 0 rows" for a call that examined six sources and
        # produced two pieces of evidence — the same shape of miss as the compliance-only keys.
        "sources", "evidence",                                    # asset investigation
        "rows", "records", "items",                               # generic
    )

    #: The tool name the interface draws the run panel from. extractComplianceAnswer in
    #: apps/frontend/src/logic/complianceLive.js matches it LITERALLY — an energy turn that
    #: emitted `energy_pipeline` computed every step and cost and rendered none of it. The
    #: name is the interface's contract for "a run panel", not a statement about compliance.
    PIPELINE_PANEL_TOOL = "compliance_pipeline"

    #: Verbs that make a maintenance question a maintenance ACTION. An action runs in the general
    #: loop, where the work-order intake keeps its checkpointer and approval gates; the direct
    #: engine has neither, so a create or approve reaching it would fail on its first interrupt.
    #: "approval" is deliberately absent — "which orders are awaiting approval" is a question.
    _WO_WRITE_VERBS = re.compile(
        r"\b(raise|raising|create|creating|open a|log a|book|approve|approving|reject|close|"
        r"closing|cancel|transition|update|updating|assign|reassign|dispatch|send|email|"
        r"trigger|mark|escalate|schedule a)\b"
    )

    #: What makes a question about an asset's condition rather than its cost. "worst
    #: performing chiller" is a cost question; "worst condition" and "graded poor" are not.
    _ASSET_CONDITION = re.compile(r"\b(condition|health|healthy|unhealthy|graded?|grades)\b")

    @classmethod
    def _maintenance_read_question(cls, msg_l: str) -> bool:
        return not cls._WO_WRITE_VERBS.search(msg_l or "")

    @classmethod
    def _decide_dispatch(
        cls, routing: dict[str, Any] | None, msg_l: str
    ) -> tuple[Phase2AgentId | None, str | None]:
        """Where this turn runs: one engine directly, or the general loop carrying the decision.

        Three cases send a question the long way even though the router named an engine:

        - The engine is wo_engine and the question has a verb in it. Raising, approving and
          closing need the intake's gates, which only the general loop has.
        - The router named a SECOND domain (`also`). "Which assets are in the worst condition"
          is inspector grades from wo_engine AND consumption from energy; a single engine
          answers half and calls it the answer. The general loop is told to task() both and
          write one summary — that is what an orchestrator is for.
        - …except when the primary is compliance, whose analyst-and-reviewer pipeline only
          runs on the direct path. Statutory exposure keeps its checks; the second domain is
          named in the answer's note rather than fetched.
        """
        agent = str((routing or {}).get("agent") or "").strip() or None
        engine = as_phase2_engine(agent)
        also = [str(a).strip() for a in ((routing or {}).get("also") or []) if str(a).strip()]
        # An asset's CONDITION is two registers by definition — the inspector's grade lives with
        # the work orders, the consumption evidence with energy — and the user asked, in so many
        # words, that "worst condition" fetch both and the orchestrator write the summary. The
        # router was asked for a strict `also` (a half-relevant second agent buries the answer)
        # and, asked that, it stopped naming the second register here. So this one pairing is
        # a rule rather than a judgement: whichever of the two the router picked, the other is
        # added. Cost and consumption questions are not condition questions and stay single.
        if engine in ("energy_intelligence", "wo_engine") and cls._ASSET_CONDITION.search(msg_l or ""):
            partner = "wo_engine" if engine == "energy_intelligence" else "energy_intelligence"
            if partner not in also:
                also = [*also, partner]
                routing = {**(routing or {}), "also": also}
        if engine == "wo_engine" and not cls._maintenance_read_question(msg_l):
            return None, cls._routing_note(routing, carry_engine=True)
        if engine is not None and also and engine != "compliance":
            return None, cls._routing_note(routing, carry_engine=True)
        # Compliance keeps its direct pipeline, except where the records agent answers alongside it
        # (phase2_intents.records_alongside, 11 Dec 2026): the equipment log's inspection dates,
        # permits and deficiencies are the records agent's, and the direct pipeline would drop them.
        if engine == "compliance" and "udr" in also and records_alongside(msg_l or ""):
            return None, cls._routing_note(routing, carry_engine=True)
        if engine is not None:
            return engine, None
        return None, cls._routing_note(routing)

    @staticmethod
    def _offers_migration_choice(user_message: str, extra_context: str | None, session_state: dict[str, Any]) -> bool:
        """"I want to migrate my data" names no method: answer with the three ways in
        (agents/migration_chooser.py) before the keyword table reads "migrate my data" as
        "run mapping over the uploaded files". Not when the session already holds uploads, a
        Fiix connection or a schema mapping: then that route has something to run over."""
        return is_bare_migration_request(user_message, extra_context) and not workspace_has_ingestion(session_state or {})

    #: A message that starts like a new question is one, even right after the assistant asked
    #: the user something: it is routed, not treated as the reply.
    #: 15 Dec 2026: "Generate a report of equipment installation permits." came after an answer whose
    #: own advice read "confirm the outcome"; it was taken as the reply, the router never read it, and
    #: the compliance engine answered that no permits exist. A request for a report is a new question.
    _STANDALONE = re.compile(
        r"^\s*(?:please\s+)?(what|which|how|who|whose|when|where|why|show|list|give|is|are|was|were|can|could|"
        r"do|does|did|has|have|will|would|should|find|get|rank|compare|summari[sz]e|generate|provide|produce|"
        r"prepare|represent|calculate|identify|explain|describe|display|report|by what|in which|on which)\b", re.I)

    async def _conversation_step(self, sid: str, user_message: str, extra_context: str | None,
                                 session_state: dict[str, Any]) -> dict[str, Any]:
        """What this message is, in the conversation, before any router reads it (7 Oct 2026).

        rewritten  a typed choice ("maintenance", "all of them") after the six-area question:
                   the original question, narrowed, is what gets answered;
        continue   the previous answer asked the user for something and this is the reply: it
                   goes to the orchestrator loop, which has the conversation - routed alone it
                   read as a question about nothing and was asked back, twice;
        choose     a general question with no area: answered with the six-area option cards;
        followup   "these assets", "each one of them": the previous question and answer go to
                   the router, the planner and the engines, which never saw the conversation;
        route      everything else, unchanged.
        """
        out: dict[str, Any] = {"kind": "route", "message": user_message, "context": extra_context,
                               "router_context": extra_context}
        pending = session_state.pop("pending_domain_question", None) if isinstance(session_state, dict) else None
        if pending:
            doms = domain_chooser.pick_domains(user_message)
            if doms:
                out.update(kind="rewritten", message=domain_chooser.question_for(pending, doms))
                return out
        prev = await chat_threads.last_turn(sid)
        prev_answer = str((prev or {}).get("answer") or "")
        prev_block = ("PREVIOUS QUESTION: " + str((prev or {}).get("question") or "")[:400]
                      + "\nPREVIOUS ANSWER (the user's message follows it): " + prev_answer[-4000:]) if prev_answer else ""
        joined = ((extra_context + "\n\n") if extra_context else "")
        if (prev_answer and domain_chooser.asks_back(prev_answer)
                and not self._STANDALONE.search(user_message or "")
                and not domain_chooser.is_general(user_message, extra_context)):
            out.update(kind="continue", context=joined + prev_block)
            return out
        # A follow-up is read before "is this a general question?" (12 Nov 2026). "Which of those at
        # Bishopsgate Tower are overdue?" after a list of open work orders names no area - "overdue"
        # alone reads as general - and was answered with the six-area cards, twice (turn-f2eea58174d449c3,
        # turn-3af1b52df7bb4cd3); the next turn then followed the cards, not the list. "Those" already
        # says which area: the one just answered. Not straight after the cards themselves (`pending`):
        # a reply to them that picks no area is a new question.
        followup = bool(prev_block) and not pending and thread_scope.continues(user_message)
        if not followup and domain_chooser.is_general(user_message, extra_context):
            out["kind"] = "choose"
            return out
        if followup or (prev_block and thread_scope.continues(user_message)):
            out.update(kind="followup", context=joined + prev_block, previous_answer=prev_answer[-6000:],
                       router_context=joined + "PREVIOUS QUESTION: " + str((prev or {}).get("question") or "")[:300])
        elif prev_block:
            # Any wording (Hussain, 11 Dec 2026): the phrases above are only the fast path. After an
            # answer the router always reads the turn before, first so it is never cut, and says whether
            # this message depends on it; _promote_followup then makes the turn a follow-up.
            out.update(router_context=("PREVIOUS QUESTION: " + str((prev or {}).get("question") or "")[:300]
                                       + "\nPREVIOUS ANSWER (start): " + prev_answer[:300]
                                       + (("\n\n" + joined.strip()) if joined.strip() else "")),
                       followup_context=joined + prev_block, followup_answer=prev_answer[-6000:])
        return out

    @staticmethod
    def _promote_followup(step: dict[str, Any], routing: dict[str, Any] | None) -> dict[str, Any]:
        """The conversation step after the router read it: a turn the router says depends on the
        previous one becomes a follow-up - the agent gets the previous turn and it is never asked
        back (11 Dec 2026). Anything else is returned unchanged."""
        if step.get("kind") != "route" or not (routing or {}).get("followup") or not step.get("followup_context"):
            return step
        return {**step, "kind": "followup", "context": step["followup_context"],
                "previous_answer": step.get("followup_answer")}

    _CONTINUE = {"agent": None, "also": [], "source": "conversation",
                 "reason": "a follow-up to the previous answer; the orchestrator carries the conversation"}

    def _ask_back(self, kind: str, routing: dict[str, Any] | None,
                  user_message: str) -> tuple[str | None, str | None]:
        """Whether this turn asks the user before answering, and how (7 Oct 2026).

        ("cards", reason)  the six-area option cards: a general question, or one the router
                           could not place that names no area at all;
        ("text", line)     the router's own one-line question with the readings it saw, for a
                           question that names its area but can be read more than one way
                           (the 3 Oct repurchase case) - six area cards would ask the wrong thing;
        (None, None)       answer. A follow-up is never asked back: "go ahead and plan emails
                           for each one of the assets" named assets and leaned on the table just
                           given, and was answered with the area cards because the router found
                           no agent that drafts emails. It goes to the orchestrator loop, which
                           has the conversation.
        """
        if kind == "choose":
            return "cards", None
        if kind not in ("route", "followup"):
            return None, None
        line = self._clarify_reply(routing, user_message)
        if not line or kind == "followup":
            return None, None
        if domain_chooser.names_domain(user_message):
            return "text", line
        return "cards", (routing or {}).get("reason")

    @staticmethod
    def _domain_choice(sid: str, question: str, session_state: dict[str, Any],
                       reason: str | None = None) -> dict[str, Any]:
        """The six-area question as a result with option cards; the question is kept so a typed
        choice next turn is answered against it."""
        if isinstance(session_state, dict):
            session_state["pending_domain_question"] = question
        result = {"session_id": sid, "answer": domain_chooser.reply_text(reason), "tool_calls": [],
                  "success": True, "error": None, "interrupted": False, "interrupt_payload": None,
                  "choices": domain_chooser.choices(question)}
        trace.on_plan(planner.one_step_plan("clarify", reason or "a general question with no area named",
                                            source="router"), source="router")
        return attach_route_to_result(result, sid, intent=ROUTE_GENERAL, domain="orchestrator")

    @staticmethod
    def _clarify_reply(routing: dict[str, Any] | None, user_message: str) -> str | None:
        """The one-line question to ask when the router read the question and could not place it.

        agents/agent_router.py returns `clarify` with the readings it saw. Until 3 Oct 2026 that
        decision was dropped on the floor: "which assets are required for repurchase?" was read
        by the router as asset replacement, repair cost or parts reorder - and then the general
        loop guessed, keyword-matched "which assets" to udr, and answered from an empty energy
        table after 50 seconds and 15 tool calls. Asking costs one line and no read.

        None when there is nothing to ask: the router placed the question, gave no reason, or
        the message is too short to have been misread (a greeting, a "yes").
        """
        if not routing or not routing.get("clarify"):
            return None
        reason = " ".join(str(routing.get("reason") or "").split()).rstrip(".")
        if not reason or len((user_message or "").strip()) < 12:
            return None
        return (
            "Before I read anything, I want to be sure what you are asking: " + reason + ".\n\n"
            "Tell me which you mean - or name the register (parts stock, assets, work orders, "
            "certificates, contracts, meters, documents) - and I will answer from it. "
            "Say \"all of them\" and I will answer each reading."
        )

    @staticmethod
    def _loop_cards(user_message: str, tool_calls: list[dict[str, Any]], answer: str) -> list[dict[str, Any]]:
        """The cards for an answer the general loop wrote: built from the data tools the loop
        AND its sub-agents read (agents/trace.py keeps those outputs whole), with the same
        builders a planned turn uses. Only the response is added; the loop's own run panel
        stays the pipeline. Nothing when no card tool ran or the turn has its own dashboard."""
        try:
            top = [t for t in (tool_calls or []) if isinstance(t, dict)]
            top_names = {str(t.get("tool") or "") for t in top}
            # A sub-agent's card-tool output is used only for a tool the turn did not call itself,
            # and only when every call of it returned the same thing: two buildings' figures
            # under one unlabelled tile would read as a total.
            by_tool: dict[str, list[dict[str, Any]]] = {}
            for c in trace.card_tool_outputs():
                if c.get("tool") not in top_names:
                    by_tool.setdefault(str(c.get("tool")), []).append(c)
            nested = [cs[0] for cs in by_tool.values()
                      if len({json.dumps(c.get("output"), sort_keys=True, default=str) for c in cs}) == 1]
            calls = [*top, *nested]
            built = planner.cards_from_tool_calls(user_message or "", calls, answer or "")
        except Exception as exc:  # noqa: BLE001 - cards are a presentation, never the answer
            log.warning("orchestrator.loop_cards_failed", error=str(exc)[:200])
            return []
        if not built:
            return []
        response, _pipeline = built
        return [{"tool": "compliance_response", "input": {"question": (user_message or "")[:300]}, "output": response}]

    @classmethod
    def _general_loop_panel(
        cls, user_message: str, tool_calls: list[dict[str, Any]]
    ) -> dict[str, Any] | None:
        """The run panel for a turn the general loop answered on the router's instruction.

        The engines draw one; a turn that fanned out to two sub-agents drew nothing, so the
        most expensive kind of answer was the one with no cost on screen. Fail-soft: no
        ledger, no panel.
        """
        steps = cls._early_pipeline_steps(tool_calls)
        agents: list[str] = []
        for tc in tool_calls:
            if isinstance(tc, dict) and tc.get("tool") == "task" and isinstance(tc.get("input"), dict):
                a = str(tc["input"].get("agent") or "").strip()
                if a and a not in agents:
                    agents.append(a)
        if agents:
            steps.append({
                "stage": "agents",
                "label": f"Delegated to {len(agents)} sub-agent{'s' if len(agents) != 1 else ''} — "
                         + ", ".join(agents),
                "detail": "each answered from its own tools; the orchestrator wrote the summary",
            })
        if not steps:
            return None
        ledger = llm_cost.current()
        return {
            "tool": cls.PIPELINE_PANEL_TOOL,
            "input": {"question": (user_message or "")[:300]},
            "output": {
                "engine": "orchestrator",
                "steps": steps,
                "cost": ledger.log_summary(user_message) if ledger else None,
            },
        }

    async def _choose_engine(
        self,
        routing: dict[str, Any] | None,
        msg_l: str,
        *,
        user_message: str,
        support: bool,
    ) -> tuple[Phase2AgentId | None, str | None]:
        """The one place a turn decides which engine answers it.

        Both entry points call this: the websocket the frontend talks to, and POST /run-stateful,
        which is what a batch run calls. They used to decide separately, and only the batch path
        fell back to the intent classifier, so the same question could be routed one way from the
        browser and another from a batch (reported 30 Oct 2026, item 5: "equivalent queries
        against the same instance should produce consistent results"). A second copy of this
        decision anywhere is how that divergence comes back.
        """
        engine, routing_note = self._decide_dispatch(routing, msg_l)
        self._claim_turn_for_page_engines(routing)
        # Keyword routing missed (paraphrase / typo / natural phrasing). Fall back to an LLM
        # intent classifier so the orchestrator comprehends meaning, not just exact keywords.
        # Not when the router made a decision the engines cannot take -- wo_engine or udr is
        # an answer, and a second classifier re-reading "statutory" into compliance is how
        # a maintenance question left this function as a certificate question.
        if engine is None and routing_note is None and not support:
            engine = await self._llm_classify_engine(user_message)
        return engine, routing_note


    @staticmethod
    def _claim_turn_for_page_engines(routing: dict[str, Any] | None) -> frozenset[str]:
        """Close the database catalogue for this turn when the router gave it to page engines.

        Compliance, vendor, energy, asset and maintenance questions are answered from the
        page APIs, so the chat agrees with the screen. The engines' own tool lists hold no
        UDR tool, so a direct dispatch cannot reach the catalogue — but a fanned-out turn or
        an action verb runs in the general loop, which holds every tool. This records the
        engines the router named in `turn_page_engines`; svc-udr calls then refuse until the
        turn ends. Naming `udr` anywhere (a spare-parts-and-assets join, a page question
        with a genuine database half) leaves the catalogue open: the router said it is needed.
        Returns what was claimed, for the caller's log.
        """
        named = [str((routing or {}).get("agent") or "").strip()]
        named += [str(a).strip() for a in ((routing or {}).get("also") or [])]
        named = [n for n in named if n]
        owners = frozenset(n for n in named if as_phase2_engine(n) is not None)
        _turn_page_engines.set(owners)
        # udr named beside page engines: the database half is real and runs inside task("udr");
        # the general loop itself still may not read tables on this turn (catalogue_closed()).
        _turn_catalogue_via_task.set("udr" in named)
        # The records agent beside a page engine for a sample building's records (11 Dec 2026):
        # task("udr") is scoped to that building and the final writer leads with its figures.
        _turn_records_alongside.set(bool((routing or {}).get("records_alongside")) and "udr" in named)
        return owners

    @staticmethod
    def _routing_note(routing: dict[str, Any] | None, *, carry_engine: bool = False) -> str | None:
        """What the general loop is told when the router chose a sub-agent it cannot short-circuit to.

        The router reads every question and picks one of seven agents, but only three are
        phase-2 engines the orchestrator can hand the turn to directly. When it picked
        wo_engine, udr, doc_rag or migration the decision was simply dropped, and the general
        agent started cold — free to re-route by keyword, or to answer a maintenance question
        from the compliance tools because "statutory" appeared in it. Measured 17 Sep 2026:
        "which decisions are statutory?" went to the compliance engine and was answered as a
        certificate question.

        Returns None when there is nothing to carry: no decision, or a phase-2 engine that
        the caller already acted on.
        """
        agent = str((routing or {}).get("agent") or "").strip()
        if not agent or (as_phase2_engine(agent) is not None and not carry_engine):
            return None
        from .skills import routable_skills

        if agent not in {s.agent for s in routable_skills()}:
            return None
        reason = str((routing or {}).get("reason") or "").strip()
        also = [str(a).strip() for a in ((routing or {}).get("also") or []) if str(a).strip()]
        lines = [
            "**Domain routing (decided before this turn):** the question was read and assigned "
            f"to the `{agent}` sub-agent" + (f" — {reason}" if reason else "") + ".",
            f"Call task(\"{agent}\", <the user's question, unedited>) FIRST. Do not call "
            "select_skill to re-route it, and do not answer it from another domain's tools as "
            "though it were the question asked. Only if that sub-agent returns nothing usable, "
            "say so and name what was searched.",
        ]
        if also:
            lines.append(
                "The question also touches: " + ", ".join(f"`{a}`" for a in also)
                + " — spawn one task() each in the same turn and merge the results yourself."
            )
        if (routing or {}).get("records_alongside") and "udr" in also:
            # 11 Dec 2026: with both run, the answer led with the page engine's company-wide figures
            # and dropped the sample building's - the hours each Harbor Hospital job took, its PPM dates.
            lines.append(
                "Lead the answer with the `udr` task's figures: they are for the building the question "
                "names, else for each building that holds these records (it names them). Then give the page "
                "engine's view as a second, labelled part. Never drop either."
            )
        owners = [a for a in (agent, *also) if as_phase2_engine(a) is not None]
        if owners and "udr" not in (agent, *also):
            lines.append(
                "These are page engines: they answer from the page's own API, which is the source "
                "of record, so the chat agrees with the screen. Do not answer this from the database "
                "catalogue or direct table reads (find_tables, table_card, get_schema, query_table, "
                "udr_*) — those tools are closed for this turn and will refuse."
            )
        elif owners:
            lines.append(
                "The page engines answer their half from the page's own API — the source of record. "
                "The database half runs inside task(\"udr\") ONLY: do not call find_tables, table_card, "
                "get_schema, query_table or udr_* yourself on this turn — they are closed here and will "
                "refuse — and do not re-count a page engine's figures from tables. Merge what the two "
                "sub-agents return; where they disagree, the page engine's figure stands."
            )
        return "\n".join(lines)

    @staticmethod
    def _with_routing_note(extra_context: str | None, note: str | None) -> str | None:
        if not note:
            return extra_context
        if extra_context and extra_context.strip():
            return extra_context.rstrip() + "\n\n" + note
        return note

    @classmethod
    def _early_pipeline_steps(cls, tool_calls: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """The three steps before the analyst — routing, document choice, fetch — rebuilt from
        the ledger so the pipeline panel shows the whole turn, not its second half."""
        ledger = llm_cost.current()
        if not ledger:
            return []
        steps: list[dict[str, Any]] = []
        e = ledger.last("agent_router")
        if e:
            steps.append(
                {
                    "stage": "route",
                    "label": f"Routed the question — {e.get('agent') or 'the engine'}",
                    "detail": str(e.get("reason") or ""),
                    **cls._step_cost("agent_router"),
                }
            )
        e = ledger.last("doc_router")
        if e:
            steps.append(
                {
                    "stage": "docs",
                    "label": "Chose the skill documents",
                    "detail": ", ".join(str(d) for d in (e.get("docs") or [])) or str(e.get("reason") or ""),
                    **cls._step_cost("doc_router"),
                }
            )
        e = ledger.last("sub_agent")
        if e:
            tools = [
                str(tc.get("tool"))
                for tc in tool_calls
                if isinstance(tc, dict)
                and not str(tc.get("tool", "")).startswith(("phase2_engine:", "compliance_"))
            ]
            # Counted apart from rows, and shown apart. An action is something the tool
            # PROPOSES — expedite this order, claim this credit — not a record it fetched, so
            # folding it into the row count would mean "12 rows" included one thing nobody
            # retrieved. Reported in its own clause instead: the figure keeps meaning records,
            # and the actions waiting on a decision are visible rather than buried.
            actions = 0
            rows = 0
            for tc in tool_calls:
                out_ = tc.get("output") if isinstance(tc, dict) and isinstance(tc.get("output"), dict) else {}
                # Row lists sit at the top level or one level down (the coverage tool nests
                # its per-scope report under "buildings" / "vendors").
                acts = out_.get("actions")
                if isinstance(acts, list):
                    actions += len(acts)
                before = rows
                for key in cls._ROW_KEYS:
                    v = out_.get(key)
                    if isinstance(v, list):
                        rows += len(v)
                    elif isinstance(v, dict):
                        inner = v.get(key)
                        if isinstance(inner, list):
                            rows += len(inner)
                # A tool whose list is legitimately empty still READ something. "Which assets
                # have never been scored" returns an empty `assets` list and `in_scope: 53`;
                # the panel said "1 tool, 0 rows" as if nothing had been fetched. Where a
                # tool reports how many rows it examined, that is the figure to show.
                if rows == before and isinstance(out_.get("in_scope"), int):
                    rows += int(out_["in_scope"])
            steps.append(
                {
                    "stage": "data",
                    "label": (
                        f"Fetched the data — {len(tools)} tool{'s' if len(tools) != 1 else ''}, "
                        f"{rows} row{'s' if rows != 1 else ''}"
                        + (f", {actions} action{'s' if actions != 1 else ''} ready"
                           if actions else "")
                    ),
                    "actions_ready": actions,
                    "detail": ", ".join(tools),
                    **cls._step_cost("sub_agent"),
                }
            )
        return steps

    @staticmethod
    def _register_index(rows: list[dict[str, Any]]) -> str:
        """One line per register row — what a reviewer needs to tell cited from invented."""
        if not rows:
            return "(no rows — the answer should cite no certificate)"
        lines = []
        for r in rows[:120]:
            # A Building-scope row belongs to the building; the vendor on it is who issued
            # the document. Listing the vendor first made the reviewer see "RDM Electrical"
            # where the answer said "Building 5" and hedge on a name that was correct.
            if str(r.get("cert_scope") or "").lower() == "building":
                owner = (
                    r.get("building_name")
                    or r.get("site_label")
                    or (f"{r.get('vendor_name')} (issuer; no building named)" if r.get("vendor_name") else None)
                    or "—"
                )
            else:
                owner = r.get("vendor_name") or r.get("building_name") or r.get("site_label") or "—"
            lines.append(
                f"- {r.get('certificate_type_code')} | {owner} | expiry "
                f"{str(r.get('expiry_date'))[:10]} | {r.get('status')} | forensics "
                f"{r.get('forensics_risk_score')}/{r.get('forensics_verdict')}"
            )
        if len(rows) > 120:
            lines.append(f"- …and {len(rows) - 120} further row(s)")
        return "\n".join(lines)

    async def _review_compliance_answer(
        self,
        user_message: str,
        analysis: dict[str, Any],
        pack_facts: dict[str, Any] | None,
        code_findings: list[str],
        rows: list[dict[str, Any]] | None = None,
        tool_results: list[dict[str, Any]] | None = None,
        _attempt: int = 1,
        _effort: str | None = None,
        _max_tokens: int | None = None,
    ) -> dict[str, Any] | None:
        """Second opinion before the answer ships. Returns None if unavailable.

        ``tool_results`` is every call the author made, verbatim. The reviewer used to see only
        pack facts and register rows, so an answer built from get_compliance_coverage was judged
        with no data at all: it named one building "the worst" when four were tied, and the
        reviewer could not know. Code does not pick which results matter; it hands over all of
        them and the reviewer reads.

        A reviewer rather than more rules, because the questions are open-ended: the failure
        we caught was a dropped requirement and an invented total, but the next one will have
        a shape no gate anticipated. Code checks what it can prove and hands the rest to a
        reader whose only job is to disbelieve the answer.

        It is given the register index as well as the pack. Told to check grounding while
        holding only the pack counts, it reported real vendor names and real expiry dates as
        unsupported — a reviewer that cannot see the evidence rejects the evidence, and its
        corrections then damage a correct answer.

        A reply that ran out of room is asked for once more, thinking less with twice the room
        (25 Nov 2026: on 9 Nov all 4,000 output tokens went on thinking, the reply was "", and the
        answer shipped unreviewed). Any other unreadable reply still means no review.
        """
        api_key = (getattr(settings, "anthropic_api_key", "") or "").strip()
        if not api_key:
            return None
        model = (getattr(settings, "compliance_summary_model", "") or DEFAULT_COMPLIANCE_SUMMARY_MODEL).strip()
        # Everything the reader will see, including the panels code attaches after the model
        # has finished. The missing-duty panel was invisible here, so a statutory-list
        # question shipped with 22 "nothing on record" rows and 44 buttons beneath it and the
        # reviewer reported nothing to correct — it had not been shown the thing to correct.
        missing = [
            o
            for o in (analysis.get("offers") or [])
            if isinstance(o, dict) and o.get("kind") in {"attach_certificate", "log_outstanding"}
        ]
        panels: list[dict[str, Any]] = []
        if missing:
            types = sorted({str(o.get("certificate_type_code")) for o in missing})
            scopes = sorted({str(o.get("cert_scope")) for o in missing if o.get("cert_scope")})
            panels.append(
                {
                    "id": self._PANEL_MISSING_DUTIES,
                    "title": "Required, nothing on record",
                    "shows": (
                        f"{len(types)} required {'/'.join(scopes) or 'pack'} types the "
                        "portfolio holds no certificate for, each with Attach and "
                        "Log-outstanding buttons. It reports what is MISSING from the "
                        "register. Judge whether the question asked for that."
                    ),
                }
            )
        answer_text = json.dumps(
            {
                "narrative": analysis.get("narrative"),
                "kpis": analysis.get("kpis"),
                "groups": analysis.get("groups"),
                "actions": analysis.get("actions"),
                "insights": analysis.get("insights"),
                "panels_attached_after_writing": panels,
            },
            default=str,
            ensure_ascii=False,
        )[:60000]
        try:
            import anthropic

            client = anthropic.AsyncAnthropic(api_key=api_key)
            # A narrative-only answer (one fact, one paragraph) gives the reviewer little to
            # weigh, so it reads at low effort; anything with tiles, groups or a table gets
            # the configured effort. Which zones exist is a fact of the answer, not a judgement.
            zones = [
                k for k in ("kpis", "groups", "certificates", "actions", "insights")
                if analysis.get(k)
            ]
            review_effort = _effort or (
                "low" if not zones
                else (getattr(settings, "compliance_review_effort", "") or "medium").strip()
            )
            review_max_tokens = _max_tokens or 4000
            _t0 = time.perf_counter()
            activity_log.fire(
                agent="compliance", stage="review", direction="input", model=model,
                summary="review of: " + (user_message or "")[:250],
                payload={
                    "system_prompt": self._REVIEWER_PROMPT,
                    "user_message": {
                        "question": user_message[:1000],
                        "pack_facts": pack_facts or {},
                        "register_index": self._register_index(rows or []),
                        "tool_results_digest": self._tool_results_digest(tool_results),
                        "code_findings": code_findings,
                        "answer_under_review": answer_text,
                    },
                    "params": {"effort": review_effort, "max_tokens": review_max_tokens,
                               "schema": "review", "attempt": _attempt},
                },
            )
            message = await client.messages.create(
                model=model,
                max_tokens=review_max_tokens,
                output_config={
                    "effort": review_effort,
                    "format": {"type": "json_schema", "schema": self._REVIEW_SCHEMA},
                },
                system=self._cached_system(self._REVIEWER_PROMPT),
                messages=[
                    {
                        "role": "user",
                        "content": (
                            f"QUESTION:\n{user_message[:1000]}\n\n"
                            f"COMPUTED PACK FACTS (authoritative):\n"
                            f"{json.dumps(pack_facts or {}, default=str, ensure_ascii=False)[:20000]}\n\n"
                            f"REGISTER INDEX — every row the answer may cite. A name, date "
                            f"or score that appears here IS grounded:\n"
                            f"{self._register_index(rows or [])}\n\n"
                            f"TOOL RESULTS THE AUTHOR FETCHED (verbatim; the answer must agree "
                            f"with these, including any tie they show):\n"
                            f"{self._tool_results_digest(tool_results)}\n\n"
                            f"CONTRADICTIONS ALREADY FOUND BY CODE:\n"
                            + ("\n".join(f"- {f}" for f in code_findings) or "- none")
                            + f"\n\nANSWER UNDER REVIEW:\n{answer_text}"
                        ),
                    }
                ],
            )
        except Exception as exc:  # noqa: BLE001 — review must never break the turn
            log.warning("compliance.review.failed", model=model, error=str(exc)[:300])
            activity_log.fire(
                agent="compliance", stage="review", direction="error", summary=str(exc)[:300],
                ok=False, error=str(exc), model=model,
            )
            return None
        llm_cost.record(
            "reviewer",
            model,
            llm_cost.usage_from_anthropic(message.usage),
            (time.perf_counter() - _t0) * 1000,
            effort=review_effort,
        )
        raw = next(
            (b.text for b in (message.content or []) if getattr(b, "type", "") == "text"),
            "",
        )
        try:
            review = json.loads(raw)
        except Exception as exc:  # noqa: BLE001
            stop = str(getattr(message, "stop_reason", "") or "")
            log.warning("compliance.review.unparsable", error=str(exc)[:200], stop_reason=stop,
                        attempt=_attempt, max_tokens=review_max_tokens, effort=review_effort)
            activity_log.fire(
                agent="compliance", stage="review", direction="error",
                summary="unparsable review", ok=False, error=str(exc), model=model,
                payload={"raw": raw, "stop_reason": stop, "attempt": _attempt},
            )
            if stop == "max_tokens" and _attempt == 1:
                return await self._review_compliance_answer(
                    user_message, analysis, pack_facts, code_findings, rows=rows,
                    tool_results=tool_results, _attempt=2, _effort="low",
                    _max_tokens=review_max_tokens * 2,
                )
            return None
        activity_log.fire(
            agent="compliance", stage="review", direction="output",
            summary=str(review.get("verdict") or review.get("summary") or "review")[:300],
            model=model, latency_ms=(time.perf_counter() - _t0) * 1000,
            input_tokens=getattr(message.usage, "input_tokens", None),
            output_tokens=getattr(message.usage, "output_tokens", None),
            payload={"review": review, "code_findings": code_findings,
                     "answer_under_review": answer_text},
        )
        return review

    @staticmethod
    def _revision_brief(
        code_findings: list[str], review: dict[str, Any] | None, pack_facts: dict[str, Any] | None
    ) -> str:
        """What the analyst is told to fix. Specific defects, not "try again"."""
        lines: list[str] = [
            "YOUR PREVIOUS ANSWER WAS REVIEWED AND MUST BE CORRECTED BEFORE IT IS SHOWN.",
            "Keep everything that was right — the structure, the ranking, the judgement. Fix "
            "only what is listed, and do not drop anything to make the list shorter.",
        ]
        for f in code_findings:
            lines.append(f"- {f}")
        for f in (review or {}).get("findings") or []:
            if isinstance(f, dict) and f.get("detail"):
                lines.append(f"- [{f.get('severity', 'error')}] {str(f['detail'])[:400]}")
        missing = [str(c) for c in ((review or {}).get("missing_type_codes") or [])][:60]
        if missing:
            lines.append(
                "- These required pack types are missing from the answer and must appear, "
                "each named with what it is: " + ", ".join(missing) + ". Take each one's name "
                "and scope from the pack list you fetched. Every type appears exactly once, under "
                "its own scope. Do not repeat a type, move one across scopes, or invent a name to "
                "reach a total: if your list and the total disagree, the list is what is wrong."
            )
        if pack_facts:
            lines.append(
                "- Use these totals verbatim: "
                + json.dumps(
                    {
                        s: {
                            "required_types": (v or {}).get("required_types"),
                            "types_with_nothing_on_record": (v or {}).get(
                                "types_with_nothing_on_record"
                            ),
                        }
                        for s, v in (pack_facts.get("by_scope") or {}).items()
                    },
                    ensure_ascii=False,
                )
            )
        return "\n".join(lines) + "\n\n"

    @staticmethod
    def _sub_question_brief(
        sub_questions: list[dict[str, Any]] | None, user_message: str
    ) -> str:
        """The section ids the analyst must use, one per line."""
        subs = sub_questions or [{"id": "q1", "text": user_message}]
        return "\n".join(
            f"- {sq.get('id') or 'q1'}: {str(sq.get('text') or user_message)[:300]}"
            for sq in subs
        )

    #: The analyst's output budget. 16000 let it write 7-8k tokens of prose per pass (80 s for
    #: the first draft of turn-aff1e9826ca44ec1, 75 s for its revision); the answer schema does
    #: not need it, and the counts it got wrong there are now handed to it as facts.
    _ANALYST_MAX_TOKENS = 6000

    #: Said to the analyst before the data (12 Nov 2026). The orchestrator now writes the answer's
    #: text from the analyst's cards (_answer_over_analyst), so the analyst's prose is a draft: a
    #: long one costs time and is thrown away. And the commonest thing the reviewer sent back was
    #: scope - "Which certificates have lapsed at Bishopsgate Tower?" answered with a vendor
    #: block-state dashboard - which cost a 27 s review and a 24 s rewrite to undo
    #: (turn-6aee3e0dcf8a4b27: 89 of 99 s). Said up front, it need not be undone.
    _CARDS_BRIEF = (
        "HOW YOUR OUTPUT IS USED: the orchestrator writes the final wording from your cards and the "
        "rows; your prose is only its draft.\n"
        "- Build ONLY what the question asks for. A question that lists or counts (which / list / show / "
        "how many) gets the count, the matching certificates, and the actions for THOSE certificates. Do "
        "not add vendor block-state analysis, accreditation reviews, PPM schedules or a wider risk "
        "dashboard unless the question asks about them.\n"
        "- Keep `narrative` to one or two sentences and each section's narrative to one sentence. Leave "
        "`groups` empty.\n\n"
    )

    @staticmethod
    def _model_review_needed(code_findings: list[str] | None, taxonomy: bool) -> bool:
        """Whether a second model reads the analyst's answer before it goes on (12 Nov 2026).

        It did for every compliance answer: 27 s, and 24 s more when it sent the answer back. Its
        two jobs were to disbelieve the prose and to catch what code cannot. The prose is now a
        draft: the orchestrator's final step writes the text from the rows and traces every figure,
        and the cards are checked against the rows in code (_validate_compliance_response). So the
        reader is kept for what still needs one - a figure the code checks dispute, and a question
        about what the law requires, where a missing duty is something only a reader notices."""
        return bool(code_findings) or bool(taxonomy)
    #: Lapsed ids listed in the facts block before the rest are counted.
    _FACTS_MAX_IDS = 80

    @classmethod
    def _compliance_facts(cls, rows: list[dict[str, Any]] | None) -> str:
        """Counts the analyst must not do itself, computed from the rows it is about to read.

        The reviewer's most common finding was an undercount - the first draft of "expired
        certificates by vendor and building" said eight where the rows held nine, and the
        75-second revision existed only to fix that. Code can assert the counts; the model's job
        is the judgement. Returns a text block for the prompt, or "" with no rows."""
        if not rows:
            return ""

        def scope(r: dict[str, Any]) -> str:
            return "vendor" if str(r.get("cert_scope") or "").lower() == "vendor" else "building"

        def ident(r: dict[str, Any]) -> str:
            typ = r.get("certificate_type_code") or r.get("cert_type") or "certificate"
            owner = (r.get("vendor_name") if scope(r) == "vendor" else (r.get("building_name") or r.get("site_name") or r.get("building_register_name"))) or "?"
            exp = str(r.get("expiry_date") or "")[:10]
            return f"{r.get('id')} · {typ} · {owner}" + (f" · expiry {exp}" if exp else "")

        # The flags (is_lapsed, is_expiring_soon, is_blocked) are set by one fetch path and not by
        # another: the cron run of 4 Oct 2026 handed the analyst "by status: Lapsed 9" and
        # "lapsed/expired: 0" in the same block, and the analyst believed the zero. Status and
        # dates are on every row; the flags are only a shortcut.
        from datetime import date as _date

        from .compliance_answer import _is_at_risk, _is_blocked, _is_lapsed

        def days_of(r: dict[str, Any]) -> int | None:
            d = r.get("days_to_expiry")
            if isinstance(d, int):
                return d
            exp = str(r.get("expiry_date") or "")[:10]
            try:
                return (_date.fromisoformat(exp) - _date.today()).days if exp else None
            except ValueError:
                return None

        def is_lapsed(r: dict[str, Any]) -> bool:
            d = days_of(r)
            return bool(r.get("is_lapsed")) or _is_lapsed(r) or (d is not None and d < 0)

        def is_expiring(r: dict[str, Any]) -> bool:
            if is_lapsed(r):
                return False
            d = days_of(r)
            return bool(r.get("is_expiring_soon")) or _is_at_risk(r) or (d is not None and 0 <= d <= 90)

        total = len(rows)
        lapsed = [r for r in rows if is_lapsed(r)]
        expiring = [r for r in rows if is_expiring(r)]
        blocked = [r for r in rows if r.get("is_blocked") or _is_blocked(r)]
        by_status: dict[str, int] = {}
        for r in rows:
            by_status[str(r.get("status") or "unknown")] = by_status.get(str(r.get("status") or "unknown"), 0) + 1

        def tally(items: list[dict[str, Any]], key) -> list[str]:
            out: dict[str, int] = {}
            for r in items:
                out[key(r)] = out.get(key(r), 0) + 1
            return [f"{k}: {v}" for k, v in sorted(out.items(), key=lambda kv: (-kv[1], kv[0]))]

        lines = [
            "FACTS (computed by code from the register rows below - authoritative; every count and every id in "
            "your kpis, groups and certificates MUST agree with these; do not recount the rows yourself):",
            f"- rows: {total} ({sum(1 for r in rows if scope(r) == 'building')} building-scope, "
            f"{sum(1 for r in rows if scope(r) == 'vendor')} vendor-scope)",
            "- by status: " + ", ".join(f"{k} {v}" for k, v in sorted(by_status.items(), key=lambda kv: -kv[1])),
            f"- lapsed/expired: {len(lapsed)} total = {sum(1 for r in lapsed if scope(r) == 'vendor')} vendor accreditation(s) "
            f"+ {sum(1 for r in lapsed if scope(r) == 'building')} building certificate(s)",
        ]
        if lapsed:
            lines.append("  lapsed by vendor: " + ("; ".join(tally([r for r in lapsed if scope(r) == "vendor"], lambda r: str(r.get("vendor_name") or "?"))) or "none"))
            lines.append("  lapsed by building: " + ("; ".join(tally([r for r in lapsed if scope(r) == "building"], lambda r: str(r.get("building_name") or r.get("site_name") or r.get("building_register_name") or "?"))) or "none"))
            lines.append("  lapsed ids (" + str(len(lapsed)) + "):")
            lines.extend("    " + ident(r) for r in lapsed[: cls._FACTS_MAX_IDS])
            if len(lapsed) > cls._FACTS_MAX_IDS:
                lines.append(f"    … and {len(lapsed) - cls._FACTS_MAX_IDS} more (all in the rows)")
        lines.append(f"- expiring within 90 days (not yet lapsed): {len(expiring)}"
                     + (" - " + "; ".join(ident(r) for r in expiring[:20]) if expiring else ""))
        lines.append(f"- on a blocked vendor: {len(blocked)}"
                     + (" - " + "; ".join(sorted({str(r.get('vendor_name') or '?') for r in blocked})) if blocked else ""))
        return "\n".join(lines) + "\n\n"

    @classmethod
    def _facts_fallback(cls, draft: dict[str, Any] | None, rows: list[dict[str, Any]] | None,
                        review: dict[str, Any] | None) -> dict[str, Any] | None:
        """The answer when the reviewer said revise and the revision never parsed: the counts
        and names the register holds, written by code - never the draft the reviewer rejected.

        4 Oct 2026, a scheduled "which certificates expired?": draft said 0 (the FACTS flags
        were empty), the reviewer caught it, the 59 s revision was cut mid-JSON, and the
        rejected draft shipped. None without rows (nothing to assert).
        """
        if not rows:
            return None
        facts = cls._compliance_facts(rows)
        from .compliance_answer import _is_at_risk, _is_blocked, _is_lapsed

        def name(r: dict[str, Any]) -> str:
            typ = r.get("certificate_type_code") or r.get("cert_type") or "certificate"
            owner = r.get("vendor_name") if str(r.get("cert_scope") or "").lower() == "vendor" else (r.get("building_name") or r.get("site_name") or r.get("building_register_name"))
            exp = str(r.get("expiry_date") or "")[:10]
            return f"{typ} — {owner or '?'}" + (f" (expired {exp})" if exp else "")

        lapsed = [r for r in rows if _is_lapsed(r) or r.get("is_lapsed")]
        expiring = [r for r in rows if not (_is_lapsed(r) or r.get("is_lapsed")) and (_is_at_risk(r) or r.get("is_expiring_soon"))]
        blocked = sorted({str(r.get("vendor_name") or "?") for r in rows if _is_blocked(r) or r.get("is_blocked")})
        ids = lambda xs: [str(r.get("id")) for r in xs if r.get("id")]  # noqa: E731
        narrative = (f"{len(lapsed)} certificate{'s have' if len(lapsed) != 1 else ' has'} lapsed or expired out of {len(rows)} on the register"
                     + (f"; {len(expiring)} more expire within 90 days" if expiring else "")
                     + (f"; blocked vendors: {', '.join(blocked)}" if blocked else "") + ". "
                     + ("Lapsed: " + "; ".join(name(r) for r in lapsed[:12]) + ("…" if len(lapsed) > 12 else "") + "." if lapsed else "No certificate has lapsed."))
        sev = "critical" if lapsed else ("warning" if expiring else "ok")
        groups = []
        by_owner: dict[str, list[dict[str, Any]]] = {}
        for r in lapsed:
            owner = str((r.get("vendor_name") if str(r.get("cert_scope") or "").lower() == "vendor" else (r.get("building_name") or r.get("site_name") or r.get("building_register_name"))) or "?")
            by_owner.setdefault(owner, []).append(r)
        for owner, rs in sorted(by_owner.items(), key=lambda kv: -len(kv[1])):
            scope = "Vendor" if str(rs[0].get("cert_scope") or "").lower() == "vendor" else "Building"
            groups.append({"owner": owner, "scope": scope, "severity": "critical", "headline": f"{len(rs)} lapsed",
                           "points": [name(r) for r in rs[:6]], "cert_ids": ids(rs), "sub_question_id": "q1"})
        out = {
            "narrative": narrative,
            "sections": [], "groups": groups[:8],
            "kpis": [{"count": len(lapsed), "label": "Lapsed or expired", "sublabel": "status Lapsed/Expired or past expiry", "severity": "critical" if lapsed else "ok", "unit": "certificates", "cert_ids": ids(lapsed)},
                     {"count": len(expiring), "label": "Expiring within 90 days", "sublabel": "not yet lapsed", "severity": "warning" if expiring else "ok", "unit": "certificates", "cert_ids": ids(expiring)},
                     {"count": len(blocked), "label": "Blocked vendors", "sublabel": "an accreditation lapsed", "severity": "critical" if blocked else "ok", "unit": "vendors", "cert_ids": []}],
            "actions": [{"title": f"Renew or reassign: {name(r)}", "scope": "Vendor" if str(r.get("cert_scope") or "").lower() == "vendor" else "Building",
                         "severity": "critical", "tags": ["lapsed"], "cert_ids": ids([r]), "sub_question_id": "q1"} for r in lapsed[:6]],
            "insights": [], "certificates": (draft or {}).get("certificates") or [], "pending": [], "offers": [],
            "validation": {**((draft or {}).get("validation") or {}),
                           "review": {"reviewer": (review or {}).get("reason"), "revision": "failed to parse; answer built from the register counts", "facts": facts[:1500]}},
        }
        log.warning("compliance.revision_failed.facts_fallback", lapsed=len(lapsed), rows=len(rows))
        return out

    @classmethod
    def _salvage_cut_analysis(cls, *raws: str) -> dict[str, Any] | None:
        """The zones a reply cut off by max_tokens finished, or None (25 Nov 2026).

        13 analyst answers were lost between 27 Oct and 16 Nov, most cut deep inside the JSON
        ("Unterminated string starting at: line 1 column 9684") after the narrative and the tiles
        had been written in full. Each zone that closed is kept, read by the same _ZoneStreamer
        the UI paints from; the zone being written when the room ran out is left out, never
        completed (agents/lenient_json.py: guessing the rest would invent an answer). Without a
        finished narrative there is no answer to keep. Of several replies, the one that finished
        the most zones wins; the first given wins a tie.
        """
        keys = set(cls._COMPLIANCE_RESPONSE_SCHEMA["properties"])
        best: dict[str, Any] | None = None
        for raw in raws:
            if not raw:
                continue
            zones = {k: v for k, v, final in _ZoneStreamer(keys).feed(raw) if final}
            if not str(zones.get("narrative") or "").strip():
                continue
            if best is None or len(zones) > len(best):
                best = zones
        return best

    async def _claude_analyse_compliance(
        self,
        user_message: str,
        data_json: str,
        on_zone: Any = None,
        sub_questions: list[dict[str, Any]] | None = None,
        query_notes: str = "",
        taxonomy: bool = False,
        role: str = "analyst",
        facts: str = "",
        _attempt: int = 1,
        _effort: str | None = None,
        _max_tokens: int | None = None,
        _cut: str = "",
        _no_think: bool = False,
    ) -> dict[str, Any] | None:
        """Reasoning pass: returns the typed compliance response object, or None.

        Every call is recorded in the activity log — input (question, data, sub-questions)
        and output (the typed response) — so a wrong answer can be replayed.

        When `on_zone` is given it is awaited with (key, value) as each top-level zone
        finishes streaming, so the UI can paint the narrative and KPIs first.

        A reply that cannot be read is asked for once more (2 Nov 2026: 6,000 of 6,000 output
        tokens spent thinking over 152,918 input tokens left no text, and the answer lost its
        cards). When the reply ran out of room, the second ask thinks less and has twice the room.
        When that is cut as well, the zones either cut reply finished are kept
        (_salvage_cut_analysis, 25 Nov 2026); `_cut` carries the first reply to the second ask.

        A first reply that spent ALL its room thinking and wrote nothing is asked again with
        thinking off where the model allows it (`_no_think`, 15 Dec 2026): "Build the audit pack for
        Compliance" thought through 6,000 tokens, was asked again at low effort with 12,000, thought
        through those too - 189 s, $0.50 and no cards. Thinking counts against max_tokens, so a lower
        effort alone did not leave room for the answer.
        """
        api_key = (getattr(settings, "anthropic_api_key", "") or "").strip()
        if not api_key:
            return None
        if not query_notes.startswith(self._CARDS_BRIEF):
            query_notes = self._CARDS_BRIEF + query_notes
        model = (
            getattr(settings, "compliance_summary_model", "") or DEFAULT_COMPLIANCE_SUMMARY_MODEL
        ).strip()
        max_tokens = _max_tokens or self._ANALYST_MAX_TOKENS
        try:
            import anthropic

            client = anthropic.AsyncAnthropic(api_key=api_key)
            # The blank line belongs to the join, not to either document: taxonomy.md is
            # appended to answering.md only when the question asks what the law requires.
            effort = _effort or (
                getattr(settings, "compliance_analyst_effort", "") or "medium"
            ).strip()
            _t0 = time.perf_counter()
            system_text = "\n\n---\n\n".join(
                [self._ANALYST_CONTEXT_DOCS, self._ANALYST_PROMPT]
                + ([self._TAXONOMY_DIRECTIVE] if taxonomy else [])
                # How a facilities manager weighs what was found; the analyst writes the answer.
                + ([fm_lens()] if fm_lens() else [])
            )
            activity_log.fire(
                agent="compliance", stage=role, direction="input", model=model,
                summary=(user_message or "")[:300],
                payload={
                    "system_prompt": system_text,
                    "user_message": {
                        "question": user_message,
                        "sub_questions": self._sub_question_brief(sub_questions, user_message),
                        "query_notes": query_notes,
                        "facts": facts,
                        "data_json": data_json,
                    },
                    "params": {"effort": effort, "taxonomy": taxonomy, "max_tokens": max_tokens,
                               "thinking": (_thinking_off(model) or {}).get("type", "adaptive")
                               if _no_think else "adaptive", "schema": "compliance_response",
                               "attempt": _attempt},
                },
            )
            thinking = (_thinking_off(model) if _no_think else None) or {"type": "adaptive"}
            async with client.messages.stream(
                model=model,
                max_tokens=max_tokens,
                thinking=thinking,
                output_config={
                    "effort": effort,
                    "format": {
                        "type": "json_schema",
                        "schema": self._COMPLIANCE_RESPONSE_SCHEMA,
                    },
                },
                system=self._cached_system(system_text),
                messages=[
                    {
                        "role": "user",
                        "content": (
                            f"QUESTION:\n{user_message}\n\n"
                            f"PARTS OF THE QUESTION (use these ids verbatim):\n"
                            f"{self._sub_question_brief(sub_questions, user_message)}\n\n"
                            f"{query_notes}"
                            f"{facts}"
                            f"CERTIFICATE REGISTER (JSON):\n{data_json}"
                        ),
                    }
                ],
            ) as stream:
                if on_zone is None:
                    message = await stream.get_final_message()
                else:
                    # Progressive: emit each zone the moment it closes, rather than waiting
                    # for the whole object.
                    scanner = _ZoneStreamer(set(self._COMPLIANCE_RESPONSE_SCHEMA["properties"]))
                    async for event in stream:
                        delta = getattr(getattr(event, "delta", None), "text", None)
                        if not delta:
                            continue
                        for key, value, _final in scanner.feed(delta):
                            await on_zone(key, value)
                    message = await stream.get_final_message()
        except Exception as exc:  # noqa: BLE001
            log.warning(
                "compliance.analyst.failed", model=model, error=str(exc)[:300]
            )
            activity_log.fire(
                agent="compliance", stage=role, direction="error", summary=str(exc)[:300],
                ok=False, error=str(exc), model=model,
            )
            return None

        llm_cost.record(
            role,
            model,
            llm_cost.usage_from_anthropic(message.usage),
            (time.perf_counter() - _t0) * 1000,
            effort=effort,
            taxonomy=taxonomy,
        )
        raw = next(
            (b.text for b in (message.content or []) if getattr(b, "type", "") == "text"),
            "",
        )
        try:
            # A model's slip (a trailing comma, a missing value) is read as meant, never guessed
            # at (agents/lenient_json.py); the payload is validated below as any other.
            payload, slips = lenient_json.loads(raw)
            if slips:
                log.info("compliance.analyst.repaired", slips=sorted(set(slips)))
        except Exception as exc:  # noqa: BLE001
            stop = str(getattr(message, "stop_reason", "") or "")
            log.warning("compliance.analyst.unparsable", error=str(exc)[:200], stop_reason=stop,
                        raw_chars=len(raw), attempt=_attempt, max_tokens=max_tokens, effort=effort)
            activity_log.fire(
                agent="compliance", stage=role, direction="error",
                summary="unparsable analyst response", ok=False, error=str(exc), model=model,
                payload={"raw": raw, "stop_reason": stop, "attempt": _attempt},
            )
            out_of_room = stop == "max_tokens"
            if _attempt > 1:
                # Only a reply cut short by the room is read for what it finished.
                salvaged = self._salvage_cut_analysis(raw if out_of_room else "", _cut)
                if salvaged is None:
                    return None
                log.warning("compliance.analyst.salvaged", zones=sorted(salvaged),
                            attempt=_attempt, max_tokens=max_tokens, effort=effort)
                activity_log.fire(
                    agent="compliance", stage=role, direction="output",
                    summary=str(salvaged.get("narrative") or "")[:300], model=model,
                    latency_ms=(time.perf_counter() - _t0) * 1000,
                    input_tokens=getattr(message.usage, "input_tokens", None),
                    output_tokens=getattr(message.usage, "output_tokens", None),
                    payload={"response": salvaged, "effort": effort, "taxonomy": taxonomy,
                             "salvaged_from_cut_reply": True},
                )
                return salvaged
            return await self._claude_analyse_compliance(
                user_message, data_json, on_zone=on_zone, sub_questions=sub_questions,
                query_notes=query_notes, taxonomy=taxonomy, role=role, facts=facts, _attempt=2,
                _effort="low" if out_of_room else effort,
                _max_tokens=max_tokens * 2 if out_of_room else max_tokens,
                _cut=raw if out_of_room else "",
                # Nothing written at all: the room went to thinking. Ask without it.
                _no_think=out_of_room and not raw.strip(),
            )

        activity_log.fire(
            agent="compliance", stage=role, direction="output",
            summary=str(payload.get("narrative") or "")[:300], model=model,
            latency_ms=(time.perf_counter() - _t0) * 1000,
            input_tokens=getattr(message.usage, "input_tokens", None),
            output_tokens=getattr(message.usage, "output_tokens", None),
            payload={"response": payload, "effort": effort, "taxonomy": taxonomy},
        )
        log.info(
            "compliance.stage3.analyst",
            model=model,
            input_tokens=getattr(message.usage, "input_tokens", None),
            output_tokens=getattr(message.usage, "output_tokens", None),
            kpis=len(payload.get("kpis") or []),
            actions=len(payload.get("actions") or []),
            insights=len(payload.get("insights") or []),
            certificates=len(payload.get("certificates") or []),
            sections=len(payload.get("sections") or []),
            narrative_chars=len(payload.get("narrative") or ""),
        )
        return payload

    async def _claude_summarize(self, system_text: str, human_text: str) -> str | None:
        """Run the compliance summary on Claude. Returns None if unavailable, so the caller
        can fall back to the orchestrator's default model."""
        api_key = (getattr(settings, "anthropic_api_key", "") or "").strip()
        if not api_key:
            return None
        model = (
            getattr(settings, "compliance_summary_model", "") or DEFAULT_COMPLIANCE_SUMMARY_MODEL
        ).strip()
        try:
            import anthropic

            client = anthropic.AsyncAnthropic(api_key=api_key)
            # Stream: the portfolio JSON can be ~90 KB, and streaming keeps a long request
            # from hitting the HTTP timeout.
            async with client.messages.stream(
                model=model,
                max_tokens=16000,
                thinking={"type": "adaptive"},
                output_config={"effort": "high"},
                system=system_text,
                messages=[{"role": "user", "content": human_text}],
            ) as stream:
                message = await stream.get_final_message()
        except Exception as exc:  # noqa: BLE001 — never let this break the turn
            log.warning(
                "orchestrator.compliance.claude_summary_failed",
                model=model,
                error=str(exc)[:300],
            )
            activity_log.fire(
                agent="compliance", stage="summary", direction="error", summary=str(exc)[:300],
                ok=False, error=str(exc), model=model,
            )
            return None

        parts = [
            b.text for b in (message.content or []) if getattr(b, "type", "") == "text"
        ]
        out = "\n".join(p for p in parts if p).strip()
        activity_log.fire(
            agent="compliance", stage="summary", direction="output" if out else "error",
            summary=(out or "empty answer")[:300], ok=bool(out), model=model,
            input_tokens=getattr(message.usage, "input_tokens", None),
            output_tokens=getattr(message.usage, "output_tokens", None),
            payload={"answer": out, "stop_reason": getattr(message, "stop_reason", None),
                     "provider": "anthropic"},
        )
        if not out:
            return None
        # STAGE 3 LOG — the summary the model produced.
        log.info(
            "compliance.stage3.llm_summary",
            provider="anthropic",
            model=model,
            input_tokens=getattr(message.usage, "input_tokens", None),
            output_tokens=getattr(message.usage, "output_tokens", None),
            stop_reason=getattr(message, "stop_reason", None),
            answer_chars=len(out),
            # rows the model actually listed, so the log shows what the user will see
            listed_rows=out.count("- **") + out.count("\n- "),
            preview=out[:400],
        )
        if settings.compliance_debug_payloads:
            log.info("compliance.stage3.llm_answer_full", answer=out)
        return out

    async def _maybe_compliance_posture_shortcut(
        self,
        user_message: str,
        session_id: str,
        on_zone: Any = None,
    ) -> dict[str, Any] | None:
        """Answer a full compliance-posture question deterministically from the whole portfolio.

        The LLM path filters the list to a single lifecycle status (e.g. at-risk), which silently
        drops the blocked/lapsed vendors the same question asked to highlight. Here we always pull
        the summary plus the UNFILTERED vendor (and building, when in scope) portfolios, then let
        build_deterministic_compliance_answer group them into Blocked / Lapsed / At-risk sections.
        """
        # Neither caller (_stateful_preflight_shortcut, run_stateful) opens a ledger before
        # reaching here, so without this the compliance_pipeline output below always attaches
        # cost=None — the turn's model calls (routing, any LLM this shortcut itself uses) were
        # never being recorded at all. Guarded exactly like _invoke_phase2_engine's own
        # begin_turn call, so a turn that DID start a ledger upstream keeps its entries.
        # Not in a space without compliance (2 Nov 2026): in Ops Brain this shortcut, which runs
        # before routing, answered "which certificates expire next month" from the register; the
        # router, which applies the space, then never saw it.
        if not spaces.allows(spaces.current(), "compliance"):
            log.info("orchestrator.compliance.preflight_stood_down", session_id=session_id,
                     reason="space", space=spaces.current())
            return None
        if llm_cost.current() is None:
            llm_cost.begin_turn(session_id)
        if compliance_skill_path_enabled():
            # COMPLIANCE_SKILL_PATH=1 — stand down so the question reaches the orchestrator
            # and, through it, the compliance sub-agent with its own skill files. This
            # shortcut answers before the orchestrator model is ever asked, which is why six
            # of eight test questions never reached a sub-agent; the flag exists so both
            # paths can be run against the same question rather than argued about.
            log.info(
                "orchestrator.compliance.preflight_stood_down",
                session_id=session_id,
                reason="COMPLIANCE_SKILL_PATH",
            )
            return None

        msg = " ".join((user_message or "").strip().lower().split())
        # A question about work orders belongs to the work-order engine, or to the planner when it
        # also asks about certificates - not to the certificate register alone.
        if _NAMES_WORK_ORDERS.search(msg):
            log.info("orchestrator.compliance.preflight_stood_down", session_id=session_id,
                     reason="names work orders")
            return None
        # Nor does a question about the owner's property records (4 Dec 2026): a lease expires and
        # an insurance policy has coverage, and "How many leases expire in 2027, by month?" was
        # answered from the certificate register that it held no leases. They have registers of
        # their own, which the record-question engine reads.
        if names_property_records(msg):
            log.info("orchestrator.compliance.preflight_stood_down", session_id=session_id,
                     reason="names property records")
            return None
        # Nor one the records agent answers beside compliance (11 Dec 2026): "Generate a report of
        # equipment that require inspection certificates" was answered here from the register alone,
        # before the router ran - the equipment log (the chiller's inspection is only there) never
        # reached it. The router sends it to compliance with udr alongside (_decide_dispatch).
        if records_alongside(msg):
            log.info("orchestrator.compliance.preflight_stood_down", session_id=session_id,
                     reason="records alongside")
            return None
        # This shortcut fires on loose patterns ("which vendor …"), which also match
        # contract-performance and energy questions ("which vendor has SLA completion
        # under 25h for P2"). When the PRD intent-keyword table routes the message to
        # ANOTHER Phase 2 engine and the message carries no compliance vocabulary,
        # stand down and let engine routing answer from the right tables. (The
        # non-streaming path already gates this by engine; this aligns preflight.)
        _other_engine = resolve_phase2_engine(user_message=user_message)
        if _other_engine in ("contract_performance", "energy_intelligence") and not any(
            w in msg
            for w in (
                "complian",
                "certificat",
                "accredit",
                "lapsed",
                "expir",
                "forg",
                "authenticity",
                "not on record",
                "coverage",
            )
        ):
            return None
        is_forgery = self._is_compliance_forgery_query(msg)
        is_both_scope = self._is_compliance_both_scope_status_query(msg)
        is_data_question = self._is_compliance_data_question(msg)
        if (
            not self._is_compliance_posture_query(msg)
            and not is_forgery
            and not is_both_scope
            and not is_data_question
        ):
            return None

        from .compliance_answer import build_deterministic_compliance_answer
        from .compliance_engine_agent import get_compliance_saved_space_summary

        # Scope: honour an explicit vendor/building ask; otherwise cover both. Forgery questions
        # always span both levels so they can be split out.
        wants_vendor = any(
            w in msg for w in ("vendor", "accreditation", "accredited", "contractor", "supplier")
        )
        wants_building = any(
            w in msg for w in ("building", "site", "premises", "property", "landlord")
        )
        if is_forgery or (not wants_vendor and not wants_building):
            wants_vendor = wants_building = True

        tool_calls: list[dict[str, Any]] = []
        source = "db_direct"
        # Filters that had to be widened because nothing matched all of them at once.
        relaxed_notes: list[dict[str, Any]] = []

        # The orchestrator's own plan for the turn, recorded before anything runs (12 Nov 2026).
        # This path answers before the router is asked, so 13 of the first 54 traced turns showed
        # the compliance pipeline with nothing saying who sent the question there.
        # Not when the router already planned this turn and sent it here.
        if not trace.has_plan():
            trace.on_plan(planner.one_step_plan(
                "compliance", "a certificate or accreditation question: read from the whole compliance register",
                source="keyword"), source="keyword")
        # PLANNING STEP — decide what this question needs before any tool runs, so the answer
        # can include what is relevant rather than only what was literally asked.
        plan = await self._plan_compliance_query(user_message)

        # How the answer was produced, shown in the chat itself rather than buried in the
        # activity log: what was planned, what was actually queried, what the analyst was
        # given, and what the validation gate did. Streamed live where a socket is attached,
        # and returned on the result so the non-streaming path shows the same thing.
        pipeline: list[dict[str, Any]] = []

        async def _step(step: dict[str, Any]) -> dict[str, Any]:
            pipeline.append(step)
            if on_zone is not None:
                await on_zone(self._STEP_ZONE, step)
            return step

        def _step_cost(role: str) -> dict[str, Any]:
            """The most recent ledger entry for `role`, shaped for a step's own badge.

            Read once, right after the call it describes returns — a step whose call has not
            happened yet (the analyst step is emitted before its own call, so streaming shows
            it as in progress) gets nothing here; its cost is merged in afterwards instead. A
            role the ledger never recorded (no API key, the call raised) returns {} — the step
            shows no badge rather than a guessed one.
            """
            ledger = llm_cost.current()
            entry = ledger.last(role) if ledger else None
            if not entry:
                return {}
            return {
                "ms": entry.get("ms"), "usd": entry.get("usd"), "model": entry.get("model"),
                "effort": entry.get("effort"), "cache_hit": entry.get("cache_hit"),
            }

        if on_zone is not None and plan.get("reason"):
            # Streamed ahead of the data so the activity log shows the intent first.
            await on_zone(self._PLAN_ZONE, str(plan["reason"]))
        await _step(
            {
                "stage": "plan",
                "label": "Planned the question",
                "detail": str(plan.get("reason") or ""),
                "parts": [
                    {
                        "id": sq.get("id"),
                        "text": sq.get("text"),
                        "scope": (sq.get("query") or {}).get("scope") or "both",
                        "filters": [
                            f"{f.get('field')} {f.get('op')} {f.get('value')}"
                            for f in ((sq.get("query") or {}).get("filters") or [])
                            if isinstance(f, dict)
                        ],
                    }
                    for sq in (plan.get("sub_questions") or [])
                ],
                **_step_cost("plan"),
            }
        )

        try:
            # PRIMARY — read plenum_cafm.compliance_certificates straight from Postgres:
            # every row, every field, plus the joined vendor / site / asset / location /
            # source-document context. NOTHING is filtered here by status, scope, country or
            # forensics — the LLM decides what the question asks for and filters it itself.
            # One query per sub-question, run concurrently, then unioned by certificate id.
            # Identical specs are executed once. A sub-question with no usable filters falls
            # back to the whole register, so a weak plan degrades to previous behaviour.
            subs = plan.get("sub_questions") or [{"id": "q1", "query": plan.get("query") or {}}]

            # If documents were just ingested in this session, a follow-up question is about
            # THOSE documents. Answering it from the whole register tells the user about
            # sixteen certificates when they asked about the five they watched land. Every
            # sub-question is pinned to the ingested ids unless the question widens the scope
            # itself ("all", "every", "the register", "portfolio"), which clears the pin.
            pinned_ids = self._ingestion_scope(session_id, user_message)
            if pinned_ids:
                for sq in subs:
                    q = dict(sq.get("query") or {})
                    q["filters"] = list(q.get("filters") or []) + [
                        {"field": "id", "op": "in", "value": pinned_ids}
                    ]
                    q["logic"] = "and"
                    sq["query"] = q
                await _step(
                    {
                        "stage": "scope",
                        "label": "Answering about the documents you just uploaded",
                        "detail": (
                            f"{len(pinned_ids)} certificate(s) from this session's ingestion. "
                            "Ask about \"all certificates\" or \"the register\" to widen it."
                        ),
                    }
                )

            seen_specs: dict[str, list[str]] = {}
            unique: list[tuple[str, dict[str, Any] | None]] = []
            for sq in subs:
                spec = sq.get("query") or None
                key = json.dumps(spec, sort_keys=True, default=str)
                if key in seen_specs:
                    seen_specs[key].append(sq["id"])
                    continue
                seen_specs[key] = [sq["id"]]
                unique.append((key, spec))
            results = await asyncio.gather(
                *(self._fetch_compliance_table_direct(spec=spec) for _, spec in unique),
                return_exceptions=True,
            )
            # An empty row set has two very different causes, and they need different
            # recoveries. Either the planner wrote a value the data does not contain, or the
            # conditions are all valid and simply never co-occur — "blocked vendors whose
            # certificate is still valid" is a real question whose real answer is none.
            # Widening straight to the whole register handles the first and is wasteful for
            # the second, which is the common one: it buried two relevant rows in sixteen.
            results = list(results)
            relaxed: dict[int, dict[str, Any]] = {}
            retries: list[int] = []
            for i, res in enumerate(results):
                if isinstance(res, Exception) or res or not unique[i][1]:
                    continue
                rows_r, note = await self._relax_empty_spec(unique[i][1])
                if rows_r:
                    results[i] = rows_r
                    relaxed[i] = note
                else:
                    retries.append(i)
            if relaxed:
                log.info(
                    "compliance.stage1.relaxed_spec",
                    session_id=session_id,
                    relaxations=[
                        {"parts": seen_specs[unique[i][0]], **note}
                        for i, note in relaxed.items()
                    ],
                )
            # A building or vendor the company has on record, with nothing matching, is an
            # answer - none on file - and not a filter to throw away (2 Nov 2026: such a
            # question read the company's whole register and was answered from other
            # buildings). Only a name that names nothing on record still widens.
            widen: list[int] = []
            for i in retries:
                if self._empty_is_the_answer(unique[i][1]):
                    results[i] = []
                    relaxed[i] = {
                        "none_for": ["failed checks"],
                        "dropped": "nothing",
                        "kept": [
                            f"{f.get('field')} {f.get('op')} {f.get('value')}"
                            for f in (unique[i][1].get("filters") or [])
                            if isinstance(f, dict)
                        ],
                        "reason": "worked out from every certificate on record: none matches",
                    }
                    continue
                known = await self._known_names(unique[i][1])
                if not known:
                    widen.append(i)
                    continue
                results[i] = []
                relaxed[i] = {
                    "none_for": known,
                    "dropped": "nothing",
                    "kept": [
                        f"{f.get('field')} {f.get('op')} {f.get('value')}"
                        for f in (unique[i][1].get("filters") or [])
                        if isinstance(f, dict)
                    ] or ["the question's filters"],
                    "reason": "on record, with nothing matching",
                }
            retries = widen
            if retries:
                # Nothing narrower survived, so the filter itself is suspect — read the whole
                # register for that part and let the analyst do the filtering, as before.
                log.info(
                    "compliance.stage1.empty_spec_fallback",
                    session_id=session_id,
                    sub_questions=[seen_specs[unique[i][0]] for i in retries],
                )
                refetched = await asyncio.gather(
                    *(self._fetch_compliance_table_direct(spec=None) for _ in retries),
                    return_exceptions=True,
                )
                for i, res in zip(retries, refetched):
                    results[i] = res
                    relaxed[i] = {
                        "dropped": "all filters",
                        "kept": [],
                        "reason": "no narrower filter matched anything",
                    }
            rows_by_id: dict[str, dict[str, Any]] = {}
            for (key, _spec), res in zip(unique, results):
                if isinstance(res, Exception):
                    raise res
                for r in res:
                    rid = str(r.get("id"))
                    if rid not in rows_by_id:
                        # Tag which sub-question(s) selected this row so the analyst can
                        # attribute it to the right section.
                        r = {**r, "matched_sub_questions": list(seen_specs[key])}
                        rows_by_id[rid] = r
                    else:
                        rows_by_id[rid]["matched_sub_questions"] = sorted(
                            set(rows_by_id[rid].get("matched_sub_questions", []))
                            | set(seen_specs[key])
                        )
            relaxed_notes = [n for n in relaxed.values() if n.get("kept")]
            rows = list(rows_by_id.values())
            fetched_rows = rows
            await _step(
                {
                    "stage": "data",
                    "label": "Read the certificate register",
                    "detail": (
                        f"{len(rows)} row{'' if len(rows) == 1 else 's'} from "
                        "plenum_cafm.compliance_certificates, joined with vendor, site, "
                        "asset, location and source document"
                    ),
                    "queries": [
                        {
                            "parts": seen_specs[key],
                            # Scope narrows the read as surely as a filter does, and it is
                            # where the planner puts "building" or "vendor". Reading only
                            # `filters` here labelled a scoped read "(whole register)" — so a
                            # query that returned 8 building rows was reported to the user as
                            # having read all 27. The trace has to describe the query that
                            # ran, not the half of it this list happened to look at.
                            "filters": (
                                (
                                    [f"cert_scope eq {(spec or {}).get('scope')}"]
                                    if str((spec or {}).get("scope") or "").lower()
                                    in {"building", "vendor"}
                                    else []
                                )
                                + [
                                    f"{f.get('field')} {f.get('op')} {f.get('value')}"
                                    for f in ((spec or {}).get("filters") or [])
                                    if isinstance(f, dict)
                                ]
                            )
                            or ["(whole register)"],
                            "matched_rows": (0 if isinstance(res, Exception) else len(res)),
                            **(
                                {
                                    "relaxed": (
                                        "no row satisfied every condition — dropped "
                                        f"{relaxed[i]['dropped']}, kept "
                                        f"{', '.join(relaxed[i]['kept']) or 'nothing'}"
                                    )
                                }
                                if i in relaxed
                                else {}
                            ),
                        }
                        for i, ((key, spec), res) in enumerate(zip(unique, results))
                    ],
                }
            )
            # Partition by scope purely so the existing frontend cards keep working; every row
            # lands in exactly one bucket, so the model still sees the complete table.
            building_rows = [
                r for r in rows if str(r.get("cert_scope") or "").lower() != "vendor"
            ]
            vendor_rows = [
                r for r in rows if str(r.get("cert_scope") or "").lower() == "vendor"
            ]
            tool_calls.append(
                {
                    "tool": "list_building_certificates",
                    "input": {"source": "db_direct"},
                    "output": {"certificates": building_rows},
                }
            )
            tool_calls.append(
                {
                    "tool": "list_vendor_accreditations",
                    "input": {"source": "db_direct"},
                    "output": {"certificates": vendor_rows},
                }
            )
            # KPI buckets for the dashboard card — an aggregate read, not a row filter.
            try:
                summary = await get_compliance_saved_space_summary.ainvoke({})
                tool_calls.append(
                    {
                        "tool": "get_compliance_saved_space_summary",
                        "input": {},
                        "output": summary,
                    }
                )
            except Exception as sexc:  # noqa: BLE001 — KPI card is optional
                log.warning(
                    "orchestrator.compliance.summary_failed", error=str(sexc)[:200]
                )
            # Whatever the plan asked for beyond the register, fetched concurrently.
            planned_extras = await self._fetch_planned_extras(plan.get("needs") or [])
            tool_calls.extend(planned_extras)
            for extra in planned_extras:
                extra_step = self._planned_extra_step(extra)
                if extra_step:
                    await _step(extra_step)
            log.info(
                "orchestrator.compliance.db_direct",
                session_id=session_id,
                rows=len(rows),
                building=len(building_rows),
                vendor=len(vendor_rows),
                planned_extras=plan.get("needs") or [],
            )
        except Exception as exc:  # noqa: BLE001 — fall back to the HTTP tools
            log.warning(
                "orchestrator.compliance.db_direct_failed",
                session_id=session_id,
                error=str(exc)[:300],
            )
            source = "engine_tools"
            fetched_rows = []
            tool_calls = []
            relaxed_notes = []
            try:
                tool_calls = await self._register_via_engine_tools(plan, relaxed_notes)
            except Exception as texc:  # noqa: BLE001
                log.warning(
                    "orchestrator.compliance.posture_shortcut_failed",
                    session_id=session_id,
                    error=str(texc),
                )
                return None

        # Reasoning pass first: the analyst returns a TYPED object (narrative + kpis + actions
        # + insights + certificates), which the frontend renders as components. The narrative
        # doubles as the plain-text answer so every existing consumer still works.
        # A relaxed filter has to be declared to the analyst, or it reads the widened rows as
        # satisfying the whole question and answers "here they are" where the honest answer is
        # "none — and here is why".
        query_notes = ""
        for n in relaxed_notes:
            if n.get("none_for"):
                query_notes += (
                    "NOTHING ON FILE: " + ", ".join(n["none_for"]) + " is on record for this "
                    "company, but no certificate matches this question for it ("
                    + ", ".join(n["kept"]) + "). The answer is that none is on file. Say so "
                    "plainly; do not answer from any other building's or vendor's certificates.\n"
                )
                continue
            query_notes += (
                "IMPORTANT — THE ROWS ARE WIDER THAN THE QUESTION: no row satisfied every "
                f"condition, so {n['dropped']} was dropped and only "
                f"{', '.join(n['kept'])} was applied. The answer to the question as asked is "
                "NONE. Say that plainly first, then use these rows as the evidence for why.\n"
            )
        if query_notes:
            query_notes += "\n"

        answer_source = "analyst"
        answer: str | None = None
        # Emitted before the call it describes, unlike every other step here, so a streaming
        # client sees "the analyst is working" for the ~30-60s this actually takes rather than
        # nothing at all. Its own time/cost/model are filled in below once the call returns —
        # the returned dict is the same one already in `pipeline`, so mutating it is enough.
        analyse_step = await _step(
            {
                "stage": "analyse",
                "label": "Compliance analyst reasoning",
                "detail": (
                    f"{len(fetched_rows)} row(s) handed to "
                    f"{(getattr(settings, 'compliance_summary_model', '') or DEFAULT_COMPLIANCE_SUMMARY_MODEL)}"
                    " to rank by operational urgency and write the answer"
                    if fetched_rows
                    else "Answering from the compliance engine tools"
                ),
            }
        )
        is_taxonomy = bool(plan.get("taxonomy"))
        # Counted here, once, and handed to the analyst as fact — and kept for the gate, which
        # needs the same numbers to check the answer against.
        pack_facts = self._pack_facts(tool_calls, fetched_rows)
        if pack_facts:
            tool_calls.append(
                {"tool": "pack_facts", "input": {}, "output": pack_facts}
            )
        # What the certificates reach - assets, their maintenance, their energy (see
        # _certificate_reach_call). Both answer paths add it: this one reads the register itself.
        reach_call = await self._certificate_reach_call(fetched_rows, session_id, _step)
        if reach_call:
            tool_calls.append(reach_call)
        analysis = await self._claude_analyse_compliance(
            user_message,
            self._compliance_data_json(tool_calls, taxonomy=is_taxonomy),
            facts=self._compliance_facts(fetched_rows),
            on_zone=on_zone,
            sub_questions=plan.get("sub_questions"),
            query_notes=query_notes,
            taxonomy=is_taxonomy,
        )
        analyse_step.update(_step_cost("analyst"))
        if analysis and (analysis.get("narrative") or "").strip():
            # EL gate — the orchestrator re-checks the sub-agent's answer against the rows it
            # was given before any of it reaches the user. Only meaningful on the direct-read
            # path: on the HTTP fallback we have no row set to check against, and validating
            # against an empty set would strip a perfectly good answer.
            if fetched_rows:
                analysis, issues = self._validate_compliance_response(
                    analysis, fetched_rows, plan.get("sub_questions"), taxonomy=is_taxonomy
                )
                log.info(
                    "compliance.stage4.validation",
                    session_id=session_id,
                    rows_fetched=len(fetched_rows),
                    certificates_kept=len(analysis.get("certificates") or []),
                    issues=issues[:8],
                    passed=not issues,
                )
                # What the PM can do about these rows, decided from row state after the gate
                # has settled which rows the answer legitimately names.
                analysis["offers"] = self._certificate_offers(
                    analysis, fetched_rows
                ) + self._missing_type_offers(
                    tool_calls, pack_facts, self._asked_scopes(plan)
                )
                await _step(
                    {
                        "stage": "validate",
                        "label": "Checked the answer against the rows",
                        "detail": (
                            f"{len({str(c.get('id')) for c in (analysis.get('certificates') or []) if isinstance(c, dict)})}"
                            f" of {len(fetched_rows)} row(s) cited; "
                            + (
                                "nothing ungrounded"
                                if not issues
                                else f"{len(issues)} correction(s) applied"
                            )
                            + (
                                f"; {len(analysis['offers'])} action(s) available"
                                if analysis.get("offers")
                                else ""
                            )
                        ),
                        "issues": issues[:8],
                    }
                )
            else:
                log.info(
                    "compliance.stage4.validation",
                    session_id=session_id,
                    skipped="no direct row set (HTTP fallback path)",
                )

            # Stage 5 — review. The EL gate proves each cited row exists; it cannot tell that
            # a required certificate type was never mentioned, or that a total was invented.
            # Those need a reader. One revision round only: a reviewer that can keep asking
            # becomes the author.
            # Scope discipline is not a taxonomy concern — every answer can carry
            # material nobody asked for, and the question that exposed this was not
            # classified as taxonomy at all.
            if pack_facts or is_taxonomy:
                code_findings = self._taxonomy_findings(analysis, pack_facts)
                reviewed = self._model_review_needed(code_findings, is_taxonomy)
                review = (await self._review_compliance_answer(
                    user_message, analysis, pack_facts, code_findings, fetched_rows
                )) if reviewed else None
                # The model decides; code looks the decision up. Matching on the words the
                # model happened to use would put the judgement back in Python — an id it
                # picked from a list we supplied is a lookup, and an id we do not recognise
                # is a routing miss to log, not a verdict to interpret.
                dropped_panels = {
                    str(x).strip() for x in ((review or {}).get("drop_panels") or []) if str(x).strip()
                }
                unknown = dropped_panels - self._PANEL_IDS
                if unknown:
                    log.warning(
                        "compliance.eval.unknown_panel_id",
                        session_id=session_id,
                        named=sorted(unknown),
                        known=sorted(self._PANEL_IDS),
                    )
                if self._PANEL_MISSING_DUTIES in dropped_panels:
                    kept = [
                        o
                        for o in (analysis.get("offers") or [])
                        if not (
                            isinstance(o, dict)
                            and o.get("kind") in {"attach_certificate", "log_outstanding"}
                        )
                    ]
                    log.info(
                        "compliance.eval.panel_dropped",
                        session_id=session_id,
                        panel="required_nothing_on_record",
                        removed=len(analysis.get("offers") or []) - len(kept),
                        reason=str((review or {}).get("reason") or "")[:160],
                    )
                    analysis["offers"] = kept
                verdict = str((review or {}).get("verdict") or "")
                needs_revision = bool(code_findings) or verdict == "revise"
                log.info(
                    "compliance.stage5.review",
                    session_id=session_id,
                    verdict=verdict or ("unavailable" if review is None else "?"),
                    code_findings=code_findings[:6],
                    review_findings=len((review or {}).get("findings") or []),
                    findings=[
                        str(f.get("detail"))[:220]
                        for f in ((review or {}).get("findings") or [])
                        if isinstance(f, dict)
                    ][:5],
                    missing_types=len((review or {}).get("missing_type_codes") or []),
                    revising=needs_revision,
                )
                await _step(
                    {
                        "stage": "review",
                        "label": "Reviewed the answer before showing it",
                        "detail": (
                            "Figures checked against the rows in code: nothing to correct. "
                            "The orchestrator writes and checks the wording."
                            if not reviewed
                            else "Review unavailable; answer shown as written"
                            if review is None and not code_findings
                            else (
                                "Nothing to correct"
                                if not needs_revision
                                else f"{len(code_findings) + len((review or {}).get('findings') or [])}"
                                " defect(s) found — sending back for one correction pass"
                            )
                        ),
                        "issues": (
                            code_findings
                            + [
                                str(f.get("detail"))[:200]
                                for f in ((review or {}).get("findings") or [])
                                if isinstance(f, dict)
                            ]
                        )[:8],
                        **_step_cost("reviewer"),
                    }
                )
                if needs_revision:
                    revised = await self._claude_analyse_compliance(
                        user_message,
                        self._compliance_data_json(tool_calls, taxonomy=True),
                        facts=self._compliance_facts(fetched_rows),
                        on_zone=on_zone,
                        sub_questions=plan.get("sub_questions"),
                        query_notes=self._revision_brief(code_findings, review, pack_facts)
                        + query_notes,
                        taxonomy=True,
                    )
                    revised = revised or self._facts_fallback(analysis, fetched_rows, review)
                    if revised and (revised.get("narrative") or "").strip():
                        if fetched_rows:
                            revised, _ = self._validate_compliance_response(
                                revised,
                                fetched_rows,
                                plan.get("sub_questions"),
                                taxonomy=True,
                            )
                            # Rebuilding offers here re-attached the panel the eval agent
                            # had just ordered dropped — the trace said "Applied the
                            # corrections" while the correction was silently undone. A
                            # decision the model made about THIS question holds across
                            # the rewrite of THIS answer.
                            revised["offers"] = self._certificate_offers(revised, fetched_rows)
                            if self._PANEL_MISSING_DUTIES not in dropped_panels:
                                revised["offers"] += self._missing_type_offers(
                                    tool_calls, pack_facts, self._asked_scopes(plan)
                                )
                        remaining = self._taxonomy_findings(revised, pack_facts)
                        log.info(
                            "compliance.stage5.revised",
                            session_id=session_id,
                            remaining=remaining[:6],
                            clean=not remaining,
                        )
                        analysis = revised
                        await _step(
                            {
                                "stage": "review",
                                "label": "Applied the corrections",
                                "detail": (
                                    "The corrected answer passes every numeric check"
                                    if not remaining
                                    else f"{len(remaining)} numeric issue(s) still "
                                    "disagree with the pack — shown below the answer"
                                ),
                                "issues": remaining[:8],
                                # The revision call just above is recorded under the same
                                # "analyst" role as the first pass; by this point in the
                                # function it is the newest entry under that name, so `last`
                                # names this call and not the original one.
                                **_step_cost("analyst"),
                            }
                        )
                        analysis.setdefault("validation", {})["review"] = {
                            "code_findings": code_findings,
                            "reviewer": (review or {}).get("reason"),
                            "remaining": remaining,
                        }

            answer = self._compliance_plain_text(analysis) or str(
                analysis["narrative"]
            ).strip()
            tool_calls.append(
                {
                    "tool": "compliance_response",
                    "input": {"question": user_message[:300]},
                    "output": analysis,
                }
            )
            # Back to the orchestrator: the analyst's text is the draft, the answer is written here.
            answer, _written = await self._answer_over_analyst(
                user_message, answer, tool_calls, facts=self._compliance_facts(fetched_rows),
                on_zone=on_zone, analyst="compliance", carries_previous=False)
            if _written:
                answer_source = _written
        if not answer:
            answer_source = "llm_summary"
            answer = await self._llm_summarize_compliance(user_message, tool_calls)
        if not answer:
            answer_source = "deterministic"
            answer = build_deterministic_compliance_answer(user_message, tool_calls)
        if not answer:
            return None

        if pipeline:
            tool_calls.append(
                {
                    "tool": "compliance_pipeline",
                    "input": {"question": user_message[:300]},
                    "output": {
                        "steps": pipeline,
                        # Every model call in this turn already went through the llm_cost
                        # ledger (routing, doc selection, any LLM the shortcut itself used);
                        # the UI's pipeline panel reads this the same way the full
                        # compose_structured_compliance path already does.
                        "cost": (
                            llm_cost.current().log_summary(user_message)
                            if llm_cost.current()
                            else None
                        ),
                    },
                }
            )
        log.info(
            "orchestrator.compliance.posture_shortcut",
            session_id=session_id,
            scope_vendor=wants_vendor,
            scope_building=wants_building,
            data_source=source,
            answer_source=answer_source,
            tools=[tc["tool"] for tc in tool_calls],
        )
        return {
            "session_id": session_id,
            "answer": answer,
            "tool_calls": tool_calls,
            "success": True,
            "error": None,
            "interrupted": False,
            "interrupt_payload": None,
            # Surfaced as the first streamed event so the user sees intent before data lands.
            "plan_reason": plan.get("reason"),
            # How the answer was produced, for the chat to show alongside it. The streaming
            # path has already sent these one at a time; this is what the REST path uses.
            "pipeline": pipeline,
            # Who wrote the answer the user reads: the orchestrator's final step ("synthesis") when
            # the analyst's text came back to it; otherwise the callers name it (analyst / template).
            **({"answer_source": "synthesis"} if answer_source == "synthesis" else {}),
        }

    async def _maybe_short_reply_wo_action(
        self,
        user_message: str,
        session_id: str,
    ) -> dict[str, Any] | None:
        """
        Fast-path short confirmations in same session without forcing LLM reasoning.

        - "yes"/"proceed" before WO exists -> confirm_intelligent_work_order_creation
        - "yes" after WO exists (or approval phrases) -> request_approval_chain
        """
        from .wo_engine_agent import (
            _PENDING_APPROVAL_CONFIRM as _GLOBAL_PENDING_APPROVAL,
            _SESSION_CREATE_ARGS_MAP,
            _SESSION_WORK_ORDER_MAP,
        )

        from .wo_engine_agent import extract_work_order_id_from_text

        msg = " ".join((user_message or "").strip().lower().split())
        approval_followup = self._is_approval_followup_message(msg)
        if not self._is_affirmative_message(msg) and not approval_followup:
            return None

        # The id the user typed, else this session's own work order - never the process-wide
        # last one, which may be another session's or company's (29 Oct 2026).
        wo_id = (
            extract_work_order_id_from_text(user_message)
            or _SESSION_WORK_ORDER_MAP.get(session_id)
        )
        has_draft = session_id in _SESSION_CREATE_ARGS_MAP
        awaiting_approval = _GLOBAL_PENDING_APPROVAL == session_id

        if has_draft:
            out = await confirm_intelligent_work_order_creation.ainvoke({"session_id": session_id})
            if isinstance(out, dict) and not out.get("error"):
                answer = out.get("reply") or out.get("message") or "Work order created successfully."
                return {
                    "session_id": session_id,
                    "answer": answer,
                    "tool_calls": [
                        {
                            "tool": "confirm_intelligent_work_order_creation",
                            "input": {"session_id": session_id},
                            "output": json.dumps(out, default=str),
                        }
                    ],
                    "success": True,
                    "error": None,
                    "interrupted": False,
                    "interrupt_payload": None,
                }
            return None

        if wo_id and (
            awaiting_approval
            or self._approval_intent(msg)
            or approval_followup
        ):
            return await self._approval_shortcut_response(session_id, wo_id, user_message)

        if wo_id and self._is_affirmative_message(msg):
            return await self._approval_shortcut_response(session_id, wo_id, user_message)

        return None

    @staticmethod
    def _fiix_credential_prompt_text(setup: dict) -> str:
        missing = setup.get("missing_fields") or []
        if missing:
            # Show ONLY what's still missing (already-provided fields are accepted),
            # so the user isn't asked again for keys they just entered.
            lines = "\n".join(f"  • {m}" for m in missing)
            plural = "s" if len(missing) != 1 else ""
            return (
                f"Fiix connection — still need the following field{plural} "
                f"(other credentials accepted):\n{lines}\n\n"
                "Paste as `Field: value` — e.g. `Subdomain: plenumtechnology`."
            )
        return setup.get("required_prompt") or (
            "Please provide your Fiix credentials (Subdomain, App Key, Access Key, Secret Key)."
        )

    async def _fiix_continue_after_credentials(
        self, session_id: str, *, action: str
    ) -> dict[str, Any]:
        """Run test → fetch → schema mapping or ingestion after credentials are stored."""
        tool_calls: list[dict[str, Any]] = []

        test_out = await test_fiix_connection.ainvoke({})
        tool_calls.append(
            {"tool": "test_fiix_connection", "input": {}, "output": json.dumps(test_out, default=str)}
        )
        if isinstance(test_out, dict) and test_out.get("error"):
            clear_pending_fiix_confirm(session_id)
            return {
                "session_id": session_id,
                "answer": f"Fiix connection test failed: {test_out.get('error')}",
                "tool_calls": tool_calls,
                "success": False,
                "error": str(test_out.get("error")),
                "interrupted": False,
                "interrupt_payload": None,
            }

        fetch_out = await fetch_fiix_schema.ainvoke({})
        tool_calls.append(
            {"tool": "fetch_fiix_schema", "input": {}, "output": json.dumps(fetch_out, default=str)}
        )
        if isinstance(fetch_out, dict) and fetch_out.get("error"):
            clear_pending_fiix_confirm(session_id)
            return {
                "session_id": session_id,
                "answer": f"Live Fiix schema fetch failed: {fetch_out.get('error')}",
                "tool_calls": tool_calls,
                "success": False,
                "error": str(fetch_out.get("error")),
                "interrupted": False,
                "interrupt_payload": None,
            }

        summary = (fetch_out or {}).get("summary") or {}
        comparison = (fetch_out or {}).get("schema_comparison") or {}
        display = (fetch_out or {}).get("display_summary") or comparison.get("markdown") or ""
        table_count = int(summary.get("table_count") or 0)
        sample = summary.get("sample_tables") or []
        lines: list[str] = []
        if display:
            lines.append(display.strip())
        else:
            lines.append("Fiix connection is working.")
            lines.append(f"Live schema: **{table_count}** Fiix object(s) detected.")
            if sample:
                lines.append("Sample objects: " + ", ".join(str(t) for t in sample[:10]))
        if table_count == 0:
            clear_pending_fiix_confirm(session_id)
            lines.append(
                "No tables were returned — check credentials and Fiix tenant permissions before mapping."
            )
            return attach_route_to_result(
                {
                    "session_id": session_id,
                    "answer": "\n".join(lines),
                    "tool_calls": tool_calls,
                    "success": True,
                    "error": None,
                    "interrupted": False,
                    "interrupt_payload": None,
                },
                session_id,
                intent=ROUTE_FIIX_SYNC,
                domain="fiix",
            )

        if action == "ingestion":
            map_out = await start_fiix_ingestion.ainvoke({})
            tool_calls.append(
                {
                    "tool": "start_fiix_ingestion",
                    "input": {},
                    "output": json.dumps(map_out, default=str),
                }
            )
            clear_pending_fiix_confirm(session_id)
            ing_id = (map_out or {}).get("ingestion_id") or ""
            if ing_id:
                record_fiix_ingestion_started(session_id, str(ing_id))
            lines.append(
                f"Started Fiix data sync (ingestion_id={ing_id}). "
                "Ask for status anytime to poll progress."
                if ing_id
                else f"Could not start ingestion: {(map_out or {}).get('error', map_out)}"
            )
        else:
            map_out = await start_fiix_schema_mapping.ainvoke({})
            tool_calls.append(
                {
                    "tool": "start_fiix_schema_mapping",
                    "input": {},
                    "output": json.dumps(map_out, default=str),
                }
            )
            schema_id = (map_out or {}).get("schema_mapping_id") or ""
            if schema_id:
                set_pending_schema_gate_confirm(session_id, schema_mapping_id=str(schema_id))
                clear_pending_fiix_confirm(session_id)
                intro = str(get_session_state(session_id).get("last_fiix_display_summary") or "").strip()
                lines = [intro] if intro else []
                lines.append(
                    f"Schema mapping started (`{schema_id}`).\n\n"
                    "Reply **yes** to load the current gate here in chat, "
                    "or open the **Schema Mapping** UI to review gates visually."
                )
            else:
                clear_pending_fiix_confirm(session_id)
                lines.append(f"Could not start schema mapping: {(map_out or {}).get('error', map_out)}")

        return attach_route_to_result(
            {
                "session_id": session_id,
                "answer": "\n".join(lines),
                "tool_calls": tool_calls,
                "success": True,
                "error": None,
                "interrupted": False,
                "interrupt_payload": None,
            },
            session_id,
            intent=ROUTE_FIIX_SYNC,
            domain="fiix",
        )

    @staticmethod
    def _format_schema_mapping_status_answer(status: dict[str, Any], schema_id: str) -> str:
        st = str(status.get("status") or "").lower()
        gate = str(status.get("pending_gate_type") or "").replace("_", " ")
        progress = status.get("progress_pct")
        comparison = status.get("schema_comparison") or {}
        display = status.get("display_summary") or (
            comparison.get("markdown") if isinstance(comparison, dict) else ""
        )
        lines: list[str] = []
        if display:
            lines.append(str(display).strip())
        lines.append(f"**Schema mapping** `{schema_id}` — status: **{st or 'unknown'}**")
        if progress is not None:
            lines.append(f"Progress: {progress}%")
        if st in ("complete", "failed", "error", "ddl_failed"):
            if st == "complete":
                lines.append("All gates are complete. You can start Fiix data ingestion when ready.")
            else:
                err = status.get("error_message") or status.get("ddl_error") or ""
                if err:
                    lines.append(f"Error: {err}")
            return "\n\n".join(lines)
        if st == "awaiting_review" and gate:
            lines.append(
                f"**Current gate:** {gate} — review mappings in the Schema Mapping UI "
                f"(session `{schema_id}`), or tell me what to approve and I will guide next steps."
            )
        elif st in ("running", "step_paused", "mapping"):
            lines.append(
                "The pipeline is still running. I can poll again in a moment, "
                "or you can watch progress in the Schema Mapping UI."
            )
        else:
            lines.append(
                "Say **status** anytime and I will poll again. "
                "Use the Schema Mapping UI for full gate forms."
            )
        return "\n\n".join(lines)

    def _schema_gate_followup(self, msg: str, session_state: dict[str, Any]) -> bool:
        if session_state.get("pending_schema_gate_confirm"):
            return True
        active = str(session_state.get("active_schema_mapping_id") or "").strip()
        ids = session_state.get("schema_mapping_ids") or []
        if not (active or ids):
            return False
        if self._is_affirmative_message(msg):
            return True
        return self._is_schema_gate_intent(msg)

    @staticmethod
    def _is_schema_gate_intent(msg: str) -> bool:
        return any(
            t in msg
            for t in (
                "gate",
                "schema mapping",
                "field mapping",
                "hierarchy",
                "pre-semantic",
                "pre semantic",
                "artifacts",
                "mapping status",
                "schema status",
            )
        )

    async def _maybe_schema_gate_short_reply(
        self,
        user_message: str,
        session_id: str,
        session_state: dict[str, Any],
    ) -> dict[str, Any] | None:
        """Handle yes / proceed after Fiix schema mapping gate offer."""
        msg = " ".join((user_message or "").strip().lower().split())
        state_with_sid = {**session_state, "session_id": session_id}
        if not self._schema_gate_followup(msg, state_with_sid):
            return None
        if not (self._is_affirmative_message(msg) or self._is_schema_gate_intent(msg)):
            return None

        schema_id = resolve_active_schema_mapping_id(session_id)
        if not schema_id:
            return None

        status_out = await get_schema_mapping_status.ainvoke(
            {"schema_mapping_id": schema_id}
        )
        tool_calls = [
            {
                "tool": "get_schema_mapping_status",
                "input": {"schema_mapping_id": schema_id},
                "output": json.dumps(status_out, default=str),
            }
        ]
        if isinstance(status_out, dict) and status_out.get("error"):
            return attach_route_to_result(
                {
                    "session_id": session_id,
                    "answer": f"Could not load schema mapping status: {status_out.get('error')}",
                    "tool_calls": tool_calls,
                    "success": False,
                    "error": str(status_out.get("error")),
                    "interrupted": False,
                    "interrupt_payload": None,
                },
                session_id,
                intent=ROUTE_FIIX_SYNC,
                domain="fiix",
            )

        st = str((status_out or {}).get("status") or "").lower()
        if self._is_affirmative_message(msg) and (
            st in ("awaiting_review", "step_paused")
            or session_state.get("pending_schema_gate_confirm")
        ):
            gate_out = await continue_schema_mapping_gate.ainvoke(
                {"schema_mapping_id": schema_id}
            )
            tool_calls.append(
                {
                    "tool": "continue_schema_mapping_gate",
                    "input": {"schema_mapping_id": schema_id},
                    "output": json.dumps(gate_out, default=str),
                }
            )
            if isinstance(gate_out, dict) and not gate_out.get("error"):
                answer = str(gate_out.get("message") or "")
                display = gate_out.get("display_summary") or ""
                if display and display not in answer:
                    answer = f"{display.strip()}\n\n{answer}".strip()
                answer += (
                    "\n\nUse the **Schema** tab in the right rail for the full gate UI "
                    "(same as standalone Schema Mapper)."
                )
                follow = gate_out.get("status")
                if isinstance(follow, dict) and str(follow.get("status") or "").lower() == "complete":
                    clear_pending_schema_gate_confirm(session_id)
                return attach_route_to_result(
                    {
                        "session_id": session_id,
                        "answer": answer,
                        "tool_calls": tool_calls,
                        "success": True,
                        "error": None,
                        "interrupted": False,
                        "interrupt_payload": None,
                    },
                    session_id,
                    intent=ROUTE_FIIX_SYNC,
                    domain="fiix",
                )

        if st == "complete":
            clear_pending_schema_gate_confirm(session_id)

        answer = self._format_schema_mapping_status_answer(
            status_out if isinstance(status_out, dict) else {},
            schema_id,
        )
        answer += (
            "\n\nOpen the **Schema** tab in the right rail to use the same gate forms as "
            "Schema Mapper, or reply **yes** to submit the current gate with approve-all defaults."
        )
        return attach_route_to_result(
            {
                "session_id": session_id,
                "answer": answer,
                "tool_calls": tool_calls,
                "success": True,
                "error": None,
                "interrupted": False,
                "interrupt_payload": None,
            },
            session_id,
            intent=ROUTE_FIIX_SYNC,
            domain="fiix",
            next_step_prompt="Reply yes to submit current gate, or use Schema rail panel.",
        )

    async def _maybe_fiix_short_reply(
        self,
        user_message: str,
        session_id: str,
        session_state: dict[str, Any],
    ) -> dict[str, Any] | None:
        """Handle 'yes' / proceed for Fiix schema sync without ambiguous LLM replies."""
        msg = " ".join((user_message or "").strip().lower().split())

        if resolve_active_schema_mapping_id(session_id) and self._is_affirmative_message(msg):
            return None

        fiix_context = (
            session_state.get("last_route_intent") == ROUTE_FIIX_SYNC
            or bool(session_state.get("pending_fiix_confirm"))
            or "fiix" in msg
        )
        if not fiix_context:
            return None
        if not self._is_affirmative_message(msg):
            return None

        set_pending_fiix_confirm(
            session_id,
            action=str(session_state.get("pending_fiix_action") or "schema_mapping"),
        )
        state = get_session_state(session_id)
        action = str(state.get("pending_fiix_action") or "schema_mapping")

        if not fiix_credentials_configured(session_id):
            setup = fiix_setup_status_snapshot(session_id)
            return attach_route_to_result(
                {
                    "session_id": session_id,
                    "answer": self._fiix_credential_prompt_text(setup),
                    "tool_calls": [
                        {
                            "tool": "get_fiix_setup_status",
                            "input": {},
                            "output": json.dumps(setup, default=str),
                        }
                    ],
                    "success": True,
                    "error": None,
                    "interrupted": False,
                    "interrupt_payload": None,
                },
                session_id,
                intent=ROUTE_FIIX_SYNC,
                domain="fiix",
                next_step_prompt="Provide all four Fiix credential fields, then I will test and fetch live schema.",
            )

        return await self._fiix_continue_after_credentials(session_id, action=action)

    async def _maybe_fiix_proactive_setup(
        self,
        session_id: str,
        session_state: dict[str, Any],
        route_intent: str,
    ) -> dict[str, Any] | None:
        """On Fiix intent, ask for credentials first (Schema Mapper UI parity)."""
        if route_intent != ROUTE_FIIX_SYNC:
            return None
        if fiix_credentials_configured(session_id):
            return None
        setup = fiix_setup_status_snapshot(session_id)
        if setup.get("configured"):
            return None
        return attach_route_to_result(
            {
                "session_id": session_id,
                "answer": self._fiix_credential_prompt_text(setup),
                "tool_calls": [
                    {
                        "tool": "get_fiix_setup_status",
                        "input": {},
                        "output": json.dumps(setup, default=str),
                    }
                ],
                "success": True,
                "error": None,
                "interrupted": False,
                "interrupt_payload": None,
            },
            session_id,
            intent=ROUTE_FIIX_SYNC,
            domain="fiix",
            next_step_prompt="Reply with subdomain, App Key, Access Key, and Secret Key.",
        )

    @staticmethod
    def _extract_priority_from_text(msg_l: str) -> str:
        if any(k in msg_l for k in ("critical", "asap", "immediately", "emergency")):
            return "critical"
        if any(k in msg_l for k in ("urgent", "priority high", "high priority")):
            return "urgent"
        if "low priority" in msg_l or "minor" in msg_l:
            return "low"
        if "medium" in msg_l:
            return "medium"
        return "high" if "not working" in msg_l or "broken" in msg_l else "medium"

    @staticmethod
    def _extract_location_from_text(raw: str) -> str:
        text = raw.strip()
        patterns = [
            r"\b(?:in|at)\s+([A-Za-z0-9\-\s]+?)(?:,|\.|;| and | with | is | not | please | urgent |$)",
            r"\b(?:tower|building|block|floor|room|zone)\s+([A-Za-z0-9\-\s]+?)(?:,|\.|;| and | with | is | not | please | urgent |$)",
        ]
        for p in patterns:
            m = re.search(p, text, flags=re.IGNORECASE)
            if m:
                loc = m.group(1).strip(" -")
                if loc:
                    return loc
        return "Unknown"

    @staticmethod
    def _extract_requester_from_text(raw: str) -> tuple[str, str]:
        text = raw.strip()
        m = re.search(r"\b(?:i am|this is|my name is)\s+([A-Za-z][A-Za-z\s]{1,40})", text, flags=re.IGNORECASE)
        if m:
            name = " ".join(m.group(1).split())[:50]
            local = re.sub(r"[^a-z0-9]+", ".", name.lower()).strip(".")
            if local:
                return name, f"{local}@plenum-tech.com"
        return "System", "system@plenum-tech.com"

    @staticmethod
    def _extract_asset_from_text(raw: str) -> str:
        text = raw.strip()
        # Prefer explicit equipment-style codes first (AHU-12, PUMP-7, CHLR-01)
        m = re.search(r"\b([A-Z]{2,6}-\d{1,6})\b", text)
        if m:
            return m.group(1)
        # Next, look for known equipment nouns.
        nouns = ("ahu", "hvac", "chiller", "pump", "generator", "elevator", "boiler", "motor", "fan", "valve")
        low = text.lower()
        for n in nouns:
            if n in low:
                return n.upper()
        return "Unknown Asset"

    async def _prepare_from_implicit_work_request(
        self,
        *,
        session_id: str,
        original_request: str,
    ) -> dict[str, Any]:
        msg_l = " ".join((original_request or "").strip().lower().split())
        asset = self._extract_asset_from_text(original_request)
        location = self._extract_location_from_text(original_request)
        priority = self._extract_priority_from_text(msg_l)
        requester_name, requester_email = self._extract_requester_from_text(original_request)
        out = await prepare_intelligent_work_order.ainvoke(
            {
                "source": "chat",
                "asset": asset,
                "location": location,
                "issue_description": original_request,
                "priority": priority,
                "request_type": "repair",
                "requester_name": requester_name,
                "requester_email": requester_email,
                "session_id": session_id,
            }
        )
        answer = out.get("reply") if isinstance(out, dict) else None
        if not isinstance(answer, str) or not answer.strip():
            answer = "I prepared the work-order assessment. Please review and confirm to continue."
        return {
            "session_id": session_id,
            "answer": answer,
            "tool_calls": [
                {
                    "tool": "prepare_intelligent_work_order",
                    "input": {
                        "source": "chat",
                        "asset": asset,
                        "location": location,
                        "issue_description": original_request,
                        "priority": priority,
                        "request_type": "repair",
                        "requester_name": requester_name,
                        "requester_email": requester_email,
                        "session_id": session_id,
                    },
                    "output": json.dumps(out, default=str),
                }
            ],
            "success": True,
            "error": None,
            "interrupted": False,
            "interrupt_payload": None,
        }

    @classmethod
    def _compliance_zone_event(cls, key: str, value: Any) -> dict[str, Any]:
        """One streamed zone as a WebSocket event. The plan sentence rides the same channel
        so it reaches the activity log before the data it explains."""
        if key == cls._PLAN_ZONE:
            return {
                "type": "reasoning",
                "label": "Plan",
                "text": str(value),
                "domain": "compliance",
            }
        if key == cls._STEP_ZONE:
            return {"type": "compliance_step", "domain": "compliance", "step": value}
        if key == cls._EVENT_ZONE:
            return dict(value)  # already an event (tool_started / tool_completed / reasoning)
        return {
            "type": "compliance_zone",
            "zone": key,
            "domain": "compliance",
            "data": value,
        }

    async def _stream_compliance_progressive(
        self,
        shortcut: dict[str, Any],
        session_id: str,
        already_streamed: set[str] | None = None,
    ) -> AsyncGenerator[dict[str, Any], None]:
        """Replay a completed compliance turn as progressive zone events.

        The zones were produced in order while the model streamed (narrative first, then the
        KPI strip, then the action cards), so emitting them separately lets the UI paint the
        summary immediately and fill in the detail as it arrives — never a spinner for the
        whole response.
        """
        for tc in shortcut.get("tool_calls") or []:
            tool_name = tc.get("tool", "")
            if tool_name in ("compliance_response", "compliance_pipeline"):
                continue  # carried as zones / step events, not as raw tool payloads
            domain = _TOOL_DOMAIN.get(tool_name, "compliance")
            yield {
                "type": "tool_started",
                "tool": tool_name,
                "domain": domain,
                "input": tc.get("input") or {},
            }
            yield {
                "type": "tool_completed",
                "tool": tool_name,
                "domain": domain,
                "output": tc.get("output"),
            }

        # The pipeline's steps, which the live path emits as the composer produces them. They
        # are already sitting in the finished turn's compliance_pipeline call, so a replayed
        # turn can show the same route instead of a trace with the pipeline missing from it —
        # the reader could otherwise not tell why one answer records its steps and another,
        # to the same question, does not.
        pipeline = next(
            (
                tc.get("output")
                for tc in (shortcut.get("tool_calls") or [])
                if tc.get("tool") == "compliance_pipeline"
            ),
            None,
        )
        for step in (pipeline.get("steps") or []) if isinstance(pipeline, dict) else ():
            yield self._compliance_zone_event(self._STEP_ZONE, step)

        analysis = next(
            (
                tc.get("output")
                for tc in (shortcut.get("tool_calls") or [])
                if tc.get("tool") == "compliance_response"
            ),
            None,
        )
        if isinstance(analysis, dict):
            for key in (
                "narrative",
                "sections",
                "groups",
                "kpis",
                "actions",
                "insights",
                "certificates",
                "expiry_events",
                "pending",
            ):
                if key in (already_streamed or set()):
                    continue  # already painted live while the model was writing
                if key in analysis:
                    yield {
                        "type": "compliance_zone",
                        "zone": key,
                        "domain": "compliance",
                        "data": analysis[key],
                    }
        log.info("orchestrator.stream.compliance_progressive", session_id=session_id)
        yield workflow_stream_completion_payload(
            session_id,
            answer=str(shortcut.get("answer") or ""),
            tool_calls=list(shortcut.get("tool_calls") or []),
        )

    async def _planner_llm(self, system: str, user: str, role: str, on_delta: Any = None) -> str:
        """One model call for the planner or the synthesis: recorded as an activity exchange and
        on the cost ledger, so it is a span with prompt, output, tokens and dollars.

        on_delta(text), when given, receives the answer as the model writes it (the final answer
        step streams this way, so the chat paints the checked answer, not a sub-agent's draft)."""
        from langchain_core.messages import HumanMessage as _H, SystemMessage as _S

        t0 = time.perf_counter()
        try:
            if on_delta is None:
                msg = await self._llm.ainvoke([_S(content=system), _H(content=user)])
            else:
                msg = None
                async for chunk in self._llm.astream([_S(content=system), _H(content=user)]):
                    msg = chunk if msg is None else msg + chunk
                    ev = answer_delta_event((chunk, {}), "orchestrator")
                    if ev is not None:
                        await on_delta(ev["text"])
                if msg is None:
                    raise ValueError("the model returned nothing")
        except asyncio.CancelledError:
            # Abandoned by a timeout (the layout's): the call still ran and was billed, and what
            # it cost is unknown, so the turn's cost says it is incomplete rather than leaving it out.
            ms = (time.perf_counter() - t0) * 1000
            activity_log.fire_exchange(agent="orchestrator", stage=role, system=system, user=user,
                                       error="cancelled (timed out)", latency_ms=ms)
            entry = llm_cost.record(role, settings.openai_model, {}, ms, cancelled=True)
            if entry is not None:
                entry["usd"] = None
            raise
        except Exception as exc:
            activity_log.fire_exchange(agent="orchestrator", stage=role, system=system, user=user, error=str(exc)[:300],
                                       latency_ms=(time.perf_counter() - t0) * 1000)
            raise
        ms = (time.perf_counter() - t0) * 1000
        text_out = msg.content if isinstance(msg.content, str) else " ".join(
            str(x.get("text", x)) if isinstance(x, dict) else str(x) for x in (msg.content or []))
        usage, _steps = llm_cost.usage_from_langchain_messages([msg])
        model = (getattr(msg, "response_metadata", None) or {}).get("model_name") or settings.openai_model
        activity_log.fire_exchange(agent="orchestrator", stage=role, system=system, user=user, output=text_out, model=model,
                                   latency_ms=ms, usage={"input_tokens": usage.get("input_tokens"), "output_tokens": usage.get("output_tokens")})
        llm_cost.record(role, model, usage, ms)
        return text_out

    @staticmethod
    def _plan_context(step: dict[str, Any], extra_context: str | None) -> str:
        """What the planner is told about the turn besides the question.

        The working set is a hard filter, so it leads. A follow-up carries far more of the
        previous exchange than a fresh question does, which is what lets "these assets" plan
        against the assets just listed (7 Oct 2026). Shared, so the two entry points plan from
        the same context rather than from two copies of it that drift apart.
        """
        ws_now = thread_scope.active_scope.get()
        out = ("WORKING SET (hard filter): " + thread_scope.describe(ws_now) + "\n") if ws_now else ""
        if extra_context:
            out += "CONTEXT: " + str(extra_context)[:(4600 if step["kind"] == "followup" else 600)] + "\n"
        return out

    def _build_agent(self, tools: list) -> Any:
        """The general loop's agent over these tools. Everything but the tool list is the same
        for every caller."""
        return create_react_agent(
            model=self._llm,
            tools=tools,
            checkpointer=self._checkpointer,
            # A turn stopped mid-tool must not leave its thread unable to answer again
            # (agents/tool_call_repair.py, 29 Oct 2026).
            pre_model_hook=with_stopped_calls_answered(make_context_hook(
                agent="orchestrator", trim_max_tokens=settings.orchestrator_history_max_tokens)),
        )

    def _agent_for_caller(self) -> Any:
        """The loop's agent for whoever is asking (agents/page_access.py).

        A caller with every page gets the agent built at start, as always. A caller held to
        some pages gets one built with only the tools those pages own — the model is never
        handed a tool it may not use — kept per set of pages, so it is built once. They share
        the checkpointer, so a conversation's state is the same whichever agent runs a turn.
        """
        key = page_access.pages_key(page_access.current())
        if key is None:
            return self._agent
        agent = self._page_agents.get(key)
        if agent is None:
            agent = self._build_agent(page_access.filter_tools([*ALL_TOOLS, compact_context]))
            self._page_agents[key] = agent
        return agent

    @staticmethod
    def _space_engine_tools() -> list[tuple[str, list]]:
        """The engines' tool lists this space may use (agents/spaces.py). A tool two engines share
        stays while either engine is in the space (3 Nov 2026: the planner offered compliance's
        certificate tools in the Assets Operating System).

        An engine's list also holds a few tools of another page - the energy list carries the
        asset-condition tools - so a caller held to some pages gets each list less those
        (agents/page_access.py). A caller with every page gets the lists themselves."""
        here = spaces.current()
        return [(engine, page_access.filter_tools(tools))
                for engine, tools in PHASE2_ENGINE_TOOLS.items() if spaces.allows(here, engine)]

    def _planner_schemas(self) -> dict[str, dict[str, Any]]:
        """Each plannable tool's argument schema, so a plan's arguments are checked when it is made
        (agents/planner.py validate; Workstream A2)."""
        out: dict[str, dict[str, Any]] = {}
        for _engine, tools in self._space_engine_tools():
            for t in tools:
                if t.name not in out:
                    out[t.name] = dict(getattr(t, "args", None) or {})
        return out

    def _planner_tools(self) -> dict[str, str]:
        """The tools a plan step may name: every engine's read tools in this space, one line each."""
        out: dict[str, str] = {}
        for _engine, tools in self._space_engine_tools():
            for t in tools:
                if t.name not in out:
                    line = planner.catalogue_line(t.name, t.description, getattr(t, "args", None))
                    if line:
                        out[t.name] = line
        return out

    async def _check_step(self, step: dict[str, Any], result: dict[str, Any]) -> tuple[bool, str]:
        """Does this step's result answer its ask? One short model call, between a step and the
        steps that build on it (agents/planner.py CHECK_PROMPT)."""
        raw = await self._planner_llm("You check one step of a plan for the Plenum CAFM orchestrator.",
                                      planner.check_prompt(step, result.get("output")), "check")
        return planner.parse_check(raw)

    async def _replan_after_gates(self, question: str, plan: dict[str, Any], findings: dict[str, list[dict[str, str]]],
                                  results: dict[str, dict[str, Any]]) -> dict[str, Any] | None:
        """One more planning call, with the gate findings as hard constraints (agents/planner.py)."""
        ws = thread_scope.active_scope.get()
        ctx = planner.replan_context(question, plan, findings, results)
        if ws:
            ctx += "WORKING SET (hard filter): " + thread_scope.describe(ws) + "\n"
        new_plan, why = await planner.make_plan(question, context=ctx, tools=self._planner_tools(), llm=self._planner_llm, schemas=self._planner_schemas())
        if new_plan is None:
            log.warning("planner.replan_rejected", reason=why)
        return new_plan

    def _planned_cards(self, question: str, plan: dict[str, Any], results: dict[str, dict[str, Any]], answer: str) -> list[dict[str, Any]]:
        """The planned answer as the chat's dashboard: the two tool outputs it renders as cards
        (agents/planner.cards_from_results) plus a `planner` marker the badge reads."""
        ledger = llm_cost.current()
        try:
            response, pipeline = planner.cards_from_results(question, plan, results, answer,
                                                            cost=ledger.log_summary(question) if ledger else None)
        except Exception as exc:  # noqa: BLE001 - cards are a presentation, never the answer
            log.warning("planner.cards_failed", error=str(exc)[:200])
            return []
        out = [{"tool": "planner", "input": {"question": question[:300]}, "output": {"steps": [s["target"] for s in plan.get("steps") or []]}},
               {"tool": self.PIPELINE_PANEL_TOOL, "input": {"question": question[:300]}, "output": pipeline}]
        if response.get("kpis") or response.get("groups") or response.get("actions"):
            out.append({"tool": "compliance_response", "input": {}, "output": response})
        return out

    async def _final_answer(self, question: str, draft: str, *sources: list[dict[str, Any]] | None,
                            on_delta: Any = None, shown: str = "") -> tuple[str, dict[str, Any]]:
        """The answer the user reads, written from what the tools returned with the sub-agent's text
        as a draft beside it (agents/final_answer.py, Workstream A1). `sources` are the turn's tool
        calls as each path has them; on_delta(text) streams the first writing to the chat."""
        results, drafts = final_step.gather(*sources, question=question)

        async def first(system: str, user: str, role: str) -> str:
            return await self._planner_llm(system, user, role, on_delta=on_delta)

        ws = thread_scope.active_scope.get()
        return await final_step.write(question, str(draft or ""), results=results, drafts=drafts,
                                        llm=self._planner_llm, first=first if on_delta is not None else None,
                                        previous=_turn_previous.get(), scope=thread_scope.describe(ws) if ws else "",
                                        shown=shown, bar=_turn_bar_scope.get(),
                                        lead=final_step.RECORDS_ALONGSIDE_LEAD if _turn_records_alongside.get() else "")

    #: The prose zones of an analyst's card. Once the orchestrator has written the answer they are
    #: its draft, not what the user reads; the data zones (KPIs, certificates, actions) stay.
    _ANALYST_PROSE_ZONES = ("groups", "sections")
    #: What each data zone of the card puts on the screen, as the final writer is told it.
    _CARD_SHOWS = (
        ("kpis", "the headline counts as tiles"),
        ("overdue", "a bar chart of the days each item is overdue"),
        ("certificates", "a table of every certificate in scope: its name and reference, who holds it, its scope, "
                         "its status, and a note with its expiry date and days overdue"),
        ("expiry_events", "the upcoming expiry dates"),
        ("pending", "the items waiting on a decision"),
        ("actions", "the recommended actions as cards"),
        ("insights", "the wider observations as cards"),
    )

    @classmethod
    def _card_shows(cls, card: dict[str, Any] | None) -> str:
        """What the chat draws under the answer from this card, one line per zone that has something."""
        return "\n".join("- " + said for zone, said in cls._CARD_SHOWS if (card or {}).get(zone))

    async def _answer_over_analyst(self, question: str, draft: str, tool_calls: list[dict[str, Any]] | None, *,
                                   facts: str = "", on_zone: Any = None, analyst: str = "",
                                   carries_previous: bool = True) -> tuple[str, str | None]:
        """A compliance or contract analyst's answer comes back to the orchestrator (12 Nov 2026).

        The rule is one flow for every question: the orchestrator plans, the sub-agent reads and
        drafts, and the orchestrator writes the short answer the question asked for. The two
        analysts were exempt from the final step (they write from the rows and are checked against
        them in code), so their text went to the user as it stood: 26 of the 54 turns asked since
        Workstream A went live, all compliance, longer and in another voice than every other answer.

        Their text is now the draft. The final step (agents/final_answer.py) writes the answer from
        what the tools returned, with the figures counted in code (`facts`) and the rows the analyst
        cited - both already checked against the register - at the head of the evidence. The
        analyst's card keeps its data zones; its narrative becomes the answer's lead and its prose
        zones are emptied, so the chat shows one text, the orchestrator's.

        Where the chat draws the card (a streaming turn: `on_zone` is given) the writer is told
        what the card shows, so the text is the answer and what the cards do not say - not the same
        rows a third time. A caller with no cards (REST: a scheduled question, an emailed answer)
        gets the whole answer in the text.

        Returns (answer, "synthesis"), or (draft, None) when the final step did not write: the
        analyst's own grounded answer then stands, which is what the user got before.

        `carries_previous=False` for the path that answers before the turn is routed: the previous
        answer has not been set for this turn there, and one left over from an earlier turn of the
        same connection must not be read as a fact of this one."""
        draft = str(draft or "").strip()
        if not draft:
            return draft, None
        card = next((tc.get("output") for tc in reversed(tool_calls or []) if isinstance(tc, dict)
                     and tc.get("tool") == "compliance_response" and isinstance(tc.get("output"), dict)), None)
        head: list[dict[str, Any]] = []
        if facts:
            head.append({"tool": "counted_facts", "input": {}, "output": facts})
        cited = [c for c in ((card or {}).get("certificates") or []) if isinstance(c, dict)][:80]
        if cited:
            head.append({"tool": "certificates_cited", "input": {}, "output": {"certificates": cited}})
        _prev = None if carries_previous else _turn_previous.set(None)
        try:
            answer, report = await self._final_answer(
                question, draft, head, list(tool_calls or []),
                shown=self._card_shows(card) if on_zone is not None else "")
        except Exception as exc:  # noqa: BLE001 - the analyst's answer stands
            log.warning("orchestrator.analyst.final_step_failed", analyst=analyst, error=str(exc)[:200])
            return draft, None
        finally:
            if _prev is not None:
                _turn_previous.reset(_prev)
        if report.get("source") != "synthesis" or not str(answer or "").strip():
            log.warning("orchestrator.analyst.kept", analyst=analyst, source=report.get("source"))
            return draft, None
        if card is not None:
            card["narrative"] = planner._lead(answer)
            for z in self._ANALYST_PROSE_ZONES:
                if card.get(z):
                    card[z] = []
            if on_zone is not None:
                for z in ("narrative", *self._ANALYST_PROSE_ZONES):
                    if z in card:
                        await on_zone(z, card[z])
        log.info("orchestrator.analyst.answer_written", analyst=analyst, draft_chars=len(draft),
                 answer_chars=len(answer), rewrites=report.get("rewrites"))
        return answer, "synthesis"

    @staticmethod
    def _planned_claims(answer: str, question: str, results: dict[str, dict[str, Any]],
                        plan: dict[str, Any] | None = None) -> list[str]:
        """What a planned answer gets wrong against its step results: the planner's own checks, plus
        (Workstream A3) a failed lookup worded as "none found", a refusal not said as one, technical
        error text, and a conflict between steps given one-sided, and (A4) the form the lookups call
        for and every step's part of the question answered or named as not answered."""
        from . import answer_spec, evidence

        steps = {k: v for k, v in results.items() if k not in ("__plan__", "previous_answer")}
        return [*planner.verify_claims(answer, question, results), *evidence.state_mismatches(answer, steps),
                *evidence.conflict_mismatches(answer, evidence.conflicts(steps)),
                *answer_spec.checks(answer, answer_spec.form_for(steps),
                                    answer_spec.parts_of(question.split("\n\n")[0], plan))]

    async def _write_planned_answer(self, question: str, plan: dict[str, Any], results: dict[str, dict[str, Any]]) -> tuple[str, dict[str, Any]]:
        """Synthesise, check the claims against the results (one rewrite when they contradict), then
        check the figures. Returns (answer, figure check)."""
        plan = (results.get("__plan__") or {}).get("output") or plan
        try:
            answer = await planner.synthesise(question, plan, results, self._planner_llm)
        except Exception as exc:  # noqa: BLE001
            # Was "I could not write the answer from the step results: " + the exception's text,
            # in front of the person (Workstream A3, 11 Nov 2026). The cause goes to the log.
            log.warning("planner.synthesis_failed", error=str(exc)[:300])
            return final_step.UNWRITTEN, {"ok": True, "unmatched": [], "figures_checked": 0}
        claims = self._planned_claims(answer, question, results, plan)
        rid = trace.on_step_open("verify", "verify claims", {"claims_checked": True})
        trace.on_step_close(rid, {"contradictions": claims}, ok=not claims, error="; ".join(claims)[:300] if claims else None)
        if claims:
            try:
                answer = await planner.synthesise(question + planner.REWRITE_NOTE + "\n".join("- " + c for c in claims), plan, results, self._planner_llm)
            except Exception as exc:  # noqa: BLE001
                log.warning("planner.rewrite_failed", error=str(exc)[:200])
        check = planner.verify(answer, results)
        if not check["ok"]:
            # One rewrite told which figures did not trace (3 Nov 2026). Until then the check was
            # appended to the answer as "_Check before quoting: 3951.2, 4317.6, 282.4 could not be
            # traced to the step results." - our check, in our words, in front of the person.
            # The rewrite carries the claim corrections too, and is kept only when it brings back no
            # contradiction the first draft did not have (pre-push review, 3 Nov 2026).
            try:
                ask = question + planner.UNTRACED_NOTE + ", ".join(check["unmatched"][:8])
                if claims:
                    ask += planner.REWRITE_NOTE + "\n".join("- " + c for c in claims)
                second = await planner.synthesise(ask, plan, results, self._planner_llm)
                second_check = planner.verify(second, results)
                worse = len(self._planned_claims(second, question, results, plan)) > len(self._planned_claims(answer, question, results, plan))
                if not worse and len(second_check["unmatched"]) <= len(check["unmatched"]):
                    answer, check = second, second_check
            except Exception as exc:  # noqa: BLE001 - the first draft stands
                log.warning("planner.figure_rewrite_failed", error=str(exc)[:200])
        rid = trace.on_step_open("verify", "verify figures", {"figures_checked": check["figures_checked"]})
        trace.on_step_close(rid, check, ok=check["ok"], error=None if check["ok"] else "figures not traceable: " + ", ".join(check["unmatched"][:8]))
        if not check["ok"]:
            # Kept for the trace and the log, never written into the answer.
            log.warning("planner.figures_not_traced", unmatched=check["unmatched"][:8])
        return answer, check

    @staticmethod
    def _planned_args(tool: Any, args: dict[str, Any]) -> dict[str, Any]:
        """A plan step's arguments as the tool takes them (3 Nov 2026). The planner writes `args`
        freehand: `work_orders: "WO-1"` for a list, or an argument the tool does not have. The
        tool's schema refused the wrong type before its body ran - an exception with no log - and
        the step came back "failed". An argument the tool does not take is dropped, a single value
        for a list becomes a one-item list."""
        schema = getattr(tool, "args", None) or {}
        if not schema:
            return dict(args or {})

        def is_array(spec: Any) -> bool:
            if not isinstance(spec, dict):
                return False
            if spec.get("type") == "array":
                return True
            return any(is_array(s) for s in (spec.get("anyOf") or []))

        out: dict[str, Any] = {}
        for k, v in (args or {}).items():
            if k not in schema:
                continue
            if isinstance(v, (str, int, float)) and not isinstance(v, bool) and is_array(schema[k]):
                v = [v]
            out[k] = v
        return out

    async def _run_planned_tool(self, name: str, args: dict[str, Any]) -> Any:
        from pydantic import ValidationError

        for _engine, tools in self._space_engine_tools():
            for t in tools:
                if t.name == name:
                    clean = self._planned_args(t, args)
                    try:
                        return await t.ainvoke(clean)
                    except ValidationError as exc:
                        # Until 11 Nov 2026 the call was made again with the bad arguments dropped - a
                        # retry with changed parameters, which reads something other than what was
                        # asked. Arguments are now checked when the plan is made (planner.validate);
                        # one that still fails here fails the step, and the answer says so (A2).
                        bad = sorted({str(e.get("loc", [""])[0]) for e in exc.errors()})
                        log.warning("planner.tool_args_refused", tool=name, arguments=bad)
                        raise
        raise ValueError(f"unknown tool {name} (or not part of this space)")

    async def _run_planned_turn(self, sid: str, user_message: str, plan: dict[str, Any], *,
                                previous: str | None = None, on_event: Any = None) -> dict[str, Any]:
        """plan -> act -> verify, and the turn's result. Every stage is a span (agents/planner.py).

        This is the whole planned turn, and it answers to both entry points: the streamer below
        wraps it for the websocket, and the batch path calls it directly. on_event is where the
        streamer collects what to paint; a batch run passes nothing and the same work happens
        silently. Closing the turn is the CALLER's, because the two close differently -- a
        streamed turn writes its own closing row, a REST turn is closed by run_stateful.
        """
        async def emit(ev: dict[str, Any]) -> None:
            if on_event is not None:
                await on_event(ev)

        await emit({"type": "reasoning", "label": "Plan", "text": planner.describe(plan),
                    "domain": "orchestrator"})

        async def run_engine(engine: str, ask: str, on_ev: Any) -> tuple[str, list]:
            return await run_phase2_engine_verbose(engine, ask, on_event=on_ev)

        ws = thread_scope.active_scope.get()
        results = await planner.execute(
            plan, run_engine=run_engine, run_tool=self._run_planned_tool,
            scope_hint=thread_scope.describe(ws) if ws else "", given=(previous or "")[-3500:], on_event=emit,
            question=user_message, replan=self._replan_after_gates, check=self._check_step, scope=plan_scope.build())
        plan = (results.get("__plan__") or {}).get("output") or plan
        tool_calls = [tc for k, r in results.items() if k != "__plan__" for tc in (r.get("tool_calls") or [])]
        if previous:
            # The writer sees the answer this turn follows as a result of its own, so "these
            # assets" are the assets just listed and their figures trace (7 Oct 2026).
            results = {"previous_answer": {"output": previous, "tool_calls": [], "ok": True, "error": None}, **results}
        answer, check = await self._write_planned_answer(user_message, plan, results)
        tool_calls = tool_calls + self._planned_cards(user_message, plan, results, answer)
        # success / partial / failure, recorded with the turn (Workstream A3, 11 Nov 2026). A turn whose
        # every step failed is still an answer - it says what failed and what to do - so REST callers
        # get it as one, not a 500 with a generic message; `outcome` is how they tell.
        outcome = answer_evidence.outcome({k: v for k, v in results.items() if k not in ("__plan__", "previous_answer")})
        result = {"session_id": sid, "answer": answer, "tool_calls": tool_calls, "success": True, "error": None,
                  "interrupted": False, "outcome": outcome,
                  "answer_source": "planner",
                  "route_metadata": {"intent": "planned", "domain": "orchestrator", "steps": [s["target"] for s in plan["steps"]]}}
        attach_route_to_result(result, sid, intent="planned", domain="orchestrator")
        return result

    async def _stream_planned_turn(self, sid: str, user_message: str, plan: dict[str, Any], t0: float,
                                   previous: str | None = None):
        """_run_planned_turn, painted as it happens: the plan first, then each step's tool events
        as they are made, then the answer."""
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue()

        async def on_event(ev: dict[str, Any]) -> None:
            await queue.put(ev)

        exec_task = asyncio.create_task(self._run_planned_turn(
            sid, user_message, plan, previous=previous, on_event=on_event))
        pending_get = asyncio.create_task(queue.get())
        try:
            while not exec_task.done():
                done, _ = await asyncio.wait({exec_task, pending_get}, return_when=asyncio.FIRST_COMPLETED)
                if pending_get in done:
                    yield pending_get.result()
                    pending_get = asyncio.create_task(queue.get())
            while not queue.empty():
                yield queue.get_nowait()
        finally:
            pending_get.cancel()
        result = await exec_task
        await self._close_streamed_turn(sid, result, t0)
        yield workflow_stream_completion_payload(sid, answer=result["answer"],
                                                 tool_calls=result["tool_calls"])

    async def rerun_turn(self, turn: dict[str, Any], corrections: list[dict[str, Any]], *, session_id: str) -> dict[str, Any]:
        """Replay a recorded turn with corrections applied (agents/rerun.py): the corrected plan is
        executed step by step, synthesised and verified, and recorded as a new turn in the same
        thread, linked to the original. Returns what the chat shows."""
        openui_view.CHAT_TURN.set(True)  # the corrected answer goes back to the chat (see stream())
        from . import rerun as _rerun

        plan = _rerun.plan_of(turn)
        if plan is None:
            return {"ok": False, "error": "This run recorded no route to replay."}
        plan, notes, replan = _rerun.apply_corrections(turn, plan, corrections)
        question = turn.get("question") or ""
        rules = "\n".join("- " + " ".join(str(c.get("text") or "").split()) for c in corrections if c.get("text"))
        if replan:
            ctx = "CORRECTIONS (constraints on the plan):\n" + rules + "\n"
            new_plan, why = await planner.make_plan(question, context=ctx, tools=self._planner_tools(), llm=self._planner_llm, schemas=self._planner_schemas())
            if new_plan is not None:
                plan = new_plan
                plan["source"] = "rerun"
            else:
                notes.append("replan rejected: " + str(why))
        # The new turn: its own ids in the activity log and the trace, in the same thread.
        set_session_context(session_id)
        activity_log.set_current_session(session_id, session_id)
        activity_log.start_turn()
        llm_cost.begin_turn(session_id)
        t0 = time.perf_counter()
        rq = _rerun.rerun_question(turn, notes)
        activity_log.fire(agent="orchestrator", stage="turn", direction="input", summary=rq[:300],
                          payload={"message": rq, "mode": "rerun", "rerun_of": turn.get("turn_id"), "corrections": corrections})
        await chat_threads.record_question(session_id, rq, route="rerun")
        trace.on_plan(plan, source="rerun")
        ws = thread_scope.active_scope.get()

        async def run_engine(engine: str, ask: str, on_ev: Any) -> tuple[str, list]:
            return await run_phase2_engine_verbose(engine, ask, on_event=on_ev)

        # Structured corrections (a status to exclude, a period, a date field) are compiled into the
        # record engine's plan for every read of this re-run, not asked for in prose.
        from . import ontology_qa as _oq
        pins = _rerun.pins_from(corrections)
        if pins:
            notes.append("pinned: " + json.dumps(pins))
        _tok = _oq.pinned_filters.set(pins)
        # A one-step engine plan is how every direct engine answer is recorded (rerun.plan_of).
        # Replay that engine's own path - for compliance the analyst, the reviewer and the
        # dashboard (compliance_response) - so the corrected answer renders as the original did;
        # the bare step-by-step replay never ran the analyst and came back as a markdown table
        # (5 Oct 2026). attach_route=False: the engine path must not write its answer into the
        # thread here; the re-run records its turn once, below. A failed engine path falls back
        # to the step-by-step replay, which records the failure as a fact.
        step = _rerun.single_engine_step(plan)
        # A general-loop answer has no steps to replay: the loop is asked again - the original
        # question with the corrections, in the same conversation (the thread's history and, for
        # a follow-up, its working set), recorded once below as the re-run's turn (5 Oct 2026).
        loop = _rerun.loop_step(plan)
        engine_out: dict[str, Any] | None = None
        loop_out: dict[str, Any] | None = None
        results: dict[str, dict[str, Any]] = {}
        try:
            if loop is not None:
                ask = str(loop.get("ask") or question)
                if rules and "Correction (apply exactly)" not in ask:
                    ask += "\n\nCorrections (apply exactly):\n" + rules
                # The router's recorded decision, replayed: the loop is told the same sub-agents, and
                # a page-engine turn keeps the database catalogue closed, as the original turn did.
                routing = _rerun.routing_of(turn)
                _turn_page_engines.set(frozenset())
                _turn_catalogue_via_task.set(False)
                note = None
                if routing:
                    _, note = self._decide_dispatch(routing, question.lower())
                    self._claim_turn_for_page_engines(routing)
                try:
                    loop_in = await self._build_stateful_input(
                        session_id, ask, self._with_routing_note(thread_scope.describe(ws) if ws else None, note))
                    loop_out = await self._invoke(loop_in, session_id, session_id, record_turn=False)
                except Exception as exc:  # noqa: BLE001 - reported below as the re-run's failure
                    log.warning("rerun.loop_failed", error=str(exc)[:200])
                    loop_out = {"success": False, "answer": "", "error": str(exc)[:200]}
                if not loop_out.get("success") or loop_out.get("interrupted") or not str(loop_out.get("answer") or "").strip():
                    why = ("it stopped for an approval" if loop_out.get("interrupted")
                           else str(loop_out.get("error") or "the loop gave no answer"))[:200]
                    activity_log.fire(agent="orchestrator", stage="turn", direction="error", summary=why[:300], ok=False,
                                      error=why, latency_ms=(time.perf_counter() - t0) * 1000)
                    return {"ok": False, "error": "The re-run did not finish: " + why}
            elif step is not None:
                ask = str(step.get("ask") or question)
                if rules and "Correction (apply exactly)" not in ask:
                    ask += "\n\nCorrections (apply exactly):\n" + rules
                try:
                    engine_out = await self._invoke_phase2_engine(
                        engine=step["target"], user_message=ask, session_id=session_id,
                        extra_context=thread_scope.describe(ws) if ws else None, attach_route=False)
                except Exception as exc:  # noqa: BLE001 - the analyst, reviewer or composer raised; replay instead
                    log.warning("rerun.engine_path_failed", engine=step["target"], error=str(exc)[:200])
                    engine_out = {"success": False, "answer": "", "error": str(exc)[:200]}
                failed = (not engine_out.get("success")) or _rerun.is_engine_error(engine_out.get("answer"))
                if failed:
                    notes.append(f"{step['id']}: the engine path failed ({str(engine_out.get('error') or engine_out.get('answer') or 'no answer')[:120]}); replayed step by step")
                    engine_out = None
            if engine_out is None and loop_out is None:
                results = await planner.execute(plan, run_engine=run_engine, run_tool=self._run_planned_tool,
                                                scope_hint=thread_scope.describe(ws) if ws else "",
                                                question=question, replan=self._replan_after_gates, check=self._check_step, scope=plan_scope.build())
        finally:
            _oq.pinned_filters.reset(_tok)
        if loop_out is not None:
            answer = str(loop_out.get("answer") or "")
            tool_calls = list(loop_out.get("tool_calls") or [])
            check = None
            domain = (loop_out.get("route_metadata") or {}).get("domain") or "meta"
        elif engine_out is not None:
            answer = str(engine_out.get("answer") or "")
            tool_calls = list(engine_out.get("tool_calls") or [])
            check = None
            domain = step["target"]
        else:
            plan = (results.get("__plan__") or {}).get("output") or plan
            tool_calls = [tc for k, r in results.items() if k != "__plan__" for tc in (r.get("tool_calls") or [])]
            answer, check = await self._write_planned_answer(
                question + ("\n\nApply these corrections exactly; where a correction changes a figure, state the corrected figure:\n" + rules if rules else ""),
                plan, results)
            tool_calls = tool_calls + self._planned_cards(question, plan, results, answer)
            domain = "orchestrator"
        new_turn_id = activity_log.current_turn()
        source = ((loop_out or {}).get("answer_source") if loop_out is not None
                  else (engine_out or {}).get("answer_source") if engine_out is not None else "planner")
        result = {"session_id": session_id, "answer": answer, "tool_calls": tool_calls, "success": True, "error": None, "interrupted": False,
                  "answer_source": source,
                  "route_metadata": {"intent": "rerun", "domain": domain, "rerun_of": turn.get("turn_id"), "steps": [s["target"] for s in plan["steps"]]}}
        attach_route_to_result(result, session_id, intent="rerun", domain=domain)
        # attach_route_to_result can add the cards built from the engine's data tools (a wo_engine
        # or energy step); what the chat is sent must be what the thread records.
        tool_calls = list(result.get("tool_calls") or tool_calls)
        await self._close_streamed_turn(session_id, result, t0)
        # Laid out as the original was (see stream()), so the corrected answer keeps its charts.
        # The re-run answers in one response, so the layout is part of it.
        if answer_presenter.wanted(answer, tool_calls):
            view = await answer_presenter.present(question, answer, self._planner_llm)
            tool_calls, cost = self._with_turn_cost(tool_calls)
            if view is not None:
                tool_calls.append(openui_view.payload_entry(view))
            if view is not None or cost is not None:
                await chat_threads.record_view(session_id, view, cost, answer=answer)
        return {"ok": True, "turn_id": new_turn_id, "rerun_of": turn.get("turn_id"), "question": rq, "answer": answer,
                "tool_calls": tool_calls, "plan": plan, "applied": notes, "verify": check,
                "latency_ms": int((time.perf_counter() - t0) * 1000)}

    async def _close_streamed_turn(self, sid: str, result: dict[str, Any], t0: float) -> None:
        """The turn's closing activity row for the early exits of stream() - a preflight shortcut,
        a progressive compliance answer, a phase-2 engine. The main loop writes its own at the end;
        these three returned without one, so the trace never flushed and the thread's answer was
        recorded only when attach_route_to_result happened to run (found 2 Oct 2026: a whole
        energy answer with no run on the Hoist Traces page)."""
        answer = str((result or {}).get("answer") or "")
        tool_calls = list((result or {}).get("tool_calls") or [])
        final_step.audit(answer, tool_calls, (result or {}).get("answer_source"), where="stream close")
        activity_log.fire(
            agent="orchestrator", stage="turn", direction="output", summary=answer[:300],
            payload={"answer": answer, "tool_calls": tool_calls, "mode": "stream",
                     "route": ((result or {}).get("route_metadata") or {}).get("intent")},
            latency_ms=(time.perf_counter() - t0) * 1000,
        )
        if answer.strip():
            await chat_threads.record_answer(sid, answer, tools=tool_calls)

    async def _stream_shortcut_events(
        self, shortcut: dict[str, Any], session_id: str
    ) -> AsyncGenerator[dict[str, Any], None]:
        """Emit WebSocket events for a deterministic short-reply tool path."""
        for tc in shortcut.get("tool_calls") or []:
            tool_name = tc.get("tool", "")
            domain = _TOOL_DOMAIN.get(tool_name, "wo_engine")
            tool_input = tc.get("input") or {}
            yield {
                "type": "tool_started",
                "tool": tool_name,
                "domain": domain,
                "input": tool_input,
            }
            yield {
                "type": "tool_completed",
                "tool": tool_name,
                "domain": domain,
                "output": tc.get("output"),
            }
        log.info("orchestrator.stream.shortcut", session_id=session_id)
        yield workflow_stream_completion_payload(
            session_id,
            answer=str(shortcut.get("answer") or ""),
            tool_calls=list(shortcut.get("tool_calls") or []),
        )

    async def _certificate_reach_call(
        self, rows: list[dict[str, Any]], session_id: str, step: Any = None
    ) -> dict[str, Any] | None:
        """What these certificates reach, as one more data block for the analyst, or None.

        The assets each certificate covers (its own asset, or every asset its vendor
        maintains), those assets' open work orders, PPMs and plans, and the open energy
        anomalies on them or on the certificate's building - read by the ontology engine for
        exactly these rows, inside the caller's scope, with no model call. It is what lets a
        compliance answer say what a lapsed certificate puts at risk, not only its date.
        Best effort: a failure here never stops the answer it would have added to.
        """
        ids = [r.get("id") for r in rows or [] if isinstance(r, dict) and r.get("id")]
        if not ids:
            return None
        # A caller held to some pages is given only the linked records their pages own: work
        # orders, PPMs and plans are Maintenance's, assets the Assets page's, anomalies Energy's
        # (agents/page_access.py). None of them held: nothing is read. Everyone else: as before.
        kinds = page_access.reach_kinds()
        if kinds is not None and not kinds:
            return None
        read_kw: dict[str, Any] = {} if kinds is None else {"kinds": kinds}
        try:
            from .ontology_qa import linked_for_certificates

            # Bounded (2 Nov 2026): the first question after a restart waited 15 minutes here while
            # the ontology was built. The read is shielded, so it carries on and the ontology it
            # builds is there for the next question; this answer goes on without what it adds.
            async def _read():
                # One line in the run trace for the whole read, not one per query (trace.sql_rollup_open).
                box = trace.sql_rollup_open("linked records")
                try:
                    return await linked_for_certificates(ids, budget=25000, **read_kw)
                finally:
                    trace.sql_rollup_close(box)

            read = asyncio.ensure_future(_read())
            read.add_done_callback(lambda t: t.cancelled() or t.exception())
            reach = await asyncio.wait_for(
                asyncio.shield(read), timeout=CERTIFICATE_REACH_TIMEOUT_S
            )
        except TimeoutError:
            log.warning("compliance.certificate_reach_timeout", session_id=session_id,
                        certificates=len(ids), seconds=CERTIFICATE_REACH_TIMEOUT_S)
            return None
        except Exception as rexc:  # noqa: BLE001
            log.warning("compliance.certificate_reach_failed", session_id=session_id, error=str(rexc)[:300])
            return None
        log.info("compliance.certificate_reach", session_id=session_id, certificates=len(ids),
                 reaching=reach.get("certificates_reaching_something"), assets=reach.get("assets"),
                 detail=reach.get("detail"), ok=reach.get("ok"), error=reach.get("error"))
        if not reach.get("ok") or not reach.get("certificates_reaching_something"):
            return None
        if step is not None:
            await step(
                {
                    "stage": "links",
                    "label": "Linked assets, maintenance and energy",
                    "detail": (
                        f"{reach['certificates_reaching_something']} certificate(s) reach "
                        f"{reach['assets']} asset(s); their open work orders, PPMs, plans and "
                        "open energy anomalies read from the ontology"
                    ),
                }
            )
        return {"tool": "certificate_reach", "input": {"certificates": len(ids)},
                "output": {k: v for k, v in reach.items() if k != "ok"}}

    async def _compose_structured_compliance(
        self,
        user_message: str,
        tool_calls: list[dict[str, Any]],
        session_id: str,
        agent_draft: str,
        on_zone: Any = None,
    ) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
        """Write the typed compliance answer from the data the sub-agent fetched.

        The sub-agent path returned the data-gathering model's prose and stopped, so a
        coverage question came back as a paragraph naming 3 of the 26 gaps it claimed, and
        the UI had nothing to render as cards. The preflight path had a second stage — the
        analyst writes a schema-checked object, code validates it against the rows, the
        reviewer reads it — and this is that stage, fed by tool results instead of a register
        read the code chose. The agent decides what to fetch; the analyst decides what to say;
        the reviewer decides whether it answered the question. Code here only carries data.
        Returns (analysis, pipeline_steps); analysis is None when the analyst is unavailable.
        """
        steps: list[dict[str, Any]] = []

        async def _step(step: dict[str, Any]) -> None:
            steps.append(step)
            if on_zone is not None:
                await on_zone(self._STEP_ZONE, step)

        data_calls = [
            tc
            for tc in tool_calls
            if isinstance(tc, dict) and not str(tc.get("tool", "")).startswith("phase2_engine:")
        ]
        if not data_calls:
            return None, steps
        # Which documents the analyst reads follows the tools the agent chose to call — the
        # model already decided this was a pack question by fetching the pack.
        is_taxonomy = any(
            tc.get("tool") in {"list_country_pack", "get_pack_facts"} for tc in data_calls
        )
        rows: list[dict[str, Any]] = []
        for tc in data_calls:
            if tc.get("tool") in {"list_building_certificates", "list_vendor_accreditations"}:
                out_ = tc.get("output") if isinstance(tc.get("output"), dict) else {}
                rows.extend(r for r in (out_.get("certificates") or []) if isinstance(r, dict))
        pack_facts = next(
            (
                tc.get("output")
                for tc in data_calls
                if tc.get("tool") == "get_pack_facts"
                and isinstance(tc.get("output"), dict)
                and tc["output"].get("by_scope")
            ),
            None,
        ) or self._pack_facts(data_calls, rows)
        # The scopes the agent asked its tools for are the scopes the question was about.
        scope_set: set[str] = set()
        for tc in data_calls:
            inp = tc.get("input") if isinstance(tc.get("input"), dict) else {}
            sc = str(inp.get("scope") or "").lower()
            if sc in {"building", "vendor"}:
                scope_set.add(sc)
            elif sc == "both":
                scope_set.update({"building", "vendor"})
        scopes = tuple(sorted(scope_set)) or ("building", "vendor")
        notes = (
            "NOTES FROM THE DATA-GATHERING AGENT — its reading of the same data. The JSON below "
            "is the evidence; these notes are not, and where they disagree the data wins:\n"
            + str(agent_draft or "")[:3000]
            + "\n\n"
        )
        # The same links the register path adds, for the rows the agent's tools returned. The
        # first live question after the links shipped came down this path, and its answer named
        # twelve certificates and none of the assets, work or energy they reach.
        reach_call = await self._certificate_reach_call(rows, session_id, _step)
        if reach_call:
            data_calls.append(reach_call)
        data_json = self._compliance_data_json(data_calls, taxonomy=is_taxonomy)
        analysis = await self._claude_analyse_compliance(
            user_message, data_json, on_zone=on_zone, query_notes=notes, taxonomy=is_taxonomy,
            facts=self._compliance_facts(rows),
        )
        if not analysis or not str(analysis.get("narrative") or "").strip():
            log.info("compliance.compose.unavailable", session_id=session_id)
            return None, steps
        await _step(
            {
                "stage": "compose",
                **self._step_cost("analyst"),
                "label": "Wrote the answer from the data the agent fetched",
                "detail": f"{len(data_calls)} tool result(s), {len(rows)} certificate row(s)"
                + (", country pack included" if is_taxonomy else ""),
            }
        )
        _tv0 = time.perf_counter()
        issues: list[str] = []
        if rows:
            analysis, issues = self._validate_compliance_response(
                analysis, rows, None, taxonomy=is_taxonomy
            )
        analysis["offers"] = self._certificate_offers(analysis, rows) + self._missing_type_offers(
            data_calls, pack_facts, scopes
        )
        await _step(
            {
                "stage": "validate",
                "ms": int((time.perf_counter() - _tv0) * 1000),
                "label": "Checked the answer against the rows",
                "detail": ("nothing ungrounded" if not issues else f"{len(issues)} correction(s) applied")
                + (f"; {len(analysis['offers'])} action(s) available" if analysis.get("offers") else ""),
                "issues": issues[:8],
            }
        )
        code_findings = self._taxonomy_findings(analysis, pack_facts) if pack_facts else []
        reviewed = self._model_review_needed(code_findings, is_taxonomy)
        review = (await self._review_compliance_answer(
            user_message, analysis, pack_facts, code_findings, rows, tool_results=data_calls
        )) if reviewed else None
        raw_missing = list((review or {}).get("missing_type_codes") or [])
        if review is not None:
            review["missing_type_codes"] = self._verified_missing_codes(
                review,
                json.dumps(analysis, default=str, ensure_ascii=False),
                self._pack_names_from_tool_results(data_calls),
            )
        dropped_panels = {
            str(x).strip() for x in ((review or {}).get("drop_panels") or []) if str(x).strip()
        }
        unknown = dropped_panels - self._PANEL_IDS
        if unknown:
            log.warning(
                "compliance.eval.unknown_panel_id", session_id=session_id, named=sorted(unknown)
            )
        if self._PANEL_MISSING_DUTIES in dropped_panels:
            analysis["offers"] = [
                o
                for o in (analysis.get("offers") or [])
                if not (
                    isinstance(o, dict)
                    and o.get("kind") in {"attach_certificate", "log_outstanding"}
                )
            ]
        verdict = str((review or {}).get("verdict") or "")
        needs_revision = bool(code_findings) or verdict == "revise"
        findings_text = [
            str(f.get("detail"))[:220]
            for f in ((review or {}).get("findings") or [])
            if isinstance(f, dict)
        ]
        log.info(
            "compliance.stage5.review",
            session_id=session_id,
            path="sub_agent_structured",
            verdict=verdict or ("unavailable" if review is None else "?"),
            code_findings=code_findings[:6],
            review_findings=len(findings_text),
            findings=findings_text[:5],
            missing_types_named_by_reviewer=len(raw_missing),
            missing_types=len((review or {}).get("missing_type_codes") or []),
            revising=needs_revision,
        )
        await _step(
            {
                "stage": "review",
                "label": "Reviewed the answer before showing it",
                **self._step_cost("reviewer"),
                "detail": (
                    "Figures checked against the rows in code: nothing to correct. "
                    "The orchestrator writes and checks the wording."
                    if not reviewed
                    else "Review unavailable; answer shown as written"
                    if review is None and not code_findings
                    else "Nothing to correct"
                    if not needs_revision
                    else f"{len(code_findings) + len(findings_text)} defect(s) found — "
                    "sending back for one correction pass"
                ),
                "issues": (code_findings + findings_text)[:8],
            }
        )
        if needs_revision:
            if on_zone is not None:
                # The draft's zones were painted live. Clear every one before the revision
                # streams, so nothing from the draft can outlive it on the page whatever the
                # client does with zone keys the revision happens not to re-emit.
                for _zone in self._ZONE_KEYS:
                    await on_zone(_zone, "" if _zone == "narrative" else [])
            revised = await self._claude_analyse_compliance(
                user_message,
                data_json,
                on_zone=on_zone,
                query_notes=self._revision_brief(code_findings, review, pack_facts) + notes,
                taxonomy=is_taxonomy,
                role="analyst_revision",
                facts=self._compliance_facts(rows),
            )
            revised = revised or self._facts_fallback(analysis, rows, review)
            if revised and str(revised.get("narrative") or "").strip():
                if rows:
                    revised, _ = self._validate_compliance_response(
                        revised, rows, None, taxonomy=is_taxonomy
                    )
                revised["offers"] = self._certificate_offers(revised, rows)
                if self._PANEL_MISSING_DUTIES not in dropped_panels:
                    revised["offers"] += self._missing_type_offers(data_calls, pack_facts, scopes)
                remaining = self._taxonomy_findings(revised, pack_facts) if pack_facts else []
                log.info(
                    "compliance.stage5.revised",
                    session_id=session_id,
                    path="sub_agent_structured",
                    remaining=remaining[:6],
                    clean=not remaining,
                )
                analysis = revised
                await _step(
                    {
                        "stage": "review",
                        "label": "Applied the corrections",
                        **self._step_cost("analyst_revision"),
                        "detail": (
                            "The corrected answer passes every numeric check"
                            if not remaining
                            else f"{len(remaining)} numeric issue(s) still disagree with the pack"
                        ),
                        "issues": remaining[:8],
                    }
                )
                analysis.setdefault("validation", {})["review"] = {
                    "code_findings": code_findings,
                    "reviewer": (review or {}).get("reason"),
                    "remaining": remaining,
                }
        return analysis, steps

    @staticmethod
    def _contract_analyst_model() -> str:
        """The model that writes the vendor answer.

        Separate from the compliance analyst on purpose: that one runs opus and a compliance
        turn costs about a quarter of a dollar, which is the right trade for statutory exposure
        and the wrong one for a scorecard question asked twenty times a day. Defaults to sonnet;
        CONTRACT_ANALYST_MODEL overrides, and pointing it at the compliance model buys
        compliance-grade answers at compliance-grade prices.
        """
        import os

        return os.getenv("CONTRACT_ANALYST_MODEL", "").strip() or DEFAULT_CONTRACT_ANALYST_MODEL

    async def _invoke_phase2_engine(
        self,
        *,
        engine: Phase2AgentId,
        user_message: str,
        session_id: str,
        extra_context: str | None,
        on_zone: Any = None,
        attach_route: bool = True,
    ) -> dict[str, Any]:
        """
        Run ONLY the selected Phase 2 engine's tools (not the full ALL_TOOLS set).

        ``attach_route=False`` returns the result without attach_route_to_result: no thread or
        conversation write, no route metadata, no extra cards. A caller that records its own turn
        (rerun_turn) uses it so the engine's answer is not written into the thread early.

        ``on_zone(key, value)`` — when given, the turn is streamed: the agent's tool calls
        arrive as events while it works, the composer's pipeline steps as they happen, and the
        answer's zones as the analyst closes them.
        Used when single-door extraction or intent keywords identify A/B/C.
        """
        # The one door every direct engine dispatch goes through - the router, its fall-backs,
        # the intent classifier, a re-run. An engine the space or the caller's pages do not
        # allow is not run: the same one sentence the router says (agents/spaces.py).
        _refused = spaces.refusal(spaces.current(), engine)
        if _refused:
            out = {"session_id": session_id, "answer": _refused, "tool_calls": [], "success": True,
                   "error": None, "interrupted": False, "interrupt_payload": None}
            return out if not attach_route else attach_route_to_result(
                out, session_id, intent=ROUTE_GENERAL, domain="orchestrator")
        set_session_context(session_id)
        # The tools' building and period: the turn's, or set here for an engine called on its own.
        await self._set_turn_scope(session_id, user_message, keep=True)
        if llm_cost.current() is None:
            llm_cost.begin_turn(session_id)
        engine_tools = PHASE2_ENGINE_TOOLS.get(engine) or []
        tool_names = [
            getattr(t, "name", getattr(t, "__name__", str(t))) for t in engine_tools
        ]
        prompt_parts = [
            f"You are the Plenum CAFM Phase 2 `{engine}` engine agent.",
            f"You may ONLY use these tools: {', '.join(tool_names)}.",
            "Do not invent data. Prefer tools that confirm/list/decide over re-extracting "
            "when the single-door pipeline already extracted content.",
            # Nothing about presentation goes here. The old sentence "Always include proactive
            # next steps ... not counts alone" put a "Next Steps: renew" paragraph under a
            # one-line answer and told the agent to prefer the LIST tool where the skill docs
            # say to prefer get_compliance_coverage. How an answer is shaped, which tool a
            # question earns and what to quote are the skill documents' to say — and they do.
        ]
        if extra_context and extra_context.strip():
            prompt_parts.append("# Extraction / runtime context\n" + extra_context.strip())
        # What earlier conversations taught us: the turn's block when the orchestrator read the
        # question, else recalled here (a direct engine dispatch never builds the stateful input).
        recall = chat_memories.turn_recall.get() or chat_memories.format_recall(await chat_memories.recall(user_message))
        if recall:
            prompt_parts.append(recall)
        prompt_parts.append("# User request\n" + (user_message or "").strip())
        prompt = "\n\n".join(prompt_parts)

        log.info(
            "orchestrator.phase2_engine.start",
            session_id=session_id,
            engine=engine,
            tool_count=len(engine_tools),
            tools=tool_names,
        )
        inner_tool_calls: list[dict[str, Any]] = []
        # Who wrote the answer that leaves here (agents/final_answer.py): set by the analyst or template
        # that wrote it, else by the final answer step.
        answer_source: str | None = None

        async def _live(event: dict[str, Any]) -> None:
            if on_zone is None:
                return
            # Compliance streams its ANALYST's zones, not the sub-agent's prose — the prose is
            # evidence-gathering the analyst rewrites, and showing it as a draft would put two
            # different answers on screen in one turn. Every other engine's sub-agent text IS
            # the answer (or the draft the vendor composer works from), so it streams.
            if engine == "compliance" and event.get("type") == "answer_delta":
                return
            # Since 11 Nov 2026 no engine's prose is the answer (Workstream A1): it is the draft the
            # final answer step writes from, so it is not painted as the answer either.
            if event.get("type") == "answer_delta":
                return
            await on_zone(self._EVENT_ZONE, event)

        if on_zone is not None:
            await _live(
                {
                    "type": "reasoning",
                    "label": f"{engine} agent",
                    "text": "Reading the question, choosing tools and fetching the data.",
                    "domain": engine,
                }
            )
        try:
            answer, inner_tool_calls = await run_phase2_engine_verbose(
                engine, prompt, on_event=_live if on_zone is not None else None
            )
        except Exception as exc:
            err = friendly_openai_error(exc)
            log.error(
                "orchestrator.phase2_engine.error",
                session_id=session_id,
                engine=engine,
                error=err,
                exc_info=True,
            )
            # The user reads what happened and what to do; the exception's text is in the log above
            # (Workstream A3, 11 Nov 2026). The answer was "" and the error this text.
            said = answer_evidence.user_message(exc)
            failed = {
                "session_id": session_id,
                "answer": said,
                "answer_source": "engine_error",
                "tool_calls": [],
                "success": False,
                "error": said,
                "interrupted": False,
                "interrupt_payload": None,
            }
            if not attach_route:
                return failed
            return attach_route_to_result(
                failed,
                session_id,
                intent="phase2_engine",
                domain=engine,
            )

        # Compliance: the sub-agent answers; the template is a FALLBACK, not an override.
        #
        # This branch used to run build_deterministic_compliance_answer first and, whenever it
        # produced anything at all, throw the sub-agent's answer away and ship the template
        # instead. The template picks its text by keyword — `"building" in msg` at
        # compliance_answer.py:837, fourteen such branches in all — so every building question
        # that returned lapsed rows got the same output no matter what was asked. The agent
        # read the question, reasoned about it, and its answer was discarded before anyone
        # saw it. Two different questions could not produce two different answers, because
        # the answer was never written from the question.
        #
        # The template still earns its place in two cases, and only two: the agent produced
        # nothing, or the agent contradicted the rows it was looking at. Both are failures of
        # the answer. Preferring a template to a correct answer is not.
        if engine == "compliance":
            from .compliance_answer import (
                build_deterministic_compliance_answer,
                compliance_answer_looks_wrong,
            )

            agent_answer = str(answer or "").strip()
            reason = (
                "sub_agent_returned_nothing"
                if not agent_answer
                else (
                    "sub_agent_contradicted_its_rows"
                    if compliance_answer_looks_wrong(agent_answer, inner_tool_calls)
                    else ""
                )
            )
            if reason:
                # The agent's PROSE is suspect. That no longer decides the turn: the analyst
                # writes from the tool results, not from the prose, so it runs first and the
                # deterministic template is applied below only if the analyst produced nothing.
                log.info(
                    "orchestrator.compliance.agent_prose_suspect",
                    session_id=session_id,
                    reason=reason,
                    tools=[tc.get("tool") for tc in inner_tool_calls],
                )
            else:
                log.info(
                    "orchestrator.compliance.agent_answer_kept",
                    session_id=session_id,
                    chars=len(agent_answer),
                    tools=[tc.get("tool") for tc in inner_tool_calls],
                )

        # Stage 5 on the sub-agent path. The eval agent lived inside the preflight function,
        # so when the preflight stood down the review went with it and path C ran without its
        # last step — Q1 came back over-scoped and mislabelled with nothing to say so. The
        # review needs the same three things here it has on the other path: the question,
        # the answer, and facts computed by code. All three are available from the tool
        # calls the agent itself made.
        structured: dict[str, Any] | None = None
        if engine != "compliance":
            # Every engine shows WHICH agent answered, WHAT it did and WHAT it cost. The whole
            # panel used to sit behind `engine == "compliance"`, so an energy turn measured
            # itself exactly as carefully and then displayed none of it — the ledger starts in
            # this function, above, for every engine alike.
            #
            # Deliberately the first three steps only. The analyst, the grounding check and the
            # reviewer are compliance stages that do not exist here, and inventing labels for
            # work that did not happen would be worse than showing less: a panel saying
            # "checked the answer against the rows" where nothing checked anything is a lie
            # with a cost figure attached.
            early_steps = self._early_pipeline_steps(inner_tool_calls)
            if early_steps:
                if on_zone is not None:
                    for st in early_steps:
                        await on_zone(self._STEP_ZONE, st)
                ledger = llm_cost.current()
                inner_tool_calls = [
                    *inner_tool_calls,
                    {
                        # Under the name the interface reads, not `{engine}_pipeline`: that
                        # name was emitted for weeks and drawn never. `engine` in the output
                        # is what says whose panel this is.
                        "tool": self.PIPELINE_PANEL_TOOL,
                        "input": {"question": user_message[:300]},
                        "output": {
                            "engine": engine,
                            "steps": early_steps,
                            "cost": ledger.log_summary(user_message) if ledger else None,
                        },
                    },
                ]
        if engine == "compliance":
            early_steps = self._early_pipeline_steps(inner_tool_calls)
            if on_zone is not None:
                for st in early_steps:
                    await on_zone(self._STEP_ZONE, st)
            structured, pipeline_steps = await self._compose_structured_compliance(
                user_message,
                inner_tool_calls,
                session_id,
                answer if isinstance(answer, str) else str(answer),
                on_zone=on_zone,
            )
            if structured is not None:
                answer_source = "compliance_analyst"
                answer = (
                    self._compliance_plain_text(structured)
                    or str(structured.get("narrative") or "").strip()
                    or answer
                )
                # Back to the orchestrator (12 Nov 2026): the analyst's text is the draft and the
                # final step writes the answer (_answer_over_analyst). When that step does not
                # write, the analyst's answer stands - unless it talks about the machinery ("the
                # only tool that surfaces contract-renewal risk ...", turn-491d961e900b4400), which
                # is then left to the general final step below.
                _rows = [r for tc in inner_tool_calls if isinstance(tc, dict)
                         and tc.get("tool") in ("list_building_certificates", "list_vendor_accreditations")
                         and isinstance(tc.get("output"), dict)
                         for r in (tc["output"].get("certificates") or []) if isinstance(r, dict)]
                answer, _written = await self._answer_over_analyst(
                    user_message, answer,
                    [*inner_tool_calls, {"tool": "compliance_response", "input": {}, "output": structured}],
                    facts=self._compliance_facts(_rows), on_zone=on_zone, analyst="compliance")
                if _written:
                    answer_source = _written
                elif answer_evidence.speaks_of_tools(answer):
                    log.warning("orchestrator.compliance.analyst_spoke_of_tools", session_id=session_id,
                                answer=str(answer)[:200])
                    answer_source = None
                inner_tool_calls = [
                    *inner_tool_calls,
                    {
                        "tool": "compliance_response",
                        "input": {"question": user_message[:300]},
                        "output": structured,
                    },
                    {
                        "tool": "compliance_pipeline",
                        "input": {"question": user_message[:300]},
                        "output": {
                            "steps": [*early_steps, *pipeline_steps],
                            "cost": (
                                llm_cost.current().log_summary(user_message)
                                if llm_cost.current()
                                else None
                            ),
                        },
                    },
                ]
                log.info(
                    "orchestrator.compliance.structured_answer",
                    session_id=session_id,
                    sections=[str(s_.get("id")) for s_ in (structured.get("sections") or []) if isinstance(s_, dict)],
                    kpis=len(structured.get("kpis") or []),
                    groups=len(structured.get("groups") or []),
                    certificates=len(structured.get("certificates") or []),
                    offers=len(structured.get("offers") or []),
                )
        # Last resort: the analyst produced nothing AND the agent's prose was suspect. Only now
        # does the deterministic template replace the answer.
        if engine == "compliance" and structured is None and reason:
            fallback = build_deterministic_compliance_answer(user_message, inner_tool_calls)
            if fallback:
                answer = fallback
                answer_source = "deterministic"
            log.warning(
                "orchestrator.compliance.fell_back_to_template",
                session_id=session_id,
                reason=reason,
                rebuilt=bool(fallback),
                tools=[tc.get("tool") for tc in inner_tool_calls],
            )
        # Prose review — only when the analyst was unavailable and the agent's own text ships.
        if engine == "compliance" and not reason and structured is None:
            review_facts = next(
                (
                    tc.get("output")
                    for tc in inner_tool_calls
                    if tc.get("tool") == "get_pack_facts"
                    and isinstance(tc.get("output"), dict)
                    and tc["output"].get("by_scope")
                ),
                None,
            )
            review_rows: list[dict[str, Any]] = []
            for tc in inner_tool_calls:
                if tc.get("tool") in {"list_building_certificates", "list_vendor_accreditations"}:
                    out_ = tc.get("output") if isinstance(tc.get("output"), dict) else {}
                    review_rows.extend(
                        r for r in (out_.get("certificates") or []) if isinstance(r, dict)
                    )
            review = await self._review_compliance_answer(
                user_message,
                {"narrative": answer},
                review_facts,
                [],
                review_rows,
                tool_results=inner_tool_calls,
            )
            verdict = str((review or {}).get("verdict") or "")
            raw_missing = list((review or {}).get("missing_type_codes") or [])
            if review is not None:
                review["missing_type_codes"] = self._verified_missing_codes(
                    review, answer if isinstance(answer, str) else str(answer),
                    self._pack_names_from_tool_results(inner_tool_calls),
                )
            log.info(
                "compliance.stage5.review",
                session_id=session_id,
                path="sub_agent",
                verdict=verdict or ("unavailable" if review is None else "?"),
                review_findings=len((review or {}).get("findings") or []),
                findings=[
                    str(f.get("detail"))[:220]
                    for f in ((review or {}).get("findings") or [])
                    if isinstance(f, dict)
                ][:5],
                missing_types_named_by_reviewer=len(raw_missing),
                missing_types=len((review or {}).get("missing_type_codes") or []),
                revising=verdict == "revise",
            )
            if verdict == "revise":
                # One correction round, same rule as the other path: a reviewer that can
                # keep asking becomes the author.
                brief = self._revision_brief([], review, review_facts)
                try:
                    revised, more_calls = await run_phase2_engine_verbose(
                        engine, prompt + (chr(10) * 2) + brief
                    )
                except Exception as rexc:  # noqa: BLE001 — a failed rewrite keeps the original
                    log.warning("compliance.stage5.revise_failed", error=str(rexc)[:200])
                    revised, more_calls = "", []
                if str(revised or "").strip():
                    answer = revised
                    inner_tool_calls = [*inner_tool_calls, *more_calls]
                    log.info(
                        "compliance.stage5.revised",
                        session_id=session_id,
                        path="sub_agent",
                        chars=len(revised),
                    )

        # The vendor engine's answer pass. The sub-agent gathered rows and wrote prose; an
        # analyst now rewrites it from those rows into zones, code strips anything they do not
        # support, and the result is emitted under the two names the interface draws cards
        # from. Compliance has had this since it shipped; contract_performance answered in a
        # paragraph with nothing between the model and the reader.
        #
        # Every failure is soft on purpose: no rows, a refused model, unparsable JSON — the
        # prose answer stands. A worse answer beats no answer, and half a card set beats
        # neither.
        if engine == "contract_performance":
            prose = str(answer or "")
            answer, inner_tool_calls, _meta = await contract_answer.compose(
                question=user_message,
                answer=prose,
                tool_calls=inner_tool_calls,
                api_key=(getattr(settings, "anthropic_api_key", "") or "").strip(),
                model=self._contract_analyst_model(),
                session_id=session_id,
                cost=(llm_cost.current().log_summary(user_message)
                      if llm_cost.current() else None),
            )
            if str(answer or "") != prose:
                answer_source = "contract_analyst"  # rewritten from the rows and grounded against them
                # ... and back to the orchestrator, which writes the answer (12 Nov 2026).
                answer, _written = await self._answer_over_analyst(
                    user_message, str(answer or ""), inner_tool_calls, on_zone=on_zone, analyst="contract")
                if _written:
                    answer_source = _written

        # Workstream A1 (11 Nov 2026): the engine's prose is a draft. Unless one of the
        # orchestrator's own analysts wrote the answer from the rows above, the final answer step
        # writes it from what the engine's tools returned.
        #
        # An engine that failed inside run_verbose answers with a bare JSON error. Writing an answer
        # over it would hide the failure from every caller that checks for it (a re-run falls back
        # to the step-by-step replay on it), so it is left as it is and named for what it is.
        from .rerun import is_engine_error as _is_engine_error

        engine_failed: str | None = None
        if answer_source is None and str(answer or "").strip().startswith("{") and _is_engine_error(answer):
            answer_source = "engine_error"
            # Shown as what happened and what to do, never the JSON (Workstream A3, 11 Nov 2026).
            log.warning("orchestrator.phase2_engine.answered_error", engine=engine, answer=str(answer)[:300])
            env = answer_evidence.classify(engine, answer)
            engine_failed = answer = f"{env['message']} {env['next_step']}"
        if answer_source is None:
            if on_zone is not None:
                await on_zone(self._EVENT_ZONE, {
                    "type": "reasoning", "label": "Answer", "domain": "orchestrator",
                    "text": "Writing the answer from what the tools returned, then checking every figure against them."})
            async def _delta(text: str) -> None:
                await on_zone(self._EVENT_ZONE, {"type": "answer_delta", "text": text, "domain": engine})

            answer, _report = await self._final_answer(user_message, str(answer or ""), inner_tool_calls,
                                                       on_delta=_delta if on_zone is not None else None)
            answer_source = _report["source"]

        # Parse synthetic tool record so FE route_metadata shows the engine
        out = {
            "session_id": session_id,
            "answer": answer if isinstance(answer, str) else str(answer),
            # Real inner tool calls first (so the UI can read e.g. the compliance summary output
            # and render dashboard cards), then the synthetic wrapper for route metadata/domain.
            "tool_calls": [
                *inner_tool_calls,
                {
                    "tool": f"phase2_engine:{engine}",
                    "input": {
                        "engine": engine,
                        "tools": tool_names,
                        "message_len": len(user_message or ""),
                    },
                    "output": {"bound_tools": tool_names, "tool_count": len(tool_names)},
                },
            ],
            "success": engine_failed is None,
            "error": engine_failed,
            "interrupted": False,
            "interrupt_payload": None,
            "answer_source": answer_source,
        }
        log.info(
            "orchestrator.phase2_engine.done",
            session_id=session_id,
            engine=engine,
            tool_count=len(tool_names),
        )
        if not attach_route:
            return out
        return attach_route_to_result(
            out,
            session_id,
            intent="phase2_engine",
            domain=engine,
            tool=f"phase2_engine:{engine}",
            next_step_prompt=f"Continue with {engine} Saved Space / Approvals as needed.",
        )

    async def _invoke(
        self,
        input_: Any,
        thread_id: str,
        session_id: str,
        routing_note: str | None = None,
        *,
        record_turn: bool = True,
    ) -> dict[str, Any]:
        """Invoke the agent and normalise the result into our response shape.

        record_turn=False is a corrected re-run of a general-loop answer (rerun_turn): the loop
        runs inside the re-run's own turn, which opened the turn and records its answer once, so
        here there is no turn input/output row and no thread write. It draws the run panel as a
        routed loop answer does, and returns the domain in route_metadata for the caller."""
        config = self._config(thread_id)
        set_session_context(thread_id)
        activity_log.set_current_session(session_id, thread_id)
        activity_log.ensure_turn()
        _turn_t0 = time.perf_counter()
        if record_turn:
            activity_log.fire(
                agent="orchestrator", stage="turn", direction="input",
                summary=_latest_user_message(input_)[:300],
                payload={"input": input_ if not isinstance(input_, dict) else {
                    "message_count": len(input_.get("messages") or []),
                    "latest_user_message": _latest_user_message(input_),
                }},
            )
        try:
            # Outside the event stream, the trace learns the loop's model and tool calls this way.
            _h = trace.callback_handler("orchestrator loop")
            result = await self._agent_for_caller().ainvoke(input_, {**config, **({"callbacks": [_h]} if _h else {})})
        except Exception as exc:
            err = friendly_openai_error(exc)
            log.error("orchestrator.invoke.error", thread_id=thread_id, error=err, exc_info=True)
            if record_turn:
                activity_log.fire(
                    agent="orchestrator", stage="turn", direction="error", summary=err[:300],
                    ok=False, error=err, latency_ms=(time.perf_counter() - _turn_t0) * 1000,
                )
            return {
                "session_id": session_id,
                "answer": "",
                "tool_calls": [],
                "success": False,
                "error": answer_evidence.user_message(exc),
                "interrupted": False,
                "interrupt_payload": None,
            }

        messages = result.get("messages", [])
        interrupt_payload = _extract_interrupt(result)

        log.info(
            "orchestrator.invoke.done",
            session_id=session_id,
            interrupted=interrupt_payload is not None,
            tool_call_count=len(_extract_tool_calls(messages)),
        )

        tool_calls = _extract_tool_calls(messages)
        answer = _extract_answer(messages)
        # An OpenUI answer leaves as its Markdown rendition, the program beside it (see stream()).
        answer, openui = openui_view.split_answer(answer) if interrupt_payload is None else (answer, None)
        # The general path reaches the vendor tools too — the meta agent hands the question to
        # the contract sub-agent through `task` whenever the keyword table missed. Composing
        # here as well is what stops the same question answering in cards or in prose depending
        # on which words it happened to contain. No vendor rows in the turn: nothing happens.
        answer_source: str | None = None
        if interrupt_payload is None:
            prose = str(answer or "")
            answer, tool_calls, _ = await contract_answer.compose(
                question=_latest_user_message(input_),
                answer=prose,
                tool_calls=tool_calls,
                api_key=(getattr(settings, "anthropic_api_key", "") or "").strip(),
                model=self._contract_analyst_model(),
                session_id=session_id,
                cost=(llm_cost.current().log_summary(_latest_user_message(input_))
                      if llm_cost.current() else None),
            )
            if str(answer or "") != prose:
                answer_source = "contract_analyst"
                answer, _written = await self._answer_over_analyst(
                    _latest_user_message(input_), str(answer or ""), tool_calls, analyst="contract")
                if _written:
                    answer_source = _written
            elif final_step.has_evidence(tool_calls):
                # Workstream A1 (11 Nov 2026): the loop's last message is a draft once it has read
                # records; the answer is written from the tool results (see stream()).
                answer, _report = await self._final_answer(_latest_user_message(input_), prose, tool_calls,
                                                           trace.tool_outputs())
                answer_source = _report["source"]
                openui = None
            else:
                answer_source = "orchestrator_direct"
            final_step.audit(str(answer or ""), tool_calls, answer_source, where="invoke")
        if has_udr_tool_calls(tool_calls) and interrupt_payload is None:
            # The judge sees what the writer saw: the sub-agents' own tool results as well as the
            # turn's calls (see stream()).
            answer, _ = await evaluate_udr_response(
                user_message=_with_bar_scope(_latest_user_message(input_)),
                answer=answer,
                tool_calls=[*tool_calls, *trace.tool_outputs()],
                llm=self._llm,
            )
        if (routing_note or not record_turn) and interrupt_payload is None:
            panel = self._general_loop_panel(_latest_user_message(input_), tool_calls)
            if panel:
                tool_calls = [*tool_calls, panel]
        if interrupt_payload is None:
            tool_calls = [*tool_calls, *self._loop_cards(_latest_user_message(input_), tool_calls, str(answer or ""))]
            tool_calls = openui_view.attach(openui, str(answer or ""), tool_calls)
        out = {
            "session_id": session_id,
            "answer": answer,
            "tool_calls": tool_calls,
            "success": True,
            "error": None,
            "interrupted": interrupt_payload is not None,
            "interrupt_payload": interrupt_payload,
            "answer_source": answer_source,
        }
        domain = "meta"
        tool_name = ""
        if tool_calls:
            # The last tool that did work, not the run panel or the cards appended after it.
            tool_name = last_working_tool(tool_calls)
            domain = _TOOL_DOMAIN.get(tool_name, "meta")
        if not record_turn:
            return {**out, "route_metadata": {"domain": domain, "tool": tool_name}}
        activity_log.fire(
            agent="orchestrator", stage="turn", direction="output",
            summary=(answer or "")[:300],
            payload={
                "answer": answer,
                "tool_calls": tool_calls,
                "domain": domain,
                "interrupted": interrupt_payload is not None,
                "interrupt_payload": interrupt_payload,
            },
            latency_ms=(time.perf_counter() - _turn_t0) * 1000,
        )
        return attach_route_to_result(
            out,
            session_id,
            domain=domain,
            tool=tool_name,
        )

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    async def run(
        self,
        user_message: str,
        session_id: str | None = None,
        extra_context: str | None = None,
    ) -> dict[str, Any]:
        """
        Run the orchestrator on a single user request (stateless).

        Each call gets a unique thread_id so state never bleeds between
        unrelated requests, even when a checkpointer is configured.

        Returns a dict with keys:
            session_id, answer, tool_calls, success, error,
            interrupted, interrupt_payload
        """
        # The chat's own turn (2 Nov 2026): /run was a bare agent loop - no compliance shortcut,
        # router, planner or space gate - so the same question answered differently here.
        sid = session_id or str(uuid.uuid4())
        log.info("orchestrator.run.start", session_id=sid, message_len=len(user_message))
        activity_log.set_current_session(sid, sid)
        activity_log.ensure_turn()
        return await self.run_question(user_message, sid, extra_context)

    async def run_question(
        self,
        user_message: str,
        session_id: str,
        extra_context: str | None = None,
    ) -> dict[str, Any]:
        """A question answered by the chat's own turn (_stream_turn), returned as a REST result.

        Every entry point - the chat, /run, /run-stateful (report cards, Hoist Crons, API callers),
        Trace Lab - goes through the one turn, so the same question in the same company and space
        takes the same route, tools and planner, and carries the thread's building into a
        follow-up the same way (2 Nov 2026). The only difference is the caller's: the answer comes
        back as text, not OpenUI (chat=False). The result is the turn's completed event, a gate it
        stopped at, or the error it ended with, in the shape _invoke always returned."""
        result: dict[str, Any] = {
            "session_id": session_id, "answer": "", "tool_calls": [], "success": False,
            "error": "The question ended with no answer.", "interrupted": False, "interrupt_payload": None,
        }
        turn = self._stream_turn(user_message, session_id, extra_context, chat=False)
        try:
            async for event in turn:
                if not isinstance(event, dict):
                    continue
                kind = event.get("type")
                if kind == "workflow_completed":
                    result.update({k: v for k, v in event.items() if k != "type"})
                    result.update(success=True, error=None, interrupted=False, interrupt_payload=None)
                    result["answer"] = str(event.get("answer") or "")
                    result["tool_calls"] = list(event.get("tool_calls") or [])
                elif kind == "gate_interrupt":
                    result.update(success=True, error=None, interrupted=True,
                                  interrupt_payload=event.get("payload"))
                elif kind == "error":
                    result.update(success=False, error=str(event.get("error") or "error"), answer="")
        finally:
            await turn.aclose()
        result["session_id"] = result.get("session_id") or session_id
        return result

    async def run_stateful(
        self,
        user_message: str,
        session_id: str,
        extra_context: str | None = None,
        preferred_engine: Phase2AgentId | None = None,
        detected_engines: list[str] | None = None,
        pipeline_tool_calls: list[dict[str, Any]] | None = None,
        filenames: list[str] | None = None,
    ) -> dict[str, Any]:
        """run_stateful, traced whatever path answers it.

        The REST path (report cards, Hoist Crons, API callers) opened its trace turn only
        inside _invoke; the compliance shortcut, the phase-2 engine path and the preflight
        answers returned before that, so no scheduled question ever appeared on Hoist Traces
        (found 4 Oct 2026: 82 activity rows for the day's cron sessions, 0 turns). The turn
        is opened here, before anything can return, and closed here on every exit; a path
        that already closed it (_invoke) is left alone by the trace.
        """
        activity_log.set_current_session(session_id, session_id)
        activity_log.ensure_turn()
        t0 = time.perf_counter()
        activity_log.fire(agent="orchestrator", stage="turn", direction="input", summary=(user_message or "")[:300],
                          payload={"message": user_message, "mode": "rest", "context": (extra_context or "")[:300] or None})
        try:
            if (preferred_engine is None and detected_engines is None and pipeline_tool_calls is None
                    and filenames is None):
                # A question: the chat's own turn, so it is routed, planned and scoped the same
                # way wherever it is asked (run_question, 2 Nov 2026).
                result = await self.run_question(user_message, session_id, extra_context)
            else:
                # Files or an ingestion's pipeline: their own path, as before.
                result = await self._run_stateful_inner(
                    user_message=user_message, session_id=session_id, extra_context=extra_context,
                    preferred_engine=preferred_engine, detected_engines=detected_engines,
                    pipeline_tool_calls=pipeline_tool_calls, filenames=filenames)
        except Exception as exc:
            activity_log.fire(agent="orchestrator", stage="turn", direction="error", summary=str(exc)[:300], ok=False,
                              error=str(exc)[:300], latency_ms=(time.perf_counter() - t0) * 1000)
            raise
        answer = str((result or {}).get("answer") or "")
        activity_log.fire(agent="orchestrator", stage="turn", direction="output", summary=answer[:300],
                          payload={"answer": answer, "tool_calls": list((result or {}).get("tool_calls") or []), "mode": "rest",
                                   "route": ((result or {}).get("route_metadata") or {}).get("intent")},
                          ok=bool((result or {}).get("success", True)), error=(result or {}).get("error"),
                          latency_ms=(time.perf_counter() - t0) * 1000)
        return result

    async def _run_stateful_inner(
        self,
        user_message: str,
        session_id: str,
        extra_context: str | None = None,
        preferred_engine: Phase2AgentId | None = None,
        detected_engines: list[str] | None = None,
        pipeline_tool_calls: list[dict[str, Any]] | None = None,
        filenames: list[str] | None = None,
    ) -> dict[str, Any]:
        """
        Run the orchestrator with a persistent thread (HITL-capable).

        Uses session_id as the LangGraph thread_id so the graph state
        is saved to the Postgres checkpointer after each step.  If a
        tool calls interrupt(), this returns with interrupted=True and
        the interrupt_payload for human review.

        When preferred_engine / extracted-content resolution selects a
        Phase 2 engine (compliance | contract_performance | energy_intelligence),
        only that engine's tools are invoked — not the full ALL_TOOLS set.

        Call resume() with the same session_id to continue.
        """
        set_session_context(session_id)
        await self._set_turn_scope(session_id, user_message)
        record_conversation_turn(session_id, "user", user_message)
        await chat_threads.record_question(session_id, user_message)
        session_state = get_session_state(session_id)
        # Instruction rewrites an admin approved in the skill lab (services/skill_overlays.py).
        await skill_overlays.refresh()
        msg_l = " ".join((user_message or "").strip().lower().split())
        # A support session asks how to USE Hoistra and carries the guide that answers it: the
        # general loop takes it, past every shortcut keyed on the question's words - the
        # migration chooser, the work-order prompt, the UDR gates, the compliance preflight and
        # the second classifier each answered "how do I ..." as a request to do it (8 Oct 2026).
        support = is_support_session(extra_context)
        route_intent = ROUTE_GENERAL if support else resolve_route_intent(msg_l, session_state, extra_context)
        if not support and self._offers_migration_choice(user_message, extra_context, session_state):
            trace.on_plan(planner.one_step_plan("clarify", "migration request names no method", source="router"), source="router")
            return attach_route_to_result(
                {"session_id": session_id, "answer": CHOOSER_REPLY, "tool_calls": [], "success": True, "error": None,
                 "interrupted": False, "interrupt_payload": None, "choices": MIGRATION_CHOICES},
                session_id, intent=ROUTE_GENERAL, domain="migration",
            )

        # Content-based Phase 2 engine selection (Feature A/B/C).
        # Skip when the turn is clearly UDR/Fiix/WO — those stay on the core agent.
        core_routes = {
            ROUTE_UDR_INGEST,
            ROUTE_UDR_MAP,
            ROUTE_FIIX_SYNC,
            ROUTE_WO_INTAKE,
            ROUTE_WO_CLARIFY,
        }
        engine = None if support else preferred_engine
        # The request may name an engine outright. That is not a way round the caller's pages:
        # nothing runs and no register is read (agents/page_access.py).
        _outside_pages = page_access.refusal(engine) if engine else None
        if _outside_pages:
            trace.on_plan(planner.one_step_plan("clarify", _outside_pages, source="router"), source="router")
            return attach_route_to_result(
                {"session_id": session_id, "answer": _outside_pages, "tool_calls": [], "success": True,
                 "error": None, "interrupted": False, "interrupt_payload": None},
                session_id, intent=ROUTE_GENERAL, domain="orchestrator",
            )
        routing_note: str | None = None
        if route_intent in core_routes:
            # Every turn records its plan (12 Nov 2026): a keyword route skips the router and the
            # planner, and reached the traces with nothing saying why it went where it went.
            trace.on_plan(planner.one_step_plan(
                "orchestrator loop", f"a {route_intent} request: handled by the orchestrator's own loop",
                source="keyword"), source="keyword")
        # A new turn opens the catalogue again before anything decides otherwise: a keyword
        # route or a preferred engine skips select_agent, and a claim from the previous turn
        # on this task must not outlive the turn that made it.
        _turn_page_engines.set(frozenset())
        _turn_catalogue_via_task.set(False)
        chat_memories.turn_recall.set("")
        _turn_bar_scope.set(_bar_scope_of(extra_context))
        if engine is None and route_intent not in core_routes:
            step = await self._conversation_step(session_id, user_message, extra_context, session_state)
            user_message, extra_context = step["message"], step["context"]
            msg_l = " ".join((user_message or "").strip().lower().split())
            if step["kind"] == "choose":
                return self._domain_choice(session_id, user_message, session_state)
            if step["kind"] == "continue":
                routing = {"agent": None, "also": [], "source": "conversation",
                           "reason": "the previous answer asked for this; continuing that conversation"}
            else:
                routing = await select_agent(user_message, step["router_context"])
                step = self._promote_followup(step, routing)
                extra_context = step["context"]
            # The question belongs to a module this space does not have. Nothing runs and no
            # register is read: the point of a space is that its data is its own (spaces.py).
            _outside = (routing or {}).get("out_of_module")
            if _outside:
                trace.on_plan(planner.one_step_plan("clarify", _outside, source="router"), source="router")
                return attach_route_to_result(
                    {"session_id": session_id, "answer": _outside, "tool_calls": [], "success": True,
                     "error": None, "interrupted": False, "interrupt_payload": None},
                    session_id, intent=ROUTE_GENERAL, domain="orchestrator",
                )
            ask_how, ask_what = self._ask_back(step["kind"], routing, user_message)
            if ask_how == "cards":
                return self._domain_choice(session_id, user_message, session_state, ask_what)
            if ask_how == "text":
                trace.on_plan(planner.one_step_plan("clarify", routing.get("reason"), source="router"), source="router")
                return attach_route_to_result(
                    {"session_id": session_id, "answer": ask_what, "tool_calls": [], "success": True, "error": None,
                     "interrupted": False, "interrupt_payload": None},
                    session_id, intent=ROUTE_GENERAL, domain="orchestrator",
                )
            if step["kind"] == "followup" and routing.get("clarify"):
                routing = dict(self._CONTINUE)
            engine, routing_note = await self._choose_engine(
                routing, msg_l, user_message=user_message, support=support)
            # A question that needs decomposition is planned, run step by step and verified,
            # exactly as the streaming path does it. The Skill lab replays recorded questions
            # through here (agents/skill_lab.py), and a replay that skips the planner judges a
            # different run from the one it is replaying; a scheduled question got no plan at
            # all, so it reached Hoist Traces with nothing saying why it went where it went
            # (30 Oct 2026, item 5).
            if not support and planner.needs_plan(user_message, routing):
                plan, why = await planner.make_plan(
                    user_message, context=self._plan_context(step, extra_context),
                    tools=self._planner_tools(), llm=self._planner_llm, schemas=self._planner_schemas())
                if plan is not None:
                    trace.on_plan(plan, source="planner")
                    return await self._run_planned_turn(
                        session_id, user_message, plan, previous=step.get("previous_answer"))
                trace.on_plan(None, source="planner", rejected=why)
            trace.on_plan(planner.one_step_plan(engine or "orchestrator loop",
                                                routing.get("reason") if routing else None,
                                                source=(routing or {}).get("source") or "router"), source="router")
        if engine is not None and route_intent not in core_routes:
            # Any compliance data question is answered from the WHOLE portfolio: the shortcut
            # fetches every building certificate + vendor accreditation (all columns) and lets the
            # LLM summarise them for the specific question. The plain phase2 engine tends to filter
            # the list to a single status/level and drop the rest; the shortcut never does.
            if engine == "compliance" and (
                self._is_compliance_posture_query(msg_l)
                or self._is_compliance_forgery_query(msg_l)
                or self._is_compliance_both_scope_status_query(msg_l)
                or self._is_compliance_data_question(msg_l)
            ):
                posture = await self._maybe_compliance_posture_shortcut(
                    user_message, session_id
                )
                if posture is not None:
                    return attach_route_to_result(
                        posture,
                        session_id,
                        intent="phase2_engine",
                        domain="compliance",
                    )
            return await self._invoke_phase2_engine(
                engine=engine,
                user_message=user_message,
                session_id=session_id,
                extra_context=extra_context,
            )

        if support:
            input_ = await self._build_stateful_input(
                session_id, user_message, self._with_routing_note(extra_context, routing_note)
            )
            log.info("orchestrator.run_stateful.start", session_id=session_id, support=True)
            return await self._invoke(input_, session_id, session_id, routing_note=routing_note)

        wo_clarification_confirmed = False
        asks_udr_run = route_intent == ROUTE_UDR_MAP or (
            route_intent == ROUTE_UDR_INGEST and "run" in msg_l
        )
        if asks_udr_run and not workspace_has_ingestion(session_state):
            return attach_route_to_result(
                {
                    "session_id": session_id,
                    "answer": (
                        "No data is ingested yet for this workspace. Upload CSV/Excel/PDF/Word/image "
                        "files, or connect Fiix (collect subdomain + API keys, then start_fiix_schema_mapping "
                        "or start_fiix_ingestion), then I can run UDR mapping and hierarchy."
                    ),
                    "tool_calls": [],
                    "success": True,
                    "error": None,
                    "interrupted": False,
                    "interrupt_payload": None,
                },
                session_id,
                intent=ROUTE_UDR_INGEST,
                domain="udr",
                next_step_prompt="Upload files or complete Fiix schema mapping / sync, then ask to run mapping and hierarchy.",
            )

        if asks_udr_run and workspace_has_ingestion(session_state):
            unstructured_only = session_state.get("ingestion_mode") == "unstructured"
            if (
                not unstructured_only
                and session_state.get("mapping_status") != "complete"
            ):
                return attach_route_to_result(
                    {
                        "session_id": session_id,
                        "answer": (
                            "Files are ingested. Next, run schema mapping on your structured data "
                            "(migration flow), then hierarchy review. Say: run mapping and hierarchy "
                            "or upload CSV/Excel if you have not migrated yet."
                        ),
                        "tool_calls": [],
                        "success": True,
                        "error": None,
                        "interrupted": False,
                        "interrupt_payload": None,
                    },
                    session_id,
                    intent=ROUTE_UDR_MAP,
                    domain="migration",
                    next_step_prompt="Complete field mapping and hierarchy gates via migration tools.",
                )
        if bool(session_state.get("pending_wo_clarification")):
            if self._is_affirmative_message(msg_l):
                original = str(session_state.get("pending_wo_text") or user_message).strip()
                session_state["pending_wo_clarification"] = False
                session_state["pending_wo_text"] = ""
                return await self._prepare_from_implicit_work_request(
                    session_id=session_id,
                    original_request=original,
                )
            elif self._is_negative_message(msg_l):
                session_state["pending_wo_clarification"] = False
                session_state["pending_wo_text"] = ""
                return attach_route_to_result(
                    {
                        "session_id": session_id,
                        "answer": (
                            "Understood. I will not create a work order from that request. "
                            "Tell me what you want to do next."
                        ),
                        "tool_calls": [],
                        "success": True,
                        "error": None,
                        "interrupted": False,
                        "interrupt_payload": None,
                    },
                    session_id,
                    intent=ROUTE_GENERAL,
                    domain="meta",
                )

        wo_band = work_request_confidence_band(msg_l)
        if (not wo_clarification_confirmed) and wo_band in ("high", "medium"):
            session_state["pending_wo_clarification"] = True
            session_state["pending_wo_text"] = user_message
            prompt = (
                "This looks like a work request (high confidence). "
                "Should I plan and create a work order?"
                if wo_band == "high"
                else "This may be a work request. Should I create and plan a work order from your message?"
            )
            return attach_route_to_result(
                {
                    "session_id": session_id,
                    "answer": prompt,
                    "tool_calls": [],
                    "success": True,
                    "error": None,
                    "interrupted": False,
                    "interrupt_payload": None,
                },
                session_id,
                intent=ROUTE_WO_CLARIFY,
                domain="wo_engine",
                next_step_prompt="Reply yes to proceed with prepare_intelligent_work_order, or no to cancel.",
            )
        if (not wo_clarification_confirmed) and wo_band == "low" and self._looks_like_work_request_without_wo_keyword(msg_l):
            return attach_route_to_result(
                {
                    "session_id": session_id,
                    "answer": (
                        "I am not sure if this is a work request, a document question, or a data query. "
                        "Please clarify: create a work order, search documents, or query the register?"
                    ),
                    "tool_calls": [],
                    "success": True,
                    "error": None,
                    "interrupted": False,
                    "interrupt_payload": None,
                },
                session_id,
                intent=ROUTE_GENERAL,
                domain="meta",
            )

        shortcut = await self._stateful_preflight_shortcut(
            user_message, session_id, session_state, route_intent, msg_l
        )
        if shortcut is not None:
            log.info("orchestrator.run_stateful.shortcut", session_id=session_id)
            if not shortcut.get("route_metadata"):
                return attach_route_to_result(shortcut, session_id)
            return shortcut

        input_ = await self._build_stateful_input(
            session_id, user_message, self._with_routing_note(extra_context, routing_note)
        )
        log.info("orchestrator.run_stateful.start", session_id=session_id,
                 router_hint_carried=bool(routing_note))
        return await self._invoke(input_, session_id, session_id, routing_note=routing_note)

    @staticmethod
    def _looks_like_work_request_without_wo_keyword(msg_l: str) -> bool:
        if "work order" in msg_l or "wo-" in msg_l:
            return False
        issue_terms = (
            "leak",
            "broken",
            "not working",
            "malfunction",
            "repair",
            "urgent",
            "hvac",
            "chiller",
            "pump",
            "generator",
            "elevator",
            "inspection finding",
            "alarm",
            "fault",
            "failure",
            "trip",
            "down",
            "overheat",
            "smell",
            "water",
            "temperature",
            "pressure",
        )
        intent_verbs = (
            "fix",
            "repair",
            "replace",
            "check",
            "inspect",
            "service",
            "resolve",
            "attend",
        )
        infra_terms = (
            "ahu",
            "hvac",
            "chiller",
            "pump",
            "generator",
            "elevator",
            "ac",
            "air handling",
            "boiler",
            "motor",
            "fan",
            "valve",
        )
        has_issue = any(t in msg_l for t in issue_terms)
        has_intent = any(v in msg_l for v in intent_verbs)
        has_asset_hint = any(a in msg_l for a in infra_terms)
        return has_issue or (has_intent and has_asset_hint)

    async def resume(
        self,
        session_id: str,
        decision: dict[str, Any],
    ) -> dict[str, Any]:
        """
        Resume an interrupted stateful workflow with a human decision.

        Args:
            session_id: The session_id used in the original run_stateful() call.
            decision:   The human's answer to the interrupt payload.
                        For mapping_approval:   {"approved": bool, "corrections": dict}
                        For rollback_confirmation: {"confirmed": bool}

        Returns the same response shape as run_stateful().
        """
        if not self._has_hitl:
            return {
                "session_id": session_id,
                "answer": "",
                "tool_calls": [],
                "success": False,
                "error": "HITL is not enabled — no checkpointer configured",
                "interrupted": False,
                "interrupt_payload": None,
            }

        log.info("orchestrator.resume", session_id=session_id, decision_keys=list(decision.keys()))
        return await self._invoke(Command(resume=decision), session_id, session_id)

    async def stream(
        self,
        user_message: str,
        session_id: str | None = None,
        extra_context: str | None = None,
    ) -> AsyncGenerator[dict[str, Any], None]:
        """The chat's turn (_stream_turn), with its finished answer laid out for the chat.

        Every route ends in one workflow_completed event, sent the moment the turn has recorded its
        answer. An answer that has no layout of its own (the engines', the planner's, the
        compliance summary's Markdown) is then laid out by the model as an OpenUI view
        (agents/answer_presenter.py) and sent after it as one `answer_view` event:
        {session_id, view: {v, lang, tail?} | None, cost: <the turn's cost> | None}. view is None
        when the layout was not sent (no model, too slow, not faithful): the chat keeps drawing the
        answer as it has it. The answer itself is never held back for the layout or changed by it,
        so a slow layout, a Stop or a dropped socket during it costs only the layout (27 Oct 2026:
        the answer waited up to 40 s, and a Stop in that wait discarded it). The view is stored on
        the turn, so a reopened chat draws it the same way. The layout's model call is part of what
        the turn cost: the pipeline panel's cost, written before it, is brought up to date, live
        through `cost` and in the stored thread."""
        pending: dict[str, Any] | None = None
        turn = self._stream_turn(user_message, session_id, extra_context)
        try:
            async for event in turn:
                if (isinstance(event, dict) and event.get("type") == "workflow_completed"
                        and answer_presenter.wanted(event.get("answer"), event.get("tool_calls"), choices=event.get("choices"))):
                    pending = event
                yield event
        finally:
            await turn.aclose()
        if pending is None:
            return
        sid = pending.get("session_id") or session_id
        yield {"type": "reasoning", "label": "Layout", "domain": "orchestrator",
               "text": "Laying the answer out for the chat.", "session_id": sid}
        view = await answer_presenter.present(user_message, str(pending.get("answer") or ""), self._planner_llm)
        _calls, cost = self._with_turn_cost(list(pending.get("tool_calls") or []))
        if sid and (view is not None or cost is not None):
            await chat_threads.record_view(sid, view, cost, answer=str(pending.get("answer") or ""))
        yield {"type": "answer_view", "session_id": sid, "view": view, "cost": cost}

    @classmethod
    def _with_turn_cost(cls, tool_calls: list[Any]) -> tuple[list[Any], dict[str, Any] | None]:
        """The turn's pipeline panels with the cost as it stands now, and that cost (None when the
        turn keeps no ledger or no panel carries a cost)."""
        ledger = llm_cost.current()
        if ledger is None:
            return tool_calls, None
        cost: dict[str, Any] | None = None
        out: list[Any] = []
        for t in tool_calls:
            if (isinstance(t, dict) and t.get("tool") == cls.PIPELINE_PANEL_TOOL
                    and isinstance(t.get("output"), dict) and isinstance(t["output"].get("cost"), dict)):
                cost = cost or ledger.summary()
                t = {**t, "output": {**t["output"], "cost": cost}}
            out.append(t)
        return out, cost

    async def _stream_turn(
        self,
        user_message: str,
        session_id: str | None = None,
        extra_context: str | None = None,
        chat: bool = True,
    ) -> AsyncGenerator[dict[str, Any], None]:
        """
        Stream workflow events as typed dicts for WebSocket delivery.

        Yields event dicts with `type` in:
          tool_started       — a tool call is beginning
          tool_completed     — a tool call finished
          agent_switch       — the active domain changed between consecutive tools
          gate_interrupt     — a HITL interrupt() fired (map_fields or rollback)
          workflow_completed — the agent returned its final answer
          error              — an unexpected exception occurred

        Uses session_id as LangGraph thread_id (same as run_stateful) so checkpoint
        history accumulates. Session conversation_turns backstop when HITL is off.
        """
        # The chat's turn: its answer is written in OpenUI (agents/openui_view.py). REST callers
        # (report cards, /run, the Skill lab) read `answer` as text and are not taught the format;
        # they run this same turn with chat=False (run_question, 2 Nov 2026).
        openui_view.CHAT_TURN.set(chat)
        sid = session_id or str(uuid.uuid4())
        await self._set_turn_scope(sid, user_message)
        thread_id = sid
        config = self._config(thread_id)
        activity_log.set_current_session(sid, thread_id)
        activity_log.ensure_turn()
        _stream_t0 = time.perf_counter()
        activity_log.fire(
            agent="orchestrator", stage="turn", direction="input", summary=user_message[:300],
            payload={"message": user_message, "extra_context": extra_context, "mode": "stream"},
        )
        set_session_context(sid)
        record_conversation_turn(sid, "user", user_message)
        await chat_threads.record_question(sid, user_message)

        session_state = get_session_state(sid)
        # Instruction rewrites an admin approved in the skill lab (services/skill_overlays.py).
        await skill_overlays.refresh()
        msg_l = " ".join((user_message or "").strip().lower().split())
        # Support goes to the general loop and its guide, past every shortcut (run_stateful).
        support = is_support_session(extra_context)
        route_intent = ROUTE_GENERAL if support else resolve_route_intent(msg_l, session_state, extra_context)
        if not support and self._offers_migration_choice(user_message, extra_context, session_state):
            trace.on_plan(planner.one_step_plan("clarify", "migration request names no method", source="router"), source="router")
            yield {"type": "reasoning", "label": "Domain routing", "domain": "migration",
                   "text": "A request to migrate that names no method -> offering CSV/Excel, documents or a direct database connection."}
            result = {"session_id": sid, "answer": CHOOSER_REPLY, "tool_calls": [], "success": True, "error": None,
                      "interrupted": False, "interrupt_payload": None, "choices": MIGRATION_CHOICES}
            attach_route_to_result(result, sid, intent=ROUTE_GENERAL, domain="migration")
            await self._close_streamed_turn(sid, result, _stream_t0)
            yield workflow_stream_completion_payload(sid, answer=CHOOSER_REPLY, tool_calls=[], choices=MIGRATION_CHOICES)
            return

        # Chain-of-thought step: surface the orchestrator's intent classification so the
        # activity log's Section 2 shows the reasoning, not just the tool calls (CoA).
        _route_reason = {
            ROUTE_UDR_MAP: ("udr", "Classified as UDR mapping — run schema/field mapping over the ingested data."),
            ROUTE_UDR_INGEST: ("udr", "Classified as UDR ingestion — register and prepare source data."),
            ROUTE_WO_INTAKE: ("wo_engine", "Classified as work-order intake — create/triage a maintenance work order."),
            ROUTE_WO_CLARIFY: ("wo_engine", "Implicit maintenance request — confirm intent before creating a work order."),
            ROUTE_FIIX_SYNC: ("fiix", "Classified as Fiix sync — connect/map the live Fiix CMMS."),
            ROUTE_GENERAL: ("meta", "General query — decompose and route to the best-fit tools."),
        }
        _r_domain, _r_text = _route_reason.get(route_intent, ("meta", "Decompose the request and route to the best-fit tools."))
        yield {
            "type": "reasoning",
            "label": "Query understanding",
            "text": _r_text,
            "domain": _r_domain,
        }

        # Run the preflight shortcuts as a task so a compliance analysis can paint zone by
        # zone WHILE the model writes, rather than all at once when it finishes. Non-compliance
        # shortcuts never push a zone, so they simply run to completion as before.
        zone_queue: asyncio.Queue[tuple[str, Any]] = asyncio.Queue()
        streamed_zones: set[str] = set()

        async def _push_zone(key: str, value: Any) -> None:
            await zone_queue.put((key, value))

        preflight = asyncio.create_task(
            asyncio.sleep(0, result=None) if support else self._stateful_preflight_shortcut(
                user_message, sid, session_state, route_intent, msg_l, on_zone=_push_zone
            )
        )
        while True:
            pending_get = asyncio.create_task(zone_queue.get())
            done, _ = await asyncio.wait(
                {preflight, pending_get}, return_when=asyncio.FIRST_COMPLETED
            )
            if pending_get in done:
                zone_key, zone_value = pending_get.result()
                streamed_zones.add(zone_key)
                yield self._compliance_zone_event(zone_key, zone_value)
                continue
            pending_get.cancel()
            break
        shortcut = await preflight
        while not zone_queue.empty():  # anything that closed as the model finished
            zone_key, zone_value = zone_queue.get_nowait()
            streamed_zones.add(zone_key)
            yield self._compliance_zone_event(zone_key, zone_value)
        if shortcut is not None:
            if not shortcut.get("route_metadata"):
                shortcut = attach_route_to_result(shortcut, sid)
            # A compliance turn carries a typed analysis — stream it zone by zone so the
            # narrative and KPI strip paint before the action cards are ready.
            has_analysis = any(
                tc.get("tool") == "compliance_response"
                for tc in (shortcut.get("tool_calls") or [])
            )
            # The compliance shortcut is the orchestrator's own analyst over the register; every
            # other shortcut is text built in code from records (agents/final_answer.py).
            shortcut.setdefault("answer_source", "compliance_analyst" if has_analysis else "deterministic")
            if has_analysis:
                if shortcut.get("plan_reason") and self._PLAN_ZONE not in streamed_zones:
                    yield {
                        "type": "reasoning",
                        "label": "Plan",
                        "text": str(shortcut["plan_reason"]),
                        "domain": "compliance",
                    }
                async for ev in self._stream_compliance_progressive(
                    shortcut, sid, streamed_zones
                ):
                    yield ev
                await self._close_streamed_turn(sid, shortcut, _stream_t0)
                return
            async for ev in self._stream_shortcut_events(shortcut, sid):
                yield ev
            await self._close_streamed_turn(sid, shortcut, _stream_t0)
            return

        # Phase 2 engine routing — mirror run_stateful so the STREAMING UI path also honours the
        # intent-keyword table (compliance / contract_performance / energy_intelligence). Without
        # this the streaming agent is handed ALL tools and can mis-pick a wrong-domain tool
        # (e.g. the WO dashboard for a "compliance status" query, then wrongly ask for Fiix).
        phase2_core_routes = {
            ROUTE_UDR_INGEST,
            ROUTE_UDR_MAP,
            ROUTE_FIIX_SYNC,
            ROUTE_WO_INTAKE,
            ROUTE_WO_CLARIFY,
        }
        routing_note: str | None = None
        # A new turn opens the catalogue again before anything decides otherwise: a keyword
        # route or a preferred engine skips select_agent, and a claim from the previous turn
        # on this task must not outlive the turn that made it.
        _turn_page_engines.set(frozenset())
        _turn_catalogue_via_task.set(False)
        chat_memories.turn_recall.set("")
        _turn_previous.set(None)
        _turn_bar_scope.set(_bar_scope_of(extra_context))
        if route_intent in phase2_core_routes:
            # Every turn records its plan (see run_stateful).
            trace.on_plan(planner.one_step_plan(
                "orchestrator loop", f"a {route_intent} request: handled by the orchestrator's own loop",
                source="keyword"), source="keyword")
        if route_intent not in phase2_core_routes:
            # A reading model routes first; the keyword tables are its fallback. The order
            # used to be the reverse, and "what must a contractor hold" matched both the
            # contract and compliance keyword lists at once — a tie-break sent a statutory
            # question to the contract agent while the model that could read the sentence
            # was never asked.
            llm_cost.begin_turn(sid)
            step = await self._conversation_step(sid, user_message, extra_context, session_state)
            user_message, extra_context = step["message"], step["context"]
            _turn_previous.set(step.get("previous_answer") or None)
            msg_l = " ".join((user_message or "").strip().lower().split())
            if step["kind"] == "rewritten":
                yield {"type": "reasoning", "label": "Domain routing", "domain": "orchestrator",
                       "text": "Your choice answers the earlier question → " + user_message}
            if step["kind"] == "continue":
                yield {"type": "reasoning", "label": "Conversation", "domain": "orchestrator",
                       "text": "The previous answer asked you for this → continuing that conversation, not routing a new question."}
                routing = {"agent": None, "also": [], "source": "conversation",
                           "reason": "the previous answer asked for this; continuing that conversation"}
            elif step["kind"] == "choose":
                routing = {"clarify": True, "reason": None}
            else:
                routing = await select_agent(user_message, step["router_context"])
                step = self._promote_followup(step, routing)
                extra_context = step["context"]
                _turn_previous.set(step.get("previous_answer") or None)
            # The question belongs to a module this space does not have. Nothing runs and no
            # register is read: the point of a space is that its data is its own (spaces.py).
            _outside = (routing or {}).get("out_of_module")
            if _outside:
                trace.on_plan(planner.one_step_plan("clarify", _outside, source="router"), source="router")
                yield {"type": "reasoning", "label": "Domain routing", "domain": "orchestrator",
                       "text": "Read the question -> it needs "
                               + str((routing or {}).get("wanted") or "another module")
                               + ", which this space does not have. Nothing was read."}
                result = {"session_id": sid, "answer": _outside, "tool_calls": [], "success": True,
                          "error": None, "interrupted": False, "interrupt_payload": None}
                attach_route_to_result(result, sid, intent=ROUTE_GENERAL, domain="orchestrator")
                await self._close_streamed_turn(sid, result, _stream_t0)
                yield workflow_stream_completion_payload(sid, answer=_outside, tool_calls=[])
                return
            ask_how, ask_what = self._ask_back(step["kind"], routing, user_message)
            if ask_how == "text":
                # The question names its area but reads more than one way: the router's own
                # one-line question, before any register is read.
                trace.on_plan(planner.one_step_plan("clarify", routing.get("reason"), source="router"), source="router")
                yield {"type": "reasoning", "label": "Domain routing", "domain": "orchestrator",
                       "text": "Read the question → it can be taken more than one way (" + str(routing.get("reason") or "")
                               + "). Asking before reading any register."}
                result = {"session_id": sid, "answer": ask_what, "tool_calls": [], "success": True, "error": None,
                          "interrupted": False, "interrupt_payload": None}
                attach_route_to_result(result, sid, intent=ROUTE_GENERAL, domain="orchestrator")
                await self._close_streamed_turn(sid, result, _stream_t0)
                yield workflow_stream_completion_payload(sid, answer=ask_what, tool_calls=[])
                return
            if step["kind"] == "followup" and routing.get("clarify"):
                yield {"type": "reasoning", "label": "Conversation", "domain": "orchestrator",
                       "text": "A follow-up to the previous answer → the orchestrator answers it with the conversation, not by asking back."}
                routing = dict(self._CONTINUE)
            if ask_how == "cards":
                # A general question, or one the router could not place: ask which area, with the
                # six areas as option cards, before any register is read.
                result = self._domain_choice(sid, user_message, session_state, ask_what)
                yield {"type": "reasoning", "label": "Domain routing", "domain": "orchestrator",
                       "text": "Read the question → it does not say which area it is about"
                               + (" (" + str(routing.get("reason")) + ")" if routing.get("reason") else "")
                               + ". Asking which area before reading any register."}
                await self._close_streamed_turn(sid, result, _stream_t0)
                yield workflow_stream_completion_payload(sid, answer=result["answer"], tool_calls=[],
                                                         choices=result.get("choices"))
                return
            phase2_engine, routing_note = await self._choose_engine(
                routing, msg_l, user_message=user_message, support=support)
            # A question that needs decomposition is planned, run step by step and verified
            # (agents/planner.py); a single-engine question keeps the direct path but records
            # the one-step plan, so every run says why it went where it went.
            if not support and planner.needs_plan(user_message, routing):
                plan_ctx = self._plan_context(step, extra_context)
                plan, why = await planner.make_plan(user_message, context=plan_ctx, tools=self._planner_tools(), llm=self._planner_llm, schemas=self._planner_schemas())
                if plan is not None:
                    trace.on_plan(plan, source="planner")
                    async for ev in self._stream_planned_turn(sid, user_message, plan, _stream_t0,
                                                              previous=step.get("previous_answer")):
                        yield ev
                    return
                trace.on_plan(None, source="planner", rejected=why)
                yield {"type": "reasoning", "label": "Plan", "text": "No valid plan (" + str(why) + "); answering by direct routing instead.",
                       "domain": "orchestrator"}
            trace.on_plan(planner.one_step_plan(phase2_engine or "orchestrator loop", routing.get("reason") if routing else None,
                                                source=(routing or {}).get("source") or "router"), source="router")
            if phase2_engine is not None:
                yield {
                    "type": "reasoning",
                    "label": "Domain routing",
                    "text": (
                        f"{'Read the question' if routing.get('source') == 'llm' else 'Matched intent keywords'}"
                        f" → {phase2_engine} engine"
                        # The router's reason is usually a sentence with its own full stop;
                        # strip it, or the note reads "lifecycle data.. Answering".
                        + (f" — {str(routing.get('reason')).rstrip(' .')}" if routing.get("reason") else "")
                        + ". Answering with its tools only (live from plenum_cafm, not Fiix)."
                    ),
                    "domain": phase2_engine,
                }
                # Run the engine as a task and forward whatever it pushes — tool calls as the
                # agent makes them, pipeline steps, answer zones as the analyst closes them —
                # so the UI paints while the turn runs instead of after a minute of silence.
                engine_task = asyncio.create_task(
                    self._invoke_phase2_engine(
                        engine=phase2_engine,
                        user_message=user_message,
                        session_id=sid,
                        extra_context=extra_context,
                        on_zone=_push_zone,
                    )
                )
                meta_keys = {self._EVENT_ZONE, self._STEP_ZONE, self._PLAN_ZONE}
                while True:
                    pending_get = asyncio.create_task(zone_queue.get())
                    done, _ = await asyncio.wait(
                        {engine_task, pending_get}, return_when=asyncio.FIRST_COMPLETED
                    )
                    if pending_get in done:
                        zone_key, zone_value = pending_get.result()
                        if zone_key not in meta_keys:
                            streamed_zones.add(zone_key)
                        yield self._compliance_zone_event(zone_key, zone_value)
                        continue
                    pending_get.cancel()
                    break
                phase2_result = await engine_task
                while not zone_queue.empty():
                    zone_key, zone_value = zone_queue.get_nowait()
                    if zone_key not in meta_keys:
                        streamed_zones.add(zone_key)
                    yield self._compliance_zone_event(zone_key, zone_value)
                if not phase2_result.get("route_metadata"):
                    phase2_result = attach_route_to_result(phase2_result, sid)
                # Tool events already went out live; only zones the analyst never streamed
                # (or that a revision replaced) and the completion payload remain.
                analysis = next(
                    (
                        tc.get("output")
                        for tc in (phase2_result.get("tool_calls") or [])
                        if tc.get("tool") == "compliance_response"
                    ),
                    None,
                )
                if isinstance(analysis, dict):
                    # The stream carried the analyst's raw output; the payload carries the
                    # validated version (sections normalised, ids re-tagged, unknown certs
                    # dropped). Re-emit every zone from the final so the last value the page
                    # holds for each key is the one that shipped.
                    for key in self._ZONE_KEYS:
                        yield self._compliance_zone_event(key, analysis.get(key) if key in analysis else ("" if key == "narrative" else []))
                log.info("orchestrator.stream.phase2_live", session_id=sid, engine=phase2_engine)
                await self._close_streamed_turn(sid, phase2_result, _stream_t0)
                yield workflow_stream_completion_payload(
                    sid,
                    answer=str(phase2_result.get("answer") or ""),
                    tool_calls=list(phase2_result.get("tool_calls") or []),
                )
                return

        if routing_note:
            # The router chose a sub-agent the orchestrator cannot short-circuit to (wo_engine,
            # udr, doc_rag, migration). Say so on the panel as the engines do, and carry the
            # decision into the general agent's turn so it delegates there instead of starting
            # cold and re-routing "statutory" into compliance.
            routed_agent = str(routing_note.split("`")[1]) if "`" in routing_note else "sub-agent"
            yield {
                "type": "reasoning",
                "label": "Domain routing",
                "text": (
                    f"Read the question → {routed_agent} sub-agent"
                    + (f" — {routing.get('reason')}" if routing.get("reason") else "")
                    + ". The orchestrator delegates there first."
                ),
                "domain": routed_agent,
            }
        input_ = await self._build_stateful_input(
            sid, user_message, self._with_routing_note(extra_context, routing_note)
        )

        last_domain: str | None = None
        final_answer = ""
        streamed_tool_calls: list[dict[str, Any]] = []
        log.info("orchestrator.stream.start", session_id=sid, message_len=len(user_message))

        try:
            async for event in self._agent_for_caller().astream_events(input_, config, version="v2"):
                kind = event["event"]

                if kind == "on_tool_start":
                    tool_name = event.get("name", "")
                    domain = _TOOL_DOMAIN.get(tool_name, "unknown")
                    tool_input = event.get("data", {}).get("input", {})

                    if last_domain is not None and domain != last_domain:
                        yield {
                            "type": "agent_switch",
                            "from_domain": last_domain,
                            "to_domain": domain,
                        }
                    last_domain = domain

                    activity_log.fire(
                        agent=f"tool:{domain}", stage="tool", direction="input",
                        summary=tool_name, payload={"tool": tool_name, "input": tool_input,
                                                    "run_id": str(event.get("run_id") or "")},
                    )
                    yield {
                        "type": "tool_started",
                        "tool": tool_name,
                        "domain": domain,
                        "input": tool_input,
                    }

                elif kind == "on_tool_end":
                    tool_name = event.get("name", "")
                    domain = _TOOL_DOMAIN.get(tool_name, "unknown")
                    raw_out = event.get("data", {}).get("output")
                    output = getattr(raw_out, "content", raw_out)
                    if domain == "wo_engine":
                        from .wo_engine_agent import capture_work_order_from_tool_output

                        capture_work_order_from_tool_output(sid, output)

                    streamed_tool_calls.append(
                        {
                            "tool": tool_name,
                            "input": event.get("data", {}).get("input", {}),
                            "output": output,
                        }
                    )
                    activity_log.fire(
                        agent=f"tool:{domain}", stage="tool", direction="output",
                        summary=tool_name, payload={"tool": tool_name, "output": output,
                                                    "run_id": str(event.get("run_id") or "")},
                    )
                    yield {
                        "type": "tool_completed",
                        "tool": tool_name,
                        "domain": domain,
                        "output": output,
                    }

                elif kind == "on_custom_event":
                    # Per-node Processing-Log steps dispatched from inside long-running tools
                    # (e.g. run_migration), so Activity Log Section 2 streams node-by-node.
                    if event.get("name") == "processing_step":
                        yield {"type": "processing_step", **(event.get("data") or {})}

                elif kind == "on_chat_model_start":
                    # The general loop's model calls are in no activity row; the trace keeps them.
                    _msgs = ((event.get("data") or {}).get("input") or {}).get("messages") or []
                    _flat = [m for grp in _msgs for m in (grp if isinstance(grp, list) else [grp])]
                    _last = next((m for m in reversed(_flat) if getattr(m, "type", "") == "human"), None)
                    trace.on_model_start(str(event.get("run_id") or ""),
                                         (event.get("metadata") or {}).get("ls_model_name"),
                                         len(event.get("parent_ids") or []),
                                         {"messages": len(_flat),
                                          "last_human_message": getattr(_last, "content", None) if _last is not None else None,
                                          "tool_results_since_last_human": sum(1 for m in _flat if getattr(m, "type", "") == "tool")})

                elif kind == "on_chat_model_stream":
                    # The orchestrator's own words as it writes them. Only the top-level model
                    # run: a sub-agent a `task` call spawned inherits this run as its parent
                    # and its model runs surface here too, nested deeper — its drafts are not
                    # this answer. The interface shows deltas as a draft the final replaces.
                    # Once the loop has read records, what it writes is the draft the final
                    # answer step works from (Workstream A1, 11 Nov 2026), so it stops painting.
                    # Depth does not tell a tool's inner model run (answer_from_records planning
                    # its query) from this loop's own; the event's metadata does (26 Nov 2026),
                    # so it goes to the filter with the chunk.
                    if len(event.get("parent_ids") or []) <= 2 and not final_step.has_evidence(streamed_tool_calls):
                        delta = answer_delta_event(
                            (event.get("data", {}).get("chunk"), event.get("metadata") or {}),
                            last_domain or "orchestrator",
                        )
                        if delta is not None:
                            yield delta

                elif kind == "on_chat_model_end":
                    output_msg = event.get("data", {}).get("output")
                    trace.on_model_end(str(event.get("run_id") or ""), output_msg)
                    if output_msg and not getattr(output_msg, "tool_calls", None):
                        content = getattr(output_msg, "content", "")
                        if isinstance(content, str) and content:
                            final_answer = content

        except GraphInterrupt as gi:
            payload = gi.args[0] if gi.args else {}
            log.info("orchestrator.stream.gate_interrupt", session_id=sid)
            activity_log.fire(
                agent="orchestrator", stage="turn", direction="output", summary="gate_interrupt",
                payload={"gate_interrupt": payload, "tool_calls": streamed_tool_calls},
                latency_ms=(time.perf_counter() - _stream_t0) * 1000,
            )
            yield {"type": "gate_interrupt", "payload": payload, "session_id": sid}
            return

        except Exception as exc:
            err = friendly_openai_error(exc)
            log.error("orchestrator.stream.error", session_id=sid, error=err, exc_info=True)
            activity_log.fire(
                agent="orchestrator", stage="turn", direction="error", summary=err[:300],
                ok=False, error=err, payload={"tool_calls": streamed_tool_calls},
                latency_ms=(time.perf_counter() - _stream_t0) * 1000,
            )
            # What happened and what to do; the exception's text is logged above (Workstream A3).
            yield {"type": "error", "error": answer_evidence.user_message(exc), "session_id": sid}
            return

        # The loop writes its answer as OpenUI (the chat drew it live from the deltas). From here
        # on `answer` is its Markdown rendition, and the program rides the tool calls as a card.
        final_answer, openui = openui_view.split_answer(final_answer)
        # Workstream A1 (11 Nov 2026): when the loop read records - itself or through a sub-agent's
        # `task` - its last message is a draft; the final answer step writes what the user reads from
        # the tool results. The loop's own layout goes with its draft: the presenter lays out the
        # written answer instead.
        if final_step.has_evidence(streamed_tool_calls):
            yield {"type": "reasoning", "label": "Answer", "domain": "orchestrator", "session_id": sid,
                   "text": "Writing the answer from what the tools returned, then checking every figure against them."}
            deltas: asyncio.Queue[str] = asyncio.Queue()

            async def _delta(text: str) -> None:
                await deltas.put(text)

            writing = asyncio.create_task(self._final_answer(
                user_message, final_answer, streamed_tool_calls, trace.tool_outputs(), on_delta=_delta))
            while not writing.done() or not deltas.empty():
                getter = asyncio.create_task(deltas.get())
                done, _ = await asyncio.wait({writing, getter}, return_when=asyncio.FIRST_COMPLETED)
                if getter in done:
                    yield {"type": "answer_delta", "text": getter.result(), "domain": last_domain or "orchestrator"}
                else:
                    getter.cancel()
            final_answer, _report = await writing
            answer_source = _report["source"]
            openui = None
        else:
            answer_source = "orchestrator_direct"
        if has_udr_tool_calls(streamed_tool_calls):
            # The judge sees what the writer saw (15 Dec 2026). It was given the turn's calls only, so
            # a records sub-agent's own results - the building row behind "25 floors, 10,000 m²" -
            # reached it as the one word `task`; it called those figures unsupported and cut the
            # answer back to a single line. trace.tool_outputs() holds every sub-agent's tool results,
            # the same list the final answer was written from.
            final_answer, _ = await evaluate_udr_response(
                user_message=_with_bar_scope(user_message),
                answer=final_answer,
                tool_calls=[*streamed_tool_calls, *trace.tool_outputs()],
                llm=self._llm,
            )
        final_step.audit(final_answer, streamed_tool_calls, answer_source, where="stream loop")
        log.info("orchestrator.stream.done", session_id=sid)
        activity_log.fire(
            agent="orchestrator", stage="turn", direction="output",
            summary=(final_answer or "")[:300],
            payload={"answer": final_answer, "tool_calls": streamed_tool_calls, "mode": "stream"},
            latency_ms=(time.perf_counter() - _stream_t0) * 1000,
        )
        if routing_note:
            panel = self._general_loop_panel(user_message, streamed_tool_calls)
            if panel:
                streamed_tool_calls = [*streamed_tool_calls, panel]
        streamed_tool_calls = [*streamed_tool_calls, *self._loop_cards(user_message, streamed_tool_calls, final_answer)]
        streamed_tool_calls = openui_view.attach(openui, final_answer, streamed_tool_calls)
        # Recorded after the panel and the cards, so a chat reopened from the server shows the
        # answer as it rendered here.
        if final_answer.strip():
            record_conversation_turn(sid, "assistant", final_answer)
            await chat_threads.record_answer(sid, final_answer, tools=streamed_tool_calls)
        yield workflow_stream_completion_payload(
            sid,
            answer=final_answer,
            tool_calls=streamed_tool_calls,
        )

    async def get_thread_state(self, session_id: str) -> dict[str, Any] | None:
        """
        Return the saved LangGraph state for a thread, or None if not found.
        Used by the /status endpoint to check whether a session is interrupted.
        """
        if not self._has_hitl:
            return None
        config = self._config(session_id)
        try:
            snapshot = await self._agent.aget_state(config)
            if snapshot is None:
                return None
            interrupts = snapshot.tasks  # pending interrupt tasks
            return {
                "session_id": session_id,
                "interrupted": bool(interrupts),
                "interrupt_payload": interrupts[0].interrupts[0].value if interrupts else None,
            }
        except Exception as exc:
            log.warning("orchestrator.get_thread_state.error", session_id=session_id, error=str(exc))
            return None
