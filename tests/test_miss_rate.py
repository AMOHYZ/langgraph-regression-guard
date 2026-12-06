"""T284: measure stale serving against two full executions of the same case."""

import json
import os
from pathlib import Path
from typing import TypedDict

import pytest
from langgraph.graph import END, START, StateGraph

from lgcov.cassette import Call, Replay, Step, record, replay_run
from lgcov.cli import main
from lgcov.miss_rate import measure, trace


class State(TypedDict, total=False):
    query: str
    answer: str


def _lookup(state: State) -> State:
    # A dependency outside the node's input and code fingerprint.
    return {"answer": state["query"] + os.environ["LGCOV_TEST_MISS_RATE_LOOKUP"]}


@pytest.mark.parametrize(
    ("live_value", "second_value", "misses", "noisy"),
    [
        ("changed", "changed", 1, 0),
        ("recorded", "recorded", 0, 0),
        ("changed", "other", 0, 1),
    ],
    ids=["stale", "control", "noisy"],
)
def test_miss_rate_uses_stable_live_output(
    monkeypatch: pytest.MonkeyPatch,
    live_value: str,
    second_value: str,
    misses: int,
    noisy: int,
) -> None:
    builder = StateGraph(State)
    builder.add_node("lookup", _lookup)
    builder.add_edge(START, "lookup")
    builder.add_edge("lookup", END)
    graph = builder.compile()
    monkeypatch.setenv("LGCOV_TEST_MISS_RATE_LOOKUP", "recorded")
    base = record(graph, {"query": "case "})

    monkeypatch.setenv("LGCOV_TEST_MISS_RATE_LOOKUP", live_value)
    served = replay_run(graph, base, serve=True)
    live_a = replay_run(graph, base, serve=False)
    monkeypatch.setenv("LGCOV_TEST_MISS_RATE_LOOKUP", second_value)
    live_b = replay_run(graph, base, serve=False)
    assert [call.how for call in served.calls] == ["served"]

    result = measure([trace(served)], [trace(live_a)], [trace(live_b)])

    assert (result.cases, result.served, result.misses, result.noisy, result.unmatched) == (
        1,
        1,
        misses,
        noisy,
        0,
    )
    assert result.compared == 1 - noisy
    assert result.rate == (None if noisy else float(misses))


def test_pairs_loop_occurrences_and_counts_missing_live_outputs() -> None:
    served = Replay(
        (),
        tuple(Step("loop", text) for text in ("first", "stale", "unmatched")),
        (Call("loop", "served"),) * 3,
    )
    live = Replay((), (Step("loop", "first"), Step("loop", "updated")), (Call("loop", "live"),) * 2)
    result = measure([trace(served)], [trace(live)], [trace(live)])

    assert (result.served, result.compared, result.misses, result.unmatched) == (3, 2, 1, 1)
    assert result.rate == 0.5


@pytest.mark.slow
def test_bench_measures_one_base_and_two_live_head_references(tmp_path: Path) -> None:
    marker = tmp_path / "lookups"
    graph = f"""\
import os
from pathlib import Path
from typing import TypedDict

from langgraph.graph import START, END, StateGraph

class State(TypedDict, total=False):
    value: str
    prompt: str

def lookup(state: State) -> State:
    side = os.environ["LGCOV_BENCH_SIDE"]
    with Path({str(marker)!r}).open("a") as stream:
        stream.write(side + "\\n")
    return {{"value": side}}

def respond(state: State) -> State:
    return {{"prompt": "base prompt"}}

builder = StateGraph(State)
builder.add_node("lookup", lookup)
builder.add_node("respond", respond)
builder.add_edge(START, "lookup")
builder.add_edge("lookup", "respond")
builder.add_edge("respond", END)
graph = builder.compile()
"""
    (tmp_path / "base.py").write_text(graph, encoding="utf-8")
    (tmp_path / "head.py").write_text(graph.replace("base prompt", "head prompt"), encoding="utf-8")
    (tmp_path / "example.yaml").write_text(
        "graph: graph.py:graph\nbase_patch: base.py\nhead_patch: head.py\n"
        "cases: [{value: start}]\nexpected: {root: [respond], propagated: []}\n",
        encoding="utf-8",
    )
    report, results = tmp_path / "report.md", tmp_path / "results.json"
    assert (
        main(["bench", str(tmp_path), "--miss-rate", "--out", str(report), "--json", str(results)])
        == 0
    )
    assert marker.read_text(encoding="utf-8").splitlines() == ["base", "head", "head"]
    [row] = json.loads(results.read_text(encoding="utf-8"))["benchmarks"]
    rate = row["miss_rate"]
    assert (rate["cases"], rate["served"], rate["compared"], rate["misses"]) == (1, 1, 1, 1)
    assert "## Served-node miss rate" in report.read_text(encoding="utf-8")
