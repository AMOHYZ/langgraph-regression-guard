"""T291: pinned bench rows are INVALID on a search miss (G1), live DDGS (G3), or page hash (G6)."""

from __future__ import annotations

import hashlib
import json
import shutil
from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path

import pytest
from markdownify import markdownify

from lgcov.attribution import Result, Score, micro, render_markdown, results_json, score
from lgcov.cli import main
from lgcov.page_stub import write_page_cache
from lgcov.search_stub import LDR81, RECORD_ENV, default_fixture

PAGE_RECORD_ENV = "LGCOV_PAGE_RECORD"
PAGE_URL = "https://example.invalid/article"

FIXTURES = Path(__file__).resolve().parent / "fixtures"
SAVED_RUNS = FIXTURES / "bench_runs"
BENCH_DOCS = Path(__file__).resolve().parents[1] / "docs" / "benchmark"

SWALLOW_GRAPH = """\
from typing import TypedDict

from langgraph.graph import END, START, StateGraph


def duckduckgo_search(query: str) -> object:
    try:
        from duckduckgo_search import DDGS

        with DDGS() as ddgs:
            return ddgs.text(query)
    except Exception:
        return {"results": []}


class S(TypedDict, total=False):
    q: str
    hits: object


def research(state: S) -> S:
    return {"hits": duckduckgo_search(state["q"])}


g = StateGraph(S)
g.add_node("research", research)
g.add_edge(START, "research")
g.add_edge("research", END)
graph = g.compile()
"""

LIVE_GRAPH = """\
from typing import TypedDict

import duckduckgo_search as ddg
from langgraph.graph import END, START, StateGraph


class S(TypedDict, total=False):
    q: str
    hits: object


def research(state: S) -> S:
    ddg._Live()
    return {"hits": []}


g = StateGraph(S)
g.add_node("research", research)
g.add_edge(START, "research")
g.add_edge("research", END)
graph = g.compile()
"""

DDGS_MOD = """\
class DDGS:
    def __init__(self, *args: object, **kwargs: object) -> None:
        pass

    def __enter__(self) -> "DDGS":
        return self

    def __exit__(self, *args: object) -> bool:
        return False

    def text(self, query: str, *args: object, **kwargs: object) -> object:
        return [{"title": query}]


_Live = DDGS
"""

YAML = """\
graph: graph.py:graph
base_patch: base.py
head_patch: head.py
cases:
  - {q: hello}
expected:
  root: []
  propagated: []
"""

PAGE_YAML = f"""\
graph: graph.py:graph
base_patch: base.py
head_patch: head.py
cases:
  - {{url: {PAGE_URL}}}
expected:
  root: []
  propagated: []
"""

PAGE_GRAPH = """\
from typing import TypedDict
import os

import httpx
from langgraph.graph import END, START, StateGraph


def _fake_page(request: httpx.Request) -> httpx.Response:
    mode = os.environ.get("LGCOV_PAGE_FAKE", "stable")
    if mode == "403":
        return httpx.Response(403, content=b"forbidden")
    if mode == "mismatch":
        body = b"base-body" if os.environ.get("LGCOV_BENCH_SIDE") == "base" else b"head-body"
        return httpx.Response(200, content=body)
    return httpx.Response(200, content=b"stable-body")


class S(TypedDict, total=False):
    url: str
    body: object


def fetch(state: S) -> S:
    try:
        transport = httpx.MockTransport(_fake_page)
        with httpx.Client(transport=transport) as client:
            response = client.get(state["url"])
            response.raise_for_status()
            return {"body": response.content}
    except Exception:
        return {"body": None}


g = StateGraph(S)
g.add_node("fetch", fetch)
g.add_edge(START, "fetch")
g.add_edge("fetch", END)
graph = g.compile()
"""


def _result(name: str, invalid: tuple[str, ...] = ()) -> Result:
    found = {"b"}
    expected = {"b"}
    return Result(
        name,
        found_root=tuple(sorted(found)),
        found_propagated=("c",),
        root=score(found, expected),
        propagated=score({"c"}, {"c"}),
        seconds=0.25,
        expected_root=tuple(sorted(expected)),
        expected_propagated=("c",),
        invalid=invalid,
    )


def _bench(tmp_path: Path, *args: str) -> tuple[int, dict[str, object], str]:
    md, results = tmp_path / "benchmark.md", tmp_path / "results.json"
    code = main(["bench", *args, "--out", str(md), "--json", str(results)])
    raw: object = json.loads(results.read_text(encoding="utf-8"))
    assert isinstance(raw, dict)
    return code, raw, md.read_text(encoding="utf-8")


def _rows(results: Mapping[str, object]) -> dict[str, dict[str, object]]:
    rows = results["benchmarks"]
    assert isinstance(rows, list)
    out: dict[str, dict[str, object]] = {}
    for raw in rows:
        assert isinstance(raw, dict)
        out[str(raw["name"])] = raw
    return out


def _pinned_row(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, graph: str, fixture: Mapping[str, object]
) -> Path:
    monkeypatch.delenv(RECORD_ENV, raising=False)
    vendor = tmp_path / "vendor"
    pkg = vendor / "duckduckgo_search"
    pkg.mkdir(parents=True)
    (pkg / "__init__.py").write_text(DDGS_MOD, encoding="utf-8")
    monkeypatch.setenv("PYTHONPATH", str(vendor))
    fixture_path = tmp_path / "search.json"
    fixture_path.write_text(json.dumps(fixture) + "\n", encoding="utf-8")
    monkeypatch.setenv("LGCOV_SEARCH_FIXTURE", str(fixture_path))
    monkeypatch.delenv(PAGE_RECORD_ENV, raising=False)
    folder = tmp_path / "rows"
    folder.mkdir()
    (folder / "base.py").write_text(graph, encoding="utf-8")
    (folder / "head.py").write_text(graph, encoding="utf-8")
    (folder / f"{LDR81}.yaml").write_text(YAML, encoding="utf-8")
    return folder


def _page_row(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    page_fixture: Mapping[str, object],
    fake: str,
) -> Path:
    folder = _pinned_row(tmp_path, monkeypatch, PAGE_GRAPH, {"by_query": {"unused": []}})
    (folder / f"{LDR81}.yaml").write_text(PAGE_YAML, encoding="utf-8")
    path = tmp_path / "pages.json"
    path.write_text(json.dumps(page_fixture) + "\n", encoding="utf-8")
    cache = tmp_path / "page-cache"
    cache.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("LGCOV_PAGE_FIXTURE", str(path))
    monkeypatch.setenv("LGCOV_PAGE_CACHE_DIR", str(cache))
    monkeypatch.setenv("LGCOV_PAGE_FAKE", fake)
    return folder


def _seed_page_body(tmp_path: Path, url: str, body: str, *, status: int = 200) -> None:
    class _Resp:
        status_code = status
        text = body
        headers = {"content-type": "text/html; charset=utf-8"}
        encoding = "utf-8"

    write_page_cache(url, _Resp(), tmp_path / "page-cache")


@pytest.mark.slow
def test_swallowed_search_miss_invalidates_the_pinned_row(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = _pinned_row(tmp_path, monkeypatch, SWALLOW_GRAPH, {"by_query": {}})
    keep = tmp_path / "kept"
    code, results, md = _bench(tmp_path, str(folder), "--keep-runs", str(keep))
    row = _rows(results)[LDR81]
    assert code == 2
    reasons = row["invalid"]
    assert isinstance(reasons, list) and reasons
    assert any("G1" in str(r) and "hello" in str(r) for r in reasons)
    root = row["root"]
    assert isinstance(root, dict) and root["tp"] == 0 and root["fn"] == 0
    assert "## INVALID" in md
    assert md.index("## INVALID") < md.index("| benchmark |")
    assert "G1" in md and "hello" in md
    assert "| **micro** | — | — |" in md
    saved: object = json.loads((keep / LDR81 / "grounding.json").read_text(encoding="utf-8"))
    assert isinstance(saved, dict)
    misses = saved["misses"]
    assert isinstance(misses, list) and "hello" in misses


@pytest.mark.slow
def test_live_ddgs_on_a_pinned_row_is_invalid(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = _pinned_row(
        tmp_path, monkeypatch, LIVE_GRAPH, {"by_query": {"hello": [{"title": "x"}]}}
    )
    code, results, md = _bench(tmp_path, str(folder))
    row = _rows(results)[LDR81]
    assert code == 2
    reasons = row["invalid"]
    assert isinstance(reasons, list) and any("G3" in str(r) for r in reasons)
    assert "| **micro** | — | — |" in md
    assert "G3" in md


def test_from_runs_of_committed_81_checks_grounding_and_scores_unchanged(tmp_path: Path) -> None:
    code, results, md = _bench(
        tmp_path, str(BENCH_DOCS), "--only", LDR81, "--from-runs", str(SAVED_RUNS)
    )
    assert code == 0
    row = _rows(results)[LDR81]
    assert row["invalid"] == []
    assert row["grounding"] == "checked, VALID"
    assert "grounding: checked, VALID" in md
    assert row["root"] == {"tp": 0, "fp": 0, "fn": 3, "precision": 0.0, "recall": 0.0, "f1": 0.0}
    assert row["found_root"] == []
    by_query = json.loads(default_fixture().read_text(encoding="utf-8"))["by_query"]
    empty = sum(1 for v in by_query.values() if v == [])
    assert empty == 3 and len(by_query) == 7
    assert "3 of 7" in md


def test_unpinned_from_runs_is_not_checked_and_scores_unchanged(tmp_path: Path) -> None:
    code, results, md = _bench(
        tmp_path,
        str(BENCH_DOCS),
        "--only",
        "open_deep_research-163",
        "--from-runs",
        str(SAVED_RUNS),
    )
    assert code == 0
    row = _rows(results)["open_deep_research-163"]
    assert row["invalid"] == []
    assert row["grounding"] == "not checked"
    assert "grounding: not checked" in md
    assert row["root"] == {"tp": 0, "fp": 0, "fn": 6, "precision": 0.0, "recall": 0.0, "f1": 0.0}


def test_from_runs_grounding_json_miss_is_invalid_without_one_is_not_rechecked(
    tmp_path: Path,
) -> None:
    copied = tmp_path / "runs"
    shutil.copytree(SAVED_RUNS, copied)
    (copied / LDR81 / "grounding.json").write_text(
        json.dumps(
            {
                "misses": ["absent query"],
                "live_constructions": 0,
                "page_hashes": {},
            }
        )
        + "\n",
        encoding="utf-8",
    )
    code, results, md = _bench(
        tmp_path, str(BENCH_DOCS), "--only", LDR81, "--from-runs", str(copied)
    )
    assert code == 2
    row = _rows(results)[LDR81]
    reasons = row["invalid"]
    assert isinstance(reasons, list)
    assert any("G1" in str(r) and "absent query" in str(r) for r in reasons)
    assert "## INVALID" in md
    assert md.index("## INVALID") < md.index("| benchmark |")
    assert "| **micro** | — | — |" in md

    (copied / LDR81 / "grounding.json").unlink()
    clean = tmp_path / "clean.md"
    clean_json = tmp_path / "clean.json"
    clean_code = main(
        [
            "bench",
            str(BENCH_DOCS),
            "--only",
            LDR81,
            "--from-runs",
            str(copied),
            "--out",
            str(clean),
            "--json",
            str(clean_json),
        ]
    )
    assert clean_code == 0
    saved: object = json.loads(clean_json.read_text(encoding="utf-8"))
    assert isinstance(saved, dict)
    benches = saved["benchmarks"]
    assert isinstance(benches, list)
    matching = [r for r in benches if isinstance(r, dict) and r.get("name") == LDR81]
    assert len(matching) == 1
    ok = matching[0]
    assert ok["invalid"] == []
    assert ok["grounding"] == "not re-checked (saved runs)"
    assert "grounding: not re-checked (saved runs)" in clean.read_text(encoding="utf-8")


def test_invalid_rows_are_left_out_of_scores_and_print_above_the_table() -> None:
    scored = _result("linear")
    bad = replace(
        _result(LDR81),
        invalid=("G1: search miss during replay: `hello`",),
        root=Score(0, 0, 0),
    )
    assert micro([scored, bad], "root") == micro([scored], "root")
    md = render_markdown([scored, bad], "lgcov bench", "2026-12-03")
    assert md.index("## INVALID") < md.index("| benchmark |")
    assert "1 row INVALID" in md
    assert f"`{LDR81}`" in md
    assert "G1" in md
    assert f"| {LDR81} | — | — |" in md
    [saved] = json.loads(results_json([bad]))["benchmarks"]
    assert saved["invalid"] == ["G1: search miss during replay: `hello`"]


def _page_sha(body: bytes) -> str:
    converted = markdownify(body.decode("utf-8"))
    assert isinstance(converted, str)
    return hashlib.sha256(converted.encode("utf-8")).hexdigest()


@pytest.mark.slow
def test_mismatched_page_body_invalidates_the_pinned_row(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Replay serves cache; a body whose markdownify hash ≠ the pin is INVALID G6.
    fixture = {
        "by_url": {PAGE_URL: {"status": 200, "sha256": _page_sha(b"head-body")}},
    }
    folder = _page_row(tmp_path, monkeypatch, fixture, "stable")
    _seed_page_body(tmp_path, PAGE_URL, "base-body")
    keep = tmp_path / "kept"
    code, results, md = _bench(tmp_path, str(folder), "--keep-runs", str(keep), "--live")
    row = _rows(results)[LDR81]
    assert code == 2
    reasons = row["invalid"]
    assert isinstance(reasons, list) and any("G6" in str(r) for r in reasons)
    assert "## INVALID" in md
    saved: object = json.loads((keep / LDR81 / "grounding.json").read_text(encoding="utf-8"))
    assert isinstance(saved, dict)
    hashes = saved["page_hashes"]
    assert isinstance(hashes, dict)
    entry = hashes[PAGE_URL]
    assert entry == {"status": 200, "sha256": _page_sha(b"base-body")}
    dumped = json.dumps(saved)
    assert "<html" not in dumped and "<!DOCTYPE" not in dumped
    assert "base-body" not in dumped and "head-body" not in dumped


@pytest.mark.slow
def test_unknown_page_url_invalidates_the_pinned_row(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = _page_row(tmp_path, monkeypatch, {"by_url": {}}, "stable")
    code, results, md = _bench(tmp_path, str(folder), "--live")
    row = _rows(results)[LDR81]
    assert code == 2
    reasons = row["invalid"]
    assert isinstance(reasons, list)
    assert any("G6" in str(r) and PAGE_URL in str(r) for r in reasons)
    assert "## INVALID" in md


@pytest.mark.slow
def test_matching_403_page_is_valid_and_scores_unchanged(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fixture = {"by_url": {PAGE_URL: {"status": 403}}}
    folder = _page_row(tmp_path, monkeypatch, fixture, "403")
    code, results, md = _bench(tmp_path, str(folder), "--live")
    assert code == 0
    row = _rows(results)[LDR81]
    assert row["invalid"] == []
    assert row["root"] == {
        "tp": 0,
        "fp": 0,
        "fn": 0,
        "precision": 1.0,
        "recall": 1.0,
        "f1": 1.0,
    }
    assert "G6" not in md


@pytest.mark.slow
def test_reused_keep_folder_starts_with_empty_page_ledgers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """T291 G6: a run that failed before base.json keeps its ledger; the next run in that
    folder must not read the old fetch as the page changing within its own side."""
    fixture = {"by_url": {PAGE_URL: {"status": 403}}}
    folder = _page_row(tmp_path, monkeypatch, fixture, "403")
    keep = tmp_path / "kept"
    (keep / LDR81).mkdir(parents=True)
    old = {"url": PAGE_URL, "status": 200, "sha256": "0" * 64}
    (keep / LDR81 / "page-hashes-base.jsonl").write_text(json.dumps(old) + "\n", encoding="utf-8")
    code, results, md = _bench(tmp_path, str(folder), "--live", "--keep-runs", str(keep))
    assert _rows(results)[LDR81]["invalid"] == []
    assert code == 0
    assert "G6" not in md


@pytest.mark.slow
def test_reused_keep_folder_starts_with_no_search_misses(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """T291: a run that failed early keeps its search-miss ledger; the next clean run in that
    folder must not read it as G1. The row also reports pinned pages with status 0."""
    down = "https://example.invalid/down"
    fixture = {"by_url": {PAGE_URL: {"status": 403}, down: {"status": 0}}}
    folder = _page_row(tmp_path, monkeypatch, fixture, "403")
    here = tmp_path / "kept" / LDR81
    here.mkdir(parents=True)
    (here / "search-misses.jsonl").write_text(json.dumps(["left over"]) + "\n", encoding="utf-8")
    code, results, md = _bench(tmp_path, str(folder), "--live", "--keep-runs", str(here.parent))
    row = _rows(results)[LDR81]
    assert row["invalid"] == []
    assert code == 0
    assert (row["pages_status_0"], row["pages_total"]) == (1, 2)
    assert "pinned pages with status 0: 1 of 2" in md
    saved: object = json.loads((here / "grounding.json").read_text(encoding="utf-8"))
    assert isinstance(saved, dict) and (saved["pages_status_0"], saved["pages_total"]) == (1, 2)


@pytest.mark.slow
def test_unstable_page_pin_stays_valid_when_live_hash_differs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fixture = {"by_url": {PAGE_URL: {"status": 200, "reason": "unstable"}}}
    folder = _page_row(tmp_path, monkeypatch, fixture, "mismatch")
    _seed_page_body(tmp_path, PAGE_URL, "either-body")
    keep = tmp_path / "kept"
    code, results, md = _bench(tmp_path, str(folder), "--keep-runs", str(keep), "--live")
    row = _rows(results)[LDR81]
    assert code == 0
    assert row["invalid"] == []
    assert row["grounding"] == "partially grounded"
    assert row["pages_unstable"] == 1
    assert "unstable pages: 1" in md
    assert "partially grounded" in md
    assert "## INVALID" not in md
    saved: object = json.loads((keep / LDR81 / "grounding.json").read_text(encoding="utf-8"))
    assert isinstance(saved, dict)
    assert saved["pages_unstable"] == 1


def test_from_runs_page_hash_mismatch_is_invalid(tmp_path: Path) -> None:
    copied = tmp_path / "runs"
    shutil.copytree(SAVED_RUNS, copied)
    (copied / LDR81 / "grounding.json").write_text(
        json.dumps(
            {
                "misses": [],
                "live_constructions": 0,
                "page_hashes": {
                    PAGE_URL: {"status": 200, "sha256": "deadbeef"},
                },
            }
        )
        + "\n",
        encoding="utf-8",
    )
    code, results, md = _bench(
        tmp_path, str(BENCH_DOCS), "--only", LDR81, "--from-runs", str(copied)
    )
    assert code == 2
    row = _rows(results)[LDR81]
    reasons = row["invalid"]
    assert isinstance(reasons, list)
    assert any("G6" in str(r) for r in reasons)
    assert "## INVALID" in md


@pytest.mark.parametrize("matching", [True, False], ids=["matches-pin", "mismatches-pin"])
def test_from_runs_checks_saved_page_hashes_against_the_pin(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, matching: bool
) -> None:
    copied = tmp_path / "runs"
    shutil.copytree(SAVED_RUNS / LDR81, copied / LDR81)
    pinned = _page_sha(b"pinned body")
    fixture = tmp_path / "pages.json"
    fixture.write_text(
        json.dumps({"by_url": {PAGE_URL: {"status": 200, "sha256": pinned}}}), encoding="utf-8"
    )
    monkeypatch.setenv("LGCOV_PAGE_FIXTURE", str(fixture))
    monkeypatch.setenv("LGCOV_PAGE_CACHE_DIR", str(tmp_path / "absent-cache"))
    monkeypatch.setenv(PAGE_RECORD_ENV, "1")
    digest = pinned if matching else _page_sha(b"different body")
    pages = {PAGE_URL: {"status": 200, "sha256": digest}}
    (copied / LDR81 / "grounding.json").write_text(
        json.dumps({"page_hashes": pages, "page_hashes_base": pages, "page_hashes_head": pages}),
        encoding="utf-8",
    )

    code, results, md = _bench(
        tmp_path, str(BENCH_DOCS), "--only", LDR81, "--from-runs", str(copied)
    )
    row = _rows(results)[LDR81]
    if matching:
        assert code == 0
        assert row["invalid"] == []
        assert row["grounding"] == "checked, VALID"
        assert "grounding: checked, VALID" in md
    else:
        assert code == 2
        assert row["invalid"] == [f"G6: page hash mismatch vs fixture `{PAGE_URL}`"]
        assert "## INVALID" in md
        assert "grounding: checked, VALID" not in md
