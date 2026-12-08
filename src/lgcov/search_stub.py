"""Bench-only DuckDuckGo pin for `local-deep-researcher-81`.

`web_research` is labelled propagated, so a default cassette serve would skip it — but A/A
`--live` and a head query the base cassette never saw both call search. This stub replays
`tests/fixtures/search/local-deep-researcher-81.json`. A miss does **not** call live `DDGS()`
unless `LGCOV_SEARCH_RECORD=1` (fail closed by default); then the first live result is stored.
Not Schema 2 tool units; bench still records whole nodes.

Wrap `duckduckgo_search.DDGS` and `ddgs.DDGS` *before* `_load_graph` so `from … import DDGS`
in the agent's utils binds the stub. Patching `ollama_deep_researcher.*` after load misses
`with DDGS() as ddgs`.
"""

from __future__ import annotations

import importlib
import json
import os
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass, field
from pathlib import Path
from types import ModuleType
from typing import Literal

from lgcov.grounding_errors import (
    GroundingError,
    note_error,
    note_miss_after_page_error,
    parse_errors,
    safe_diagnostic,
)
from lgcov.page_stub import (
    PageFetch,
    PageStubClosed,
    fetches_json,
    install_page_pin,
    invalid_page_reasons,
    page_record_enabled,
    parse_fetches,
)

LDR81 = "local-deep-researcher-81"
RECORD_ENV = "LGCOV_SEARCH_RECORD"
LIVE_ENV = "LGCOV_SEARCH_LIVE"
MISSES_ENV = "LGCOV_SEARCH_MISSES"
_DDGS_PACKAGES = ("duckduckgo_search", "ddgs")


class SearchStubClosed(RuntimeError):
    """Query missing from the fixture outside record mode — the bench run is INVALID."""


def record_enabled() -> bool:
    return os.environ.get(RECORD_ENV, "").strip().lower() in {"1", "true", "yes", "on"}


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
    record: bool | None = None

    def _recording(self) -> bool:
        return record_enabled() if self.record is None else self.record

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
        try:
            return self._get_or_record(query, live)
        except SearchStubClosed:
            note_miss(query)
            raise
        except PageStubClosed:
            raise
        except Exception as exc:
            note_error("G2", exc, query)
            raise

    def _get_or_record(self, query: str, live: Callable[[], object]) -> object:
        existing = self.payload(query)
        if existing is not None:
            return existing
        self.session_misses = (*self.session_misses, query)
        if not self._recording():
            raise SearchStubClosed(
                f"INVALID: search query not in the fixture: {safe_diagnostic(query)!r}"
            )
        value = live()
        queries = self._queries()
        queries[query] = value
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


def wrap_ddgs(store: SearchStore, live_cls: type[object] | None) -> type[object]:
    """Context-manager stand-in for `DDGS`; `.text` reads the fixture (live only in record mode)."""

    if live_cls is not None:
        _hook_live_init(live_cls)

    class StubDDGS:
        _lgcov_search_stub = True

        def __init__(self, *args: object, **kwargs: object) -> None:
            self._args = args
            self._kwargs = kwargs

        def __enter__(self) -> StubDDGS:
            return self

        def __exit__(self, *exc: object) -> Literal[False]:
            return False

        def text(self, query: str, *args: object, **kwargs: object) -> object:
            def live() -> object:
                if live_cls is None:
                    raise SearchStubClosed(
                        f"INVALID: search query not in the fixture: {safe_diagnostic(query)!r}"
                    )
                ctor: Callable[..., object] = live_cls
                inst: object = ctor(*self._args, **self._kwargs)
                enter = getattr(inst, "__enter__", None)
                body = enter() if callable(enter) else inst
                try:
                    text = getattr(body, "text", None)
                    if not callable(text):
                        raise TypeError("live DDGS has no callable text()")
                    return text(query, *args, **kwargs)
                finally:
                    leave = getattr(inst, "__exit__", None)
                    if callable(leave):
                        leave(None, None, None)

            return store.get_or_record(str(query), live)

    return StubDDGS


def pin_search(name: str, fixture: Path) -> SearchStore:
    if not should_pin(name):
        raise ValueError(f"search stub is only for {LDR81}, got {name!r}")
    return SearchStore(fixture)


def _import_ddgs_package(name: str) -> ModuleType | None:
    found = sys.modules.get(name)
    if found is not None:
        return found
    try:
        return importlib.import_module(name)
    except ImportError:
        return None


def install_ddgs(store: SearchStore) -> type[object]:
    """Replace `DDGS` on importable DuckDuckGo packages so `from … import DDGS` cannot bypass."""
    live_cls: type[object] | None = None
    for name in _DDGS_PACKAGES:
        mod = _import_ddgs_package(name)
        if mod is None:
            continue
        live = getattr(mod, "DDGS", None)
        if isinstance(live, type) and not getattr(live, "_lgcov_search_stub", False):
            live_cls = live
            break
    stub = wrap_ddgs(store, live_cls)
    for name in _DDGS_PACKAGES:
        mod = _import_ddgs_package(name)
        if mod is None or not hasattr(mod, "DDGS"):
            continue
        setattr(mod, "DDGS", stub)  # noqa: B010
    return stub


def install_ldr81_search(store: SearchStore, modules: Sequence[ModuleType] | None = None) -> int:
    """Replace `duckduckgo_search` on loaded local-deep-researcher modules. Returns how many."""
    stub = install_ddgs(store)
    found = modules
    if found is None:
        found = tuple(
            mod
            for name, mod in sys.modules.items()
            if name.startswith("ollama_deep_researcher")
            and (hasattr(mod, "duckduckgo_search") or hasattr(mod, "DDGS"))
        )
    wrapped: Callable[..., object] | None = None
    n = 0
    for mod in found:
        if hasattr(mod, "DDGS"):
            setattr(mod, "DDGS", stub)  # noqa: B010
            n += 1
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


def _unique(values: Sequence[str]) -> tuple[str, ...]:
    seen: set[str] = set()
    out: list[str] = []
    for value in values:
        if value in seen:
            continue
        seen.add(value)
        out.append(value)
    return tuple(out)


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
    return _unique(found)


def note_miss(query: str) -> None:
    if (log := os.environ.get(MISSES_ENV, "").strip()) and not note_miss_after_page_error(query):
        append_misses(Path(log), (safe_diagnostic(query),))


def note_live() -> None:
    if not (log := os.environ.get(LIVE_ENV, "").strip()):
        return
    path = Path(log)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        fh.write("1\n")


def read_live(path: Path) -> int:
    if not path.is_file():
        return 0
    return sum(1 for line in path.read_text(encoding="utf-8").splitlines() if line.strip())


def _hook_live_init(cls: type[object]) -> None:
    if getattr(cls, "_lgcov_live_hooked", False):
        return
    original = cls.__init__

    def hooked(self: object, *args: object, **kwargs: object) -> None:
        note_live()
        original(self, *args, **kwargs)

    setattr(cls, "__init__", hooked)  # noqa: B010
    setattr(cls, "_lgcov_live_hooked", True)  # noqa: B010


def recorded_empty_counts(path: Path) -> tuple[int, int]:
    if not path.is_file():
        return 0, 0
    raw: object = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        return 0, 0
    queries = raw.get("by_query", raw)
    if not isinstance(queries, dict):
        return 0, 0
    empty = sum(1 for v in queries.values() if v == [])
    return empty, len(queries)


@dataclass(frozen=True)
class SearchGrounding:
    misses: tuple[str, ...] = ()
    live_constructions: int = 0
    recorded_empty: int = 0
    recorded_total: int = 0
    page_hashes: tuple[tuple[str, PageFetch], ...] = ()
    page_hashes_base: tuple[tuple[str, PageFetch], ...] = ()
    page_hashes_head: tuple[tuple[str, PageFetch], ...] = ()
    pages_status_0: int = 0  # reported only: pinned pages whose fetch raised when recorded
    pages_total: int = 0
    pages_unstable: int = 0  # reported only: 2xx pins whose two record fetches disagreed
    errors: tuple[GroundingError, ...] = ()
    pages_not_fetched_base: tuple[str, ...] = ()  # T295: fixture URLs never requested (base)
    pages_not_fetched_head: tuple[str, ...] = ()
    pages_not_fetched_known: bool = False  # False when key absent on --from-runs


def _parse_url_list(raw: object) -> tuple[str, ...]:
    if not isinstance(raw, list):
        return ()
    return tuple(str(url) for url in raw if isinstance(url, str))


def write_grounding(path: Path, grounding: SearchGrounding) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    body: dict[str, object] = {
        "misses": list(grounding.misses),
        "live_constructions": grounding.live_constructions,
        "recorded_empty": grounding.recorded_empty,
        "recorded_total": grounding.recorded_total,
        "page_hashes": fetches_json(grounding.page_hashes),
        "page_hashes_base": fetches_json(grounding.page_hashes_base),
        "page_hashes_head": fetches_json(grounding.page_hashes_head),
        "pages_status_0": grounding.pages_status_0,
        "pages_total": grounding.pages_total,
        "pages_unstable": grounding.pages_unstable,
    }
    if grounding.pages_not_fetched_known:
        body["pages_not_fetched"] = {
            "base": list(grounding.pages_not_fetched_base),
            "head": list(grounding.pages_not_fetched_head),
        }
    if grounding.errors:
        body["errors"] = [asdict(error) for error in grounding.errors]
    partial = path.with_name(f"{path.name}.partial")
    partial.write_text(json.dumps(body, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    partial.replace(path)


def read_grounding(path: Path) -> SearchGrounding | None:
    if not path.is_file():
        return None
    raw: object = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        return None
    misses_raw = raw.get("misses", ())
    misses = tuple(str(q) for q in misses_raw) if isinstance(misses_raw, list) else ()
    live_raw = raw.get("live_constructions", 0)
    live = live_raw if isinstance(live_raw, int) and not isinstance(live_raw, bool) else 0
    empty_raw = raw.get("recorded_empty", 0)
    empty = empty_raw if isinstance(empty_raw, int) and not isinstance(empty_raw, bool) else 0
    total_raw = raw.get("recorded_total", 0)
    total = total_raw if isinstance(total_raw, int) and not isinstance(total_raw, bool) else 0
    hashes = parse_fetches(raw.get("page_hashes", {}))
    hashes_base = parse_fetches(raw.get("page_hashes_base", {}))
    hashes_head = parse_fetches(raw.get("page_hashes_head", {}))
    zero_raw, pinned_raw = raw.get("pages_status_0", 0), raw.get("pages_total", 0)
    unstable_raw = raw.get("pages_unstable", 0)
    zero = zero_raw if isinstance(zero_raw, int) and not isinstance(zero_raw, bool) else 0
    pinned = pinned_raw if isinstance(pinned_raw, int) and not isinstance(pinned_raw, bool) else 0
    unstable = (
        unstable_raw if isinstance(unstable_raw, int) and not isinstance(unstable_raw, bool) else 0
    )
    not_fetched_known = "pages_not_fetched" in raw
    not_fetched_raw = raw.get("pages_not_fetched")
    not_base: tuple[str, ...] = ()
    not_head: tuple[str, ...] = ()
    if isinstance(not_fetched_raw, dict):
        not_base = _parse_url_list(not_fetched_raw.get("base"))
        not_head = _parse_url_list(not_fetched_raw.get("head"))
    return SearchGrounding(
        _unique(misses),
        live,
        empty,
        total,
        hashes,
        hashes_base,
        hashes_head,
        zero,
        pinned,
        unstable,
        parse_errors(raw.get("errors", [])),
        not_base,
        not_head,
        not_fetched_known,
    )


def invalid_reasons(
    *,
    misses: Sequence[str],
    live_constructions: int,
    recording: bool,
    page_base: Mapping[str, PageFetch] | None = None,
    page_head: Mapping[str, PageFetch] | None = None,
    page_fixture: Mapping[str, PageFetch] | None = None,
    page_recording: bool | None = None,
    errors: Sequence[GroundingError] = (),
) -> tuple[str, ...]:
    reasons = [
        f"PAGE_ERROR: {error.exception_type} while fetching or replaying a page"
        for error in errors
        if error.code == "PAGE_ERROR"
    ]
    reasons.extend(
        f"G1: search miss after PAGE_ERROR: `{error.query}`"
        for error in errors
        if error.code == "G1_AFTER_PAGE_ERROR"
    )
    reasons.extend(
        f"G2: {error.exception_type} for search query `{error.query}` {error.message}".rstrip()
        for error in errors
        if error.code == "G2"
    )
    if not recording:
        if misses:
            queries = ", ".join(f"`{q}`" for q in misses)
            reasons.append(f"G1: search miss during replay: {queries}")
        if live_constructions:
            reasons.append(f"G3: live DDGS constructed with {RECORD_ENV} unset")
    record_pages = page_record_enabled() if page_recording is None else page_recording
    if page_base is not None or page_head is not None or page_fixture is not None:
        reasons.extend(
            invalid_page_reasons(
                base=page_base or {},
                head=page_head or {},
                fixture=page_fixture,
                recording=record_pages,
            )
        )
    return tuple(reasons)


def maybe_install_from_env() -> SearchStore | None:
    name = os.environ.get("LGCOV_SEARCH_STUB", "")
    if not should_pin(name):
        return None
    fixture = Path(os.environ.get("LGCOV_SEARCH_FIXTURE") or default_fixture())
    store = pin_search(name, fixture)
    install_ldr81_search(store)
    install_page_pin()
    pin_ollama_seed(int(os.environ.get("LGCOV_OLLAMA_SEED", "0")))
    return store
