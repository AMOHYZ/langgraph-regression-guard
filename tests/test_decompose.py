"""T324: `lgcov decompose` — one row per node (facts / decides / checks)."""

from __future__ import annotations

from itertools import cycle
from pathlib import Path
from typing import Any, Literal, TypedDict

import pytest
from fixtures.graphs import with_tools
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, Send

from examples.synthetic_agents.support import nested_graph
from lgcov.cassette import Cassette, chat_parts, graph_shape, record
from lgcov.cli import _load_runs, main
from lgcov.decompose import NodeRow, decompose, graph_routers, render
from lgcov.snapshot import node_tools, snapshot_from_compiled
from lgcov.taxonomy import KPISpec, load_taxonomy

DEMO = Path(__file__).resolve().parents[1] / "examples" / "demo_agent"


def _rows(
    graph: Any, runs: list[Cassette] | None = None, kpis: list[KPISpec] | None = None
) -> dict[str, NodeRow]:
    rows = decompose(
        snapshot_from_compiled(graph),
        graph_routers(graph),
        node_tools(graph),
        graph_shape(graph),
        runs,
        kpis,
        chat_parts(graph)[1],
    )
    return {r.name: r for r in rows}


def test_demo_agent_decides_and_checks_plus_orphan_kpi() -> None:
    tax = load_taxonomy(DEMO / "taxonomy.yaml")
    orphan = KPISpec("orphan_kpi", "respond_drift", "final", "code", "x", "y")
    import examples.demo_agent.graph as demo

    by = _rows(
        demo.graph, _load_runs(str(DEMO / "cassettes" / "baseline.json")), [*tax.kpi_specs, orphan]
    )
    assert by["classify"].decides == "lookup_order | respond"
    assert "respond_runs (code)" in by["respond"].checks
    assert "answer_states_order_status (fake)" in by["respond"].checks
    last = render(
        tuple(sorted(by.values(), key=lambda r: r.name)), [*tax.kpi_specs, orphan]
    ).splitlines()[-1]
    assert "orphan_kpi" in last and "final" in last


def test_tool_node_row_names_its_tools() -> None:
    assert "lookup" in _rows(with_tools())["tools"].facts


def test_command_goto_decides_from_recording() -> None:
    class S(TypedDict, total=False):
        x: int

    def a(state: S) -> Command[Literal["b"]]:
        return Command(goto="b", update={"x": 1})

    def b(state: S) -> S:
        return {}

    g = StateGraph(S)
    g.add_node("a", a)
    g.add_node("b", b)
    g.add_edge(START, "a")
    g.add_edge("b", END)
    graph = g.compile()
    assert _rows(graph, [record(graph, {"x": 0})])["a"].decides == "b"


def test_nested_command_goto_decides_qualified() -> None:
    """A: Command(goto="b") inside subgraph `sub` must decide `sub.b`."""

    class S(TypedDict, total=False):
        x: int

    def a(state: S) -> Command[Any]:
        return Command(goto="b", update={"x": 1})

    def b(state: S) -> S:
        return {"x": 2}

    inner = StateGraph(S)
    inner.add_node("a", a)
    inner.add_node("b", b)
    inner.add_edge(START, "a")
    inner.add_edge("b", END)
    outer = StateGraph(S)
    outer.add_node("sub", inner.compile())
    outer.add_edge(START, "sub")
    outer.add_edge("sub", END)
    graph = outer.compile()
    by = _rows(graph, [record(graph, {"x": 0}, units=True)])
    assert by["sub.a"].decides == "sub.b"


def test_nested_router_without_targets_decides_qualified() -> None:
    """B: routed dest when router has no targets must become `sub.b`."""

    class S(TypedDict, total=False):
        x: int

    def a(state: S) -> S:
        return {"x": 1}

    def b(state: S) -> S:
        return {"x": 2}

    def route(state: Any):  # type: ignore[no-untyped-def]  # no return type: Literal fills targets
        return "b"

    inner = StateGraph(S)
    inner.add_node("a", a)
    inner.add_node("b", b)
    inner.add_edge(START, "a")
    inner.add_conditional_edges("a", route)
    inner.add_edge("b", END)
    outer = StateGraph(S)
    outer.add_node("sub", inner.compile())
    outer.add_edge(START, "sub")
    outer.add_edge("sub", END)
    graph = outer.compile()
    by = _rows(graph, [record(graph, {"x": 0}, units=True)])
    assert by["sub.a"].decides == "sub.b"


def test_nested_command_goto_end_stays_unprefixed() -> None:
    """C: Command(goto=END) inside `sub` must decide `__end__`, not `sub.__end__`."""

    class S(TypedDict, total=False):
        x: int

    def a(state: S) -> Command[Any]:
        return Command(goto=END, update={"x": 1})

    inner = StateGraph(S)
    inner.add_node("a", a)
    inner.add_edge(START, "a")
    outer = StateGraph(S)
    outer.add_node("sub", inner.compile())
    outer.add_edge(START, "sub")
    outer.add_edge("sub", END)
    graph = outer.compile()
    decides = _rows(graph, [record(graph, {"x": 0}, units=True)])["sub.a"].decides
    assert "__end__" in decides
    assert "sub.__end__" not in decides


def test_nested_command_send_decides_qualified() -> None:
    """Send inside subgraph: {"send": "b"} must decide `sub.b`."""

    class S(TypedDict, total=False):
        x: int

    def a(state: S) -> Command[Any]:
        return Command(goto=[Send("b", {"x": 1})])

    def b(state: S) -> S:
        return {"x": 10}

    inner = StateGraph(S)
    inner.add_node("a", a)
    inner.add_node("b", b)
    inner.add_edge(START, "a")
    inner.add_edge("b", END)
    outer = StateGraph(S)
    outer.add_node("sub", inner.compile())
    outer.add_edge(START, "sub")
    outer.add_edge("sub", END)
    graph = outer.compile()
    assert _rows(graph, [record(graph, {"x": 0}, units=True)])["sub.a"].decides == "sub.b"


def test_nested_graph_container_and_classify_decides() -> None:
    by = _rows(nested_graph)
    assert "subgraph" in by["answer"].facts and "model:" not in by["answer"].facts
    assert "answer.respond" in by
    assert by["classify"].decides == "answer | lookup_order"


def test_model_seen_and_not_seen_never_no_model() -> None:
    class S(TypedDict, total=False):
        x: int

    class Named(GenericFakeChatModel):
        model_name: str = "seen-1"

    seen_llm = Named(messages=cycle([AIMessage("ok")]))
    bare = GenericFakeChatModel(messages=cycle([AIMessage("ok")]))

    def with_global(state: S) -> S:
        return {"x": 1 if seen_llm else 0}

    def built_inside(state: S) -> S:
        _ = GenericFakeChatModel(messages=cycle([AIMessage("ok")]))
        return {"x": 2}

    def with_bare(state: S) -> S:
        return {"x": 3 if bare else 0}

    g = StateGraph(S)
    for n, fn in ("seen", with_global), ("inside", built_inside), ("bare", with_bare):
        g.add_node(n, fn)
    g.add_edge(START, "seen")
    g.add_edge("seen", "inside")
    g.add_edge("inside", "bare")
    g.add_edge("bare", END)
    by = _rows(g.compile())
    assert "model: seen" in by["seen"].facts
    assert "model: not seen" in by["inside"].facts and "no model" not in by["inside"].facts
    assert "model: not seen" in by["bare"].facts and "no model" not in by["bare"].facts


def test_no_baseline_exits_0_with_missing_line(
    capsys: pytest.CaptureFixture[str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    (tmp_path / "graph.py").write_text(
        (DEMO / "graph.py").read_text(encoding="utf-8"), encoding="utf-8"
    )
    assert main(["decompose", "graph.py:graph"]) == 0
    out = capsys.readouterr().out
    assert "classify" in out and "model: not seen" in out and "writes needs_tool" not in out
    last = out.strip().splitlines()[-1]
    assert last.startswith("No ") and "baseline" in last


def test_two_runs_identical_bytes(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["decompose", str(DEMO)]) == 0
    first = capsys.readouterr().out
    assert main(["decompose", str(DEMO)]) == 0
    assert capsys.readouterr().out == first and first
