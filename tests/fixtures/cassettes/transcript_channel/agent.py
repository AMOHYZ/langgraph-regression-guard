"""Three-node StateGraph on TranscriptChannel (langgraph 1.3+).

a seeds an AI message, b appends from a prompt closure, c reads the whole list into
``summary``. Checkpointer is optional so MemorySaver graphs can assert ``unsupported``.

``TranscriptChannel`` is imported inside ``build`` so collecting tests on locked
langgraph 1.2.25 (no transcript module) still succeeds. No ``from __future__ import
annotations`` here: LangGraph's ``get_type_hints`` must see the live channel class.
"""

from collections.abc import Callable
from typing import Annotated, Any, TypedDict

from langchain_core.messages import AIMessage, AnyMessage, HumanMessage
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.types import Checkpointer

PROMPT: dict[str, object] = {"messages": [HumanMessage("hi")]}
A_TEXT = "from-a"
B_PROMPT = "reply-v1"
NODES = ("a", "b", "c")

Node = Callable[..., dict[str, object]]
Agent = CompiledStateGraph[Any]


def _a(text: str = A_TEXT) -> Node:
    def a(state: dict[str, object]) -> dict[str, object]:
        return {"messages": [AIMessage(text)]}

    return a


def _b(prompt: str = B_PROMPT) -> Node:
    def b(state: dict[str, object]) -> dict[str, object]:
        messages = state["messages"]
        assert isinstance(messages, list)
        return {"messages": [AIMessage(f"{prompt}:{len(messages)}")]}

    return b


def _c() -> Node:
    def c(state: dict[str, object]) -> dict[str, object]:
        messages = state["messages"]
        assert isinstance(messages, list)
        return {"summary": "|".join(str(getattr(m, "content", m)) for m in messages)}

    return c


def build(
    *,
    b_prompt: str = B_PROMPT,
    a_text: str = A_TEXT,
    checkpointer: Checkpointer = None,
) -> Agent:
    """Compile a → b → c. Override ``b_prompt`` for drift; pass a checkpointer for unsupported."""
    # Lazy: module absent on locked langgraph 1.2.25; tests skipif that import.
    from langgraph.channels.transcript import TranscriptChannel  # type: ignore[import-not-found]

    class State(TypedDict, total=False):
        messages: Annotated[list[AnyMessage], TranscriptChannel]
        summary: str

    g: StateGraph[State] = StateGraph(State)
    g.add_node("a", _a(a_text))
    g.add_node("b", _b(b_prompt))
    g.add_node("c", _c())
    g.add_edge(START, "a")
    g.add_edge("a", "b")
    g.add_edge("b", "c")
    g.add_edge("c", END)
    if checkpointer is not None:
        return g.compile(checkpointer=checkpointer)
    return g.compile()
