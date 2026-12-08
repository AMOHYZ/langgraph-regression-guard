"""T300: three-node MessagesState agent for message-id upgrade cassettes.

model (AIMessage + tool call) -> tools (ToolMessage) -> answer. Tool call id is fixed so
the cassette is stable; message ids come from langgraph / langchain-core.
"""

from __future__ import annotations

from collections.abc import Callable

from langchain_core.messages import AIMessage, ToolMessage
from langgraph.graph import END, START, MessagesState, StateGraph
from langgraph.graph.state import CompiledStateGraph

from lgcov.cassette import Cassette, record

PROMPT: dict[str, object] = {"messages": [{"role": "user", "content": "hi"}]}
CALL_ID = "call_t300_fixed"
MODEL_TEXT = "thinking"
TOOL_TEXT = "found"

Node = Callable[..., MessagesState]
Agent = CompiledStateGraph[MessagesState]


def _model(text: str = MODEL_TEXT) -> Node:
    def model(state: MessagesState) -> MessagesState:
        return {
            "messages": [
                AIMessage(
                    text,
                    tool_calls=[
                        {
                            "name": "search",
                            "args": {"q": "x"},
                            "id": CALL_ID,
                            "type": "tool_call",
                        }
                    ],
                )
            ]
        }

    return model


def _tools(content: str = TOOL_TEXT) -> Node:
    def tools(state: MessagesState) -> MessagesState:
        last = state["messages"][-1]
        assert isinstance(last, AIMessage)
        call = last.tool_calls[0]
        return {"messages": [ToolMessage(content, tool_call_id=call["id"], name=call["name"])]}

    return tools


def _answer(state: MessagesState) -> MessagesState:
    return {"messages": [AIMessage(f"final: {state['messages'][-1].content}")]}


def build(
    *,
    model_text: str = MODEL_TEXT,
    tool_text: str = TOOL_TEXT,
    model: Node | None = None,
    tools: Node | None = None,
    answer: Node | None = None,
) -> Agent:
    """Compile model -> tools -> answer. Override text or node callables for drift cases."""
    g = StateGraph(MessagesState)
    g.add_node("model", model or _model(model_text))
    g.add_node("tools", tools or _tools(tool_text))
    g.add_node("answer", answer or _answer)
    g.add_edge(START, "model")
    g.add_edge("model", "tools")
    g.add_edge("tools", "answer")
    g.add_edge("answer", END)
    return g.compile()


def record_cassette() -> Cassette:
    """Record one run of the default agent. Used by ``record.py`` and slow refresh tests."""
    return record(build(), PROMPT)
