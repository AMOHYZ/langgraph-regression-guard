"""Bench-only full-page fetch hashes for `local-deep-researcher-81` (T291/T292 G6).

Record mode (`LGCOV_PAGE_RECORD`) live-fetches (2xx twice for unstable) and stores
**raw** `response.text` under `.lgcov/page-cache/…` (or `LGCOV_PAGE_CACHE_DIR`), plus a
sidecar `.meta.json` for status / content-type / encoding / exception type. The committed
fixture stays hashes-only (`status` + `sha256` / status-only / `reason: unstable`).

Replay (RECORD unset, page stub on) serves from the cache with **zero** live page GETs.
G6 compares `sha256(markdownify(served_text))` to the pin for hashed 2xx. Wrap
`httpx.Client` in `maybe_install_from_env` before `_load_graph`.
"""

from __future__ import annotations

import hashlib
import json
import os
import sys
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Never
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from markdownify import markdownify

from lgcov.grounding_errors import note_error

PAGE_RECORD_ENV = "LGCOV_PAGE_RECORD"
PAGE_FIXTURE_ENV = "LGCOV_PAGE_FIXTURE"
PAGE_HASHES_ENV = "LGCOV_PAGE_HASHES"
PAGE_CACHE_ENV = "LGCOV_PAGE_CACHE_DIR"
BENCH_SIDE_ENV = "LGCOV_BENCH_SIDE"
CHANGED = -1  # a side's ledger saw this URL answer differently across its own fetches
UNSTABLE = "unstable"
_HEADER_KEYS = ("content-type", "content-encoding")


class PageStubClosed(RuntimeError):
    """URL missing from the fixture or body missing from cache outside record mode."""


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


def default_page_cache_dir() -> Path:
    return (
        Path(__file__).resolve().parents[2] / ".lgcov" / "page-cache" / "local-deep-researcher-81"
    )


def page_cache_dir() -> Path:
    env = os.environ.get(PAGE_CACHE_ENV, "").strip()
    return Path(env) if env else default_page_cache_dir()


def cache_key(url: str) -> str:
    return hashlib.sha256(url.encode("utf-8")).hexdigest()


def page_url_key(url: str) -> str:
    """G6 fixture lookup key: lower scheme/host, sorted query, no trailing slash."""
    parts = urlsplit(url.strip())
    path = parts.path
    if len(path) > 1 and path.endswith("/"):
        path = path[:-1]
    query = urlencode(sorted(parse_qsl(parts.query, keep_blank_values=True)))
    return urlunsplit((parts.scheme.lower(), parts.netloc.lower(), path, query, ""))


def fixture_get(fixture: Mapping[str, PageFetch], url: str) -> PageFetch | None:
    """Look up a pin with the same key G6 uses (see `page_url_key`)."""
    key = page_url_key(url)
    for pinned, fetch in fixture.items():
        if page_url_key(pinned) == key:
            return fetch
    return None


def pages_not_fetched_lists(
    fixture: Mapping[str, PageFetch],
    base: Mapping[str, PageFetch],
    head: Mapping[str, PageFetch],
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """Fixture URLs never requested this run, per side (fixture-form URLs, sorted).

    A ledger entry still counts when status is 0 or 403. Comparison uses `page_url_key`.
    """
    base_keys = {page_url_key(url) for url in base}
    head_keys = {page_url_key(url) for url in head}
    not_base = tuple(sorted(url for url in fixture if page_url_key(url) not in base_keys))
    not_head = tuple(sorted(url for url in fixture if page_url_key(url) not in head_keys))
    return not_base, not_head


def cache_paths(url: str, cache: Path | None = None) -> tuple[Path, Path]:
    root = cache if cache is not None else page_cache_dir()
    stem = root / cache_key(url)
    return Path(f"{stem}.html"), Path(f"{stem}.meta.json")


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
        recorded = None if fixture is None else fixture_get(fixture, url)
        if recorded is not None and _status_only_pin(recorded):
            continue
        if not _status_only(left.status) and left.sha256 != right.sha256:
            add(f"G6: page hash drifted `{url}`")
    if fixture is not None and not recording:
        observed = [(u, f) for _, fs in sides for u, f in fs.items() if f.status != CHANGED]
        for url, fetch in observed:
            recorded = fixture_get(fixture, url)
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
            if fetch.sha256 is None and recorded.sha256 is not None:
                add(f"G6: page body missing from cache `{url}`")
                continue
            if not _status_only(fetch.status) and fetch.sha256 != recorded.sha256:
                add(f"G6: page hash mismatch vs fixture `{url}`")
    return tuple(reasons)


def _response_headers(response: object) -> dict[str, str]:
    headers = getattr(response, "headers", None)
    if headers is None:
        return {}
    out: dict[str, str] = {}
    for key in _HEADER_KEYS:
        getter = getattr(headers, "get", None)
        raw = getter(key) if callable(getter) else None
        if isinstance(raw, str) and raw:
            out[key] = raw
    return out


def _response_encoding(response: object) -> str | None:
    encoding = getattr(response, "encoding", None)
    return encoding if isinstance(encoding, str) else None


def _atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_name(f"{path.name}.partial")
    partial.write_text(text, encoding="utf-8")
    partial.replace(path)


def write_page_cache(url: str, response: object, cache: Path | None = None) -> None:
    """Persist the first raw `response.text` for `url`. Never overwrite a different body."""
    text = getattr(response, "text", None)
    if not isinstance(text, str):
        return
    status_raw = getattr(response, "status_code", 0)
    status = status_raw if isinstance(status_raw, int) and not isinstance(status_raw, bool) else 0
    html_path, meta_path = cache_paths(url, cache)
    if html_path.is_file():
        if html_path.read_text(encoding="utf-8") != text:
            return  # base/head disagree: leave first body; G6 reports drift
        if meta_path.is_file():
            return
    meta: dict[str, object] = {"status": status, "headers": _response_headers(response)}
    encoding = _response_encoding(response)
    if encoding is not None:
        meta["encoding"] = encoding
    _atomic_write_text(html_path, text)
    _atomic_write_text(meta_path, json.dumps(meta, indent=2, sort_keys=True) + "\n")


def write_page_cache_error(url: str, exc: BaseException, cache: Path | None = None) -> None:
    """Record a status-0 failure (exception type only; no body)."""
    _html_path, meta_path = cache_paths(url, cache)
    if meta_path.is_file():
        return
    mod = type(exc).__module__
    name = type(exc).__qualname__
    meta = {"status": 0, "exception": f"{mod}.{name}" if mod else name, "headers": {}}
    _atomic_write_text(meta_path, json.dumps(meta, indent=2, sort_keys=True) + "\n")


def read_page_cache(
    url: str, cache: Path | None = None
) -> tuple[str | None, dict[str, object] | None]:
    html_path, meta_path = cache_paths(url, cache)
    text = html_path.read_text(encoding="utf-8") if html_path.is_file() else None
    meta: dict[str, object] | None = None
    if meta_path.is_file():
        loaded: object = json.loads(meta_path.read_text(encoding="utf-8"))
        if isinstance(loaded, dict):
            meta = loaded
    return text, meta


def _resolve_exception(qualname: str) -> type[BaseException]:
    if "." in qualname:
        mod_name, _, cls_name = qualname.rpartition(".")
        try:
            mod = __import__(mod_name, fromlist=[cls_name])
        except ImportError:
            mod = None
        if mod is not None:
            cls = getattr(mod, cls_name, None)
            if isinstance(cls, type) and issubclass(cls, BaseException):
                return cls
    try:
        import httpx
    except ImportError:
        return RuntimeError
    timeout = getattr(httpx, "ConnectTimeout", None)
    if isinstance(timeout, type) and issubclass(timeout, BaseException):
        return timeout
    return RuntimeError


def _cached_response(url: str, status: int, text: str, meta: Mapping[str, object] | None) -> object:
    import httpx

    headers: dict[str, str] = {}
    if meta is not None:
        raw = meta.get("headers")
        if isinstance(raw, dict):
            # Cached text is already decompressed. HTTPX rebuilds its UTF-8 body and length.
            headers = {
                str(name): value
                for name, value in raw.items()
                if isinstance(value, str)
                and str(name).lower()
                not in {"content-encoding", "content-length", "transfer-encoding"}
            }
    request = httpx.Request("GET", url)
    response = httpx.Response(status, text=text, headers=headers, request=request)
    response.encoding = "utf-8"
    return response


def _raise_cached_error(url: str, meta: Mapping[str, object] | None) -> Never:
    name = "httpx.ConnectTimeout"
    if meta is not None:
        raw = meta.get("exception")
        if isinstance(raw, str) and raw.strip():
            name = raw.strip()
    observe_response(url, None)
    raise _resolve_exception(name)(f"cached page failure for {url}")


@contextmanager
def _report_page_errors() -> Iterator[None]:
    try:
        yield
    except PageStubClosed:
        raise
    except Exception as exc:
        note_error("PAGE_ERROR", exc)
        raise


def _replay_get(url: str) -> object:
    with _report_page_errors():
        pin = fixture_get(load_page_fixture(), url)
        if pin is None:
            observe_fetch(url, PageFetch(0))
            raise PageStubClosed(f"INVALID: page URL not in the fixture: {url!r}")
        text, meta = read_page_cache(url)
        if pin.status != 0:
            if text is None and not _status_only_pin(pin):
                observe_fetch(url, PageFetch(pin.status))
                raise PageStubClosed(f"INVALID: page body missing from cache: {url!r}")
            response = _cached_response(url, pin.status, text or "", meta)
            observe_fetch(url, _fetch_from_response(response))
            return response
    # A recorded status-0 pin intentionally re-raises its saved exception.
    _raise_cached_error(url, meta)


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
            if not page_record_enabled():
                return _replay_get(str(url))
            with _report_page_errors():
                return self._record_get(url, *args, **kwargs)

        def _record_get(self, url: str, *args: object, **kwargs: object) -> object:
            url_s = str(url)
            getter = getattr(self._inner, "get", None)
            if not callable(getter):
                raise TypeError("httpx.Client has no callable get()")
            try:
                response = getter(url, *args, **kwargs)
            except Exception as exc:
                write_page_cache_error(url_s, exc)
                observe_response(url_s, None)  # a timeout or DNS failure counts as status 0
                raise
            fetch = _fetch_from_response(response)
            write_page_cache(url_s, response)  # first body only; second fetch must not overwrite
            if fetch.sha256 is not None:
                try:
                    second = getter(url, *args, **kwargs)
                except Exception as exc:
                    note_error("PAGE_ERROR", exc)
                else:
                    other = _fetch_from_response(second)
                    if other.sha256 != fetch.sha256:
                        fetch = PageFetch(fetch.status, None, UNSTABLE)
            observe_fetch(url_s, fetch)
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
