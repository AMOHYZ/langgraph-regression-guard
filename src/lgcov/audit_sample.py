"""T138: audit sampler — diagnostic vs representative draws (pure).

Diagnostic sampling prefers controls, disagreements, and abstentions so a short
label budget finds the cases that stress a judge. Representative sampling is a
seeded random draw for like-for-like rates. Sensitivity is counted like TPR
(human-fail positives); specificity like TNR (human-pass negatives). A rate is
`not eligible` when its Wilson lower bound is under the blocking floor (0.80).

Budget interval widths in the docs come from `budget_table_markdown()`, which
calls `stats.wilson` for every cell — never hand-typed.
"""

from __future__ import annotations

import random
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Literal

from lgcov.calibration import BINARY, Row
from lgcov.pools import LineageEntry
from lgcov.stats import wilson

BLOCKING_LOWER = 0.80
CandidateKind = Literal["control", "disagreement", "abstention", "other"]
SampleMode = Literal["diagnostic", "representative"]
Eligibility = Literal["eligible", "not eligible"]
_DIAGNOSTIC_ORDER: tuple[CandidateKind, ...] = ("control", "disagreement", "abstention")
# Stable offsets so the same seed reproduces across processes (no hash() salt).
_KIND_SEED: dict[CandidateKind, int] = {
    "control": 1,
    "disagreement": 2,
    "abstention": 3,
    "other": 4,
}
# (agreed, labelled) pairs for the 20–30 label budget note. Widths from wilson only.
_BUDGET_SCENARIOS: tuple[tuple[int, int], ...] = (
    (16, 16),
    (20, 20),
    (25, 25),
    (30, 30),
    (16, 20),
    (20, 25),
    (24, 30),
)


@dataclass(frozen=True)
class AuditCandidate:
    case_id: str
    kind: CandidateKind
    judge_fail: bool | None = None
    human_fail: bool | None = None


@dataclass(frozen=True)
class ClassCount:
    kind: CandidateKind
    n: int


@dataclass(frozen=True)
class SampleResult:
    mode: SampleMode
    case_ids: tuple[str, ...]
    seed: int


@dataclass(frozen=True)
class BudgetInterval:
    successes: int
    n: int
    lo: float
    hi: float
    width: float


@dataclass(frozen=True)
class SamplePlan:
    candidates: tuple[AuditCandidate, ...]
    counts: tuple[ClassCount, ...]
    positives: int  # human-fail; TPR denominator
    negatives: int  # human-pass; TNR denominator

    @classmethod
    def from_candidates(cls, candidates: Sequence[AuditCandidate]) -> SamplePlan:
        kinds: tuple[CandidateKind, ...] = (
            "control",
            "disagreement",
            "abstention",
            "other",
        )
        by_kind: dict[CandidateKind, int] = {kind: 0 for kind in kinds}
        for c in candidates:
            by_kind[c.kind] += 1
        counts = tuple(ClassCount(kind, by_kind[kind]) for kind in kinds)
        labelled = [c for c in candidates if c.human_fail is not None]
        positives = sum(1 for c in labelled if c.human_fail)
        negatives = len(labelled) - positives
        return cls(tuple(candidates), counts, positives, negatives)


def budget_interval(successes: int, n: int) -> BudgetInterval:
    """Wilson 95% interval and its width; the only source of budget figures."""
    lo, hi = wilson(successes, n)
    return BudgetInterval(successes, n, lo, hi, hi - lo)


def budget_table_markdown() -> str:
    """Markdown table of the 20–30 label budget; every number from `wilson`."""
    lines = [
        "| agreed / labelled | Wilson lo | Wilson hi | width | clears 0.80 lo |",
        "|---|---:|---:|---:|---|",
    ]
    for successes, n in _BUDGET_SCENARIOS:
        iv = budget_interval(successes, n)
        clears = "yes" if iv.lo >= BLOCKING_LOWER else "no"
        lines.append(f"| {successes}/{n} | {iv.lo:.3f} | {iv.hi:.3f} | {iv.width:.3f} | {clears} |")
    return "\n".join(lines)


def eligibility(*, agreed: int, labelled: int, bound: float = BLOCKING_LOWER) -> Eligibility:
    """Like-for-like: eligible only when the Wilson lower bound clears `bound`."""
    if labelled <= 0:
        return "not eligible"
    lo, _ = wilson(agreed, labelled)
    return "eligible" if lo >= bound else "not eligible"


def format_class_counts(counts: Sequence[ClassCount]) -> str:
    """One line per class; a zero count says `(empty)`."""
    parts: list[str] = []
    for c in counts:
        if c.n == 0:
            parts.append(f"{c.kind}: 0 (empty)")
        else:
            parts.append(f"{c.kind}: {c.n}")
    return "\n".join(parts)


def _pick(ids: list[str], n: int, seed: int) -> tuple[str, ...]:
    if n <= 0 or not ids:
        return ()
    rng = random.Random(seed)
    pool = list(ids)
    rng.shuffle(pool)
    return tuple(pool[: min(n, len(pool))])


def diagnostic_sample(candidates: Sequence[AuditCandidate], n: int, seed: int = 0) -> SampleResult:
    """Prefer controls, then disagreements, then abstentions; fill from others."""
    if n < 0:
        raise ValueError("n must be >= 0")
    by_kind: dict[CandidateKind, list[str]] = {
        "control": [],
        "disagreement": [],
        "abstention": [],
        "other": [],
    }
    for c in candidates:
        by_kind[c.kind].append(c.case_id)
    for kind in by_kind:
        by_kind[kind].sort()

    chosen: list[str] = []
    for kind in _DIAGNOSTIC_ORDER:
        remaining = n - len(chosen)
        if remaining <= 0:
            break
        group = by_kind[kind]
        if len(group) <= remaining:
            chosen.extend(group)
        else:
            chosen.extend(_pick(group, remaining, seed * 10 + _KIND_SEED[kind]))
    remaining = n - len(chosen)
    if remaining > 0:
        chosen.extend(_pick(by_kind["other"], remaining, seed * 10 + _KIND_SEED["other"]))
    return SampleResult("diagnostic", tuple(chosen), seed)


def representative_sample(
    candidates: Sequence[AuditCandidate], n: int, seed: int = 0
) -> SampleResult:
    """Seeded random draw; no preference for diagnostic classes."""
    if n < 0:
        raise ValueError("n must be >= 0")
    ids = sorted({c.case_id for c in candidates})
    return SampleResult("representative", _pick(ids, n, seed), seed)


def classify_rows(
    rows: Sequence[Row],
    *,
    control_ids: frozenset[str],
    abstained_ids: frozenset[str],
    score_map: Mapping[str, float] = BINARY,
) -> SamplePlan:
    """Build candidates from calibration rows. Failure is the positive class (TPR/TNR)."""
    cands: list[AuditCandidate] = []
    seen: set[str] = set()
    for r in rows:
        if r.case_id in seen:
            continue
        seen.add(r.case_id)
        judge_fail = score_map[r.judge_label] < 0.5
        human_fail = score_map[r.human_label] < 0.5
        if r.case_id in control_ids:
            kind: CandidateKind = "control"
        elif r.case_id in abstained_ids:
            kind = "abstention"
        elif r.judge_label != r.human_label:
            kind = "disagreement"
        else:
            kind = "other"
        cands.append(
            AuditCandidate(
                case_id=r.case_id,
                kind=kind,
                judge_fail=judge_fail,
                human_fail=human_fail,
            )
        )
    for case_id in sorted(abstained_ids - seen):
        cands.append(AuditCandidate(case_id=case_id, kind="abstention"))
    for case_id in sorted(control_ids - seen):
        cands.append(AuditCandidate(case_id=case_id, kind="control"))
    return SamplePlan.from_candidates(cands)


def record_representative_draw(
    lineage: Mapping[str, LineageEntry], drawn: SampleResult
) -> dict[str, LineageEntry]:
    """Stamp which cases a representative audit draw selected (mode, seed)."""
    if drawn.mode != "representative":
        raise ValueError("record_representative_draw is for representative draws only")
    stamp = (drawn.mode, drawn.seed)
    out = dict(lineage)
    for case_id in drawn.case_ids:
        entry = out.get(case_id)
        if entry is None:
            raise ValueError(f"case {case_id} is missing from lineage")
        out[case_id] = replace(entry, audit_draw=stamp)
    return out
