"""T327: paired HEAD vs BASE path cost per taxonomy slice (KPI failure_mode).

A step is a recorded unit, including a tool unit. Latency is the sum of
durations saved at record time; served replay Call.seconds are never used.
"""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import pytest
from fixtures.graphs import linear

from lgcov.attribution import NodeLabels
from lgcov.cassette import (
    Cassette,
    Step,
    changed_nodes,
    record,
    recording_from_json,
    recording_hash,
    recording_to_json,
    replay_run,
    stale_parts,
)
from lgcov.code_judges import PairedMaxSteps
from lgcov.judges import KPI, Judge
from lgcov.path_cost import (
    PathRun,
    compare_path_cost,
    format_path_cost,
    latency_of,
    path_run_from_cassette,
)

KPI_ = KPI.binary("steps", "one line", "paired max steps")
DEMO = Path(__file__).resolve().parents[1] / "examples" / "demo_agent"
DEMO_GRAPH = DEMO / "graph.py"
DEMO_BASELINE = DEMO / "cassettes" / "baseline.json"


def _labels(*, root: tuple[str, ...] = (), propagated: tuple[str, ...] = ()) -> NodeLabels:
    return NodeLabels(root=root, propagated=propagated, inconclusive={})


def _run(
    case: str,
    slice_: str,
    nodes: tuple[str, ...],
    *,
    passed: bool | None = True,
    infra: bool = False,
    duration_s: float | None = None,
    tokens: int | None = None,
    spend_usd: float | None = None,
    labels: NodeLabels | None = None,
) -> PathRun:
    return PathRun(
        case=case,
        slice=slice_,
        steps=nodes,
        passed=passed,
        infra=infra,
        duration_s=duration_s,
        tokens=tokens,
        spend_usd=spend_usd,
        labels=labels,
    )


def test_extra_tool_call_is_plus_one_step_and_recorded_ms_even_if_convergence_is_one() -> None:
    """Test 1: +1 tool unit on every head run. Head convergence stays 1.0; pass rate is separate."""
    base_steps = ("classify", "lookup_order", "respond")
    head_steps = ("classify", "lookup_order", "lookup_order.lookup", "respond")
    labels = _labels(propagated=("lookup_order",))
    base = [
        _run("order", "respond_drift", base_steps, duration_s=0.030, labels=labels),
        _run("hours", "respond_drift", base_steps, duration_s=0.020, labels=labels),
    ]
    head = [
        _run("order", "respond_drift", head_steps, duration_s=0.070, labels=labels),
        _run("hours", "respond_drift", head_steps, duration_s=0.060, labels=labels),
    ]
    report = compare_path_cost(base, head)
    (row,) = report.slices
    assert row.slice == "respond_drift"
    assert row.n == 2
    assert row.delta_steps == 1
    assert row.delta_ms == 40
    assert row.head_convergence == 1.0
    assert row.base_convergence == 1.0
    assert row.head_pass_rate == 1.0
    assert row.base_pass_rate == 1.0
    assert row.extra_nodes == ("lookup_order.lookup (propagated)",)
    text = format_path_cost(report)
    assert "+1" in text
    assert "40" in text
    assert "1.0" in text or "1.00" in text
    judge: Judge = PairedMaxSteps(KPI_)
    verdict = judge.judge(
        {},
        {
            "trace": {"nodes": list(head_steps)},
            "base_trace": {"nodes": list(base_steps)},
        },
    )
    assert verdict.label == "fail"
    assert "informational" in str(verdict.raw.get("reason", "")).lower() or verdict.raw.get(
        "informational"
    )


def test_served_replay_never_contributes_latency() -> None:
    """Test 2: served wrap logs ~0 ms (Call.seconds). Latency uses recorded durations only.

    cassette.py wrap: if hit is not None: return finish(_returned(hit))  # default seconds 0.0
    """
    recorded = record(linear(), {"x": 1})
    body = json.loads(recorded.to_json())
    stamped = (0.012, 0.028)
    for i, step in enumerate(body["steps"]):
        step["duration"] = stamped[i]
    cassette = Cassette.from_json(json.dumps(body))
    replayed = replay_run(linear(), cassette, serve=True)
    assert all(call.how == "served" for call in replayed.calls)
    assert all(call.seconds == 0.0 for call in replayed.calls)
    bogus = tuple(replace(call, seconds=99.0) for call in replayed.calls)
    seconds, source = latency_of(cassette.steps, calls=bogus)
    assert seconds is not None
    assert seconds == 0.040
    assert source == "recorded node durations"
    # Even if a caller summed the served call log, that is not the T327 latency.
    assert sum(call.seconds for call in bogus) == 198.0
    missing, missing_source = latency_of([Step("a", {"x": 1}), Step("b", {"x": 1})], calls=bogus)
    assert missing is None
    assert "unavailable" in missing_source
    assert "n/a" in format_path_cost(
        compare_path_cost(
            [_run("c", "respond_drift", ("a", "b"))],
            [_run("c", "respond_drift", ("a", "b"))],
        )
    )


def test_shorter_failing_run_does_not_set_best_path_or_convergence_shortest() -> None:
    """Test 3: best/shortest path is chosen only among runs that PASS the check."""
    passing = ("a", "b", "c")
    short_fail = ("a", "b")
    base = [_run("c1", "flow", passing, passed=True, duration_s=0.03)]
    head = [
        _run("c1", "flow", short_fail, passed=False, duration_s=0.01),
        _run("c1", "flow", passing, passed=True, duration_s=0.03),
    ]
    report = compare_path_cost(base, head)
    (row,) = report.slices
    assert row.head_best_steps == 3
    assert row.head_shortest_passing == 3
    # The failing 2-step run is not the shortest passing count: 3/2 would be 1.5.
    assert row.head_convergence != 1.5
    assert row.head_convergence == (3 / 2 + 3 / 3) / 2
    assert row.head_pass_rate == 0.5


def test_infra_incomplete_and_one_sided_cases_are_excluded_and_counted() -> None:
    """Test 4: infra, incomplete, and a case on only one side are left out and counted."""
    ok_base = _run("keep", "flow", ("a", "b"), duration_s=0.02)
    ok_head = _run("keep", "flow", ("a", "b"), duration_s=0.02)
    base = [
        ok_base,
        _run("infra", "flow", ("a",), infra=True, passed=None),
        _run("halt", "flow", ("a",), passed=None),
        _run("only-base", "flow", ("a", "b")),
    ]
    head = [
        ok_head,
        _run("infra", "flow", ("a",), infra=True, passed=None),
        _run("halt", "flow", ("a",), passed=None),
        _run("only-head", "flow", ("a", "b", "c")),
    ]
    report = compare_path_cost(base, head)
    (row,) = report.slices
    assert row.n == 1
    assert report.excluded_infra == 1
    assert report.excluded_incomplete == 1
    assert report.excluded_one_sided == 2
    text = format_path_cost(report)
    assert "infra" in text
    assert "incomplete" in text
    assert "one" in text.lower() or "only" in text.lower()


def test_old_cassette_loads_replays_and_cost_fields_do_not_change_hash_or_stale() -> None:
    """Test 5: a recording with no duration/tokens still loads; adding them does not change
    hash, fingerprint, or stale result."""
    text = DEMO_BASELINE.read_text(encoding="utf-8")
    recording = recording_from_json(text)
    assert all(
        step.duration is None and step.tokens is None
        for run in recording.runs
        for step in run.steps
    )
    import importlib.util

    spec = importlib.util.spec_from_file_location("demo_agent_graph_t327", DEMO_GRAPH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    graph = module.graph
    for cassette in recording.runs:
        replayed = replay_run(graph, cassette, serve=True, units=True)
        assert replayed.halt is None
        assert replayed.drifts == ()
    assert stale_parts(recording.parts, DEMO) == []
    assert changed_nodes(graph, recording.runs) == set()
    before_hash = recording_hash(text)
    before_codes = tuple(step.code for run in recording.runs for step in run.steps)
    before_stale = stale_parts(recording.parts, DEMO)

    body = json.loads(text)
    for run in body["runs"]:
        for step in run["steps"]:
            step["duration"] = 0.05
            step["tokens"] = 12
            for unit in step.get("units") or []:
                unit["duration"] = 0.01
                unit["tokens"] = 3
    with_cost = json.dumps(body, indent=2, sort_keys=True) + "\n"
    loaded = recording_from_json(with_cost)
    assert loaded.runs[0].steps[0].duration == 0.05
    assert loaded.runs[0].steps[0].tokens == 12
    assert recording_hash(with_cost) == before_hash
    after_codes = tuple(step.code for run in loaded.runs for step in run.steps)
    assert after_codes == before_codes
    assert stale_parts(loaded.parts, DEMO) == before_stale
    assert changed_nodes(graph, loaded.runs) == set()
    for cassette in loaded.runs:
        replayed = replay_run(graph, cassette, serve=True, units=True)
        assert replayed.drifts == ()
    # Round-trip a live record: omitted when absent on the old file; hash still ignores them.
    assert "duration" not in text
    written = recording_to_json(recording)
    assert recording_hash(written) == before_hash


_CODE_TAXONOMY = """\
version: 1
system: demo_agent
failure_modes:
  - id: respond_drift
    description: The run responds.
kpis:
  - name: respond_runs
    failure_mode: respond_drift
    node: respond
    judge: code
    description: Every run ends by responding.
    rubric: Did the run visit respond?
    check: {type: node_visited, node: respond}
"""

_FAIL_TAXONOMY = """\
version: 1
system: demo_agent
failure_modes:
  - id: respond_drift
    description: The run stays short.
kpis:
  - name: one_step
    failure_mode: respond_drift
    node: final
    judge: code
    description: The run takes at most one step.
    rubric: Did the run stay within one step?
    check: {type: max_steps, n: "1"}
"""


def test_path_run_from_cassette_does_not_assume_a_pass() -> None:
    """GAP A: a cassette has no verdict. Unknown pass is not True."""
    cassette = recording_from_json(DEMO_BASELINE.read_text(encoding="utf-8")).runs[0]
    run = path_run_from_cassette(cassette, "respond_drift")
    assert run.passed is None


def test_path_cost_cli_without_taxonomy_does_not_invent_a_pass(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """GAP A: with no check, pass rate and convergence stay unknown; runs are incomplete."""
    from lgcov.cli import main

    assert main(["path-cost", str(DEMO_BASELINE), str(DEMO_BASELINE)]) == 0
    out = capsys.readouterr().out
    assert "1.00" not in out
    assert "incomplete" in out
    assert "2 incomplete" in out or "incomplete" in out


def test_path_cost_cli_judges_code_checks_from_the_recording(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """GAP A: --taxonomy code checks judge the recording offline. A failing check is a fail."""
    from lgcov.cli import main

    passing = tmp_path / "pass.yaml"
    failing = tmp_path / "fail.yaml"
    passing.write_text(_CODE_TAXONOMY, encoding="utf-8")
    failing.write_text(_FAIL_TAXONOMY, encoding="utf-8")
    assert (
        main(
            [
                "path-cost",
                str(DEMO_BASELINE),
                str(DEMO_BASELINE),
                "--taxonomy",
                str(passing),
            ]
        )
        == 0
    )
    passed = capsys.readouterr().out
    assert "1.00 / 1.00" in passed
    assert (
        main(
            [
                "path-cost",
                str(DEMO_BASELINE),
                str(DEMO_BASELINE),
                "--taxonomy",
                str(failing),
            ]
        )
        == 0
    )
    failed = capsys.readouterr().out
    assert "0.00 / 0.00" in failed
    assert "1.00 / 1.00" not in failed


def test_path_cost_cli_fake_judge_is_unknown_not_a_pass(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """GAP A: a non-code KPI cannot be judged from the recording, so it is not a pass."""
    from lgcov.cli import main

    taxonomy = DEMO / "taxonomy.yaml"
    assert (
        main(
            [
                "path-cost",
                str(DEMO_BASELINE),
                str(DEMO_BASELINE),
                "--taxonomy",
                str(taxonomy),
            ]
        )
        == 0
    )
    out = capsys.readouterr().out
    assert "1.00 / 1.00" not in out
    assert "incomplete" in out


def test_duration_or_tokens_alone_do_not_count_as_a_cassette_edit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """GAP B: cassette-edit detection ignores duration and tokens; an output edit still counts."""
    import argparse

    from lgcov.cli import _cassettes_edited
    from lgcov.config import Config

    monkeypatch.chdir(tmp_path)
    text = DEMO_BASELINE.read_text(encoding="utf-8")
    base = tmp_path / "base" / "cassettes"
    head = tmp_path / "cassettes"
    base.mkdir(parents=True)
    head.mkdir()
    (base / "baseline.json").write_text(text, encoding="utf-8")
    body = json.loads(text)
    for run in body["runs"]:
        for step in run["steps"]:
            step["duration"] = 0.99
            step["tokens"] = 7
    (head / "baseline.json").write_text(json.dumps(body), encoding="utf-8")
    args = argparse.Namespace(policy_dir="base")
    cfg = Config(graph_entrypoint="graph.py:graph", cassette_dir="cassettes")
    assert not _cassettes_edited(args, cfg)
    body["runs"][0]["steps"][0]["output"] = {"needs_tool": False}
    (head / "baseline.json").write_text(json.dumps(body), encoding="utf-8")
    assert _cassettes_edited(args, cfg)


def test_paired_max_steps_counts_recorded_units_on_a_real_trace() -> None:
    """GAP C: L2 traces put tool units in nodes and also list tools. Count units once."""
    judge: Judge = PairedMaxSteps(KPI_)
    base = {
        "nodes": ["classify", "lookup_order.lookup", "lookup_order", "respond"],
        "tools": ["lookup"],
    }
    head = {
        "nodes": [
            "classify",
            "lookup_order.lookup",
            "lookup_order.extra",
            "lookup_order",
            "respond",
        ],
        "tools": ["lookup", "extra"],
    }
    verdict = judge.judge({}, {"trace": head, "base_trace": base})
    # One extra recorded unit. Adding len(tools) would count the tool names again.
    assert verdict.raw.get("delta_steps") == 1
    assert "head 5 steps, base 4 steps" in str(verdict.raw.get("reason", ""))
