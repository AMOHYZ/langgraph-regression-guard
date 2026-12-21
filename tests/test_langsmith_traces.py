"""T198 / T357: lgcov import langsmith --traces — fakes only; never print the API key."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fixtures.langsmith_api import KEY, Fake, Reply

from lgcov.cli import main
from lgcov.langsmith import LangSmith, LangSmithError, from_env, traces_to_cases

PROJECT = "support-prod"
PROJECT_ID = "sess-1"
QUERY_PATH = "/api/v2/runs/query"
NOW = datetime(2026, 12, 21, 12, 0, tzinfo=UTC)
MIN_START = (NOW - timedelta(days=14)).strftime("%Y-%m-%dT%H:%M:%SZ")
SELECTS = ["ID", "INPUTS", "OUTPUTS", "NAME", "START_TIME"]
TRACES: list[dict[str, object]] = [
    {
        "id": "run-2",
        "start_time": "2026-10-02T09:00:00",
        "inputs": {"question": "hours?"},
        "outputs": {"answer": "9-5"},
        "name": "agent",
        "is_root": True,
    },
    {
        "id": "run-1",
        "start_time": "2026-10-01T09:00:00",
        "inputs": {"question": "where is my order?"},
        "outputs": {"answer": "shipped"},
        "name": "agent",
        "is_root": True,
    },
    {
        "id": "run-3",
        "start_time": "2026-10-03T09:00:00",
        "inputs": {"question": "refund?"},
        "outputs": None,
        "name": "agent",
        "is_root": True,
    },
]
OLDER_THAN_A_DAY: dict[str, object] = {
    "id": "run-old",
    "start_time": "2026-12-18T12:00:00Z",
    "inputs": {"question": "still here?"},
    "outputs": {"answer": "yes"},
    "name": "agent",
    "is_root": True,
}


def _session(sid: str, name: str) -> dict[str, object]:
    return {"id": sid, "name": name}


def _query(runs: list[dict[str, object]], nxt: str | None = None) -> dict[str, object]:
    return {"items": runs, "next_cursor": nxt}


def _v1_gone() -> list[Reply | Exception]:
    return [Reply(410, {"detail": "endpoint retired"})]


def _traces_fake(
    *,
    sessions: list[dict[str, object]] | None = None,
    pages: list[Reply | Exception] | None = None,
) -> Fake:
    found = sessions if sessions is not None else [_session(PROJECT_ID, PROJECT)]
    query_pages: list[Reply | Exception] = (
        pages if pages is not None else [Reply(200, _query(TRACES))]
    )
    routes: dict[str, list[Reply | Exception]] = {
        "/runs": [Reply(405, {"detail": "GET /runs is gone"})],
        "/runs/query": _v1_gone(),
        "/sessions": [Reply(200, found)],
        QUERY_PATH: query_pages,
    }
    return Fake(routes)


def _cli_traces(
    monkeypatch: pytest.MonkeyPatch,
    fake: Fake,
    *,
    project_env: str | None = None,
) -> None:
    monkeypatch.setattr("lgcov.cli._langsmith_client", fake)
    monkeypatch.setenv("LANGSMITH_API_KEY", KEY)
    monkeypatch.delenv("LANGSMITH_ENDPOINT", raising=False)
    if project_env is None:
        monkeypatch.delenv("LANGSMITH_PROJECT", raising=False)
    else:
        monkeypatch.setenv("LANGSMITH_PROJECT", project_env)


def _freeze_now(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("lgcov.langsmith._utcnow", lambda: NOW, raising=False)


def test_traces_to_cases_sorts_oldest_first_and_keeps_run_ids() -> None:
    inputs, sidecar = traces_to_cases(TRACES)
    assert [c["question"] for c in inputs] == [
        "where is my order?",
        "hours?",
        "refund?",
    ]
    assert [s["run_id"] for s in sidecar] == ["run-1", "run-2", "run-3"]


def test_traces_posts_v2_runs_query_when_v1_runs_are_gone(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """v2 body: project_ids, is_root, page_size, selects, min_start_time."""
    monkeypatch.delenv("LANGSMITH_PROJECT", raising=False)
    _freeze_now(monkeypatch)
    fake = _traces_fake()
    ls = LangSmith(KEY, client=fake)
    got = ls.traces(limit=3, project=PROJECT)
    assert [run["id"] for run in got] == ["run-2", "run-1", "run-3"]
    assert fake.posts[0][0] == QUERY_PATH
    body = fake.posts[0][1]
    assert body["project_ids"] == [PROJECT_ID]
    assert body["is_root"] is True
    assert body["page_size"] == 3
    assert body["selects"] == SELECTS
    assert body["min_start_time"] == MIN_START
    assert "cursor" not in body
    assert "session" not in body
    assert "limit" not in body
    assert "select" not in body
    assert all(path != "/runs" for path, _, _ in fake.calls)
    assert all(path != "/runs/query" for path, _, _ in fake.posts)
    assert KEY not in repr(LangSmith(KEY))
    assert fake.posts[0][2]["x-api-key"] == KEY
    assert fake.urls[-1].endswith(QUERY_PATH)


def test_cli_import_langsmith_traces_writes_cases(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _freeze_now(monkeypatch)
    fake = _traces_fake()
    _cli_traces(monkeypatch, fake)
    out = tmp_path / "traces.json"
    assert (
        main(
            [
                "import",
                "langsmith",
                "--traces",
                "--project",
                PROJECT,
                "--limit",
                "3",
                "--out",
                str(out),
            ]
        )
        == 0
    )
    body = json.loads(out.read_text(encoding="utf-8"))
    assert len(body) == 3
    sidecar = json.loads(out.with_suffix(".langsmith.json").read_text(encoding="utf-8"))
    assert [row["run_id"] for row in sidecar] == ["run-1", "run-2", "run-3"]
    printed = capsys.readouterr().out + capsys.readouterr().err
    assert KEY not in printed
    assert fake.posts[0][0] == QUERY_PATH


def test_traces_cursor_paging_stops_at_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    """Follow next_cursor, cap each page_size at what is left, stop at --limit."""
    monkeypatch.delenv("LANGSMITH_PROJECT", raising=False)
    _freeze_now(monkeypatch)
    first, second, third = TRACES[0], TRACES[1], TRACES[2]
    fake = _traces_fake(
        pages=[
            Reply(200, _query([first, second], "cur-2")),
            Reply(200, _query([third], "cur-3")),
        ]
    )
    got = LangSmith(KEY, client=fake, page=2).traces(limit=3, project=PROJECT)
    assert [run["id"] for run in got] == ["run-2", "run-1", "run-3"]
    assert len(fake.posts) == 2
    assert fake.posts[0][1]["page_size"] == 2
    assert "cursor" not in fake.posts[0][1]
    assert fake.posts[1][1]["cursor"] == "cur-2"
    assert fake.posts[1][1]["page_size"] == 1  # never fetch past --limit
    for _, body, _ in fake.posts:
        page_size = body["page_size"]
        assert isinstance(page_size, int)
        assert page_size <= 3
        assert page_size <= 1000


def test_page_size_never_exceeds_1000(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("LANGSMITH_PROJECT", raising=False)
    _freeze_now(monkeypatch)
    fake = _traces_fake(pages=[Reply(200, _query([]))])
    LangSmith(KEY, client=fake, page=5000).traces(limit=2000, project=PROJECT)
    assert fake.posts[0][1]["page_size"] == 1000


def test_trace_older_than_a_day_but_inside_14_days_is_returned(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """v2 defaults to 24 h; an explicit 14-day min_start_time keeps this root."""
    monkeypatch.delenv("LANGSMITH_PROJECT", raising=False)
    _freeze_now(monkeypatch)
    fake = _traces_fake(pages=[Reply(200, _query([OLDER_THAN_A_DAY]))])
    got = LangSmith(KEY, client=fake).traces(limit=1, project=PROJECT)
    assert [run["id"] for run in got] == ["run-old"]
    assert fake.posts[0][1]["min_start_time"] == MIN_START
    started = datetime.fromisoformat("2026-12-18T12:00:00+00:00")
    assert NOW - timedelta(days=14) < started < NOW - timedelta(days=1)


def test_query_410_is_an_endpoint_retired_error(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("LANGSMITH_PROJECT", raising=False)
    _freeze_now(monkeypatch)
    fake = _traces_fake(pages=[Reply(410, {"detail": "Gone"})])
    with pytest.raises(LangSmithError, match="endpoint retired") as caught:
        LangSmith(KEY, client=fake).traces(limit=1, project=PROJECT)
    assert KEY not in str(caught.value)


def test_project_name_resolves_to_session_id(monkeypatch: pytest.MonkeyPatch) -> None:
    """--project is a name; the query body sends the resolved id in project_ids."""
    monkeypatch.delenv("LANGSMITH_PROJECT", raising=False)
    _freeze_now(monkeypatch)
    fake = _traces_fake()
    LangSmith(KEY, client=fake).traces(limit=1, project=PROJECT)
    assert fake.calls[0][0] == "/sessions"
    assert fake.calls[0][1]["name"] == PROJECT
    assert fake.posts[0][1]["project_ids"] == [PROJECT_ID]
    assert PROJECT not in fake.posts[0][1]["project_ids"]


def test_unknown_project_name_is_a_clear_error(monkeypatch: pytest.MonkeyPatch) -> None:
    """Unknown name is a clear error, not an HTTP 4xx stack."""
    monkeypatch.delenv("LANGSMITH_PROJECT", raising=False)
    fake = Fake(
        {
            "/runs": [Reply(405)],
            "/runs/query": _v1_gone(),
            "/sessions": [Reply(200, [])],
            QUERY_PATH: [Reply(200, _query(TRACES))],
        }
    )
    with pytest.raises(LangSmithError, match="no LangSmith project named `nope`"):
        LangSmith(KEY, client=fake).traces(limit=1, project="nope")
    assert fake.posts == []


def test_near_miss_session_name_is_no_match(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("LANGSMITH_PROJECT", raising=False)
    fake = Fake(
        {
            "/sessions": [Reply(200, [_session("other", "support-prod-old")])],
            "/runs/query": _v1_gone(),
            QUERY_PATH: [Reply(200, _query(TRACES))],
        }
    )
    with pytest.raises(LangSmithError, match="no LangSmith project named `support-prod`"):
        LangSmith(KEY, client=fake).traces(limit=1, project=PROJECT)
    assert fake.posts == []


def test_cli_unknown_project_exits_2_without_a_stack(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    fake = Fake({"/sessions": [Reply(200, [])], "/runs": [Reply(405)]})
    _cli_traces(monkeypatch, fake)
    out = tmp_path / "traces.json"
    assert main(["import", "langsmith", "--traces", "--project", "nope", "--out", str(out)]) == 2
    err = capsys.readouterr().err
    assert "no LangSmith project named `nope`" in err
    assert "HTTP 4" not in err
    assert "Traceback" not in err
    assert KEY not in err
    assert not out.exists()


def test_langsmith_project_env_is_used_when_flag_is_absent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """No --project falls back to LANGSMITH_PROJECT."""
    _freeze_now(monkeypatch)
    fake = _traces_fake()
    _cli_traces(monkeypatch, fake, project_env=PROJECT)
    out = tmp_path / "traces.json"
    assert main(["import", "langsmith", "--traces", "--limit", "3", "--out", str(out)]) == 0
    assert fake.calls[0][1]["name"] == PROJECT
    assert fake.posts[0][1]["project_ids"] == [PROJECT_ID]


def test_traces_without_project_or_env_makes_no_http_call(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Neither --project nor LANGSMITH_PROJECT: error, and no HTTP."""
    fake = _traces_fake()
    _cli_traces(monkeypatch, fake)
    out = tmp_path / "traces.json"
    assert main(["import", "langsmith", "--traces", "--out", str(out)]) == 2
    err = capsys.readouterr().err
    assert "--project" in err
    assert KEY not in err
    assert fake.calls == []
    assert fake.posts == []
    assert not out.exists()


def test_two_exact_project_matches_list_the_ids(monkeypatch: pytest.MonkeyPatch) -> None:
    """Two exact name matches is a clear error listing the ids."""
    monkeypatch.delenv("LANGSMITH_PROJECT", raising=False)
    fake = Fake(
        {
            "/sessions": [
                Reply(200, [_session("id-a", PROJECT), _session("id-b", PROJECT)]),
            ],
            "/runs/query": _v1_gone(),
            QUERY_PATH: [Reply(200, _query(TRACES))],
        }
    )
    with pytest.raises(LangSmithError, match="id-a") as caught:
        LangSmith(KEY, client=fake).traces(limit=1, project=PROJECT)
    message = str(caught.value)
    assert "id-b" in message
    assert PROJECT in message
    assert fake.posts == []


def test_endpoint_is_used_for_sessions_and_v2_runs_query(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("LANGSMITH_API_KEY", KEY)
    monkeypatch.setenv("LANGSMITH_ENDPOINT", "https://eu.api.smith.langchain.com")
    monkeypatch.delenv("LANGSMITH_PROJECT", raising=False)
    _freeze_now(monkeypatch)
    fake = _traces_fake()
    ls = from_env(fake)
    assert ls is not None
    ls.traces(limit=1, project=PROJECT)
    assert fake.urls[0].startswith("https://eu.api.smith.langchain.com/sessions")
    assert fake.urls[1] == "https://eu.api.smith.langchain.com/api/v2/runs/query"


def test_traces_query_uses_v2_origin_when_endpoint_has_api_suffix(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("LANGSMITH_PROJECT", raising=False)
    _freeze_now(monkeypatch)
    fake = _traces_fake()
    fake.routes["/api/v1/sessions"] = fake.routes.pop("/sessions")
    LangSmith(KEY, "https://langsmith.example.com/api/v1", client=fake).traces(
        limit=1, project=PROJECT
    )
    assert fake.urls[-1] == "https://langsmith.example.com/api/v2/runs/query"


def test_cli_import_langsmith_traces_requires_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr("lgcov.cli._langsmith_client", Fake({}))
    monkeypatch.delenv("LANGSMITH_API_KEY", raising=False)
    out = tmp_path / "traces.json"
    assert main(["import", "langsmith", "--traces", "--out", str(out)]) == 2
    assert not out.exists()
    err = capsys.readouterr().err
    assert "LANGSMITH_API_KEY" in err
    assert KEY not in err


def test_from_env_never_embeds_key_in_error_message(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LANGSMITH_API_KEY", KEY)
    monkeypatch.delenv("LANGSMITH_PROJECT", raising=False)
    fake = Fake(
        {
            "/sessions": [Reply(401, {"detail": "nope"})],
            "/runs": [Reply(401, {"detail": "nope"})],
            "/runs/query": [Reply(401, {"detail": "nope"})],
            QUERY_PATH: [Reply(401, {"detail": "nope"})],
        }
    )
    ls = from_env(fake)
    assert ls is not None
    with pytest.raises(LangSmithError) as caught:
        ls.traces(limit=1, project=PROJECT)
    assert KEY not in str(caught.value)


def test_limit_help_says_most_recent_root_runs_then_oldest_first(
    capsys: pytest.CaptureFixture[str],
) -> None:
    with pytest.raises(SystemExit):
        main(["import", "langsmith", "--help"])
    text = capsys.readouterr().out
    assert "most recent root runs" in text
    assert "oldest first" in text
    assert "14" in text
