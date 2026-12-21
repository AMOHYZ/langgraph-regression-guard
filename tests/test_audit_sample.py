"""T138: audit sampler — diagnostic vs representative; Wilson budget figures."""

from __future__ import annotations

from pathlib import Path
from typing import Literal

import pytest

from lgcov.audit_sample import (
    BLOCKING_LOWER,
    AuditCandidate,
    ClassCount,
    SamplePlan,
    SampleResult,
    budget_interval,
    budget_table_markdown,
    classify_rows,
    diagnostic_sample,
    eligibility,
    format_class_counts,
    record_representative_draw,
    representative_sample,
)
from lgcov.calibration import Row
from lgcov.pools import LineageEntry
from lgcov.stats import wilson

Kind = Literal["control", "disagreement", "abstention", "other"]


def _cand(
    case_id: str,
    kind: Kind,
    *,
    judge_fail: bool | None = None,
    human_fail: bool | None = None,
) -> AuditCandidate:
    return AuditCandidate(
        case_id=case_id,
        kind=kind,
        judge_fail=judge_fail,
        human_fail=human_fail,
    )


def test_same_seed_yields_same_diagnostic_and_representative_samples() -> None:
    pool = tuple(_cand(f"c{i}", "other", judge_fail=False, human_fail=False) for i in range(40))
    controls = (_cand("ctl", "control", judge_fail=False, human_fail=True),)
    disagrees = tuple(
        _cand(f"d{i}", "disagreement", judge_fail=True, human_fail=False) for i in range(5)
    )
    abstains = tuple(_cand(f"a{i}", "abstention") for i in range(3))
    all_cands = controls + disagrees + abstains + pool

    d1 = diagnostic_sample(all_cands, n=8, seed=42)
    d2 = diagnostic_sample(all_cands, n=8, seed=42)
    r1 = representative_sample(pool, n=10, seed=7)
    r2 = representative_sample(pool, n=10, seed=7)
    assert d1.case_ids == d2.case_ids
    assert r1.case_ids == r2.case_ids
    # Seed divergence shows once the draw fills from `other` (specials alone can tie).
    assert (
        diagnostic_sample(all_cands, n=15, seed=1).case_ids
        != diagnostic_sample(all_cands, n=15, seed=2).case_ids
    )
    assert (
        representative_sample(pool, n=10, seed=1).case_ids
        != representative_sample(pool, n=10, seed=2).case_ids
    )


def test_wilson_16_of_16_lower_bound_matches_blocking_floor() -> None:
    lo, hi = wilson(16, 16)
    interval = budget_interval(16, 16)
    assert interval.lo == pytest.approx(lo)
    assert interval.hi == pytest.approx(hi)
    assert interval.width == pytest.approx(hi - lo)
    assert interval.lo == pytest.approx(0.806, abs=0.001)
    assert interval.lo >= BLOCKING_LOWER


def test_below_bound_agreement_is_not_eligible() -> None:
    # 16/20 observed agreement: Wilson lower bound is well under 0.80.
    status = eligibility(agreed=16, labelled=20, bound=BLOCKING_LOWER)
    assert status == "not eligible"
    assert eligibility(agreed=20, labelled=20, bound=BLOCKING_LOWER) == "eligible"
    assert eligibility(agreed=16, labelled=16, bound=BLOCKING_LOWER) == "eligible"


def test_empty_class_prints_count_and_says_empty() -> None:
    counts = (
        ClassCount(kind="control", n=2),
        ClassCount(kind="disagreement", n=0),
        ClassCount(kind="abstention", n=1),
    )
    text = format_class_counts(counts)
    assert "disagreement: 0 (empty)" in text
    assert "control: 2" in text
    assert "abstention: 1" in text


def test_diagnostic_prefers_controls_disagreements_abstentions() -> None:
    pool = tuple(_cand(f"o{i}", "other") for i in range(20))
    special = (
        _cand("ctl", "control"),
        _cand("dis", "disagreement", judge_fail=True, human_fail=False),
        _cand("abs", "abstention"),
    )
    result = diagnostic_sample(special + pool, n=3, seed=0)
    assert set(result.case_ids) == {"ctl", "dis", "abs"}
    assert result.mode == "diagnostic"


def test_representative_is_seeded_without_preferring_diagnostic_classes() -> None:
    pool = tuple(_cand(f"o{i}", "other") for i in range(30))
    result = representative_sample(pool, n=5, seed=99)
    assert result.mode == "representative"
    assert len(result.case_ids) == 5
    assert all(c.startswith("o") for c in result.case_ids)


def test_like_for_like_sensitivity_uses_tpr_positives_specificity_uses_tnr() -> None:
    """Sensitivity is like TPR (human-fail positives); specificity like TNR (human-pass)."""
    rows = (
        Row("p1", "j", "fail", "fail"),  # caught
        Row("p2", "j", "pass", "fail"),  # miss
        Row("n1", "j", "pass", "pass"),  # cleared
        Row("n2", "j", "fail", "pass"),  # false alarm
        Row("ctl", "j", "pass", "fail"),  # control-shaped human fail
    )
    plan = classify_rows(rows, control_ids=frozenset({"ctl"}), abstained_ids=frozenset())
    assert plan.positives == 3  # p1, p2, ctl
    assert plan.negatives == 2  # n1, n2
    sens = eligibility(agreed=1, labelled=3, bound=BLOCKING_LOWER)  # caught/positives
    spec = eligibility(agreed=1, labelled=2, bound=BLOCKING_LOWER)  # cleared/negatives
    assert sens == "not eligible"
    assert spec == "not eligible"


def test_record_representative_draw_writes_lineage_audit_field() -> None:
    lineage: dict[str, LineageEntry] = {
        "o1": LineageEntry(pool="gate", judges_fitted=()),
        "o2": LineageEntry(pool="gate", judges_fitted=("jev-1@0.1.0/cccccccccccc",)),
    }
    drawn = SampleResult(mode="representative", case_ids=("o1", "o2"), seed=3)
    updated = record_representative_draw(lineage, drawn)
    assert updated["o1"].audit_draw == ("representative", 3)
    assert updated["o2"].audit_draw == ("representative", 3)
    assert updated["o2"].judges_fitted == ("jev-1@0.1.0/cccccccccccc",)
    assert updated["o1"].pool == "gate"


def test_budget_table_markdown_uses_wilson_not_hand_typed_widths() -> None:
    md = budget_table_markdown()
    sixteen_of_twenty = budget_interval(16, 20)
    twenty_of_twenty = budget_interval(20, 20)
    assert sixteen_of_twenty.width == pytest.approx(0.34, abs=0.01)
    assert twenty_of_twenty.lo >= BLOCKING_LOWER
    assert f"{sixteen_of_twenty.width:.3f}" in md
    assert f"{twenty_of_twenty.lo:.3f}" in md
    docs = Path("docs/audit-sample.md").read_text(encoding="utf-8")
    assert md in docs


def test_sample_plan_reports_empty_classes() -> None:
    cands = (_cand("ctl", "control"), _cand("o1", "other"))
    plan = SamplePlan.from_candidates(cands)
    text = format_class_counts(plan.counts)
    assert "disagreement: 0 (empty)" in text
    assert "abstention: 0 (empty)" in text
