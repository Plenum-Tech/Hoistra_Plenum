"""A model call made inside a tool is not the answer being written (26 Nov 2026).

`answer_from_records` plans its query with a model call of its own (ontology_qa._call_llm).
That call runs inside the tool, inherits the graph's callbacks, and LangGraph reports it as
`on_chat_model_stream` at the same `parent_ids` depth as the orchestrator's own model run.
The general loop told them apart by depth alone, so the planner's JSON painted into the
ANSWERING draft on production:

    I'll check the named Bishopsgate orders ...{"question_type":"list","focus":{"concept":"WorkOrder",...

What does tell them apart is the chunk's metadata: a model run inside a tool carries
`langgraph_node == "tools"`. `answer_delta_event` reads it, and the general loop hands it over.
The planner span still reaches the trace; only the painting changes.
"""
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, AIMessageChunk, HumanMessage
from langchain_core.outputs import ChatGeneration, ChatGenerationChunk, ChatResult
from langchain_core.tools import tool
from langgraph.prebuilt import create_react_agent

from src.agents.meta_tools import answer_delta_event

PLAN = '{"question_type":"list","focus":{"concept":"WorkOrder","match":null,"states":["open"]}}'


class TestTheFilter:

    def test_a_chunk_from_a_model_run_inside_a_tool_streams_nothing(self):
        chunk = AIMessageChunk(content=PLAN)
        assert answer_delta_event((chunk, {"langgraph_node": "tools"}), "wo_engine") is None

    def test_the_agents_own_chunk_still_streams(self):
        chunk = AIMessageChunk(content="Four lapsed certificates ")
        ev = answer_delta_event((chunk, {"langgraph_node": "agent"}), "wo_engine")
        assert ev == {"type": "answer_delta", "text": "Four lapsed certificates ", "domain": "wo_engine"}

    def test_a_chunk_without_metadata_still_streams(self):
        # The final answer step streams its own model directly and sends no metadata.
        ev = answer_delta_event((AIMessageChunk(content="Checked. "), {}), "orchestrator")
        assert ev is not None and ev["text"] == "Checked. "


class _Scripted(BaseChatModel):
    """Replies in order; a reply with tool calls streams its text first, then the call."""
    replies: list
    at: int = 0

    @property
    def _llm_type(self):
        return "scripted"

    def bind_tools(self, tools, **kw):
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kw):
        m = self.replies[self.at]
        self.at += 1
        return ChatResult(generations=[ChatGeneration(message=m)])

    def _stream(self, messages, stop=None, run_manager=None, **kw):
        m = self.replies[self.at]
        self.at += 1
        if m.tool_calls:
            yield ChatGenerationChunk(message=AIMessageChunk(content=m.content))
            yield ChatGenerationChunk(message=AIMessageChunk(
                content="",
                tool_call_chunks=[{"name": tc["name"], "args": '{"question":"q"}', "id": tc["id"], "index": 0}
                                  for tc in m.tool_calls]))
        else:
            for part in m.content.split(" "):
                yield ChatGenerationChunk(message=AIMessageChunk(content=part + " "))


@tool
async def answer_from_records(question: str) -> dict:
    """The records tool, planning with a model call of its own - as ontology_qa._call_llm does."""
    planner = _Scripted(replies=[AIMessage(content=PLAN)])
    out = await planner.ainvoke([HumanMessage(content="plan: " + question)])
    return {"ok": True, "plan": out.content}


async def test_through_a_real_graph_the_planners_json_never_becomes_a_delta():
    """The rule as the general loop applies it: every `on_chat_model_stream` event's
    (chunk, metadata) through the filter. The agent's words stream; the planner's JSON does not."""
    agent = _Scripted(replies=[
        AIMessage(content="I'll check the named orders.",
                  tool_calls=[{"name": "answer_from_records", "args": {"question": "q"}, "id": "c1"}]),
        AIMessage(content="Four lapsed certificates have open orders."),
    ])
    graph = create_react_agent(agent, [answer_from_records])
    painted, seen_inside_a_tool = [], False
    async for ev in graph.astream_events({"messages": [HumanMessage(content="hi")]}, version="v2"):
        if ev["event"] != "on_chat_model_stream":
            continue
        meta = ev.get("metadata") or {}
        seen_inside_a_tool = seen_inside_a_tool or meta.get("langgraph_node") == "tools"
        delta = answer_delta_event((ev["data"]["chunk"], meta), "orchestrator")
        if delta is not None:
            painted.append(delta["text"])
    text = "".join(painted)
    assert seen_inside_a_tool, "the graph no longer reports the tool's inner model run - revisit the rule"
    assert "question_type" not in text, text
    assert "I'll check the named orders." in text
    assert "Four lapsed certificates have open orders." in text


def test_the_general_loop_hands_the_chunks_metadata_to_the_filter():
    """The loop is a closure over the turn; pin the wiring by reading it, as the stream tests do."""
    import inspect
    from src.agents import orchestrator as o
    src = inspect.getsource(o.DeepAgentOrchestrator._stream_turn)
    assert '(event.get("data", {}).get("chunk"), event.get("metadata") or {})' in src
