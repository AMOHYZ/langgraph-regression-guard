"""Fan-out siblings A and B in one superstep, both appending to one reducer key.

Head edits `A_TAG` (A's payload) or `A_EXTRA` (fingerprint only). `order` swaps node
and edge registration. Downstream `sink` reads the merged `parts` key.
"""

from __future__ import annotations

import operator
from collections.abc import Sequence
from typing import Annotated, TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph

A_TAG = "a"
A_EXTRA = 0  # node_a reads this so a fingerprint-only edit does not change A's list


class State(TypedDict):
    seed: str
    parts: Annotated[list[str], operator.add]
    summary: str


def node_a(state: State) -> dict[str, list[str]]:
    _ = A_EXTRA
    return {"parts": [f"{A_TAG}:{state['seed']}"]}


def node_b(state: State) -> dict[str, list[str]]:
    return {"parts": [f"b:{state['seed']}"]}


def sink(state: State) -> dict[str, str]:
    return {"summary": "|".join(sorted(state["parts"]))}


def build(order: Sequence[str] = ("a", "b")) -> CompiledStateGraph[State]:
    names = tuple(order)
    if set(names) != {"a", "b"}:
        raise ValueError(f"order must be a permutation of a, b; got {names!r}")
    fns = {"a": node_a, "b": node_b}
    g = StateGraph(State)
    for name in names:
        g.add_node(name, fns[name])
    g.add_node("sink", sink)
    for name in names:
        g.add_edge(START, name)
        g.add_edge(name, "sink")
    g.add_edge("sink", END)
    return g.compile()
