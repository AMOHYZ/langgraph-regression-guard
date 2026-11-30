"""T101-B: DuckDuckGo pin for local-deep-researcher-81 only (bench, not Schema 2 units)."""

from __future__ import annotations

import sys
from pathlib import Path
from types import ModuleType

import pytest

from lgcov.search_stub import (
    LDR81,
    SearchStore,
    install_ldr81_search,
    pin_search,
    should_pin,
    wrap_search,
)


def test_later_run_with_the_same_query_does_not_call_live_search(tmp_path: Path) -> None:
    calls: list[str] = []

    def live(query: str, **_kwargs: object) -> dict[str, object]:
        calls.append(query)
        return {"results": [{"title": "Paris", "url": "https://example.test", "content": "c"}]}

    store = SearchStore(tmp_path / "ddg.json")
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

    store = SearchStore(tmp_path / "ddg.json")
    search = wrap_search(store, live)
    search("base query")
    assert store.session_misses == ("base query",)

    later = SearchStore(tmp_path / "ddg.json")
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
        store = SearchStore(tmp_path / "ddg.json")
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
