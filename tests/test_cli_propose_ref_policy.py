"""T356: `lgcov propose --ref --policy-dir` reads policy from BASE, not the PR checkout."""

from __future__ import annotations

import argparse
import json
import shutil
from pathlib import Path

import pytest
from test_cli_propose import (
    BASELINE,
    CONCISE,
    CONFIG,
    DEMO_GRAPH,
    FRIENDLY,
    TAXONOMY,
    _commit,
    _git,
    _lock,
    _locked_base,
)
from test_cli_propose_ref import _locked_agent

import lgcov.cli as lgcov_cli
from lgcov.cli import lgcov_main
from lgcov.config import Config

LOOSE_CONFIG = CONFIG + "ignore_paths: [/answer]\n"
BROKEN_TAXONOMY = "not: [valid taxonomy\n"
BROKEN_BANDS = "{not json"
STRICT_BANDS = '{"version": 1, "jev_model": null, "judges": {}}\n'
LOOSE_TAXONOMY = """\
version: 1
system: demo_agent
failure_modes:
  - id: respond_drift
    description: loosened.
kpis:
  - name: respond_runs
    failure_mode: respond_drift
    node: respond
    judge: code
    description: Every run ends by responding.
    rubric: Did the run visit respond?
    check: {type: node_visited, node: respond}
"""


def _copy_policy(src: Path, dest: Path) -> None:
    dest.mkdir()
    for name in (
        "lgcov.yaml",
        TAXONOMY,
        "lgcov-round.yaml",
        "exposure.json",
        "calibration/bands.json",
        "graph.py",
        "cassettes",
    ):
        path = src / name
        if not path.exists():
            continue
        target = dest / name
        if path.is_dir():
            shutil.copytree(path, target)
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(path, target)


def _policy_base(repo: Path, tmp_path: Path) -> Path:
    base = tmp_path / "base"
    _copy_policy(repo, base)
    return base


def _run_propose(
    candidate: str,
    capsys: pytest.CaptureFixture[str],
    base: Path | None = None,
    fail_on: str | None = None,
) -> tuple[int, dict[str, object], str]:
    args = ["propose", "--ref", candidate]
    if base is not None:
        args += ["--policy-dir", str(base)]
    if fail_on is not None:
        args += ["--fail-on", fail_on]
    capsys.readouterr()
    code = lgcov_main(args)
    captured = capsys.readouterr()
    doc: dict[str, object] = json.loads(captured.out) if captured.out.strip() else {}
    return code, doc, captured.err


def _reasons(doc: dict[str, object]) -> list[str]:
    raw = doc.get("reasons", [])
    if not isinstance(raw, list):
        return []
    return [str(item) for item in raw]


def _harmful_candidate(repo: Path) -> str:
    original = Path("graph.py").read_text(encoding="utf-8")
    Path("graph.py").write_text(original.replace(CONCISE, FRIENDLY), encoding="utf-8")
    candidate = _commit(repo, "harmful prompt")
    _git(repo, "reset", "--hard", "HEAD~1")
    _lock(candidate)
    return candidate


def test_ref_policy_dir_uses_base_taxonomy_when_checkout_taxonomy_is_broken(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = tmp_path / "proj"
    head = _locked_base(repo, monkeypatch)
    _lock(head)
    base = _policy_base(repo, tmp_path)
    Path(TAXONOMY).write_text(BROKEN_TAXONOMY, encoding="utf-8")
    code, doc, err = _run_propose(head, capsys, base)
    assert code != 2, (code, doc, err)
    assert doc.get("state") != "infra"
    assert "invalid taxonomy" not in err
    assert not any("invalid taxonomy" in r for r in _reasons(doc))


def test_ref_policy_dir_ignores_looser_checkout_lgcov_yaml(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = tmp_path / "proj"
    _locked_base(repo, monkeypatch)
    candidate = _harmful_candidate(repo)
    base = _policy_base(repo, tmp_path)
    Path("lgcov.yaml").write_text(LOOSE_CONFIG, encoding="utf-8")
    code, doc, err = _run_propose(candidate, capsys, base, fail_on="root-drift")
    assert code == 1, (code, doc, err)
    assert doc["state"] == "blocked"
    assert any("root drift" in r and "respond" in r for r in _reasons(doc))


def test_ref_policy_dir_uses_base_bands_when_checkout_bands_are_broken(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = tmp_path / "proj"
    head = _locked_base(repo, monkeypatch)
    _lock(head)
    Path("calibration").mkdir()
    Path("calibration/bands.json").write_text(STRICT_BANDS, encoding="utf-8")
    head = _commit(repo, "bands")
    _lock(head)
    base = _policy_base(repo, tmp_path)
    Path("calibration/bands.json").write_text(BROKEN_BANDS, encoding="utf-8")
    code, doc, err = _run_propose(head, capsys, base)
    assert code != 2, (code, doc, err)
    assert doc.get("state") != "infra"
    assert "bands.json" not in err
    assert not any("bands.json" in r for r in _reasons(doc))


def test_ref_policy_dir_reports_a_cassette_edited_in_the_checkout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = tmp_path / "proj"
    head = _locked_base(repo, monkeypatch)
    _lock(head)
    base = _policy_base(repo, tmp_path)
    Path(BASELINE).write_text(Path(BASELINE).read_text(encoding="utf-8") + "\n", encoding="utf-8")
    seen: list[bool] = []
    real = lgcov_cli._cassettes_edited

    def wrapped(args: argparse.Namespace, cfg: Config) -> bool:
        result = real(args, cfg)
        seen.append(result)
        return result

    monkeypatch.setattr(lgcov_cli, "_cassettes_edited", wrapped)
    code, doc, err = _run_propose(head, capsys, base)
    assert seen, (code, doc, err)
    assert seen[-1] is True


def test_ref_subfolder_policy_dir_uses_base_taxonomy_when_checkout_taxonomy_is_broken(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    top = tmp_path / "top"
    head = _locked_agent(top, monkeypatch)
    _lock(head)
    agent = top / "agent"
    base = _policy_base(agent, tmp_path)
    Path(TAXONOMY).write_text(BROKEN_TAXONOMY, encoding="utf-8")
    code, doc, err = _run_propose(head, capsys, base)
    assert code != 2, (code, doc, err)
    assert doc.get("state") != "infra"
    assert "invalid taxonomy" not in err


def test_ref_subfolder_policy_dir_ignores_looser_checkout_lgcov_yaml(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    top = tmp_path / "top"
    _locked_agent(top, monkeypatch)
    candidate = _harmful_candidate(top)
    agent = top / "agent"
    base = _policy_base(agent, tmp_path)
    Path("lgcov.yaml").write_text(LOOSE_CONFIG, encoding="utf-8")
    code, doc, err = _run_propose(candidate, capsys, base, fail_on="root-drift")
    assert code == 1, (code, doc, err)
    assert doc["state"] == "blocked"


def test_ref_subfolder_policy_dir_uses_base_bands_when_checkout_bands_are_broken(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    top = tmp_path / "top"
    head = _locked_agent(top, monkeypatch)
    _lock(head)
    agent = top / "agent"
    Path("calibration").mkdir()
    Path("calibration/bands.json").write_text(STRICT_BANDS, encoding="utf-8")
    head = _commit(top, "bands")
    _lock(head)
    base = _policy_base(agent, tmp_path)
    Path("calibration/bands.json").write_text(BROKEN_BANDS, encoding="utf-8")
    code, doc, err = _run_propose(head, capsys, base)
    assert code != 2, (code, doc, err)
    assert doc.get("state") != "infra"


def test_ref_subfolder_policy_dir_reports_a_cassette_edited_in_the_checkout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    top = tmp_path / "top"
    head = _locked_agent(top, monkeypatch)
    _lock(head)
    agent = top / "agent"
    base = _policy_base(agent, tmp_path)
    Path(BASELINE).write_text(Path(BASELINE).read_text(encoding="utf-8") + "\n", encoding="utf-8")
    seen: list[bool] = []
    real = lgcov_cli._cassettes_edited

    def wrapped(args: argparse.Namespace, cfg: Config) -> bool:
        result = real(args, cfg)
        seen.append(result)
        return result

    monkeypatch.setattr(lgcov_cli, "_cassettes_edited", wrapped)
    _run_propose(head, capsys, base)
    assert seen
    assert seen[-1] is True


def test_ref_policy_dir_loosened_checkout_matches_untouched_checkout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = tmp_path / "proj"
    _locked_base(repo, monkeypatch)
    candidate = _harmful_candidate(repo)
    base = _policy_base(repo, tmp_path)
    original_config = Path("lgcov.yaml").read_text(encoding="utf-8")
    original_taxonomy = Path(TAXONOMY).read_text(encoding="utf-8")
    for fail_on, want_code, want_state in (
        (None, 0, "needs_human"),
        ("root-drift", 1, "blocked"),
    ):
        Path("lgcov.yaml").write_text(original_config, encoding="utf-8")
        Path(TAXONOMY).write_text(original_taxonomy, encoding="utf-8")
        untouched_code, untouched_doc, _ = _run_propose(candidate, capsys, base, fail_on=fail_on)
        Path("lgcov.yaml").write_text(LOOSE_CONFIG, encoding="utf-8")
        Path(TAXONOMY).write_text(LOOSE_TAXONOMY, encoding="utf-8")
        loosened_code, loosened_doc, err = _run_propose(candidate, capsys, base, fail_on=fail_on)
        assert (loosened_code, loosened_doc.get("state")) == (
            untouched_code,
            untouched_doc.get("state"),
        ), (fail_on, untouched_code, untouched_doc, loosened_code, loosened_doc, err)
        assert untouched_code == want_code
        assert untouched_doc["state"] == want_state


def test_ref_without_policy_dir_uses_checkout_policy_not_the_candidate_commit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = tmp_path / "proj"
    head = _locked_base(repo, monkeypatch)
    _lock(head)
    Path("lgcov.yaml").write_text("graph_entrypoint: missing.py:graph\n", encoding="utf-8")
    Path(TAXONOMY).write_text(BROKEN_TAXONOMY, encoding="utf-8")
    Path(BASELINE).write_text("{}\n", encoding="utf-8")
    candidate = _commit(repo, "candidate policy files")
    _git(repo, "reset", "--hard", "HEAD~1")
    _lock(candidate)
    code, doc, err = _run_propose(candidate, capsys)
    assert code == 0, (code, doc, err)
    assert doc["state"] == "needs_human"
    assert "invalid taxonomy" not in err
    assert "cannot read baseline" not in err
    assert "missing.py" not in err


def _chdir_graph(target: str) -> str:
    source = DEMO_GRAPH.read_text(encoding="utf-8")
    return source.replace(
        "from typing import Literal, TypedDict",
        "import os\nfrom typing import Literal, TypedDict",
        1,
    ).replace(
        'def respond(state: State) -> State:\n    ctx = state.get("tool_result", "")\n',
        "def respond(state: State) -> State:\n"
        f"    os.chdir({target!r})\n"
        '    ctx = state.get("tool_result", "")\n',
        1,
    )


def test_ref_restores_cwd_when_a_node_changes_the_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = tmp_path / "proj"
    _locked_base(repo, monkeypatch)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    Path("graph.py").write_text(_chdir_graph(str(elsewhere)), encoding="utf-8")
    head = _commit(repo, "node changes folder")
    _lock(head)
    before = Path.cwd()
    capsys.readouterr()
    lgcov_main(["propose", "--ref", head])
    assert Path.cwd() == before


def test_ref_restores_cwd_when_a_node_raises(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = tmp_path / "proj"
    _locked_base(repo, monkeypatch)
    source = DEMO_GRAPH.read_text(encoding="utf-8")
    Path("graph.py").write_text(
        source.replace(
            'def respond(state: State) -> State:\n    ctx = state.get("tool_result", "")\n'
            '    return {"answer": fake_llm(f"{SYSTEM_PROMPT}\\n{ctx}\\n{state[\'question\']}")}',
            "def respond(state: State) -> State:\n    raise RuntimeError('node boom')",
            1,
        ),
        encoding="utf-8",
    )
    candidate = _commit(repo, "node raises")
    _git(repo, "reset", "--hard", "HEAD~1")
    _lock(candidate)
    before = Path.cwd()
    capsys.readouterr()
    lgcov_main(["propose", "--ref", candidate])
    assert Path.cwd() == before
