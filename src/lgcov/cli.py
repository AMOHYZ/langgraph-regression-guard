"""graph-diff CLI: print node/edge changes between two graph snapshots."""

import argparse
import contextlib
import hashlib
import importlib
import importlib.machinery
import importlib.util
import io
import json
import os
import re
import subprocess
import sys
import tarfile
import tempfile
from collections import Counter
from collections.abc import Callable, Collection, Iterator, Mapping, Sequence
from dataclasses import asdict, dataclass, replace
from datetime import UTC, datetime
from importlib.metadata import version
from pathlib import Path, PurePosixPath
from time import perf_counter
from types import CodeType, ModuleType
from typing import Any

import yaml

from lgcov.adoption import (
    ChangeRecord,
    IllegalTransition,
    StaleApproval,
    acceptance_status,
    approve_bind,
    bind_accept_record,
    expires_date_utc,
    load_change_record,
    require_fresh_approval,
    save_change_record,
)
from lgcov.attribution import (
    LABELS_REVIEWED,
    LIVE_PROBE_N,
    NEEDS_LIVE,
    PENDING_REVIEW,
    ROUTING,
    Benchmark,
    NodeLabels,
    NoiseCheck,
    Probe,
    Result,
    Score,
    apply_live_probe,
    apply_send_sibling_labels,
    classify,
    demote_merged_readers,
    explain_runs,
    fill_real_pr_metrics,
    firsts_without_stream_order,
    merged_key_readers,
    parse_benchmark,
    pending_result,
    reducer_keys,
    render_markdown,
    render_real_pr_metrics,
    results_json,
    score,
    shared_reducer_writers,
)
from lgcov.audit_sample import (
    classify_rows,
    diagnostic_sample,
    format_class_counts,
    record_representative_draw,
    representative_sample,
)
from lgcov.bench_round import check as check_round
from lgcov.bench_round import (
    exposures,
    ledger_lines,
    lock_round,
    new_round,
    parse_ledger,
    parse_round,
    round_to_yaml,
    tree_state,
)
from lgcov.calibration import (
    Band,
    Bands,
    JudgeStats,
    LabelsUsed,
    Row,
    band_changes,
    bands_document,
    calibrate,
    filter_label_rows,
    judge_bands,
    labels_needed_lines,
    read_labels,
    recorded_bands,
    render_calibration,
    rows_from_overrides,
    saved_case_lines,
    uncalibrated_line,
    unknown_labeller_hint,
    upsert_case,
)
from lgcov.candidate import (
    CandidateRun,
    FreshRun,
    candidate_to_json,
    fresh_cassettes,
    parse_candidate,
)
from lgcov.cassette import (
    ON_DIVERGENCE,
    SCHEME,
    TRANSPORT_ERRORS,
    Budget,
    Cassette,
    Drift,
    NodeError,
    OnDivergence,
    Part,
    ProbeStep,
    Recording,
    Replay,
    Step,
    accept_nodes,
    attach_parts,
    changed_nodes,
    changed_parts,
    chat_parts,
    check_scheme,
    codes_with_parts,
    compared_run,
    fill_samples,
    fingerprint_session,
    graph_node_names,
    graph_shape,
    judge_probes,
    judge_repeats,
    probe_routers,
    probe_steps,
    probe_units,
    record,
    recording_from_json,
    recording_has_cost_fields,
    recording_hash,
    recording_to_json,
    replay_run,
    route_changed_runs,
    runs_from_json,
    runs_to_json,
    same_input,
    stale_parts,
    unservable,
    with_units,
)
from lgcov.cassette import (
    judge_samples as judge_noise_samples,
)
from lgcov.ci_report import CiResult, Tally, Timing, cases_copy, render_ci_report
from lgcov.code_judges import code_judge, unknown_names
from lgcov.config import DEFAULT_PATH as DEFAULT_CONFIG
from lgcov.config import (
    TIERS,
    Config,
    GateConfig,
    LangSmithConfig,
    Tier,
    TierPolicy,
    load_config,
    tier_policy,
)
from lgcov.coverage import (
    CoverageSnapshot,
    coverage_delta,
    format_coverage_line,
    node_floor_miss,
    snapshot_coverage,
)
from lgcov.decompose import decompose, graph_routers, render
from lgcov.draft import Drafter, approve, as_doc, draft, parse_traces, to_yaml
from lgcov.drift_gate import (
    FailOn,
    HarmStatus,
    Outcome,
    drift_exit_code,
    parse_fail_on,
    root_harm,
    verdict,
)
from lgcov.exposure import CaseExposure, entries, exposure_to_json, parse_exposure
from lgcov.exposure import record as record_exposure
from lgcov.gate_result import GateResult, file_hash, parse_result, result_to_json, verify_result
from lgcov.gate_round import (
    GateNow,
    JudgeLock,
    case_ids,
    classify_ci_guard_problems,
    is_full_sha,
    parse_draft,
    prompt_hash,
    reference_copy_problems,
    round_problems,
)
from lgcov.gate_round import lock_round as lock_gate_round
from lgcov.gate_round import parse_round as parse_gate_round
from lgcov.gate_round import round_to_yaml as gate_round_to_yaml
from lgcov.github_api import API_URL as GITHUB_API
from lgcov.github_api import Client, GitHub, GitHubError
from lgcov.graph_diff import GraphDiff, diff_graphs
from lgcov.grounding_errors import ERRORS_ENV, ERRORS_FILE, read_errors
from lgcov.jev_judge import JevJudge
from lgcov.judge_family import family_mismatch_warning
from lgcov.judges import KPI, FakeJudge, Judge, JudgeInfraError, NodeState
from lgcov.langsmith import (
    GetClient,
    LangSmith,
    LangSmithError,
    cases,
    experiment_url,
    from_env,
    matching,
    replay_pick,
    traces_to_cases,
)
from lgcov.lint import lint, routers_of, summary
from lgcov.llm_judge import LlmJudge
from lgcov.lock import Commits, locked_line, moved
from lgcov.messages import decode, plain, run_tools, tools_for_node
from lgcov.metrics import (
    format_summary,
    parse_records,
    pr_metrics,
    pr_name,
    record_to_json,
    summarize,
)
from lgcov.miss_rate import MissRate, measure, read_traces
from lgcov.normalize import normalize
from lgcov.page_stub import (
    BENCH_SIDE_ENV,
    PAGE_CACHE_ENV,
    PAGE_FIXTURE_ENV,
    PAGE_HASHES_ENV,
    default_page_cache_dir,
    default_page_fixture,
    load_page_fixture,
    page_record_enabled,
    pages_not_fetched_lists,
    read_page_ledger,
    status_0_counts,
    unstable_page_counts,
)
from lgcov.path_cost import (
    PathRun,
    compare_path_cost,
    format_path_cost,
    path_run_from_cassette,
    recorded_pass,
)
from lgcov.pools import (
    DEFAULT_GATE,
    DEFAULT_LINEAGE,
    DEFAULT_OPTIMISER,
    DEFAULT_ROUND,
    check_pools,
    current_judge_from_round,
    lineage_pool_mismatches,
    lineage_to_json,
    load_cases,
    parse_lineage,
    pools_paths_edited,
)
from lgcov.propose import (
    PROPOSE_FAIL_ON_DEFAULT,
    RECORD_HINT,
    ProposeNode,
    ProposeReport,
    apply_declared_prompt,
    declared_prompt,
    kpi_from_stats,
    report_to_json,
    resolve_state,
)
from lgcov.record_stale import format_stale, stale_rows
from lgcov.review import Changes, ReviewDecision, apply_decision, reject_changes, unwritable
from lgcov.review_apply import (
    FileChanges,
    changes_to_json,
    file_changes,
    job_from_json,
    node_rows,
)
from lgcov.review_command import Accept, Override, comment_event, quoted
from lgcov.review_commit import commit as review_commit
from lgcov.review_fetch import fetch
from lgcov.sampling import (
    DEFAULT_AA_FALSE_ALARMS,
    KpiStats,
    fail_reason_lines,
    gate_exit_code,
    gate_kpis,
    judge_samples,
    kpi_stats,
    load_aa_false_alarms,
    named_cases,
    render_gate_table,
    render_kpi_table,
    worse_case_lines,
)
from lgcov.search_stub import (
    LDR81,
    SearchGrounding,
    default_fixture,
    invalid_reasons,
    read_grounding,
    read_live,
    read_misses,
    record_enabled,
    recorded_empty_counts,
    should_pin,
    write_grounding,
)
from lgcov.slices import Group, group_kpis, groups_exit, render_groups
from lgcov.snapshot import Edge, GraphSnapshot, node_tools, snapshot_from_compiled
from lgcov.synthetic import (
    Agent,
    Case,
    GroundTruth,
    SharedAgent,
    aa_arms,
    every_case,
    every_held_out_case,
    every_shared_case,
    noise_rule_rates,
)
from lgcov.synthetic_harm import (
    CHECK_TAGS,
    TAXONOMY_BY_AGENT,
    harm_for_roots,
    harm_rate_counts,
)
from lgcov.synthetic_score import (
    Found,
    HarmRates,
    Rate,
    Replayed,
    build_report,
    render_section,
    replace_section,
    report_json,
    shared_report,
)
from lgcov.taxonomy import KPISpec, PendingReview, load_taxonomy
from lgcov.unsupported import (
    Unsupported,
    UnsupportedError,
    channel_fingerprints,
    guard_labels,
    visit_counts,
)
from lgcov.verdict_actions import CI_STATUSES, MODES, CodeFailure, gate_findings

# 0 = no change / accepted, 1 = graph/replay changed or named node not drifted,
# 2 = bad input (missing/unreadable/invalid).
EXIT_ERROR = 2
EXIT_NOT_DRIFTED = 1
# T166: a side of `lgcov bench` couldn't load its graph (lgcov.bench_side).
CANT_IMPORT = 3


def _output_hash(step: Step) -> str:
    # T168: where a Command sent the run counts as much as its update
    output = step.output if step.goto is None else {"goto": step.goto, "update": step.output}
    body = json.dumps(output, sort_keys=True, default=str).encode("utf-8")
    return hashlib.sha256(body).hexdigest()[:12]


def _load(path: str) -> GraphSnapshot:
    # Any: raw JSON before validation
    d: Any = json.loads(Path(path).read_text(encoding="utf-8"))
    if isinstance(d, dict) and "version" in d:
        return GraphSnapshot.from_dict(d)  # new format (to_json output)
    # legacy format: {"nodes": [...], "edges": [[a, b], ...]}
    return GraphSnapshot(
        nodes=frozenset(d["nodes"]),
        edges=frozenset(Edge(str(a), str(b)) for a, b in d["edges"]),
    )


def _taxonomy_check(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(prog="lgcov taxonomy")
    ap.add_argument("action", choices=["check"])
    ap.add_argument("path")
    args = ap.parse_args(argv)
    try:
        tax = load_taxonomy(args.path)
    except PendingReview as exc:  # T106: valid, but a human hasn't approved all of it yet
        print(f"lgcov taxonomy: {exc}", file=sys.stderr)
        return 1
    except (OSError, ValueError) as exc:
        print(f"lgcov taxonomy: invalid taxonomy: {exc}", file=sys.stderr)
        return EXIT_ERROR
    print(f"{tax.system}: {len(tax.kpi_specs)} KPIs")
    print("| name | node | judge | labels |")
    print("|---|---|---|---|")
    for spec in tax.kpi_specs:
        print(f"| {spec.name} | {spec.node} | {spec.judge} | {', '.join(spec.labels)} |")
    return 0


# T106: the client that drafts taxonomies. None is built in: `--client <file.py>:<attr>` (a
# class or function that makes one) or code that sets this provides it.
_drafter: Drafter | None = None


def _load_drafter(target: str) -> Drafter:
    path, sep, attr = target.rpartition(":")
    if not sep or not path or not attr:
        raise ValueError(f"client must be <file.py>:<attr>, got {target!r}")
    make = getattr(_import_file(path), attr, None)
    client = make() if callable(make) else None
    if not isinstance(client, Drafter):
        raise ValueError(f"{target} makes no drafting client (one with a propose method)")
    return client


def _taxonomy_draft(argv: list[str]) -> int:
    """T106: `lgcov taxonomy draft`: failure modes and KPIs proposed from traces, each one
    pending human review. It never approves; re-run, it adds only new failure signatures."""
    ap = argparse.ArgumentParser(prog="lgcov taxonomy draft")
    ap.add_argument("--description", required=True, help="what the system does (Markdown)")
    ap.add_argument("--traces", nargs="+", required=True, help="trace files (JSON)")
    ap.add_argument("--out", default="docs/taxonomy.draft.yaml", help="kept and added to")
    ap.add_argument("--system", default="agent", help="the system's name, for a new draft")
    ap.add_argument("--client", help="<file.py>:<attr>, a class or function that makes one")
    args = ap.parse_args(argv)
    out = Path(args.out)
    try:
        # Exception: the client is user code (an LLM call) and can raise anything.
        client = _load_drafter(args.client) if args.client else _drafter
        if client is None:
            print(
                "lgcov taxonomy draft: no drafting client (lgcov ships none): pass "
                "--client <file.py>:<attr>, a class or function that makes one",
                file=sys.stderr,
            )
            return EXIT_ERROR
        description = Path(args.description).read_text(encoding="utf-8")
        traces = [
            t for f in args.traces for t in parse_traces(json.loads(Path(f).read_text("utf-8")), f)
        ]
        existing = (
            as_doc(yaml.safe_load(out.read_text("utf-8")), str(out)) if out.is_file() else None
        )
        doc = draft(existing, args.system, description, traces, client)
    except Exception as exc:
        print(f"lgcov taxonomy draft: {type(exc).__name__}: {exc}", file=sys.stderr)
        return EXIT_ERROR
    added = [
        str(m["id"])
        for m in doc["failure_modes"][len(existing["failure_modes"]) if existing else 0 :]
    ]
    if not added:
        print(f"No new failure signatures in the traces: {out} unchanged.")
        return 0
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(to_yaml(doc), encoding="utf-8")
    modes = f"{len(added)} failure mode{'' if len(added) == 1 else 's'}"
    print(
        f"{modes} drafted, pending human review, in {out}: {', '.join(added)}. "
        "Approve each with `lgcov taxonomy approve <id> --reviewer <name>`."
    )
    return 0


def _taxonomy_approve(argv: list[str]) -> int:
    """T106: a human's yes to one drafted entry: a failure mode id (with its KPIs) or a KPI."""
    ap = argparse.ArgumentParser(prog="lgcov taxonomy approve")
    ap.add_argument("entry", help="a failure mode id, or a KPI name")
    ap.add_argument("--reviewer", required=True, help="who approves it")
    ap.add_argument("--file", default="docs/taxonomy.draft.yaml", help="the draft")
    args = ap.parse_args(argv)
    path = Path(args.file)
    try:
        doc = as_doc(yaml.safe_load(path.read_text(encoding="utf-8")), str(path))
        doc = approve(doc, args.entry, args.reviewer)
    except (OSError, ValueError, yaml.YAMLError) as exc:
        print(f"lgcov taxonomy approve: {exc}", file=sys.stderr)
        return EXIT_ERROR
    path.write_text(to_yaml(doc), encoding="utf-8")
    left = sum(e.get("review") == "pending" for e in [*doc["failure_modes"], *doc["kpis"]])
    print(f"Approved `{args.entry}` as {args.reviewer}; {left} entries still pending review.")
    return 0


class _SourceOnlyLoader(importlib.machinery.SourceFileLoader):
    """Always compile from source, never from __pycache__: a .pyc is reused when the
    source keeps its size and second-resolution mtime, which a quick same-length edit
    (A1 -> A2, a prompt tweak) does, and replay would then run the old graph.
    """

    def get_code(self, fullname: str) -> CodeType:
        return self.source_to_code(self.get_data(self.path), self.path)


def _hides_a_module(name: str, path: str) -> bool:
    """Would the file, registered as `name`, hide a real module from every import of it, the
    file's own too? Finding itself, or a graph lgcov loaded earlier, hides nothing."""
    try:
        found = importlib.util.find_spec(name)
    except ImportError:  # a dotted stem with no such parent
        return False
    except ValueError:  # in sys.modules with no spec, as __main__ can be
        return True
    if found is None or isinstance(found.loader, _SourceOnlyLoader):
        return False
    return found.origin is None or Path(found.origin).resolve() != Path(path).resolve()


def _import_file(path: str, name: str | None = None) -> ModuleType:
    """Import a user's file and keep it in sys.modules, as an import does: the standard library,
    pydantic and LangGraph look a class's module up there, while loading and while a node runs.

    The name is the file's stem unless a real module has it. It stays the same from one run to
    the next because fingerprints can include it (a pydantic ref, a dataclass's methods).
    """
    if name is None:
        stem = Path(path).stem
        name = f"lgcov_user_{stem}" if _hides_a_module(stem, path) else stem
    spec = importlib.util.spec_from_file_location(name, path, loader=_SourceOnlyLoader(name, path))
    if spec is None or spec.loader is None:
        raise ValueError(f"cannot import {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


# Any: a compiled graph from user code; see cassette.record for why it stays untyped.
def _load_graph(target: str, name: str | None = None) -> Any:
    path, sep, attr = target.rpartition(":")
    if not sep or not path or not attr:
        raise ValueError(f"target must be <file.py>:<attr>, got {target!r}")
    graph = getattr(_import_file(path, name), attr, None)
    if not hasattr(graph, "stream"):
        raise ValueError(f"{target} is not a compiled graph")
    return graph


def _load_runs(path: str) -> list[Cassette]:
    return runs_from_json(Path(path).read_text(encoding="utf-8"))


def _replay_under(
    cfg: Config,
    graph: Any,
    run: Cassette,
    serve: bool,
    on_divergence: OnDivergence = "flag",
    budget: Budget | None = None,
    baseline: Sequence[Cassette] = (),
    units: bool = False,
    parts: Mapping[str, Part] | None = None,
) -> Replay:
    """`replay_run` with what lgcov.yaml says to mask. `baseline`: every run of the recording.
    T193: `units` records the units inside subgraphs on the fresh steps. T239: `parts` is the
    recording's table so a served step needs matching part fingerprints."""
    return replay_run(
        graph,
        run,
        cfg.ignore_paths,
        serve,
        on_divergence,
        budget,
        mask_volatile=cfg.mask_volatile_in_key,
        baseline=baseline,
        units=units,
        parts=parts,
    )


def _drift_kinds(
    runs: list[Cassette], drifts: list[list[Drift]]
) -> tuple[dict[str, int], set[str]]:
    """Runs each node drifted in, and the root nodes. "root" = the first node to drift
    in some run, in execution order; "propagated" nodes drifted only after an earlier one.
    """
    counts: dict[str, int] = {}
    roots: set[str] = set()
    for run, run_drifts in zip(runs, drifts, strict=True):
        for node in {d.node for d in run_drifts}:
            counts[node] = counts.get(node, 0) + 1
        root = _run_root(run, run_drifts)
        if root:
            roots.add(root)
    return counts, roots


def _node_labels(
    runs: Sequence[Cassette],
    fresh: Sequence[Sequence[Step]],
    drifts: Sequence[list[Drift]],
    probes: Mapping[str, Probe],
    ignore_paths: Sequence[str] = (),
    quiet: Collection[str] = (),
    graphs: tuple[Collection[str] | None, Collection[str] | None] = (None, None),
    router_probes: Sequence[ProbeStep] = (),
    base_parts: Mapping[str, Part] | None = None,
    head_parts: Mapping[str, str | None] | None = None,
    channels: tuple[Mapping[str, str] | None, Mapping[str, str] | None] = (None, None),
) -> tuple[NodeLabels, Unsupported | None]:
    """T222: each drifted node's label, from the recorded runs, the PR's steps for each and their
    drifts: what `lgcov ci` ships and what `lgcov bench` scores, so the two can't disagree.
    Root by fingerprint and probe (`classify`, T162), then what a run's order, routers and inputs
    add (`explain_runs`: T175, T221, T230). `quiet` (T211): nodes under their noise, which get no
    label and aren't a run's first drifted node. `graphs` (T238): base's and head's node names,
    None for one that isn't known. `router_probes` (T221): which runs a changed router's route
    differed in. `base_parts` / `head_parts` (T239): recording vs head part fingerprints; a unit
    whose parts changed counts as fingerprint-changed.

    T193: units count as nodes, by their path (`answer.respond`), on both sides (`with_units`). A
    container gets no label when a unit inside it is root: the unit explains its drift.

    T133: `channels` (base, head) are state-channel fingerprints; when attribution is unsafe,
    labels are cleared and an `Unsupported` reason is returned instead."""
    top = {s.node for steps in (*(r.steps for r in runs), *fresh) for s in steps}
    route_hits = route_changed_runs(runs, fresh, router_probes)
    runs = [replace(r, steps=with_units(r.steps)) for r in runs]
    fresh = [with_units(steps) for steps in fresh]
    part_hits = changed_parts(base_parts, head_parts)
    codes = codes_with_parts(
        (
            {s.node: s.code for r in runs for s in r.steps},
            {s.node: s.code for steps in fresh for s in steps},
        ),
        part_hits,
    )
    # T175 / T221: a changed router may make its source node root when the route differed.
    routers = (
        {s.node: s.router for r in runs for s in r.steps},
        {s.node: s.router for steps in fresh for s in steps},
    )
    firsts = [_run_root(r, d) for r, d in zip(runs, drifts, strict=True)]
    nodes = [{x.node for x in d} - set(quiet) for d in drifts]
    ran = [[s.node for s in r.steps] for r in runs]
    triples = [(s.node, s.input, s.output) for r in runs for s in r.steps]
    writers = shared_reducer_writers(triples, reducer_keys(channels[0] or channels[1]))
    readers = merged_key_readers(triples, writers)
    firsts = list(firsts_without_stream_order(firsts, writers, readers))
    by_node = classify(set().union(*nodes), codes, probes, graphs)
    labelled = {*by_node.root, *by_node.propagated, *by_node.inconclusive}
    by_node = replace(by_node, parts={n: part_hits[n] for n in labelled if n in part_hits})
    same = [same_input(r, f, ignore_paths) for r, f in zip(runs, fresh, strict=True)]
    labels = explain_runs(
        by_node,
        [None if f in quiet else f for f in firsts],
        nodes,
        routers,
        ran,
        same,
        route_hits,
    )
    labels = demote_merged_readers(labels, readers)
    # T318: Send fan-out siblings — payload-first pairing + single-swap on operator.add.
    ch = channels[0] or channels[1]
    for recorded, steps in zip(runs, fresh, strict=True):
        labels, send_bad = apply_send_sibling_labels(labels, recorded.steps, steps, ch)
        if isinstance(send_bad, Unsupported):
            return labels, send_bad
    # The trust rules: the PR's code writes the units, so only a root unit, which blocks too, can
    # take its container's label away. A unit base never recorded is never propagated (`classify`).
    labels = _without_containers(labels, set(labels.root) - top)
    # T133: occurrence pairing is per run; any mismatched visit counts make attribution unsafe.
    # T318 narrows that for Send fan-out workers (see guard_labels). Case 6: pass steps so
    # add_messages id-only changes can become unsupported.
    for recorded, steps in zip(runs, fresh, strict=True):
        guarded, bad = guard_labels(
            labels,
            graphs,
            (visit_counts(recorded.steps), visit_counts(steps)),
            channels,
            steps=(recorded.steps, steps),
        )
        if bad is not None:
            return guarded, bad
    return guard_labels(labels, graphs, channels=channels)


def _without_containers(labels: NodeLabels, explaining: Collection[str]) -> NodeLabels:
    """T193: `labels` less each container of a unit in `explaining`, which explains its drift."""
    gone = {n.rsplit(".", k)[0] for n in explaining for k in range(1, n.count(".") + 1)}
    return NodeLabels(
        tuple(n for n in labels.root if n not in gone),
        tuple(n for n in labels.propagated if n not in gone),
        {n: why for n, why in labels.inconclusive.items() if n not in gone},
        {n: k for n, k in labels.routing.items() if n not in gone},
        {n: p for n, p in labels.parts.items() if n not in gone},
        {n: t for n, t in labels.notes.items() if n not in gone},
    )


def _run_root(run: Cassette, run_drifts: list[Drift]) -> str | None:
    drifted = {d.node for d in run_drifts}
    # nodes the change added are not in the baseline steps; they sort last
    # T193: a unit, by its path, before the step that holds it
    ordered = [s.node for s in with_units(run.steps) if s.node in drifted] + sorted(drifted)
    return ordered[0] if ordered else None


def _replay_markdown(
    runs: list[Cassette],
    drifts: list[list[Drift]],
    not_checked: tuple[str, ...] = (),
    labels: NodeLabels | None = None,
) -> list[str]:
    """Per-node drift table: root or propagated, and in how many runs. T162: with `labels`, root,
    propagated or inconclusive by them; without, root is the first node to drift in some run."""
    counts, roots = _drift_kinds(runs, drifts)
    roots = roots if labels is None else set(labels.root)
    unsure = {} if labels is None else labels.inconclusive
    routing = {} if labels is None else labels.routing  # T175: root, though its output held
    lines = ["### Cassette replay", ""]
    if not counts:
        return [*lines, f"No cassette drift ({len(runs)} runs)."]
    lines += ["| node | drift | runs |", "|---|---|---|"]
    for node in sorted({*counts, *routing}):
        labelled = {*roots, *unsure, *(labels.propagated if labels else ())}
        if labels and node not in labelled and any(r.startswith(f"{node}.") for r in roots):
            continue  # T193: a container a root unit explains gets no label
        kind = "root" if node in roots else "propagated"
        kind = f"inconclusive ({unsure[node]})" if node in unsure else kind
        kind = f"root ({ROUTING.format(node)})" if node in routing else kind
        # T239: name the changed parts with the root (or inconclusive) in the comment.
        causes = {} if labels is None else labels.parts
        if node in causes and node not in routing:
            named = ", ".join(f"`{p}`" for p in causes[node])
            if kind == "root":
                kind = f"root ({named})"
            elif kind.startswith("inconclusive"):
                kind = f"{kind}; {named}"
        lines.append(f"| `{node}` | {kind} | {routing.get(node, counts.get(node))}/{len(runs)} |")
    drifted = {*counts, *routing, *not_checked}
    unchanged = sorted({s.node for r in runs for s in r.steps} - drifted)
    if unchanged:
        lines += ["", "Unchanged: " + ", ".join(f"`{n}`" for n in unchanged)]
    return lines


def _divergence_lines(replays: list[Replay], on_divergence: OnDivergence) -> list[str]:
    """T089: the runs that diverged from the recording, and what that did to them."""
    runs = list(enumerate(replays, 1))
    calls = [(f"`{c.node}` in run {i}", c.how) for i, r in runs for c in r.calls]
    first = [where for where, how in calls if how == "diverged"]
    after = [where for where, how in calls if how == "after_divergence"]
    lines = []
    if first and on_divergence == "flag":
        lines.append(f"Diverged, so run live (on-divergence: flag): {', '.join(first)}.")
        lines += [f"Re-executed after divergence: {', '.join(after)}."] if after else []
    if first and on_divergence == "live":
        what = "Diverged, so the rest of the run ran live (on-divergence: live)"
        lines.append(f"{what}: {', '.join(first)}.")
    for why, label in (("diverged", "on-divergence: fail"), ("budget", "budget hit")):
        stopped = [
            f"run {i} from `{r.halt.node}` ({', '.join(f'`{n}`' for n in r.not_checked)})"
            for i, r in runs
            if r.halt is not None and r.halt.why == why
        ]
        lines += [f"Not checked ({label}): {', '.join(stopped)}."] if stopped else []
    return lines


def _rebind_lines(replays: list[Replay]) -> list[str]:
    """T165: the steps that ran live because their recorded ids couldn't be fitted to this run's."""
    return [
        f"rebind_skipped: {node} (run {i}): its recorded ids don't map one-to-one onto this "
        "run's, so it ran live."
        for i, r in enumerate(replays, 1)
        for node in r.rebind_skipped
    ]


def _raised_lines(replays: list[Replay]) -> list[str]:
    """T152: the calls that raised while the run went on. They leave no step, so nothing else
    shows that a write in one may have happened as well as the one in the call that succeeded."""
    raised = Counter((i, node) for i, r in enumerate(replays, 1) for node in r.failed_attempts)
    if not raised:
        return []
    where = ", ".join(f"`{node}` in run {i} ({n}x)" for (i, node), n in raised.items())
    return [
        f"Raised, and the run went on (a retry policy or error handler): {where}. "
        "What a failed attempt did before raising, like a write, still happened."
    ]


def _say_replay_notes(replays: list[Replay]) -> None:
    for line in [*_rebind_lines(replays), *_raised_lines(replays)]:
        print(line, file=sys.stderr)


def _harness_message(what: str, exc: BaseException) -> str:
    return f"{what}: {type(exc).__name__}: {exc}"


def _harness_error(prog: str, what: str, exc: BaseException) -> int:
    """Infra failures exit 2 and say so, so CI never reports them as a regression."""
    msg = f"{prog}: harness error, not a regression: {_harness_message(what, exc)}"
    print(msg, file=sys.stderr)
    return EXIT_ERROR


def _node_failure(prog: str, exc: NodeError) -> int:
    """T074: a node's own code raised. AGENT_FAIL whatever fail-on says (it governs drift
    only); network trouble inside the node is INFRA_ERROR instead, and still names the node.
    """
    if exc.transport:
        where = f"harness error (transport) in node `{exc.node}`, not a regression"
        print(f"{prog}: {where}: {exc.raised}", file=sys.stderr)
        return Outcome.INFRA_ERROR
    print(f"{prog}: agent failure: {exc}")
    return Outcome.AGENT_FAIL


_LIVE_HELP = "re-run every node; by default a node whose code and input match is served"
_INCONCLUSIVE_HELP = "exit 1 on an INCONCLUSIVE blocking KPI; overrides gate.inconclusive_blocks"
_MODE_HELP = "advisory: report only; only a harness error fails the check"  # T153
_APPROVED_BY_HELP = "who approved this PR, comma-separated; recorded, it changes no verdict"
_CI_STATUS_HELP = "the result of your other CI jobs; shown, it changes no verdict"


def _budget_arg(value: str) -> float:
    try:
        seconds = float(value)
    except ValueError:
        seconds = -1.0
    if not seconds >= 0:  # also catches nan
        raise argparse.ArgumentTypeError(f"must be a number of seconds >= 0, got {value!r}")
    return seconds


def _fail_on_arg(value: str) -> FailOn:
    try:
        return parse_fail_on(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from None


@fingerprint_session()  # T250 follow-up: one command, one run, one fingerprint per node
def _replay(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(prog="lgcov replay")
    ap.add_argument("target", nargs="?", help="<file.py>:<attr>; overrides graph_entrypoint")
    ap.add_argument(
        "baseline", nargs="?", help="cassette JSON; default <cassette_dir>/baseline.json"
    )
    ap.add_argument("--config", default=DEFAULT_CONFIG, help="lgcov.yaml (optional)")
    ap.add_argument("--fail-on", type=_fail_on_arg, default="any-drift", help="exit 1 on")
    ap.add_argument("--summary-json", help="also write drift counts and verdict here")
    ap.add_argument("--live", action="store_true", help=_LIVE_HELP)
    args = ap.parse_args(argv)
    try:
        cfg = load_config(args.config, {"graph_entrypoint": args.target})
    except (OSError, ValueError) as exc:
        print(f"lgcov replay: invalid config: {exc}", file=sys.stderr)
        return EXIT_ERROR
    baseline = args.baseline or str(Path(cfg.cassette_dir) / "baseline.json")
    try:
        # Exception: importing user graph code can raise anything.
        graph = _load_graph(cfg.graph_entrypoint)
    except Exception as exc:
        return _harness_error("lgcov replay", "cannot load graph", exc)
    try:
        runs = _load_runs(baseline)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        return _harness_error("lgcov replay", "cannot read baseline", exc)
    try:
        replays = [_replay_under(cfg, graph, run, not args.live, baseline=runs) for run in runs]
    except NodeError as exc:
        return _node_failure("lgcov replay", exc)
    except UnsupportedError as exc:
        print(f"lgcov replay: unsupported: {exc.unsupported.reason}", file=sys.stderr)
        return 0
    except Exception as exc:  # replay itself: no node or router raised it
        return _harness_error("lgcov replay", "replay failed outside node code", exc)
    held = [r.unsupported for r in replays if r.unsupported is not None]
    if held:
        for bad in held:
            print(f"lgcov replay: unsupported: {bad.reason}", file=sys.stderr)
        return 0
    drifts = [list(r.drifts) for r in replays]
    skipped = _rebind_lines(replays)
    notes = [*skipped, *_raised_lines(replays)]
    print("\n".join([*_replay_markdown(runs, drifts), *([""] if notes else []), *notes]))
    counts, roots = _drift_kinds(runs, drifts)
    root, downstream = sorted(roots), sorted(counts.keys() - roots)
    code = drift_exit_code(args.fail_on, len(root), len(downstream))
    if args.summary_json:
        summary = {
            "exit_code": code,
            "fail_on": args.fail_on,
            "propagated_drift": downstream,
            "propagated_drift_count": len(downstream),
            "root_drift": root,
            "root_drift_count": len(root),
            "runs": len(runs),
            "verdict": verdict(code),
        }
        if skipped:
            summary["rebind_skipped"] = sorted({n for r in replays for n in r.rebind_skipped})
        Path(args.summary_json).write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    return code


def _snapshot(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(prog="lgcov snapshot")
    ap.add_argument("--graph", help="<file.py>:<attr>; overrides graph_entrypoint")
    ap.add_argument("--config", default=DEFAULT_CONFIG, help="lgcov.yaml (optional)")
    args = ap.parse_args(argv)
    try:
        cfg = load_config(args.config, {"graph_entrypoint": args.graph})
    except (OSError, ValueError) as exc:
        print(f"lgcov snapshot: invalid config: {exc}", file=sys.stderr)
        return EXIT_ERROR
    try:
        # Exception: importing user graph code can raise anything.
        snap = snapshot_from_compiled(_load_graph(cfg.graph_entrypoint))
    except Exception as exc:
        return _harness_error("lgcov snapshot", "cannot load graph", exc)
    print(snap.to_json(), end="")
    return 0


def _coverage_cmd(argv: list[str]) -> int:
    """T083: coverage of the recorded runs (nothing re-runs), and its trend vs main."""
    ap = argparse.ArgumentParser(prog="lgcov coverage")
    ap.add_argument("--config", default=DEFAULT_CONFIG, help="lgcov.yaml (optional)")
    ap.add_argument("--graph", help="<file.py>:<attr>; overrides graph_entrypoint")
    ap.add_argument("--cassette-dir", help="overrides cassette_dir")
    ap.add_argument("--commit", default=os.environ.get("GITHUB_SHA", ""), help="commit SHA")
    ap.add_argument("--out", help="write coverage.json here")
    ap.add_argument("--baseline", help="main's coverage.json; a missing file = no baseline yet")
    args = ap.parse_args(argv)
    overrides = {"graph_entrypoint": args.graph, "cassette_dir": args.cassette_dir}
    try:
        cfg = load_config(args.config, overrides)
    except (OSError, ValueError) as exc:
        print(f"lgcov coverage: invalid config: {exc}", file=sys.stderr)
        return EXIT_ERROR
    try:
        # Exception: importing user graph code can raise anything.
        snap = snapshot_from_compiled(_load_graph(cfg.graph_entrypoint))
    except Exception as exc:
        return _harness_error("lgcov coverage", "cannot load graph", exc)
    try:
        runs = _load_runs(str(Path(cfg.cassette_dir) / "baseline.json"))
    except (OSError, ValueError, KeyError, TypeError) as exc:
        return _harness_error("lgcov coverage", "cannot read baseline", exc)
    cov = snapshot_coverage(snap, [[s.node for s in r.steps] for r in runs], args.commit)
    base = None
    if args.baseline and Path(args.baseline).is_file():
        try:
            base = CoverageSnapshot.from_json(Path(args.baseline).read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            print(f"lgcov coverage: cannot read baseline coverage: {exc}", file=sys.stderr)
            return EXIT_ERROR
    if args.out:
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text(cov.to_json(), encoding="utf-8")
    print(format_coverage_line(cov, base))
    newly = coverage_delta(base, cov).newly_uncovered if base else ()
    if newly:
        print("Newly uncovered: " + ", ".join(f"`{n}`" for n in newly))
    return 0


def _write_runs(path: Path, runs: list[Cassette]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(runs_to_json(runs), encoding="utf-8")


@fingerprint_session()
def _record(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(prog="lgcov record")
    ap.add_argument("--inputs", required=True, help="JSON list of graph input objects")
    ap.add_argument("--config", default=DEFAULT_CONFIG, help="lgcov.yaml (optional)")
    ap.add_argument("--graph", help="<file.py>:<attr>; overrides graph_entrypoint")
    ap.add_argument(
        "--schema",
        type=int,
        choices=(1, 2),
        default=2,
        help="the recording's schema. 2, the default, writes scheme, graph, and the nodes "
        "inside a subgraph (docs/design/cassette-schema.md). A secret-named key is stored as "
        "<redacted>. A reader, the Action's deciding job included, must be 0.4.0 or later. "
        "--schema 1 writes the runs only. A tool call is a unit of its tool node and is "
        "served whole when its code and arguments match",
    )
    ap.add_argument(
        "--samples",
        type=int,
        default=0,
        metavar="K",
        help="T229: run each plain node's code K more times on its recorded input and store "
        "the outputs as samples (for the noise rule). 0, the default, stores none. The "
        "deciding job reads them in noise_check",
    )
    args = ap.parse_args(argv)
    if args.samples < 0:
        ap.error("--samples must be 0 or more")
    try:
        cfg = load_config(args.config, {"graph_entrypoint": args.graph})
        graph = _load_graph(cfg.graph_entrypoint)
        # Any: raw JSON before validation
        inputs: Any = json.loads(Path(args.inputs).read_text(encoding="utf-8"))
        if not isinstance(inputs, list) or not all(isinstance(i, dict) for i in inputs):
            raise ValueError(f"{args.inputs}: must be a JSON list of input objects")
    except (OSError, ImportError, SyntaxError, ValueError) as exc:
        print(f"lgcov record: {exc}", file=sys.stderr)
        return EXIT_ERROR
    try:
        runs = [record(graph, i, units=args.schema == 2) for i in inputs]
    except UnsupportedError as exc:
        print(f"lgcov record: unsupported: {exc.unsupported.reason}", file=sys.stderr)
        return 0
    if args.samples:
        runs = [fill_samples(graph, r, args.samples) for r in runs]
    parts_table, by_node = chat_parts(graph)  # T239: chat-model fields as parts
    if by_node:
        runs = [attach_parts(r, by_node) for r in runs]
    out = Path(cfg.cassette_dir) / "baseline.json"
    if args.schema == 1:
        _write_runs(out, runs)
    else:  # T193: the recording's fields beside today's runs
        out.parent.mkdir(parents=True, exist_ok=True)
        recording = Recording(runs, 2, SCHEME, graph_shape(graph), parts_table or None)
        out.write_text(recording_to_json(recording), encoding="utf-8")
    note = f" with {args.samples} samples" if args.samples else ""
    print(
        f"recorded {len(runs)} runs to {out}" + (" in schema 2" if args.schema == 2 else "") + note
    )
    return 0


# T103: the LangSmith client; tests swap in a fake. None: an httpx.Client per request.
_langsmith_client: GetClient | None = None


_REPLAY_LEFT = (
    "still_failing",
    "fails_differently",
    "timed_out",
    "skipped",
    "not_run",
    "mixed results",
)
_REPLAY_OUT = ".lgcov-langsmith-traces/replay-cases.json"


def _import_langsmith(argv: list[str]) -> int:
    """T103 / T198: LangSmith dataset examples or root traces as lgcov cases, read-only."""
    ap = argparse.ArgumentParser(prog="lgcov import langsmith")
    ap.add_argument(
        "--traces",
        action="store_true",
        help="T198: import recent root runs (traces) instead of a dataset's examples",
    )
    ap.add_argument(
        "--replay",
        help="a langsmith replay --format json report; keep cases that replayed as fixed or passes",
    )
    ap.add_argument(
        "--dataset",
        help="the LangSmith dataset's name (required unless --traces or --replay)",
    )
    ap.add_argument(
        "--project",
        help="T198: with --traces, LangSmith project name (or LANGSMITH_PROJECT)",
    )
    ap.add_argument(
        "--out",
        default=None,
        help="where the cases go (default cases.json, or replay-cases.json with --replay)",
    )
    ap.add_argument(
        "--limit",
        type=int,
        help=(
            "import at most this many examples; with --traces, the N most recent "
            "root runs from the last 14 days, then sorted oldest first"
        ),
    )
    ap.add_argument("--split", help="import only this split of the dataset")
    args = ap.parse_args(argv)
    if args.limit is not None and args.limit < 1:
        ap.error("--limit must be at least 1")
    if args.replay:
        clash = [
            name
            for name, given in (
                ("--dataset", args.dataset),
                ("--traces", args.traces),
                ("--split", args.split),
                ("--project", args.project),
                ("--limit", args.limit is not None),
            )
            if given
        ]
        if clash:
            ap.error(f"--replay cannot be used with {', '.join(clash)}")
    elif args.traces:
        if args.dataset:
            ap.error("--dataset cannot be used with --traces")
        if args.split:
            ap.error("--split cannot be used with --traces")
    elif not args.dataset:
        ap.error("--dataset is required unless --traces is set")
    ls = from_env(_langsmith_client)
    if ls is None:
        print(
            "lgcov import langsmith: LANGSMITH_API_KEY isn't set; nothing imported",
            file=sys.stderr,
        )
        return EXIT_ERROR
    out_name = args.out or (_REPLAY_OUT if args.replay else "cases.json")
    try:
        if args.replay:
            return _import_replay(ls, Path(args.replay), Path(out_name))
        if args.traces:
            inputs, sidecar = traces_to_cases(ls.traces(args.limit, project=args.project))
            project = args.project or os.environ.get("LANGSMITH_PROJECT")
            source = "traces" + (f" (project `{project}`)" if project else "")
        else:
            dataset_id = ls.dataset_id(args.dataset)
            inputs, sidecar = cases(ls.examples(dataset_id, args.limit, args.split))
            source = f"dataset `{args.dataset}`"
    except LangSmithError as exc:
        print(f"lgcov import langsmith: {exc}", file=sys.stderr)
        return EXIT_ERROR
    out = Path(out_name)
    beside = out.with_suffix(".langsmith.json")  # example/run ids and outputs, same order
    out.parent.mkdir(parents=True, exist_ok=True)
    for path, body in ((out, inputs), (beside, sidecar)):
        path.write_text(json.dumps(body, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(
        f"Imported {len(inputs)} cases from LangSmith {source} to {out} "
        f"(ids and outputs in {beside}); record them with `lgcov record --inputs {out}`"
    )
    return 0


def _import_replay(ls: LangSmith, report_path: Path, out: Path) -> int:
    """Read a replay report, fetch kept roots, then write inputs and the sidecar."""
    try:
        report: object = json.loads(report_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        print(f"lgcov import langsmith: can't read replay report ({exc})", file=sys.stderr)
        return EXIT_ERROR
    try:
        pick = replay_pick(report)
        if pick.dry_run:
            raise LangSmithError("replay report is a dry_run; nothing to record")
        if not pick.kept:
            raise LangSmithError("replay report has no kept case")
        inputs: list[dict[str, object]] = []
        sidecar: list[dict[str, object]] = []
        for case in pick.kept:
            run = ls.root_run(case.trace_id, pick.project_id)
            given = run.get("inputs")
            if not isinstance(given, dict):
                raise LangSmithError(f"LangSmith run {case.trace_id}: its inputs aren't an object")
            inputs.append(given)
            sidecar.append(
                {
                    "trace_id": case.trace_id,
                    "project_id": pick.project_id,
                    "findings": list(case.findings),
                    "root_name": case.root_name,
                    "replay_status": case.replay_status,
                    "production_error": case.production_error,
                    "production_failed": case.production_failed,
                }
            )
    except LangSmithError as exc:
        print(f"lgcov import langsmith: {exc}", file=sys.stderr)
        return EXIT_ERROR
    beside = out.with_suffix(".langsmith.json")
    out.parent.mkdir(parents=True, exist_ok=True)
    for path, body in ((out, inputs), (beside, sidecar)):
        path.write_text(json.dumps(body, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"imported {len(inputs)}")
    for label in _REPLAY_LEFT:
        count = pick.left_out.get(label, 0)
        if count:
            print(f"{label} {count}")
    if pick.omitted_cases:
        print(f"omitted_cases {pick.omitted_cases}")
    print(f"record these on the fixed commit: lgcov record --inputs {out}")
    return 0


def _pr_head() -> str | None:
    """T103: the PR's head commit, from the pull_request event GitHub hands the job."""
    path = os.environ.get("GITHUB_EVENT_PATH")
    try:
        event: object = json.loads(Path(path).read_text(encoding="utf-8")) if path else None
    except (OSError, ValueError):
        return None
    pr = event.get("pull_request") if isinstance(event, dict) else None
    head = pr.get("head") if isinstance(pr, dict) else None
    sha = head.get("sha") if isinstance(head, dict) else None
    return sha if isinstance(sha, str) else None


def _langsmith_notes(cfg: LangSmithConfig, commit: str) -> list[str]:
    """T103: the link to the experiment on lgcov.yaml's dataset that ran on the commit this
    run tested or on the PR's head. Nothing without a dataset or with link: false; a
    missing key or a LangSmith problem is a note, never a failure."""
    if not cfg.dataset or not cfg.link:
        return []
    ls = from_env(_langsmith_client)
    if ls is None:
        return [
            "LangSmith: LANGSMITH_API_KEY isn't set (fork PRs get no secrets); no experiment "
            f"link for `{cfg.dataset}`."
        ]
    commits = {c for c in (commit, _head("."), _pr_head()) if c}
    try:
        found = matching(ls.experiments(ls.dataset_id(cfg.dataset)), commits)
    except LangSmithError as exc:
        return [f"⚠️ {exc}; no experiment link."]
    if found is None:
        return []
    url = experiment_url(ls.url, found)
    return [f"🔗 LangSmith experiment for this commit: [{found.get('name')}]({url})"]


def _accept_summary(
    path: Path,
    runs: list[Cassette],
    fresh: list[Cassette],
    results: list[tuple[Cassette, set[str]]],
    nodes: set[str],
) -> str:
    """Markdown table: node, old/new output hash, file touched."""
    lines = [
        "### Cassette accept",
        "",
        "| node | old | new | file |",
        "|---|---|---|---|",
    ]
    for node in sorted(nodes):
        if not any(node in changed for _, changed in results):
            continue
        old_hashes: list[str] = []
        new_hashes: list[str] = []
        for base, neu in zip(runs, fresh, strict=True):
            for step in base.steps:
                if step.node == node:
                    old_hashes.append(_output_hash(step))
            for step in neu.steps:
                if step.node == node:
                    new_hashes.append(_output_hash(step))
        old = ",".join(dict.fromkeys(old_hashes)) or "—"
        new = ",".join(dict.fromkeys(new_hashes)) or "—"
        lines.append(f"| `{node}` | `{old}` | `{new}` | `{path}` |")
    return "\n".join(lines) + "\n"


@fingerprint_session()
def _cassette_accept(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(prog="lgcov cassette")
    ap.add_argument("action", choices=["accept"])
    ap.add_argument(
        "--nodes",
        help="comma-separated drifted nodes to re-baseline, e.g. respond,tool",
    )
    ap.add_argument(
        "--all-drifted",
        action="store_true",
        help="re-baseline every node that currently drifts",
    )
    ap.add_argument("--config", default=DEFAULT_CONFIG, help="lgcov.yaml (optional)")
    ap.add_argument("--cassette-dir", help="overrides cassette_dir from config")
    ap.add_argument(
        "--candidate-in",
        help="take the fresh runs from this file, which `lgcov ci --candidate-out` wrote, "
        "instead of running the graph: nothing is imported",
    )
    # T155-B: when a change record is in play, refuse without a fresh approval.
    ap.add_argument("--require-approval", action="store_true", help="T155-B: need fresh approval")
    ap.add_argument("--change-record", help="path to change-record.json (T155)")
    ap.add_argument("--base-sha", help="base commit SHA to match the approval")
    ap.add_argument("--candidate-sha", help="candidate commit SHA to match the approval")
    ap.add_argument("--base-hash", help="base content hash to match the approval")
    ap.add_argument("--candidate-hash", help="candidate content hash to match the approval")
    ap.add_argument(
        "--approver",
        default="",
        help="who accepted; stamped on the shared accept record (default: local)",
    )
    ap.add_argument(
        "--expires-days",
        type=int,
        default=None,
        help="acceptance TTL in days (default 30, max 90)",
    )
    ap.add_argument("--pr", type=int, default=0, help="PR number for the accept record")
    args = ap.parse_args(argv)
    if bool(args.nodes) == args.all_drifted:
        print(
            "lgcov cassette accept: pass exactly one of --nodes or --all-drifted",
            file=sys.stderr,
        )
        return EXIT_ERROR
    if args.require_approval:
        try:
            _check_accept_approval(args)
        except (OSError, ValueError, StaleApproval) as exc:
            print(f"lgcov cassette accept: {exc}", file=sys.stderr)
            return EXIT_ERROR
    named = {n for n in (args.nodes or "").split(",") if n}
    # T186: from a candidate file no graph loads, so a stand-in entrypoint validates
    standin = "candidate.py:unused" if args.candidate_in else None
    try:
        overrides = {"cassette_dir": args.cassette_dir, "graph_entrypoint": standin}
        cfg = load_config(args.config, overrides)
        path = Path(cfg.cassette_dir) / "baseline.json"
        recording = recording_from_json(path.read_text(encoding="utf-8"))
        check_scheme(recording)  # T193: before the graph runs, which can cost model calls
        runs = recording.runs
        if args.candidate_in:  # T186: what the candidate job ran, read as data
            ran = parse_candidate(Path(args.candidate_in).read_text(encoding="utf-8"))
            fresh = fresh_cassettes(ran, runs)
        else:
            graph = _load_graph(cfg.graph_entrypoint)
            fresh = [record(graph, run.inputs, units=recording.schema != 1) for run in runs]
        if args.all_drifted:
            nodes = {
                node
                for base, neu in zip(runs, fresh, strict=True)
                for node in accept_nodes(base, neu, {s.node for s in base.steps}, cfg.ignore_paths)[
                    1
                ]
            }
            if not nodes:
                print("lgcov cassette accept: no drifted nodes", file=sys.stderr)
                return EXIT_NOT_DRIFTED
        else:
            # T193: a unit, by its path, re-records the step that holds it
            known = {
                u.node: s.node for r in (*runs, *fresh) for s in r.steps for u in with_units([s])
            }
            unknown = sorted(named - known.keys())
            if unknown:
                raise ValueError(f"unknown node {unknown[0]!r}; known: {sorted(known)}")
            nodes = {known[n] for n in named}
        results = [
            accept_nodes(b, f, nodes, cfg.ignore_paths) for b, f in zip(runs, fresh, strict=True)
        ]
    except (OSError, ImportError, SyntaxError, ValueError, KeyError, TypeError) as exc:
        print(f"lgcov cassette accept: {exc}", file=sys.stderr)
        return EXIT_ERROR
    not_drifted = sorted(n for n in nodes if not any(n in c for _, c in results))
    if not_drifted and not args.all_drifted:
        print(
            f"lgcov cassette accept: node {not_drifted[0]!r} is not drifted",
            file=sys.stderr,
        )
        return EXIT_NOT_DRIFTED
    changed_nodes = {n for _, c in results for n in c}
    if not changed_nodes:
        print("lgcov cassette accept: no drifted nodes", file=sys.stderr)
        return EXIT_NOT_DRIFTED
    # T193: the file keeps its schema and its recording's fields
    accepted = replace(recording, runs=[run for run, _ in results])
    path.write_text(recording_to_json(accepted), encoding="utf-8")
    summary = _accept_summary(path, runs, fresh, results, changed_nodes)
    summary_path = path.parent / "accept.md"
    summary_path.write_text(summary, encoding="utf-8")
    print(summary, end="")
    print(f"wrote {path}")
    print(f"wrote {summary_path}")
    return _stamp_accept_record(args, cfg, changed_nodes, "lgcov cassette accept")


def _stamp_accept_record(
    args: argparse.Namespace, cfg: Config, nodes: set[str], command: str
) -> int:
    """Every accept path stamps the shared accept record (approver + expiry)."""
    cr_path = Path(args.change_record) if args.change_record else Path("change-record.json")
    try:
        existing = load_change_record(cr_path) if cr_path.is_file() else None
        expires_days = args.expires_days
        if expires_days is None:
            expires_days = cfg.acceptance_expires_days
        stamped = bind_accept_record(
            existing,
            pr=args.pr or (existing.pr if existing is not None else 0),
            base_sha=str(args.base_sha or (existing.base_sha if existing else "0" * 40)),
            candidate_sha=str(
                args.candidate_sha or (existing.candidate_sha if existing else "0" * 40)
            ),
            base_hash=str(
                args.base_hash
                or (existing.approval.base_hash if existing and existing.approval else "")
            ),
            candidate_hash=str(
                args.candidate_hash
                or (existing.approval.candidate_hash if existing and existing.approval else "")
            ),
            approver=args.approver or "local",
            nodes=tuple(sorted(nodes)),
            expires_days=expires_days,
        )
        # Cassette accept updates the baseline; advance approved → baseline_updated.
        if stamped.state == "approved":
            stamped = stamped.advance("baseline_updated")
        save_change_record(cr_path, stamped)
        print(f"wrote {cr_path}")
    except (OSError, ValueError, IllegalTransition) as exc:
        print(f"{command}: change record: {exc}", file=sys.stderr)
        return EXIT_ERROR
    return 0


def _cassette_dir_hashes(folder: Path) -> str:
    lines = ["cassette_dir hashes:"]
    for name, data in sorted(_tree(folder).items()):
        lines.append(f"  {name} {hashlib.sha256(data).hexdigest()}")
    return "\n".join(lines) + "\n"


@fingerprint_session()
def _cassette_record_stale(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(prog="lgcov cassette record-stale")
    ap.add_argument("--config", default=DEFAULT_CONFIG, help="lgcov.yaml (optional)")
    ap.add_argument("--cassette-dir", help="overrides cassette_dir from config")
    ap.add_argument(
        "--write",
        action="store_true",
        help="write the re-recorded baseline; default is a dry run",
    )
    ap.add_argument("--change-record", help="path to change-record.json (T155)")
    args = ap.parse_args(argv)
    args.expires_days = None
    args.pr = 0
    args.base_sha = None
    args.candidate_sha = None
    args.base_hash = None
    args.candidate_hash = None
    args.approver = ""
    parts_table: dict[str, Part] | None = None
    try:
        cfg = load_config(args.config, {"cassette_dir": args.cassette_dir})
        path = Path(cfg.cassette_dir) / "baseline.json"
        recording = recording_from_json(path.read_text(encoding="utf-8"))
        check_scheme(recording)
        graph = _load_graph(cfg.graph_entrypoint)
        fresh = [record(graph, run.inputs, units=recording.schema != 1) for run in recording.runs]
        if recording.schema != 1:
            parts_table, by_node = chat_parts(graph)
            if by_node:
                fresh = [attach_parts(r, by_node) for r in fresh]
        rows = stale_rows(recording.runs, fresh, cfg.ignore_paths, cfg.mask_volatile_in_key)
    except (OSError, ImportError, SyntaxError, ValueError, KeyError, TypeError) as exc:
        print(f"lgcov cassette record-stale: {exc}", file=sys.stderr)
        return EXIT_ERROR
    print(format_stale(rows), end="")
    folder = Path(cfg.cassette_dir)
    if not args.write:
        print(_cassette_dir_hashes(folder), end="")
        print("dry-run: baseline not written")
        return 0
    written = (
        Recording(fresh, 2, SCHEME, graph_shape(graph), parts_table or None)
        if recording.schema != 1
        else Recording(fresh)
    )
    path.write_text(recording_to_json(written), encoding="utf-8")
    print(f"wrote {path}")
    print(_cassette_dir_hashes(folder), end="")
    return _stamp_accept_record(
        args, cfg, {row.node for row in rows}, "lgcov cassette record-stale"
    )


def _check_accept_approval(args: argparse.Namespace) -> None:
    """T155-B: cassette accept needs a non-stale approval when a change record is required."""
    path = Path(args.change_record) if args.change_record else Path("change-record.json")
    if not path.is_file():
        raise StaleApproval(f"no change record at {path}; run `lgcov review approve` first")
    needed = (args.base_sha, args.candidate_sha, args.base_hash, args.candidate_hash)
    if any(v is None for v in needed):
        raise ValueError(
            "with --require-approval / --change-record, pass --base-sha, --candidate-sha, "
            "--base-hash and --candidate-hash"
        )
    record = load_change_record(path)
    require_fresh_approval(
        record,
        base_sha=str(args.base_sha),
        candidate_sha=str(args.candidate_sha),
        base_hash=str(args.base_hash),
        candidate_hash=str(args.candidate_hash),
    )


def _graph_diff_lines(diff: GraphDiff) -> list[str]:
    if diff.is_empty:
        return ["No graph changes."]
    rows = [("+", "node", n) for n in sorted(diff.added_nodes)]
    rows += [("-", "node", n) for n in sorted(diff.removed_nodes)]
    rows += [("+", "edge", f"{e.source} → {e.target}") for e in sorted(diff.added_edges)]
    rows += [("-", "edge", f"{e.source} → {e.target}") for e in sorted(diff.removed_edges)]
    return ["| | kind | item |", "|---|---|---|", *(f"| {s} | {k} | {i} |" for s, k, i in rows)]


def _in_dir(base_dir: str, target: str) -> str | None:
    """The same graph file inside the base checkout; None if it lies outside the repo."""
    path, _, attr = target.rpartition(":")
    rel = Path(path)
    if rel.is_absolute():
        try:
            rel = rel.relative_to(Path.cwd())
        except ValueError:
            return None
    return f"{Path(base_dir) / rel}:{attr}"


def _base_diff(base_dir: str | None, target: str, head: GraphSnapshot) -> tuple[list[str], str]:
    """Graph diff of base vs head. A base that can't be loaded is noted, not an error."""
    if not base_dir:
        return [], "No base checkout given; graph diff skipped."
    base_target = _in_dir(base_dir, target)
    if base_target is None:
        return [], "The graph file is outside the repo; graph diff skipped."
    if not Path(base_target.rpartition(":")[0]).is_file():
        empty = GraphSnapshot(nodes=frozenset())
        note = "No graph at this path on the base branch, so every node is new."
        return _graph_diff_lines(diff_graphs(empty, head)), note
    try:
        # Exception: the base graph's own code or deps; not this PR's problem.
        # A name of its own: head runs after this, and must still find head in sys.modules.
        base = snapshot_from_compiled(_load_graph(base_target, "lgcov_base_graph"))
    except Exception as exc:
        return [], f"Could not load the base graph ({_harness_message('load', exc)}); skipped."
    return _graph_diff_lines(diff_graphs(base, head)), ""


def _policy_path(args: argparse.Namespace, path: str) -> str:
    """T154: where the gate reads a policy file: in the base checkout when there is one, so a
    PR's edit to the file can't change what grades it."""
    if not args.policy_dir:
        return path
    file = Path(path)
    if file.is_absolute():
        try:
            file = file.relative_to(Path.cwd())
        except ValueError:
            return path  # outside the PR's checkout
    return str(Path(args.policy_dir) / file)


def _first_adoption(args: argparse.Namespace) -> bool:
    """T154: nothing on the base says what to enforce yet: no lgcov.yaml, and no gate through
    the Action's inputs either (a graph input and a recorded baseline)."""
    if not args.policy_dir or Path(_policy_path(args, args.config)).is_file():
        return False
    baseline = Path(_policy_path(args, args.cassette_dir or "cassettes")) / "baseline.json"
    return not (args.graph and baseline.is_file())


def _moved_graph(args: argparse.Namespace, cfg: Config) -> str:
    """T154: why a graph this PR moved won't load: the base's lgcov.yaml names the old path."""
    if not args.policy_dir or args.graph or Path(cfg.graph_entrypoint.rpartition(":")[0]).exists():
        return ""
    return (
        f"\nlgcov.yaml on the base names `{cfg.graph_entrypoint}`, and this PR has no such file. "
        "The gate reads lgcov.yaml from the base, so land the new path first, or keep a shim "
        "at the old one."
    )


def _cassette_mark(data: bytes) -> tuple[str, bytes | None] | bytes:
    """Hash a recording without duration/tokens. Keep raw bytes when those fields are absent."""
    try:
        text = data.decode("utf-8")
        digest = recording_hash(text)
        raw = None if recording_has_cost_fields(text) else data
        return digest, raw
    except (UnicodeDecodeError, ValueError, json.JSONDecodeError, TypeError, KeyError):
        return data


def _cassette_content(folder: Path) -> dict[str, tuple[str, bytes | None] | bytes]:
    """T327: cassette files with duration and tokens left out of each recording hash."""
    return {name: _cassette_mark(data) for name, data in _tree(folder).items()}


def _cassette_marks_differ(
    here: dict[str, tuple[str, bytes | None] | bytes],
    base: dict[str, tuple[str, bytes | None] | bytes],
) -> bool:
    if here.keys() != base.keys():
        return True
    for name, left in here.items():
        right = base[name]
        if left == right:
            continue
        if isinstance(left, tuple) and isinstance(right, tuple):
            if left[0] != right[0]:
                return True
            # Hashes match: a clock or token field may explain the byte difference.
            if left[1] is None or right[1] is None:
                continue
            if left[1] != right[1]:
                return True
            continue
        return True
    return False


def _cassettes_edited(args: argparse.Namespace, cfg: Config) -> bool:
    """T154: this PR changed the expected outputs it is graded on. The gate still uses them,
    or `cassette accept` could never pass in its own PR. T327: duration and tokens are not
    expected outputs, so a clock or token difference alone is not an edit."""
    base = _policy_path(args, cfg.cassette_dir)
    return bool(args.policy_dir) and _cassette_marks_differ(
        _cassette_content(Path(cfg.cassette_dir)), _cassette_content(Path(base))
    )


def _pools_edited(args: argparse.Namespace) -> bool:
    """T124: this PR changed lineage.json or a case pool; the gate reads those from the base."""
    if not args.policy_dir:
        return False
    return pools_paths_edited(Path("."), Path(args.policy_dir))


def _base_channels(args: argparse.Namespace, cfg: Config) -> dict[str, str] | None:
    """T133: state-channel fingerprints from the base checkout's graph, when that checkout is
    available. None when there is no base dir or the graph won't load."""
    if not args.base_dir:
        return None
    target = _in_dir(args.base_dir, cfg.graph_entrypoint)
    if target is None or not Path(target.rpartition(":")[0]).is_file():
        return None
    try:
        return channel_fingerprints(_load_graph(target, "lgcov_base_channels"))
    except Exception:
        return None


def _base_graph(
    args: argparse.Namespace, cfg: Config, cassettes_edited: bool
) -> tuple[frozenset[str] | None, str]:
    """T243: base's node names from the trusted baseline, and a harness error when that
    recording's parts are stale against the base checkout. Empty error when the check passes or
    doesn't apply. A re-record-only PR (`cassettes_edited`) skips the stale block."""
    root = args.policy_dir or args.base_dir
    folder = _policy_path(args, cfg.cassette_dir) if args.policy_dir else cfg.cassette_dir
    path = Path(folder) / "baseline.json"
    try:
        recording = recording_from_json(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, KeyError, TypeError):
        return None, ""
    gone = stale_parts(recording.parts, Path(root)) if root else []
    if gone and not cassettes_edited:
        named = ", ".join(f"`{n}`" for n in gone)
        return None, (
            f"The baseline is stale: base's code no longer matches the recording for {named}. "
            "Re-record with `lgcov record`."
        )
    # Parts with no base checkout: leave graph unknown; the check can't run on PR code alone.
    if recording.parts and not root:
        return None, ""
    return graph_node_names(recording.graph), ""


def _policy_files(args: argparse.Namespace) -> list[str]:
    return [args.config, *([args.taxonomy] if args.taxonomy else []), args.bands]


def _bytes(path: str) -> bytes | None:
    return Path(path).read_bytes() if Path(path).is_file() else None


def _policy_hashes(args: argparse.Namespace) -> dict[str, str]:
    """T154: each policy file's hash, from where the gate reads it."""
    return {f: file_hash(_bytes(_policy_path(args, f))) for f in _policy_files(args)}


def _policy_notes(args: argparse.Namespace, cfg: Config, cassettes_edited: bool) -> list[str]:
    """T154: what this PR edited of the gate's own inputs, for the report."""
    if not args.policy_dir:
        return []
    edited = [f for f in _policy_files(args) if _bytes(f) != _bytes(_policy_path(args, f))]
    notes = []
    if edited:
        notes.append(
            f"{_quoted(edited)}: read from the base commit, so this PR's edits apply after "
            "it merges."
        )
    if cassettes_edited:
        notes.append(
            f"⚠️ This PR changes `{cfg.cassette_dir}`, the expected outputs this gate compares "
            "against, and the gate used its version. Check that diff."
        )
    return notes


@dataclass(frozen=True)
class _GatePolicy:
    """T179: what a gate run reads before either half of it starts, from the base on a PR."""

    cfg: Config
    tier: Tier
    rules: TierPolicy
    budget: float | None  # seconds for live node calls
    l2: tuple[list[KPISpec], list[Judge]] | None = None
    advisory: frozenset[str] = frozenset()
    flagged: frozenset[str] = frozenset()
    llm_code: int = 0
    llm_notes: tuple[str, ...] = ()
    calibration: tuple[str, ...] = ()
    kpi_nodes: frozenset[str] | None = None  # T104: for lint; None: no taxonomy, no check


def _gate_policy(args: argparse.Namespace) -> _GatePolicy | str:
    """lgcov.yaml, the taxonomy and the bands; a string says why they can't be read."""
    overrides = {"graph_entrypoint": args.graph, "cassette_dir": args.cassette_dir}
    # T154: a fix or a new file in this PR can't help until it merges, so a broken policy says so.
    from_base = (
        "\nThis is read from the base commit, so this PR's edits apply after it merges."
        if args.policy_dir
        else ""
    )
    try:
        cfg = load_config(_policy_path(args, args.config), overrides)
    except (OSError, ValueError) as exc:
        return f"invalid lgcov.yaml: {exc}{from_base}"
    tier: Tier = args.tier or cfg.tier
    rules = tier_policy(tier, cfg.samples_per_case)
    budget = rules.budget if args.budget_seconds is None else args.budget_seconds
    if not args.taxonomy:
        return _GatePolicy(cfg, tier, rules, budget)
    try:
        every = list(load_taxonomy(_policy_path(args, args.taxonomy)).kpi_specs)
        llm = [s.name for s in every if s.judge == "llm"]
        llm_factory = _llm_judge_factory(cfg)
        runs_llm = rules.llm_judges and llm_factory is not None
        specs = every if runs_llm else [s for s in every if s.judge != "llm"]
        l2 = (
            specs,
            [
                _l2_judge(
                    spec,
                    cfg.jev_model,
                    cfg.jev_timeout_s,
                    llm_factory,
                    cfg.llm_model,
                    cfg.llm_base_url,
                )
                for spec in specs
            ],
        )
    except (OSError, ValueError) as exc:
        return f"invalid taxonomy: {exc}{from_base}"
    try:
        advisory, flagged, calibration = _gate_bands(_policy_path(args, args.bands), every, cfg)
    except (OSError, ValueError) as exc:
        return f"invalid lgcov.yaml or bands.json: {exc}{from_base}"
    llm_notes, llm_code = _llm_notes(llm, advisory, rules.llm_judges, llm_factory is not None)
    return _GatePolicy(
        cfg,
        tier,
        rules,
        budget,
        l2,
        advisory,
        flagged,
        llm_code,
        tuple(llm_notes),
        tuple(calibration),
        frozenset(s.node for s in every),
    )


def _run_candidate(args: argparse.Namespace, policy: _GatePolicy, budget: Budget) -> CandidateRun:
    """T179: the half of a gate run that runs the PR's code: it loads the graph and replays the
    runs. Nothing here judges, compares or decides."""
    cfg = policy.cfg
    budget.seconds = policy.budget
    cassette = Path(cfg.cassette_dir)
    baseline = (cassette if cassette.is_absolute() else Path.cwd() / cassette) / "baseline.json"
    with _candidate_folder(args):
        run = _candidate_graph(args, policy, budget, baseline)
    _raise_ref_leak(args)
    return run


def _candidate_graph(
    args: argparse.Namespace, policy: _GatePolicy, budget: Budget, baseline: Path
) -> CandidateRun:
    cfg = policy.cfg
    try:
        # Exception: importing user graph code can raise anything.
        module_name = getattr(args, "graph_module", None)
        graph = _load_graph(
            cfg.graph_entrypoint, module_name if isinstance(module_name, str) else None
        )
        head = snapshot_from_compiled(graph)
    except Exception as exc:
        msg = _harness_message("cannot load graph", exc) + _moved_graph(args, cfg)
        return CandidateRun(harness_error=msg)
    graph_lines, graph_note = _base_diff(args.base_dir, cfg.graph_entrypoint, head)
    run = CandidateRun(
        tier=policy.tier, head=head, graph_lines=tuple(graph_lines), graph_note=graph_note
    )
    try:
        recording = recording_from_json(baseline.read_text(encoding="utf-8"))
        runs = recording.runs
    except (OSError, ValueError, KeyError, TypeError) as exc:
        return replace(run, harness_error=_harness_message("cannot read baseline", exc))
    kpi_nodes = None if policy.kpi_nodes is None else set(policy.kpi_nodes)
    found = lint(head, routers_of(graph), {s.node for r in runs for s in r.steps}, kpi_nodes)
    run = replace(  # T104: before replay; warnings only, it never blocks
        run, lint_summary=summary(found), lint_lines=tuple(f.line() for f in found)
    )
    serve = policy.rules.serve and not args.live
    budget.expected_live = unservable(graph, runs) if serve else sum(len(r.steps) for r in runs)
    agent_start = perf_counter()
    units = any(s.units for r in runs for s in r.steps)  # T193: a baseline that holds units
    try:
        replays = [
            _replay_under(
                cfg,
                graph,
                recorded,
                serve,
                args.on_divergence,
                budget,
                runs,
                units,
                recording.parts,
            )
            for recorded in runs
        ]
    except NodeError as exc:
        original = exc.raised
        if exc.transport:
            return replace(run, harness_error=original, harness_node=exc.node)
        return replace(run, crash=f"Node `{exc.node}` raised {original}", crash_node=exc.node)
    except UnsupportedError as exc:
        return replace(run, unsupported=(exc.unsupported.reason,))
    except Exception as exc:  # replay itself: no node or router raised it
        return replace(run, harness_error=_harness_message("replay failed outside node code", exc))
    held = tuple(r.unsupported.reason for r in replays if r.unsupported is not None)
    if held:
        return replace(
            run,
            unsupported=held,
            agent_seconds=perf_counter() - agent_start,
            budget_hit=budget.hit,
            channels=channel_fingerprints(graph) or None,
        )
    probes = probe_steps(graph, runs, changed_nodes(graph, runs))  # T162: offline, no verdict
    probes += probe_units(graph, runs) if units else ()  # T193: units read the same way
    probes += probe_routers(graph, runs)  # T221: changed routers on base's router_state
    # T239: head's part fingerprints for the deciding job (schema 3 when any).
    head_parts = {name: part.get("fingerprint") for name, part in chat_parts(graph)[0].items()}
    return replace(
        run,
        fresh=tuple(FreshRun(r.steps, r.calls, r.halt) for r in replays),
        probes=probes,
        parts=head_parts or None,
        channels=channel_fingerprints(graph) or None,
        agent_seconds=perf_counter() - agent_start,
        budget_hit=budget.hit,
    )


def _evaluate(
    args: argparse.Namespace, policy: _GatePolicy, run: CandidateRun, start: float
) -> CiResult:
    """T179: the half of a gate run that decides. It only reads: what the other half ran, the
    PR's cassette and the base's policy. So it needs no project install, and with the other half
    in another job, the PR's code never runs where this does."""
    fail_on: FailOn = args.fail_on
    cfg, l2 = policy.cfg, policy.l2
    if run.head is None:
        return CiResult(fail_on, harness_error=run.harness_error)
    edited = _cassettes_edited(args, cfg)
    pools_edited = _pools_edited(args)
    partial = CiResult(
        fail_on,
        run.graph_lines,
        run.graph_note,
        cassettes_edited=edited,
        pools_edited=pools_edited,
        lint_summary=run.lint_summary,
        lint_lines=run.lint_lines,
    )
    if run.harness_error:
        return replace(partial, harness_error=run.harness_error, harness_node=run.harness_node)
    if run.crash:
        return replace(partial, crash=run.crash, root_drift=(run.crash_node,))
    if run.unsupported:
        return replace(partial, unsupported=run.unsupported)
    try:
        path = Path(cfg.cassette_dir) / "baseline.json"
        recording = recording_from_json(path.read_text(encoding="utf-8"))
        runs = recording.runs
    except (OSError, ValueError, KeyError, TypeError) as exc:
        return replace(partial, harness_error=_harness_message("cannot read baseline", exc))
    if len(run.fresh) != len(runs):
        msg = (
            "The candidate job's result doesn't match this PR's cassette: "
            f"{len(run.fresh)} runs replayed, {len(runs)} recorded."
        )
        return replace(partial, harness_error=msg)
    replays = [
        compared_run(recorded, fresh.steps, fresh.calls, fresh.halt, cfg.ignore_paths)
        for recorded, fresh in zip(runs, run.fresh, strict=True)
    ]
    pairs = [(list(r.drifts), list(r.steps)) for r in replays]
    drifts = [d for d, _ in pairs]
    try:
        probes = judge_probes(runs, run.probes, cfg.ignore_paths)
    except ValueError as exc:
        return replace(partial, harness_error=_harness_message("cannot use the probes", exc))
    # T162: root by fingerprint and probe. Under fail-on: root-drift an inconclusive node blocks
    # with the roots, since a live model node can't be probed until T211.
    firsts = [_run_root(r, d) for r, d in zip(runs, drifts, strict=True)]
    nodes = [{x.node for x in d} for d in drifts]
    # T243: base's node names from the base checkout's recording when it isn't stale. A PR that
    # only re-records is exempt (`cassettes_edited`), or the fix couldn't merge.
    base_nodes, stale_msg = _base_graph(args, cfg, edited)
    if stale_msg:
        return replace(partial, harness_error=stale_msg)
    graphs = (base_nodes, run.head.nodes)
    # T229: base's recorded samples feed the noise rule without re-running base's code.
    fresh_steps = [f.steps for f in run.fresh]
    checks = judge_noise_samples(runs, fresh_steps, cfg.ignore_paths)
    base_codes = {s.node: s.code for r in runs for s in with_units(r.steps)}
    head_codes = {s.node: s.code for steps in fresh_steps for s in with_units(steps)}
    changed = {n for n in checks if base_codes.get(n) != head_codes.get(n)}
    noise_probes = {n: Probe(checks[n].drifted or None, checks[n].verdict) for n in changed}
    quiet = {n for n, c in checks.items() if not c.drifted} - changed
    base_channels = _base_channels(args, cfg)
    labels, unsupported = _node_labels(
        runs,
        fresh_steps,
        drifts,
        {**probes, **noise_probes},
        cfg.ignore_paths,
        quiet=quiet,
        graphs=graphs,
        router_probes=run.probes,  # T221: which runs a changed router's route differed in
        base_parts=recording.parts,  # T239: recording vs head part fingerprints
        head_parts=run.parts,
        channels=(base_channels, run.channels),
    )
    unsupported_reasons = (unsupported.reason,) if unsupported else ()
    blocking = {*labels.root, *labels.inconclusive}
    root, downstream = sorted(blocking), list(labels.propagated)
    # T199: the comment's tally line: each run's root and inconclusive nodes, in run order.
    in_order = [
        s.node for r, n in zip(runs, nodes, strict=True) for s in with_units(r.steps) if s.node in n
    ]
    named = dict.fromkeys(n for n in [*in_order, *root] if n in blocking)
    tally = Tally(len(runs), sum(1 for d in drifts if d), tuple(named))
    # T083: coverage of the runs replay just did; nothing executes again for it.
    cov = snapshot_coverage(run.head, [[s.node for s in steps] for _, steps in pairs], args.commit)
    if args.coverage_out:
        Path(args.coverage_out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.coverage_out).write_text(cov.to_json(), encoding="utf-8")
    base, note = _coverage_baseline(args.coverage_baseline)
    # T089: nodes a run stopped before (divergence or budget) are INCONCLUSIVE, never a fail.
    not_checked = tuple(dict.fromkeys(n for r in replays for n in r.not_checked))
    under_floor = node_floor_miss(cov, cfg.thresholds.min_node_coverage)
    diverged = [
        *_divergence_lines(replays, args.on_divergence),
        *_rebind_lines(replays),
        *_raised_lines(replays),
    ]
    calls = [c for r in replays for c in r.calls]
    timing = Timing(
        0.0,
        run.agent_seconds,
        live=sum(1 for c in calls if c.how != "served"),
        served=sum(1 for c in calls if c.how == "served"),
        budget=policy.budget,
        budget_hit=run.budget_hit,
    )
    base_runs, base_notes = _base_runs(args, cfg) if edited else (list[Cassette](), list[str]())
    paired, removed = _pair_with_base(runs, base_runs, cfg.ignore_paths)
    no_data: list[str] = []
    if l2 is not None:  # T197: before anything below reads the KPIs
        recorded = [r.steps for r in (*runs, *base_runs)]
        l2, no_data = _known_sequences(l2, recorded, [steps for _, steps in pairs], run.head)
    result = replace(
        partial,
        inconclusive_blocks=args.fail_on_inconclusive or cfg.gate.inconclusive_blocks,
        replay_lines=(
            *_replay_markdown(runs, drifts, not_checked, labels),
            *([""] if diverged else []),
            *diverged,
        ),
        root_drift=tuple(root),
        propagated_drift=tuple(downstream),
        first_drift=tuple(n for n in dict.fromkeys(firsts) if n),
        inconclusive=tuple(sorted(labels.inconclusive)),
        tally=tally,
        coverage_line=format_coverage_line(cov, base),
        newly_uncovered=coverage_delta(base, cov).newly_uncovered if base else (),
        under_floor=under_floor,
        notes=(
            *_policy_notes(args, cfg, edited),
            *base_notes,
            *_removed_note(removed, cfg.cassette_dir),
            *policy.llm_notes,
            *_whole_run_note(l2[0] if l2 else []),
            *no_data,
            *([note] if note else []),
            *(
                [w]
                if (w := family_mismatch_warning(cfg.gate_judge_family, cfg.optimised_model_family))
                else []
            ),
            *([f"Latest nightly run on main: {args.nightly_url}"] if args.nightly_url else []),
            *_langsmith_notes(cfg.langsmith, args.commit),
        ),
        tier=policy.tier,
        not_checked=not_checked,
        unsupported=unsupported_reasons,
        timing=replace(timing, total=run.seconds + perf_counter() - start),
    )
    try:
        changes = _calibration_changes(args, l2[0] if l2 else [], cfg)
    except (OSError, ValueError) as exc:  # a broken label file in the PR: say so, don't fail
        changes = [f"⚠️ could not recompute the bands from {Path(args.bands).parent}/: {exc}"]
    result = replace(result, calibration_lines=tuple(changes))
    if l2 is None:
        # T262: no KPI/check → every root is unmeasured.
        return replace(
            result,
            harm_status={n: "unmeasured" for n in root},
            harm_reasons=dict.fromkeys(root, "no covering check"),
        )
    judge_start = perf_counter()
    try:
        saved = _saved_cases(Path(_policy_path(args, args.bands)).parent / "cases", l2[0])
        extra = sum(len(saved.get(s.name, [])) for s in l2[0] if s.judge != "code")
        stopped = frozenset(i for i, r in enumerate(replays) if r.not_checked)
        stats, gate = _ci_gate(
            args,
            cfg,
            policy.rules.k,
            policy.advisory,
            policy.flagged,
            *l2,
            runs,
            pairs,
            extra,
            stopped,
        )
    except Exception as exc:  # a judge's own bug or the call limit: harness, not the PR's graph
        msg = _harness_message("L2 gate failed", exc)
        return replace(result, harness_error=msg)
    tokens = [s.tokens_total for s in stats if s.tokens_total]  # code judges report 0
    judged = replace(
        timing,
        judges=perf_counter() - judge_start,
        judge_calls=sum(s.samples for s in stats),
        tokens=sum(tokens) if tokens else None,
    )
    groups = _groups(stats, l2[0], cfg, gate)
    findings = gate_findings(stats, groups)
    hidden = _hidden_failures(*l2, stats, [steps for _, steps in pairs], paired, stopped)
    worse = {s.kpi: {*s.worse} for s in stats}
    for failure in hidden:  # a re-baseline can't hide a run from the tally either
        worse[failure.kpi] |= {*failure.cases}
    by_kpi = tuple((kpi, len(cases)) for kpi, cases in worse.items() if cases)
    runs_worse = {case.split("/", 1)[0] for cases in worse.values() for case in cases}  # run-{i}
    # T262: harm status from this run's KPIs/code checks only (never a truth label).
    failed_kpis = {f.kpi for f in findings.code_failures} | {f.kpi for f in hidden}
    failed_kpis |= {s.kpi for s in stats if s.blocking and s.decision == "BLOCK"}
    kpi_checks: dict[str, dict[str, object] | None] = {
        spec.name: (dict(spec.check) if spec.check is not None else None) for spec in l2[0]
    }
    kpi_judges = {spec.name: spec.judge for spec in l2[0]}
    # First-seen node order across PR replays (upstream vs downstream for observe-root).
    # Prefer unit paths so subgraph names like sub.inner participate in observe-root.
    path_nodes: list[str] = []
    for _, steps in pairs:
        for step in with_units(steps):
            if step.node not in path_nodes:
                path_nodes.append(step.node)
    # A KPI skipped by `when:` on every sample has n=0 / no samples — not judged.
    judged_kpis = frozenset(s.kpi for s in stats if s.samples > 0 or s.n > 0)
    harm, harm_reasons = root_harm(
        root,
        {spec.name: spec.node for spec in l2[0]},
        frozenset(failed_kpis),
        judged_kpis,
        kpi_checks=kpi_checks,
        path=tuple(path_nodes) or None,
        kpi_judges=kpi_judges,
    )
    return replace(
        result,
        tally=replace(tally, worse=len(runs_worse), worse_by_kpi=by_kpi) if stats else tally,
        samples=policy.rules.k if stats else 0,
        gate=replace(
            findings, infra=findings.infra or bool(policy.llm_code), hidden_failures=hidden
        ),
        harm_status=harm,
        harm_reasons=harm_reasons,
        l2_lines=(
            *policy.calibration,
            *([""] if policy.calibration and stats else []),
            *(_l2_tables(stats, groups, gate, cfg.aa_false_alarms) if stats else ()),
            *(["", *lowered] if (lowered := worse_case_lines(stats)) else []),
            *(["", *why] if (why := fail_reason_lines(stats)) else []),
        ),
        # T186: what each model judge said on the PR, for `/lgcov override` to read
        cases_copy=cases_copy(
            _pr_head(),
            {s.kpi: {c: pr for c, _, pr in s.case_labels} for s in stats if s.case_labels},
        ),
        timing=replace(judged, total=run.seconds + perf_counter() - start),
        calibration_lines=(*changes, *_rejudge(saved, l2[0], l2[1])),
        kpi_stats=tuple(stats),
    )


def _read_candidate(path: str, tier: str) -> CandidateRun:
    """T179: what the candidate job left. That job runs the PR's code, so the file is only that
    code's word, and one this job can't use gives no verdict."""
    try:
        run = parse_candidate(Path(path).read_text(encoding="utf-8"))
    except FileNotFoundError:
        msg = "The candidate job left no result, so this PR has no verdict. Its log says why."
        return CandidateRun(harness_error=msg)
    except Exception as exc:  # that code wrote this file, so anything can come out of it
        return CandidateRun(
            harness_error=_harness_message("The candidate job's result can't be read", exc)
        )
    if run.head is None:
        return run
    here = _head(".") or ""
    if run.commit != here:
        msg = (
            f"The candidate job ran on `{run.commit[:7]}`, and this job reads the PR at "
            f"`{here[:7]}`: use a plain `actions/checkout` in the candidate job."
        )
        return CandidateRun(harness_error=msg)
    if run.tier != tier:
        msg = (
            f"The candidate job ran tier `{run.tier}`, and this job's is `{tier}`: give both jobs "
            "the same inputs."
        )
        return CandidateRun(harness_error=msg)
    return run


@fingerprint_session()  # one-job ci, the deciding job, and each selfcheck fixture
def _ci_result(args: argparse.Namespace) -> CiResult:
    start = perf_counter()
    budget = Budget(None, perf_counter)  # T089: from the start of the run; seconds below
    fail_on: FailOn = args.fail_on
    if args.harness_error:
        return CiResult(fail_on, harness_error=args.harness_error)
    policy = _gate_policy(args)
    if isinstance(policy, str):
        return CiResult(fail_on, harness_error=policy)
    if not args.candidate_in:
        return _evaluate(args, policy, _run_candidate(args, policy, budget), start)
    try:
        return _evaluate(args, policy, _read_candidate(args.candidate_in, policy.tier), start)
    except Exception as exc:  # the PR's code wrote that file, so it can break what reads it
        msg = _harness_message("The candidate job's result can't be evaluated", exc)
        return CiResult(fail_on, harness_error=msg)


@fingerprint_session()  # the candidate job
def _write_candidate(args: argparse.Namespace, start: Commits) -> int:
    """T179: `--candidate-out`: only the half that runs the PR's code. Nothing it finds changes
    this exit code, since `--candidate-in` decides in another job."""
    began = perf_counter()
    budget = Budget(None, perf_counter)
    policy = args.harness_error or _gate_policy(args)
    run = (
        CandidateRun(harness_error=policy)
        if isinstance(policy, str)
        else _run_candidate(args, policy, budget)
    )
    refused = moved(start, _commits(args.base_dir))
    if refused:
        run = CandidateRun(harness_error=refused)
    commit = start.candidate or ""
    try:
        text = candidate_to_json(replace(run, commit=commit, seconds=perf_counter() - began))
    except (TypeError, ValueError) as exc:
        msg = _harness_message("this run's steps can't be saved", exc)
        text = candidate_to_json(CandidateRun(commit, harness_error=msg))
    out = Path(args.candidate_out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text, encoding="utf-8")
    print(f"lgcov: what this run did is at {out}; the job with --candidate-in decides it.")
    return 0


def _llm_notes(
    llm: list[str],
    advisory: frozenset[str],
    tier_runs_them: bool,
    has_client: bool | None = None,
) -> tuple[list[str], int]:
    """T089: the `judge: llm` KPIs this run won't judge, and the exit code that leaves: on
    nightly, INFRA_ERROR when one with no client blocks; an advisory one is only shown."""
    client = _llm_judge is not None if has_client is None else has_client
    if not llm or (tier_runs_them and client):
        return [], 0
    if not tier_runs_them:
        return [f"Nightly only (`judge: llm`): {_quoted(llm)}."], 0
    blocking = [n for n in llm if n not in advisory]
    notes = [f"⚠️ No llm client for {_quoted(blocking)}: INFRA_ERROR."] if blocking else []
    quiet = [n for n in llm if n in advisory]
    notes += [f"⚠️ Skipped, no llm client: {_quoted(quiet)} (advisory)."] if quiet else []
    return notes, EXIT_ERROR if blocking else 0


def _quoted(names: list[str]) -> str:
    return ", ".join(f"`{n}`" for n in names)


def _whole_run_note(specs: list[KPISpec]) -> list[str]:
    """T181/T210: tool_sequence is still whole-run; tool_called/tool_not_called are node-scoped."""
    tools = [s.name for s in specs if (s.check or {}).get("type") == "tool_sequence"]
    return [f"⚠️ {_WHOLE_RUN}: {_quoted(tools)}."] if tools else []


def _known_sequences(
    l2: tuple[list[KPISpec], list[Judge]],
    recorded: list[list[Step]],
    fresh: list[list[Step]],
    head: GraphSnapshot,
) -> tuple[tuple[list[KPISpec], list[Judge]], list[str]]:
    """T197: the KPIs without the sequence checks naming something neither side has, and a
    note for each of those. The base's side is what its runs recorded: a name found there
    stays judged, so a PR can't drop a check by removing what it names."""

    def names(runs: list[list[Step]]) -> set[str]:
        tools = (t for steps in runs for t in run_tools([s.output for s in steps]))
        return {s.node for steps in runs for s in steps} | {*tools}

    base, here = names(recorded), names(fresh) | head.nodes
    kept, notes = [], []
    for spec, judge in zip(*l2, strict=True):
        unknown = unknown_names(spec.check or {}, base, here) if spec.judge == "code" else ()
        if not unknown:
            kept.append((spec, judge))
            continue
        notes.append(
            f"⚠️ `{spec.name}`: {_quoted(list(unknown))} is in neither the base's runs nor this "
            "PR's graph (a typo, or a node that wasn't in the base runs): "
            "not checked."
        )
    return ([s for s, _ in kept], [j for _, j in kept]), notes


def _ci_gate(
    args: argparse.Namespace,
    cfg: Config,
    k: int,
    advisory: frozenset[str],
    flagged: frozenset[str],
    specs: list[KPISpec],
    judges: list[Judge],
    runs: list[Cassette],
    replays: list[tuple[list[Drift], list[Step]]],
    extra: int = 0,
    stopped: Collection[int] = (),
) -> tuple[list[KpiStats], GateConfig]:
    """T091: the L2 gate on recorded vs replayed outputs, as `lgcov judge` runs it. `extra`:
    model judge calls on top of the plan (T102: saved cases); `stopped`: runs replay left
    unfinished."""
    plan = _l2_plan(specs, runs, replays, stopped)
    _, model = _l2_calls(plan, k)
    model += extra
    if model > args.max_calls:
        raise ValueError(
            f"refusing to make {model} model judge calls (more than --max-calls "
            f"{args.max_calls}); lower samples_per_case or raise --max-calls"
        )
    gate = replace(cfg.gate, inconclusive_blocks=True) if args.fail_on_inconclusive else cfg.gate
    k_gate_n = getattr(args, "k_gate_n", None)
    k_gate_n = k_gate_n if isinstance(k_gate_n, int) else None
    return _l2_gate(plan, judges, k, gate, runs, replays, advisory, flagged, k_gate_n), gate


def _coverage_baseline(path: str | None) -> tuple[CoverageSnapshot | None, str]:
    """Main's coverage.json if there is a readable one. A bad file is a note, never an error."""
    if not path or not Path(path).is_file():
        return None, ""
    try:
        return CoverageSnapshot.from_json(Path(path).read_text(encoding="utf-8")), ""
    except (OSError, ValueError) as exc:
        return None, f"Could not read main's coverage.json ({exc}); showing no baseline yet."


def _git_out(repo: str, *args: str) -> str:
    """T114: git's stdout in repo; '' when git fails there, times out, or isn't installed."""
    git = ["git", "-C", repo, *args]
    try:
        return subprocess.run(git, check=True, capture_output=True, text=True, timeout=10).stdout
    except (OSError, subprocess.SubprocessError):
        return ""


def _head(repo: str) -> str | None:
    """T114: the commit checked out in repo; None if it isn't a git checkout."""
    return _git_out(repo, "rev-parse", "--verify", "-q", "HEAD").strip() or None


def _commits(base_dir: str | None) -> Commits:
    """T114: HEAD of the base checkout and of the working directory, and whether a locked
    one has uncommitted changes (untracked files too), which the lock can't see."""
    base, candidate = _head(base_dir) if base_dir else None, _head(".")
    locked = [repo for repo, sha in ((base_dir, base), (".", candidate)) if repo and sha]
    return Commits(base, candidate, any(_git_out(r, "status", "--porcelain") for r in locked))


def _locked(result: CiResult, start: Commits, base_dir: str | None) -> CiResult:
    """T114: a run whose base or candidate commit moved gives no verdict: INFRA_ERROR."""
    refused = moved(start, _commits(base_dir))
    if refused:
        return CiResult(result.fail_on, harness_error=refused)
    return replace(result, locked=locked_line(start))


_METRICS = ".lgcov/metrics.jsonl"  # T233: in the working directory; a hosted runner drops it


def _env_pr() -> str:
    env = os.environ
    return pr_name(env.get("GITHUB_REPOSITORY", ""), env.get("GITHUB_REF", "")) or ""


def _ci_guard_exit(args: argparse.Namespace) -> int | None:
    """T235: run gate-round checks on the evaluate path. Never writes exposure.

    None = no round configured (skip) or round holds. Otherwise the ci exit code (1 or 2).
    Candidate phase does not call this. Standalone `lgcov guard` stays exit 0/2 only.
    """
    round_path = Path(_policy_path(args, _ROUND) if args.policy_dir else _ROUND)
    if not round_path.is_file():
        return None  # no round → exit unchanged
    exposure_path = Path(_policy_path(args, _EXPOSURE) if args.policy_dir else _EXPOSURE)
    if not exposure_path.is_file():
        print(
            f"lgcov ci: gate round present ({round_path}) but ledger missing: {exposure_path}",
            file=sys.stderr,
        )
        return EXIT_ERROR
    # PR edits to locked gate material (round / ledger) on the working tree → exit 1.
    if args.policy_dir:
        for rel in (_ROUND, _EXPOSURE):
            base_f, here_f = Path(args.policy_dir) / rel, Path(rel)
            if here_f.is_file() and base_f.is_file() and here_f.read_bytes() != base_f.read_bytes():
                print(
                    f"lgcov ci: PR changed locked gate material ({rel}); "
                    "round check fails (exit 1).",
                    file=sys.stderr,
                )
                return EXIT_NOT_DRIFTED
    try:
        ns = argparse.Namespace(
            policy_dir=args.policy_dir,
            config=getattr(args, "config", DEFAULT_CONFIG),
            taxonomy=getattr(args, "taxonomy", None),
            bands=getattr(args, "bands", _BANDS),
            round=_ROUND,
            exposure=_EXPOSURE,
        )
        locked = _read_round(str(round_path), parse_gate_round)
        cases = locked.gate_cases_path
        # Cases: PR checkout (edits can drift the case set); policy from base via ns.
        now = _gate_now(ns, cases)
        ledger = _read_ledger(str(exposure_path))
    except (OSError, ValueError) as exc:
        print(f"lgcov ci: gate round harness: {exc}", file=sys.stderr)
        return EXIT_ERROR
    candidate: str | None = _pr_head() or _head(".")
    problems = round_problems(locked, now, candidate, entries(ledger))
    if locked.reference is not None:
        root = Path(args.policy_dir) if args.policy_dir else Path(".")
        problems += reference_copy_problems(locked.reference, root)
    code = classify_ci_guard_problems(problems)
    if code is None:
        return None
    print(
        f"lgcov ci: this run isn't covered by gate round {locked.round}:",
        file=sys.stderr,
    )
    print("\n".join(f"- {p}" for p in problems), file=sys.stderr)
    return EXIT_NOT_DRIFTED if code == 1 else EXIT_ERROR


def _with_acceptance(result: CiResult, path: Path) -> CiResult:
    """Attach durable accept metadata for the PR comment; missing file → unchanged."""
    if not path.is_file():
        return result
    try:
        record = load_change_record(path)
    except (OSError, ValueError):
        return result
    if record.approval is None:
        return result
    status = acceptance_status(record.approval, datetime.now(UTC))
    return replace(
        result,
        acceptance_status=status,
        acceptance_approver=record.approval.approver,
        acceptance_expires=expires_date_utc(record.approval.expires_at),
        acceptance_kpis=record.approval.kpis,
    )


def _ci(argv: list[str]) -> int:
    """T078: one run for the GitHub Action: report file, step outputs, exit code."""
    ap = argparse.ArgumentParser(prog="lgcov ci")
    ap.add_argument("--report", required=True, help="write the PR comment markdown here")
    ap.add_argument("--github-output", help="append step outputs here ($GITHUB_OUTPUT)")
    ap.add_argument("--config", default=DEFAULT_CONFIG, help="lgcov.yaml (optional)")
    ap.add_argument("--graph", help="<file.py>:<attr>; overrides graph_entrypoint")
    ap.add_argument("--cassette-dir", help="overrides cassette_dir")
    ap.add_argument("--taxonomy", help="taxonomy.yaml: gate its KPIs (L2) on the replay")
    ap.add_argument("--base-dir", help="checkout of the PR's base commit, for the graph diff")
    ap.add_argument("--fail-on", type=_fail_on_arg, default="root-drift", help="exit 1 on")
    ap.add_argument("--harness-error", help="an earlier step failed; report it and exit 2")
    ap.add_argument("--live", action="store_true", help=_LIVE_HELP)
    ap.add_argument("--coverage-out", help="write this run's coverage.json here")
    ap.add_argument("--coverage-baseline", help="main's coverage.json; missing = no baseline yet")
    ap.add_argument("--commit", default=os.environ.get("GITHUB_SHA", ""), help="commit SHA")
    ap.add_argument("--max-calls", type=int, default=200, help="refuse more model judge calls")
    ap.add_argument("--fail-on-inconclusive", action="store_true", help=_INCONCLUSIVE_HELP)
    ap.add_argument(
        "--on-divergence",
        choices=ON_DIVERGENCE,
        default="flag",
        help="a served node's input no longer matches: flag (run it live), live (run the "
        "rest of the run live) or fail (leave the rest of the run not checked)",
    )
    ap.add_argument(
        "--budget-seconds",
        type=_budget_arg,
        help="stop starting live node calls once the run is projected to take longer; "
        "default: the tier's (90 on pr, none on nightly)",
    )
    ap.add_argument("--tier", choices=TIERS, help="pr (default) or nightly; overrides tier")
    ap.add_argument("--nightly-url", help="main's latest nightly run, linked in the report")
    ap.add_argument("--timing-out", help="write this run's timing here as JSON (T105 benchmark)")
    ap.add_argument("--metrics-out", default=_METRICS, help="append this run's PR record here")
    ap.add_argument("--pr", default=_env_pr(), help="owner/repo#12; default: the Action's PR")
    ap.add_argument("--bands", default=_BANDS, help="judge bands from `lgcov calibrate`")
    ap.add_argument("--policy-dir", help="checkout of the PR's base: lgcov.yaml, taxonomy, bands")
    ap.add_argument("--result-out", help="write the result here, bound to commits and policy")
    ap.add_argument("--mode", choices=MODES, default="enforcing", help=_MODE_HELP)
    ap.add_argument("--approved-by", default="", help=_APPROVED_BY_HELP)
    ap.add_argument("--ci-status", choices=CI_STATUSES, default="", help=_CI_STATUS_HELP)
    ap.add_argument(
        "--change-record",
        default="change-record.json",
        help="shared accept record; missing file means no human accept",
    )
    ap.add_argument("--candidate-out", help="only run the PR's code; write what it did here")
    ap.add_argument("--candidate-in", help="only decide, from what --candidate-out wrote")
    args = ap.parse_args(argv)
    if args.candidate_out and args.candidate_in:
        ap.error("--candidate-out and --candidate-in are the two halves of a run; pass one")
    policy = _policy_hashes(args)  # T154: the base's, before the PR's code can touch them
    bootstrap = _first_adoption(args)
    if bootstrap:
        args.policy_dir = None  # T154: the PR's policy is all there is, so nothing is enforced
    start = _commits(args.base_dir)  # T114: before anything is loaded
    if args.candidate_out:
        return _write_candidate(args, start)
    # T235: evaluate / single-job only; never on the candidate half; never --record.
    guarded = _ci_guard_exit(args)
    if guarded is not None:
        return guarded
    result = _with_acceptance(
        replace(
            _locked(_ci_result(args), start, args.base_dir),
            first_adoption=bootstrap,
            mode=args.mode,
            approved_by=tuple(n.strip() for n in args.approved_by.split(",") if n.strip()),
            ci_status=args.ci_status,
        ),
        Path(args.change_record),
    )
    action = result.action
    report = Path(args.report).resolve()
    report.parent.mkdir(parents=True, exist_ok=True)
    body = render_ci_report(result)
    report.write_text(body, encoding="utf-8")
    if args.candidate_in:  # the runner reads `::` commands from stdout, and that file fed this
        print(f"lgcov: the report is at {report}")
    else:
        print(body, end="")
    if args.result_out:
        bound = GateResult(
            start.base or "",
            _pr_head() or start.candidate or "",
            policy,
            action.exit_code,
            action.verdict,
            file_hash(body.encode("utf-8")),
        )
        Path(args.result_out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.result_out).write_text(result_to_json(bound), encoding="utf-8")
    if args.pr.strip():  # T233: one line per run of a PR; a local run or a nightly has none
        took, runs = result.timing, result.tally.runs if result.tally else 0
        record = pr_metrics(
            args.pr.strip(),
            action.verdict,
            wall_seconds=took.total if took else 0.0,
            cases=runs,
            repeats=result.samples,
            judge_calls=took.judge_calls if took else 0,
        )
        Path(args.metrics_out).parent.mkdir(parents=True, exist_ok=True)
        with open(args.metrics_out, "a", encoding="utf-8") as f:
            f.write(record_to_json(record) + "\n")
    if args.timing_out and result.timing:
        timing = Path(args.timing_out)
        timing.parent.mkdir(parents=True, exist_ok=True)
        timing.write_text(json.dumps(asdict(result.timing)) + "\n", encoding="utf-8")
    if args.github_output:
        outputs = {
            "exit-code": action.exit_code,
            "first-drift": ",".join(result.first_drift),
            "inconclusive-count": len(result.inconclusive),
            "propagated-drift-count": len(result.propagated_drift),
            "report-path": report,
            "root-drift-count": len(result.root_drift),
            "tier": result.tier,
            "verdict": action.verdict,
        }
        with open(args.github_output, "a", encoding="utf-8") as f:
            f.writelines(f"{k}={v}\n" for k, v in outputs.items())
    return action.exit_code


def _verify_result_cmd(argv: list[str]) -> int:
    """T154: check `lgcov ci`'s result before its verdict is posted. One that doesn't bind gives
    no verdict: the report becomes a harness error, and the outputs and the exit code say 2."""
    ap = argparse.ArgumentParser(prog="lgcov verify-result")
    ap.add_argument("--result", required=True, help="the file `lgcov ci --result-out` wrote")
    ap.add_argument("--report", required=True, help="the PR comment; replaced on a mismatch")
    ap.add_argument("--base-sha", required=True, help="the PR's base commit, from the event")
    ap.add_argument("--head-sha", required=True, help="the PR's head commit, from the event")
    ap.add_argument("--policy-dir", required=True, help="checkout of that base commit")
    ap.add_argument("--github-output", help="append step outputs here ($GITHUB_OUTPUT)")
    ap.add_argument("--config", default=DEFAULT_CONFIG, help="lgcov.yaml, as `lgcov ci` read it")
    ap.add_argument("--taxonomy", help="the taxonomy, as `lgcov ci` read it")
    ap.add_argument("--bands", default=_BANDS, help="the bands, as `lgcov ci` read them")
    ap.add_argument("--fail-on", type=_fail_on_arg, default="root-drift", help="for the report")
    args = ap.parse_args(argv)
    report = Path(args.report)
    result = None
    try:
        result = parse_result(Path(args.result).read_text(encoding="utf-8"))
        hashes = _policy_hashes(args)
        why = verify_result(result, args.base_sha, args.head_sha, hashes, report.read_bytes())
    except (OSError, ValueError) as exc:
        result, why = None, str(exc)
    if result is None or why:
        msg = f"The result failed verification, so this PR has no verdict: {why}"
        report.parent.mkdir(parents=True, exist_ok=True)
        body = render_ci_report(CiResult(args.fail_on, harness_error=msg))
        report.write_text(body, encoding="utf-8")
        print(msg, file=sys.stderr)
        code, shown = EXIT_ERROR, str(verdict(EXIT_ERROR))
    else:
        print(f"lgcov: result verified for base {args.base_sha} and head {args.head_sha}")
        code, shown = result.exit_code, result.verdict
    if args.github_output:
        with open(args.github_output, "a", encoding="utf-8") as f:
            f.write(f"exit-code={code}\nverdict={shown}\n")
    return code


_FAKE_CHECK_KEYS = ("fail_every", "when_input_contains")
_NODE_SCOPED_TOOLS = frozenset({"tool_called", "tool_not_called"})
_WHOLE_RUN = "node scope not applied to tool_sequence yet (whole-run)"
# T089/T188: general LLM judge factory for `judge: llm`. Tests may set this; otherwise
# nightly builds one from lgcov.yaml's llm_model + llm_base_url when both are set.
_llm_judge: Callable[[KPI], Judge] | None = None


def _llm_judge_factory(cfg: Config) -> Callable[[KPI], Judge] | None:
    """T188: test override, else LlmJudge from config, else None (no client)."""
    if _llm_judge is not None:
        return _llm_judge
    if cfg.llm_model is None or cfg.llm_base_url is None:
        return None
    model, base = cfg.llm_model, cfg.llm_base_url

    def build(kpi: KPI) -> Judge:
        return LlmJudge(kpi, model=model, base_url=base)

    return build


def _groups(
    stats: list[KpiStats], specs: list[KPISpec], cfg: Config, gate: GateConfig
) -> list[Group]:
    """T090: the KPIs per node and slice (failure mode), as lgcov.yaml's report.group_by says."""
    if not cfg.group_by:
        return []
    where = {spec.name: (spec.node, spec.failure_mode) for spec in specs}
    return group_kpis(stats, where, cfg.group_by, gate.alpha, gate.power)


def _l2_tables(
    stats: list[KpiStats],
    groups: list[Group],
    gate: GateConfig,
    aa_false_alarms: str = DEFAULT_AA_FALSE_ALARMS,
) -> list[str]:
    grouped = [*render_groups(groups), ""] if groups else []
    return [
        *render_gate_table(stats, gate.alpha, gate.power, aa=load_aa_false_alarms(aa_false_alarms)),
        "",
        *grouped,
        *render_kpi_table(stats),
    ]


def _gate_bands(
    path: str, specs: list[KPISpec], cfg: Config
) -> tuple[frozenset[str], frozenset[str], list[str]]:
    """T063: the advisory KPIs (lgcov.yaml's, plus judges whose band is advisory), the
    flagged ones, and the report's lines about calibration."""
    file = Path(path)
    raw: object = json.loads(file.read_text(encoding="utf-8")) if file.is_file() else None
    kinds = {s.name: s.judge for s in specs}
    bands = judge_bands(kinds, raw, cfg.jev_model, cfg.gate.uncalibrated)
    advisory = cfg.gate.advisory(list(kinds)) | _in_band(bands, "advisory")
    lines = [uncalibrated_line(bands, kinds, cfg.gate.uncalibrated), *bands.warnings]
    lines += labels_needed_lines(bands, raw, kinds)  # T187
    return advisory, _in_band(bands, "flag") - advisory, [line for line in lines if line]


def _in_band(bands: Bands, band: Band) -> frozenset[str]:
    return frozenset(kpi for kpi, b in bands.of.items() if b == band)


def _l2_judge(
    spec: KPISpec,
    jev_model: str | None = None,
    jev_timeout_s: float = 10.0,
    llm_factory: Callable[[KPI], Judge] | None = None,
    reason_model: str | None = None,
    reason_base_url: str | None = None,
) -> Judge:
    kpi = spec.to_kpi()
    if spec.judge == "code":
        return code_judge(kpi, spec.check or {})
    if spec.judge == "llm":
        factory = llm_factory if llm_factory is not None else _llm_judge
        if factory is None:
            raise ValueError(f"KPI '{spec.name}': judge llm needs a general LLM judge client")
        return factory(kpi)
    if spec.judge == "fake":
        check = spec.check or {}
        unknown = sorted(set(check) - set(_FAKE_CHECK_KEYS))
        if unknown:
            raise ValueError(
                f"KPI '{spec.name}': fake check keys {unknown} not in {_FAKE_CHECK_KEYS}"
            )
        every_raw = check.get("fail_every", "0")
        every = every_raw if isinstance(every_raw, str) else ""
        if not every.isdigit():
            raise ValueError(f"KPI '{spec.name}': fail_every must be a whole number")
        when_raw = check.get("when_input_contains", "")
        when = when_raw if isinstance(when_raw, str) else ""
        return FakeJudge(kpi, "pass", fail_every=int(every), when_input_contains=when)
    return JevJudge(
        kpi,
        model=jev_model,
        timeout_s=jev_timeout_s,
        reason_model=reason_model,
        reason_base_url=reason_base_url,
    )


_Cases = dict[str, tuple[NodeState, NodeState]]


def _l2_cases(
    spec: KPISpec,
    runs: list[list[Step]],
    stopped: Collection[int] = (),
    *,
    run_inputs: Sequence[Mapping[str, object]] | None = None,
) -> _Cases:
    """One case per run: the trace for code judges, else the node's own input and output. A
    run in `stopped` has no whole-run case: its trace is cut off, and its last step isn't the
    final one, so a code check would read as failed when it was never checked.

    T210: `tool_called` / `tool_not_called` read only the KPI's named node's tool calls
    (via with_units paths). If that node was not recorded, the case is omitted (unmeasured).
    `tool_sequence` still reads the whole run.

    T264: `output_*` checks read the named node's output; `when:` skips out-of-scope runs
    (omitted from the map — not a pass). Trajectory nodes include unit paths (`sub.inner`).
    """
    from lgcov.code_judges import CONTENT_CHECK_TYPES, check_in_scope

    cases: _Cases = {}
    for i, steps in enumerate(runs):
        if i in stopped and (spec.judge == "code" or spec.node == "final"):
            continue
        inputs: Mapping[str, object] = {}
        if run_inputs is not None and i < len(run_inputs):
            inputs = run_inputs[i]
        if (
            spec.judge == "code"
            and spec.check is not None
            and not check_in_scope(spec.check, inputs)
        ):
            continue  # when: skip — unmeasured for this case, never a silent pass
        case_id = f"run-{i}/{spec.node}"
        units = with_units(steps)
        if spec.judge == "code":
            kind = str((spec.check or {}).get("type", ""))
            if kind in _NODE_SCOPED_TOOLS:
                scoped = tools_for_node([(s.node, s.output) for s in units], spec.node)
                if scoped is None:
                    continue  # named node not recorded → unmeasured, never a silent pass
                tools = scoped
            else:
                tools = run_tools([s.output for s in steps])
            node_out: dict[str, object] = {
                "trace": {"nodes": [s.node for s in units], "tools": tools}
            }
            if kind in CONTENT_CHECK_TYPES:
                step = next((s for s in units if s.node == spec.node), None)
                if step is None:
                    continue
                output = step.output if isinstance(step.output, dict) else {"output": step.output}
                node_out.update(plain(output) if isinstance(output, dict) else {"output": output})
            cases[case_id] = (dict(inputs), node_out)
            continue
        if spec.node == "final":
            step = steps[-1] if steps else None
        else:
            step = next((s for s in units if s.node == spec.node), None)
            if step is None:
                step = next((s for s in steps if s.node == spec.node), None)
        if step is not None:
            # T165: plain, since judges send it as JSON and reviews save it as JSON
            node_in = plain(step.input) if isinstance(step.input, dict) else {}
            output = step.output if isinstance(step.output, dict) else {"output": step.output}
            node_out2 = plain(output)
            cases[case_id] = (node_in, node_out2)
    return cases


def _l2_plan(
    specs: list[KPISpec],
    runs: list[Cassette],
    replays: list[tuple[list[Drift], list[Step]]],
    stopped: Collection[int] = (),
) -> list[tuple[KPISpec, _Cases, _Cases]]:
    base, fresh = [r.steps for r in runs], [steps for _, steps in replays]
    inputs = [dict(r.inputs) for r in runs]
    return [
        (
            spec,
            _l2_cases(spec, base, stopped, run_inputs=inputs),
            _l2_cases(spec, fresh, stopped, run_inputs=inputs),
        )
        for spec in specs
    ]


def _base_runs(args: argparse.Namespace, cfg: Config) -> tuple[list[Cassette], list[str]]:
    """The runs recorded on the base, and a note if they can't be read. None there: nothing
    to compare, as when this PR adds the first baseline."""
    path = Path(_policy_path(args, cfg.cassette_dir)) / "baseline.json"
    if not path.is_file():
        return [], []
    try:
        return _load_runs(str(path)), []
    except (OSError, ValueError, KeyError, TypeError) as exc:
        why = _harness_message("baseline.json", exc)
        return [], [f"⚠️ Could not read the base's cassettes, so they weren't compared: {why}"]


def _pair_with_base(
    runs: list[Cassette], base_runs: list[Cassette], ignore_paths: Sequence[str]
) -> tuple[list[list[Step] | None], list[str]]:
    """Each run's steps on the base, by masked input, each used once, since a re-recording can
    reorder runs; then the base runs nothing here pairs with, as `run-0: {its masked input}`."""

    def key(run: Cassette) -> str:
        return json.dumps(normalize(run.inputs, ignore_paths), sort_keys=True, default=str)

    waiting: dict[str, list[int]] = {}
    for i, run in enumerate(base_runs):
        waiting.setdefault(key(run), []).append(i)
    paired = [
        base_runs[waiting[key(run)].pop(0)].steps if waiting.get(key(run)) else None for run in runs
    ]
    left = sorted((i, key(base_runs[i])) for unpaired in waiting.values() for i in unpaired)
    cut = [(i, k[:60] + "…" if len(k) > 60 else k) for i, k in left]
    return paired, [f"run-{i}: " + k.replace("`", "'") for i, k in cut]


def _removed_note(removed: Sequence[str], cassette_dir: str) -> list[str]:
    """The base's runs this PR dropped. They block nothing, but nothing checked them either."""
    if not removed:
        return []
    what = "1 run" if len(removed) == 1 else f"{len(removed)} runs"
    verb, it = ("isn't", "it wasn't") if len(removed) == 1 else ("aren't", "they weren't")
    where = f"recorded on the base {verb} in this PR's `{cassette_dir}`"
    return [f"⚠️ {what} {where}, so {it} checked: {named_cases(removed)}."]


def _hidden_failures(
    specs: list[KPISpec],
    judges: list[Judge],
    stats: list[KpiStats],
    fresh: list[list[Step]],
    paired: list[list[Step] | None],
    stopped: Collection[int],
) -> tuple[CodeFailure, ...]:
    """Blocking code checks that pass on the base's recorded runs and fail on this PR's, though
    its own cassettes show nothing new: a re-baseline moved what they're compared with. A run
    with no partner, or one replay stopped, isn't compared. Code judges cost no model calls."""
    skipped = {*stopped, *(i for i, steps in enumerate(paired) if steps is None)}
    recorded = [steps or [] for steps in paired]
    found = []
    for spec, judge, s in zip(specs, judges, stats, strict=True):
        if spec.judge != "code" or not s.blocking:
            continue
        there, here = _l2_cases(spec, recorded, skipped), _l2_cases(spec, fresh, skipped)
        hidden = tuple(
            case
            for case in here
            if case not in s.new_failures
            and judge_samples(judge, *there[case], 1)[0].passed is True
            and judge_samples(judge, *here[case], 1)[0].passed is False
        )
        if hidden:
            found.append(CodeFailure(s.kpi, hidden, len(here)))
    return tuple(found)


def _l2_calls(plan: list[tuple[KPISpec, _Cases, _Cases]], k: int) -> tuple[int, int]:
    """Judge calls in all, and those to model judges (every judge but code ones)."""
    total = sum((len(b) + len(n)) * k for _, b, n in plan)
    return total, sum((len(b) + len(n)) * k for spec, b, n in plan if spec.judge != "code")


def _l2_gate(
    plan: list[tuple[KPISpec, _Cases, _Cases]],
    judges: list[Judge],
    k: int,
    gate: GateConfig,
    runs: list[Cassette],
    replays: list[tuple[list[Drift], list[Step]]],
    advisory: frozenset[str],
    flagged: frozenset[str] = frozenset(),
    k_gate_n: int | None = None,
) -> list[KpiStats]:
    """T091: k samples per case on both sides, each case paired, then gated across KPIs."""
    run_roots = [_run_root(r, d) for r, (d, _) in zip(runs, replays, strict=True)]
    stats = []
    for (spec, base, new), judge in zip(plan, judges, strict=True):
        base_samples = {c: judge_samples(judge, i, o, k) for c, (i, o) in base.items()}
        new_samples = {c: judge_samples(judge, i, o, k) for c, (i, o) in new.items()}
        roots = {f"run-{i}/{spec.node}": r for i, r in enumerate(run_roots) if r}
        stats.append(
            kpi_stats(
                spec.to_kpi(),
                k,
                base_samples,
                new_samples,
                gate.margin if spec.margin is None else spec.margin,
                code=spec.judge == "code",
                alpha=gate.alpha,
                power=gate.power,
                case_roots=roots,
            )
        )
    return gate_kpis(
        stats, advisory, gate.alpha, flagged=flagged, power=gate.power, k_gate_n=k_gate_n
    )


def _saved_pair(
    folder: Path, ignore_paths: Sequence[str]
) -> tuple[list[Cassette], list[tuple[list[Drift], list[Step]]]]:
    """T195: the base runs `lgcov bench --keep-runs` saved in <folder>, and head's as their
    replays, compared as `lgcov bench --from-runs` compares them."""
    runs, fresh = (_load_runs(str(folder / name)) for name in _KEPT)
    if len(runs) != len(fresh):
        raise ValueError(f"{len(runs)} runs on base, {len(fresh)} on head")
    return runs, [
        (list(compared_run(r, f.steps, (), None, ignore_paths).drifts), list(f.steps))
        for r, f in zip(runs, fresh, strict=True)
    ]


def _judge_cmd(argv: list[str]) -> int:
    """T073: the taxonomy's judges, k samples per case, on recorded and fresh outputs."""
    ap = argparse.ArgumentParser(prog="lgcov judge")
    ap.add_argument("--config", default=DEFAULT_CONFIG, help="lgcov.yaml (optional)")
    ap.add_argument("--graph", help="<file.py>:<attr>; overrides graph_entrypoint")
    ap.add_argument("--cassette-dir", help="overrides cassette_dir")
    ap.add_argument("--taxonomy", help="taxonomy.yaml; overrides taxonomy_path")
    ap.add_argument("--samples", type=int, help="k samples per case; overrides samples_per_case")
    ap.add_argument("--max-calls", type=int, default=200, help="refuse more model judge calls")
    ap.add_argument("--live", action="store_true", help=_LIVE_HELP)
    ap.add_argument("--fail-on-inconclusive", action="store_true", help=_INCONCLUSIVE_HELP)
    ap.add_argument("--bands", default=_BANDS, help="judge bands from `lgcov calibrate`")
    ap.add_argument(
        "--from-runs",
        metavar="DIR",
        help="judge the base.json and head.json `lgcov bench --keep-runs` saved in DIR; "
        "nothing is replayed, so the agent makes no call",
    )
    args = ap.parse_args(argv)
    if args.from_runs and args.live:
        print("lgcov judge: --from-runs runs nothing: no --live", file=sys.stderr)
        return EXIT_ERROR
    start = _commits(None)  # T114: the candidate; its base is the cassette in that checkout
    # T195: saved runs need no graph, so a stand-in entrypoint validates the config
    entrypoint = args.graph or ("from-runs.py:unused" if args.from_runs else None)
    overrides = {"graph_entrypoint": entrypoint, "cassette_dir": args.cassette_dir}
    try:
        cfg = load_config(args.config, overrides)
    except (OSError, ValueError) as exc:
        print(f"lgcov judge: invalid config: {exc}", file=sys.stderr)
        return EXIT_ERROR
    gate = replace(cfg.gate, inconclusive_blocks=True) if args.fail_on_inconclusive else cfg.gate
    k = (cfg.samples_per_case or 1) if args.samples is None else args.samples
    taxonomy_path = args.taxonomy or cfg.taxonomy_path
    if k < 1 or not taxonomy_path:
        print(
            "lgcov judge: needs a taxonomy (--taxonomy or taxonomy_path) and k >= 1",
            file=sys.stderr,
        )
        return EXIT_ERROR
    try:
        every = list(load_taxonomy(taxonomy_path).kpi_specs)
        llm_factory = _llm_judge_factory(cfg)
        skipped = [s.name for s in every if s.judge == "llm" and llm_factory is None]
        specs = [s for s in every if s.name not in skipped]
        judges = [
            _l2_judge(
                spec,
                cfg.jev_model,
                cfg.jev_timeout_s,
                llm_factory,
                cfg.llm_model,
                cfg.llm_base_url,
            )
            for spec in specs
        ]
    except (OSError, ValueError) as exc:
        print(f"lgcov judge: invalid taxonomy: {exc}", file=sys.stderr)
        return EXIT_ERROR
    if skipped:
        print("Skipped, no llm client: " + ", ".join(f"`{n}`" for n in skipped) + ".")
    for line in _whole_run_note(specs):
        print(line)
    try:
        advisory, flagged, calibration = _gate_bands(args.bands, every, replace(cfg, gate=gate))
    except (OSError, ValueError) as exc:
        print(f"lgcov judge: invalid config or bands.json: {exc}", file=sys.stderr)
        return EXIT_ERROR
    if args.from_runs:
        try:
            runs, replays = _saved_pair(Path(args.from_runs), cfg.ignore_paths)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            return _harness_error("lgcov judge", "cannot read saved runs", exc)
    else:
        try:
            # Exception: importing user graph code can raise anything.
            graph = _load_graph(cfg.graph_entrypoint)
        except Exception as exc:
            return _harness_error("lgcov judge", "cannot load graph", exc)
        try:
            runs = _load_runs(str(Path(cfg.cassette_dir) / "baseline.json"))
        except (OSError, ValueError, KeyError, TypeError) as exc:
            return _harness_error("lgcov judge", "cannot read baseline", exc)
        try:
            done = [_replay_under(cfg, graph, r, not args.live, baseline=runs) for r in runs]
            if any(r.unsupported for r in done):
                for r in done:
                    if r.unsupported is not None:
                        print(
                            f"lgcov judge: unsupported: {r.unsupported.reason}",
                            file=sys.stderr,
                        )
                return 0
            replays = [(list(r.drifts), list(r.steps)) for r in done]
            _say_replay_notes(done)
        except NodeError as exc:
            return _node_failure("lgcov judge", exc)
        except Exception as exc:  # replay itself: no node or router raised it
            return _harness_error("lgcov judge", "replay failed outside node code", exc)
    plan = _l2_plan(specs, runs, replays)
    saved = _saved_cases(Path(args.bands).parent / "cases", specs)
    total, model = _l2_calls(plan, k)
    total += sum(len(c) for c in saved.values())  # T102: each saved case, judged once more
    model += sum(len(saved.get(s.name, [])) for s in specs if s.judge != "code")
    print(locked_line(start))
    print(f"Planned: {total} judge calls, {model} to model judges (--max-calls {args.max_calls})")
    if model > args.max_calls:
        print(
            f"lgcov judge: refusing to make {model} model judge calls (more than "
            f"--max-calls {args.max_calls}); lower --samples or raise --max-calls",
            file=sys.stderr,
        )
        return EXIT_ERROR
    stats = _l2_gate(plan, judges, k, gate, runs, replays, advisory, flagged)
    rechecked = _rejudge(saved, specs, judges)
    refused = moved(start, _commits(None))  # T114: no verdict from two versions of the code
    if refused:
        print(f"lgcov judge: {refused}", file=sys.stderr)
        return EXIT_ERROR
    groups = _groups(stats, specs, cfg, gate)
    print("\n".join([*calibration, *([""] if calibration else [])]), end="")
    print("\n".join(_l2_tables(stats, groups, gate, cfg.aa_false_alarms)))
    if rechecked:
        print("\n".join(["", *rechecked]))
    code = groups_exit(
        gate_exit_code(stats, gate.inconclusive_blocks), groups, gate.inconclusive_blocks
    )
    return code


_BANDS = "calibration/bands.json"  # T063: in the repo, so a band moves in a reviewed diff


def _pinned_jev_model(path: str) -> str | None:
    # calibrate reads only jev_model; it needs no graph, so a stand-in entrypoint validates
    if not Path(path).is_file():
        return None
    return load_config(path, {"graph_entrypoint": "calibrate.py:unused"}).jev_model


def _calibration_inputs(
    bands: Path, labels: list[str], overrides: str | None
) -> tuple[list[Path], Path | None]:
    """T102: the label files given, else calibration/labels/*.csv and
    calibration/overrides.jsonl, next to bands.json."""
    if labels:
        return [Path(p) for p in labels], Path(overrides) if overrides else None
    saved = Path(overrides) if overrides else bands.parent / "overrides.jsonl"
    return sorted((bands.parent / "labels").glob("*.csv")), saved if saved.is_file() else None


def _label_rows(
    labels: list[Path], overrides: Path | None, specs: list[KPISpec]
) -> tuple[list[Row], int]:
    score_maps = {spec.name: spec.score_map for spec in specs}
    rows = [row for path in labels for row in read_labels(path.read_text(encoding="utf-8"))]
    if overrides is None:
        return rows, 0
    lines = overrides.read_text(encoding="utf-8").splitlines()
    extra, skipped = rows_from_overrides(lines, score_maps)
    return rows + extra, skipped


def _bands_after(
    stats: list[JudgeStats],
    before: object,
    jev_model: str | None,
    *,
    labels_used: LabelsUsed = "human-only",
) -> tuple[str, object]:
    # T102: the new bands.json, moved from `before` by the up-guard, as text and parsed
    previous, _ = recorded_bands(before)
    text = bands_document(stats, jev_model, previous, labels_used=labels_used)
    after: object = json.loads(text)
    return text, after


def _recalibrate(
    bands: Path,
    labels: list[Path],
    overrides: Path | None,
    specs: list[KPISpec],
    jev_model: str | None,
    *,
    include_agent_labels: bool = False,
) -> int:
    """Calibrate from these labels and rewrite bands.json, saying which bands moved."""
    rows, skipped = _label_rows(labels, overrides, specs)
    hint = unknown_labeller_hint(rows)
    if hint is not None:
        print(hint)
    used = filter_label_rows(rows, include_agent_labels=include_agent_labels)
    labels_used: LabelsUsed = "all" if include_agent_labels else "human-only"
    if not rows:
        print(
            f"No calibration labels: {bands} unchanged. Add CSVs under "
            f"{bands.parent / 'labels'}, or override a verdict with `lgcov review override`."
        )
        return 0
    if include_agent_labels:
        print(
            f"Calibration stats: including agent/blind-pack labels (--include-agent-labels); "
            f"{len(used)} of {len(rows)} rows."
        )
    else:
        print(f"Calibration stats: human labels only ({len(used)} of {len(rows)} rows).")
    if not used:
        print(f"No usable labels after labeller filter: {bands} unchanged.")
        return 0
    stats = calibrate(used, {spec.name: spec.score_map for spec in specs})
    before: object = json.loads(bands.read_text(encoding="utf-8")) if bands.is_file() else None
    text, after = _bands_after(stats, before, jev_model, labels_used=labels_used)
    kinds = {spec.name: spec.judge for spec in specs}
    print("\n".join(render_calibration(stats, kinds, jev_model, recorded_bands(after)[0])))
    bands.parent.mkdir(parents=True, exist_ok=True)
    bands.write_text(text, encoding="utf-8")
    print(f"Wrote {bands}: one band per judge, for `lgcov judge` and `lgcov ci`.")
    for line in band_changes(before, after):
        print(line)
    if skipped:
        print(
            f"{skipped} override{'' if skipped == 1 else 's'} skipped: no kpi or judge_label "
            "(saved before T063), or a human score that isn't one of the KPI's labels."
        )
    return 0


def _calibrate_cmd(argv: list[str]) -> int:
    """T063, T102: each judge's agreement with human labels, and its band."""
    ap = argparse.ArgumentParser(prog="lgcov calibrate")
    ap.add_argument(
        "labels",
        nargs="*",
        help="CSVs: case_id, judge_id, judge_label, human_label[, judge_confidence, "
        "question_form, labeller, labeller_id]; default: calibration/labels/*.csv and "
        "calibration/overrides.jsonl",
    )
    ap.add_argument("--overrides", help="the overrides `lgcov review override` saved")
    ap.add_argument("--taxonomy", help="taxonomy.yaml with each KPI's labels (default pass/fail)")
    ap.add_argument("--config", default=DEFAULT_CONFIG, help="lgcov.yaml, for jev_model")
    ap.add_argument("--bands", default=_BANDS, help="write each judge's band here (T063)")
    ap.add_argument(
        "--include-agent-labels",
        action="store_true",
        help="count agent and blind-pack labels in κ/TPR/TNR (default: human only; unknown never)",
    )
    args = ap.parse_args(argv)
    try:
        jev_model = _pinned_jev_model(args.config)
        specs = list(load_taxonomy(args.taxonomy).kpi_specs) if args.taxonomy else []
        labels, overrides = _calibration_inputs(Path(args.bands), args.labels, args.overrides)
        return _recalibrate(
            Path(args.bands),
            labels,
            overrides,
            specs,
            jev_model,
            include_agent_labels=args.include_agent_labels,
        )
    except (OSError, ValueError) as exc:  # ValueError covers malformed JSON lines too
        print(f"lgcov calibrate: {exc}", file=sys.stderr)
        return EXIT_ERROR


_REVIEW_USAGE = (
    "usage: lgcov review override --kpi KPI --case-id CASE --judge-label LABEL "
    "--human-label LABEL --reviewer NAME [--note TEXT]\n"
    "       lgcov review approve --pr N --base-sha SHA --candidate-sha SHA "
    "--base-hash H --candidate-hash H --approver NAME [--override] [--note TEXT]\n"
    "       lgcov review reject --base-dir DIR [--config FILE] [--cassette-dir DIR]\n"
    "       lgcov review fetch --event FILE --out DIR [--cassette-dir DIR] [--taxonomy FILE]\n"
    "       lgcov review apply --dir DIR\n"
    "       lgcov review commit --dir DIR"
)


def _metrics_cmd(argv: list[str]) -> int:
    """T156: summarize the per-PR records in a JSONL file."""
    if argv[:1] != ["summary"]:
        print("usage: lgcov metrics summary FILE", file=sys.stderr)
        return EXIT_ERROR
    ap = argparse.ArgumentParser(prog="lgcov metrics summary")
    ap.add_argument("file", help="the per-PR records, one JSON object per line")
    args = ap.parse_args(argv[1:])
    try:
        records = parse_records(Path(args.file).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        print(f"lgcov metrics summary: {exc}", file=sys.stderr)
        return EXIT_ERROR
    print(format_summary(summarize(records)))
    return 0


def _path_cost_cmd(argv: list[str]) -> int:
    """T327: read-only paired path cost. Never a ci/propose gate."""
    ap = argparse.ArgumentParser(prog="lgcov path-cost")
    ap.add_argument("base", help="BASE recording (baseline.json)")
    ap.add_argument("head", help="HEAD recording")
    ap.add_argument("--taxonomy", help="taxonomy.yaml; slices are KPI failure_mode ids")
    args = ap.parse_args(argv)
    try:
        base = recording_from_json(Path(args.base).read_text(encoding="utf-8"))
        head = recording_from_json(Path(args.head).read_text(encoding="utf-8"))
        modes: list[tuple[str, tuple[str, ...]]] = [("all", ())]
        specs_by_mode: dict[str, tuple[KPISpec, ...]] = {"all": ()}
        if args.taxonomy:
            tax = load_taxonomy(args.taxonomy)
            modes = [
                (
                    mode.id,
                    tuple(s.node for s in tax.kpi_specs if s.failure_mode == mode.id),
                )
                for mode in tax.failure_modes
            ]
            specs_by_mode = {
                mode.id: tuple(s for s in tax.kpi_specs if s.failure_mode == mode.id)
                for mode in tax.failure_modes
            }
    except (OSError, ValueError) as exc:
        print(f"lgcov path-cost: {exc}", file=sys.stderr)
        return EXIT_ERROR

    def in_slice(cassette: Cassette, nodes: tuple[str, ...]) -> bool:
        if not nodes:
            return True
        names = {s.node for s in with_units(cassette.steps)}
        return any(n == "final" or n in names for n in nodes)

    def judged(cassette: Cassette, slice_: str) -> PathRun:
        return path_run_from_cassette(
            cassette, slice_, passed=recorded_pass(cassette, specs_by_mode.get(slice_, ()))
        )

    base_runs = [
        judged(c, slice_) for slice_, nodes in modes for c in base.runs if in_slice(c, nodes)
    ]
    head_runs = [
        judged(c, slice_) for slice_, nodes in modes for c in head.runs if in_slice(c, nodes)
    ]
    print(format_path_cost(compare_path_cost(base_runs, head_runs)), end="")
    return 0


_ROUND = "lgcov-round.yaml"
_EXPOSURE = "exposure.json"


def _round_args(ap: argparse.ArgumentParser) -> None:
    ap.add_argument("--round", default=_ROUND, help="the round file")
    ap.add_argument("--exposure", default=_EXPOSURE, help="what saw each case, across rounds")
    ap.add_argument("--config", default=DEFAULT_CONFIG, help="lgcov.yaml")
    ap.add_argument("--taxonomy", help="taxonomy.yaml; overrides taxonomy_path")
    ap.add_argument("--bands", default=_BANDS, help="judge bands from `lgcov calibrate`")


def _read_round[T](path: str, parse: Callable[[object], T]) -> T:
    try:
        return parse(yaml.safe_load(Path(path).read_text(encoding="utf-8")))
    except yaml.YAMLError as exc:
        raise ValueError(f"{path}: malformed YAML: {exc}") from None
    except ValueError as exc:
        raise ValueError(f"{path}: {exc}") from None


def _read_ledger(path: str) -> dict[str, CaseExposure]:
    """The ledger; empty with no file, which a round's exposure floor then catches."""
    file = Path(path)
    if not file.is_file():
        return {}
    try:
        return parse_exposure(file.read_text(encoding="utf-8"))
    except ValueError as exc:
        raise ValueError(f"{path}: {exc}") from None


def _write_atomic(path: Path, text: str) -> None:
    """Through a temp file, so a crash can't leave the round or the ledger half written."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(path)


def _gate_now(args: argparse.Namespace, cases_path: str) -> GateNow:
    """What the gate would use now. The cases come from this checkout, as a PR's edits to them
    reach `lgcov ci`; everything else from where the gate reads its policy."""
    config = _policy_path(args, args.config)
    if not Path(config).is_file():
        raise ValueError(f"{config}: not found")
    # No graph loads here, so a stand-in entrypoint validates, as in _pinned_jev_model.
    cfg = load_config(config, {"graph_entrypoint": "guard.py:unused"})
    taxonomy = args.taxonomy or cfg.taxonomy_path
    if not taxonomy:
        raise ValueError("a round needs a taxonomy (--taxonomy or taxonomy_path)")
    every = list(load_taxonomy(_policy_path(args, taxonomy)).kpi_specs)
    advisory, _, _ = _gate_bands(_policy_path(args, args.bands), every, cfg)
    # As _ci_result chooses them: K_gate is the blocking KPIs the run judges.
    runs_llm = (
        tier_policy(cfg.tier, cfg.samples_per_case).llm_judges
        and _llm_judge_factory(cfg) is not None
    )
    judged = every if runs_llm else [s for s in every if s.judge != "llm"]
    try:
        ids = case_ids(json.loads(Path(cases_path).read_text(encoding="utf-8")))
    except ValueError as exc:
        raise ValueError(f"{cases_path}: {exc}") from None
    return GateNow(
        case_ids=ids,
        judge=JudgeLock(cfg.jev_model, version("lgcov"), prompt_hash(every)),
        margins={s.name: cfg.gate.margin if s.margin is None else s.margin for s in every},
        alpha=cfg.gate.alpha,
        power=cfg.gate.power,
        k_gate=sum(s.name not in advisory for s in judged),
        unpinned=tuple(
            s.name for s in every if s.judge == "jev" and cfg.jev_model in (None, "jev-latest")
        ),
    )


def _round_new_cmd(argv: list[str]) -> int:
    """Lock the next round: what a person wrote in the round file, and the gate's settings as
    they stand. exposure.json carries over untouched; it is only created if there is none."""
    ap = argparse.ArgumentParser(prog="lgcov round new")
    _round_args(ap)
    ap.set_defaults(policy_dir=None)  # a round is locked on the base, not read from one
    args = ap.parse_args(argv)
    try:
        draft = _read_round(args.round, parse_draft)
        now = _gate_now(args, draft.gate_cases_path)
        locked = lock_gate_round(draft, now, entries(_read_ledger(args.exposure)))
    except (OSError, ValueError) as exc:
        print(f"lgcov round new: {exc}", file=sys.stderr)
        return EXIT_ERROR
    _write_atomic(Path(args.round), gate_round_to_yaml(locked))
    if not Path(args.exposure).is_file():
        _write_atomic(Path(args.exposure), exposure_to_json({}))
    print(
        f"Round {locked.round} locked in {args.round}: {len(now.case_ids)} cases, "
        f"K_gate = {locked.k_gate}, {len(locked.candidates)} candidate(s). "
        f"Commit it with {args.exposure}."
    )
    return 0


def _candidate_arg(value: str) -> str:
    if not is_full_sha(value):
        raise argparse.ArgumentTypeError(f"{value!r} isn't a full commit SHA")
    return value


def _guard_cmd(argv: list[str]) -> int:
    """Exit 2 unless the round still holds and this commit is one of its candidates. Read-only,
    unless --record adds this candidate and judge to the ledger."""
    ap = argparse.ArgumentParser(prog="lgcov guard")
    _round_args(ap)
    ap.add_argument(
        "--policy-dir",
        help="checkout of the PR's base: round, exposure, lgcov.yaml, taxonomy, bands",
    )
    ap.add_argument(
        "--candidate",
        type=_candidate_arg,
        help="the commit under test, a full SHA; default the PR's head, else HEAD",
    )
    ap.add_argument(
        "--record",
        action="store_true",
        help="after a clean check, record that this candidate and judge saw these cases",
    )
    args = ap.parse_args(argv)
    if args.record and args.policy_dir:
        print(
            "lgcov guard: --record can't run with --policy-dir: that checkout is thrown away, so "
            "the record would be lost. Run it where exposure.json is committed.",
            file=sys.stderr,
        )
        return EXIT_ERROR
    try:
        locked = _read_round(_policy_path(args, args.round), parse_gate_round)
        now = _gate_now(args, locked.gate_cases_path)
        ledger = _read_ledger(_policy_path(args, args.exposure))
    except (OSError, ValueError) as exc:
        print(f"lgcov guard: {exc}", file=sys.stderr)
        return EXIT_ERROR
    # On a PR, HEAD is GitHub's merge commit, which no round can lock.
    candidate: str | None = args.candidate or _pr_head() or _head(".")
    problems = round_problems(locked, now, candidate, entries(ledger))
    # T234 option 2: re-hash the kept reference copy when the pointer names a path.
    if locked.reference is not None:
        root = Path(args.policy_dir) if args.policy_dir else Path(".")
        problems += reference_copy_problems(locked.reference, root)
    if problems or candidate is None:
        print(f"lgcov guard: this run isn't covered by round {locked.round}:", file=sys.stderr)
        print("\n".join(f"- {p}" for p in problems), file=sys.stderr)
        return EXIT_ERROR
    cases = len(now.case_ids)
    print(locked_line(replace(_commits(None), candidate=candidate)))
    print(
        f"Round {locked.round} holds: {cases} cases, K_gate = {now.k_gate}, judge {now.judge.id}."
    )
    if args.record:
        recorded = record_exposure(ledger, now.case_ids, candidate, now.judge.id, locked.round)
        _write_atomic(Path(args.exposure), exposure_to_json(recorded))
        print(
            f"{args.exposure}: candidate `{candidate[:7]}` and judge {now.judge.id} recorded on "
            f"{cases} cases."
        )
    return 0


def _propose_ci_args(**over: object) -> argparse.Namespace:
    """A Namespace `_ci_result` will accept: proposal mode, not a GitHub Action run."""
    ns = argparse.Namespace(
        fail_on=PROPOSE_FAIL_ON_DEFAULT,
        harness_error=None,
        live=False,
        coverage_out=None,
        coverage_baseline=None,
        commit="",
        max_calls=200,
        fail_on_inconclusive=False,
        on_divergence="flag",
        budget_seconds=None,
        tier=None,
        nightly_url=None,
        timing_out=None,
        metrics_out=_METRICS,
        pr="",
        bands=_BANDS,
        policy_dir=None,
        result_out=None,
        mode="enforcing",
        approved_by="",
        ci_status="",
        candidate_out=None,
        candidate_in=None,
        report="report.md",
        github_output=None,
        config=DEFAULT_CONFIG,
        graph=None,
        cassette_dir=None,
        taxonomy=None,
        base_dir=None,
        k_gate_n=None,
        graph_module=None,
        ref_tree=None,
        ref_cwd=None,
    )
    for key, value in over.items():
        setattr(ns, key, value)
    return ns


class _RefImportLeak(Exception):
    """A `--ref` load imported a module from the current checkout."""

    def __init__(self, module: str, path: Path) -> None:
        super().__init__(module)
        self.module = module
        self.path = path


@dataclass(frozen=True)
class _RefImportState:
    path: tuple[str, ...]
    modules: dict[str, ModuleType]
    candidate: Path
    repo: Path


def _resolved(path: Path | str) -> Path | None:
    try:
        return Path(path).resolve()
    except OSError:
        return None


def _under(path: Path, root: Path) -> bool:
    return path == root or root in path.parents


def _repo_root() -> Path:
    top = _git_out(".", "rev-parse", "--show-toplevel").strip()
    resolved = _resolved(top) if top else None
    return resolved if resolved is not None else Path.cwd().resolve()


def _venv_roots(repo: Path) -> tuple[Path, ...]:
    roots: list[Path] = []
    venv = _resolved(repo / ".venv")
    if venv is not None:
        roots.append(venv)
    for raw in (sys.prefix, sys.exec_prefix):
        prefix = _resolved(raw)
        if prefix is not None and _under(prefix, repo):
            roots.append(prefix)
    return tuple(roots)


def _in_venv(path: Path, roots: tuple[Path, ...]) -> bool:
    return any(_under(path, root) for root in roots)


def _lgcov_dir() -> Path:
    import lgcov as pkg

    file = getattr(pkg, "__file__", None)
    if isinstance(file, str) and file:
        resolved = _resolved(file)
        if resolved is not None:
            return resolved.parent
    return Path(__file__).resolve().parent


def _module_files(module: ModuleType) -> list[Path]:
    found: list[Path] = []
    file = getattr(module, "__file__", None)
    if isinstance(file, str) and file:
        found.append(Path(file))
    raw = getattr(module, "__path__", None)
    if raw is None:
        return found
    try:
        entries = list(raw)
    except Exception:  # a broken __path__ is still a loaded module we must inspect
        return found
    for entry in entries:
        if isinstance(entry, str) and entry:
            found.append(Path(entry))
    return found


def _lgcov_owned(module: ModuleType, pkg: Path) -> bool:
    file = getattr(module, "__file__", None)
    if not isinstance(file, str) or not file:
        return False
    resolved = _resolved(file)
    return resolved is not None and _under(resolved, pkg)


def _checkout_hit(
    module: ModuleType,
    repo: Path,
    candidate: Path | None,
    venvs: tuple[Path, ...],
    pkg: Path,
) -> Path | None:
    if _lgcov_owned(module, pkg):
        return None
    for loc in _module_files(module):
        resolved = _resolved(loc)
        if resolved is None or _under(resolved, pkg) or _in_venv(resolved, venvs):
            continue
        if candidate is not None and _under(resolved, candidate):
            continue
        if _under(resolved, repo):
            return resolved
    return None


def _remap_path_entry(entry: str, repo: Path, candidate: Path, venvs: tuple[Path, ...]) -> str:
    here = Path.cwd() if entry == "" else Path(entry)
    resolved = _resolved(here)
    if resolved is None or _in_venv(resolved, venvs) or not _under(resolved, repo):
        return entry
    return str((candidate / resolved.relative_to(repo)).resolve())


def _candidate_owned(module: ModuleType, candidate: Path, pkg: Path) -> bool:
    if _lgcov_owned(module, pkg):
        return False
    for loc in _module_files(module):
        resolved = _resolved(loc)
        if resolved is not None and _under(resolved, candidate):
            return True
    return False


def _begin_ref_imports(candidate: Path) -> _RefImportState:
    repo = _repo_root()
    venvs = _venv_roots(repo)
    pkg = _lgcov_dir()
    dest = candidate.resolve()
    dropped = {
        name: module
        for name, module in list(sys.modules.items())
        if isinstance(module, ModuleType)
        and _checkout_hit(module, repo, None, venvs, pkg) is not None
    }
    state = _RefImportState(path=tuple(sys.path), modules=dropped, candidate=dest, repo=repo)
    sys.path[:] = [_remap_path_entry(entry, repo, dest, venvs) for entry in sys.path]
    for name in dropped:
        sys.modules.pop(name, None)
    return state


def _end_ref_imports(state: _RefImportState) -> None:
    sys.path[:] = list(state.path)
    repo = state.repo
    venvs = _venv_roots(repo)
    pkg = _lgcov_dir()
    dest = state.candidate
    drop = [
        name
        for name, module in list(sys.modules.items())
        if isinstance(module, ModuleType)
        and (
            _candidate_owned(module, dest, pkg)
            or _checkout_hit(module, repo, dest, venvs, pkg) is not None
        )
    ]
    for name in drop:
        sys.modules.pop(name, None)
    sys.modules.update(state.modules)


def _ref_leak(candidate: Path) -> tuple[str, Path] | None:
    repo = _repo_root()
    venvs = _venv_roots(repo)
    pkg = _lgcov_dir()
    dest = candidate.resolve()
    for name, module in list(sys.modules.items()):
        if not isinstance(module, ModuleType):
            continue
        hit = _checkout_hit(module, repo, dest, venvs, pkg)
        if hit is not None:
            return name, hit
    return None


def _raise_ref_leak(args: argparse.Namespace) -> None:
    tree = getattr(args, "ref_tree", None)
    if not isinstance(tree, str) or not tree:
        return
    found = _ref_leak(Path(tree))
    if found is not None:
        raise _RefImportLeak(found[0], found[1])


def _ref_folder(args: argparse.Namespace) -> Path | None:
    raw = getattr(args, "ref_cwd", None)
    if isinstance(raw, str) and raw:
        return Path(raw)
    return None


@contextlib.contextmanager
def _candidate_folder(args: argparse.Namespace) -> Iterator[None]:
    """Run candidate code in its unpack folder, then restore the checkout folder."""
    folder = _ref_folder(args)
    if folder is None:
        yield
        return
    previous = os.getcwd()
    os.chdir(folder)
    try:
        yield
    finally:
        os.chdir(previous)


def _materialize_sha(sha: str, dest: Path) -> None:
    raw = subprocess.run(
        ["git", "-C", str(_repo_root()), "archive", sha], check=True, capture_output=True
    ).stdout
    with tarfile.open(fileobj=io.BytesIO(raw), mode="r:") as archive:
        archive.extractall(dest, filter="data")


def _propose_cmd(argv: list[str]) -> int:
    """T120: gate a proposal. `--ref` XOR `--node --prompt`. Never records exposure."""
    ap = argparse.ArgumentParser(prog="lgcov propose")
    _round_args(ap)
    ap.add_argument("--policy-dir", help="checkout of the base: round, exposure, policy")
    ap.add_argument(
        "--ref",
        type=_candidate_arg,
        help=(
            "locked candidate SHA to gate; loaded with the current Python environment "
            "(dependency changes are not installed). Candidate load and node runs use "
            "the candidate tree as the current folder; lgcov's config, cassettes, "
            "policy, and reports still come from the checkout"
        ),
    )
    ap.add_argument("--node", help="node id to overlay a prompt onto")
    ap.add_argument("--prompt", help="file whose contents replace that node's declared prompt")
    ap.add_argument(
        "--optimiser-proposal",
        action="store_true",
        help="K_gate=1 and print every KPI row (audit list); still GATE cases only",
    )
    ap.add_argument(
        "--fail-on",
        type=_fail_on_arg,
        default=PROPOSE_FAIL_ON_DEFAULT,
        help=("exit 1 on harmed-root (default); --fail-on root-drift still exits 1 on any root"),
    )
    ap.add_argument("--fail-on-inconclusive", action="store_true", help=_INCONCLUSIVE_HELP)
    ap.add_argument("--graph", help="<file.py>:<attr>; overrides graph_entrypoint")
    ap.add_argument("--cassette-dir", help="overrides cassette_dir")
    ap.add_argument(
        "--budget-seconds",
        type=_budget_arg,
        help="stop starting live node calls past this; default: the tier's (90 s on pr)",
    )
    args = ap.parse_args(argv)
    overlay = bool(args.node or args.prompt)
    if bool(args.ref) == overlay:
        ap.error("pass exactly one of --ref SHA, or --node ID --prompt FILE")
    if overlay and not (args.node and args.prompt):
        ap.error("--node and --prompt must be passed together")
    try:
        locked = _read_round(_policy_path(args, args.round), parse_gate_round)
        now = _gate_now(args, locked.gate_cases_path)
        ledger = _read_ledger(_policy_path(args, args.exposure))
    except (OSError, ValueError) as exc:
        print(f"lgcov propose: {exc}", file=sys.stderr)
        return EXIT_ERROR
    candidate = args.ref or _head(".")
    problems = round_problems(locked, now, candidate, entries(ledger))
    if args.ref and problems:
        print(
            f"lgcov propose: this run isn't covered by round {locked.round}:",
            file=sys.stderr,
        )
        print("\n".join(f"- {p}" for p in problems), file=sys.stderr)
        return EXIT_ERROR
    if overlay:
        # Overlay is never a locked candidate; still require the round's plan to hold.
        plan_problems = [
            p
            for p in round_problems(locked, now, locked.candidates[0], entries(ledger))
            if "candidate" not in p
        ]
        if plan_problems:
            print(
                f"lgcov propose: this run isn't covered by round {locked.round}:",
                file=sys.stderr,
            )
            print("\n".join(f"- {p}" for p in plan_problems), file=sys.stderr)
            return EXIT_ERROR
    print(RECORD_HINT, file=sys.stderr)
    tmp_holder: tempfile.TemporaryDirectory[str] | None = None
    graph_override = args.graph
    graph_module: str | None = None
    import_state: _RefImportState | None = None
    ref_tree: str | None = None
    candidate_cwd: Path | None = None
    checkout_cwd = Path.cwd()
    try:
        cfg_path = _policy_path(args, args.config)
        cfg = load_config(
            cfg_path, {"graph_entrypoint": args.graph, "cassette_dir": args.cassette_dir}
        )
        entry = cfg.graph_entrypoint
        file_path, _, attr = entry.rpartition(":")
        if args.ref:
            tmp_holder = tempfile.TemporaryDirectory(prefix="lgcov-propose-")
            dest = Path(tmp_holder.name)
            _materialize_sha(args.ref, dest)
            here = Path.cwd().resolve()
            top = _repo_root()
            rel = here.relative_to(top) if _under(here, top) else Path()
            file_path = str(dest / rel / file_path)
            graph_override = f"{file_path}:{attr}"
            graph_module = "lgcov_propose_ref"
            ref_tree = str(dest)
            candidate_cwd = dest / rel
            import_state = _begin_ref_imports(dest)
        elif overlay:
            graph = _load_graph(entry, "lgcov_propose_base")
            recording_path = Path(cfg.cassette_dir) / "baseline.json"
            parts = None
            if recording_path.is_file():
                parts = recording_from_json(recording_path.read_text(encoding="utf-8")).parts
            found = declared_prompt(graph, args.node, parts)
            if found is None:
                report = ProposeReport(
                    kpis=(),
                    nodes=(),
                    state="unsupported",
                    reasons=(f"node {args.node} has no declared prompt",),
                    exposure_recorded=False,
                    k_gate=now.k_gate,
                )
                print(report_to_json(report), end="")
                return 0
            new_prompt = Path(args.prompt).read_text(encoding="utf-8")
            source = Path(file_path).read_text(encoding="utf-8")
            try:
                rewritten = apply_declared_prompt(source, found, new_prompt)
            except ValueError:
                report = ProposeReport(
                    kpis=(),
                    nodes=(),
                    state="unsupported",
                    reasons=(f"node {args.node} has no declared prompt",),
                    exposure_recorded=False,
                    k_gate=now.k_gate,
                )
                print(report_to_json(report), end="")
                return 0
            tmp_holder = tempfile.TemporaryDirectory(prefix="lgcov-propose-")
            dest = Path(tmp_holder.name) / Path(file_path).name
            dest.write_text(rewritten, encoding="utf-8")
            graph_override = f"{dest}:{attr}"
            graph_module = "lgcov_propose_overlay"
        taxonomy = args.taxonomy or cfg.taxonomy_path
        cassette_dir = args.cassette_dir or cfg.cassette_dir
        ci_args = _propose_ci_args(
            fail_on=args.fail_on,
            fail_on_inconclusive=args.fail_on_inconclusive,
            budget_seconds=args.budget_seconds,
            config=args.config,
            taxonomy=taxonomy,
            bands=args.bands,
            policy_dir=args.policy_dir,
            graph=graph_override,
            cassette_dir=cassette_dir,
            k_gate_n=1 if args.optimiser_proposal else None,
            graph_module=graph_module,
            ref_tree=ref_tree,
            ref_cwd=str(candidate_cwd) if candidate_cwd is not None else None,
        )
        result = _ci_result(ci_args)
        if ref_tree is not None:
            leak = _ref_leak(Path(ref_tree))
            if leak is not None:
                raise _RefImportLeak(leak[0], leak[1])
        taxonomy_path = args.taxonomy or cfg.taxonomy_path
        specs = (
            list(load_taxonomy(_policy_path(args, taxonomy_path)).kpi_specs)
            if taxonomy_path
            else []
        )
        kinds = {s.name: s.judge for s in specs}
        kpis = tuple(
            kpi_from_stats(
                s,
                kinds.get(s.kpi, "code"),
                uncalibrated=kinds.get(s.kpi, "code") != "code" and not s.blocking,
            )
            for s in result.kpi_stats
        )
        nodes = tuple(ProposeNode(n, "root") for n in result.root_drift) + tuple(
            ProposeNode(n, "propagated") for n in result.propagated_drift
        )
        kpi_block = any(k.verdict == "BLOCK" for k in kpis)
        statistical = result.gate.statistical
        if kpi_block and statistical != "BLOCK":
            statistical = "BLOCK"
        if not kpi_block and statistical == "BLOCK":
            statistical = "INCONCLUSIVE"
        pools_edited = _pools_edited(ci_args)
        failed_kpis = tuple(
            sorted(
                {
                    s.kpi
                    for s in result.kpi_stats
                    if s.blocking and (s.new_failures or s.decision == "BLOCK")
                }
                | {f.kpi for f in result.gate.hidden_failures}
            )
        )
        state, reasons = resolve_state(
            statistical=statistical,
            drift_roots=result.root_drift,
            overlay=overlay,
            locked=bool(args.ref) and not problems,
            pools_edited=pools_edited,
            unsupported=result.unsupported,
            infra=result.harness_error,
            fail_on=args.fail_on,
            kpi_block=kpi_block,
            harm_status=result.harm_status,
            harm_reasons=result.harm_reasons,
            kpis=kpis,
            kpi_nodes={s.name: s.node for s in specs},
            kpi_checks={s.name: s.check for s in specs},
            kpi_judges={s.name: s.judge for s in specs},
            failed_kpis=failed_kpis,
            kpi_n={s.kpi: s.paired.n for s in result.kpi_stats if s.paired is not None},
        )
        if result.not_checked:
            why = "budget hit" if result.timing and result.timing.budget_hit else "diverged"
            reasons = (*reasons, f"not checked ({why}): {', '.join(result.not_checked)}")
            state = "needs_human" if state == "eligible" else state
        k_gate_value = 1 if args.optimiser_proposal else max(result.gate.k_gate, now.k_gate, 1)
        report = ProposeReport(
            kpis=kpis,
            nodes=nodes,
            state=state,
            reasons=reasons,
            exposure_recorded=False,
            k_gate=k_gate_value,
        )
        if args.optimiser_proposal and result.kpi_stats:
            print(
                "\n".join(render_gate_table(list(result.kpi_stats))),
                file=sys.stderr,
            )
        print(report_to_json(report), end="")
        if state == "infra":
            return EXIT_ERROR
        if state == "blocked":
            return 1
        if state == "needs_human" and args.fail_on_inconclusive:
            return 1
        return 0
    except _RefImportLeak as exc:
        print(
            "lgcov propose: --ref loaded "
            f"{exc.module} from {exc.path}, which is the current checkout, "
            "not the candidate tree",
            file=sys.stderr,
        )
        return EXIT_ERROR
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        print(f"lgcov propose: {exc}", file=sys.stderr)
        return EXIT_ERROR
    finally:
        os.chdir(checkout_cwd)
        if import_state is not None:
            _end_ref_imports(import_state)
        if tmp_holder is not None:
            tmp_holder.cleanup()


def _plain_files(root: Path) -> dict[str, bytes]:
    """T186: each file under root, by its path from root, as bytes; none when root is missing.
    ValueError on a symlink, a submodule or anything else that isn't a plain file or folder:
    `review reject` follows, restores and removes none of those."""
    if root.is_symlink():
        raise ValueError(f"{root} is a symlink")
    if not root.exists():
        return {}
    if not root.is_dir():
        raise ValueError(f"{root} isn't a folder")
    files: dict[str, bytes] = {}
    for folder, dirs, names in os.walk(root):  # it doesn't follow a symlinked folder
        here = Path(folder)
        if ".git" in (*dirs, *names):
            raise ValueError(f"{here} is a submodule")
        for name in (*dirs, *names):
            if (here / name).is_symlink():
                raise ValueError(f"{here / name} is a symlink")
        for name in names:
            path = here / name
            if not path.is_file():
                raise ValueError(f"{path} isn't a plain file")
            files[path.relative_to(root).as_posix()] = path.read_bytes()
    return files


def _repo_dir(path: str) -> str:
    """T186: a folder lgcov.yaml names, from the checkout's root; ValueError when it's outside."""
    folder = Path(path)
    if folder.is_absolute():
        try:
            folder = folder.relative_to(Path.cwd())
        except ValueError:
            raise ValueError(f"cassette_dir {path} is outside this checkout") from None
    return PurePosixPath(folder.as_posix()).as_posix()


def _outputs_by_node(text: bytes | None) -> dict[str, str] | None:
    """Each node's recorded output hashes over the runs, as accept.md shows them. None when the
    file is missing or isn't a baseline this lgcov reads."""
    if text is None:
        return None
    try:
        runs = recording_from_json(text.decode("utf-8")).runs
    except (ValueError, KeyError, TypeError, AttributeError):  # a bad encoding is a ValueError
        return None
    hashes: dict[str, list[str]] = {}
    for run in runs:
        for step in run.steps:
            hashes.setdefault(step.node, []).append(_output_hash(step))
    return {node: ",".join(dict.fromkeys(h)) for node, h in hashes.items()}


def _reject_summary(
    folder: str, here: Mapping[str, bytes], there: Mapping[str, bytes], changes: Changes
) -> str:
    """Markdown: each node whose recorded output goes back to the base's, then the files."""
    lines = ["### Cassette reject", ""]
    ours = _outputs_by_node(here.get("baseline.json"))
    theirs = _outputs_by_node(there.get("baseline.json"))
    if ours is not None and theirs is not None:
        back = sorted(node for node in {*ours, *theirs} if ours.get(node) != theirs.get(node))
        if back:
            lines += ["| node | this PR | the base |", "|---|---|---|"]
            lines += [f"| `{n}` | `{ours.get(n, '—')}` | `{theirs.get(n, '—')}` |" for n in back]
            lines.append("")
    elif "baseline.json" in here:
        lines += ["No node is named: this PR's baseline.json isn't one lgcov can read.", ""]
    for label, paths in (
        ("Restored", [path for path in changes.write if path in here]),
        ("Put back", [path for path in changes.write if path not in here]),
        ("Removed", list(changes.remove)),
    ):
        if paths:
            lines.append(f"{label}: " + ", ".join(f"`{folder}/{path}`" for path in paths) + ".")
    return "\n".join(lines) + "\n"


def _review_reject(argv: list[str]) -> int:
    """T186: put this checkout's cassette_dir back to the base's, which undoes an accept made in
    the PR: every file the base has, as the base has it, and none that it doesn't. The base's
    lgcov.yaml names the folder, since the gate reads it there (T154). Exit 1 when the two
    already match, and 2 when the base has no recording or a path can't be written."""
    ap = argparse.ArgumentParser(prog="lgcov review reject")
    ap.add_argument("--base-dir", required=True, help="a checkout of the PR's base")
    ap.add_argument("--config", default=DEFAULT_CONFIG, help="lgcov.yaml, read from --base-dir")
    ap.add_argument("--cassette-dir", help="overrides cassette_dir")
    args = ap.parse_args(argv)
    base = Path(args.base_dir)
    config = Path(args.config) if Path(args.config).is_absolute() else base / args.config
    try:
        # no graph loads here, so a stand-in entrypoint validates
        overrides = {"graph_entrypoint": "reject.py:unused", "cassette_dir": args.cassette_dir}
        folder = _repo_dir(load_config(config, overrides).cassette_dir)
        why = unwritable(folder)
        if why:
            raise ValueError(f"cassette_dir {why}")
        here, there = _plain_files(Path(folder)), _plain_files(base / folder)
        if "baseline.json" not in there:
            raise ValueError(
                f"the base has no {folder}/baseline.json, so there is no recording to go back to"
            )
        for path in sorted({*here, *there}):
            why = unwritable(f"{folder}/{path}")
            if why:
                raise ValueError(why)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(f"lgcov review reject: {exc}", file=sys.stderr)
        return EXIT_ERROR
    changes = reject_changes(here, there)
    if changes.empty:
        print(
            f"lgcov review reject: nothing to reject: {folder} already matches the base's",
            file=sys.stderr,
        )
        return EXIT_NOT_DRIFTED
    for path in changes.remove:  # first, so a file can take the place of a folder it empties
        gone = Path(folder) / path
        gone.unlink()
        for parent in gone.parents:
            if parent == Path(folder) or any(parent.iterdir()):
                break
            parent.rmdir()
    for path, data in changes.write.items():
        target = Path(folder) / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    print(_reject_summary(folder, here, there, changes), end="")
    return 0


def _review_fetch(argv: list[str], client: Client | None = None) -> int:
    """T186: the half of a comment command that holds the token and only reads. It fills --out
    with what `review apply` needs, or with reply.md alone (docs/review.md). Exit 2 when it can't
    start or GitHub can't be reached; the reply says so too."""
    ap = argparse.ArgumentParser(prog="lgcov review fetch")
    ap.add_argument("--event", required=True, help="the issue_comment event: $GITHUB_EVENT_PATH")
    ap.add_argument("--out", required=True, help="an empty folder to fill")
    ap.add_argument("--cassette-dir", help="overrides the base's cassette_dir")
    ap.add_argument("--taxonomy", help="for override: the base's taxonomy, over taxonomy_path")
    args = ap.parse_args(argv)
    out = Path(args.out)
    try:
        token = os.environ.get("GH_TOKEN", "")
        if not token:
            raise ValueError("GH_TOKEN isn't set")
        event = comment_event(json.loads(Path(args.event).read_text(encoding="utf-8")))
        out.mkdir(parents=True, exist_ok=True)
        if any(out.iterdir()):
            raise ValueError(f"{out} isn't empty")
    except (OSError, ValueError) as exc:
        print(f"lgcov review fetch: {exc}", file=sys.stderr)
        return EXIT_ERROR
    gh = GitHub(token, os.environ.get("GITHUB_API_URL") or GITHUB_API, client)
    code = fetch(gh, event, out, args.cassette_dir, args.taxonomy).code
    # only lgcov's own words: the runner obeys `::` commands in a job's output
    state = "refused, see reply.md" if (out / "reply.md").exists() else "not a command"
    print(f"lgcov review fetch: {'ready' if (out / 'command.json').exists() else state}")
    return code


def _apply_reply(out: Path, text: str) -> int:
    (out / "reply.md").write_text(text + "\n", encoding="utf-8")
    print("lgcov review apply: replied")
    return 0


def _review_apply(argv: list[str]) -> int:
    """T186: the step with no token. It runs the command fetch read on the files fetch read, in
    this process, and leaves changes.json for `review commit`, or reply.md when there is nothing to
    commit (docs/review.md). Exit 2 only when the folder can't be read."""
    ap = argparse.ArgumentParser(prog="lgcov review apply")
    ap.add_argument("--dir", required=True, help="the folder `lgcov review fetch` filled")
    args = ap.parse_args(argv)
    out = Path(args.dir).resolve()
    if (out / "reply.md").exists() or not (out / "command.json").exists():
        print("lgcov review apply: nothing to apply")
        return 0
    try:
        job = job_from_json((out / "command.json").read_text(encoding="utf-8"))
        fetched = json.loads((out / "fetched.json").read_text(encoding="utf-8"))
        if not isinstance(fetched, dict) or not all(
            isinstance(k, str) and isinstance(v, str) for k, v in fetched.items()
        ):
            raise ValueError("fetched.json isn't fetch's")
        folder = out / "pr" / PurePosixPath(job.cassette_dir)
        baseline = folder / "baseline.json"
        before = _outputs_by_node(baseline.read_bytes() if baseline.is_file() else None)
    except (OSError, ValueError) as exc:
        print(f"lgcov review apply: {type(exc).__name__} reading {out}", file=sys.stderr)
        return EXIT_ERROR
    command = job.command
    config, candidate = str(out / "base" / "lgcov.yaml"), str(out / "candidate.json")
    run: Callable[[list[str]], int]
    watched = job.cassette_dir  # the folder whose files the command changes
    if isinstance(command, Accept):
        which = ["--all-drifted"] if command.nodes is None else ["--nodes", ",".join(command.nodes)]
        run = _cassette_accept
        run_argv = [
            "accept",
            *which,
            "--candidate-in",
            candidate,
            "--approver",
            job.reviewer,
            "--change-record",
            "change-record.json",
            "--base-sha",
            job.base_sha,
            "--candidate-sha",
            job.head_sha,
            "--pr",
            str(job.pr),
        ]
    elif isinstance(command, Override):
        # the judge's label from the report's copy; the reviewer and the note from GitHub
        run, watched = _review_cmd, "calibration"
        run_argv = [
            *("override", "--kpi", command.kpi, "--case-id", command.case),
            *("--judge-label", job.judge_label, "--human-label", command.label),
            *("--reviewer", job.reviewer, "--note", job.comment_url),
            *("--taxonomy", str(out / "base" / "taxonomy.yaml")),
            *("--bands", "calibration/bands.json", "--candidate-in", candidate),
        ]
    else:
        run = _review_reject
        run_argv = ["--base-dir", str(out / "base")]
    run_argv += ["--config", config, "--cassette-dir", job.cassette_dir]
    # the command names the PR's nodes and paths: they go to the reply, never to the job's output
    said, here = io.StringIO(), Path.cwd()
    (out / "pr").mkdir(exist_ok=True)
    try:
        os.chdir(out / "pr")  # each command reads its folders from where it runs
        with contextlib.redirect_stdout(said), contextlib.redirect_stderr(said):
            code = run(run_argv)
    finally:
        os.chdir(here)
    if code != 0:
        lines = [line for line in said.getvalue().splitlines() if line.strip()]
        lead = "Nothing committed" if code == EXIT_NOT_DRIFTED else "Not run"
        return _apply_reply(out, f"{lead}: {quoted(lines[-1] if lines else 'it failed', 300)}.")
    try:
        after = _plain_files(out / "pr" / PurePosixPath(watched))
    except (OSError, ValueError):
        return _apply_reply(out, "Not run: the command left a file that isn't a plain file.")
    write, remove = file_changes(job, fetched, after, watched)
    # Accept also stamps the shared accept record at the repo root.
    if isinstance(command, Accept):
        cr_rel = "change-record.json"
        cr_path = out / "pr" / cr_rel
        if cr_path.is_file():
            write = tuple(sorted({*write, cr_rel}))
    if not write and not remove:
        return _apply_reply(out, "Nothing committed: the command changed no file.")
    rows = (
        ()
        if isinstance(command, Override)
        else node_rows(before, _outputs_by_node(after.get("baseline.json")))
    )
    changes = FileChanges(write, remove, rows)
    (out / "changes.json").write_text(changes_to_json(changes), encoding="utf-8")
    print("lgcov review apply: ready to commit")
    return 0


def _review_commit(argv: list[str], client: Client | None = None) -> int:
    """T186: the step that holds the token and writes: one commit on the PR's head, the branch
    moved without force, and the reply (docs/review.md). Exit 2 when GitHub said no."""
    ap = argparse.ArgumentParser(prog="lgcov review commit")
    ap.add_argument("--dir", required=True, help="the folder `lgcov review apply` left")
    args = ap.parse_args(argv)
    token = os.environ.get("GH_TOKEN", "")
    repo = os.environ.get("GITHUB_REPOSITORY", "")
    for name, value in (("GH_TOKEN", token), ("GITHUB_REPOSITORY", repo)):
        if not value:
            print(f"lgcov review commit: {name} isn't set", file=sys.stderr)
            return EXIT_ERROR
    gh = GitHub(token, os.environ.get("GITHUB_API_URL") or GITHUB_API, client)
    try:
        code = review_commit(gh, repo, Path(args.dir))
    except (GitHubError, OSError, ValueError) as exc:
        # only lgcov's own words: a GitHub error names the PR's branch
        status = f" {exc.status}" if isinstance(exc, GitHubError) else ""
        print(f"lgcov review commit: {type(exc).__name__}{status}", file=sys.stderr)
        return EXIT_ERROR
    print(f"lgcov review commit: {'done' if code == 0 else 'failed, see the reply'}")
    return code


def _change_record_export_cmd(argv: list[str]) -> int:
    """T129: write JSON + markdown evidence for a PR from a change record."""
    from lgcov.change_record_export import ExportPayload, export_json, export_markdown

    ap = argparse.ArgumentParser(prog="lgcov change-record export")
    ap.add_argument("--change-record", default="change-record.json")
    ap.add_argument("--diff", default="", help="short diff summary")
    ap.add_argument("--nodes", default="", help="comma-separated affected nodes")
    ap.add_argument("--kpis", default="", help="comma-separated KPI names")
    ap.add_argument("--out-dir", default=".", help="directory for change-<pr>.json/.md")
    args = ap.parse_args(argv)
    try:
        record = load_change_record(Path(args.change_record))
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(f"lgcov change-record export: {exc}", file=sys.stderr)
        return EXIT_ERROR
    payload = ExportPayload.from_record(
        record,
        diff_summary=args.diff,
        affected_nodes=tuple(n for n in args.nodes.split(",") if n),
        kpis=tuple(k for k in args.kpis.split(",") if k),
    )
    out = Path(args.out_dir)
    out.mkdir(parents=True, exist_ok=True)
    jpath, mpath = out / f"change-{record.pr}.json", out / f"change-{record.pr}.md"
    export_json(jpath, payload)
    export_markdown(mpath, payload)
    print(f"wrote {jpath}")
    print(f"wrote {mpath}")
    return 0


def _review_approve(argv: list[str]) -> int:
    """T155-B: bind approval to base/candidate SHAs + hashes; write the change record."""
    ap = argparse.ArgumentParser(prog="lgcov review approve")
    ap.add_argument("--pr", type=int, required=True, help="pull request number")
    ap.add_argument("--base-sha", required=True)
    ap.add_argument("--candidate-sha", required=True)
    ap.add_argument("--base-hash", required=True, help="content hash of the base side")
    ap.add_argument("--candidate-hash", required=True, help="content hash of the candidate")
    ap.add_argument("--approver", required=True)
    ap.add_argument(
        "--override",
        action="store_true",
        help="record risk acceptance; statistical verdict is unchanged",
    )
    ap.add_argument("--note", default="", help="risk-acceptance note when --override")
    ap.add_argument("--verdict", default=None, help="statistical verdict to store unchanged")
    ap.add_argument("--change-record", default="change-record.json", help="where to write")
    ap.add_argument(
        "--expires-days",
        type=int,
        default=None,
        help="acceptance TTL in days (default 30, max 90)",
    )
    ap.add_argument("--nodes", default="", help="comma-separated nodes this accept covers")
    ap.add_argument("--kpis", default="", help="comma-separated KPIs this accept covers")
    ap.add_argument(
        "--config", default=DEFAULT_CONFIG, help="lgcov.yaml for acceptance.expires_days"
    )
    args = ap.parse_args(argv)
    path = Path(args.change_record)
    if path.is_file():
        record = load_change_record(path)
    else:
        record = ChangeRecord.new(
            pr=args.pr, base_sha=args.base_sha, candidate_sha=args.candidate_sha
        )
    expires_days = args.expires_days
    if expires_days is None:
        try:
            expires_days = load_config(args.config).acceptance_expires_days
        except (OSError, ValueError):
            expires_days = None
    try:
        approved = approve_bind(
            record,
            base_sha=args.base_sha,
            candidate_sha=args.candidate_sha,
            base_hash=args.base_hash,
            candidate_hash=args.candidate_hash,
            approver=args.approver,
            override=args.override,
            note=args.note,
            statistical_verdict=args.verdict,
            expires_days=expires_days,
            nodes=tuple(n for n in args.nodes.split(",") if n),
            kpis=tuple(k for k in args.kpis.split(",") if k),
        )
    except (IllegalTransition, StaleApproval, ValueError) as exc:
        print(f"lgcov review approve: {exc}", file=sys.stderr)
        return EXIT_ERROR
    save_change_record(path, approved)
    print(f"Approved PR #{args.pr} as {args.approver}; wrote {path}")
    if args.override:
        print(
            f"Risk acceptance recorded; statistical verdict stays {args.verdict!r}."
            if args.verdict
            else "Risk acceptance recorded; statistical verdict unchanged."
        )
    return 0


def _review_cmd(argv: list[str]) -> int:
    """T102: override a judge's verdict on one case. The override is a label; when the
    human disagrees, the case is saved so the judge is re-checked on it on every PR; and
    the judge's band is recalculated."""
    if argv[:1] == ["reject"]:  # T186
        return _review_reject(argv[1:])
    if argv[:1] == ["fetch"]:
        return _review_fetch(argv[1:])
    if argv[:1] == ["apply"]:
        return _review_apply(argv[1:])
    if argv[:1] == ["commit"]:
        return _review_commit(argv[1:])
    if argv[:1] == ["approve"]:  # T155-B
        return _review_approve(argv[1:])
    if argv[:1] != ["override"]:
        print(_REVIEW_USAGE, file=sys.stderr)
        return EXIT_ERROR
    ap = argparse.ArgumentParser(prog="lgcov review override")
    ap.add_argument("--kpi", required=True, help="the KPI whose verdict this overrides")
    ap.add_argument("--case-id", required=True, help="the case, as reports name it: run-0/respond")
    ap.add_argument("--judge-label", required=True, help="what the judge said")
    ap.add_argument("--human-label", required=True, help="what it should have said")
    ap.add_argument("--reviewer", required=True)
    ap.add_argument("--note", default="", help="why; saved with the override")
    ap.add_argument("--config", default=DEFAULT_CONFIG, help="lgcov.yaml (optional)")
    ap.add_argument("--graph", help="<file.py>:<attr>; overrides graph_entrypoint")
    ap.add_argument("--cassette-dir", help="overrides cassette_dir")
    ap.add_argument("--taxonomy", help="taxonomy.yaml; overrides taxonomy_path")
    ap.add_argument("--bands", default=_BANDS, help="bands.json; overrides and cases go beside it")
    ap.add_argument(
        "--candidate-in",
        help="take the case from this file, which `lgcov ci --candidate-out` wrote, instead of "
        "replaying the graph: nothing is imported (T186)",
    )
    args = ap.parse_args(argv[1:])
    # T186: from a candidate file no graph loads, so a stand-in entrypoint validates
    standin = "candidate.py:unused" if args.candidate_in and not args.graph else args.graph
    overrides = {"graph_entrypoint": standin, "cassette_dir": args.cassette_dir}
    try:
        cfg = load_config(args.config, overrides)
        taxonomy_path = args.taxonomy or cfg.taxonomy_path
        if not taxonomy_path:
            raise ValueError("needs a taxonomy (--taxonomy or taxonomy_path)")
        specs = list(load_taxonomy(taxonomy_path).kpi_specs)
        spec = next((s for s in specs if s.name == args.kpi), None)
        if spec is None:
            raise ValueError(f"no KPI '{args.kpi}' in {taxonomy_path}")
        if spec.judge == "code":
            raise ValueError(f"KPI '{spec.name}' has a code judge, which is deterministic")
        bad = sorted({args.judge_label, args.human_label} - set(spec.score_map))
        if bad:
            raise ValueError(f"labels {bad} not in KPI '{spec.name}': {sorted(spec.score_map)}")
        runs = _load_runs(str(Path(cfg.cassette_dir) / "baseline.json"))
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(f"lgcov review: {exc}", file=sys.stderr)
        return EXIT_ERROR
    if args.candidate_in:  # T186: what the candidate job ran, read as data
        try:
            ran = parse_candidate(Path(args.candidate_in).read_text(encoding="utf-8"))
            fresh = [list(c.steps) for c in fresh_cassettes(ran, runs)]
        except (OSError, ValueError, KeyError, TypeError) as exc:
            print(f"lgcov review: {exc}", file=sys.stderr)
            return EXIT_ERROR
    else:
        try:
            # Exception: importing and running user graph code can raise anything.
            graph = _load_graph(cfg.graph_entrypoint)
            done = [_replay_under(cfg, graph, run, serve=True, baseline=runs) for run in runs]
        except Exception as exc:
            return _harness_error("lgcov review", "cannot replay the graph", exc)
        if any(r.unsupported for r in done):
            for r in done:
                if r.unsupported is not None:
                    print(f"lgcov review: unsupported: {r.unsupported.reason}", file=sys.stderr)
            return 0
        _say_replay_notes(done)
        fresh = [list(r.steps) for r in done]
    cases = _l2_cases(spec, fresh)
    if args.case_id not in cases:
        print(f"lgcov review: no case '{args.case_id}'; there are {sorted(cases)}", file=sys.stderr)
        return EXIT_ERROR
    node_input, node_output = cases[args.case_id]
    bands = Path(args.bands)
    bands.parent.mkdir(parents=True, exist_ok=True)
    decision = ReviewDecision(
        node=spec.node,
        action="override",
        reviewer=args.reviewer,
        reason=args.note,
        label=spec.score_map[args.human_label],
        kpi=spec.name,
        judge_label=args.judge_label,
        case_id=args.case_id,
    )
    candidate = {spec.node: {"input": node_input, "output": node_output}}
    apply_decision(
        decision,
        {},
        candidate,
        bands.parent / "overrides.jsonl",
        labeller_id=args.reviewer,  # --reviewer <id> stamps labeller_id; omit otherwise
    )
    print(f"Saved the override to {bands.parent / 'overrides.jsonl'}.")
    if args.human_label != args.judge_label:  # the judge got it wrong: re-check it every PR
        saved = bands.parent / "cases" / f"{spec.name}.jsonl"
        saved.parent.mkdir(parents=True, exist_ok=True)
        record = {
            "case_id": args.case_id,
            "kpi": spec.name,
            "node_input": node_input,
            "node_output": node_output,
            "judge_label": args.judge_label,
            "human_label": args.human_label,
            "reviewer": args.reviewer,
            "reason": args.note,
        }
        old = saved.read_text(encoding="utf-8") if saved.is_file() else ""
        saved.write_text(upsert_case(old, record), encoding="utf-8")
        print(f"Saved the case to {saved}: the judge is re-checked on it on every PR.")
    try:
        labels, saved_overrides = _calibration_inputs(bands, [], None)
        return _recalibrate(bands, labels, saved_overrides, specs, cfg.jev_model)
    except (OSError, ValueError) as exc:
        print(f"lgcov review: {exc}", file=sys.stderr)
        return EXIT_ERROR


def _saved_cases(folder: Path, specs: list[KPISpec]) -> dict[str, list[dict[str, object]]]:
    """T102: per KPI, the cases a human overrode its judge on, from calibration/cases/."""
    saved: dict[str, list[dict[str, object]]] = {}
    for spec in specs:
        path = folder / f"{spec.name}.jsonl"
        if path.is_file():
            lines = path.read_text(encoding="utf-8").splitlines()
            records = [json.loads(line) for line in lines if line.strip()]
            saved[spec.name] = [r for r in records if isinstance(r, dict)]
    return saved


def _rejudge(
    saved: dict[str, list[dict[str, object]]], specs: list[KPISpec], judges: list[Judge]
) -> list[str]:
    """T102: the judge, again, on each saved case; agreement with the human, never the gate."""
    lines = []
    for spec, judge in zip(specs, judges, strict=True):
        if spec.name not in saved:
            continue
        agreed = judged = 0
        for case in saved[spec.name]:
            node_input, node_output = case.get("node_input"), case.get("node_output")
            if not isinstance(node_input, dict) or not isinstance(node_output, dict):
                continue
            try:
                verdict = judge.judge(node_input, node_output)
            except (JudgeInfraError, *TRANSPORT_ERRORS):
                continue  # not judged: neither agrees nor disagrees
            judged += 1
            agreed += verdict.label == case.get("human_label")
        lines += saved_case_lines(spec.name, agreed, judged)
    return lines


def _tree(folder: Path) -> dict[str, bytes]:
    if not folder.is_dir():
        return {}
    return {str(p.relative_to(folder)): p.read_bytes() for p in folder.rglob("*") if p.is_file()}


def _calibration_changes(args: argparse.Namespace, specs: list[KPISpec], cfg: Config) -> list[str]:
    """T102: when the PR changed calibration/, the bands its labels earn, against main's."""
    here = Path(args.bands)
    if not args.base_dir or here.is_absolute():
        return []
    base = Path(args.base_dir) / here
    if _tree(here.parent) == _tree(base.parent):
        return []
    labels, overrides = _calibration_inputs(here, [], None)
    rows, _ = _label_rows(labels, overrides, specs)
    used = filter_label_rows(rows)
    if not used:
        return [f"This PR changed {here.parent}/ but it has no calibration labels."]
    before: object = json.loads(base.read_text(encoding="utf-8")) if base.is_file() else None
    stats = calibrate(used, {spec.name: spec.score_map for spec in specs})
    _, after = _bands_after(stats, before, cfg.jev_model, labels_used="human-only")
    lines = band_changes(before, after) or ["Calibration changed; no judge's band moved."]
    committed: object = json.loads(here.read_text(encoding="utf-8")) if here.is_file() else None
    if recorded_bands(committed) != recorded_bands(after):
        lines.append(f"⚠️ {here} doesn't match its labels: run `lgcov calibrate` and commit it.")
    return lines


def _bench_sides(b: Benchmark, tmp: Path) -> tuple[str, str, list[Path]]:
    """T101a: the base and head graphs as targets, from whole-file patches or git refs, and
    the git worktrees made for them (to remove afterwards)."""
    file, _, attr = b.graph.rpartition(":")
    if b.base_patch and b.head_patch:
        sides = []
        for side, patch in (("base", b.base_patch), ("head", b.head_patch)):
            dest = tmp / side / file
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_text((b.folder / patch).read_text(encoding="utf-8"), encoding="utf-8")
            sides.append(f"{dest}:{attr}")
        return sides[0], sides[1], []
    repo = (b.folder / b.repo).resolve()
    worktrees: list[Path] = []
    for side, ref in (("base", b.base_ref), ("head", b.head_ref)):
        git = ["git", "-C", str(repo), "worktree", "add", "--detach", str(tmp / side), str(ref)]
        subprocess.run(git, check=True, capture_output=True, text=True)
        worktrees.append(tmp / side)
    return f"{tmp / 'base' / file}:{attr}", f"{tmp / 'head' / file}:{attr}", worktrees


_KEPT = ("base.json", "head.json")  # T169: what --keep-runs saves, per benchmark
_NODES = ("base-nodes.json", "head-nodes.json")  # T242: and each side's graph's node names


def _text(path: Path) -> str | None:
    return path.read_text(encoding="utf-8") if path.exists() else None


def _names(text: str | None, file: str) -> frozenset[str] | None:
    """T242: the node names a bench side saved, or None where it saved none: runs kept before."""
    if text is None:
        return None
    names: object = json.loads(text)
    if not isinstance(names, list) or not all(isinstance(n, str) for n in names):
        raise ValueError(f"{file} isn't a list of node names")
    return frozenset(names)


def _side_nodes(path: Path) -> frozenset[str] | None:
    return _names(_text(path), path.name)


def _put_back(files: Mapping[Path, str | None]) -> None:
    """T242, T238: base's files as base's own process wrote them, written again once head's code
    has run, since that code could write them too: its runs, which base's repeats and
    `--from-runs` read, and its node names. None: base wrote no such file."""
    for path, text in files.items():
        if text is None:
            path.unlink(missing_ok=True)
        else:
            path.write_text(text, encoding="utf-8")


class _SideFailed(Exception):
    """T166: one side of a benchmark failed in its own process."""


class _CantImport(_SideFailed):
    """T166: one side of a benchmark couldn't load its graph, so nothing was run for it."""


def _ldr81_search_env(b: Benchmark, folder: Path) -> dict[str, str]:
    """Pin DuckDuckGo for this row. Replay the fixture; live-on-miss needs LGCOV_SEARCH_RECORD."""
    if not should_pin(b.name):
        return {}
    fixture = Path(os.environ.get("LGCOV_SEARCH_FIXTURE") or default_fixture())
    pages = Path(os.environ.get(PAGE_FIXTURE_ENV) or default_page_fixture())
    cache = Path(os.environ.get(PAGE_CACHE_ENV) or default_page_cache_dir())
    return {
        "LGCOV_SEARCH_STUB": LDR81,
        "LGCOV_SEARCH_FIXTURE": str(fixture.resolve()),
        "LGCOV_SEARCH_MISSES": str((folder / "search-misses.jsonl").resolve()),
        "LGCOV_SEARCH_LIVE": str((folder / "search-live.jsonl").resolve()),
        ERRORS_ENV: str((folder / ERRORS_FILE).resolve()),
        "LGCOV_OLLAMA_SEED": os.environ.get("LGCOV_OLLAMA_SEED", "0"),
        PAGE_FIXTURE_ENV: str(pages.resolve()),
        PAGE_CACHE_ENV: str(cache.resolve()),
        PAGE_HASHES_ENV: "",  # set, it would send both sides to one ledger and skip G6
        "LGCOV_PAGE_HASHES_BASE": str((folder / "page-hashes-base.jsonl").resolve()),
        "LGCOV_PAGE_HASHES_HEAD": str((folder / "page-hashes-head.jsonl").resolve()),
    }


def _run_side(b: Benchmark, side: str, root: Path, *args: str) -> None:
    """T166: one step of one side, in its own process (lgcov.bench_side). The side's root and
    `pythonpath` come first on its path, ahead of anything installed, and it inherits the
    environment, where an agent's API keys live. What it prints follows on stderr once the step
    is done, named by side: stdout is the report."""
    path = [str(root), *(str(root / p) for p in b.pythonpath)]
    if inherited := os.environ.get("PYTHONPATH"):
        path.append(inherited)
    done = subprocess.run(
        [sys.executable, "-m", "lgcov.bench_side", *args],
        cwd=root,
        env={**os.environ, "PYTHONPATH": os.pathsep.join(path), BENCH_SIDE_ENV: side},
        capture_output=True,
        text=True,
        errors="replace",
        check=False,
    )
    for line in done.stdout.splitlines():
        print(f"[{side}] {line}", file=sys.stderr)
    lines = done.stderr.splitlines()
    if done.returncode == 0:
        sys.stderr.write(done.stderr)  # what it had to say, like rebind_skipped
        return
    why = lines.pop() if lines else f"exit code {done.returncode}"
    print("\n".join(lines), file=sys.stderr, end="\n" if lines else "")
    if done.returncode == CANT_IMPORT:
        raise _CantImport(f"cannot import the {side} side: {why}")
    raise _SideFailed(f"{side} side: {why}")


def _error_row(b: Benchmark, error: str, seconds: float) -> Result:
    return Result(
        b.name,
        (),
        (),
        Score(0, 0, 0),
        Score(0, 0, 0),
        seconds,
        tuple(sorted(b.root)),
        tuple(sorted(b.propagated)),
        b.hard_cases,
        b.notes,
        error=error,
    )


def _pin_counts(b: Benchmark) -> tuple[int, int]:
    if not should_pin(b.name):
        return 0, 0
    fixture = Path(os.environ.get("LGCOV_SEARCH_FIXTURE") or default_fixture())
    return recorded_empty_counts(fixture)


def _page_counts(b: Benchmark) -> tuple[int, int, int]:
    if not should_pin(b.name):
        return 0, 0, 0
    zero, pinned = status_0_counts()
    unstable, _ = unstable_page_counts()
    return zero, pinned, unstable


def _with_grounding(
    b: Benchmark,
    row: Result | None,
    grounding: SearchGrounding,
    seconds: float,
    *,
    note: str = "",
    error: str = "",
    recording: bool | None = None,
    pages_not_fetched_legacy: bool = False,
) -> Result:
    if not should_pin(b.name):
        base = row or _error_row(b, error, seconds)
        return replace(base, grounding="not checked", search_misses=grounding.misses)
    live_ok = record_enabled() if recording is None else recording
    if grounding.page_hashes_base or grounding.page_hashes_head:
        page_base = dict(grounding.page_hashes_base)
        page_head = dict(grounding.page_hashes_head)
    else:
        page_base = dict(grounding.page_hashes)
        page_head = dict(grounding.page_hashes)
    try:
        page_fixture = load_page_fixture() if page_base or page_head else None
    except (OSError, ValueError):
        if not any(event.code == "PAGE_ERROR" for event in grounding.errors):
            raise
        page_fixture = None  # The fixture failure already has page-error evidence.
    reasons = invalid_reasons(
        misses=grounding.misses,
        live_constructions=grounding.live_constructions,
        recording=live_ok,
        page_base=page_base,
        page_head=page_head,
        page_fixture=page_fixture,
        page_recording=page_record_enabled() if recording is None else False,
        errors=grounding.errors,
    )
    if reasons:
        base = _error_row(b, "", seconds)
    elif error:
        base = _error_row(b, error, seconds)
    elif row is None:
        base = _error_row(b, "bench produced no row", seconds)
    else:
        base = row
    label = note
    if should_pin(b.name) and not reasons and grounding.pages_unstable and not note:
        label = "partially grounded"
    not_base: int | None = None
    not_head: int | None = None
    legacy = False
    if pages_not_fetched_legacy:
        legacy = True
    elif grounding.pages_not_fetched_known:
        not_base = len(grounding.pages_not_fetched_base)
        not_head = len(grounding.pages_not_fetched_head)
    return replace(
        base,
        invalid=reasons,
        search_misses=tuple(
            dict.fromkeys(
                (
                    *grounding.misses,
                    *(
                        error.query
                        for error in grounding.errors
                        if error.code == "G1_AFTER_PAGE_ERROR"
                    ),
                )
            )
        ),
        grounding=label,
        recorded_empty=grounding.recorded_empty,
        recorded_total=grounding.recorded_total,
        pages_status_0=grounding.pages_status_0,
        pages_total=grounding.pages_total,
        pages_unstable=grounding.pages_unstable,
        pages_not_fetched_base=not_base,
        pages_not_fetched_head=not_head,
        pages_not_fetched_legacy=legacy,
    )


def _repeats(
    b: Benchmark,
    tmp: Path,
    sides: Mapping[str, tuple[Path, str]],
    saved: Path,
    repeat: set[str],
    k: int,
    runs: Sequence[Cassette],
) -> dict[str, NoiseCheck]:
    """T211: `repeat`'s nodes run live `k` more times on each side, each in its own process, and
    what the samples say of each node, against `runs`: base's, as base recorded them."""
    (tmp / "repeat").write_text(json.dumps(sorted(repeat)), encoding="utf-8")
    samples: list[list[ProbeStep]] = []
    for side, (root, target) in sides.items():
        out = tmp / f"{side}-samples"
        _run_side(
            b, side, root, "repeat", target, str(saved), str(tmp / "repeat"), str(out), str(k)
        )
        raw = json.loads(out.read_text(encoding="utf-8"), object_hook=decode)
        samples.append([ProbeStep(**p) for p in raw])
    return judge_repeats(runs, samples[0], samples[1], b.ignore_paths)


def _bench_one(
    b: Benchmark,
    keep: Path | None = None,
    live: bool = False,
    repeats: int = 0,
    live_probe: bool = False,
    miss_rate: bool = False,
) -> Result:
    """Record the cases on base, replay head (unchanged nodes served, as `lgcov ci` does),
    and score lgcov's root / propagated labels. A benchmark that can't run says why.

    T166: each side runs in its own process. Head's import is checked first, and base's is the
    first thing its recording does, so a bad import costs no real call on either side.

    T169: with `keep`, each side's runs stay in <keep>/<benchmark>/, saved as each one finishes.

    T173: with `live`, head serves nothing, so base against base measures the model's noise.

    T211: with `repeats`, a changed node that needs a live probe, and under `live` each run's
    first drifted node, runs that many more times on each side: 2 x `repeats` calls per input.

    T211: with `live_probe` (`--live-probe`, off by default), after labels, only inconclusive
    nodes re-run on recorded inputs, N=LIVE_PROBE_N, temperature 0 + fixed seed. Decision:
    root if probe output differs from base beyond the A/A noise floor on the same inputs;
    propagated if probe on head-inputs matches base behaviour; still inconclusive if probe
    noise ≥ the drift.

    T242: each side saves the node names of the graph it ran, base's as it records and head's as
    it replays, so a node only one side ran is labelled by the other side's graph. T238: base's
    names and runs are read before head's code runs again, and written back once it has, so
    head can't change them: not here, not for base's repeats, not for `--from-runs`."""
    start = perf_counter()
    worktrees: list[Path] = []
    base_files: dict[Path, str | None] = {}  # T242: base's, as base's own process wrote them
    pinned_keys: dict[str, str | None] = {}
    row: Result | None = None
    side_error = ""
    try:
        with tempfile.TemporaryDirectory() as tmp:
            here = Path(tmp) if keep is None else keep / b.name
            try:
                base_target, head_target, worktrees = _bench_sides(b, Path(tmp))
                base_root, head_root = Path(tmp) / "base", Path(tmp) / "head"
                cases, drifted = Path(tmp) / "cases", Path(tmp) / "drifted"
                probed = Path(tmp) / "probes"
                saved, fresh = here / "base.json", here / "head.json"
                base_names, head_names = (here / name for name in _NODES)
                cases.write_text(json.dumps(list(b.cases)), encoding="utf-8")
                pinned = _ldr81_search_env(b, here)
                if miss_rate and pinned:
                    pinned["LGCOV_BENCH_OLLAMA_SEED"] = pinned["LGCOV_OLLAMA_SEED"]
                ledgers = ("page-hashes-base.jsonl", "page-hashes-head.jsonl")
                for ledger in (*ledgers, "search-misses.jsonl", "search-live.jsonl", ERRORS_FILE):
                    (here / ledger).unlink(missing_ok=True)  # left by a run that failed early
                pinned_keys = {k: os.environ.get(k) for k in pinned}
                os.environ.update(pinned)
                _run_side(b, "head", head_root, "check", head_target)
                recording = [base_target, str(cases), str(saved), f"--nodes={base_names}"]
                _run_side(b, "base", base_root, "record", *recording)
                base_runs = _text(saved)
                base_files = {saved: base_runs, base_names: _text(base_names)}
                replaying = [head_target, str(saved), str(drifted), str(fresh)]
                served_trace = Path(tmp) / "served-trace.json"
                replaying.append(f"--miss-trace={served_trace}" if miss_rate else str(probed))
                replaying += [
                    f"--nodes={head_names}",
                    *(f"--ignore-path={p}" for p in b.ignore_paths),
                ]
                replaying += ["--live"] if live else []
                _run_side(b, "head", head_root, "replay", *replaying)
                _put_back(base_files)  # base's repeats read them next
                graphs = (_names(base_files[base_names], base_names.name), _side_nodes(head_names))
                # Base wrote no runs: the file is gone again, so the read fails as it always has.
                runs = _load_runs(str(saved)) if base_runs is None else runs_from_json(base_runs)
                heads = _load_runs(str(fresh))
                nodes: list[list[str]] = json.loads(drifted.read_text(encoding="utf-8"))
                drifts = [[Drift(n, None, None) for n in names] for names in nodes]
                raw = {} if miss_rate else json.loads(probed.read_text(encoding="utf-8"))
                probes = {n: Probe(drifted, why) for n, (drifted, why) in raw.items()}
                firsts = (
                    {_run_root(r, d) for r, d in zip(runs, drifts, strict=True)} if live else set()
                )
                repeat = {n for n, p in probes.items() if p.reason == NEEDS_LIVE}
                repeat |= {n for n in firsts if n and probes.get(n, Probe(None)).drifted is None}
                noise: dict[str, NoiseCheck] = {}
                if repeats and repeat:
                    sides = {"base": (base_root, base_target), "head": (head_root, head_target)}
                    noise = _repeats(b, Path(tmp), sides, saved, repeat, repeats, runs)
                row = _labelled(
                    b, (runs, heads), drifts, probes, perf_counter() - start, noise, graphs
                )
                if miss_rate:
                    measured = _bench_miss_rate(b, head_target, Path(tmp), saved, base_files)
                    row = replace(row, miss_rate=measured)
                unsure = {n for n, _ in row.inconclusive}
                if live_probe and unsure:
                    sides = {"base": (base_root, base_target), "head": (head_root, head_target)}
                    probed_live = _repeats(b, Path(tmp), sides, saved, unsure, LIVE_PROBE_N, runs)
                    row = apply_live_probe(row, probed_live)
            except _CantImport:
                raise  # the command's to report: it changes the exit code
            except _SideFailed as exc:  # a node crashed, say: a row, not a crash
                side_error = f"infra: {str(exc)[:200]}"
            finally:
                for key, previous in pinned_keys.items():
                    if previous is None:
                        os.environ.pop(key, None)
                    else:
                        os.environ[key] = previous
                _put_back(base_files)  # T238: head's code has run since, and could write them
                for worktree in worktrees:
                    remove = ["git", "-C", str(worktree), "worktree", "remove", "--force", "."]
                    subprocess.run(remove, check=False, capture_output=True)
            errors = read_errors(here / ERRORS_FILE)
            try:
                empty, total = _pin_counts(b)
            except (OSError, ValueError) as exc:
                if not any(
                    e.code == "G2" and e.exception_type == type(exc).__name__ for e in errors
                ):
                    raise
                empty = total = 0
            try:
                page_counts = _page_counts(b)
            except (OSError, ValueError) as exc:
                if not any(
                    e.code == "PAGE_ERROR" and e.exception_type == type(exc).__name__
                    for e in errors
                ):
                    raise
                page_counts = (0, 0, 0)
            pages_base = read_page_ledger(here / "page-hashes-base.jsonl")
            pages_head = read_page_ledger(here / "page-hashes-head.jsonl")
            pages = {**pages_base, **pages_head}
            not_base: tuple[str, ...] = ()
            not_head: tuple[str, ...] = ()
            not_known = False
            # Record mode rewrites the fixture; "not fetched" counts are meaningless then.
            if should_pin(b.name) and not page_record_enabled():
                try:
                    not_base, not_head = pages_not_fetched_lists(
                        load_page_fixture(), pages_base, pages_head
                    )
                    not_known = True
                except (OSError, ValueError):
                    if not any(e.code == "PAGE_ERROR" for e in errors):
                        raise
            grounding = SearchGrounding(
                read_misses(here / "search-misses.jsonl"),
                read_live(here / "search-live.jsonl"),
                empty,
                total,
                tuple(pages.items()),
                tuple(pages_base.items()),
                tuple(pages_head.items()),
                *page_counts,
                errors=errors,
                pages_not_fetched_base=not_base,
                pages_not_fetched_head=not_head,
                pages_not_fetched_known=not_known,
            )
            if keep is not None and should_pin(b.name):
                write_grounding(here / "grounding.json", grounding)
            return _with_grounding(b, row, grounding, perf_counter() - start, error=side_error)
    except _CantImport:
        raise  # the command's to report: it changes the exit code
    except Exception as exc:  # git can raise anything too
        failed = getattr(exc, "stderr", "") or str(exc)
        error = f"infra: {type(exc).__name__}: {str(failed).strip()[:200]}"
        return _error_row(b, error, perf_counter() - start)


def _bench_miss_rate(
    b: Benchmark,
    target: str,
    tmp: Path,
    saved: Path,
    base_files: Mapping[Path, str | None],
) -> MissRate:
    """Reuse the base cassette and pinned ledgers for both independent head references."""
    served = read_traces(tmp / "served-trace.json")
    references = []
    for trial in ("live-a", "live-b"):
        _put_back(base_files)
        trace_path = tmp / f"{trial}-trace.json"
        _run_side(
            b,
            "head",
            tmp / "head",
            "replay",
            target,
            str(saved),
            str(tmp / f"{trial}-drift"),
            str(tmp / f"{trial}.json"),
            f"--miss-trace={trace_path}",
            "--live",
        )
        references.append(read_traces(trace_path))
    return measure(served, references[0], references[1])


def _bench_saved(b: Benchmark, folder: Path) -> Result:
    """T162: score the runs `--keep-runs` saved in <folder>/<benchmark>/, compared as replay
    compares them. Nothing runs, so it costs nothing, whatever the row's `status`. T242: with
    each side's node names, where they were kept with the runs."""
    start = perf_counter()
    try:
        saved = read_grounding(folder / b.name / "grounding.json")
        if saved is not None and saved.errors and should_pin(b.name):
            # The ledger can outlive the cassettes if a side failed before saving them.
            return _with_grounding(b, None, saved, perf_counter() - start, recording=False)
        runs, fresh = (_load_runs(str(folder / b.name / name)) for name in _KEPT)
        base_nodes, head_nodes = (_side_nodes(folder / b.name / name) for name in _NODES)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        return _error_row(
            b, f"infra: {type(exc).__name__}: {str(exc)[:200]}", perf_counter() - start
        )
    if len(runs) != len(fresh):
        return _error_row(b, f"infra: {len(runs)} runs on base, {len(fresh)} on head", 0.0)
    drifts = [
        list(compared_run(r, f.steps, (), None, b.ignore_paths).drifts)
        for r, f in zip(runs, fresh, strict=True)
    ]
    graphs = (base_nodes, head_nodes)
    row = _labelled(b, (runs, fresh), drifts, {}, perf_counter() - start, graphs=graphs)
    misses = read_misses(folder / b.name / "search-misses.jsonl") or read_misses(
        folder / "search-misses.jsonl"
    )
    empty, total = _pin_counts(b)
    zero, pinned, unstable = _page_counts(b)
    if saved is None:
        note = "not re-checked (saved runs)" if should_pin(b.name) else "not checked"
        return _with_grounding(
            b,
            row,
            SearchGrounding(misses, 0, empty, total, (), (), (), zero, pinned, unstable),
            perf_counter() - start,
            note=note,
        )
    grounding = SearchGrounding(
        saved.misses or misses,
        saved.live_constructions,
        saved.recorded_empty or empty,
        saved.recorded_total or total,
        saved.page_hashes,
        saved.page_hashes_base,
        saved.page_hashes_head,
        saved.pages_status_0 or zero,
        saved.pages_total or pinned,
        saved.pages_unstable or unstable,
        saved.errors,
        saved.pages_not_fetched_base,
        saved.pages_not_fetched_head,
        saved.pages_not_fetched_known,
    )
    legacy_not_fetched = should_pin(b.name) and not saved.pages_not_fetched_known
    checked = _with_grounding(
        b,
        row,
        grounding,
        perf_counter() - start,
        recording=False,
        pages_not_fetched_legacy=legacy_not_fetched,
    )
    observed_pages = saved.page_hashes or saved.page_hashes_base or saved.page_hashes_head
    if observed_pages and should_pin(b.name) and not checked.invalid:
        return replace(checked, grounding="checked, VALID")
    return checked


def _labelled(
    b: Benchmark,
    sides: tuple[list[Cassette], list[Cassette]],
    drifts: list[list[Drift]],
    probes: Mapping[str, Probe],
    seconds: float,
    noise: Mapping[str, NoiseCheck] | None = None,
    graphs: tuple[Collection[str] | None, Collection[str] | None] = (None, None),
) -> Result:
    """T162: root by fingerprint and probe (`classify`); the first node to drift is kept too.

    T211: with `noise`, a changed node is root only when it drifts above its noise, and otherwise
    inconclusive: its code changed, and the check misses a shift smaller than the spread. An
    unchanged node under its noise explains its own drift, so it gets no label, and a run it was
    first to drift in needs no other cause.

    T242: `graphs`: base's and head's node names, each as that side saved them, None for one it
    didn't save."""
    _, first = _drift_kinds(sides[0], drifts)
    base, head = ({s.node: s.code for r in side for s in r.steps} for side in sides)
    checks = dict(noise or {})
    changed = {n for n in checks if base.get(n) != head.get(n)}
    judged = {n: Probe(checks[n].drifted or None, checks[n].verdict) for n in changed}
    quiet = {n for n, c in checks.items() if not c.drifted} - changed
    fresh = [r.steps for r in sides[1]]
    labels, _bad = _node_labels(
        sides[0], fresh, drifts, {**probes, **judged}, quiet=quiet, graphs=graphs
    )
    return Result(
        b.name,
        labels.root,
        labels.propagated,
        score(labels.root, b.root),
        score(labels.propagated, b.propagated),
        seconds,
        tuple(sorted(b.root)),
        tuple(sorted(b.propagated)),
        b.hard_cases,
        b.notes,
        first_drift=tuple(sorted(first)),
        inconclusive=tuple(sorted(labels.inconclusive.items())),
        noise=tuple(sorted(checks.items())),
    )


def _synthetic_agents() -> tuple[Sequence[Agent], Sequence[SharedAgent]]:
    """T121: the suite's agents live in examples/, which isn't in the wheel. T182: and the agents
    whose edits the diff can't pin to one node."""
    sys.path.insert(0, str(Path.cwd()))
    module = importlib.import_module("examples.synthetic_agents")
    agents: Sequence[Agent] = module.AGENTS
    shared: Sequence[SharedAgent] = module.SHARED_AGENTS
    return agents, shared


@fingerprint_session()  # one synthetic case, a graph pair. Not the whole bench: it edits in-process
def _shipped(case: Replayed, base_nodes: Collection[str] | None = None) -> Found:
    """T222: what `lgcov ci` says about a case: replay the edited agent, serving what it left
    alone, probe its changed nodes offline, and label as ci does (`_node_labels`). T238:
    `base_nodes`: the unedited agent's node names, as `lgcov ci` has them from the base checkout.
    T193: a base recorded with units is labelled with them."""
    runs = [case.base]
    units = any(s.units for s in case.base.steps)  # T193: as the candidate job does
    done = replay_run(case.graph, case.base, (), serve=True, units=units)
    ran = probe_steps(case.graph, runs, changed_nodes(case.graph, runs))
    probes = judge_probes(runs, ran + (probe_units(case.graph, runs) if units else ()))
    graphs = (base_nodes, set(getattr(case.graph, "nodes", {})))
    labels, _bad = _node_labels(runs, [done.steps], [list(done.drifts)], probes, graphs=graphs)
    sides = ({s.node for s in case.base.steps}, {s.node for s in done.steps})
    return Found(
        frozenset(labels.root),
        frozenset(labels.inconclusive),
        frozenset(labels.root) & (sides[0] ^ sides[1]),
    )


def _lgcov_root(case: Case) -> set[str]:
    """The rule `lgcov ci` used before T162, scored beside the shipped labels: replay the edited
    agent, serving what it left alone. The
    first node to drift, or T175: the source node of a router the edit changed."""
    done = replay_run(case.graph, case.base, (), serve=True)
    root = _run_root(case.base, list(done.drifts))
    routers = (
        {s.node: s.router for s in case.base.steps},
        {s.node: s.router for s in done.steps},
    )
    ran, drifted = [s.node for s in case.base.steps], {d.node for d in done.drifts}
    routing = explain_runs(NodeLabels((), (), {}), [root], [drifted], routers, [ran]).routing
    return set(routing) or ({root} if root else set())


def _aa_label_flip(agent: Agent) -> Callable[[str, Cassette, int], bool]:
    """T121: base-vs-base attribution for one A/A arm. True when any root/drifted label appears."""
    nodes = set(getattr(agent.graph, "nodes", {}))

    def named(arm: str, base: Cassette, seed: int) -> bool:
        noisy = agent.noisy
        graph = noisy(seed) if arm == "seeded noise" and noisy is not None else agent.graph
        case = Case(
            "aa",
            seed,
            arm,
            base,
            base,
            GroundTruth("n/a", "node_body", activated=False, regressed=False),
            graph,
            agent.name,
        )
        found = _shipped(case, nodes)
        return bool(found.root or found.inconclusive)

    return named


def _replace_held_out_section(doc: str, section: str) -> str:
    """Put a "## Held-out" section in `doc` without touching "## Synthetic"."""
    body = section.rstrip("\n") + "\n"
    found = re.search(r"^## Held-out\n(?:(?!^## ).*\n?)*", doc, re.MULTILINE)
    if found:
        rest = doc[found.end() :]
        return doc[: found.start()] + body + ("\n" + rest if rest else "")
    synthetic = re.search(r"^## Synthetic\n(?:(?!^## ).*\n?)*", doc, re.MULTILINE)
    if synthetic:
        gap = "" if doc[synthetic.end() :].startswith("\n") else "\n"
        return doc[: synthetic.end()] + gap + body + doc[synthetic.end() :]
    real = re.search(r"^## Real PRs$", doc, re.MULTILINE)
    if real:
        return doc[: real.start()] + body + "\n" + doc[real.start() :]
    return doc.rstrip("\n") + "\n\n" + body


def _bench_fill_real_prs(out: Path, results: Path, folder: Path, *, only: tuple[str, ...]) -> int:
    """T101-B: fill Real PRs metrics from JSON + yaml statuses; never runs an agent."""
    try:
        raw: object = json.loads(results.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        print(f"lgcov bench: --fill-real-prs: {results}: {exc}", file=sys.stderr)
        return EXIT_ERROR
    if not isinstance(raw, dict):
        print(f"lgcov bench: --fill-real-prs: {results}: expected a JSON object", file=sys.stderr)
        return EXIT_ERROR
    files = [f for f in sorted(folder.glob("*.yaml")) if not only or f.stem in only]
    if not files:
        print(f"lgcov bench: --fill-real-prs: no *.yaml in {folder}", file=sys.stderr)
        return EXIT_ERROR
    by_name: dict[str, dict[str, object]] = {}
    for f in files:
        try:
            yraw: object = yaml.safe_load(f.read_text(encoding="utf-8"))
            b = parse_benchmark(f.stem, yraw, f.parent)
        except (OSError, ValueError, yaml.YAMLError) as exc:
            print(f"lgcov bench: {f}: {exc}", file=sys.stderr)
            return EXIT_ERROR
        zero = {"tp": 0, "fp": 0, "fn": 0, "precision": 0.0, "recall": 0.0, "f1": 0.0}
        by_name[b.name] = {
            "name": b.name,
            "root": zero,
            "propagated": dict(zero),
            "status": b.status,
            "error": "",
            "expected_root": sorted(b.root),
            "expected_propagated": sorted(b.propagated),
        }
    scored = raw.get("benchmarks", [])
    if isinstance(scored, list):
        for row in scored:
            if not isinstance(row, Mapping):
                continue
            name = str(row.get("name", ""))
            if name not in by_name:
                continue  # leave synthetic fixtures out of Real PRs
            held = by_name[name]
            status = str(held.get("status") or "")
            expected = held.get("expected_root")
            has_root = isinstance(expected, list) and any(str(n) for n in expected)
            if status == PENDING_REVIEW or not has_root:
                continue  # empty-expected / no-labels stay pending labels
            if status == LABELS_REVIEWED and (row.get("error") or row.get("status")):
                continue  # labelled, but this JSON row is not a scored run
            merged = dict(row)
            merged.setdefault("expected_root", held.get("expected_root", []))
            if status == LABELS_REVIEWED:
                merged["status"] = ""  # reviewed + expected.root → scored
                merged["error"] = ""
            by_name[name] = merged
    section = render_real_pr_metrics({"benchmarks": list(by_name.values())})
    try:
        doc = out.read_text(encoding="utf-8") if out.exists() else "## Real PRs\n\n"
    except OSError as exc:
        print(f"lgcov bench: --fill-real-prs: {out}: {exc}", file=sys.stderr)
        return EXIT_ERROR
    out.write_text(fill_real_pr_metrics(doc, section), encoding="utf-8")
    print(section, end="")
    return 0


def _bench_synthetic(out: Path, results: Path, *, held_out: bool = False) -> int:
    """T121: offline, so it costs nothing. A report, not a gate: it exits 0 whatever the scores.
    T264: `held_out` scores only the held-out cases and writes a separate ## Held-out section."""
    try:
        agents, shared_agents = _synthetic_agents()
    except ModuleNotFoundError as exc:
        print(f"lgcov bench: --synthetic needs a repo checkout's examples/: {exc}", file=sys.stderr)
        return EXIT_ERROR
    if held_out:
        held = importlib.import_module("examples.synthetic_agents.held_out")
        cases = list(every_held_out_case(agents, held.HELD_OUT))
        shared_agents = ()
    else:
        cases = [case for agent in agents for case in every_case(agent)]
    aa = (
        []
        if held_out
        else [
            (agent.name, arm)
            for agent in agents
            for arm in aa_arms(agent, label_flip=_aa_label_flip(agent))
        ]
    )
    noise = (
        []
        if held_out
        else [(agent.name, rate) for agent in agents for rate in noise_rule_rates(agent)]
    )
    nodes = {agent.name: set(getattr(agent.graph, "nodes", {})) for agent in agents}
    # The cases stay alive in `cases`, so an id names one case.
    found = {id(case): _shipped(case, nodes[case.agent]) for case in cases}
    # T182: the same labels on edits the diff can't pin to one node, and per edit the nodes
    # whose fingerprint changed, so that replay ran them live.
    shared = [case for agent in shared_agents for case in every_shared_case(agent)]
    graphs = {agent.name: set(getattr(agent.graph, "nodes", {})) for agent in shared_agents}
    changed: dict[tuple[str, str, str], frozenset[str]] = {}
    for case in shared:
        seen = changed.get(case.edit, frozenset())
        changed[case.edit] = seen | changed_nodes(case.graph, [case.base])
    # T262: harm status from committed code-check taxonomies (never the suite outcome helper).
    # T264: also score requirement/format slices (only KPIs with that tag count as covering).
    harm_rows: list[tuple[str, dict[str, HarmStatus]]] = []
    tagged_rows: dict[str, list[tuple[str, dict[str, HarmStatus]]]] = {
        tag: [] for tag in CHECK_TAGS
    }
    for scored in cases:
        roots = sorted(found[id(scored)].root)
        rel = TAXONOMY_BY_AGENT.get(scored.agent)
        if not roots:
            statuses: dict[str, HarmStatus] = {}
        elif rel is None:
            statuses = dict.fromkeys(roots, "unmeasured")
        else:
            statuses = harm_for_roots(scored.base, scored.pr, roots, Path(rel))
        harm_rows.append((scored.truth.label, statuses))
        for tag in CHECK_TAGS:
            if not roots:
                tag_statuses: dict[str, HarmStatus] = {}
            elif rel is None:
                tag_statuses = dict.fromkeys(roots, "unmeasured")
            else:
                tag_statuses = harm_for_roots(
                    scored.base, scored.pr, roots, Path(rel), only_tag=tag
                )
            tagged_rows[tag].append((scored.truth.label, tag_statuses))
    ff, recall, unmeas = harm_rate_counts(harm_rows)
    by_tag: dict[str, HarmRates] = {}
    for tag, rows in tagged_rows.items():
        t_ff, t_recall, t_unmeas = harm_rate_counts(rows)
        by_tag[tag] = HarmRates(Rate(*t_ff), Rate(*t_recall), Rate(*t_unmeas))
    report = build_report(
        cases,
        lambda case: set(found[id(case)].root),
        aa,
        datetime.now(UTC).date().isoformat(),
        noise,
        labels=lambda case: found[id(case)],
        first_drift=_lgcov_root,
        shared=(
            None
            if held_out
            else shared_report([(c, _shipped(c, graphs[c.agent])) for c in shared], changed)
        ),
        harm=HarmRates(Rate(*ff), Rate(*recall), Rate(*unmeas), by_tag=by_tag),
    )
    section = render_section(report)
    if held_out:
        section = section.replace("## Synthetic", "## Held-out", 1)
    else:
        # Keep the opt-in held-out pointer after the suite section (T264).
        section = (
            section.rstrip("\n") + " Held-out cases (T264) are opt-in and separate: "
            "`lgcov bench --synthetic --held-out` (does not mix into the suite above).\n"
        )
    doc = out.read_text(encoding="utf-8") if out.exists() else ""
    merged = _replace_held_out_section(doc, section) if held_out else replace_section(doc, section)
    for path, text in ((out, merged), (results, report_json(report))):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    print(section, end="")
    return 0


def _bench_cmd(argv: list[str]) -> int:
    """T101a: lgcov's root / propagated labels against hand-written ones, one benchmark file
    each. A report, not a gate: it exits 0 whatever the scores. T166: it exits 2 if a side's
    graph can't be imported, after the other benchmarks have run and the report is written.
    T291: it also exits 2 after every row has finished when any pinned row is INVALID."""
    ap = argparse.ArgumentParser(prog="lgcov bench")
    ap.add_argument("dir", nargs="?", help="benchmark files (*.yaml); default docs/benchmark")
    ap.add_argument("--only", action="append", default=[], help="run this one (file name)")
    ap.add_argument("--out", default="docs/benchmark.md", help="write the table here")
    ap.add_argument("--json", help="and the numbers; default docs/benchmark-results.json")
    ap.add_argument(
        "--synthetic",
        action="store_true",
        help="T121: score the synthetic suite instead, and replace only that section of --out",
    )
    ap.add_argument(
        "--held-out",
        action="store_true",
        help="T264: with --synthetic, score only the held-out cases (not the main suite); "
        "writes a ## Held-out section and defaults --json to docs/benchmark-held-out.json",
    )
    ap.add_argument(
        "--keep-runs",
        metavar="DIR",
        help="save each side's runs in DIR/<benchmark>/{base,head}.json as each one finishes, "
        "and T242: its graph's node names in {base,head}-nodes.json",
    )
    ap.add_argument("--live", action="store_true", help="T173: head runs every node, serving none")
    ap.add_argument(
        "--miss-rate",
        action="store_true",
        help="T284: compare serving on head with two full live head runs of the same base cases",
    )
    ap.add_argument(
        "--from-runs",
        metavar="DIR",
        help="T162: score the runs --keep-runs saved in DIR instead of running the agent",
    )
    ap.add_argument(
        "--noise-repeats",
        type=int,
        default=0,
        metavar="K",
        help="T211: run a changed model node, and under --live each run's first drifted node, K "
        "more times on each side, and name drift only above base's own spread (2K calls per input)",
    )
    ap.add_argument(
        "--live-probe",
        action="store_true",
        help="T211: off by default. After labels, re-run only inconclusive nodes on recorded "
        f"inputs, N={LIVE_PROBE_N}, temperature 0 + fixed seed. Root if probe output differs "
        "from base beyond the A/A noise floor on the same inputs; propagated if probe on "
        "head-inputs matches base behaviour; still inconclusive if probe noise ≥ the drift",
    )
    ap.add_argument(
        "--fill-real-prs",
        action="store_true",
        help="T101-B: offline — fill ### Metrics from results (offline) under ## Real PRs in "
        "--out from --json (real yaml rows only; reviewed+expected.root scored, else pending); "
        "no agent runs",
    )
    args = ap.parse_args(argv)
    if args.miss_rate and (
        args.live
        or args.from_runs
        or args.noise_repeats
        or args.live_probe
        or args.synthetic
        or args.fill_real_prs
    ):
        print(
            "lgcov bench: --miss-rate runs its own served and live replays of real benchmark rows",
            file=sys.stderr,
        )
        return EXIT_ERROR
    if args.fill_real_prs:
        if (
            args.synthetic
            or args.keep_runs
            or args.live
            or args.from_runs
            or args.noise_repeats
            or args.live_probe
        ):
            print(
                "lgcov bench: --fill-real-prs is offline only: no --synthetic, --keep-runs, "
                "--live, --from-runs, --noise-repeats or --live-probe",
                file=sys.stderr,
            )
            return EXIT_ERROR
        return _bench_fill_real_prs(
            Path(args.out),
            Path(args.json or "docs/benchmark-results.json"),
            Path(args.dir or "docs/benchmark"),
            only=tuple(args.only),
        )
    if args.from_runs and (
        args.synthetic or args.keep_runs or args.live or args.noise_repeats or args.live_probe
    ):
        print(
            "lgcov bench: --from-runs runs nothing: no --synthetic, --keep-runs, --live, "
            "--noise-repeats or --live-probe",
            file=sys.stderr,
        )
        return EXIT_ERROR
    if args.held_out and not args.synthetic:
        print("lgcov bench: --held-out needs --synthetic", file=sys.stderr)
        return EXIT_ERROR
    if args.synthetic:
        if (
            args.dir
            or args.only
            or args.keep_runs
            or args.live
            or args.noise_repeats
            or args.live_probe
        ):
            print(
                "lgcov bench: --synthetic takes only --out, --json and --held-out",
                file=sys.stderr,
            )
            return EXIT_ERROR
        default_json = (
            "docs/benchmark-held-out.json" if args.held_out else "docs/benchmark-synthetic.json"
        )
        return _bench_synthetic(
            Path(args.out), Path(args.json or default_json), held_out=args.held_out
        )
    args.json = args.json or "docs/benchmark-results.json"
    folder = Path(args.dir or "docs/benchmark")
    files = [f for f in sorted(folder.glob("*.yaml")) if not args.only or f.stem in args.only]
    if not files:
        print(f"lgcov bench: no benchmark files (*.yaml) to run in {folder}", file=sys.stderr)
        return EXIT_ERROR
    benchmarks = []
    for f in files:
        try:
            raw: object = yaml.safe_load(f.read_text(encoding="utf-8"))
            benchmarks.append(parse_benchmark(f.stem, raw, f.parent))
        except (OSError, ValueError, yaml.YAMLError) as exc:
            print(f"lgcov bench: {f}: {exc}", file=sys.stderr)
            return EXIT_ERROR
    # T169: resolved here, because each side runs from its own folder.
    keep = Path(args.keep_runs).resolve() if args.keep_runs else None
    if keep is not None:
        names = [keep / b.name / f for b in benchmarks if not b.status for f in _KEPT]
        for taken in filter(Path.exists, names):
            print(
                f"lgcov bench: {taken} already holds a recorded run: "
                "choose another --keep-runs folder",
                file=sys.stderr,
            )
            return EXIT_ERROR
    results: list[Result] = []
    code = 0
    for b in benchmarks:
        try:
            if args.from_runs:
                results.append(_bench_saved(b, Path(args.from_runs)))
            else:
                one = pending_result(b) if b.status else None
                results.append(
                    one
                    or _bench_one(
                        b, keep, args.live, args.noise_repeats, args.live_probe, args.miss_rate
                    )
                )
        except _CantImport as exc:
            print(f"lgcov bench: {b.name}: {exc}", file=sys.stderr)
            results.append(_error_row(b, f"infra: {str(exc)[:200]}", 0.0))
            code = EXIT_ERROR
    saved = [f"--from-runs {args.from_runs}"] if args.from_runs else []
    command = " ".join(
        [
            "lgcov bench",
            str(folder),
            *(f"--only {n}" for n in args.only),
            *saved,
            *(["--miss-rate"] if args.miss_rate else []),
        ]
    )
    source = f"the {len(results)} benchmark file{'' if len(results) == 1 else 's'} in `{folder}`"
    md = render_markdown(results, command, datetime.now(UTC).date().isoformat(), source)
    for path, text in ((Path(args.out), md), (Path(args.json), results_json(results))):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    print(md, end="")
    if keep is not None:
        print(f"lgcov bench: runs kept in {keep}", file=sys.stderr)
    if any(r.invalid or (args.miss_rate and not r.pending and r.error) for r in results):
        return EXIT_ERROR
    return code


@dataclass(frozen=True)
class _Expected:
    outcome: Outcome
    root: str | None  # the node lgcov must blame, if any
    fail_on: FailOn
    cassette_dir: str  # relative to the fixture folder


def _expected(path: Path) -> _Expected:
    raw: object = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError("must be a mapping")
    names = {o.name: o for o in Outcome}
    outcome, root = raw.get("outcome"), raw.get("root")
    if outcome not in names:
        raise ValueError(f"outcome must be one of {sorted(names)}, got {outcome!r}")
    if root is not None and not isinstance(root, str):
        raise ValueError("root must be a node name")
    return _Expected(
        outcome=names[str(outcome)],
        root=root,
        fail_on=parse_fail_on(str(raw.get("fail_on", "root-drift"))),
        cassette_dir=str(raw.get("cassette_dir", "../cassettes")),
    )


def _lint_cmd(argv: list[str]) -> int:
    """T104: `lgcov lint`: what is wrong with the graph's shape, one line per finding, then
    "🧹 Lint: N warnings". Exit 0; --strict exits 1 on a warning (info never counts)."""
    ap = argparse.ArgumentParser(prog="lgcov lint")
    ap.add_argument(
        "target",
        nargs="?",
        help="<file.py>:<attr> (overrides graph_entrypoint), or a folder with graph.py and "
        "maybe cassettes/ and taxonomy.yaml",
    )
    ap.add_argument("--config", default=DEFAULT_CONFIG, help="lgcov.yaml (optional)")
    ap.add_argument("--cassette-dir", help="overrides cassette_dir")
    ap.add_argument("--taxonomy", help="taxonomy.yaml; overrides taxonomy_path")
    ap.add_argument("--strict", action="store_true", help="exit 1 on any warning")
    args = ap.parse_args(argv)
    folder = Path(args.target) if args.target and Path(args.target).is_dir() else None
    if folder is not None:  # a project folder, like examples/demo_agent: no lgcov.yaml
        tax = folder / "taxonomy.yaml"
        entry = f"{folder / 'graph.py'}:graph"
        cassettes = args.cassette_dir or str(folder / "cassettes")
        taxonomy = args.taxonomy or (str(tax) if tax.is_file() else None)
    else:
        overrides = {
            "graph_entrypoint": args.target,
            "cassette_dir": args.cassette_dir,
            "taxonomy_path": args.taxonomy,
        }
        try:
            cfg = load_config(args.config, overrides)
        except (OSError, ValueError) as exc:
            print(f"lgcov lint: invalid config: {exc}", file=sys.stderr)
            return EXIT_ERROR
        entry, cassettes, taxonomy = cfg.graph_entrypoint, cfg.cassette_dir, cfg.taxonomy_path
    try:
        # Exception: importing user graph code can raise anything.
        graph = _load_graph(entry)
        kpi_nodes = {s.node for s in load_taxonomy(taxonomy).kpi_specs} if taxonomy else None
    except Exception as exc:
        return _harness_error("lgcov lint", "cannot load the graph or the taxonomy", exc)
    baseline, hit = Path(cassettes) / "baseline.json", None
    if baseline.is_file():
        try:
            hit = {s.node for run in _load_runs(str(baseline)) for s in run.steps}
        except (OSError, ValueError, KeyError, TypeError) as exc:
            return _harness_error("lgcov lint", "cannot read baseline", exc)
    else:
        print(f"No {baseline}: never-hit check skipped.")
    found = lint(snapshot_from_compiled(graph), routers_of(graph), hit, kpi_nodes)
    print("\n".join([*(f.line() for f in found), summary(found)]))
    return 1 if args.strict and any(f.severity == "warn" for f in found) else 0


def _decompose_cmd(argv: list[str]) -> int:
    """One row per node: facts, decides, today's checks. Exit 0 on success."""
    ap = argparse.ArgumentParser(prog="lgcov decompose")
    ap.add_argument("target", nargs="?", help="<file.py>:<attr> or folder with graph.py")
    ap.add_argument("--config", default=DEFAULT_CONFIG, help="lgcov.yaml (optional)")
    ap.add_argument("--cassette-dir", help="overrides cassette_dir")
    ap.add_argument("--taxonomy", help="taxonomy.yaml; overrides taxonomy_path")
    args = ap.parse_args(argv)
    folder = Path(args.target) if args.target and Path(args.target).is_dir() else None
    if folder is not None:
        tax = folder / "taxonomy.yaml"
        entry = f"{folder / 'graph.py'}:graph"
        cassettes = args.cassette_dir or str(folder / "cassettes")
        taxonomy = args.taxonomy or (str(tax) if tax.is_file() else None)
    else:
        try:
            o = {
                "graph_entrypoint": args.target,
                "cassette_dir": args.cassette_dir,
                "taxonomy_path": args.taxonomy,
            }
            cfg = load_config(args.config, o)
        except (OSError, ValueError) as exc:
            print(f"lgcov decompose: invalid config: {exc}", file=sys.stderr)
            return EXIT_ERROR
        entry, cassettes, taxonomy = cfg.graph_entrypoint, cfg.cassette_dir, cfg.taxonomy_path
    try:
        graph = _load_graph(entry)
        specs = load_taxonomy(taxonomy).kpi_specs if taxonomy else None
    except Exception as exc:
        return _harness_error("lgcov decompose", "cannot load the graph or the taxonomy", exc)
    baseline, runs = Path(cassettes) / "baseline.json", None
    if baseline.is_file():
        try:
            runs = _load_runs(str(baseline))
        except (OSError, ValueError, KeyError, TypeError) as exc:
            return _harness_error("lgcov decompose", "cannot read baseline", exc)
    rows = decompose(
        snapshot_from_compiled(graph),
        graph_routers(graph),
        node_tools(graph),
        graph_shape(graph),
        runs,
        specs,
        chat_parts(graph)[1],
    )
    print(render(rows, specs), end="")
    if runs is None:
        print(f"No {baseline}: writes and recorded decides skipped.")
    return 0


def _selfcheck_cmd(argv: list[str]) -> int:
    """T074: run the harness on fixtures whose outcome is known; a mismatch is a lgcov bug."""
    ap = argparse.ArgumentParser(prog="lgcov selfcheck")
    ap.add_argument("--dir", default="tests/fixtures/selfcheck", help="fixture folders")
    args = ap.parse_args(argv)
    fixtures = sorted(p.parent for p in Path(args.dir).glob("*/expected.yaml"))
    if not fixtures:
        print(f"lgcov selfcheck: no fixtures (*/expected.yaml) under {args.dir}", file=sys.stderr)
        return EXIT_ERROR
    rows, all_ok = [], True
    for fixture in fixtures:
        try:
            want = _expected(fixture / "expected.yaml")
        except (OSError, ValueError) as exc:
            print(f"lgcov selfcheck: {fixture.name}/expected.yaml: {exc}", file=sys.stderr)
            return EXIT_ERROR
        # The same path the GitHub Action takes (`lgcov ci`), on this fixture alone.
        result = _ci_result(
            argparse.Namespace(
                fail_on=want.fail_on,
                harness_error=None,
                graph=f"{fixture / 'graph.py'}:graph",
                cassette_dir=str(fixture / want.cassette_dir),
                config=str(fixture / "lgcov.yaml"),  # usually absent: defaults
                taxonomy=None,
                base_dir=None,
                live=False,
                coverage_out=None,
                coverage_baseline=None,
                commit="",
                max_calls=200,
                fail_on_inconclusive=False,
                on_divergence="flag",
                budget_seconds=None,
                tier=None,
                nightly_url=None,
                bands="calibration/bands.json",
                policy_dir=None,
                candidate_in=None,
            )
        )
        actual = Outcome(result.action.exit_code)
        ok = actual == want.outcome and (want.root is None or want.root in result.root_drift)
        all_ok = all_ok and ok
        expected = want.outcome.name + (f" @ {want.root}" if want.root else "")
        root = ", ".join(result.root_drift) or "—"
        rows.append(
            f"| {fixture.name} | {expected} | {actual.name} | {root} | {'✓' if ok else '✗'} |"
        )
    print(
        "\n".join(["| fixture | expected | actual | root | ok |", "|---|---|---|---|---|", *rows])
    )
    return 0 if all_ok else 1


def _round_ledger(path: Path) -> str:
    """The exposure ledger next to a round file; '' before its first row."""
    ledger = path.with_name("exposure.jsonl")
    return ledger.read_text(encoding="utf-8") if ledger.exists() else ""


def _append_ledger(path: Path, lines: str) -> None:
    with path.with_name("exposure.jsonl").open("a", encoding="utf-8") as ledger:
        ledger.write(lines)


def _round_lock(path: Path, now: str) -> int:
    """T119: refuses tracked changes anywhere and untracked files in the round's folder; an
    untracked file elsewhere only gets a warning, since it can't change what the round locks."""
    round_ = parse_round(path.read_text(encoding="utf-8"))
    rows = parse_ledger(_round_ledger(path))
    folder = str(path.resolve().parent)
    if _head(folder) is None:
        raise ValueError(f"{folder} isn't a git checkout with a commit, so nothing can be locked")
    status = _git_out(folder, "status", "--porcelain", "-z", "--untracked-files=all")
    tree = tree_state(status, _git_out(folder, "rev-parse", "--show-prefix").strip())
    if tree.tracked_changes:
        raise ValueError(f"uncommitted changes: {', '.join(tree.tracked_changes)}")
    if tree.untracked_in_folder:
        raise ValueError(f"untracked in the round's folder: {', '.join(tree.untracked_in_folder)}")
    if tree.untracked_elsewhere:
        print(
            f"warning: untracked, outside the round: {', '.join(tree.untracked_elsewhere)}",
            file=sys.stderr,
        )
    locked, lock_rows = lock_round(round_, rows, now)
    _append_ledger(path, ledger_lines(lock_rows))
    path.write_text(round_to_yaml(locked), encoding="utf-8")
    print(f"Locked round {locked.id}. Commit {path.name} and exposure.jsonl.")
    return 0


def _round_check(path: Path, run_id: str | None, now: str) -> int:
    round_ = parse_round(path.read_text(encoding="utf-8"))
    problems = check_round(round_, parse_ledger(_round_ledger(path)))
    for problem in problems:
        print(f"lgcov round check: {problem}", file=sys.stderr)
    if problems:
        return EXIT_ERROR
    if run_id:
        _append_ledger(path, ledger_lines(exposures(round_, run_id, now)))
    print(f"Round {round_.id} is clean.")
    return 0


def _round_cmd(argv: list[str]) -> int:
    """T119: a benchmark round: init writes a template, lock freezes it, check verifies it."""
    ap = argparse.ArgumentParser(
        prog="lgcov round",
        description="A benchmark round (for `lgcov bench`), not a gate round: "
        "docs/benchmark-rounds.md.",
        epilog="Naming: 'round' means two things. This command is a benchmark round "
        "(init/lock/check + exposure.jsonl). A gate round is lgcov round new + lgcov guard "
        "(root lgcov-round.yaml + exposure.json); see docs/round.md.",
    )
    verbs = ap.add_subparsers(dest="verb", required=True)
    init = verbs.add_parser("init", help="write an unfrozen round to fill in")
    init.add_argument("--id", required=True, help="the round's id, unique in its ledger")
    lock = verbs.add_parser("lock", help="freeze the round and record its SHAs in the ledger")
    check = verbs.add_parser("check", help="exit 2 on a moved SHA or a re-exposed case")
    check.add_argument("--record", metavar="RUN_ID", help="after a clean check, record this run")
    for verb in (init, lock, check):
        verb.add_argument("path", help="the round file; exposure.jsonl sits next to it")
    args = ap.parse_args(argv)
    path, now = Path(args.path), datetime.now(UTC).isoformat(timespec="seconds")
    try:
        if args.verb == "lock":
            return _round_lock(path, now)
        if args.verb == "check":
            return _round_check(path, args.record, now)
        if path.exists():
            raise ValueError(f"{path} already exists")
        path.write_text(round_to_yaml(new_round(args.id, now)), encoding="utf-8")
        print(f"Wrote {path}. Fill in its candidates and cases, commit, then lock it.")
        return 0
    except (OSError, ValueError) as exc:
        print(f"lgcov round {args.verb}: {exc}", file=sys.stderr)
        return EXIT_ERROR


def _command(argv: list[str]) -> int | None:
    """Run the lgcov command argv names and return its exit code; None if it names none."""
    if argv[:1] == ["--version"]:
        print(f"lgcov {version('lgcov')}")
        return 0
    if argv[:2] == ["taxonomy", "draft"]:
        return _taxonomy_draft(argv[2:])
    if argv[:2] == ["taxonomy", "approve"]:
        return _taxonomy_approve(argv[2:])
    if argv[:1] == ["taxonomy"]:
        return _taxonomy_check(argv[1:])
    if argv[:1] == ["replay"]:
        return _replay(argv[1:])
    if argv[:1] == ["snapshot"]:
        return _snapshot(argv[1:])
    if argv[:1] == ["selfcheck"]:
        return _selfcheck_cmd(argv[1:])
    if argv[:1] == ["lint"]:
        return _lint_cmd(argv[1:])
    if argv[:1] == ["decompose"]:
        return _decompose_cmd(argv[1:])
    if argv[:1] == ["judge"]:
        return _judge_cmd(argv[1:])
    if argv[:1] == ["calibrate"]:
        return _calibrate_cmd(argv[1:])
    if argv[:1] == ["review"]:
        return _review_cmd(argv[1:])
    if argv[:2] == ["change-record", "export"]:
        return _change_record_export_cmd(argv[2:])
    if argv[:1] == ["change-record"]:
        print("lgcov change-record: takes export", file=sys.stderr)
        return EXIT_ERROR
    if argv[:2] == ["round", "new"]:  # a gate round; every other `round` is a benchmark round
        return _round_new_cmd(argv[2:])
    if argv == ["round"]:
        print(
            "lgcov round: 'round' means two things — init/lock/check = benchmark round "
            "(docs/benchmark-rounds.md); new = gate round (lgcov round new, docs/round.md)",
            file=sys.stderr,
        )
        return EXIT_ERROR
    if argv[:1] == ["round"]:
        return _round_cmd(argv[1:])
    if argv[:1] == ["bench"]:
        return _bench_cmd(argv[1:])
    if argv[:1] == ["metrics"]:
        return _metrics_cmd(argv[1:])
    if argv[:1] == ["path-cost"]:
        return _path_cost_cmd(argv[1:])
    if argv[:2] == ["audit", "sample"]:
        return _audit_sample_cmd(argv[2:])
    if argv[:1] == ["audit"]:
        print("lgcov audit: takes sample (lgcov audit sample)", file=sys.stderr)
        return EXIT_ERROR
    if argv[:1] == ["coverage"]:
        return _coverage_cmd(argv[1:])
    if argv[:1] == ["ci"]:
        return _ci(argv[1:])
    if argv[:1] == ["verify-result"]:
        return _verify_result_cmd(argv[1:])
    if argv[:1] == ["record"]:
        return _record(argv[1:])
    if argv[:2] == ["import", "langsmith"]:
        return _import_langsmith(argv[2:])
    if argv[:1] == ["import"]:
        print(
            "lgcov import: the one source is langsmith "
            "(lgcov import langsmith --dataset X | --traces | --replay PATH)",
            file=sys.stderr,
        )
        return EXIT_ERROR
    if argv[:2] == ["cassette", "record-stale"]:
        return _cassette_record_stale(argv[2:])
    if argv[:1] == ["cassette"]:
        return _cassette_accept(argv[1:])
    if argv[:1] == ["guard"]:
        return _guard_cmd(argv[1:])
    if argv[:1] == ["propose"]:
        return _propose_cmd(argv[1:])
    if argv[:2] == ["pools", "check"]:
        return _pools_check_cmd(argv[2:])
    if argv[:1] == ["pools"]:
        print(
            "lgcov pools: takes check (lgcov pools check)",
            file=sys.stderr,
        )
        return EXIT_ERROR
    return None


def _audit_sample_cmd(argv: list[str]) -> int:
    """T138: diagnostic or representative audit draw. No auto-label, no LLM."""
    ap = argparse.ArgumentParser(prog="lgcov audit sample")
    ap.add_argument(
        "--mode",
        choices=("diagnostic", "representative"),
        required=True,
        help="diagnostic prefers controls/disagreements/abstentions; representative is random",
    )
    ap.add_argument("--n", type=int, required=True, help="how many case ids to draw")
    ap.add_argument("--seed", type=int, default=0, help="RNG seed; same seed → same draw")
    ap.add_argument("--labels", required=True, help="calibration labels CSV")
    ap.add_argument(
        "--controls",
        default="",
        help="comma-separated control case ids (T123)",
    )
    ap.add_argument(
        "--abstained",
        default="",
        help="comma-separated case ids the judge abstained on",
    )
    ap.add_argument(
        "--lineage",
        default=DEFAULT_LINEAGE,
        help="lineage.json; required with --write-lineage",
    )
    ap.add_argument(
        "--write-lineage",
        action="store_true",
        help="stamp representative draws onto lineage (refused for diagnostic)",
    )
    args = ap.parse_args(argv)
    if args.n < 0:
        print("lgcov audit sample: --n must be >= 0", file=sys.stderr)
        return EXIT_ERROR
    try:
        rows = read_labels(Path(args.labels).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        print(f"lgcov audit sample: {exc}", file=sys.stderr)
        return EXIT_ERROR
    controls = frozenset(x for x in args.controls.split(",") if x)
    abstained = frozenset(x for x in args.abstained.split(",") if x)
    plan = classify_rows(rows, control_ids=controls, abstained_ids=abstained)
    print(format_class_counts(plan.counts))
    if args.mode == "diagnostic":
        if args.write_lineage:
            print(
                "lgcov audit sample: --write-lineage is for representative draws only",
                file=sys.stderr,
            )
            return EXIT_ERROR
        drawn = diagnostic_sample(plan.candidates, args.n, args.seed)
    else:
        drawn = representative_sample(plan.candidates, args.n, args.seed)
        if args.write_lineage:
            lineage_path = Path(args.lineage)
            try:
                lineage = (
                    parse_lineage(lineage_path.read_text(encoding="utf-8"))
                    if lineage_path.is_file()
                    else {}
                )
                updated = record_representative_draw(lineage, drawn)
                _write_atomic(lineage_path, lineage_to_json(updated))
            except (OSError, ValueError) as exc:
                print(f"lgcov audit sample: {exc}", file=sys.stderr)
                return EXIT_ERROR
            print(f"Wrote audit_draw on {len(drawn.case_ids)} case(s) in {lineage_path}.")
    print(f"mode: {drawn.mode}  seed: {drawn.seed}  n: {len(drawn.case_ids)}")
    for case_id in drawn.case_ids:
        print(case_id)
    return 0


def _pools_check_cmd(argv: list[str]) -> int:
    """T124: exit 2 unless optimiser and gate pools are clean (ids, judge fit, near-exact text)."""
    ap = argparse.ArgumentParser(prog="lgcov pools check")
    ap.add_argument("--optimiser", default=DEFAULT_OPTIMISER, help="optimiser case pool folder")
    ap.add_argument("--gate", default=DEFAULT_GATE, help="gate case pool folder")
    ap.add_argument(
        "--lineage",
        default=DEFAULT_LINEAGE,
        help="pool membership and judges_fitted (not candidates_seen)",
    )
    ap.add_argument(
        "--round",
        default=DEFAULT_ROUND,
        help="locked gate round on the base: its judge is the current judge",
    )
    ap.add_argument(
        "--policy-dir",
        help="checkout of the PR's base: lineage and round are read from here when set",
    )
    args = ap.parse_args(argv)
    root = Path(args.policy_dir) if args.policy_dir else Path(".")
    lineage_path = root / args.lineage if args.policy_dir else Path(args.lineage)
    round_path = root / args.round if args.policy_dir else Path(args.round)
    try:
        cases = load_cases(Path(args.optimiser), Path(args.gate))
        lineage = (
            parse_lineage(lineage_path.read_text(encoding="utf-8"))
            if lineage_path.is_file()
            else {}
        )
        judge = (
            current_judge_from_round(round_path.read_text(encoding="utf-8"))
            if round_path.is_file()
            else None
        )
    except (OSError, ValueError) as exc:
        print(f"lgcov pools check: {exc}", file=sys.stderr)
        return EXIT_ERROR
    problems = [
        *lineage_pool_mismatches(cases, lineage),
        *check_pools(cases, lineage, judge),
    ]
    if problems:
        print("lgcov pools check: pools are not independent:", file=sys.stderr)
        print("\n".join(f"- {p}" for p in problems), file=sys.stderr)
        return EXIT_ERROR
    print(f"Pools are clean: {len(cases)} case(s).")
    return 0


def _graph_diff(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(prog="graph-diff")
    ap.add_argument("old")
    ap.add_argument("new")
    args = ap.parse_args(argv)
    for p in (args.old, args.new):
        if not Path(p).is_file():
            print(f"graph-diff: file not found: {p}", file=sys.stderr)
            return EXIT_ERROR
    try:
        old, new = _load(args.old), _load(args.new)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(f"graph-diff: cannot read snapshot: {exc}", file=sys.stderr)
        return EXIT_ERROR
    diff = diff_graphs(old, new)
    print("\n".join(_graph_diff_lines(diff)))
    return 0 if diff.is_empty else 1


def main(argv: list[str] | None = None) -> int:
    """The `graph-diff` script: an lgcov command, else the diff of two graph snapshots."""
    argv = sys.argv[1:] if argv is None else argv
    code = _command(argv)
    return _graph_diff(argv) if code is None else code


_LGCOV_HELP = """\
usage: lgcov [-h] [--version] COMMAND ...

Catch silent regressions in LangGraph agents on every PR.

commands:
  record            record a baseline: one cassette run per input in --inputs
  replay            replay the baseline and report root and propagated drift
  cassette accept   re-baseline drifted nodes (--nodes A,B or --all-drifted)
  cassette record-stale  re-record, list stale fields; write only with --write
  ci                what the GitHub Action runs: replay, gates and the PR report
  verify-result     check a result from `lgcov ci` before its verdict is posted
  snapshot          print the graph's nodes and edges as a JSON snapshot
  coverage          coverage of the recorded runs, and its trend against main
  lint              check the graph's shape before anything runs
  decompose         one row per node: facts, decides, and today's checks
  judge             run the taxonomy's judges k times per case
  calibrate         compare each judge with human labels and set its band
  review override   override a judge's verdict on one case
  review approve    bind adoption approval to base/candidate SHAs + hashes (T155)
  review reject     put cassette_dir back to the base's, undoing an accept
  change-record export  write JSON+markdown evidence for a PR (T129)
  review fetch      read a review comment's command and its data (docs/review.md)
  review apply      run a fetched review command on the fetched files, with no token
  review commit     commit what review apply changed and reply on the PR
  taxonomy check    validate a taxonomy and print its KPIs
  taxonomy draft    draft failure modes and KPIs from traces, each pending review
  taxonomy approve  approve one drafted entry
  import langsmith  turn LangSmith dataset examples, --traces, or --replay into lgcov cases
  round init        write an unfrozen benchmark round to fill in (not a gate round)
  round lock        freeze a benchmark round and record its SHAs
  round check       exit 2 if a locked SHA moved or a case was already exposed
  round new         lock a gate round: its cases, judge, margins and candidates
  guard             exit 2 if the gate round moved or this commit isn't locked in it
  propose           gate a proposal (--ref SHA, or --node ID --prompt FILE)
  pools check       exit 2 if optimiser and gate pools overlap or leak judge fit
  audit sample      diagnostic or representative audit draw (T138)
  bench             score the root / propagated labels against hand-written ones
  metrics summary   summarize per-PR records: overridden blocks, label burden, cost, time
  path-cost         paired HEAD vs BASE steps and recorded cost per taxonomy slice
  selfcheck         run the harness on fixtures whose outcome is known

options:
  -h, --help        show this help and exit
  --version         print lgcov's version and exit

lgcov COMMAND --help shows a command's options.
graph-diff OLD NEW prints the node and edge changes between two graph snapshots."""


def lgcov_main(argv: list[str] | None = None) -> int:
    """The `lgcov` script: lgcov's commands, its own help for -h, --help and no command,
    and an error for anything else. `graph-diff` runs `main`, which diffs two snapshots."""
    argv = sys.argv[1:] if argv is None else argv
    asked = argv[:1] in (["-h"], ["--help"])
    if not argv or asked:
        print(_LGCOV_HELP, file=sys.stdout if asked else sys.stderr)
        return 0 if asked else EXIT_ERROR
    code = _command(argv)
    if code is None:
        print(
            f"lgcov: unknown command {argv[0]!r} (lgcov --help lists the commands)",
            file=sys.stderr,
        )
        return EXIT_ERROR
    return code


if __name__ == "__main__":
    raise SystemExit(main())
