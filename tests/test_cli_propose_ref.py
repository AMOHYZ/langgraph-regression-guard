"""T340: `lgcov propose --ref` imports the candidate commit, not the current checkout."""

from __future__ import annotations

import importlib
import json
import os
import shutil
import sys
import tempfile
from collections.abc import Callable
from importlib.machinery import ModuleSpec
from importlib.util import spec_from_file_location
from pathlib import Path
from types import FunctionType, ModuleType

import pytest
from test_cli_propose import (
    BASELINE,
    CONCISE,
    CONFIG,
    DEMO_BASELINE,
    DEMO_GRAPH,
    FIXTURES,
    FRIENDLY,
    TAXONOMY,
    _commit,
    _git,
    _lock,
    _locked_base,
)

import lgcov.cli as lgcov_cli
from lgcov import cassette as lgcov_cassette
from lgcov.cli import lgcov_main

SRC_CONFIG = (
    "graph_entrypoint: src/mypk/graph.py:graph\n"
    "cassette_dir: cassettes\n"
    "taxonomy_path: taxonomy.yaml\n"
    "jev_model: jev-test-1\n"
)


def _demo_with_import(import_line: str, prompt_expr: str = "P") -> str:
    source = DEMO_GRAPH.read_text(encoding="utf-8")
    old = 'SYSTEM_PROMPT = "You are a concise support agent."  # the demo PR tweaks this line'
    if old not in source:
        raise AssertionError("demo graph prompt line changed")
    return source.replace(old, f"{import_line}\nSYSTEM_PROMPT = {prompt_expr}", 1)


def _write_src_pkg(prompt: str, graph: str) -> None:
    Path("src/mypk").mkdir(parents=True, exist_ok=True)
    Path("src/mypk/__init__.py").write_text("", encoding="utf-8")
    Path("src/mypk/prompts.py").write_text(f'P = "{prompt}"\n', encoding="utf-8")
    Path("src/mypk/graph.py").write_text(graph, encoding="utf-8")
    Path("lgcov.yaml").write_text(SRC_CONFIG, encoding="utf-8")


def _assert_root_drift(code: int, captured: pytest.CaptureFixture[str]) -> None:
    out = captured.readouterr()
    doc = json.loads(out.out)
    assert code == 1, (code, doc, out.err)
    assert doc["state"] == "blocked"
    assert any("root drift" in r and "respond" in r for r in doc["reasons"])
    nodes = {n["id"]: n["label"] for n in doc["nodes"]}
    assert nodes.get("respond") == "root"


def test_ref_src_layout_prompt_module_change_is_root_drift(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = tmp_path / "proj"
    _locked_base(repo, monkeypatch)
    graph = _demo_with_import("from mypk.prompts import P")
    _write_src_pkg(CONCISE, graph)
    _commit(repo, "src layout")
    Path("src/mypk/prompts.py").write_text(f'P = "{FRIENDLY}"\n', encoding="utf-8")
    candidate = _commit(repo, "prompt module only")
    _git(repo, "reset", "--hard", "HEAD~1")
    _lock(candidate)
    monkeypatch.syspath_prepend(str((repo / "src").resolve()))
    capsys.readouterr()
    code = lgcov_main(["propose", "--ref", candidate, "--fail-on", "root-drift"])
    _assert_root_drift(code, capsys)


def test_ref_flat_layout_prompt_module_change_is_root_drift(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = tmp_path / "proj"
    _locked_base(repo, monkeypatch)
    Path("prompts.py").write_text(f'P = "{CONCISE}"\n', encoding="utf-8")
    Path("graph.py").write_text(_demo_with_import("from prompts import P"), encoding="utf-8")
    _commit(repo, "flat prompts")
    Path("prompts.py").write_text(f'P = "{FRIENDLY}"\n', encoding="utf-8")
    candidate = _commit(repo, "prompt module only")
    _git(repo, "reset", "--hard", "HEAD~1")
    _lock(candidate)
    monkeypatch.syspath_prepend("")
    capsys.readouterr()
    code = lgcov_main(["propose", "--ref", candidate, "--fail-on", "root-drift"])
    _assert_root_drift(code, capsys)


def test_ref_import_inside_node_sees_candidate_prompt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = tmp_path / "proj"
    _locked_base(repo, monkeypatch)
    source = DEMO_GRAPH.read_text(encoding="utf-8")
    source = source.replace(
        'SYSTEM_PROMPT = "You are a concise support agent."  # the demo PR tweaks this line\n',
        "",
        1,
    )
    source = source.replace(
        'def respond(state: State) -> State:\n    ctx = state.get("tool_result", "")\n'
        '    return {"answer": fake_llm(f"{SYSTEM_PROMPT}\\n{ctx}\\n{state[\'question\']}")}',
        "def respond(state: State) -> State:\n"
        "    from mypk.prompts import P\n"
        '    ctx = state.get("tool_result", "")\n'
        '    return {"answer": fake_llm(f"{P}\\n{ctx}\\n{state[\'question\']}")}',
        1,
    )
    _write_src_pkg(CONCISE, source)
    _commit(repo, "import inside node")
    Path("src/mypk/prompts.py").write_text(f'P = "{FRIENDLY}"\n', encoding="utf-8")
    candidate = _commit(repo, "prompt module only")
    _git(repo, "reset", "--hard", "HEAD~1")
    _lock(candidate)
    monkeypatch.syspath_prepend(str((repo / "src").resolve()))
    capsys.readouterr()
    code = lgcov_main(["propose", "--ref", candidate, "--fail-on", "root-drift"])
    _assert_root_drift(code, capsys)


def test_ref_readme_only_change_has_no_drift(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = tmp_path / "proj"
    _locked_base(repo, monkeypatch)
    Path("README.md").write_text("candidate readme\n", encoding="utf-8")
    candidate = _commit(repo, "readme only")
    _git(repo, "reset", "--hard", "HEAD~1")
    _lock(candidate)
    capsys.readouterr()
    code = lgcov_main(["propose", "--ref", candidate])
    captured = capsys.readouterr()
    doc = json.loads(captured.out)
    assert code == 0
    assert doc["state"] == "needs_human"
    assert not any("root drift" in r for r in doc["reasons"])
    assert not any(n.get("label") == "root" for n in doc["nodes"])


class _CheckoutFinder:
    """Load `mypk` from the current checkout even after sys.path is remapped."""

    def __init__(self, src: Path) -> None:
        self.src = src.resolve()

    def find_spec(
        self,
        fullname: str,
        path: object,
        target: ModuleType | None = None,
    ) -> ModuleSpec | None:
        del path, target
        if fullname != "mypk" and not fullname.startswith("mypk."):
            return None
        rel = Path(*fullname.split("."))
        package = self.src / rel
        init = package / "__init__.py"
        if init.is_file():
            return spec_from_file_location(
                fullname, init, submodule_search_locations=[str(package)]
            )
        module = self.src / f"{rel.as_posix()}.py"
        if module.is_file():
            return spec_from_file_location(fullname, module)
        return None


def test_ref_checkout_meta_path_finder_exits_2(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = tmp_path / "proj"
    _locked_base(repo, monkeypatch)
    graph = _demo_with_import("from mypk.prompts import P")
    _write_src_pkg(CONCISE, graph)
    _commit(repo, "src layout")
    Path("src/mypk/prompts.py").write_text(f'P = "{FRIENDLY}"\n', encoding="utf-8")
    candidate = _commit(repo, "prompt module only")
    _git(repo, "reset", "--hard", "HEAD~1")
    _lock(candidate)
    finder = _CheckoutFinder(repo / "src")
    sys.meta_path.insert(0, finder)
    capsys.readouterr()
    try:
        code = lgcov_main(["propose", "--ref", candidate])
    finally:
        sys.meta_path.remove(finder)
    err = capsys.readouterr().err
    assert code == 2
    assert "lgcov propose: --ref loaded " in err
    assert "mypk" in err
    assert str((repo / "src").resolve()) in err or str(repo.resolve()) in err
    assert "which is the current checkout, not the candidate tree" in err


def test_ref_head_with_dirty_tree_uses_the_commit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = tmp_path / "proj"
    _locked_base(repo, monkeypatch)
    original = Path("graph.py").read_text(encoding="utf-8")
    Path("graph.py").write_text(original.replace(CONCISE, FRIENDLY), encoding="utf-8")
    candidate = _commit(repo, "harmful prompt")
    _lock(candidate)
    Path("graph.py").write_text(original, encoding="utf-8")
    capsys.readouterr()
    code = lgcov_main(["propose", "--ref", candidate, "--fail-on", "root-drift"])
    _assert_root_drift(code, capsys)


def _resolved(path: Path | str) -> Path | None:
    try:
        return Path(path).resolve()
    except OSError:
        return None


def _under(path: Path, root: Path) -> bool:
    return path == root or root in path.parents


def _module_paths(module: ModuleType) -> list[Path]:
    found: list[Path] = []
    file = getattr(module, "__file__", None)
    if isinstance(file, str) and file:
        found.append(Path(file))
    raw = getattr(module, "__path__", None)
    if raw is None:
        return found
    try:
        entries = list(raw)
    except Exception:
        return found
    for entry in entries:
        if isinstance(entry, str) and entry:
            found.append(Path(entry))
    return found


def _in_candidate_unpack(path: Path) -> bool:
    resolved = _resolved(path)
    if resolved is None:
        return False
    return any(part.startswith("lgcov-propose-") for part in resolved.parts)


def _checkout_modules(repo: Path) -> dict[str, ModuleType]:
    root = repo.resolve()
    found: dict[str, ModuleType] = {}
    for name, module in sys.modules.items():
        if not isinstance(module, ModuleType):
            continue
        for loc in _module_paths(module):
            resolved = _resolved(loc)
            if resolved is not None and _under(resolved, root):
                found[name] = module
                break
    return found


def _propose_temp_names() -> set[str]:
    root = Path(tempfile.gettempdir())
    return {p.name for p in root.iterdir() if p.is_dir() and p.name.startswith("lgcov-propose-")}


def _unpack_modules() -> dict[str, ModuleType]:
    found: dict[str, ModuleType] = {}
    for name, module in sys.modules.items():
        if isinstance(module, ModuleType) and any(
            _in_candidate_unpack(loc) for loc in _module_paths(module)
        ):
            found[name] = module
    return found


def _assert_ref_imports_restored(
    before_path: list[str],
    checkout_before: dict[str, ModuleType],
    unpack_before: dict[str, ModuleType],
) -> None:
    assert sys.path == before_path
    # Overlay propose also writes into lgcov-propose-* and can leave
    # lgcov_propose_overlay loaded. Only modules that appeared during this
    # --ref run count as a candidate-tree leak.
    leftover = [
        name for name, module in _unpack_modules().items() if unpack_before.get(name) is not module
    ]
    assert leftover == []
    ref_mod = sys.modules.get("lgcov_propose_ref")
    assert ref_mod is None or unpack_before.get("lgcov_propose_ref") is ref_mod
    for name, module in checkout_before.items():
        assert sys.modules.get(name) is module, name


def _locked_agent(top: Path, monkeypatch: pytest.MonkeyPatch) -> str:
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    for who in ("AUTHOR", "COMMITTER"):
        monkeypatch.setenv(f"GIT_{who}_NAME", "lgcov test")
        monkeypatch.setenv(f"GIT_{who}_EMAIL", "test@example.invalid")
    monkeypatch.delenv("GITHUB_EVENT_PATH", raising=False)
    top.mkdir(exist_ok=True)
    agent = top / "agent"
    agent.mkdir()
    monkeypatch.chdir(agent)
    Path("lgcov.yaml").write_text(CONFIG, encoding="utf-8")
    shutil.copy(FIXTURES / "demo_taxonomy.yaml", TAXONOMY)
    Path("cassettes").mkdir()
    shutil.copy(DEMO_BASELINE, BASELINE)
    Path("graph.py").write_text(DEMO_GRAPH.read_text(encoding="utf-8"), encoding="utf-8")
    _git(top, "init", "-q")
    return _commit(top, "start")


def test_ref_restores_sys_path_and_modules_after_success(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = tmp_path / "proj"
    head = _locked_base(repo, monkeypatch)
    _lock(head)
    before_path = list(sys.path)
    checkout_before = _checkout_modules(repo)
    unpack_before = _unpack_modules()
    capsys.readouterr()
    code = lgcov_main(["propose", "--ref", head])
    assert code == 0
    _assert_ref_imports_restored(before_path, checkout_before, unpack_before)


def test_ref_restores_sys_path_and_modules_after_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = tmp_path / "proj"
    _locked_base(repo, monkeypatch)
    Path("graph.py").write_text("raise RuntimeError('candidate boom')\n", encoding="utf-8")
    candidate = _commit(repo, "broken graph")
    _git(repo, "reset", "--hard", "HEAD~1")
    _lock(candidate)
    before_path = list(sys.path)
    checkout_before = _checkout_modules(repo)
    unpack_before = _unpack_modules()
    capsys.readouterr()
    code = lgcov_main(["propose", "--ref", candidate])
    assert code == 2
    _assert_ref_imports_restored(before_path, checkout_before, unpack_before)


def test_ref_subfolder_src_layout_prompt_module_change_is_root_drift(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    top = tmp_path / "top"
    _locked_agent(top, monkeypatch)
    agent = top / "agent"
    graph = _demo_with_import("from mypk.prompts import P")
    _write_src_pkg(CONCISE, graph)
    _commit(top, "src layout")
    Path("src/mypk/prompts.py").write_text(f'P = "{FRIENDLY}"\n', encoding="utf-8")
    candidate = _commit(top, "prompt module only")
    _git(top, "reset", "--hard", "HEAD~1")
    _lock(candidate)
    monkeypatch.syspath_prepend(str((agent / "src").resolve()))
    capsys.readouterr()
    code = lgcov_main(["propose", "--ref", candidate, "--fail-on", "root-drift"])
    _assert_root_drift(code, capsys)


def test_ref_subfolder_shared_libs_prompt_change_is_root_drift(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    top = tmp_path / "top"
    _locked_agent(top, monkeypatch)
    agent = top / "agent"
    libs = top / "libs"
    pkg = libs / "sharedpk"
    pkg.mkdir(parents=True)
    (pkg / "__init__.py").write_text("", encoding="utf-8")
    (pkg / "prompts.py").write_text(f'P = "{CONCISE}"\n', encoding="utf-8")
    graph = _demo_with_import("from sharedpk.prompts import P")
    _write_src_pkg(CONCISE, graph)
    _commit(top, "shared libs prompt")
    (pkg / "prompts.py").write_text(f'P = "{FRIENDLY}"\n', encoding="utf-8")
    candidate = _commit(top, "shared prompt only")
    _git(top, "reset", "--hard", "HEAD~1")
    _lock(candidate)
    monkeypatch.syspath_prepend(str((agent / "src").resolve()))
    monkeypatch.syspath_prepend(str(libs.resolve()))
    capsys.readouterr()
    code = lgcov_main(["propose", "--ref", candidate, "--fail-on", "root-drift"])
    _assert_root_drift(code, capsys)


def test_ref_runtime_error_from_ci_result_restores_imports_and_temp(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = tmp_path / "proj"
    head = _locked_base(repo, monkeypatch)
    _lock(head)
    monkeypatch.syspath_prepend(str(repo.resolve()))
    importlib.import_module("graph")
    before_path = list(sys.path)
    checkout_before = _checkout_modules(repo)
    unpack_before = _unpack_modules()
    before_temps = _propose_temp_names()
    created: list[str] = []
    real_tmp = tempfile.TemporaryDirectory

    class HeldTemp:
        def __init__(
            self,
            suffix: str | None = None,
            prefix: str | None = None,
            dir: str | None = None,
            ignore_cleanup_errors: bool = False,
            *,
            delete: bool = True,
        ) -> None:
            self._inner = real_tmp(
                suffix=suffix,
                prefix=prefix,
                dir=dir,
                ignore_cleanup_errors=ignore_cleanup_errors,
                delete=delete,
            )
            self.name = self._inner.name
            created.append(self.name)
            finalizer = getattr(self._inner, "_finalizer", None)
            detach = getattr(finalizer, "detach", None)
            if callable(detach):
                detach()

        def cleanup(self) -> None:
            self._inner.cleanup()

    def boom(*_args: object, **_kwargs: object) -> object:
        raise RuntimeError("ci boom")

    monkeypatch.setattr(tempfile, "TemporaryDirectory", HeldTemp)
    monkeypatch.setattr(lgcov_cli, "_ci_result", boom)
    capsys.readouterr()
    try:
        with pytest.raises(RuntimeError, match="ci boom"):
            lgcov_main(["propose", "--ref", head])
        _assert_ref_imports_restored(before_path, checkout_before, unpack_before)
        assert created
        assert all(not Path(name).exists() for name in created)
        assert _propose_temp_names() == before_temps
    finally:
        for name in created:
            shutil.rmtree(name, ignore_errors=True)
        sys.modules.pop("graph", None)


def test_ref_keeps_module_first_imported_from_outside_the_repo(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = tmp_path / "proj"
    outside = tmp_path / "outside"
    outside.mkdir()
    probe = "lgcov_t329_outside_probe"
    (outside / f"{probe}.py").write_text("VALUE = 1\n", encoding="utf-8")
    _locked_base(repo, monkeypatch)
    source = DEMO_GRAPH.read_text(encoding="utf-8")
    source = source.replace(
        'def respond(state: State) -> State:\n    ctx = state.get("tool_result", "")\n'
        '    return {"answer": fake_llm(f"{SYSTEM_PROMPT}\\n{ctx}\\n{state[\'question\']}")}',
        "def respond(state: State) -> State:\n"
        f"    import {probe}\n"
        '    ctx = state.get("tool_result", "")\n'
        '    return {"answer": fake_llm(f"{SYSTEM_PROMPT}\\n{ctx}\\n{state[\'question\']}")}',
        1,
    )
    Path("graph.py").write_text(source, encoding="utf-8")
    head = _commit(repo, "outside import")
    _lock(head)
    monkeypatch.syspath_prepend(str(outside.resolve()))
    sys.modules.pop(probe, None)
    capsys.readouterr()
    code = lgcov_main(["propose", "--ref", head])
    assert code == 0
    assert probe in sys.modules
    loaded = sys.modules[probe]
    file = getattr(loaded, "__file__", None)
    assert isinstance(file, str)
    resolved = Path(file).resolve()
    assert resolved.parent == outside.resolve()


def _prompt_file_graph() -> str:
    source = DEMO_GRAPH.read_text(encoding="utf-8")
    old = 'SYSTEM_PROMPT = "You are a concise support agent."  # the demo PR tweaks this line'
    if old not in source:
        raise AssertionError("demo graph prompt line changed")
    source = source.replace(
        "from typing import Literal, TypedDict",
        "from pathlib import Path\nfrom typing import Literal, TypedDict",
        1,
    )
    return source.replace(
        old,
        'SYSTEM_PROMPT = Path("prompt.txt").read_text(encoding="utf-8").strip()',
        1,
    )


def _lock_prompt_file_candidate(repo: Path) -> str:
    Path("graph.py").write_text(_prompt_file_graph(), encoding="utf-8")
    Path("prompt.txt").write_text(CONCISE + "\n", encoding="utf-8")
    _commit(repo, "prompt from file")
    Path("prompt.txt").write_text(FRIENDLY + "\n", encoding="utf-8")
    candidate = _commit(repo, "prompt.txt only")
    _git(repo, "reset", "--hard", "HEAD~1")
    _lock(candidate)
    return candidate


def test_ref_prompt_txt_relative_read_is_root_drift(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = tmp_path / "proj"
    _locked_base(repo, monkeypatch)
    candidate = _lock_prompt_file_candidate(repo)
    capsys.readouterr()
    code = lgcov_main(["propose", "--ref", candidate, "--fail-on", "root-drift"])
    _assert_root_drift(code, capsys)


def test_ref_subfolder_prompt_txt_relative_read_is_root_drift(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    top = tmp_path / "top"
    _locked_agent(top, monkeypatch)
    candidate = _lock_prompt_file_candidate(top)
    capsys.readouterr()
    code = lgcov_main(["propose", "--ref", candidate, "--fail-on", "root-drift"])
    _assert_root_drift(code, capsys)


def test_ref_still_reads_checkout_cassette_when_candidate_drops_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = tmp_path / "proj"
    head = _locked_base(repo, monkeypatch)
    _lock(head)
    capsys.readouterr()
    assert lgcov_main(["propose", "--ref", head]) == 0
    baseline = json.loads(capsys.readouterr().out)
    Path("lgcov.yaml").write_text(
        CONFIG.replace("cassette_dir: cassettes", "cassette_dir: other-cassettes"),
        encoding="utf-8",
    )
    Path("cassettes/baseline.json").unlink()
    candidate = _commit(repo, "drop checkout cassette")
    _git(repo, "reset", "--hard", "HEAD~1")
    _lock(candidate)
    capsys.readouterr()
    code = lgcov_main(["propose", "--ref", candidate])
    captured = capsys.readouterr()
    doc = json.loads(captured.out)
    assert code == 0, captured.err
    assert doc["state"] == baseline["state"]
    assert doc["nodes"] == baseline["nodes"]
    assert "cannot read baseline" not in captured.err


def test_ref_restores_cwd_after_success(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = tmp_path / "proj"
    head = _locked_base(repo, monkeypatch)
    _lock(head)
    before = Path.cwd()
    capsys.readouterr()
    code = lgcov_main(["propose", "--ref", head])
    assert code == 0
    assert Path.cwd() == before


def test_ref_restores_cwd_after_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = tmp_path / "proj"
    _locked_base(repo, monkeypatch)
    Path("graph.py").write_text("raise RuntimeError('candidate boom')\n", encoding="utf-8")
    candidate = _commit(repo, "broken graph")
    _git(repo, "reset", "--hard", "HEAD~1")
    _lock(candidate)
    before = Path.cwd()
    capsys.readouterr()
    code = lgcov_main(["propose", "--ref", candidate])
    assert code == 2
    assert Path.cwd() == before


def test_ref_restores_cwd_after_uncaught_runtime_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = tmp_path / "proj"
    head = _locked_base(repo, monkeypatch)
    _lock(head)

    def boom(*_args: object, **_kwargs: object) -> object:
        raise RuntimeError("ci boom")

    monkeypatch.setattr(lgcov_cli, "_ci_result", boom)
    before = Path.cwd()
    capsys.readouterr()
    with pytest.raises(RuntimeError, match="ci boom"):
        lgcov_main(["propose", "--ref", head])
    assert Path.cwd() == before


def test_ref_part_file_is_relative_to_the_candidate_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = tmp_path / "proj"
    head = _locked_base(repo, monkeypatch)
    _lock(head)
    seen: list[tuple[str, str | None]] = []
    real: Callable[[FunctionType], str | None] = lgcov_cassette._part_file

    def wrapped(fn: FunctionType) -> str | None:
        result = real(fn)
        seen.append((fn.__code__.co_filename, result))
        return result

    monkeypatch.setattr(lgcov_cassette, "_part_file", wrapped)
    capsys.readouterr()
    code = lgcov_main(["propose", "--ref", head])
    assert code == 0
    candidate_files = [
        (filename, result)
        for filename, result in seen
        if _in_candidate_unpack(Path(filename)) and Path(filename).name == "graph.py"
    ]
    assert candidate_files
    assert all(result == "graph.py" for _, result in candidate_files)
