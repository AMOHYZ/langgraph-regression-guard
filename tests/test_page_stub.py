"""T291/T292 G6: page pin hashes + offline body cache for replay (Rung 1e)."""

from __future__ import annotations

import gzip
import hashlib
import json
import socket
from pathlib import Path

import pytest
from markdownify import markdownify

from lgcov.page_stub import (
    CHANGED,
    PageFetch,
    PageStubClosed,
    append_page_ledger,
    cache_paths,
    default_page_fixture,
    invalid_page_reasons,
    load_page_fixture,
    observe_response,
    page_record_enabled,
    page_url_key,
    pages_not_fetched_lists,
    read_page_ledger,
    status_0_counts,
    unstable_page_counts,
    wrap_httpx_client,
    write_page_cache,
)
from lgcov.search_stub import invalid_reasons

PAGE = "https://example.invalid/article"


def _sha(body: bytes) -> str:
    return hashlib.sha256(body).hexdigest()


def _md_sha(html: str) -> str:
    converted = markdownify(html)
    assert isinstance(converted, str)
    return hashlib.sha256(converted.encode("utf-8")).hexdigest()


def test_committed_page_fixture_contains_only_pins() -> None:
    path = default_page_fixture()
    raw: object = json.loads(path.read_text(encoding="utf-8"))
    assert isinstance(raw, dict) and set(raw) == {"by_url"}
    pages: object = raw["by_url"]
    assert isinstance(pages, dict) and len(pages) == 7
    for entry in pages.values():
        assert isinstance(entry, dict)
        assert set(entry) <= {"status", "sha256", "reason"}

    pins = load_page_fixture(path)
    assert len(pins) == len(pages)
    assert sum(pin.sha256 is not None for pin in pins.values()) == 3
    assert unstable_page_counts(path) == (1, 7)
    assert status_0_counts(path) == (0, 7)


def test_mismatched_body_is_invalid_g6() -> None:
    body_a = _sha(b"base-bytes")
    body_b = _sha(b"head-bytes")
    base = {PAGE: PageFetch(200, body_a)}
    head = {PAGE: PageFetch(200, body_b)}
    reasons = invalid_page_reasons(
        base=base, head=head, fixture={PAGE: PageFetch(200, body_a)}, recording=False
    )
    assert reasons
    assert any("G6" in r and PAGE in r for r in reasons)
    combined = invalid_reasons(
        misses=(),
        live_constructions=0,
        recording=False,
        page_base=base,
        page_head=head,
        page_fixture={PAGE: PageFetch(200, body_a)},
    )
    assert any("G6" in r for r in combined)


def test_unknown_url_is_invalid_g6() -> None:
    observed = {PAGE: PageFetch(200, _sha(b"same"))}
    reasons = invalid_page_reasons(base=observed, head=observed, fixture={}, recording=False)
    assert reasons
    assert any("G6" in r and PAGE in r for r in reasons)


def test_url_only_on_one_side_matching_fixture_is_valid() -> None:
    # A changed head searches differently, so it fetches pages base never sees (5 on #81's
    # 3 Dec replay). The fixture still pins them; only pages both sides fetched are compared.
    fetch = PageFetch(200, _sha(b"only-base"))
    fixture = {PAGE: fetch}
    reasons = invalid_page_reasons(base={PAGE: fetch}, head={}, fixture=fixture, recording=False)
    assert reasons == ()


def test_url_only_on_one_side_unlike_fixture_is_invalid_g6() -> None:
    fixture = {PAGE: PageFetch(200, _sha(b"seed"))}
    reasons = invalid_page_reasons(
        base={}, head={PAGE: PageFetch(403)}, fixture=fixture, recording=False
    )
    assert any("G6" in r and PAGE in r for r in reasons)


def test_recording_still_reports_drift_between_sides() -> None:
    base = {PAGE: PageFetch(200, _sha(b"seed"))}
    reasons = invalid_page_reasons(
        base=base, head={PAGE: PageFetch(403)}, fixture={}, recording=True
    )
    assert any("G6" in r and PAGE in r for r in reasons)


def test_recording_skips_the_fixture_check() -> None:
    fetch = PageFetch(200, _sha(b"new"))
    observed = {PAGE: fetch}
    assert invalid_page_reasons(base=observed, head=observed, fixture={}, recording=True) == ()


def test_fetch_that_raises_is_recorded_as_status_0(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import httpx

    ledger = tmp_path / "pages.jsonl"
    fixture = tmp_path / "pages.json"
    cache = tmp_path / "page-cache"
    cache.mkdir()
    monkeypatch.setenv("LGCOV_PAGE_HASHES", str(ledger))
    monkeypatch.setenv("LGCOV_PAGE_FIXTURE", str(fixture))
    monkeypatch.setenv("LGCOV_PAGE_CACHE_DIR", str(cache))
    monkeypatch.setenv("LGCOV_PAGE_RECORD", "1")

    class _Timeout:
        def __init__(self, *args: object, **kwargs: object) -> None:
            pass

        def get(self, url: str) -> object:
            raise httpx.ConnectTimeout("timed out")

    monkeypatch.setattr(httpx, "Client", _Timeout)
    wrap_httpx_client()
    with pytest.raises(httpx.ConnectTimeout):
        httpx.Client().get(PAGE)
    assert read_page_ledger(ledger) == {PAGE: PageFetch(0)}
    _html, meta = cache_paths(PAGE, cache)
    assert not _html.is_file()
    assert meta.is_file()
    saved: object = json.loads(meta.read_text(encoding="utf-8"))
    assert isinstance(saved, dict)
    assert saved["status"] == 0
    assert "ConnectTimeout" in str(saved.get("exception"))


def test_seed_200_replay_timeout_is_invalid_g6() -> None:
    timed_out = {PAGE: PageFetch(0)}
    fixture = {PAGE: PageFetch(200, _sha(b"seed"))}
    reasons = invalid_page_reasons(base=timed_out, head=timed_out, fixture=fixture, recording=False)
    assert any("G6" in r and PAGE in r for r in reasons)


def test_ledger_marks_a_page_whose_result_changed_within_one_side(tmp_path: Path) -> None:
    ledger = tmp_path / "pages.jsonl"
    ok = PageFetch(200, _sha(b"ok"))
    append_page_ledger(ledger, PAGE, ok)
    append_page_ledger(ledger, PAGE, ok)
    assert read_page_ledger(ledger) == {PAGE: ok}
    append_page_ledger(ledger, PAGE, PageFetch(403))
    append_page_ledger(ledger, PAGE, ok)  # the last result alone would hide the 403
    base = read_page_ledger(ledger)
    assert base == {PAGE: PageFetch(CHANGED)}
    for recording in (False, True):
        reasons = invalid_page_reasons(
            base=base, head={PAGE: ok}, fixture={PAGE: ok}, recording=recording
        )
        assert any("within the base side" in r and PAGE in r for r in reasons)


def test_matching_403_is_valid() -> None:
    fetch = PageFetch(403)
    observed = {PAGE: fetch}
    reasons = invalid_page_reasons(base=observed, head=observed, fixture=observed, recording=False)
    assert reasons == ()
    assert (
        invalid_reasons(
            misses=(),
            live_constructions=0,
            recording=False,
            page_base=observed,
            page_head=observed,
            page_fixture=observed,
        )
        == ()
    )


def test_observe_response_hashes_bytes_before_status_is_swallowed(tmp_path: Path) -> None:
    ledger = tmp_path / "pages.jsonl"

    class _Resp:
        status_code = 403
        text = "<html><body>forbidden-body<script>document.cookie='x'</script></body></html>"
        content = text.encode("utf-8")

    observe_response(PAGE, _Resp(), ledger)
    rows = read_page_ledger(ledger)
    assert PAGE in rows
    assert rows[PAGE].status == 403
    assert rows[PAGE].sha256 is None
    dumped = ledger.read_text(encoding="utf-8")
    assert "sha256" not in dumped
    assert "<html" not in dumped
    assert "<script" not in dumped
    assert "document.cookie" not in dumped


def test_observe_2xx_same_markdownify_text_same_sha256(tmp_path: Path) -> None:
    ledger = tmp_path / "pages.jsonl"
    visible = "<html><body><p>Visible article</p></body></html>"
    noisy = (
        "<html><body><p>Visible article</p>"
        "<script>document.cookie='session=drift'</script></body></html>"
    )

    class _Clean:
        status_code = 200
        text = visible
        content = visible.encode("utf-8")

    class _Noisy:
        status_code = 200
        text = noisy
        content = noisy.encode("utf-8")

    observe_response(PAGE, _Clean(), ledger)
    other = PAGE + "/cookie"
    observe_response(other, _Noisy(), ledger)
    rows = read_page_ledger(ledger)
    assert rows[PAGE].status == 200
    assert rows[other].status == 200
    assert rows[PAGE].sha256 is not None
    assert rows[PAGE].sha256 == rows[other].sha256
    assert rows[PAGE].sha256 != _sha(noisy.encode("utf-8"))
    dumped = ledger.read_text(encoding="utf-8")
    assert "<html" not in dumped
    assert "<script" not in dumped
    assert "document.cookie" not in dumped
    assert "Visible article" not in dumped


def test_observe_2xx_different_visible_text_different_sha256(tmp_path: Path) -> None:
    ledger = tmp_path / "pages.jsonl"

    class _A:
        status_code = 200
        text = "<html><body><p>First article</p></body></html>"
        content = text.encode("utf-8")

    class _B:
        status_code = 200
        text = "<html><body><p>Second article</p></body></html>"
        content = text.encode("utf-8")

    observe_response(PAGE, _A(), ledger)
    other = PAGE + "/other"
    observe_response(other, _B(), ledger)
    rows = read_page_ledger(ledger)
    assert rows[PAGE].sha256 is not None
    assert rows[other].sha256 is not None
    assert rows[PAGE].sha256 != rows[other].sha256
    dumped = ledger.read_text(encoding="utf-8")
    assert "<html" not in dumped
    assert "First article" not in dumped
    assert "Second article" not in dumped


def test_observe_2xx_records_sha256(tmp_path: Path) -> None:
    ledger = tmp_path / "pages.jsonl"
    html = "<html><body><p>ok-bytes</p></body></html>"

    class _Resp:
        status_code = 200
        text = html
        content = html.encode("utf-8")

    observe_response(PAGE, _Resp(), ledger)
    rows = read_page_ledger(ledger)
    assert rows[PAGE].status == 200
    assert rows[PAGE].sha256 is not None
    assert rows[PAGE].sha256 != _sha(html.encode("utf-8"))
    dumped = ledger.read_text(encoding="utf-8")
    assert "<html" not in dumped
    assert "ok-bytes" not in dumped


def test_page_record_env_is_independent_of_search_record(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("LGCOV_PAGE_RECORD", raising=False)
    monkeypatch.setenv("LGCOV_SEARCH_RECORD", "1")
    assert page_record_enabled() is False
    monkeypatch.setenv("LGCOV_PAGE_RECORD", "1")
    assert page_record_enabled() is True


def test_status_0_counts_pinned_pages(tmp_path: Path) -> None:
    path = tmp_path / "pages.json"
    assert status_0_counts(path) == (0, 0)
    by_url = {
        "https://a.invalid/": {"status": 0},
        "https://b.invalid/": {"status": 200, "sha256": _sha(b"b")},
        "https://c.invalid/": {"status": 403},
    }
    path.write_text(json.dumps({"by_url": by_url}), encoding="utf-8")
    assert status_0_counts(path) == (1, 3)


class _Html:
    def __init__(self, body: str, status: int = 200) -> None:
        self.status_code = status
        self.text = body
        self.content = body.encode("utf-8")
        self.headers = {"content-type": "text/html; charset=utf-8"}
        self.encoding = "utf-8"

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")


def _record_client(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, getter: type[object], *, record: bool
) -> Path:
    import httpx

    fixture = tmp_path / "pages.json"
    cache = tmp_path / "page-cache"
    cache.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("LGCOV_PAGE_FIXTURE", str(fixture))
    monkeypatch.setenv("LGCOV_PAGE_CACHE_DIR", str(cache))
    if record:
        monkeypatch.setenv("LGCOV_PAGE_RECORD", "1")
    else:
        monkeypatch.delenv("LGCOV_PAGE_RECORD", raising=False)
    monkeypatch.delenv("LGCOV_PAGE_HASHES", raising=False)
    monkeypatch.setattr(httpx, "Client", getter)
    wrap_httpx_client()
    return fixture


def _seed_cache(tmp_path: Path, url: str, html: str, *, status: int = 200) -> Path:
    cache = tmp_path / "page-cache"
    cache.mkdir(parents=True, exist_ok=True)

    class _Resp:
        status_code = status
        text = html
        headers = {"content-type": "text/html; charset=utf-8"}
        encoding = "utf-8"

    write_page_cache(url, _Resp(), cache)
    return cache


def test_record_stable_2xx_pins_sha256(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    html = "<html><body><p>stable-article</p></body></html>"

    class _Stable:
        def __init__(self, *args: object, **kwargs: object) -> None:
            self.n = 0

        def get(self, url: str) -> object:
            self.n += 1
            return _Html(html)

    fixture = _record_client(tmp_path, monkeypatch, _Stable, record=True)
    import httpx

    httpx.Client().get(PAGE)
    pinned = load_page_fixture(fixture)
    assert pinned[PAGE].status == 200
    assert pinned[PAGE].sha256 is not None
    assert pinned[PAGE].reason is None
    dumped = fixture.read_text(encoding="utf-8")
    assert "sha256" in dumped
    assert "unstable" not in dumped
    assert unstable_page_counts(fixture) == (0, 1)


def test_record_disagreeing_2xx_pins_status_only_unstable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    class _Flip:
        n = 0

        def __init__(self, *args: object, **kwargs: object) -> None:
            pass

        def get(self, url: str) -> object:
            type(self).n += 1
            body = "first-visible" if type(self).n == 1 else "second-visible"
            return _Html(f"<html><body><p>{body}</p></body></html>")

    fixture = _record_client(tmp_path, monkeypatch, _Flip, record=True)
    import httpx

    httpx.Client().get(PAGE)
    assert _Flip.n == 2  # record-mode double-fetch
    pinned = load_page_fixture(fixture)
    assert pinned[PAGE].status == 200
    assert pinned[PAGE].sha256 is None
    assert pinned[PAGE].reason == "unstable"
    dumped = json.loads(fixture.read_text(encoding="utf-8"))
    entry = dumped["by_url"][PAGE]
    assert "sha256" not in entry
    assert entry == {"status": 200, "reason": "unstable"}
    assert unstable_page_counts(fixture) == (1, 1)


def test_replay_unstable_pin_checks_status_only() -> None:
    live_a = PageFetch(200, _sha(b"now-one"))
    live_b = PageFetch(200, _sha(b"now-two"))
    pin = PageFetch(200, None, "unstable")
    fixture = {PAGE: pin}
    assert (
        invalid_page_reasons(
            base={PAGE: live_a}, head={PAGE: live_b}, fixture=fixture, recording=False
        )
        == ()
    )
    closed = invalid_page_reasons(
        base={PAGE: PageFetch(403)},
        head={PAGE: PageFetch(403)},
        fixture=fixture,
        recording=False,
    )
    assert any("status mismatch" in r and PAGE in r for r in closed)


def test_record_403_is_not_unstable(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    class _Forbidden:
        n = 0

        def __init__(self, *args: object, **kwargs: object) -> None:
            pass

        def get(self, url: str) -> object:
            type(self).n += 1
            return _Html("forbidden", 403)

    fixture = _record_client(tmp_path, monkeypatch, _Forbidden, record=True)
    import httpx

    httpx.Client().get(PAGE)
    assert _Forbidden.n == 1
    pinned = load_page_fixture(fixture)
    assert pinned[PAGE] == PageFetch(403)
    assert pinned[PAGE].sha256 is None
    dumped = fixture.read_text(encoding="utf-8")
    assert "sha256" not in dumped
    assert "unstable" not in dumped
    assert unstable_page_counts(fixture) == (0, 1)


def test_replay_never_calls_inner_get(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    html = "<html><body><p>cached-article</p></body></html>"

    class _Once:
        n = 0

        def __init__(self, *args: object, **kwargs: object) -> None:
            pass

        def get(self, url: str) -> object:
            type(self).n += 1
            raise AssertionError("replay must not call live get")

    fixture = _record_client(tmp_path, monkeypatch, _Once, record=False)
    fixture.write_text(
        json.dumps({"by_url": {PAGE: {"status": 200, "sha256": _md_sha(html)}}}) + "\n",
        encoding="utf-8",
    )
    _seed_cache(tmp_path, PAGE, html)
    import httpx

    response = httpx.Client().get(PAGE)
    assert _Once.n == 0
    assert response.status_code == 200
    assert response.text == html


def test_replay_gzip_cache_rebuilds_body_headers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import httpx

    html = "<html><body><p>café</p></body></html>"
    fixture = _record_client(tmp_path, monkeypatch, object, record=False)
    fixture.write_text(
        json.dumps({"by_url": {PAGE: {"status": 200, "sha256": _md_sha(html)}}}),
        encoding="utf-8",
    )
    compressed = gzip.compress(html.encode("iso-8859-1"))
    recorded = httpx.Response(
        200,
        content=compressed,
        headers={"Content-Encoding": "gzip", "Content-Type": "text/html; charset=iso-8859-1"},
    )
    cache = tmp_path / "page-cache"
    write_page_cache(PAGE, recorded, cache)
    _, sidecar = cache_paths(PAGE, cache)
    meta: object = json.loads(sidecar.read_text(encoding="utf-8"))
    assert isinstance(meta, dict)
    headers: object = meta["headers"]
    assert isinstance(headers, dict)
    headers["Content-Length"] = str(len(compressed))
    headers["Transfer-Encoding"] = "chunked"
    sidecar.write_text(json.dumps(meta), encoding="utf-8")

    response = httpx.Client().get(PAGE)
    assert response.text == html
    assert response.headers["content-length"] == str(len(html.encode("utf-8")))
    assert "content-encoding" not in response.headers
    assert "transfer-encoding" not in response.headers


def test_replay_unknown_url_is_page_stub_closed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    class _Live:
        def __init__(self, *args: object, **kwargs: object) -> None:
            pass

        def get(self, url: str) -> object:
            raise AssertionError("replay must not call live get")

    fixture = _record_client(tmp_path, monkeypatch, _Live, record=False)
    fixture.write_text(json.dumps({"by_url": {}}) + "\n", encoding="utf-8")
    import httpx

    with pytest.raises(PageStubClosed, match="not in the fixture"):
        httpx.Client().get(PAGE)


def test_replay_missing_cache_is_invalid_g6(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    html = "<html><body><p>seed</p></body></html>"

    class _Live:
        def __init__(self, *args: object, **kwargs: object) -> None:
            pass

        def get(self, url: str) -> object:
            raise AssertionError("replay must not call live get")

    fixture = _record_client(tmp_path, monkeypatch, _Live, record=False)
    pin_sha = _md_sha(html)
    fixture.write_text(
        json.dumps({"by_url": {PAGE: {"status": 200, "sha256": pin_sha}}}) + "\n",
        encoding="utf-8",
    )
    import httpx

    with pytest.raises(PageStubClosed, match="missing from cache"):
        httpx.Client().get(PAGE)
    ledger = tmp_path / "pages.jsonl"
    monkeypatch.setenv("LGCOV_PAGE_HASHES", str(ledger))
    # Re-wrap after env change so observe hits the ledger on the next get.
    monkeypatch.setattr(httpx, "Client", _Live)
    wrap_httpx_client()
    with pytest.raises(PageStubClosed):
        httpx.Client().get(PAGE)
    observed = read_page_ledger(ledger)
    reasons = invalid_page_reasons(
        base=observed, head=observed, fixture={PAGE: PageFetch(200, pin_sha)}, recording=False
    )
    assert any("G6" in r and PAGE in r for r in reasons)


def test_replay_tampered_cache_is_invalid_g6(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed = "<html><body><p>seed-article</p></body></html>"
    tampered = "<html><body><p>tampered-article</p></body></html>"

    class _Live:
        def __init__(self, *args: object, **kwargs: object) -> None:
            pass

        def get(self, url: str) -> object:
            raise AssertionError("replay must not call live get")

    fixture = _record_client(tmp_path, monkeypatch, _Live, record=False)
    pin_sha = _md_sha(seed)
    fixture.write_text(
        json.dumps({"by_url": {PAGE: {"status": 200, "sha256": pin_sha}}}) + "\n",
        encoding="utf-8",
    )
    _seed_cache(tmp_path, PAGE, tampered)
    ledger = tmp_path / "pages.jsonl"
    monkeypatch.setenv("LGCOV_PAGE_HASHES", str(ledger))
    import httpx

    monkeypatch.setattr(httpx, "Client", _Live)
    wrap_httpx_client()
    response = httpx.Client().get(PAGE)
    assert response.text == tampered
    observed = read_page_ledger(ledger)
    reasons = invalid_page_reasons(
        base=observed, head=observed, fixture={PAGE: PageFetch(200, pin_sha)}, recording=False
    )
    assert any("hash mismatch" in r and PAGE in r for r in reasons)


def test_record_writes_raw_html_cache_not_fixture_body(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    html = "<html><body><p>stable-article</p></body></html>"

    class _Stable:
        def __init__(self, *args: object, **kwargs: object) -> None:
            pass

        def get(self, url: str) -> object:
            return _Html(html)

    fixture = _record_client(tmp_path, monkeypatch, _Stable, record=True)
    import httpx

    httpx.Client().get(PAGE)
    dumped = fixture.read_text(encoding="utf-8")
    assert "sha256" in dumped
    assert "stable-article" not in dumped
    assert "<html" not in dumped
    html_path, meta_path = cache_paths(PAGE, tmp_path / "page-cache")
    assert html_path.read_text(encoding="utf-8") == html
    meta: object = json.loads(meta_path.read_text(encoding="utf-8"))
    assert isinstance(meta, dict)
    assert meta["status"] == 200
    assert "stable-article" not in meta_path.read_text(encoding="utf-8")


def test_record_keeps_first_body_when_unstable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    class _Flip:
        n = 0

        def __init__(self, *args: object, **kwargs: object) -> None:
            pass

        def get(self, url: str) -> object:
            type(self).n += 1
            body = "first-visible" if type(self).n == 1 else "second-visible"
            return _Html(f"<html><body><p>{body}</p></body></html>")

    fixture = _record_client(tmp_path, monkeypatch, _Flip, record=True)
    import httpx

    first = httpx.Client().get(PAGE)
    assert _Flip.n == 2
    assert "first-visible" in first.text
    html_path, _meta = cache_paths(PAGE, tmp_path / "page-cache")
    assert "first-visible" in html_path.read_text(encoding="utf-8")
    assert "second-visible" not in html_path.read_text(encoding="utf-8")
    assert load_page_fixture(fixture)[PAGE].reason == "unstable"


def test_gitignore_covers_page_cache_dir() -> None:
    text = Path(__file__).resolve().parents[1].joinpath(".gitignore").read_text(encoding="utf-8")
    assert ".lgcov/" in text
    assert "page-cache" in text


def test_replay_status_0_reraises_recorded_exception(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import httpx

    class _Live:
        def __init__(self, *args: object, **kwargs: object) -> None:
            pass

        def get(self, url: str) -> object:
            raise AssertionError("replay must not call live get")

    fixture = _record_client(tmp_path, monkeypatch, _Live, record=False)
    fixture.write_text(json.dumps({"by_url": {PAGE: {"status": 0}}}) + "\n", encoding="utf-8")
    _html, meta = cache_paths(PAGE, tmp_path / "page-cache")
    meta.write_text(
        json.dumps({"status": 0, "exception": "httpx.ConnectTimeout"}) + "\n",
        encoding="utf-8",
    )
    with pytest.raises(httpx.ConnectTimeout):
        httpx.Client().get(PAGE)


def test_replay_403_returns_recorded_status(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    class _Live:
        def __init__(self, *args: object, **kwargs: object) -> None:
            pass

        def get(self, url: str) -> object:
            raise AssertionError("replay must not call live get")

    fixture = _record_client(tmp_path, monkeypatch, _Live, record=False)
    fixture.write_text(json.dumps({"by_url": {PAGE: {"status": 403}}}) + "\n", encoding="utf-8")
    _seed_cache(tmp_path, PAGE, "forbidden-body", status=403)
    import httpx

    response = httpx.Client().get(PAGE)
    assert response.status_code == 403
    assert response.text == "forbidden-body"


def test_agent_page_fetch_record_replay_text_is_byte_identical(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Parity: markdownify(response.text) after record then replay is byte-identical."""
    html = (
        "<html><head><meta charset='utf-8'></head>"
        "<body><h1>Article</h1><p>Visible copy.</p>"
        "<script>document.cookie='x'</script></body></html>"
    )

    class _Stable:
        def __init__(self, *args: object, **kwargs: object) -> None:
            pass

        def get(self, url: str) -> object:
            return _Html(html)

    def _agent_path() -> str:
        import httpx

        with httpx.Client(timeout=10.0) as client:
            response = client.get(PAGE)
            response.raise_for_status()
            converted = markdownify(response.text)
            assert isinstance(converted, str)
            return converted

    _record_client(tmp_path, monkeypatch, _Stable, record=True)
    recorded = _agent_path()
    assert "Visible copy" in recorded

    class _Blocked:
        def __init__(self, *args: object, **kwargs: object) -> None:
            pass

        def get(self, url: str) -> object:
            raise AssertionError("replay must not call live get")

    _record_client(tmp_path, monkeypatch, _Blocked, record=False)
    replayed = _agent_path()
    assert replayed == recorded
    assert replayed.encode("utf-8") == recorded.encode("utf-8")


def test_replay_with_network_blocked_stays_valid(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    html = "<html><body><p>offline-ok</p></body></html>"
    pin_sha = _md_sha(html)

    class _Blocked:
        def __init__(self, *args: object, **kwargs: object) -> None:
            pass

        def get(self, url: str) -> object:
            raise AssertionError("replay must not call live get")

    def _no_network(*args: object, **kwargs: object) -> object:
        raise AssertionError("socket must stay idle during page replay")

    fixture = _record_client(tmp_path, monkeypatch, _Blocked, record=False)
    fixture.write_text(
        json.dumps({"by_url": {PAGE: {"status": 200, "sha256": pin_sha}}}) + "\n",
        encoding="utf-8",
    )
    _seed_cache(tmp_path, PAGE, html)
    ledger = tmp_path / "pages.jsonl"
    monkeypatch.setenv("LGCOV_PAGE_HASHES", str(ledger))
    monkeypatch.setattr(socket, "socket", _no_network)
    import httpx

    monkeypatch.setattr(httpx, "Client", _Blocked)
    wrap_httpx_client()
    response = httpx.Client().get(PAGE)
    assert response.text == html
    observed = read_page_ledger(ledger)
    reasons = invalid_page_reasons(
        base=observed, head=observed, fixture={PAGE: PageFetch(200, pin_sha)}, recording=False
    )
    assert reasons == ()


def test_pages_not_fetched_is_fixture_minus_ledger_per_side() -> None:
    a, b, c = (
        "https://example.invalid/a",
        "https://example.invalid/b",
        "https://example.invalid/c",
    )
    fixture = {
        a: PageFetch(200, _sha(b"a")),
        b: PageFetch(403),
        c: PageFetch(0),
    }
    base = {a: PageFetch(200, _sha(b"a")), c: PageFetch(0)}  # status 0 still counts as requested
    head = {a: PageFetch(200, _sha(b"a")), b: PageFetch(403), c: PageFetch(CHANGED)}
    not_base, not_head = pages_not_fetched_lists(fixture, base, head)
    assert not_base == (b,)
    assert not_head == ()


def test_pages_not_fetched_all_fetched_is_empty() -> None:
    fixture = {PAGE: PageFetch(200, _sha(b"x"))}
    observed = {PAGE: PageFetch(200, _sha(b"x"))}
    assert pages_not_fetched_lists(fixture, observed, observed) == ((), ())


def test_pages_not_fetched_url_form_matches_g6_key() -> None:
    fixture_url = "https://Example.INVALID/path?b=2&a=1"
    fetched = "HTTPS://example.invalid/path/?a=1&b=2"
    assert page_url_key(fixture_url) == page_url_key(fetched)
    fixture = {fixture_url: PageFetch(200, _sha(b"body"))}
    ledger = {fetched: PageFetch(200, _sha(b"body"))}
    assert pages_not_fetched_lists(fixture, ledger, ledger) == ((), ())
