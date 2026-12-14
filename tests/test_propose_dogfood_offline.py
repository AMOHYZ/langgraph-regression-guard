"""Dogfood: `lgcov propose --node reflect_on_summary` opens zero live network sockets.

Offline $0 path for LDR-81 case a8f6c7e79f462515 (capital of France). Taxonomy is
code/fake only; serve from the committed dogfood cassette.
"""

from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
from pathlib import Path

import pytest
import yaml

from lgcov.cli import lgcov_main
from lgcov.gate_round import case_ids

FIXTURES = Path(__file__).parent / "fixtures" / "propose_dogfood_ldr81"
GRAPH = FIXTURES / "graph.py"
BASELINE = FIXTURES / "cassettes" / "baseline.json"
TAXONOMY = FIXTURES / "taxonomy.yaml"
PROMPT = (
    Path(__file__).resolve().parents[1]
    / "docs"
    / "benchmark"
    / "proposals"
    / "ldr81-reflect-on-summary.prompt.txt"
)
CASE_ID = "a8f6c7e79f462515"
CONFIG = "graph_entrypoint: graph.py:graph\ncassette_dir: cassettes\ntaxonomy_path: taxonomy.yaml\n"


def _git(repo: Path, *args: str) -> str:
    done = subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)
    return done.stdout.decode().strip()


def _commit(repo: Path, message: str) -> str:
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "--allow-empty", "-m", message)
    return _git(repo, "rev-parse", "HEAD")


def _refuse(*_args: object, **_kwargs: object) -> None:
    raise AssertionError("live network")


def _dogfood_repo(path: Path, monkeypatch: pytest.MonkeyPatch) -> str:
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    for who in ("AUTHOR", "COMMITTER"):
        monkeypatch.setenv(f"GIT_{who}_NAME", "lgcov test")
        monkeypatch.setenv(f"GIT_{who}_EMAIL", "test@example.invalid")
    monkeypatch.delenv("GITHUB_EVENT_PATH", raising=False)
    monkeypatch.delenv("LGCOV_SEARCH_RECORD", raising=False)
    monkeypatch.delenv("LGCOV_PAGE_RECORD", raising=False)
    path.mkdir(exist_ok=True)
    monkeypatch.chdir(path)
    Path("lgcov.yaml").write_text(CONFIG, encoding="utf-8")
    shutil.copy(TAXONOMY, "taxonomy.yaml")
    Path("cassettes").mkdir()
    shutil.copy(BASELINE, "cassettes/baseline.json")
    shutil.copy(GRAPH, "graph.py")
    _git(path, "init", "-q")
    return _commit(path, "dogfood start")


def _lock(head: str) -> None:
    draft: dict[str, object] = {
        "version": 1,
        "gate_cases": {"path": "cassettes/baseline.json"},
        "kpis": [{"name": "reflect_runs", "tags": ["flow"]}],
        "delta_1": 0.0,
        "prior_rho": 0.6,
        "candidates": [head],
        "stop_rules": {"max_cases": 800},
    }
    Path("lgcov-round.yaml").write_text(yaml.safe_dump(draft), encoding="utf-8")
    assert lgcov_main(["round", "new"]) == 0


def test_propose_dogfood_opens_no_connection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    assert BASELINE.is_file(), "dogfood cassette missing; re-record a8f6c7e79f462515 offline"
    assert PROMPT.is_file(), "hand-made reflect_on_summary prompt missing"
    repo = tmp_path / "proj"
    head = _dogfood_repo(repo, monkeypatch)
    _lock(head)
    monkeypatch.setattr(socket.socket, "connect", _refuse)
    monkeypatch.setattr(socket, "create_connection", _refuse)
    monkeypatch.setattr(socket, "getaddrinfo", _refuse)
    capsys.readouterr()
    code = lgcov_main(["propose", "--node", "reflect_on_summary", "--prompt", str(PROMPT)])
    captured = capsys.readouterr()
    doc = json.loads(captured.out)
    baseline = json.loads(Path("cassettes/baseline.json").read_text(encoding="utf-8"))
    assert case_ids(baseline) == (CASE_ID,)
    assert code in {0, 1}
    assert doc["exposure_recorded"] is False
    assert "lgcov guard --record" in captured.err
    assert doc["state"] != "unsupported"
    assert doc["state"] in {"needs_human", "blocked"}
    judges = {row["name"]: row["verdict"] for row in doc.get("kpis", [])}
    assert judges, "gate should print at least one KPI row with N/MDE"
    assert all(v in {"SHIP", "BLOCK", "INCONCLUSIVE"} for v in judges.values())
