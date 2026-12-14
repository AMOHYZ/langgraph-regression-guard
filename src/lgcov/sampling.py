"""T073: judge each case k times; pass@k, pass^k, flakiness and cost per KPI.

Uses only the Judge protocol. A sample passes when its score is at least 0.5 (a binary
KPI scores pass 1.0, fail 0.0). Infra errors never count toward k and never fail: they
are counted separately, and a KPI is an infra_error only when a side has no valid sample.

T091: the gate pairs each case's base and PR scores (k samples averaged within the case),
then decides SHIP / BLOCK / INCONCLUSIVE per KPI, with Holm across the blocking KPIs and
Benjamini-Hochberg across the advisory ones. Flakiness is shown, never decided on.
"""

from __future__ import annotations

import json
import re
import time
from collections import Counter
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from statistics import fmean

from lgcov.cassette import TRANSPORT_ERRORS
from lgcov.drift_gate import Outcome
from lgcov.fail_grounding import ground_fail, report_and_notes
from lgcov.judge_gate import GateOutcome, gate_outcome
from lgcov.judge_reason import (
    JudgeReason,
    ReasonStepError,
    fail_reason_comment_line,
    reason_from_raw,
)
from lgcov.judges import KPI, Judge, JudgeInfraError, NodeState
from lgcov.stats import (
    Decision,
    PairedResult,
    benjamini_hochberg,
    benjamini_hochberg_adjusted,
    cases_needed,
    decide,
    holm,
    holm_adjusted,
    no_drop_cases,
    paired_test,
    wilson,
)

DEFAULT_AA_FALSE_ALARMS = "docs/benchmark/aa-false-alarms.json"
_AA_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_AA_KEYS = frozenset({"alarms", "runs", "date", "provenance"})

# Gateways name token counts either way; both are accepted.
_USAGE_KEYS = (("input_tokens", "output_tokens"), ("prompt_tokens", "completion_tokens"))


@dataclass(frozen=True)
class Sample:
    passed: bool | None  # None: the judge had an infra error, so this isn't one of the k
    confidence: float
    ms: float
    tokens_in: int | None = None  # None: the judge reported no usage
    tokens_out: int | None = None
    score: float | None = None  # T091: the judge's score, in [0, 1]; None on an infra error
    error: str = ""  # T195: why an infra sample didn't run; "" for a sample that did
    label: str = ""  # T186: the judge's label; "" on an infra error
    reason: JudgeReason | None = None  # T195: structured fail reason; None on pass/infra/malformed


def usage_tokens(raw: Mapping[str, object]) -> tuple[int, int] | None:
    """(tokens in, tokens out) from a verdict's raw["usage"], or None if absent."""
    usage = raw.get("usage")
    if not isinstance(usage, Mapping):
        return None
    for key_in, key_out in _USAGE_KEYS:
        t_in, t_out = usage.get(key_in), usage.get(key_out)
        if isinstance(t_in, int) and isinstance(t_out, int):
            return t_in, t_out
    return None


def judge_samples(
    judge: Judge,
    node_input: NodeState,
    node_output: NodeState,
    k: int,
    clock: Callable[[], float] = time.perf_counter,
) -> tuple[Sample, ...]:
    """Call the judge k times on one case, timing each call.

    T200: prepare the judge packet (node I/O, messages, tool_calls) and check bytes-at-use
    before each call; a contract violation is infra (never a silent pass).
    """
    if k < 1:
        raise ValueError(f"k must be at least 1, got {k}")
    from lgcov.judge_packet import ensure_judge_packet

    samples: list[Sample] = []
    for _ in range(k):
        start = clock()
        try:
            packet = ensure_judge_packet(node_input, node_output)
            v = judge.judge(packet.node_input, packet.node_output)
        except ReasonStepError as exc:
            # Verdict already fail; reason-step infra must not invent a pass or drop the fail.
            v = exc.verdict
            ms = (clock() - start) * 1000
            t_in, t_out = usage_tokens(v.raw) or (None, None)
            why = " ".join(str(exc).split())[:200]
            samples.append(
                Sample(
                    v.score >= 0.5,
                    v.confidence,
                    ms,
                    t_in,
                    t_out,
                    v.score,
                    error=why,
                    label=v.label,
                    reason=None,
                )
            )
            continue
        except (JudgeInfraError, *TRANSPORT_ERRORS) as exc:  # T074: network trouble too
            # T195: a judge words its own errors without secrets; anything else's text could
            # carry a URL, so only its type is kept
            own = isinstance(exc, JudgeInfraError)
            why = " ".join(str(exc).split())[:200] if own else type(exc).__name__
            samples.append(Sample(None, 0.0, (clock() - start) * 1000, error=why))
            continue
        ms = (clock() - start) * 1000
        t_in, t_out = usage_tokens(v.raw) or (None, None)
        reason = reason_from_raw(v.raw)
        if v.score < 0.5 and reason is not None:
            report, notes = report_and_notes(packet.node_input, packet.node_output)
            # Only a report↔notes pair can ground a fail; other node I/O is left as-is.
            grounded = ground_fail(reason, report, notes) if report and notes else None
            if grounded is not None and not grounded.grounded:
                # Ungrounded fail is needs_human, never a pass and never a KPI fail.
                samples.append(
                    Sample(
                        None,
                        v.confidence,
                        ms,
                        t_in,
                        t_out,
                        None,
                        error=grounded.reason,
                        label="needs_human",
                        reason=reason,
                    )
                )
                continue
        samples.append(
            Sample(
                v.score >= 0.5,
                v.confidence,
                ms,
                t_in,
                t_out,
                v.score,
                label=v.label,
                reason=reason,
            )
        )
    return tuple(samples)


@dataclass(frozen=True)
class CaseStats:
    case_id: str
    k: int  # valid samples; infra errors excluded
    infra: int
    passes: int
    confidence: float  # mean over valid samples; 0.0 when there are none

    @property
    def pass_at_k(self) -> bool:
        return self.passes > 0

    @property
    def pass_hat_k(self) -> bool:
        return self.k > 0 and self.passes == self.k

    @property
    def flaky(self) -> bool:
        return self.pass_at_k and not self.pass_hat_k


def _is_infra_sample(sample: Sample) -> bool:
    return sample.passed is None and sample.label != "needs_human"


def case_stats(case_id: str, samples: Sequence[Sample]) -> CaseStats:
    valid = [s for s in samples if s.passed is not None]
    return CaseStats(
        case_id=case_id,
        k=len(valid),
        infra=sum(1 for s in samples if _is_infra_sample(s)),
        passes=sum(1 for s in valid if s.passed),
        confidence=fmean(s.confidence for s in valid) if valid else 0.0,
    )


@dataclass(frozen=True)
class KpiStats:
    kpi: str
    n: int  # new-side cases with at least one valid sample
    k: int  # samples asked per case
    pass_at_k: float  # rates over the n cases
    pass_hat_k: float
    infra: int  # infra samples on both sides; never counted as fails
    outcome: GateOutcome
    paired: PairedResult | None  # T091: base vs PR, case by case; None: no case on both
    ms_total: float
    ms_mean: float  # per judgment (judge call)
    tokens_total: int | None  # None: no judgment reported usage
    tokens_mean: float | None
    flaky_cases: tuple[str, ...]  # most mixed first
    samples: int = 0  # judgments asked, both sides, infra included
    confidence: float = 0.0  # T091: mean PR-side judge confidence over the paired cases
    margin: float = 0.05  # non-inferiority margin δ
    blocking: bool = True  # False: advisory, which never fails the gate
    p_adjusted: float | None = None  # Holm (blocking) or Benjamini-Hochberg (advisory)
    decision: Decision | None = None  # None: no paired case to decide on
    roots: tuple[str, ...] = ()  # nodes that drifted first in the runs whose score changed
    band: str = "blocking"  # T063: blocking, flag (BLOCK capped at INCONCLUSIVE) or advisory
    cases: tuple[tuple[tuple[float, ...], tuple[float, ...]], ...] = ()  # T090: paired scores
    score_range: float = 1.0  # T150: the KPI's highest score minus its lowest
    new_failures: tuple[str, ...] = ()  # code judges: cases that passed on base, fail here
    worse: tuple[str, ...] = ()  # T199, every judge: cases this PR scores lower than the base
    infra_reasons: tuple[tuple[str, int], ...] = ()  # T195: why, and how often; most first
    # T186, model judges only: each PR-side case, with the labels it got on the base and the PR
    case_labels: tuple[tuple[str, tuple[str, ...], tuple[str, ...]], ...] = ()
    # Cases both sides ran that only one side scored, so the paired test leaves them out
    # (docs/design/gate-false-ship.md): the base scored them and the PR didn't, or the reverse
    lost_pr: int = 0
    lost_base: int = 0
    # T195: PR-side failing cases and the structured reason from the first fail sample
    fail_reasons: tuple[tuple[str, JudgeReason | None], ...] = ()

    @property
    def flakiness(self) -> float:
        return self.pass_at_k - self.pass_hat_k

    @property
    def judge_unreliable(self) -> bool:
        """T074: more than half the judgments didn't run, even if the rest passed."""
        return self.samples > 0 and self.infra * 2 > self.samples


def _labels(samples: Sequence[Sample]) -> tuple[str, ...]:
    return tuple(s.label for s in samples if s.passed is not None and s.label)


def _fail_reasons(
    cases: Mapping[str, Sequence[Sample]],
) -> tuple[tuple[str, JudgeReason | None], ...]:
    out: list[tuple[str, JudgeReason | None]] = []
    for case_id in sorted(cases):
        fails = [s for s in cases[case_id] if s.passed is False]
        if fails:
            out.append((case_id, fails[0].reason))
    return tuple(out)


def _scores(samples: Sequence[Sample]) -> list[float]:
    return [
        float(s.passed) if s.score is None else s.score for s in samples if s.passed is not None
    ]


def kpi_stats(
    kpi: KPI,
    k: int,
    base: Mapping[str, Sequence[Sample]],
    new: Mapping[str, Sequence[Sample]],
    margin: float = 0.05,
    min_confidence: float = 0.7,
    code: bool = False,
    alpha: float = 0.05,
    power: float = 0.8,
    case_roots: Mapping[str, str] | None = None,
) -> KpiStats:
    """Per-KPI rates, cost, and the paired gate on this KPI alone; gate_kpis decides across
    KPIs. `code` judges call no model: 0 tokens. `case_roots`: case -> the node that drifted
    first in its run."""
    base_cases = [case_stats(i, s) for i, s in sorted(base.items())]
    new_cases = [case_stats(i, s) for i, s in sorted(new.items())]
    infra = sum(c.infra for c in (*base_cases, *new_cases))
    b_scores = {c: _scores(s) for c, s in base.items()}
    n_scores = {c: _scores(s) for c, s in new.items()}
    ran = b_scores.keys() & n_scores.keys()
    pairs = [c for c in sorted(ran) if b_scores[c] and n_scores[c]]
    paired = None
    if pairs:
        paired = paired_test(
            [b_scores[c] for c in pairs], [n_scores[c] for c in pairs], alpha, power
        )
    changed = [c for c in pairs if fmean(b_scores[c]) != fmean(n_scores[c])]
    new_failures = [c for c in changed if code and fmean(n_scores[c]) < fmean(b_scores[c])]
    worse = [c for c in changed if fmean(n_scores[c]) < fmean(b_scores[c])]
    roots = sorted({case_roots[c] for c in changed if c in case_roots}) if case_roots else []
    confidence = {c.case_id: c.confidence for c in new_cases}
    outcome: GateOutcome = "infra_error" if infra else "needs_human"  # unless pairs decide
    valid_new = [c for c in new_cases if c.k > 0]
    samples = [s for side in (base, new) for case in side.values() for s in case]
    reported = [
        s.tokens_in + s.tokens_out
        for s in samples
        if s.tokens_in is not None and s.tokens_out is not None
    ]
    tokens_total = 0 if code else (sum(reported) if reported else None)
    tokens_mean = 0.0 if code else (fmean(reported) if reported else None)
    flaky = sorted(
        (c for c in valid_new if c.flaky), key=lambda c: (-min(c.passes, c.k - c.passes), c.case_id)
    )
    ms_total = sum(s.ms for s in samples)
    stats = KpiStats(
        kpi=kpi.name,
        n=len(valid_new),
        k=k,
        pass_at_k=fmean(c.pass_at_k for c in valid_new) if valid_new else 0.0,
        pass_hat_k=fmean(c.pass_hat_k for c in valid_new) if valid_new else 0.0,
        infra=infra,
        outcome=outcome,
        paired=paired,
        cases=tuple((tuple(b_scores[c]), tuple(n_scores[c])) for c in pairs),
        ms_total=ms_total,
        ms_mean=ms_total / len(samples) if samples else 0.0,
        tokens_total=tokens_total,
        tokens_mean=tokens_mean,
        flaky_cases=tuple(c.case_id for c in flaky),
        samples=len(samples),
        confidence=fmean(confidence[c] for c in pairs) if pairs else 0.0,
        margin=margin,
        roots=tuple(roots),
        new_failures=tuple(new_failures),
        worse=tuple(worse),
        score_range=max(kpi.score_map.values()) - min(kpi.score_map.values()),
        infra_reasons=tuple(
            Counter(s.error for s in samples if s.error and _is_infra_sample(s)).most_common()
        ),
        case_labels=()
        if code
        else tuple((c, _labels(base.get(c, ())), _labels(new[c])) for c in sorted(new)),
        lost_pr=sum(1 for c in ran if b_scores[c] and not n_scores[c]),
        lost_base=sum(1 for c in ran if n_scores[c] and not b_scores[c]),
        fail_reasons=() if code else tuple(_fail_reasons(new)),
    )
    return gate_kpis([stats], alpha=alpha, min_confidence=min_confidence, power=power)[0]


LOST_FLOOR = 2  # the interim rule's smallest tolerance, in cases


def lost_tolerance(s: KpiStats) -> float:
    """The interim rule's tolerance (docs/design/gate-false-ship.md, ruling 4): half the
    margin's worth of the cases both sides ran, at least LOST_FLOOR. A lost case can hide a
    drop of up to score_range / n, so this many can hide half the margin."""
    ran = (s.paired.n if s.paired else 0) + s.lost_pr + s.lost_base
    return max(float(LOST_FLOOR), s.margin / 2 / s.score_range * ran)


def lost_too_many(s: KpiStats) -> bool:
    """The PR side lost more results than the base by over the tolerance, so its failures may
    be what went missing: until a fix is decided, such a KPI can't SHIP."""
    return s.lost_pr - s.lost_base > lost_tolerance(s)


def _holm_adjusted_m(pvalues: Sequence[float], m: int) -> list[float]:
    """Holm-adjusted p-values with a fixed family size `m` (T120 optimiser K_gate=1)."""
    adjusted, running = [1.0] * len(pvalues), 0.0
    order = sorted(range(len(pvalues)), key=lambda i: pvalues[i])
    for rank, i in enumerate(order):
        running = max(running, min(1.0, max(m - rank, 0) * pvalues[i]))
        adjusted[i] = running
    return adjusted


def _holm_m(pvalues: Sequence[float], alpha: float, m: int) -> list[bool]:
    reject = [False] * len(pvalues)
    order = sorted(range(len(pvalues)), key=lambda i: pvalues[i])
    for rank, i in enumerate(order):
        denom = m - rank
        if denom <= 0 or pvalues[i] > alpha / denom:
            break
        reject[i] = True
    return reject


def k_gate(stats: Sequence[KpiStats]) -> int:
    """T114: the blocking KPIs the run judges, as lgcov.yaml and the bands leave them; Holm
    runs across exactly these, so one with no paired case still counts, as p = 1."""
    return sum(1 for s in stats if s.blocking)


def gate_kpis(
    stats: Sequence[KpiStats],
    advisory: Collection[str] = (),
    alpha: float = 0.05,
    min_confidence: float = 0.7,
    flagged: Collection[str] = (),
    power: float = 0.8,
    k_gate_n: int | None = None,
) -> list[KpiStats]:
    """T091: Holm across the blocking KPIs (T114: all K_gate of them, paired or not),
    Benjamini-Hochberg across the advisory ones, then each KPI's decision against its margin.
    An advisory KPI never fails the gate, and (T063) a flagged one, a judge whose band is
    flag, stops it at most as INCONCLUSIVE. T215: a blocking KPI's N* is sized at
    alpha / K_gate, Holm's strictest step, so it never understates the cases a BLOCK needs;
    an advisory one's stays at alpha."""

    def band(kpi: str) -> str:
        return "advisory" if kpi in advisory else "flag" if kpi in flagged else "blocking"

    gated = [replace(s, blocking=s.kpi not in advisory, band=band(s.kpi)) for s in stats]
    blocking_n = k_gate_n if k_gate_n is not None else k_gate(gated)
    blocking_n = max(blocking_n, 1)
    for blocking, adjust, reject in (
        (True, holm_adjusted, holm),
        (False, benjamini_hochberg_adjusted, benjamini_hochberg),
    ):
        family = [(i, s.paired) for i, s in enumerate(gated) if s.blocking == blocking and s.paired]
        pvalues = [r.p for _, r in family]
        if blocking:  # T114: m = K_gate, fixed before any p is seen; the missing ones are p = 1
            pvalues += [1.0] * max(blocking_n - len(family), 0)
            adjusted = _holm_adjusted_m(pvalues, blocking_n)
            rejected = _holm_m(pvalues, alpha, blocking_n)
        else:
            adjusted = adjust(pvalues)
            rejected = reject(pvalues, alpha)
        for (i, r), p_adj, significant in zip(  # not strict: it stops before the padding
            family, adjusted, rejected, strict=False
        ):
            sized = alpha / blocking_n if blocking else alpha
            r = replace(r, required_n=cases_needed(r.sd, r.delta, sized, power))
            s = replace(gated[i], paired=r)
            decision = decide(
                r.delta,
                r.ci,
                s.margin,
                significant,
                discordant=r.discordant,
                n=r.n,
                scale=s.score_range,
                alpha=alpha,
            )
            if decision == "SHIP" and lost_too_many(s):
                decision = "INCONCLUSIVE"
            capped = s.band == "flag"
            outcome = gate_outcome(decision, s.confidence, min_confidence, blocking, capped)
            gated[i] = replace(s, p_adjusted=p_adj, decision=decision, outcome=outcome)
    return gated


def gate_exit_code(stats: Sequence[KpiStats], inconclusive_blocks: bool = False) -> Outcome:
    """T091: AGENT_FAIL when a blocking KPI is BLOCK (or INCONCLUSIVE, with
    inconclusive_blocks) or has a code check that newly fails, whatever its verdict; else
    INFRA_ERROR when one had no paired case for infra errors."""
    outcomes = {s.outcome for s in stats if s.blocking}
    if any(s.blocking and s.new_failures for s in stats):
        return Outcome.AGENT_FAIL
    if "fail" in outcomes or (inconclusive_blocks and "needs_human" in outcomes):
        return Outcome.AGENT_FAIL
    return Outcome.INFRA_ERROR if "infra_error" in outcomes else Outcome.PASS


# T091: INCONCLUSIVE (needs_human) shows as ⚠️, as an infra error does.
_ICONS: dict[GateOutcome, str] = {
    "pass": "🟢",
    "fail": "🔴",
    "needs_human": "⚠️",
    "infra_error": "⚠️",
}


def _num(v: float) -> str:
    if 0 < v < 0.01:
        return "<0.01"
    return f"{v:,.0f}" if v >= 100 else f"{v:.3g}"


def _pct(rate: float) -> str:
    return f"{rate * 100:.0f}%"


def _tokens(s: KpiStats) -> str:
    if s.tokens_total is None or s.tokens_mean is None:
        return "—"
    if s.tokens_total == 0:
        return "0"
    return f"{_num(s.tokens_mean)} ({s.tokens_total:,} total)"


def named_cases(cases: Sequence[str], shown: int = 3) -> str:
    """The first few of these cases, in code spans: `a`, `b`, `c` and 2 more."""
    named = ", ".join(f"`{c}`" for c in cases[:shown])
    return f"{named} and {len(cases) - shown} more" if len(cases) > shown else named


WORSE_SHOWN = 10  # T186: cases the report names per KPI before "+N more"


def worse_case_lines(stats: Sequence[KpiStats], shown: int = WORSE_SHOWN) -> list[str]:
    """T186: per model-judged KPI, the cases this PR scored lower than the base, with what the
    judge said on each side, so a maintainer can answer with `/lgcov override`."""
    lines = []
    for s in stats:
        labels = {case: (base, pr) for case, base, pr in s.case_labels}
        worse = [case for case in s.worse if case in labels]
        if not worse:
            continue
        named = ", ".join(
            f"`{case}` (judge: {', '.join(labels[case][1])}; base: {', '.join(labels[case][0])})"
            for case in worse[:shown]
        )
        more = f" +{len(worse) - shown} more" if len(worse) > shown else ""
        lines.append(f"Cases this PR scored lower than the base, `{s.kpi}`: {named}{more}.")
    return lines


def fail_reason_lines(stats: Sequence[KpiStats]) -> list[str]:
    """T195: one ≤160-character line per failing PR-side case (counts/types + claim)."""
    lines: list[str] = []
    for s in stats:
        lines.extend(
            fail_reason_comment_line(case_id, reason) for case_id, reason in s.fail_reasons
        )
    return lines


def _verdict(s: KpiStats) -> str:
    if s.decision is None:
        return "⚠️ infra error" if s.outcome == "infra_error" else "⚠️ INCONCLUSIVE (no pairs)"
    if s.blocking and s.decision == "BLOCK" and s.outcome == "needs_human":
        why = "judge band: flag" if s.band == "flag" else "low judge confidence"
        return f"⚠️ INCONCLUSIVE ({why})"
    return f"{_ICONS[s.outcome]} {s.decision}"


def _p(p: float | None) -> str:
    return "—" if p is None else "<0.001" if p < 0.001 else f"{p:.3f}"


def _aa_ci_end(v: float) -> str:
    """A/A footer always prints two decimals (0.00-0.79)."""
    return f"{v:.2f}"


@dataclass(frozen=True)
class AaFalseAlarms:
    """Aggregated A/A false-alarm counts for the gate footer. Invalid trials are never stored."""

    alarms: int
    runs: int
    date: str  # ISO calendar day YYYY-MM-DD, printed so the reader can judge age
    source: str  # path shown in the footer (config path or the file that was read)
    provenance: str | None = None  # optional pointer to the source row; not printed


def load_aa_false_alarms(path: Path | str) -> AaFalseAlarms | None:
    """Read (alarms, runs, date) from a committed results file. Missing or invalid → None.

    Structural validity only: no age-out. Unknown keys, bad types, runs < 1, or alarms > runs
    all yield None so the footer prints "not measured" (never a guessed rate).
    """
    p = Path(path)
    if not p.is_file():
        return None
    try:
        raw: object = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return None
    return _parse_aa_false_alarms(raw, source=str(path))


def _parse_aa_false_alarms(raw: object, *, source: str) -> AaFalseAlarms | None:
    if not isinstance(raw, dict) or not all(isinstance(k, str) for k in raw):
        return None
    if set(raw) - _AA_KEYS:
        return None
    alarms, runs, date = raw.get("alarms"), raw.get("runs"), raw.get("date")
    if not isinstance(alarms, int) or isinstance(alarms, bool):
        return None
    if not isinstance(runs, int) or isinstance(runs, bool):
        return None
    if not isinstance(date, str) or not _AA_DATE.match(date):
        return None
    if alarms < 0 or runs < 1 or alarms > runs:
        return None
    provenance = raw.get("provenance")
    if provenance is not None and not isinstance(provenance, str):
        return None
    return AaFalseAlarms(
        alarms=alarms,
        runs=runs,
        date=date,
        source=source,
        provenance=provenance,
    )


def aa_false_alarms(result: AaFalseAlarms | None) -> str:
    """Gate-footer A/A line: Wilson 95% CI plus source path and date. None is not measured."""
    if result is None or result.runs < 1:
        return "A/A: not measured"
    lo, hi = wilson(result.alarms, result.runs)
    return (
        f"A/A: {result.alarms}/{result.runs} false alarms "
        f"(95% CI {_aa_ci_end(lo)}-{_aa_ci_end(hi)}, source: {result.source}, {result.date})"
    )


def render_gate_table(
    stats: Sequence[KpiStats],
    alpha: float = 0.05,
    power: float = 0.8,
    aa: AaFalseAlarms | None = None,
) -> list[str]:
    """T091, markdown: one row per KPI, plus a ⚠️ row under an INCONCLUSIVE one that has
    fewer cases than it needs (N*); below the table, the A/A false-alarm rate."""
    lines = [
        "| KPI | n | base | PR | Δ (95% CI) | p adj. | δ | MDE | N* | verdict | root |",
        "|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for s in stats:
        name = s.kpi if s.band == "blocking" else f"{s.kpi} ({s.band})"
        roots = ", ".join(f"`{n}`" for n in s.roots) or "—"
        r = s.paired
        lost = []
        if s.lost_pr or s.lost_base:
            sides = f"{s.lost_pr} on the PR side and {s.lost_base} on the base side"
            why = f"; over the tolerance of {lost_tolerance(s):g}, so it can't SHIP"
            why = why if lost_too_many(s) else ""
            lost = [f"| ⚠️ lost results: {s.kpi}, {sides}, left out of Δ{why} |" + " |" * 10]
        if r is None:
            lines.append(
                f"| {name} | 0 | — | — | — | — | {s.margin:.2f} | — | — | {_verdict(s)} | — |"
            )
            lines += lost
            continue
        mde = "—" if r.sd < 1e-9 else f"{r.mde:.2f}"  # no spread seen: nothing to size it by
        needed = r.required_n
        if r.discordant == 0:  # T150: identical sides SHIP from this many cases
            needed = no_drop_cases(s.margin, alpha, s.score_range)
        lines.append(
            f"| {name} | {r.n} | {_pct(r.base_rate)} | {_pct(r.new_rate)} "
            f"| {r.delta:+.2f} [{r.ci[0]:+.2f}, {r.ci[1]:+.2f}] | {_p(s.p_adjusted)} "
            f"| {s.margin:.2f} | {mde} | {needed or '—'} | {_verdict(s)} | {roots} |"
        )
        if s.decision == "INCONCLUSIVE" and needed is not None and r.n < needed:
            need = f"need {needed - r.n} more cases for {s.kpi} (N*={needed})"
            lines.append(f"| ⚠️ underpowered: {need} |" + " |" * 10)
        if s.new_failures:  # the rates above can round this away
            icon = "🔴" if s.blocking else "⚠️"
            many = f"{len(s.new_failures)} of {r.n} cases"
            what = f"{s.kpi} on {many}: {named_cases(s.new_failures)}"
            lines.append(f"| {icon} new failure: {what} |" + " |" * 10)
        lines += lost
    lines += [
        "",  # a line right after a table, with no blank between, is read as one more row
        aa_false_alarms(aa),
        "",
        f"Cases paired base vs PR. p adj.: Holm across the K_gate = {k_gate(stats)} blocking "
        "KPIs, Benjamini-Hochberg across advisory ones. δ: non-inferiority margin. MDE: "
        "smallest drop this n detects. N*: "
        f"cases needed to detect Δ (α {alpha:g}, power {power:g}); with no discordant pair, "
        "the identical cases that rule out a drop of δ.",
        "N* is sized at α/K_gate for a blocking KPI, Holm's strictest step, so it can ask for "
        "more cases than a BLOCK ends up needing; an advisory KPI's is sized at α. MDE stays "
        "at α.",
        "",
        _guarantee(k_gate(stats), alpha),
    ]
    return lines


def _guarantee(k: int, alpha: float) -> str:
    """T114: what SHIP and BLOCK claim, in plain words; docs/gate.md has it too."""
    if k == 0:
        return "No KPI blocks this PR (K_gate = 0), so the gate makes no SHIP or BLOCK claim."
    # The CI decide() reads is always 95%; with no discordant pair, the no-drop bound's side
    # is alpha / 2, the larger of the two above alpha = 0.05.
    side = "2.5% (one side of the 95% CI)" if alpha <= 0.05 else f"{alpha / 2 * 100:g}% (α/2)"
    return (
        f"**What SHIP and BLOCK guarantee.** SHIP needs every blocking KPI (K_gate = {k}) to "
        "pass its own non-inferiority test: its 95% CI rules out a drop of δ. Since all of "
        f"them must pass, a wrong SHIP is no likelier than one KPI's wrong pass, {side}, "
        "however many KPIs there are. That makes SHIP an intersection-union test, which "
        "needs no multiplicity correction. BLOCK is a claim about one KPI, and every blocking "
        "KPI is another chance of a false alarm, so BLOCK p-values are Holm-corrected across "
        f"all K_gate = {k}: the chance of even one false BLOCK stays at α = {alpha:g}. A node "
        "or slice group never goes further than its KPIs' own verdicts."
    )


def render_kpi_table(stats: Sequence[KpiStats]) -> list[str]:
    """Markdown: one row per KPI, then each KPI's top 5 flaky cases and infra counts. The
    verdict is in the gate table (T091): flakiness is shown here and never changes it."""
    lines = [
        "| KPI | pass@k | pass^k | flaky | ms/judgment | tokens |",
        "|---|---|---|---|---|---|",
    ]
    for s in stats:
        flaky = f"⚠️ {_pct(s.flakiness)}" if s.flakiness > 0 else _pct(s.flakiness)
        ms = f"{_num(s.ms_mean)} ({_num(s.ms_total)} total)"
        lines.append(
            f"| {s.kpi} (n={s.n}, k={s.k}) | {_pct(s.pass_at_k)} "
            f"| {_pct(s.pass_hat_k)} | {flaky} | {ms} | {_tokens(s)} |"
        )
        if s.judge_unreliable:
            why = f"{s.infra} of {s.samples} judgments didn't run"
            lines.append(f"| ⚠️ judge unreliable: {s.kpi} ({why}) | | | | | |")
    lines.append("")
    for s in stats:
        if s.flaky_cases:
            cases = ", ".join(f"`{c}`" for c in s.flaky_cases[:5])
            lines.append(f"Top flaky cases, {s.kpi}: {cases}")
    infra = [f"{s.kpi} {s.infra}" for s in stats if s.infra]
    if infra:
        lines.append("Infra errors, not counted toward k: " + ", ".join(infra))
    for s in stats:
        if s.infra_reasons:  # T195: the reason, so a failed judge call can be fixed
            why = "; ".join(f"{count} × {reason}" for reason, count in s.infra_reasons)
            lines.append(f"- {s.kpi}: {why}")
    return lines
