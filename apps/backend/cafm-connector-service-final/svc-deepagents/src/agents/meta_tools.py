"""
Meta-capability tools for the DeepAgent orchestrator.

Implements the 4 built-in orchestration capabilities described in the system prompt:
  - write_todos   : explicit step-by-step planning before execution
  - task          : spawn a focused sub-agent scoped to one domain
  - write_file    : offload large datasets out of active context to temp storage
  - read_file     : retrieve previously written temp data
  - memory_set    : store a session-scoped key/value for recall later
  - memory_get    : retrieve a previously stored key/value

Call init_meta_tools(openai_api_key, model) once at startup (from orchestrator __init__).
Call set_session_context(session_id) before each orchestrator invocation so that temp
files and memory are namespaced per session.
"""
from __future__ import annotations

import asyncio
import json
import os
import tempfile
import time
from contextvars import ContextVar
from datetime import date
from typing import Any

import structlog
from ..llm_factory import create_chat_model
from .compliance_router import compose, select_docs, selective_loading_enabled
from .skills import (
    agent_system_prompt,
    prompt_doc,
    route as route_to_skill,
    shared_skill,
    skill_body,
    spec_text,
)
from . import llm_cost
from . import page_access
from langchain_core.messages import HumanMessage, SystemMessage
from langchain_core.tools import tool
from langgraph.prebuilt import create_react_agent
from .context_budget import compact_context, make_hook as make_context_hook

log = structlog.get_logger(__name__)


def live_prompt(build: Any) -> Any:
    """A sub-agent's system prompt built on every model call (Bala, 5 Nov 2026): the instruction documents are read
    from the one place they live (services/skill_overlays.py) each time, so an approved change reaches the agents
    without a rebuild. With no change approved it is the same text the fixed string carried."""
    def _prompt(state: Any) -> list:
        messages = state.get("messages") if isinstance(state, dict) else getattr(state, "messages", [])
        system = build() or ""
        return ([SystemMessage(content=system)] if system else []) + list(messages or [])
    return _prompt


def _trace_callbacks(agent: str) -> dict:
    """The trace's callback handler for a graph run outside the orchestrator's event stream, so
    an engine's model and tool calls land on Hoist Traces under the engine's name."""
    from . import trace as _trace

    h = _trace.callback_handler(agent)
    return {"callbacks": [h]} if h is not None else {}

# ──────────────────────────────────────────────────────────────────────────────
# Compliance sub-agent behavioural contract (tool routing).
# Attached as the system prompt on create_react_agent for agent="compliance".
# ──────────────────────────────────────────────────────────────────────────────

def compliance_subagent_prompt() -> str:
    """skills/compliance/tool-routing.md as it reads now (an approved change, else the file)."""
    return prompt_doc("compliance", "tool-routing")


#: A startup snapshot, kept for readers that want the text; the agents read compliance_subagent_prompt() live.
COMPLIANCE_SUBAGENT_PROMPT = compliance_subagent_prompt()
"""skills/compliance/tool-routing.md - which tool answers which question, and what a
status word means. Loaded between the shared query-builder discipline and the compliance
skill, where it keeps precedence on tool choice while the skill supplies the data layer."""


#: skills/contract-performance/*.md, in the order the model reads them.
#:
#: Compliance splits its documents across the pipeline stages that use them — the analyst gets
#: `answering`, the reviewer gets `review` and `scope-eval`. The vendor agent has neither stage:
#: it chooses its own tools AND writes the final answer, so the whole discipline has to reach
#: the sub-agent itself or it reaches nobody.
#:
#: Named rather than globbed. A document added to the directory should be a deliberate decision
#: to put it in front of the model, not something that happens because a file appeared; and
#: prompt_doc raises on a missing or empty file, so a renamed document breaks startup instead of
#: quietly dropping the rule it carried. skills.py only globs `*/SKILL.md`, which is why these
#: siblings sat unread until they were named here.
#:
#: NOTE the hyphen: the agent id is `contract_performance`, the directory is
#: `contract-performance`, and prompt_doc takes the directory. Compliance hides that difference
#: because both of its names are the same word.
CONTRACT_SUBAGENT_DOCS = (
    "vocabulary",
    "tables",
    "tool-selection",
    "scoring",
    "contract-terms",
    "domain_contract_knowledge",
    "answering",
    "recipes",
    "cross-domain",
    "review",
    "never",
)

def contract_subagent_prompt() -> str:
    """The contract-performance documents as they read now (approved changes, else the files)."""
    return "\n\n---\n\n".join(prompt_doc("contract-performance", _name) for _name in CONTRACT_SUBAGENT_DOCS)


#: A startup snapshot, kept for readers that want the text; the agents read contract_subagent_prompt() live.
CONTRACT_SUBAGENT_PROMPT = contract_subagent_prompt()
"""The vendor agent's discipline: vocabulary, the data layer and what it cannot read, tool
choice and the name-to-id problem, how a score is built, how to rank, how to write the answer,
how to check it, and the hard prohibitions. Loaded between the shared query-builder discipline
and skills/contract-performance/SKILL.md."""

# ──────────────────────────────────────────────────────────────────────────────
# Session context — set by orchestrator before each ainvoke call so that temp
# files and memory entries are automatically namespaced per session.
# ──────────────────────────────────────────────────────────────────────────────

_session_ctx: ContextVar[str] = ContextVar("cafm_session", default="shared")


def set_session_context(session_id: str) -> None:
    """Namespace all file and memory operations under session_id for this invocation."""
    _session_ctx.set(session_id)


def get_session_context() -> str:
    """Current orchestrator / workflow session id (ContextVar)."""
    return _session_ctx.get()


# ──────────────────────────────────────────────────────────────────────────────
# Module-level state — initialized once at startup via init_meta_tools()
# ──────────────────────────────────────────────────────────────────────────────

_task_runner: "_TaskRunner | None" = None
_TEMP_DIR: str = os.path.join(tempfile.gettempdir(), "cafm_deepagent")
_MEMORY: dict[str, dict[str, str]] = {}  # {session_id: {key: value}}

os.makedirs(_TEMP_DIR, exist_ok=True)

_OUTSIDE_SESSION = "That path is outside this conversation's files. Use a relative path."


def _in_session(session: str, path: str) -> str | None:
    """The real path of `path` inside this session's directory, or None when it would leave it.

    read_file and write_file joined the model's `path` onto the session directory, and
    os.path.join DISCARDS everything before an absolute path: read_file('/app/.env') read the
    image's secrets, '../' climbed out, and write_file could overwrite anything the process can
    (found 6 Nov 2026). Both ends are resolved -- symlinks included -- before comparing."""
    base = os.path.realpath(os.path.join(_TEMP_DIR, session))
    full = os.path.realpath(os.path.join(base, path))
    try:
        if os.path.commonpath([base, full]) != base:
            return None
    except ValueError:            # different drives on Windows
        return None
    return full


def init_meta_tools(openai_api_key: str, model: str = "gpt-4o-mini") -> None:
    """Initialize the task runner for subagent spawning. Called once from orchestrator.__init__."""
    global _task_runner
    _task_runner = _TaskRunner(openai_api_key, model)
    log.info("meta_tools.ready", model=model)


async def run_phase2_engine(agent: str, prompt: str) -> str:
    """
    Invoke a Phase 2 domain sub-agent with ONLY that engine's tools.
    Used when extracted content / intent selects compliance | contract | energy.
    """
    if _task_runner is None:
        return json.dumps(
            {
                "error": "Task runner not initialised. Call init_meta_tools() at startup.",
            }
        )
    if agent not in (
        "compliance",
        "contract_performance",
        "energy_intelligence",
    ):
        return json.dumps(
            {
                "error": (
                    f"Not a Phase 2 engine '{agent}'. "
                    "Use compliance, contract_performance, or energy_intelligence."
                )
            }
        )
    return await _task_runner.run(agent, prompt)


def _tool_calls_from_messages(messages: list) -> list[dict]:
    """Extract [{tool, input, output}] from a LangGraph message list.

    Pairs each AIMessage.tool_calls entry with the ToolMessage carrying its output (by id),
    so the Orchestrator can forward real domain-tool results to the UI.
    """
    outputs: dict[str, object] = {}
    for msg in messages:
        is_tool = getattr(msg, "type", "") == "tool" or msg.__class__.__name__ == "ToolMessage"
        if is_tool:
            tcid = getattr(msg, "tool_call_id", None)
            if tcid is not None:
                outputs[str(tcid)] = getattr(msg, "content", None)
    calls: list[dict] = []
    for msg in messages:
        tcs = getattr(msg, "tool_calls", None)
        if not tcs:
            continue
        for tc in tcs:
            name = tc.get("name") if isinstance(tc, dict) else getattr(tc, "name", None)
            args = tc.get("args") if isinstance(tc, dict) else getattr(tc, "args", None)
            tcid = tc.get("id") if isinstance(tc, dict) else getattr(tc, "id", None)
            raw = outputs.get(str(tcid))
            output: object = raw
            if isinstance(raw, str):
                try:
                    output = json.loads(raw)
                except Exception:  # noqa: BLE001
                    output = raw
            calls.append({"tool": name, "input": args or {}, "output": output})
    return calls


def answer_delta_event(payload: Any, agent: str) -> dict[str, Any] | None:
    """One `answer_delta` event from a LangGraph `messages`-mode item, or None.

    The item is ``(message_chunk, metadata)``. Only an AI chunk with text counts: a chunk
    that is part of a tool call is the model deciding what to fetch, not what to say, and a
    tool's own message is data the panel already shows. Content arrives as a string from
    OpenAI and as a list of parts from Anthropic; both are read.

    A model call made inside a tool is not the answer either (26 Nov 2026): answer_from_records
    plans its query with a model call of its own, which LangGraph reports like any other model
    run, at the same depth as the agent's. Its metadata says where it ran - ``langgraph_node``
    is ``tools`` - so the planner's JSON stops painting into the draft; the span still reaches
    the trace.
    """
    try:
        chunk = payload[0] if isinstance(payload, (tuple, list)) else payload
        meta = payload[1] if isinstance(payload, (tuple, list)) and len(payload) > 1 else None
    except Exception:  # noqa: BLE001
        return None
    if chunk is None or getattr(chunk, "type", "") not in ("AIMessageChunk", "ai"):
        return None
    if isinstance(meta, dict) and meta.get("langgraph_node") == "tools":
        return None
    if getattr(chunk, "tool_call_chunks", None) or getattr(chunk, "tool_calls", None):
        return None
    content = getattr(chunk, "content", None)
    if isinstance(content, list):
        content = "".join(
            str(p.get("text", "")) if isinstance(p, dict) else str(getattr(p, "text", "") or "")
            for p in content
        )
    if not isinstance(content, str) or not content:
        return None
    return {"type": "answer_delta", "text": content, "domain": agent}


async def run_phase2_engine_verbose(
    agent: str, prompt: str, on_event: Any = None
) -> tuple[str, list[dict]]:
    """Like run_phase2_engine but also returns the sub-agent's inner tool calls (for UI cards).

    ``on_event`` — awaited with a ``tool_started`` / ``tool_completed`` event dict the moment
    the agent issues or finishes a tool call, so the UI can show work in progress rather than
    a spinner until the whole turn is done."""
    if _task_runner is None:
        return (
            json.dumps({"error": "Task runner not initialised. Call init_meta_tools() at startup."}),
            [],
        )
    if agent not in ("compliance", "contract_performance", "energy_intelligence", "wo_engine"):
        return json.dumps({"error": f"Not a Phase 2 engine '{agent}'."}), []
    # The Maintenance page's engine is the wo_engine sub-agent with its write tools removed.
    # Same skill, same prompt, no interrupts — see WO_ENGINE_SUBAGENT_TOOLS for why.
    runner_key = "maintenance" if agent == "wo_engine" else agent
    return await _task_runner.run_verbose(runner_key, prompt, on_event=on_event)


def with_turn_recall(prompt: str) -> str:
    """The sub-agent's prompt with the turn's recall block in front - what colleagues taught us
    (services/chat_memories.turn_recall). A teaching that says "repurchase means parts below
    reorder level" is useless in the orchestrator's prompt alone: the udr sub-agent writes the SQL
    and never saw it. Idempotent: a prompt that already carries the block is left alone."""
    from ..services import chat_memories

    block = (chat_memories.turn_recall.get() or "").strip()
    if not block or block in (prompt or ""):
        return prompt
    return block + "\n\n" + (prompt or "")


class _TaskRunner:
    """
    Runs focused sub-agents scoped to a single domain.
    Each domain agent is a separate LangGraph ReAct graph with only that domain's tools,
    keeping the subagent focused and preventing cross-domain tool use.

    Note: Sub-agents run without a checkpointer. Migration gate decisions are handled
    naturally through conversation — run_migration surfaces gates as return values and
    submit_* tools submit decisions, so no LangGraph interrupt() is needed.
    """

    def __init__(self, openai_api_key: str, model: str) -> None:
        # Deferred imports to avoid circular imports at module load time
        from .compliance_agent import check_requirements, generate_compliance_report
        from .compliance_engine_agent import COMPLIANCE_ENGINE_TOOLS
        from .contract_performance_agent import CONTRACT_PERFORMANCE_TOOLS
        from .energy_intelligence_agent import ENERGY_INTELLIGENCE_TOOLS, list_building_documents
        from .doc_rag_agent import (
            delete_document,
            extract_text,
            get_document_metadata,
            index_document,
            query_docs,
            semantic_search,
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
        from .wo_engine_agent import MAINTENANCE_READ_TOOLS, WO_ENGINE_SUBAGENT_TOOLS
        from .schema_mapper_agent import continue_schema_mapping_gate
        from .udr_agent import (
            find_tables,
            table_card,
            find_asset,
            find_location,
            get_asset_documents,
            get_schema,
            lookup_user,
            query_table,
            udr_describe_table,
            udr_execute_select,
            udr_get_record,
            udr_list_tables,
            udr_read_records,
            udr_search_records,
        )
        from .udr_hybrid_tools import answer_with_graph_context, retrieve_vector_evidence
        from .ontology_qa import answer_from_records
        from .property_reports import PROPERTY_REPORT_TOOLS
        from .thread_scope import replacement_candidates
        from .wo_engine_agent import (
            approve_work_order,
            close_work_order,
            confirm_intelligent_work_order_creation,
            prepare_intelligent_work_order,
            create_intelligent_work_order,
            create_work_order,
            customize_approval_chain,
            find_ppm_schedules,
            get_approval_chain,
            get_asset_details,
            get_dashboard_stats,
            get_work_order,
            get_work_order_history,
            get_work_order_status_track,
            list_work_orders,
            process_email_work_order,
            request_approval_chain,
            send_approval_request_email,
            respond_to_approval_step,
            search_assets,
            search_locations,
            suggest_approval_chain,
            transition_work_order,
            trigger_ppm_work_order,
            update_work_order,
        )

        llm = create_chat_model(api_key=openai_api_key, model=model)

        # Kept so the compliance agent can be rebuilt per question when selective skill
        # loading is on: which documents it needs depends on what was asked, and that is
        # not known until the question arrives.
        self._llm = llm
        self._compliance_tools = [
            check_requirements,
            generate_compliance_report,
            *COMPLIANCE_ENGINE_TOOLS,
            compact_context,
        ]

        #: Each sub-agent's tools and prompt as it was first built, so a caller held to some
        #: pages can be given the same agent over only their tools (_runner_for_pages).
        self._specs: dict[str, tuple[list, Any]] = {}
        self._page_runners: dict[tuple[str, tuple[str, ...] | None], Any] = {}

        def _sub(name: str, *, tools: list, prompt: Any) -> Any:
            """Every sub-agent manages its own context (agents/context_budget.py): it gets the
            compact_context tool and the budget hook. Until 6 Oct 2026 only the orchestrator and
            the fixed compliance agent had them, so the agents that actually read whole
            registers - the per-question compliance agent, energy, vendors - never compacted:
            the first Skill lab Measure recorded 0 compactions on 6 questions."""
            tools = list(tools)
            self._specs.setdefault(name, (list(tools), prompt))
            page_access.guard_tools(tools)
            if compact_context not in tools:
                tools.append(compact_context)
            return create_react_agent(llm, tools=tools, prompt=prompt,
                                      pre_model_hook=make_context_hook(agent=name, trim_max_tokens=None))

        self._sub = _sub
        self._agents: dict[str, Any] = {
            "migration": _sub("migration", tools=[
                start_migration, run_migration,
                submit_pre_semantic, submit_field_mapping, submit_hierarchy,
                get_migration_status, get_migration_mappings, list_migrations,
                get_fiix_setup_status, configure_fiix_credentials,
                test_fiix_connection, fetch_fiix_schema, start_fiix_schema_mapping,
                get_schema_mapping_status, continue_schema_mapping_gate,
                start_fiix_ingestion, get_fiix_ingestion_status, list_fiix_ingestion_jobs,
            ], prompt=live_prompt(lambda: agent_system_prompt("migration"))),
            "doc_rag": _sub("doc_rag", tools=[
                index_document, query_docs, semantic_search,
                extract_text, get_document_metadata, delete_document,
                # The structured answer to "which documents are linked to this building".
                # select_skill routes document questions here, and without this the only
                # tools in reach were semantic ones — so this sub-agent answered, correctly
                # and uselessly, "I can't access the building graph/linkage tools in this
                # session". Whether the question got a real answer then depended on the main
                # agent happening to call the tool itself, which it did about half the time.
                list_building_documents,
            ], prompt=live_prompt(lambda: agent_system_prompt("doc_rag"))),
            # One list, owned by wo_engine_agent, so a tool added there reaches this sub-agent.
            # The four Maintenance-page tools sat in ALL_TOOLS for a week and not here, and
            # every question the router sent to wo_engine landed on an agent without them.
            "wo_engine": _sub(
                "wo_engine", tools=list(WO_ENGINE_SUBAGENT_TOOLS), prompt=live_prompt(lambda: agent_system_prompt("wo_engine"))
            ),
            # The same agent with its write tools removed: what run_phase2_engine_verbose runs
            # when the router hands a Maintenance-page QUESTION straight to the engine.
            "maintenance": _sub(
                "maintenance", tools=list(MAINTENANCE_READ_TOOLS), prompt=live_prompt(lambda: agent_system_prompt("wo_engine"))
            ),
            # Legacy heuristics + Phase 2 Compliance Engine (A1–A5); the main orchestrator's
            # ALL_TOOLS omits the legacy tools to stay under OpenAI's 128-tool limit.
            "compliance": _sub(
                "compliance", tools=self._compliance_tools,
                prompt=live_prompt(lambda: agent_system_prompt("compliance", extra=compliance_subagent_prompt())),
            ),
            "contract_performance": _sub(
                "contract_performance",
                # answer_from_records: the contract register's own dates (start, end, renewal notice).
                # None of this agent's tools returned them, so a renewal question had nothing to read.
                tools=[*CONTRACT_PERFORMANCE_TOOLS, answer_from_records],
                prompt=live_prompt(lambda: agent_system_prompt(
                    "contract_performance", extra=contract_subagent_prompt()
                )),
            ),
            "energy_intelligence": _sub(
                "energy_intelligence",
                tools=[*ENERGY_INTELLIGENCE_TOOLS],
                prompt=live_prompt(lambda: agent_system_prompt("energy_intelligence")),
            ),
            # Read-only by design: a question is answered with reads. udr_create_record /
            # udr_update_record / udr_delete_record stay on the orchestrator, where a write
            # needs an explicit instruction, not a sub-agent acting on an inferred intent.
            "udr": _sub(
                "udr",
                tools=[
                    answer_from_records, replacement_candidates,
                    find_tables, table_card,
                    get_schema, udr_list_tables, udr_describe_table,
                    find_asset, find_location, get_asset_documents,
                    query_table, udr_read_records, udr_get_record, udr_search_records,
                    udr_execute_select,
                    # The property-records recipes by name: the same rows, no SQL to write.
                    *PROPERTY_REPORT_TOOLS,
                    answer_with_graph_context, retrieve_vector_evidence,
                    lookup_user,
                ],
                prompt=live_prompt(lambda: agent_system_prompt("udr")),
            ),
        }

    def _runner_for_pages(self, agent: str) -> Any:
        """This sub-agent for a caller held to some pages: the same agent over only the tools
        their pages own, built once per set of pages. None when nothing of it is left - an
        engine whose page they do not hold, or the table and document-index agents, whose
        tools can read anything - and for an agent nobody registered."""
        key = (agent, page_access.pages_key(page_access.current()), page_access.role_key())
        if not page_access.allows_engine(page_access.SUBAGENT_ENGINE.get(agent)):
            # An engine whose page they do not hold is not run at all, even on the shared and
            # ingest tools its list also carries.
            return None
        if key not in self._page_runners:
            spec = self._specs.get(agent)
            kept = ([t for t in page_access.filter_tools(spec[0]) if t is not compact_context]
                    if spec else [])
            self._page_runners[key] = self._sub(agent, tools=kept, prompt=spec[1]) if kept else None
        return self._page_runners[key]

    async def run(self, agent: str, prompt: str) -> str:
        answer, _ = await self.run_verbose(agent, prompt)
        return answer

    async def run_verbose(
        self, agent: str, prompt: str, on_event: Any = None
    ) -> tuple[str, list[dict]]:
        """Run the sub-agent with `active_subagent` naming it for the life of the run.

        The catalogue gate reads that name: on a turn the router gave to page engines plus
        udr, svc-udr answers inside task("udr") and refuses the general loop.
        """
        from ..http_client import active_subagent
        token = active_subagent.set(agent)
        try:
            return await self._run_verbose(agent, prompt, on_event=on_event)
        finally:
            active_subagent.reset(token)

    async def _run_verbose(
        self, agent: str, prompt: str, on_event: Any = None
    ) -> tuple[str, list[dict]]:
        """Run the sub-agent and return (final answer, inner tool calls with outputs).

        The inner tool calls let the Orchestrator surface real domain-tool results (e.g. the
        compliance saved-space summary) to the UI so it can render dashboard cards, instead of
        collapsing everything into an opaque `phase2_engine:*` wrapper.
        """
        runner = self._agents.get(agent)
        selection: dict[str, Any] | None = None
        # A caller held to some pages runs the sub-agent over only their tools, or not at all
        # (agents/page_access.py). So does a non-admin whom the database service refuses some
        # routes (a consultant, 24 Nov 2026): the shared agent would hand them tools that only
        # come back refused. An admin with every page takes the path below unchanged.
        held_to_pages = page_access.narrows_tools()
        if held_to_pages and runner is not None:
            runner = self._runner_for_pages(agent)
            if runner is None:
                return json.dumps({"error": page_access.OUTSIDE_PAGES}), []
        if agent == "compliance" and selective_loading_enabled():
            # The contract is chosen from the question, so it cannot be built at startup.
            question = prompt.split("# User request", 1)[-1].strip() or prompt
            selection = await select_docs(question)
            contract, used = compose(selection.get("docs") or [])
            selection["loaded"] = used
            selection["chars"] = len(contract)
            if contract:
                shared = shared_skill()
                # The shared contract and the spec as they read now (Bala, 5 Nov 2026), not the startup copy.
                system = "\n\n---\n\n".join(
                    [p for p in ((skill_body(shared) if shared else ""), spec_text(), contract) if p]
                )
                runner = self._sub("compliance", tools=page_access.filter_tools(self._compliance_tools),
                                   prompt=system)
            log.info(
                "compliance.skills.selected",
                source=selection.get("source"),
                loaded=used,
                chars=selection.get("chars"),
                reason=str(selection.get("reason") or "")[:120],
            )
        if runner is None:
            return (
                json.dumps(
                    {
                        "error": (
                            f"Unknown agent '{agent}'. Valid values: migration, doc_rag, "
                            "wo_engine, compliance, contract_performance, energy_intelligence, udr"
                        )
                    }
                ),
                [],
            )
        prompt = with_turn_recall(prompt)
        # Outside the try, so the cancellation handler can always report how long the
        # sub-agent had been running — the number that makes a silent death diagnosable.
        _t0 = time.perf_counter()
        try:
            if on_event is None:
                result = await runner.ainvoke(
                    {"messages": [HumanMessage(content=prompt)]},
                    config={"recursion_limit": 45, **_trace_callbacks(agent)},
                )
            else:
                # Same graph, observed step by step: each state carries the messages so far,
                # so a new AIMessage with tool_calls is a tool starting and a new ToolMessage
                # is one finishing. The final state is what ainvoke would have returned.
                result = {}
                seen = 0
                names: dict[str, str] = {}
                # Two stream modes at once: `values` for the tool starts and finishes the panel
                # draws, `messages` for the model's text as it is written. Compliance streamed
                # its analyst's zones token by token from the start; every other engine's
                # answer arrived whole at the end of a silent minute. The deltas ride the same
                # event channel the tool events do, typed `answer_delta`, and the interface
                # shows them as a draft that the final answer replaces — a draft, because the
                # vendor composer and the compliance analyst rewrite what the sub-agent wrote.
                async for mode, payload in runner.astream(
                    {"messages": [HumanMessage(content=prompt)]},
                    config={"recursion_limit": 45, **_trace_callbacks(agent)},
                    stream_mode=["values", "messages"],
                ):
                    if mode == "messages":
                        delta = answer_delta_event(payload, agent)
                        if delta is not None:
                            await on_event(delta)
                        continue
                    state = payload
                    result = state
                    msgs = state.get("messages", [])
                    for msg in msgs[seen:]:
                        tcs = getattr(msg, "tool_calls", None)
                        if tcs:
                            for tc in tcs:
                                name = tc.get("name") if isinstance(tc, dict) else getattr(tc, "name", None)
                                args = tc.get("args") if isinstance(tc, dict) else getattr(tc, "args", None)
                                tcid = tc.get("id") if isinstance(tc, dict) else getattr(tc, "id", None)
                                names[str(tcid)] = str(name)
                                await on_event(
                                    {"type": "tool_started", "tool": name, "domain": agent, "input": args or {}}
                                )
                        elif getattr(msg, "type", "") == "tool" or msg.__class__.__name__ == "ToolMessage":
                            raw = getattr(msg, "content", None)
                            out: object = raw
                            if isinstance(raw, str):
                                try:
                                    out = json.loads(raw)
                                except Exception:  # noqa: BLE001
                                    out = raw
                            await on_event(
                                {
                                    "type": "tool_completed",
                                    "tool": names.get(str(getattr(msg, "tool_call_id", None)), "?"),
                                    "domain": agent,
                                    "output": out,
                                }
                            )
                    seen = len(msgs)
            messages = result.get("messages", [])
            tool_calls = _tool_calls_from_messages(messages)
            _usage, _steps = llm_cost.usage_from_langchain_messages(messages)
            llm_cost.record(
                "sub_agent",
                str(getattr(self._llm, "model_name", None) or getattr(self._llm, "model", None) or "openai"),
                _usage,
                (time.perf_counter() - _t0) * 1000,
                steps=_steps,
                agent=agent,
                tools=[str(tc.get("tool")) for tc in tool_calls],
            )
            answer = ""
            for msg in reversed(messages):
                if (
                    hasattr(msg, "content")
                    and isinstance(msg.content, str)
                    and not getattr(msg, "tool_calls", None)
                ):
                    answer = msg.content
                    break
            return answer, tool_calls
        except asyncio.CancelledError:
            # Not an Exception — CancelledError derives from BaseException, so the handler
            # below never saw it. That is why this agent produced `output: null` with no
            # error logged and no llm.call: it was cancelled between the two, and the tool
            # returned None into the evidence as though nothing had been asked.
            #
            # Logged and re-raised. Swallowing a cancellation would leave the task pretending
            # to have completed and break the shutdown it belongs to; what was missing was
            # never the handling, only the record that it happened.
            log.warning(
                "meta.task.cancelled",
                agent=agent,
                elapsed_ms=round((time.perf_counter() - _t0) * 1000),
                prompt_len=len(prompt),
            )
            raise
        except Exception as exc:
            name = type(exc).__name__
            msg = str(exc)
            if "GraphRecursionError" in name or "recursion limit" in msg.lower():
                log.warning("meta.task.recursion_limit", agent=agent, error=msg[:300])
                return (
                    "This compliance question needed too many tool steps. "
                    "Please narrow the request (e.g. building-only, vendor-only, "
                    "or a single status like lapsed / blocked) and try again.",
                    [],
                )
            log.error("meta.task.error", agent=agent, error=str(exc))
            return json.dumps({"error": str(exc)}), []


# ──────────────────────────────────────────────────────────────────────────────
# Meta-capability tools (registered with @tool — included in ALL_TOOLS)
# ──────────────────────────────────────────────────────────────────────────────

@tool
async def write_todos(todos: list[str]) -> str:
    """Write out a step-by-step execution plan before beginning a multi-step task.

    Use before any task with 3 or more steps, or any task touching more than one
    agent domain. Writing todos makes reasoning explicit and visible in the tool
    call trace. Do NOT use for simple, single-tool lookups (Mode 1).

    Args:
        todos: Ordered list of planned steps. Each step should name the agent or
               tool to use and what result is expected.

    Returns:
        Confirmation echoing all steps, confirming the plan was logged.
    """
    log.info("meta.write_todos", step_count=len(todos))
    numbered = "\n".join(f"{i + 1}. {step}" for i, step in enumerate(todos))
    return f"Plan recorded ({len(todos)} steps):\n{numbered}"


#: A prompt this many words or longer that opens the user's question is taken for that question cut short.
_CUT_MIN_WORDS = 6


def _whole_question(prompt: str) -> str:
    """The user's whole question when `prompt` is only its first part; otherwise `prompt` unchanged.

    11 Dec 2026 (turn-53981fec6f3e42c8): asked "What percentage of reported inspection deficiencies ...
    have been completed? Include both details and summary by category.", the loop sent the sub-agent
    only the first sentence, though the routing note says to pass the question unedited; the details
    and the summary by category were never read. A prompt the loop wrote itself is left alone.
    """
    from . import trace as _trace

    turn = _trace.current()
    question = str(getattr(turn, "question", "") or "").strip() if turn is not None else ""
    if not question:
        return prompt

    def norm(text: str) -> str:
        return " ".join(text.lower().split())

    cut, whole = norm(prompt), norm(question)
    if len(cut.split()) >= _CUT_MIN_WORDS and len(whole) > len(cut) and whole.startswith(cut):
        log.info("meta.task.whole_question", prompt_len=len(prompt), question_len=len(question))
        return question
    return prompt


#: Added in code to task("udr") on a turn the records agent runs beside a page engine
#: (http_client.turn_records_alongside). 11 Dec 2026: asked "Generate the preventive maintenance
#: schedule", the udr sub-agent rewrote it as "... for all buildings" and gave it to the records engine,
#: whose generic plan missed what only the recipes read (turn-02dab97aac114240). This half is the
#: register's own reading, by its recipe in skills/udr/property-records.md: the building the question
#: names, else every building of the asker's company that holds the register (Hussain, 11 Dec 2026:
#: "all buildings" - the first version named the sample buildings, which no other company can see).
RECORDS_ALONGSIDE_SCOPE = (
    "\n\nScope of this task: answer it for the building the question names; when it names none, for every "
    "building of the company that holds these records, one line per building - the other agent on this "
    "turn gives the page's own view. Run that register's recipe from the property-records reference with "
    "udr_execute_select and name the buildings in the first line. Do not hand this question to "
    "answer_from_records."
)


def _dated(prompt: str, today: date | None = None) -> str:
    """The records agent's task with today's date in front (11 Dec 2026). Its recipes count "this
    month", "overdue" and "expired" from today; without the date it took one written in the records."""
    d = today or date.today()
    return f"Today is {d.isoformat()} ({d.strftime('%A')}).\n\n{prompt}"


@tool
async def task(agent: str, prompt: str) -> str:
    """Spawn a domain subagent to handle a focused piece of work independently.

    The subagent runs its own ReAct loop using only the tools for the named domain.
    Use this to delegate domain-specific work and to enable parallel execution of
    independent workstreams (fire multiple task() calls in the same turn).

    Note: Sub-agents run without a LangGraph checkpointer. Migration HITL is handled
    conversationally — run_migration returns gate payloads for user review and submit_*
    tools submit decisions, requiring no separate stateful workflow.

    Args:
        agent:  Domain to spawn. One of: migration, doc_rag, wo_engine, compliance,
                contract_performance, energy_intelligence, udr.
                Phase 2 routing (PRD intent keywords → agent):
                  compliance ← certificate, expiry, cert due, inspection, LOLER, EICR,
                    gas safety, compliance, accreditation, Gas Safe, NICEIC, lapsed,
                    renewal, statutory, fire risk, vendor cert, building cert
                  contract_performance ← SLA, contractor, performance, KPI,
                    PPM completion rate, vendor score, first fix, recall, invoice,
                    overrun, contract breach
                  energy_intelligence ← energy, meter, consumption, kWh, spike, anomaly,
                    EUI, NABERS, carbon, EPC, smart meter, utility, electricity, benchmark
        prompt: Self-contained instruction for the subagent. Include all context
                it needs — it cannot see the parent thread history.

    Returns:
        The subagent's synthesised answer as a string.
    """
    if _task_runner is None:
        return json.dumps({
            "error": "Task runner not initialised. Call init_meta_tools() at startup."
        })
    from ..http_client import turn_records_alongside as _turn_records_alongside

    if agent == "udr":
        # Only the records agent: a page engine given its own part of a two-part question must not be
        # handed the other part as well.
        prompt = _whole_question(prompt)
        if _turn_records_alongside.get():
            prompt = prompt.rstrip() + RECORDS_ALONGSIDE_SCOPE
        prompt = _dated(prompt)
    log.info("meta.task", agent=agent, prompt_len=len(prompt))
    # What this sub-agent runs is traced under THIS call, not under whichever `task` opened last.
    from . import trace as _trace

    _call = _trace.in_call("task", {"agent": agent, "prompt": prompt})
    try:
        answer = await _task_runner.run(agent, prompt)
    finally:
        _trace.out_call(_call)
    # Never None, and never blank. The signature says str and the caller is a model: a null
    # in the evidence is indistinguishable to it from a tool that was never called, so a
    # sub-agent that produced nothing said nothing about having failed. This says it.
    if answer is None or not str(answer).strip():
        log.warning("meta.task.empty_answer", agent=agent, prompt_len=len(prompt))
        return json.dumps({
            "error": f"The {agent} sub-agent returned no answer.",
            "agent": agent,
            "guidance": (
                "Treat this as missing evidence, not as an absence of data. Do not report "
                "that nothing was found on the strength of it — say this source did not "
                "respond, and answer from the other sources if there are any."
            ),
        })
    return answer


@tool
async def write_file(path: str, content: str) -> str:
    """Write content to temporary storage to offload large data from active context.

    Use when a tool returns 50+ records that need to be preserved for a later step
    but should not clutter the current context. Also use when assembling a report
    section by section. Files are namespaced per session automatically.

    Args:
        path:    Relative file path (e.g. 'report/assets.json', 'tmp/step1.txt').
                 Sub-directories are created automatically.
        content: String content to write — JSON, plain text, CSV, etc.

    Returns:
        Confirmation with the byte count and path, or an error dict on failure.
    """
    session = page_access.thread_key(_session_ctx.get())
    full_path = _in_session(session, path)
    if full_path is None:
        return json.dumps({"error": _OUTSIDE_SESSION})
    os.makedirs(os.path.dirname(full_path), exist_ok=True)
    try:
        with open(full_path, "w", encoding="utf-8") as fh:
            fh.write(content)
        log.info("meta.write_file", session=session, path=path, bytes=len(content))
        return f"Written {len(content)} bytes to '{path}'"
    except Exception as exc:
        log.error("meta.write_file.error", path=path, error=str(exc))
        return json.dumps({"error": str(exc)})


@tool
async def read_file(path: str) -> str:
    """Read a file previously written with write_file.

    Use to retrieve large datasets that were offloaded earlier in the workflow,
    or to read a customer-provided data file before passing it to start_migration.

    Args:
        path: Relative path used when write_file was called (e.g. 'report/assets.json').

    Returns:
        File contents as a string, or an error dict if the file is not found.
    """
    session = page_access.thread_key(_session_ctx.get())
    full_path = _in_session(session, path)
    if full_path is None:
        return json.dumps({"error": _OUTSIDE_SESSION})
    try:
        with open(full_path, "r", encoding="utf-8") as fh:
            content = fh.read()
        log.info("meta.read_file", session=session, path=path, bytes=len(content))
        return content
    except FileNotFoundError:
        return json.dumps({"error": f"File not found: '{path}'. Use write_file first."})
    except Exception as exc:
        log.error("meta.read_file.error", path=path, error=str(exc))
        return json.dumps({"error": str(exc)})


@tool
async def memory_set(key: str, value: str) -> str:
    """Store a value in session memory for recall later in the conversation.

    Use to remember user preferences, active site, last queried assets, or the
    result of an expensive query so it does not need to be repeated.

    Args:
        key:   Descriptive memory key (e.g. 'active_site', 'last_asset', 'user_role').
               Use consistent, readable names.
        value: String value to store. Serialise complex objects as JSON strings.

    Returns:
        Confirmation that the value was stored under the given key.
    """
    session = page_access.thread_key(_session_ctx.get())
    if session not in _MEMORY:
        _MEMORY[session] = {}
    _MEMORY[session][key] = value
    log.info("meta.memory_set", session=session, key=key)
    return f"Stored '{key}' in session memory."


@tool
async def memory_get(key: str) -> str:
    """Retrieve a value previously stored with memory_set.

    Use to recall session context — user preferences, previously looked-up data,
    or cached query results — without making a redundant tool call.

    Args:
        key: The key used when memory_set was called.

    Returns:
        The stored value as a string, or an error dict if the key is not found.
    """
    session = page_access.thread_key(_session_ctx.get())
    value = _MEMORY.get(session, {}).get(key)
    if value is None:
        return json.dumps({"error": f"Key '{key}' not found in session memory. Use memory_set first."})
    log.info("meta.memory_get", session=session, key=key)
    return value


@tool
async def select_skill(question: str) -> str:
    """Pick which domain skill answers this question, before calling task().

    Matches the user's own words against every agent's SKILL.md triggers and returns the
    agent to route to, plus any other domains the question also touches. Call this first for
    any data, reporting or status question — it is deterministic, so the same question always
    routes the same way, and it names the second domain on a cross-domain ask that would
    otherwise be answered half.

    Then: task(primary_agent, ...) — plus one task() per entry in also_relevant, fired in the
    same turn so they run in parallel — and summarise the results yourself.

    Args:
        question: The user's request, in their own words. Pass it through unedited;
                  paraphrasing it loses the terms the triggers match on.

    Returns:
        JSON with primary_agent, skill, confidence, matched_triggers, also_relevant
        (other agents worth spawning), clarify_first (ask the user instead of guessing),
        and reason.
    """
    decision = route_to_skill(question)
    log.info(
        "meta.select_skill",
        primary=decision.get("primary_agent"),
        confidence=decision.get("confidence"),
        also=[a.get("agent") for a in decision.get("also_relevant") or []],
    )
    if decision.get("clarify_first"):
        decision["next_step"] = (
            "No skill matched. If the message is a vague data/database request, ask which of "
            "the four capabilities they want (CSV/Excel migration, Word/PDF document, live "
            "Fiix, or reading CMMS data) before routing."
        )
    else:
        agents = [decision["primary_agent"]] + [
            a["agent"] for a in decision.get("also_relevant") or []
        ]
        decision["next_step"] = (
            "Call task() for: " + ", ".join(agents) + ". Fire them in the same turn when "
            "independent, then synthesise one answer — counts first, then detail, labelling "
            "which agent each figure came from."
        )
    return json.dumps(decision)
