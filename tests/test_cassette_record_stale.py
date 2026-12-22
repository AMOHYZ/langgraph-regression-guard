"""T331: `lgcov cassette record-stale` re-records, lists I/O diffs, writes only with --write."""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from lgcov.cli import main

AB_GRAPH = """\
from typing import TypedDict

from langgraph.graph import END, START, StateGraph


class S(TypedDict, total=False):
    a: str
    b: str


def a(state: S) -> S:
    return {"a": "A1"}


def b(state: S) -> S:
    return {"b": "B1"}


g = StateGraph(S)
g.add_node("a", a)
g.add_node("b", b)
g.add_edge(START, "a")
g.add_edge("a", "b")
g.add_edge("b", END)
graph = g.compile()
"""

LOOP_GRAPH = """\
from typing import TypedDict

from langgraph.graph import END, START, StateGraph


class S(TypedDict, total=False):
    n: int
    w: str


def bump(state: S) -> S:
    return {"n": state.get("n", 0) + 1}


def worker(state: S) -> S:
    n = state.get("n", 0)
    return {"w": "W1" if n == 1 else "W2"}


def route(state: S) -> str:
    return "bump" if state.get("n", 0) < 2 else END


g = StateGraph(S)
g.add_node("bump", bump)
g.add_node("worker", worker)
g.add_edge(START, "bump")
g.add_edge("bump", "worker")
g.add_conditional_edges("worker", route, ["bump", END])
graph = g.compile()
"""

NONCE_GRAPH = """\
from typing import TypedDict

from langgraph.graph import END, START, StateGraph


class S(TypedDict, total=False):
    a: str
    meta: dict[str, str]


def a(state: S) -> S:
    return {"a": "A1", "meta": {"nonce": "n1"}}


g = StateGraph(S)
g.add_node("a", a)
g.add_edge(START, "a")
g.add_edge("a", END)
graph = g.compile()
"""

STAMP_GRAPH = """\
from typing import TypedDict

from langgraph.graph import END, START, StateGraph


class S(TypedDict, total=False):
    a: str


def a(state: S) -> S:
    return {"a": "seen at 2026-01-01T00:00:00Z"}


g = StateGraph(S)
g.add_node("a", a)
g.add_edge(START, "a")
g.add_edge("a", END)
graph = g.compile()
"""


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _project(
    tmp_path: Path, source: str, extra_yaml: str = "", inputs: str = "[{}]"
) -> tuple[Path, Path]:
    graph = tmp_path / "graph.py"
    graph.write_text(source, encoding="utf-8")
    cfg = tmp_path / "lgcov.yaml"
    cfg.write_text(
        f"graph_entrypoint: {graph}:graph\ncassette_dir: {tmp_path / 'cassettes'}\n{extra_yaml}",
        encoding="utf-8",
    )
    inp = tmp_path / "inputs.json"
    inp.write_text(inputs, encoding="utf-8")
    assert main(["record", "--config", str(cfg), "--inputs", str(inp)]) == 0
    return cfg, tmp_path / "cassettes" / "baseline.json"


def _record_stale(cfg: Path, *extra: str) -> int:
    return main(["cassette", "record-stale", "--config", str(cfg), *extra])


def test_record_stale_lists_changed_node_and_field_without_writing(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    cfg, baseline = _project(tmp_path, AB_GRAPH, inputs="[{}, {}]")
    (tmp_path / "graph.py").write_text(AB_GRAPH.replace("B1", "B2"), encoding="utf-8")
    before = baseline.read_bytes()
    digest = _sha256(baseline)
    capsys.readouterr()
    code = _record_stale(cfg)
    out = capsys.readouterr().out
    assert code == 0
    assert "`b`" in out or " b " in f" {out} "
    assert "/b" in out
    assert digest in out
    assert baseline.read_bytes() == before


def test_record_stale_second_visit_only_lists_occurrence_2(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    cfg, baseline = _project(tmp_path, LOOP_GRAPH)
    (tmp_path / "graph.py").write_text(LOOP_GRAPH.replace('"W2"', '"W2b"'), encoding="utf-8")
    before = baseline.read_bytes()
    capsys.readouterr()
    assert _record_stale(cfg) == 0
    out = capsys.readouterr().out
    worker_rows = [line for line in out.splitlines() if "worker" in line]
    assert worker_rows, out
    assert any("occurrence 2" in line for line in worker_rows)
    assert not any("occurrence 1" in line for line in worker_rows)
    assert "/w" in out
    assert baseline.read_bytes() == before


def test_record_stale_ignore_paths_hides_configured_field(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    extra = "ignore_paths: [/meta/nonce]\n"
    cfg, baseline = _project(tmp_path, NONCE_GRAPH, extra_yaml=extra)
    (tmp_path / "graph.py").write_text(NONCE_GRAPH.replace("n1", "n2"), encoding="utf-8")
    before = baseline.read_bytes()
    capsys.readouterr()
    assert _record_stale(cfg) == 0
    out = capsys.readouterr().out
    assert "/meta/nonce" not in out
    assert baseline.read_bytes() == before


def test_record_stale_without_ignore_paths_lists_nonce(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    cfg, _baseline = _project(tmp_path, NONCE_GRAPH)
    (tmp_path / "graph.py").write_text(NONCE_GRAPH.replace("n1", "n2"), encoding="utf-8")
    capsys.readouterr()
    assert _record_stale(cfg) == 0
    assert "/meta/nonce" in capsys.readouterr().out


def test_record_stale_mask_volatile_in_key_hides_timestamp(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    extra = "mask_volatile_in_key: true\n"
    cfg, baseline = _project(tmp_path, STAMP_GRAPH, extra_yaml=extra)
    changed = STAMP_GRAPH.replace("2026-01-01T00:00:00Z", "2026-06-01T12:00:00Z")
    (tmp_path / "graph.py").write_text(changed, encoding="utf-8")
    before = baseline.read_bytes()
    capsys.readouterr()
    assert _record_stale(cfg) == 0
    out = capsys.readouterr().out
    assert "2026-06-01" not in out
    assert "/a" not in out
    assert baseline.read_bytes() == before


def test_record_stale_without_mask_volatile_lists_timestamp(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    cfg, _baseline = _project(tmp_path, STAMP_GRAPH)
    changed = STAMP_GRAPH.replace("2026-01-01T00:00:00Z", "2026-06-01T12:00:00Z")
    (tmp_path / "graph.py").write_text(changed, encoding="utf-8")
    capsys.readouterr()
    assert _record_stale(cfg) == 0
    assert "/a" in capsys.readouterr().out


def test_record_stale_unchanged_graph_does_not_list_duration_or_tokens(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    cfg, baseline = _project(tmp_path, AB_GRAPH)
    before = baseline.read_bytes()
    capsys.readouterr()
    assert _record_stale(cfg) == 0
    out = capsys.readouterr().out.lower()
    assert "duration" not in out
    assert "tokens" not in out
    assert baseline.read_bytes() == before


def test_record_stale_write_updates_baseline_and_stamps_change_record(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    cfg, baseline = _project(tmp_path, AB_GRAPH)
    (tmp_path / "graph.py").write_text(AB_GRAPH.replace("B1", "B2"), encoding="utf-8")
    capsys.readouterr()
    assert _record_stale(cfg, "--write") == 0
    text = baseline.read_text(encoding="utf-8")
    assert '"B2"' in text
    assert (tmp_path / "change-record.json").is_file()
