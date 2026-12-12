"""Send fan-out siblings writing to one operator.add reducer key (T318).

`plan` emits Sends to `worker`; each worker visit appends to `parts`. Downstream
`collect` reads the merged key. Module tags let a test change one or more sibling
writes without changing Send payloads.
"""

from __future__ import annotations

import operator
from collections.abc import Callable, Sequence
from typing import Annotated, TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.types import Send

# Per-payload write tags (default identity). Tests mutate these.
WORKER_TAGS: dict[str, str] = {}
# Extra constant so a fingerprint-only edit is possible without changing writes.
WORKER_EXTRA = 0


class State(TypedDict, total=False):
    tasks: list[str]
    parts: Annotated[list[str], operator.add]
    summary: str


class Task(TypedDict, total=False):
    task: str


def no_spy(name: str) -> None:
    pass


def build(
    names: Sequence[str],
    spy: Callable[[str], object] = no_spy,
    *,
    order: Sequence[str] | None = None,
) -> CompiledStateGraph[State]:
    """Fan out one Send per task name. `order` reorders Sends (same payloads)."""
    tasks = tuple(order) if order is not None else tuple(names)
    if sorted(tasks) != sorted(names):
        raise ValueError(f"order must be a permutation of {names!r}; got {tasks!r}")

    def plan(state: State) -> State:
        return {"tasks": list(tasks)}

    def fan_out(state: State) -> list[Send]:
        return [Send("worker", {"task": t}) for t in state["tasks"]]

    def worker(state: Task) -> State:
        _ = WORKER_EXTRA
        name = state.get("task") or ""
        spy(name)
        tag = WORKER_TAGS.get(name, name)
        return {"parts": [f"{tag}:{name}"]}

    def collect(state: State) -> State:
        return {"summary": "|".join(state["parts"])}

    g = StateGraph(State)
    g.add_node("plan", plan)
    g.add_node("worker", worker)
    g.add_node("collect", collect)
    g.add_edge(START, "plan")
    g.add_conditional_edges("plan", fan_out, ["worker"])
    g.add_edge("worker", "collect")
    g.add_edge("collect", END)
    return g.compile()


def _custom_add(left: list[str], right: list[str]) -> list[str]:
    return list(left) + list(right)


class _CustomState(TypedDict, total=False):
    tasks: list[str]
    parts: Annotated[list[str], _custom_add]
    summary: str


def build_custom_reducer(names: Sequence[str]) -> CompiledStateGraph[_CustomState]:
    """Same shape as `build`, but `parts` uses a custom reducer (not operator.add)."""

    def plan(state: _CustomState) -> _CustomState:
        return {"tasks": list(names)}

    def fan_out(state: _CustomState) -> list[Send]:
        return [Send("worker", {"task": t}) for t in state["tasks"]]

    def worker(state: Task) -> _CustomState:
        name = state.get("task") or ""
        tag = WORKER_TAGS.get(name, name)
        return {"parts": [f"{tag}:{name}"]}

    def collect(state: _CustomState) -> _CustomState:
        return {"summary": "|".join(state["parts"])}

    g = StateGraph(_CustomState)
    g.add_node("plan", plan)
    g.add_node("worker", worker)
    g.add_node("collect", collect)
    g.add_edge(START, "plan")
    g.add_conditional_edges("plan", fan_out, ["worker"])
    g.add_edge("worker", "collect")
    g.add_edge("collect", END)
    return g.compile()
