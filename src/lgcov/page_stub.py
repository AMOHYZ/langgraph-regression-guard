"""Bench-only full-page fetch hashes for `local-deep-researcher-81` (T291 G6, pick B).

Live `httpx.Client.get` / `fetch_raw_content` still hit the network. This records
`status` and, for 2xx, `sha256` of utf-8 `markdownify(response.text)` (same as
`ollama_deep_researcher.utils.fetch_raw_content`) *before* the agent swallows a 403.
Replay fetches live again and compares status/hash against `tests/fixtures/pages/…`;
it does not serve HTML from the fixture. Wrap `httpx.Client` in `maybe_install_from_env`
before `_load_graph`. Record mode (`LGCOV_PAGE_RECORD`) fetches each 2xx URL twice; a
hash disagreement pins `{status, reason: unstable}` with no sha256.
"""

from __future__ import annotations

import hashlib
import json
import os
import sys
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from markdownify import markdownify

PAGE_RECORD_ENV = "LGCOV_PAGE_RECORD"
PAGE_FIXTURE_ENV = "LGCOV_PAGE_FIXTURE"
PAGE_HASHES_ENV = "LGCOV_PAGE_HASHES"
BENCH_SIDE_ENV = "LGCOV_BENCH_SIDE"
CHANGED = -1  # a side's ledger saw this URL answer differently across its own fetches
UNSTABLE = "unstable"


@dataclass(frozen=True)
class PageFetch:
    status: int
    sha256: str | None = None
    reason: str | None = None


def page_record_enabled() -> bool:
    return os.environ.get(PAGE_RECORD_ENV, "").strip().lower() in {"1", "true", "yes", "on"}


def default_page_fixture() -> Path:
    return (
        Path(__file__).resolve().parents[2]
        / "tests"
        / "fixtures"
        / "pages"
        / "local-deep-researcher-81.json"
    )


def _status_only(status: int) -> bool:
    return not (200 <= status < 300)


def _status_only_pin(fetch: PageFetch) -> bool:
    return fetch.reason == UNSTABLE or fetch.sha256 is None or _status_only(fetch.status)


def fetch_json(fetch: PageFetch) -> dict[str, int | str]:
    body: dict[str, int | str] = {"status": fetch.status}
    if fetch.reason is not None:
        body["reason"] = fetch.reason
    if fetch.sha256 is not None and not _status_only_pin(fetch):
        body["sha256"] = fetch.sha256
    return body


def fetches_json(rows: tuple[tuple[str, PageFetch], ...]) -> dict[str, dict[str, int | str]]:
    return {url: fetch_json(fetch) for url, fetch in rows}


def parse_fetch(raw: object) -> PageFetch | None:
    if not isinstance(raw, dict):
        return None
    status_raw = raw.get("status")
    if not isinstance(status_raw, int) or isinstance(status_raw, bool):
        return None
    reason_raw = raw.get("reason")
    reason = reason_raw if isinstance(reason_raw, str) else None
    sha_raw = raw.get("sha256")
    sha = None if reason == UNSTABLE else (sha_raw if isinstance(sha_raw, str) else None)
    return PageFetch(status_raw, sha, reason)


def parse_fetches(raw: object) -> tuple[tuple[str, PageFetch], ...]:
    if not isinstance(raw, dict):
        return ()
    found: list[tuple[str, PageFetch]] = []
    for key, value in raw.items():
        fetch = parse_fetch(value)
        if fetch is None:
            continue
        found.append((str(key), fetch))
    return tuple(found)


def load_page_fixture(path: Path | None = None) -> dict[str, PageFetch]:
    env = os.environ.get(PAGE_FIXTURE_ENV)
    fixture = path if path is not None else Path(env or default_page_fixture())
    if not fixture.is_file():
        return {}
    loaded: object = json.loads(fixture.read_text(encoding="utf-8"))
    if not isinstance(loaded, dict):
        return {}
    by_url = loaded.get("by_url", loaded)
    return dict(parse_fetches(by_url))


def status_0_counts(path: Path | None = None) -> tuple[int, int]:
    """Pinned pages whose fetch raised when recorded (status 0), and all pinned pages."""
    pinned = load_page_fixture(path)
    return sum(1 for f in pinned.values() if f.status == 0), len(pinned)


def unstable_page_counts(path: Path | None = None) -> tuple[int, int]:
    """Pinned 2xx pages whose two record-mode fetches disagreed, and all pinned pages."""
    pinned = load_page_fixture(path)
    return sum(1 for f in pinned.values() if f.reason == UNSTABLE), len(pinned)


def append_page_ledger(path: Path, url: str, fetch: PageFetch) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps({"url": url, **fetch_json(fetch)}) + "\n")


def read_page_ledger(path: Path) -> dict[str, PageFetch]:
    if not path.is_file():
        return {}
    found: dict[str, PageFetch] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        raw: object = json.loads(line)
        if not isinstance(raw, dict):
            continue
        url = raw.get("url")
        fetch = parse_fetch(raw)
        if isinstance(url, str) and fetch is not None:
            found[url] = fetch if found.get(url, fetch) == fetch else PageFetch(CHANGED)
    return found


def _ledger_path() -> Path | None:
    if direct := os.environ.get(PAGE_HASHES_ENV, "").strip():
        return Path(direct)
    side = os.environ.get(BENCH_SIDE_ENV, "").strip().lower()
    if not side:
        return None
    key = f"{PAGE_HASHES_ENV}_{side.upper()}"
    if log := os.environ.get(key, "").strip():
        return Path(log)
    return None


def _write_fixture(path: Path, by_url: dict[str, PageFetch]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    body = {"by_url": fetches_json(tuple(by_url.items()))}
    partial = path.with_name(f"{path.name}.partial")
    partial.write_text(json.dumps(body, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    partial.replace(path)


def _maybe_record_fixture(url: str, fetch: PageFetch) -> None:
    if not page_record_enabled():
        return
    path = Path(os.environ.get(PAGE_FIXTURE_ENV) or default_page_fixture())
    by_url = load_page_fixture(path)
    existing = by_url.get(url)
    if existing is not None:
        if fetch.reason == UNSTABLE and existing.reason != UNSTABLE:
            by_url[url] = PageFetch(fetch.status, None, UNSTABLE)
            _write_fixture(path, by_url)
        return
    by_url[url] = fetch
    _write_fixture(path, by_url)


def _digest(response: object, status: int) -> str | None:
    if _status_only(status):
        return None
    text = getattr(response, "text", None)
    if not isinstance(text, str):
        return None
    converted = markdownify(text)
    if not isinstance(converted, str):
        return None
    return hashlib.sha256(converted.encode("utf-8")).hexdigest()


def _fetch_from_response(response: object) -> PageFetch:
    status_raw = getattr(response, "status_code", 0)
    status = status_raw if isinstance(status_raw, int) and not isinstance(status_raw, bool) else 0
    return PageFetch(status, _digest(response, status))


def observe_fetch(url: str, fetch: PageFetch, ledger: Path | None = None) -> PageFetch:
    path = ledger if ledger is not None else _ledger_path()
    if path is not None:
        append_page_ledger(path, url, fetch)
    _maybe_record_fixture(url, fetch)
    return fetch


def observe_response(url: str, response: object, ledger: Path | None = None) -> PageFetch:
    return observe_fetch(url, _fetch_from_response(response), ledger)


def invalid_page_reasons(
    *,
    base: Mapping[str, PageFetch],
    head: Mapping[str, PageFetch],
    fixture: Mapping[str, PageFetch] | None,
    recording: bool,
) -> tuple[str, ...]:
    """Drift within a side or between the sides counts even while recording; the fixture is
    only checked on replay. A page one side alone fetched (head searched differently) is
    checked against the fixture, not against the other side."""
    reasons: list[str] = []
    seen: set[str] = set()

    def add(reason: str) -> None:
        if reason not in seen:
            seen.add(reason)
            reasons.append(reason)

    sides = (("base", base), ("head", head))
    for side, fetches in sides:
        for url, fetch in fetches.items():
            if fetch.status == CHANGED:
                add(f"G6: page result changed within the {side} side `{url}`")
    for url in sorted(set(base) & set(head)):
        left, right = base[url], head[url]
        if CHANGED in (left.status, right.status):
            continue
        if left.status != right.status:
            add(f"G6: page status drifted `{url}`: {left.status} vs {right.status}")
            continue
        recorded = None if fixture is None else fixture.get(url)
        if recorded is not None and _status_only_pin(recorded):
            continue
        if not _status_only(left.status) and left.sha256 != right.sha256:
            add(f"G6: page hash drifted `{url}`")
    if fixture is not None and not recording:
        observed = [(u, f) for _, fs in sides for u, f in fs.items() if f.status != CHANGED]
        for url, fetch in observed:
            recorded = fixture.get(url)
            if recorded is None:
                add(f"G6: page URL not in the fixture: `{url}`")
                continue
            if fetch.status != recorded.status:
                add(
                    f"G6: page status mismatch vs fixture `{url}`: "
                    f"{fetch.status} vs {recorded.status}"
                )
                continue
            if _status_only_pin(recorded):
                continue
            if not _status_only(fetch.status) and fetch.sha256 != recorded.sha256:
                add(f"G6: page hash mismatch vs fixture `{url}`")
    return tuple(reasons)


def _wrap_client_class(live: type[object]) -> type[object]:
    class Client:
        _lgcov_page_stub = True

        def __init__(self, *args: object, **kwargs: object) -> None:
            self._inner = live(*args, **kwargs)

        def __enter__(self) -> Client:
            enter = getattr(self._inner, "__enter__", None)
            if callable(enter):
                entered = enter()
                if entered is not self._inner and entered is not None:
                    self._inner = entered
            return self

        def __exit__(self, *exc: object) -> bool:
            leave = getattr(self._inner, "__exit__", None)
            if callable(leave):
                return bool(leave(*exc))
            return False

        def get(self, url: str, *args: object, **kwargs: object) -> object:
            getter = getattr(self._inner, "get", None)
            if not callable(getter):
                raise TypeError("httpx.Client has no callable get()")
            try:
                response = getter(url, *args, **kwargs)
            except Exception:
                observe_response(str(url), None)  # a timeout or DNS failure counts as status 0
                raise
            fetch = _fetch_from_response(response)
            if page_record_enabled() and fetch.sha256 is not None:
                try:
                    second = getter(url, *args, **kwargs)
                except Exception:
                    pass
                else:
                    other = _fetch_from_response(second)
                    if other.sha256 != fetch.sha256:
                        fetch = PageFetch(fetch.status, None, UNSTABLE)
            observe_fetch(str(url), fetch)
            return response

        def __getattr__(self, name: str) -> object:
            return getattr(self._inner, name)

    return Client


def wrap_httpx_client() -> type[object] | None:
    try:
        import httpx
    except ImportError:
        return None
    live = getattr(httpx, "Client", None)
    if not isinstance(live, type):
        return None
    if getattr(live, "_lgcov_page_stub", False):
        return live
    wrapped = _wrap_client_class(live)
    setattr(httpx, "Client", wrapped)  # noqa: B010
    return wrapped


def wrap_fetch_raw_content() -> int:
    """Rebind loaded `fetch_raw_content` so a later import of utils still uses wrapped httpx."""
    n = 0
    for mod in tuple(sys.modules.values()):
        live = getattr(mod, "fetch_raw_content", None)
        if not callable(live) or getattr(live, "_lgcov_page_stub", False):
            continue
        live_fn = live

        def wrapped(
            url: str,
            *args: object,
            orig: object = live_fn,
            **kwargs: object,
        ) -> object:
            if not callable(orig):
                raise TypeError("fetch_raw_content is not callable")
            return orig(url, *args, **kwargs)

        setattr(wrapped, "_lgcov_page_stub", True)  # noqa: B010
        setattr(mod, "fetch_raw_content", wrapped)  # noqa: B010
        n += 1
    return n


def install_page_pin() -> None:
    wrap_httpx_client()
    wrap_fetch_raw_content()
