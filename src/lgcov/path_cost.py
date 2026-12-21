"""T327: paired HEAD vs BASE path cost per taxonomy slice (KPI failure_mode).

A step is a recorded unit, including a tool unit. Convergence of a run is
(shortest passing step count of the same case and side) / (this run's steps).
Latency is the sum of durations saved at record time. Served replay
Call.seconds are ignored. Tokens and dollars stay unknown when the recording
has no count or no price. Nearest-rank p50/p95 follows T156. Missing spend is
not $0. Steps-vs-ms correlation is association only, not a cause.
"""

from __future__ import annotations

import json
import math
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass

from lgcov.attribution import NodeLabels
from lgcov.cassette import Call, Cassette, Step, with_units
from lgcov.code_judges import CONTENT_CHECK_TYPES, check_in_scope, code_judge
from lgcov.judges import JudgeInfraError
from lgcov.messages import plain, run_tools, tools_for_node
from lgcov.taxonomy import KPISpec

LATENCY_RECORDED = "recorded node durations"
LATENCY_UNAVAILABLE = "unavailable (cassette has no durations)"


@dataclass(frozen=True)
class PathRun:
    case: str
    slice: str
    steps: tuple[str, ...]
    passed: bool | None  # None: incomplete / not checked
    infra: bool = False
    duration_s: float | None = None
    tokens: int | None = None
    spend_usd: float | None = None  # None: not known, which isn't $0
    labels: NodeLabels | None = None


@dataclass(frozen=True)
class SliceCost:
    slice: str
    n: int
    base_steps: float | None
    head_steps: float | None
    delta_steps: float | None
    base_convergence: float | None
    head_convergence: float | None
    base_pass_rate: float | None
    head_pass_rate: float | None
    base_p50_ms: float | None
    head_p50_ms: float | None
    base_p95_ms: float | None
    head_p95_ms: float | None
    delta_ms: float | None
    tokens: float | None
    delta_tokens: float | None
    spend_usd: float | None
    delta_usd: float | None
    extra_nodes: tuple[str, ...]
    head_best_steps: int | None
    head_shortest_passing: int | None
    correlation: float | None
    correlation_n: int


@dataclass(frozen=True)
class PathCostReport:
    slices: tuple[SliceCost, ...]
    latency_source: str
    excluded_infra: int
    excluded_incomplete: int
    excluded_one_sided: int


def flatten_units(steps: Sequence[Step]) -> list[Step]:
    """Recorded units in finish order, including tool units."""
    return with_units(steps)


def step_names(steps: Sequence[Step]) -> tuple[str, ...]:
    return tuple(s.node for s in flatten_units(steps))


def latency_of(
    steps: Sequence[Step], calls: Sequence[Call] | None = None
) -> tuple[float | None, str]:
    """Sum of recorded step durations. `calls` is ignored: served hits log ~0 ms."""
    del calls  # T089 live budget uses Call.seconds; T327 never does
    found = [s.duration for s in flatten_units(steps) if s.duration is not None]
    if not found:
        return None, LATENCY_UNAVAILABLE
    return sum(found), LATENCY_RECORDED


def case_id(cassette: Cassette) -> str:
    return json.dumps(cassette.inputs, sort_keys=True, default=str)


def path_run_from_cassette(
    cassette: Cassette,
    slice_: str,
    *,
    passed: bool | None = None,
    infra: bool = False,
    labels: NodeLabels | None = None,
    spend_usd: float | None = None,
) -> PathRun:
    seconds, _source = latency_of(cassette.steps)
    return PathRun(
        case=case_id(cassette),
        slice=slice_,
        steps=step_names(cassette.steps),
        passed=passed,
        infra=infra,
        duration_s=seconds,
        tokens=tokens_of(cassette.steps),
        spend_usd=spend_usd,
        labels=labels,
    )


_NODE_SCOPED_TOOLS = frozenset({"tool_called", "tool_not_called"})


def _code_case(cassette: Cassette, spec: KPISpec) -> dict[str, object] | None:
    """The node_output a code check reads, built from the recording. None: unmeasured."""
    units = with_units(cassette.steps)
    kind = str((spec.check or {}).get("type", ""))
    if kind in _NODE_SCOPED_TOOLS:
        scoped = tools_for_node([(s.node, s.output) for s in units], spec.node)
        if scoped is None:
            return None
        tools = scoped
    else:
        tools = run_tools([s.output for s in cassette.steps])
    node_out: dict[str, object] = {"trace": {"nodes": [s.node for s in units], "tools": tools}}
    if kind not in CONTENT_CHECK_TYPES:
        return node_out
    if spec.node == "final":
        step = cassette.steps[-1] if cassette.steps else None
    else:
        step = next((s for s in units if s.node == spec.node), None)
        if step is None:
            step = next((s for s in cassette.steps if s.node == spec.node), None)
    if step is None:
        return None
    output = step.output if isinstance(step.output, dict) else {"output": step.output}
    held = plain(output)
    if isinstance(held, dict):
        node_out.update(held)
    return node_out


def recorded_pass(cassette: Cassette, specs: Sequence[KPISpec]) -> bool | None:
    """Pass/fail from code checks on this recording. None: unknown, never treated as a pass.

    A cassette stores no verdict. Only `judge: code` KPIs can be judged offline.
    Any other judge, a skipped check, or no taxonomy leaves the run unknown.
    A failed code check is a fail even if another KPI could not be judged.
    """
    if not specs:
        return None
    unknown = False
    for spec in specs:
        if spec.judge != "code" or spec.check is None:
            unknown = True
            continue
        if not check_in_scope(spec.check, cassette.inputs):
            unknown = True
            continue
        case = _code_case(cassette, spec)
        if case is None:
            unknown = True
            continue
        try:
            verdict = code_judge(spec.to_kpi(), spec.check).judge(dict(cassette.inputs), case)
        except (JudgeInfraError, ValueError):
            unknown = True
            continue
        if verdict.label != "pass":
            return False
    return None if unknown else True


def tokens_of(steps: Sequence[Step]) -> int | None:
    found = [s.tokens for s in flatten_units(steps) if s.tokens is not None]
    return sum(found) if found else None


def _nearest_rank(values: Sequence[float], percent: int) -> float | None:
    """T156: a value that was recorded, also for one record; None for none."""
    if not values:
        return None
    return sorted(values)[math.ceil(percent * len(values) / 100) - 1]


def _mean(values: Sequence[float]) -> float | None:
    return sum(values) / len(values) if values else None


def _delta_mean(head: Sequence[float], base: Sequence[float]) -> float | None:
    h, b = _mean(head), _mean(base)
    if h is None or b is None:
        return None
    return h - b


def _pearson(xs: Sequence[float], ys: Sequence[float]) -> float | None:
    n = len(xs)
    if n < 2 or n != len(ys):
        return None
    mx, my = sum(xs) / n, sum(ys) / n
    num = sum((x - mx) * (y - my) for x, y in zip(xs, ys, strict=True))
    dx = math.sqrt(sum((x - mx) ** 2 for x in xs))
    dy = math.sqrt(sum((y - my) ** 2 for y in ys))
    if dx == 0.0 or dy == 0.0:
        return None
    return num / (dx * dy)


def _label_of(name: str, labels: NodeLabels | None) -> str:
    if labels is None:
        return "no drift label"
    if name in labels.root:
        return "root"
    if name in labels.propagated:
        return "propagated"
    if name in labels.inconclusive:
        return "inconclusive"
    parent = name.split(".")[0]
    if parent != name:
        return _label_of(parent, labels)
    return "no drift label"


def _included(run: PathRun) -> bool:
    return not run.infra and run.passed is not None


def _by_case(runs: Sequence[PathRun]) -> dict[str, list[PathRun]]:
    grouped: dict[str, list[PathRun]] = defaultdict(list)
    for run in runs:
        grouped[run.case].append(run)
    return grouped


def _shortest_passing(runs: Sequence[PathRun]) -> int | None:
    passing = [len(r.steps) for r in runs if r.passed is True]
    return min(passing) if passing else None


def _convergence(runs: Sequence[PathRun]) -> float | None:
    shortest = _shortest_passing(runs)
    if shortest is None:
        return None
    ratios = [shortest / len(r.steps) for r in runs if r.steps]
    return _mean(ratios)


def _pass_rate(runs: Sequence[PathRun]) -> float | None:
    if not runs:
        return None
    return sum(r.passed is True for r in runs) / len(runs)


def _ms(runs: Sequence[PathRun]) -> list[float]:
    return [r.duration_s * 1000 for r in runs if r.duration_s is not None]


def _known_tokens(runs: Sequence[PathRun]) -> list[int]:
    return [r.tokens for r in runs if r.tokens is not None]


def _known_spend(runs: Sequence[PathRun]) -> list[float]:
    return [r.spend_usd for r in runs if r.spend_usd is not None]


def _extra_nodes(base: Sequence[PathRun], head: Sequence[PathRun]) -> tuple[str, ...]:
    base_counts: dict[str, int] = defaultdict(int)
    head_counts: dict[str, int] = defaultdict(int)
    labels = next((r.labels for r in head if r.labels is not None), None)
    if labels is None:
        labels = next((r.labels for r in base if r.labels is not None), None)
    for run in base:
        seen: dict[str, int] = defaultdict(int)
        for name in run.steps:
            seen[name] += 1
        for name, n in seen.items():
            base_counts[name] = max(base_counts[name], n)
    for run in head:
        seen = defaultdict(int)
        for name in run.steps:
            seen[name] += 1
        for name, n in seen.items():
            head_counts[name] = max(head_counts[name], n)
    extra = [
        f"{name} ({_label_of(name, labels)})"
        for name in sorted(head_counts)
        if head_counts[name] > base_counts.get(name, 0)
    ]
    return tuple(extra)


def compare_path_cost(base: Sequence[PathRun], head: Sequence[PathRun]) -> PathCostReport:
    """Pair by case. Drop infra, incomplete, and one-sided cases; count each."""
    infra_cases = {r.case for r in (*base, *head) if r.infra}
    incomplete_cases = {
        r.case for r in (*base, *head) if not r.infra and r.passed is None
    } - infra_cases
    base_ok = [r for r in base if _included(r) and r.case not in infra_cases | incomplete_cases]
    head_ok = [r for r in head if _included(r) and r.case not in infra_cases | incomplete_cases]
    base_cases = {r.case for r in base_ok}
    head_cases = {r.case for r in head_ok}
    paired = base_cases & head_cases
    one_sided = (base_cases | head_cases) - paired
    # A case that appears only as infra/incomplete is already counted there.
    raw_base = {r.case for r in base}
    raw_head = {r.case for r in head}
    one_sided |= (raw_base ^ raw_head) - infra_cases - incomplete_cases

    slices = sorted({r.slice for r in (*base_ok, *head_ok) if r.case in paired})
    rows: list[SliceCost] = []
    sources: set[str] = set()
    for slice_ in slices:
        b_runs = [r for r in base_ok if r.case in paired and r.slice == slice_]
        h_runs = [r for r in head_ok if r.case in paired and r.slice == slice_]
        b_by, h_by = _by_case(b_runs), _by_case(h_runs)
        cases = sorted(set(b_by) & set(h_by))
        if not cases:
            continue
        b_conv = [_convergence(b_by[c]) for c in cases]
        h_conv = [_convergence(h_by[c]) for c in cases]
        b_steps = [_mean([float(len(r.steps)) for r in b_by[c]]) or 0.0 for c in cases]
        h_steps = [_mean([float(len(r.steps)) for r in h_by[c]]) or 0.0 for c in cases]
        b_ms = _ms(b_runs)
        h_ms = _ms(h_runs)
        if b_ms or h_ms:
            sources.add(LATENCY_RECORDED)
        else:
            sources.add(LATENCY_UNAVAILABLE)
        b_tok, h_tok = _known_tokens(b_runs), _known_tokens(h_runs)
        b_usd, h_usd = _known_spend(b_runs), _known_spend(h_runs)
        corr_x = [float(len(r.steps)) for r in (*b_runs, *h_runs) if r.duration_s is not None]
        corr_y = [r.duration_s * 1000 for r in (*b_runs, *h_runs) if r.duration_s is not None]
        head_passing = _shortest_passing(h_runs)
        rows.append(
            SliceCost(
                slice=slice_,
                n=len(cases),
                base_steps=_mean(b_steps),
                head_steps=_mean(h_steps),
                delta_steps=(_mean(h_steps) or 0) - (_mean(b_steps) or 0) if cases else None,
                base_convergence=_mean([c for c in b_conv if c is not None]),
                head_convergence=_mean([c for c in h_conv if c is not None]),
                base_pass_rate=_pass_rate(b_runs),
                head_pass_rate=_pass_rate(h_runs),
                base_p50_ms=_nearest_rank(b_ms, 50),
                head_p50_ms=_nearest_rank(h_ms, 50),
                base_p95_ms=_nearest_rank(b_ms, 95),
                head_p95_ms=_nearest_rank(h_ms, 95),
                delta_ms=_delta_mean(h_ms, b_ms),
                tokens=_mean([float(t) for t in (*b_tok, *h_tok)]) if b_tok or h_tok else None,
                delta_tokens=_delta_mean([float(t) for t in h_tok], [float(t) for t in b_tok]),
                spend_usd=_mean((*b_usd, *h_usd)) if b_usd or h_usd else None,
                delta_usd=_delta_mean(h_usd, b_usd),
                extra_nodes=_extra_nodes(b_runs, h_runs),
                head_best_steps=head_passing,
                head_shortest_passing=head_passing,
                correlation=_pearson(corr_x, corr_y),
                correlation_n=len(corr_x),
            )
        )
    source = LATENCY_RECORDED if sources == {LATENCY_RECORDED} else LATENCY_UNAVAILABLE
    if LATENCY_RECORDED in sources and LATENCY_UNAVAILABLE in sources:
        source = LATENCY_UNAVAILABLE
    return PathCostReport(
        slices=tuple(rows),
        latency_source=source,
        excluded_infra=len(infra_cases),
        excluded_incomplete=len(incomplete_cases),
        excluded_one_sided=len(one_sided),
    )


def _num(value: float | None, digits: int = 0) -> str:
    if value is None:
        return "n/a"
    if digits == 0:
        return str(int(round(value))) if abs(value - round(value)) < 1e-9 else f"{value:.1f}"
    return f"{value:.{digits}f}"


def _delta(value: float | None, digits: int = 0) -> str:
    if value is None:
        return "n/a"
    text = _num(abs(value), digits)
    if value > 0:
        return f"+{text}"
    if value < 0:
        return f"-{text}"
    return text


def format_path_cost(report: PathCostReport) -> str:
    lines = [
        f"latency source: {report.latency_source}",
        (
            f"excluded: {report.excluded_infra} infra, "
            f"{report.excluded_incomplete} incomplete, "
            f"{report.excluded_one_sided} one-sided"
        ),
        (
            "| slice | n | steps base/head | Δ steps | convergence base/head | "
            "pass base/head | p50 ms | p95 ms | Δ ms | tokens | Δ tokens | $ | Δ $ | "
            "extra-step nodes |"
        ),
    ]
    for row in report.slices:
        extra = ", ".join(row.extra_nodes) if row.extra_nodes else "—"
        lines.append(
            "| "
            + " | ".join(
                [
                    row.slice,
                    str(row.n),
                    f"{_num(row.base_steps)} / {_num(row.head_steps)}",
                    _delta(row.delta_steps),
                    f"{_num(row.base_convergence, 2)} / {_num(row.head_convergence, 2)}",
                    f"{_num(row.base_pass_rate, 2)} / {_num(row.head_pass_rate, 2)}",
                    f"{_num(row.base_p50_ms)} / {_num(row.head_p50_ms)}",
                    f"{_num(row.base_p95_ms)} / {_num(row.head_p95_ms)}",
                    _delta(row.delta_ms),
                    _num(row.tokens),
                    _delta(row.delta_tokens),
                    _num(row.spend_usd, 4) if row.spend_usd is not None else "n/a",
                    _delta(row.delta_usd, 4) if row.delta_usd is not None else "n/a",
                    extra,
                ]
            )
            + " |"
        )
        corr = "n/a" if row.correlation is None else f"{row.correlation:.2f}"
        lines.append(
            f"steps vs ms ({row.slice}): r={corr} (n={row.correlation_n}); "
            "association only, not a cause"
        )
    return "\n".join(lines) + "\n"
