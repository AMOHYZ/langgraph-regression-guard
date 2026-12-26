"""T166: one side of `lgcov bench`, in a process of its own.

Base and head are two versions of the same code. In one process they would share one copy of
every module they import, since Python hands head whatever base loaded. So `lgcov bench` starts
each side here, with that side's folders first on its path, and a run crosses over as a file.

    check  <target>                                can the graph be loaded?
    record <target> <cases.json> <runs.json>       record each case, and save the runs
    replay <target> <runs.json> <drifted> <fresh>  replay them, and save the nodes that drifted in
           [<probes>] [--live]                     each, the fresh runs, and T162's probe of each
                                                   changed node that drifted; --live runs every node
           [--ignore-path=<pointer> ...]           masked there, as lgcov.yaml's ignore_paths
    repeat <target> <runs.json> <nodes> <out> <k>  T211: run each named node live, k times on each
                                                   input it was recorded with, and save the samples

T242: `--nodes=<file>`, on any mode, first saves the graph's node names there, read as `lgcov ci`
reads head's, so `lgcov bench` can tell a node the PR added or removed from one a run didn't reach.

T169: runs are saved as each one finishes, so a crash can't lose what was already paid for.

On failure the last line of stderr says why. Exit CANT_IMPORT: the graph couldn't be loaded, so
nothing ran. Exit 1: it failed later.
"""

import importlib.util
import json
import os
import sys
from dataclasses import asdict
from pathlib import Path

from lgcov.cassette import (
    Cassette,
    Replay,
    changed_nodes,
    fingerprint_session,
    probe_nodes,
    record,
    repeat_steps,
    replay_run,
    runs_from_json,
    runs_to_json,
)
from lgcov.cli import CANT_IMPORT, _load_graph, _say_replay_notes
from lgcov.grounding_errors import start_case
from lgcov.messages import encode
from lgcov.miss_rate import trace
from lgcov.search_stub import maybe_install_from_env, pin_ollama_seed
from lgcov.snapshot import snapshot_from_compiled


def _save(path: Path, runs: list[Cassette]) -> None:
    # All of it or none: a crash mid-write can't leave half a file where a paid run was.
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_name(f"{path.name}.partial")
    partial.write_text(runs_to_json(runs), encoding="utf-8")
    partial.replace(path)


def _probes(
    graph: object, recorded: list[Cassette], drifted: list[list[str]], ignore: list[str]
) -> object:
    # T162: each node whose code changed and that drifted, run on base's input, offline.
    changed = changed_nodes(graph, recorded)
    probes = probe_nodes(graph, recorded, changed & {n for d in drifted for n in d}, ignore)
    return {n: [p.drifted, p.reason] for n, p in probes.items()}


@fingerprint_session()  # one side is one run: its cases share each node's fingerprint
def side_main(argv: list[str]) -> int:
    mode, target, *args = argv
    nodes = [a.removeprefix("--nodes=") for a in args if a.startswith("--nodes=")]  # T242
    miss_trace = next(
        (a.removeprefix("--miss-trace=") for a in args if a.startswith("--miss-trace=")), None
    )
    ignore = [a.removeprefix("--ignore-path=") for a in args if a.startswith("--ignore-path=")]
    paths = [a for a in args if not a.startswith(("--nodes=", "--miss-trace=", "--ignore-path="))]
    live = paths[-1:] == ["--live"]  # T173: run every node, serve none
    maybe_install_from_env()
    try:
        seed = os.environ.get("LGCOV_BENCH_OLLAMA_SEED")
        if seed and importlib.util.find_spec("langchain_ollama") is not None:
            # LDR binds ChatOllama with a from-import when its graph loads.
            importlib.import_module("langchain_ollama")
            pin_ollama_seed(int(seed))
        # Exception: importing user graph code can raise anything.
        graph = _load_graph(target)
    except Exception as exc:
        print(f"{type(exc).__name__}: {exc}", file=sys.stderr)
        return CANT_IMPORT
    try:
        for out in map(Path, nodes):  # T242: before any case runs, so a later crash leaves them
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(json.dumps(sorted(snapshot_from_compiled(graph).nodes)), "utf-8")
        if mode == "record":
            runs: list[Cassette] = []
            for case in json.loads(Path(paths[0]).read_text(encoding="utf-8")):
                start_case()
                runs.append(record(graph, dict(case)))
                _save(Path(paths[1]), runs)
        elif mode == "replay":
            done: list[Replay] = []
            fresh: list[Cassette] = []
            recorded = runs_from_json(Path(paths[0]).read_text(encoding="utf-8"))
            try:
                for run in recorded:
                    start_case()
                    done.append(replay_run(graph, run, ignore, serve=not live, baseline=recorded))
                    fresh.append(Cassette(run.inputs, list(done[-1].steps)))
                    _save(Path(paths[2]), fresh)
            finally:
                _say_replay_notes(done)
            drifted = [[d.node for d in r.drifts] for r in done]
            Path(paths[1]).write_text(json.dumps(drifted), encoding="utf-8")
            if miss_trace is not None:
                observed = [[asdict(item) for item in trace(run)] for run in done]
                Path(miss_trace).write_text(json.dumps(observed), encoding="utf-8")
            if len([p for p in paths if p != "--live"]) > 3:  # T162: the probes' file
                start_case()
                Path(paths[3]).write_text(
                    json.dumps(_probes(graph, recorded, drifted, ignore)), "utf-8"
                )
        elif mode == "repeat":
            recorded = runs_from_json(Path(paths[0]).read_text(encoding="utf-8"))
            nodes = json.loads(Path(paths[1]).read_text(encoding="utf-8"))
            samples = [
                asdict(p)
                for p in repeat_steps(graph, recorded, nodes, int(paths[3]), before=start_case)
            ]
            Path(paths[2]).write_text(json.dumps(samples, default=encode), encoding="utf-8")
    except Exception as exc:  # user graph code can raise anything: the parent reports it
        print(f"{type(exc).__name__}: {exc}", file=sys.stderr)
        code = 1
    else:
        code = 0
    return code


if __name__ == "__main__":
    sys.exit(side_main(sys.argv[1:]))
