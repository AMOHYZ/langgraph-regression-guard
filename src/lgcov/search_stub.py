"""Bench-only DuckDuckGo pin for `local-deep-researcher-81`.

`web_research` is labelled propagated, so a default cassette serve would skip it — but A/A
`--live` and a head query the base cassette never saw both call search. This stub records the
first live result per query and replays it afterwards, including `--from-runs` re-records that
share the fixture file. Not Schema 2 tool units; bench still records whole nodes.
"""

from __future__ import annotations

import json
import os
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from types import ModuleType

LDR81 = "local-deep-researcher-81"


def should_pin(name: str) -> bool:
    return name == LDR81


def default_fixture() -> Path:
    return (
        Path(__file__).resolve().parents[2]
        / "tests"
        / "fixtures"
        / "search"
        / "local-deep-researcher-81.json"
    )


@dataclass
class SearchStore:
    """JSON fixture keyed by search query. `session_misses` are queries this process recorded."""

    path: Path
    session_misses: tuple[str, ...] = field(default=())

    def _queries(self) -> dict[str, object]:
        if not self.path.is_file():
            return {}
        raw: object = json.loads(self.path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            return {}
        queries = raw.get("by_query", raw)
        if not isinstance(queries, dict):
            return {}
        return {str(k): v for k, v in queries.items()}

    def payload(self, query: str) -> object | None:
        return self._queries().get(query)

    def get_or_record(self, query: str, live: Callable[[], object]) -> object:
        existing = self.payload(query)
        if existing is not None:
            return existing
        value = live()
        queries = self._queries()
        queries[query] = value
        self.session_misses = (*self.session_misses, query)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        body = {"by_query": queries, "misses": list(self.session_misses)}
        partial = self.path.with_name(f"{self.path.name}.partial")
        partial.write_text(json.dumps(body, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        partial.replace(self.path)
        return value


def wrap_search(store: SearchStore, live: Callable[..., object]) -> Callable[..., object]:
    def search(query: str, *args: object, **kwargs: object) -> object:
        return store.get_or_record(query, lambda: live(query, *args, **kwargs))

    return search


def pin_search(name: str, fixture: Path) -> SearchStore:
    if not should_pin(name):
        raise ValueError(f"search stub is only for {LDR81}, got {name!r}")
    return SearchStore(fixture)


def install_ldr81_search(store: SearchStore, modules: Sequence[ModuleType] | None = None) -> int:
    """Replace `duckduckgo_search` on loaded local-deep-researcher modules. Returns how many."""
    found = modules
    if found is None:
        found = tuple(
            mod
            for name, mod in sys.modules.items()
            if name.startswith("ollama_deep_researcher") and hasattr(mod, "duckduckgo_search")
        )
    wrapped: Callable[..., object] | None = None
    n = 0
    for mod in found:
        live = getattr(mod, "duckduckgo_search", None)
        if not callable(live):
            continue
        if wrapped is None:
            wrapped = wrap_search(store, live)
        setattr(mod, "duckduckgo_search", wrapped)  # noqa: B010
        n += 1
    return n


def pin_ollama_seed(seed: int) -> None:
    """Agent ChatOllama already uses temperature=0; add a fixed seed when the class is loaded."""
    for name in ("langchain_ollama", "ollama_deep_researcher.graph"):
        mod = sys.modules.get(name)
        if mod is None:
            continue
        cls = getattr(mod, "ChatOllama", None)
        if not callable(cls) or getattr(cls, "_lgcov_seed_pinned", False):
            continue

        def factory(*args: object, orig: Callable[..., object] = cls, **kwargs: object) -> object:
            kwargs.setdefault("temperature", 0)
            kwargs.setdefault("seed", seed)
            return orig(*args, **kwargs)

        setattr(factory, "_lgcov_seed_pinned", True)  # noqa: B010
        setattr(mod, "ChatOllama", factory)  # noqa: B010


def append_misses(path: Path, queries: Sequence[str]) -> None:
    if not queries:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(list(queries)) + "\n")


def read_misses(path: Path) -> tuple[str, ...]:
    if not path.is_file():
        return ()
    found: list[str] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        raw: object = json.loads(line)
        if isinstance(raw, list):
            found.extend(str(q) for q in raw)
        elif isinstance(raw, str):
            found.append(raw)
    return tuple(found)


def maybe_install_from_env() -> SearchStore | None:
    name = os.environ.get("LGCOV_SEARCH_STUB", "")
    if not should_pin(name):
        return None
    fixture = Path(os.environ.get("LGCOV_SEARCH_FIXTURE") or default_fixture())
    store = pin_search(name, fixture)
    install_ldr81_search(store)
    pin_ollama_seed(int(os.environ.get("LGCOV_OLLAMA_SEED", "0")))
    return store
