"""Real LDR reflection graph: declared prompt, load if installed, search filter."""

from __future__ import annotations

import ast
import importlib.util
import sys
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
GRAPH = ROOT / "docs" / "benchmark" / "ldr81-reflect" / "graph.py"
STANDIN = ROOT / "tests" / "fixtures" / "propose_dogfood_ldr81" / "graph.py"


def _const(path: Path, name: str) -> str:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id == name:
                    value = ast.literal_eval(node.value)
                    if isinstance(value, str):
                        return value
    raise AssertionError(f"{path} has no string {name}")


def search_returned_results(run: dict[str, Any]) -> bool:
    for step in run.get("steps") or []:
        if isinstance(step, dict) and step.get("node") == "web_research":
            output = step.get("output")
            sources = output.get("sources_gathered") if isinstance(output, dict) else None
            return isinstance(sources, list) and any(str(item).strip() for item in sources)
    return False


def keep_first_with_search(recording: dict[str, Any], need: int = 74) -> dict[str, Any]:
    runs = recording.get("runs")
    if not isinstance(runs, list):
        raise ValueError("recording has no runs list")
    kept = [run for run in runs if isinstance(run, dict) and search_returned_results(run)]
    if len(kept) < need:
        raise ValueError(f"need {need} runs with search results, found {len(kept)}")
    out = dict(recording)
    out["runs"] = kept[:need]
    return out


def _run(hit: bool) -> dict[str, Any]:
    sources = ["* hit : https://example.invalid"] if hit else []
    output = {"sources_gathered": sources, "web_research_results": ["Sources:"]}
    return {
        "inputs": {"research_topic": "t"},
        "steps": [{"node": "web_research", "output": output}],
    }


def test_graph_file_exists_and_prompt_matches_agent() -> None:
    assert GRAPH.is_file()
    prompt = _const(GRAPH, "REFLECTION_INSTRUCTIONS")
    assert prompt == _const(STANDIN, "REFLECTION_INSTRUCTIONS")
    source = GRAPH.read_text(encoding="utf-8")
    assert "reflect_on_summary.system_prompt = REFLECTION_INSTRUCTIONS" in source


def test_graph_loads_when_package_present() -> None:
    pytest.importorskip("ollama_deep_researcher")
    spec = importlib.util.spec_from_file_location("ldr81_reflect_graph", GRAPH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["ldr81_reflect_graph"] = module
    spec.loader.exec_module(module)
    assert module.reflect_on_summary.system_prompt == module.REFLECTION_INSTRUCTIONS
    assert hasattr(module.graph, "stream")


def test_keep_first_74_runs_with_search_results() -> None:
    recording = {
        "schema": 2,
        "runs": [_run(False) for _ in range(10)] + [_run(True) for _ in range(80)],
    }
    kept = keep_first_with_search(recording, 74)
    assert len(kept["runs"]) == 74
    assert all(search_returned_results(run) for run in kept["runs"])
    with pytest.raises(ValueError, match="need 74"):
        keep_first_with_search({"runs": [_run(True) for _ in range(73)]}, 74)
