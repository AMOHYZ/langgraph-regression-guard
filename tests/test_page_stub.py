"""T291 G6: hash-compare live page fetches on pinned rows (no HTML cassette)."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from lgcov.page_stub import (
    CHANGED,
    PageFetch,
    append_page_ledger,
    default_page_fixture,
    invalid_page_reasons,
    load_page_fixture,
    observe_response,
    page_record_enabled,
    read_page_ledger,
    status_0_counts,
    unstable_page_counts,
    wrap_httpx_client,
)
from lgcov.search_stub import invalid_reasons

PAGE = "https://example.invalid/article"


def _sha(body: bytes) -> str:
    return hashlib.sha256(body).hexdigest()


def test_page_fixture_seed_is_empty_by_url() -> None:
    raw: object = json.loads(default_page_fixture().read_text(encoding="utf-8"))
    assert raw == {"by_url": {}}
    assert "html" not in json.dumps(raw)
    assert "<" not in json.dumps(raw)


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
    monkeypatch.setenv("LGCOV_PAGE_HASHES", str(ledger))
    monkeypatch.delenv("LGCOV_PAGE_RECORD", raising=False)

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


def _record_client(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, getter: type[object], *, record: bool
) -> Path:
    import httpx

    fixture = tmp_path / "pages.json"
    monkeypatch.setenv("LGCOV_PAGE_FIXTURE", str(fixture))
    if record:
        monkeypatch.setenv("LGCOV_PAGE_RECORD", "1")
    else:
        monkeypatch.delenv("LGCOV_PAGE_RECORD", raising=False)
    monkeypatch.delenv("LGCOV_PAGE_HASHES", raising=False)
    monkeypatch.setattr(httpx, "Client", getter)
    wrap_httpx_client()
    return fixture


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


def test_replay_does_not_double_fetch(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    class _Once:
        n = 0

        def __init__(self, *args: object, **kwargs: object) -> None:
            pass

        def get(self, url: str) -> object:
            type(self).n += 1
            return _Html("<html><body><p>live</p></body></html>")

    _record_client(tmp_path, monkeypatch, _Once, record=False)
    import httpx

    httpx.Client().get(PAGE)
    assert _Once.n == 1
