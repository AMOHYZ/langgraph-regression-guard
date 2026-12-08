"""T101-B: DuckDuckGo pin for local-deep-researcher-81 only (bench, not Schema 2 units)."""

from __future__ import annotations

import hashlib
import json
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from types import ModuleType
from typing import Literal

import pytest

from lgcov.cli import _load_graph
from lgcov.search_stub import (
    LDR81,
    RECORD_ENV,
    SearchGrounding,
    SearchStore,
    SearchStubClosed,
    default_fixture,
    install_ldr81_search,
    maybe_install_from_env,
    pin_search,
    read_grounding,
    should_pin,
    wrap_search,
    write_grounding,
)

GRAPH_PY = """\
from typing import TypedDict

from langgraph.graph import END, START, StateGraph

from ollama_deep_researcher.utils import DDGS


class S(TypedDict, total=False):
    q: str
    hits: object


def research(state: S) -> S:
    with DDGS() as ddgs:
        return {"hits": ddgs.text(state["q"])}


g = StateGraph(S)
g.add_node("research", research)
g.add_edge(START, "research")
g.add_edge("research", END)
graph = g.compile()
"""


class _BoomDDGS:
    """Stand-in for live DuckDuckGo: constructing it is a test failure."""

    constructions = 0

    def __init__(self, *args: object, **kwargs: object) -> None:
        type(self).constructions += 1
        raise AssertionError("live DDGS constructed")

    def __enter__(self) -> _BoomDDGS:
        return self

    def __exit__(self, *args: object) -> Literal[False]:
        return False

    def text(self, query: str, *args: object, **kwargs: object) -> object:
        return [{"title": query}]


@contextmanager
def _fake_ddgs_packages(cls: type[object]) -> Iterator[None]:
    names = ("duckduckgo_search", "ddgs")
    previous = {name: sys.modules.get(name) for name in names}
    for name in names:
        mod = ModuleType(name)
        setattr(mod, "DDGS", cls)  # noqa: B010
        sys.modules[name] = mod
    try:
        yield
    finally:
        for name, old in previous.items():
            if old is None:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = old


def _ldr_tree(tmp_path: Path) -> Path:
    src = tmp_path / "src"
    pkg = src / "ollama_deep_researcher"
    pkg.mkdir(parents=True)
    (pkg / "__init__.py").write_text("", encoding="utf-8")
    (pkg / "utils.py").write_text("from duckduckgo_search import DDGS\n", encoding="utf-8")
    (pkg / "graph.py").write_text(GRAPH_PY, encoding="utf-8")
    return pkg


def _drop_ollama_modules() -> None:
    for name in list(sys.modules):
        if name == "ollama_deep_researcher" or name.startswith("ollama_deep_researcher."):
            del sys.modules[name]
        if name in {"graph", "utils"}:
            del sys.modules[name]


def test_later_run_with_the_same_query_does_not_call_live_search(tmp_path: Path) -> None:
    calls: list[str] = []

    def live(query: str, **_kwargs: object) -> dict[str, object]:
        calls.append(query)
        return {"results": [{"title": "Paris", "url": "https://example.test", "content": "c"}]}

    store = SearchStore(tmp_path / "ddg.json", record=True)
    search = wrap_search(store, live)
    first = search("capital of France")
    assert calls == ["capital of France"]
    second = search("capital of France")
    assert calls == ["capital of France"]
    assert (
        second
        == first
        == {"results": [{"title": "Paris", "url": "https://example.test", "content": "c"}]}
    )
    assert store.session_misses == ("capital of France",)


def test_unknown_head_query_records_a_search_miss_then_stores_the_live_result(
    tmp_path: Path,
) -> None:
    def live(query: str, **_kwargs: object) -> dict[str, object]:
        return {"results": [{"title": query, "url": "https://example.test", "content": query}]}

    store = SearchStore(tmp_path / "ddg.json", record=True)
    search = wrap_search(store, live)
    search("base query")
    assert store.session_misses == ("base query",)

    later = SearchStore(tmp_path / "ddg.json", record=True)
    head = wrap_search(later, live)
    out = head("head-only query")
    assert later.session_misses == ("head-only query",)
    assert out == {
        "results": [
            {
                "title": "head-only query",
                "url": "https://example.test",
                "content": "head-only query",
            }
        ]
    }
    replayed = head("head-only query")
    assert later.session_misses == ("head-only query",)
    assert replayed == out
    stored = SearchStore(tmp_path / "ddg.json").payload("head-only query")
    assert stored == out


def test_pin_is_only_for_local_deep_researcher_81() -> None:
    assert should_pin(LDR81) is True
    assert should_pin("open_deep_research-163") is False
    assert should_pin("gemini-fullstack-90") is False


def test_install_patches_duckduckgo_search_on_the_agent_modules(tmp_path: Path) -> None:
    calls: list[str] = []

    def live(query: str, **_kwargs: object) -> dict[str, object]:
        calls.append(query)
        return {"results": [{"title": "live"}]}

    utils = ModuleType("ollama_deep_researcher.utils")
    setattr(utils, "duckduckgo_search", live)  # noqa: B010
    graph = ModuleType("ollama_deep_researcher.graph")
    setattr(graph, "duckduckgo_search", live)  # noqa: B010
    names = (utils.__name__, graph.__name__)
    previous = {name: sys.modules.get(name) for name in names}
    sys.modules[utils.__name__] = utils
    sys.modules[graph.__name__] = graph
    try:
        store = SearchStore(tmp_path / "ddg.json", record=True)
        assert install_ldr81_search(store, modules=(utils, graph)) == 2
        search_utils = getattr(utils, "duckduckgo_search")  # noqa: B009
        search_graph = getattr(graph, "duckduckgo_search")  # noqa: B009
        assert callable(search_utils) and callable(search_graph)
        pinned = search_utils("q")
        assert pinned == {"results": [{"title": "live"}]}
        assert search_graph("q") == pinned
        assert calls == ["q"]
    finally:
        for name, old in previous.items():
            if old is None:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = old


def test_pin_search_refuses_a_non_ldr81_name(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="local-deep-researcher-81"):
        pin_search("open_deep_research-163", tmp_path / "x.json")


def test_record_ldr_81_script_installs_clone_deps_and_imports_before_aa() -> None:
    text = (Path(__file__).resolve().parents[1] / "scripts" / "record-ldr-81.sh").read_text(
        encoding="utf-8"
    )
    sync = text.find("\nuv sync\n")
    install = text.find('uv pip install -e "$CLONE"')
    check = text.find(
        "uv run --no-sync python -c "
        "'import langchain_ollama; from ollama_deep_researcher.graph import graph'"
    )
    aa = text.find("A/A:")
    assert sync != -1
    assert install != -1
    assert check != -1
    assert 0 <= sync < install < check < aa
    assert text.count("\nuv sync\n") == 1
    after_install = text[install:]
    run_lines = [
        line.strip() for line in after_install.splitlines() if line.strip().startswith("uv run ")
    ]
    assert run_lines
    for line in run_lines:
        assert line.startswith("uv run --no-sync "), line
    assert RECORD_ENV in text
    assert "fail closed" in text.lower() or "fail-closed" in text.lower()


def test_missing_query_fails_closed_and_does_not_call_live(tmp_path: Path) -> None:
    calls: list[str] = []

    def live(query: str, **_kwargs: object) -> dict[str, object]:
        calls.append(query)
        return {"results": [{"title": query}]}

    store = SearchStore(tmp_path / "ddg.json")
    search = wrap_search(store, live)
    with pytest.raises(SearchStubClosed, match=r"INVALID.*not in the fixture") as caught:
        search("capital of France")
    assert "capital of France" in str(caught.value)
    assert calls == []
    assert store.session_misses == ("capital of France",)
    assert store.payload("capital of France") is None


def test_record_mode_stores_a_live_miss_then_replays(tmp_path: Path) -> None:
    def live(query: str, **_kwargs: object) -> dict[str, object]:
        return {"results": [{"title": query}]}

    store = SearchStore(tmp_path / "ddg.json", record=True)
    search = wrap_search(store, live)
    out = search("head-only query")
    assert store.session_misses == ("head-only query",)
    assert search("head-only query") == out
    assert SearchStore(tmp_path / "ddg.json").payload("head-only query") == out


def test_record_mode_env_enables_live_on_miss(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(RECORD_ENV, "1")
    calls: list[str] = []

    def live(query: str, **_kwargs: object) -> dict[str, object]:
        calls.append(query)
        return {"results": [{"title": "live"}]}

    store = SearchStore(tmp_path / "ddg.json")
    wrap_search(store, live)("q")
    assert calls == ["q"]
    assert store.session_misses == ("q",)


COMMITTED_LDR81_FIXTURE_SHA256 = "4b40ba2b21a51590f1e9329a493ab251f1a4b707838608b6e5a3e166f1baa776"


def test_committed_ldr81_fixture_has_seven_queries_and_fails_closed_on_miss() -> None:
    path = default_fixture()
    store = SearchStore(path)
    raw: object = json.loads(path.read_text(encoding="utf-8"))
    assert isinstance(raw, dict)
    by_query = raw.get("by_query")
    assert isinstance(by_query, dict)
    assert len(by_query) == 7
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    assert digest == COMMITTED_LDR81_FIXTURE_SHA256
    _BoomDDGS.constructions = 0
    with _fake_ddgs_packages(_BoomDDGS):
        install_ldr81_search(store)
        ddgs_cls = sys.modules["duckduckgo_search"].DDGS
        with ddgs_cls() as ddgs:
            text = ddgs.text
            assert callable(text)
            with pytest.raises(SearchStubClosed, match=r"INVALID.*not in the fixture") as caught:
                text("not-in-the-committed-fixture")
            assert "not-in-the-committed-fixture" in str(caught.value)
    assert _BoomDDGS.constructions == 0


def test_populated_fixture_never_constructs_live_ddgs(tmp_path: Path) -> None:
    fixture = tmp_path / "ddg.json"
    fixture.write_text(
        json.dumps({"by_query": {"capital of France": [{"title": "Paris"}]}}) + "\n",
        encoding="utf-8",
    )
    _BoomDDGS.constructions = 0
    store = SearchStore(fixture)
    with _fake_ddgs_packages(_BoomDDGS):
        install_ldr81_search(store)
        ddgs_cls = sys.modules["duckduckgo_search"].DDGS
        with ddgs_cls() as ddgs:
            text = ddgs.text
            assert callable(text)
            assert text("capital of France") == [{"title": "Paris"}]
    assert _BoomDDGS.constructions == 0


def test_ddgs_bound_in_loaded_utils_is_the_stub_after_install_then_load(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pkg = _ldr_tree(tmp_path)
    monkeypatch.syspath_prepend(str(tmp_path / "src"))
    monkeypatch.setenv("LGCOV_SEARCH_STUB", LDR81)
    monkeypatch.setenv("LGCOV_SEARCH_FIXTURE", str(tmp_path / "ddg.json"))
    (tmp_path / "ddg.json").write_text(
        json.dumps({"by_query": {"q": [{"title": "hit"}]}}) + "\n", encoding="utf-8"
    )
    _BoomDDGS.constructions = 0
    _drop_ollama_modules()
    try:
        with _fake_ddgs_packages(_BoomDDGS):
            store = maybe_install_from_env()
            assert store is not None
            _load_graph(f"{pkg / 'graph.py'}:graph")
            utils = sys.modules["ollama_deep_researcher.utils"]
            bound = utils.DDGS
            ddg = sys.modules["duckduckgo_search"]
            package_ddgs = ddg.DDGS
            assert bound is package_ddgs
            assert bound is not _BoomDDGS
            assert getattr(bound, "_lgcov_search_stub", False) is True
            extra = sys.modules.get("ddgs")
            if extra is not None:
                assert extra.DDGS is bound
            out = _load_graph(f"{pkg / 'graph.py'}:graph").invoke({"q": "q"})
            assert out["hits"] == [{"title": "hit"}]
            assert _BoomDDGS.constructions == 0
    finally:
        _drop_ollama_modules()


def test_bench_side_installs_the_search_stub_before_load_graph() -> None:
    text = (Path(__file__).resolve().parents[1] / "src" / "lgcov" / "bench_side.py").read_text(
        encoding="utf-8"
    )
    install = text.find("maybe_install_from_env()")
    load = text.find("_load_graph(target)")
    assert install != -1
    assert load != -1
    assert install < load


def test_grounding_json_keeps_the_status_0_page_count(tmp_path: Path) -> None:
    path = tmp_path / "grounding.json"
    write_grounding(path, SearchGrounding(pages_status_0=1, pages_total=3, pages_unstable=2))
    raw: object = json.loads(path.read_text(encoding="utf-8"))
    assert isinstance(raw, dict) and (raw["pages_status_0"], raw["pages_total"]) == (1, 3)
    assert raw["pages_unstable"] == 2
    saved = read_grounding(path)
    assert saved is not None and (saved.pages_status_0, saved.pages_total) == (1, 3)
    assert saved.pages_unstable == 2


def test_grounding_json_round_trips_pages_not_fetched(tmp_path: Path) -> None:
    path = tmp_path / "grounding.json"
    write_grounding(
        path,
        SearchGrounding(
            pages_not_fetched_base=("https://example.invalid/a",),
            pages_not_fetched_head=(),
            pages_not_fetched_known=True,
        ),
    )
    raw: object = json.loads(path.read_text(encoding="utf-8"))
    assert isinstance(raw, dict)
    assert raw["pages_not_fetched"] == {"base": ["https://example.invalid/a"], "head": []}
    saved = read_grounding(path)
    assert saved is not None
    assert saved.pages_not_fetched_known is True
    assert saved.pages_not_fetched_base == ("https://example.invalid/a",)
    assert saved.pages_not_fetched_head == ()


def test_grounding_json_without_pages_not_fetched_key_is_unknown(tmp_path: Path) -> None:
    path = tmp_path / "grounding.json"
    write_grounding(path, SearchGrounding(pages_status_0=1, pages_total=2))
    raw: object = json.loads(path.read_text(encoding="utf-8"))
    assert isinstance(raw, dict) and "pages_not_fetched" not in raw
    saved = read_grounding(path)
    assert saved is not None
    assert saved.pages_not_fetched_known is False
    assert saved.pages_not_fetched_base == ()
    assert saved.pages_not_fetched_head == ()
