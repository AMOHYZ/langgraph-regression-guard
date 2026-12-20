"""lgcov import langsmith --replay: passing cases as record inputs. Fakes only."""

from __future__ import annotations

import json
from copy import deepcopy
from pathlib import Path

import pytest
from fixtures.langsmith_api import KEY, Fake, Reply
from fixtures.langsmith_replay import (
    DIFF_ID,
    FIXED_ID,
    NOT_RUN_ID,
    PASSES_ID,
    PROJECT_ID,
    REPORT,
    SKIP_ID,
    STILL_ID,
    TIMEOUT_ID,
)

from lgcov.cli import main
from lgcov.langsmith import LangSmith, LangSmithError, replay_pick

RECORD_LINE = "record these on the fixed commit: lgcov record --inputs "


def _root(trace_id: str, question: str) -> dict[str, object]:
    return {"id": trace_id, "name": "agent", "inputs": {"question": question}, "error": None}


def _kept_routes() -> dict[str, list[Reply | Exception]]:
    return {
        f"/api/v2/runs/{FIXED_ID}": [Reply(200, _root(FIXED_ID, "hours?"))],
        f"/api/v2/runs/{PASSES_ID}": [Reply(200, _root(PASSES_ID, "where is my order?"))],
    }


def _write_report(path: Path, report: dict[str, object] | None = None) -> Path:
    path.write_text(json.dumps(report if report is not None else REPORT), encoding="utf-8")
    return path


def _cli(monkeypatch: pytest.MonkeyPatch, fake: Fake, key: bool = True) -> None:
    monkeypatch.setattr("lgcov.cli._langsmith_client", fake)
    monkeypatch.delenv("LANGSMITH_ENDPOINT", raising=False)
    if key:
        monkeypatch.setenv("LANGSMITH_API_KEY", KEY)
    else:
        monkeypatch.delenv("LANGSMITH_API_KEY", raising=False)


def test_replay_pick_keeps_fixed_and_passes_and_counts_left_out_by_status() -> None:
    pick = replay_pick(REPORT)
    assert pick.project_id == PROJECT_ID
    assert pick.dry_run is False
    assert pick.omitted_cases == 2
    assert [c.trace_id for c in pick.kept] == [FIXED_ID, PASSES_ID]
    assert pick.kept[0].findings == (2,)
    assert pick.kept[0].root_name == "agent"
    assert pick.kept[0].replay_status == "fixed"
    assert pick.kept[0].production_error == "ValueError: bad city"
    assert pick.kept[0].production_failed is True
    assert pick.kept[1].findings == (1,)
    assert pick.kept[1].production_error is None
    assert pick.kept[1].production_failed is False
    assert pick.left_out == {
        "still_failing": 1,
        "fails_differently": 1,
        "timed_out": 1,
        "skipped": 1,
        "not_run": 1,
    }
    assert "mixed results" not in pick.left_out
    assert sum(pick.left_out.values()) + len(pick.kept) == 7


def test_replay_pick_duplicate_fixed_copies_keep_one_case_with_sorted_findings() -> None:
    report = deepcopy(REPORT)
    cases = report["cases"]
    assert isinstance(cases, list)
    first = deepcopy(cases[0])
    second = deepcopy(cases[0])
    assert isinstance(first, dict) and isinstance(second, dict)
    first["finding"] = 4
    second["finding"] = 1
    report["cases"] = [first, second]
    pick = replay_pick(report)
    assert [c.trace_id for c in pick.kept] == [FIXED_ID]
    assert pick.kept[0].findings == (1, 4)
    assert pick.left_out == {}


@pytest.mark.parametrize("failing_first", [False, True])
def test_replay_pick_mixed_duplicate_is_left_out_once(failing_first: bool) -> None:
    report = deepcopy(REPORT)
    kept = {
        "trace_id": FIXED_ID,
        "finding": 2,
        "root_name": "agent",
        "original": {"failed": True, "error": "ValueError: bad city"},
        "status": "fixed",
        "input_bytes": 24,
    }
    failing = {
        "trace_id": FIXED_ID,
        "finding": 1,
        "root_name": "agent",
        "original": {"failed": True, "error": "ValueError: bad city"},
        "status": "still_failing",
        "input_bytes": 24,
    }
    report["cases"] = [failing, kept] if failing_first else [kept, failing]
    pick = replay_pick(report)
    assert pick.kept == ()
    assert pick.left_out == {"mixed results": 1}


def test_replay_pick_unknown_status_names_the_trace() -> None:
    report = deepcopy(REPORT)
    cases = report["cases"]
    assert isinstance(cases, list) and isinstance(cases[0], dict)
    cases[0]["status"] = "almost"
    with pytest.raises(LangSmithError, match=FIXED_ID):
        replay_pick(report)


def test_replay_pick_missing_trace_id_names_the_index() -> None:
    report = deepcopy(REPORT)
    cases = report["cases"]
    assert isinstance(cases, list) and isinstance(cases[0], dict)
    del cases[0]["trace_id"]
    with pytest.raises(LangSmithError, match=r"cases\[0\]"):
        replay_pick(report)


def test_replay_pick_ignores_extra_report_fields() -> None:
    report = deepcopy(REPORT)
    report["brand_new"] = {"nested": True}
    pick = replay_pick(report)
    assert len(pick.kept) == 2


def test_root_run_gets_v2_with_selects_and_never_sends_start_time() -> None:
    fake = Fake({f"/api/v2/runs/{FIXED_ID}": [Reply(200, _root(FIXED_ID, "hours?"))]})
    got = LangSmith(KEY, client=fake).root_run(FIXED_ID, PROJECT_ID)
    assert got["inputs"] == {"question": "hours?"}
    assert len(fake.calls) == 1
    path, params, headers = fake.calls[0]
    assert path == f"/api/v2/runs/{FIXED_ID}"
    assert params["project_id"] == PROJECT_ID
    assert params["selects"] == ["ID", "NAME", "INPUTS", "ERROR"]
    assert "select" not in params
    assert "start_time" not in params
    assert headers == {"x-api-key": KEY}
    assert KEY not in repr(LangSmith(KEY))


@pytest.mark.parametrize(
    "endpoint",
    [
        "https://langsmith.example.com/api",
        "https://langsmith.example.com/api/v1",
        "https://langsmith.example.com/api/",
    ],
)
def test_root_run_strips_api_suffix_only_for_the_v2_url(endpoint: str) -> None:
    fake = Fake({f"/api/v2/runs/{FIXED_ID}": [Reply(200, _root(FIXED_ID, "hours?"))]})
    LangSmith(KEY, endpoint, client=fake).root_run(FIXED_ID, PROJECT_ID)
    assert fake.calls[0][0] == f"/api/v2/runs/{FIXED_ID}"


def test_root_run_404_names_the_trace_and_project_without_the_key() -> None:
    fake = Fake({f"/api/v2/runs/{FIXED_ID}": [Reply(404)]})
    with pytest.raises(LangSmithError) as raised:
        LangSmith(KEY, client=fake).root_run(FIXED_ID, PROJECT_ID)
    message = str(raised.value)
    assert (
        f"trace {FIXED_ID} not found in project {PROJECT_ID}; "
        "it may have expired or belong to another project"
    ) in message
    assert KEY not in message


def test_root_run_other_4xx_keeps_the_usual_message() -> None:
    fake = Fake({f"/api/v2/runs/{FIXED_ID}": [Reply(401)]})
    with pytest.raises(LangSmithError) as raised:
        LangSmith(KEY, client=fake).root_run(FIXED_ID, PROJECT_ID)
    message = str(raised.value)
    assert f"HTTP 401 on /api/v2/runs/{FIXED_ID}" in message
    assert "LANGSMITH_API_KEY" in message
    assert KEY not in message


def test_datasets_404_message_is_unchanged() -> None:
    fake = Fake({"/datasets": [Reply(404)]})
    with pytest.raises(LangSmithError) as raised:
        LangSmith(KEY, client=fake).dataset_id("support-qa")
    message = str(raised.value)
    assert "HTTP 404 on /datasets" in message
    assert "it may have expired" not in message
    assert KEY not in message


def test_cli_replay_writes_kept_inputs_and_sidecar(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    fake = Fake(_kept_routes())
    _cli(monkeypatch, fake)
    report = _write_report(tmp_path / "replay.json")
    out = tmp_path / "out.json"
    argv = ["import", "langsmith", "--replay", str(report), "--out", str(out)]
    assert main(argv) == 0
    assert json.loads(out.read_text(encoding="utf-8")) == [
        {"question": "hours?"},
        {"question": "where is my order?"},
    ]
    sidecar = json.loads(out.with_suffix(".langsmith.json").read_text(encoding="utf-8"))
    assert sidecar == [
        {
            "trace_id": FIXED_ID,
            "project_id": PROJECT_ID,
            "findings": [2],
            "root_name": "agent",
            "replay_status": "fixed",
            "production_error": "ValueError: bad city",
            "production_failed": True,
        },
        {
            "trace_id": PASSES_ID,
            "project_id": PROJECT_ID,
            "findings": [1],
            "root_name": "agent",
            "replay_status": "passes",
            "production_error": None,
            "production_failed": False,
        },
    ]
    assert "finding" not in sidecar[0]
    printed = capsys.readouterr()
    text = printed.out + printed.err
    assert KEY not in text
    assert "imported 2" in printed.out
    for label in ("still_failing", "fails_differently", "timed_out", "skipped", "not_run"):
        assert f"{label} 1" in printed.out
    assert printed.out.index("still_failing 1") < printed.out.index("fails_differently 1")
    assert printed.out.index("fails_differently 1") < printed.out.index("timed_out 1")
    assert printed.out.index("timed_out 1") < printed.out.index("skipped 1")
    assert printed.out.index("skipped 1") < printed.out.index("not_run 1")
    assert "omitted_cases 2" in printed.out
    assert printed.out.strip().endswith(f"{RECORD_LINE}{out}")
    assert all("start_time" not in params for _, params, _ in fake.calls)
    assert {path for path, _, _ in fake.calls} == {
        f"/api/v2/runs/{FIXED_ID}",
        f"/api/v2/runs/{PASSES_ID}",
    }


def test_cli_replay_default_out_and_explicit_out_wins(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = Fake(_kept_routes())
    _cli(monkeypatch, fake)
    report = _write_report(tmp_path / "replay.json")
    monkeypatch.chdir(tmp_path)
    assert main(["import", "langsmith", "--replay", str(report)]) == 0
    default = tmp_path / ".lgcov-langsmith-traces" / "replay-cases.json"
    assert default.is_file()
    sidecar = default.with_suffix(".langsmith.json")
    assert sidecar.name == "replay-cases.langsmith.json"
    assert sidecar.is_file()
    fake2 = Fake(_kept_routes())
    _cli(monkeypatch, fake2)
    explicit = tmp_path / "custom.json"
    assert main(["import", "langsmith", "--replay", str(report), "--out", str(explicit)]) == 0
    assert explicit.is_file()


def test_cli_replay_root_name_null_when_absent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    report_data = deepcopy(REPORT)
    cases = report_data["cases"]
    assert isinstance(cases, list) and isinstance(cases[0], dict)
    del cases[0]["root_name"]
    fake = Fake(_kept_routes())
    _cli(monkeypatch, fake)
    report = _write_report(tmp_path / "replay.json", report_data)
    out = tmp_path / "out.json"
    assert main(["import", "langsmith", "--replay", str(report), "--out", str(out)]) == 0
    sidecar = json.loads(out.with_suffix(".langsmith.json").read_text(encoding="utf-8"))
    assert sidecar[0]["root_name"] is None


@pytest.mark.parametrize(
    "extra",
    [
        ["--dataset", "support-qa"],
        ["--traces"],
        ["--split", "test"],
        ["--project", "support-prod"],
        ["--limit", "1"],
    ],
)
def test_cli_replay_rejects_dataset_flags(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    extra: list[str],
) -> None:
    _cli(monkeypatch, Fake({}))
    report = _write_report(tmp_path / "replay.json")
    out = tmp_path / "out.json"
    with pytest.raises(SystemExit) as raised:
        main(["import", "langsmith", "--replay", str(report), "--out", str(out), *extra])
    assert raised.value.code == 2
    assert not out.exists()


def test_cli_replay_requires_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _cli(monkeypatch, Fake({}), key=False)
    report = _write_report(tmp_path / "replay.json")
    out = tmp_path / "nested" / "out.json"
    assert main(["import", "langsmith", "--replay", str(report), "--out", str(out)]) == 2
    assert "LANGSMITH_API_KEY" in capsys.readouterr().err
    assert not out.exists()
    assert not out.parent.exists()


def test_cli_replay_dry_run_exits_2_and_writes_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    report_data = deepcopy(REPORT)
    report_data["dry_run"] = True
    _cli(monkeypatch, Fake({}))
    report = _write_report(tmp_path / "replay.json", report_data)
    out = tmp_path / "nested" / "out.json"
    assert main(["import", "langsmith", "--replay", str(report), "--out", str(out)]) == 2
    err = capsys.readouterr().err
    assert "dry_run" in err
    assert KEY not in err
    assert not out.exists()
    assert not out.parent.exists()


def test_cli_replay_no_kept_case_exits_2(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    report_data = deepcopy(REPORT)
    cases = report_data["cases"]
    assert isinstance(cases, list)
    report_data["cases"] = [
        c for c in cases if isinstance(c, dict) and c.get("status") not in {"fixed", "passes"}
    ]
    _cli(monkeypatch, Fake({}))
    report = _write_report(tmp_path / "replay.json", report_data)
    out = tmp_path / "out.json"
    assert main(["import", "langsmith", "--replay", str(report), "--out", str(out)]) == 2
    assert not out.exists()


def test_cli_replay_invalid_report_exits_2(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _cli(monkeypatch, Fake({}))
    report = tmp_path / "replay.json"
    report.write_text("{not json", encoding="utf-8")
    out = tmp_path / "out.json"
    assert main(["import", "langsmith", "--replay", str(report), "--out", str(out)]) == 2
    assert not out.exists()


def test_cli_replay_fetch_failure_writes_nothing_and_skips_mkdir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    fake = Fake(
        {
            f"/api/v2/runs/{FIXED_ID}": [Reply(200, _root(FIXED_ID, "hours?"))],
            f"/api/v2/runs/{PASSES_ID}": [Reply(404)],
        }
    )
    _cli(monkeypatch, fake)
    report = _write_report(tmp_path / "replay.json")
    out = tmp_path / "nested" / "out.json"
    assert main(["import", "langsmith", "--replay", str(report), "--out", str(out)]) == 2
    err = capsys.readouterr().err
    assert f"trace {PASSES_ID} not found in project {PROJECT_ID}" in err
    assert KEY not in err
    assert not out.exists()
    assert not out.parent.exists()


def test_cli_replay_inputs_not_an_object_writes_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = Fake(
        {
            f"/api/v2/runs/{FIXED_ID}": [Reply(200, _root(FIXED_ID, "hours?"))],
            f"/api/v2/runs/{PASSES_ID}": [
                Reply(200, {"id": PASSES_ID, "name": "agent", "inputs": "nope", "error": None})
            ],
        }
    )
    _cli(monkeypatch, fake)
    report = _write_report(tmp_path / "replay.json")
    out = tmp_path / "nested" / "out.json"
    assert main(["import", "langsmith", "--replay", str(report), "--out", str(out)]) == 2
    assert not out.exists()
    assert not out.parent.exists()


def test_cli_replay_mixed_results_are_printed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    report_data = deepcopy(REPORT)
    report_data["cases"] = [
        {
            "trace_id": FIXED_ID,
            "finding": 2,
            "root_name": "agent",
            "original": {"failed": True, "error": "ValueError: bad city"},
            "status": "fixed",
            "input_bytes": 24,
        },
        {
            "trace_id": PASSES_ID,
            "finding": 1,
            "root_name": "agent",
            "original": {"failed": False},
            "status": "passes",
            "input_bytes": 18,
        },
        {
            "trace_id": STILL_ID,
            "finding": 3,
            "original": {"failed": True, "error": "TimeoutError"},
            "status": "fixed",
            "input_bytes": 20,
        },
        {
            "trace_id": STILL_ID,
            "finding": 4,
            "original": {"failed": True, "error": "TimeoutError"},
            "status": "still_failing",
            "input_bytes": 20,
        },
    ]
    del report_data["omitted_cases"]
    routes = _kept_routes()
    fake = Fake(routes)
    _cli(monkeypatch, fake)
    report = _write_report(tmp_path / "replay.json", report_data)
    out = tmp_path / "out.json"
    assert main(["import", "langsmith", "--replay", str(report), "--out", str(out)]) == 0
    printed = capsys.readouterr().out
    assert "imported 2" in printed
    assert "mixed results 1" in printed
    assert "still_failing" not in printed
    assert "omitted_cases" not in printed
    sidecar = json.loads(out.with_suffix(".langsmith.json").read_text(encoding="utf-8"))
    assert [row["trace_id"] for row in sidecar] == [FIXED_ID, PASSES_ID]
    assert {STILL_ID, DIFF_ID, TIMEOUT_ID, SKIP_ID, NOT_RUN_ID}.isdisjoint(
        {row["trace_id"] for row in sidecar}
    )
