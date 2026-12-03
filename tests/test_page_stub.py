"""T291 G6: hash-compare live page fetches on pinned rows (no HTML cassette)."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from lgcov.page_stub import (
    PageFetch,
    default_page_fixture,
    invalid_page_reasons,
    observe_response,
    page_record_enabled,
    read_page_ledger,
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


def test_url_only_on_one_side_is_invalid_g6() -> None:
    fetch = PageFetch(200, _sha(b"only-base"))
    fixture = {PAGE: fetch}
    reasons = invalid_page_reasons(base={PAGE: fetch}, head={}, fixture=fixture, recording=False)
    assert any("G6" in r and PAGE in r for r in reasons)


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
        content = b"forbidden-body"

    observe_response(PAGE, _Resp(), ledger)
    rows = read_page_ledger(ledger)
    assert PAGE in rows
    assert rows[PAGE].status == 403
    assert rows[PAGE].sha256 is None


def test_observe_2xx_records_sha256(tmp_path: Path) -> None:
    ledger = tmp_path / "pages.jsonl"
    body = b"ok-bytes"

    class _Resp:
        status_code = 200
        content = body

    observe_response(PAGE, _Resp(), ledger)
    rows = read_page_ledger(ledger)
    assert rows[PAGE] == PageFetch(200, _sha(body))


def test_page_record_env_is_independent_of_search_record(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("LGCOV_PAGE_RECORD", raising=False)
    monkeypatch.setenv("LGCOV_SEARCH_RECORD", "1")
    assert page_record_enabled() is False
    monkeypatch.setenv("LGCOV_PAGE_RECORD", "1")
    assert page_record_enabled() is True
