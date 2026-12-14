"""T073: k samples per judged case; pass@k, pass^k, flakiness and cost per KPI."""

from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

from lgcov.judges import KPI, JudgeInfraError, NodeState, Verdict
from lgcov.sampling import (
    AaFalseAlarms,
    Sample,
    aa_false_alarms,
    case_stats,
    gate_exit_code,
    gate_kpis,
    judge_samples,
    k_gate,
    kpi_stats,
    load_aa_false_alarms,
    lost_too_many,
    render_gate_table,
    usage_tokens,
    worse_case_lines,
)
from lgcov.stats import required_n, wilson

_FIXTURE_AA = Path(__file__).resolve().parent / "fixtures" / "aa-false-alarms.json"

KPI_ = KPI.binary("grounded", "every claim is supported", "Is every claim supported?")
POLITE = KPI.binary("polite", "the answer is polite", "Is the answer polite?")


class Scripted:
    """Answers from a script of 'pass', 'fail' or 'infra' (raises JudgeInfraError)."""

    def __init__(self, script: list[str], usage: dict[str, int] | None = None) -> None:
        self.kpi = KPI_
        self._script = iter(script)
        self._usage = usage

    def judge(self, node_input: NodeState, node_output: NodeState) -> Verdict:
        step = next(self._script)
        if step == "infra":
            raise JudgeInfraError("jev: 503")
        if step == "timeout":
            raise TimeoutError("judge timed out")
        if step == "conn":
            raise ConnectionError("judge connection reset")
        raw: dict[str, object] = {} if self._usage is None else {"usage": dict(self._usage)}
        return Verdict(self.kpi, step, self.kpi.score_map[step], 0.9, raw)


def _ticks(*seconds: float) -> Callable[[], float]:
    """A clock whose consecutive calls return these times."""
    it: Iterator[float] = iter(seconds)
    return lambda: next(it)


def _cases(*scripts: list[str]) -> dict[str, tuple[Sample, ...]]:
    return {f"run-{i}": judge_samples(Scripted(s), {}, {}, len(s)) for i, s in enumerate(scripts)}


def test_k1_is_the_plain_pass_rate_and_never_flaky() -> None:
    cases = _cases(["pass"], ["fail"])
    stats = kpi_stats(KPI_, 1, base=cases, new=cases)
    assert (stats.pass_at_k, stats.pass_hat_k, stats.flakiness) == (0.5, 0.5, 0.0)
    assert stats.flaky_cases == ()


def test_pass_fail_pass_is_pass_at_k_but_not_pass_hat_k_and_is_flaky() -> None:
    c = case_stats("run-0", judge_samples(Scripted(["pass", "fail", "pass"]), {}, {}, 3))
    assert (c.pass_at_k, c.pass_hat_k, c.flaky, c.k) == (True, False, True, 3)


def test_all_fails_is_neither_pass_at_k_nor_flaky() -> None:
    c = case_stats("run-0", judge_samples(Scripted(["fail"] * 3), {}, {}, 3))
    assert (c.pass_at_k, c.pass_hat_k, c.flaky) == (False, False, False)


def test_an_infra_error_does_not_count_toward_k_or_as_a_fail() -> None:
    c = case_stats("run-0", judge_samples(Scripted(["pass", "infra", "pass"]), {}, {}, 3))
    assert (c.k, c.infra, c.pass_hat_k, c.flaky) == (2, 1, True, False)


def test_ms_and_token_totals_add_up() -> None:
    judge = Scripted(["pass", "fail", "pass"], usage={"input_tokens": 462, "output_tokens": 77})
    samples = judge_samples(judge, {}, {}, 3, clock=_ticks(0, 0.5, 0.5, 1.25, 1.25, 1.5))
    assert [s.ms for s in samples] == [500.0, 750.0, 250.0]
    stats = kpi_stats(KPI_, 3, base={"run-0": samples}, new={"run-0": samples})
    assert (stats.ms_total, stats.ms_mean) == (3000.0, 500.0)  # base + new: 6 judgments
    assert (stats.tokens_total, stats.tokens_mean) == (6 * 539, 539.0)


@pytest.mark.parametrize(
    ("raw", "want"),
    [
        ({"usage": {"input_tokens": 462, "output_tokens": 77}}, (462, 77)),
        ({"usage": {"prompt_tokens": 462, "completion_tokens": 77}}, (462, 77)),
        ({"usage": {}}, None),
        ({}, None),
    ],
)
def test_usage_tokens_accepts_both_namings(raw: dict[str, object], want: object) -> None:
    assert usage_tokens(raw) == want


def test_tokens_are_unknown_unless_some_judgment_reports_usage() -> None:
    cases = _cases(["pass"])
    assert kpi_stats(KPI_, 1, base=cases, new=cases).tokens_total is None
    assert kpi_stats(KPI_, 1, base=cases, new=cases, code=True).tokens_total == 0


def test_flakiness_alone_never_fails_the_gate() -> None:
    cases = _cases(*[["pass", "fail", "pass"]] * 4)  # same flaky cases on base and new
    stats = kpi_stats(KPI_, 3, base=cases, new=cases)
    # T150: never a fail; 4 identical cases are too few to rule out a drop of the margin
    assert (stats.outcome, stats.flakiness) == ("needs_human", 1.0)
    assert stats.flaky_cases == ("run-0", "run-1", "run-2", "run-3")


def test_a_pass_hat_k_drop_fails_the_gate() -> None:
    base = _cases(*[["pass"] * 3] * 6)
    new = _cases(*[["fail"] * 3] * 6)
    stats = kpi_stats(KPI_, 3, base=base, new=new)
    assert stats.outcome == "fail"
    assert stats.paired is not None and stats.paired.ci == (-1.0, -1.0)  # T091: paired Δ


def test_no_valid_samples_on_a_side_is_an_infra_error() -> None:
    stats = kpi_stats(KPI_, 3, base=_cases(["pass"] * 3), new=_cases(["infra"] * 3))
    assert (stats.outcome, stats.infra, stats.n) == ("infra_error", 3, 0)


def test_table_shows_rates_flaky_rows_cost_and_top_flaky_cases() -> None:
    from lgcov.sampling import KpiStats, render_kpi_table

    flaky = KpiStats(
        kpi="grounded",
        n=2,
        k=3,
        pass_at_k=1.0,
        pass_hat_k=0.5,
        infra=1,
        outcome="pass",
        paired=None,
        ms_total=600.0,
        ms_mean=100.0,
        tokens_total=3234,
        tokens_mean=539.0,
        flaky_cases=("run-0/respond",),
    )
    steady = KpiStats("responds", 2, 3, 1.0, 1.0, 0, "fail", None, 0.6, 0.05, 0, 0.0, ())
    lines = render_kpi_table([flaky, steady])
    # T091: the verdict and the Δ CI moved to the gate table (render_gate_table).
    assert lines[:4] == [
        "| KPI | pass@k | pass^k | flaky | ms/judgment | tokens |",
        "|---|---|---|---|---|---|",
        "| grounded (n=2, k=3) | 100% | 50% | ⚠️ 50% | 100 (600 total) | 539 (3,234 total) |",
        "| responds (n=2, k=3) | 100% | 100% | 0% | 0.05 (0.6 total) | 0 |",
    ]
    assert "Top flaky cases, grounded: `run-0/respond`" in lines
    assert "Infra errors, not counted toward k: grounded 1" in lines


# T074: judge transport errors are infra samples; mostly-infra KPIs are flagged.
def test_judge_timeouts_and_connection_errors_are_infra_samples() -> None:
    c = case_stats("run-0", judge_samples(Scripted(["timeout", "conn", "pass"]), {}, {}, 3))
    assert (c.k, c.infra, c.pass_hat_k) == (1, 2, True)
    stats = kpi_stats(KPI_, 3, base=_cases(["timeout"] * 3), new=_cases(["timeout"] * 3))
    assert stats.outcome == "infra_error"


def test_an_infra_sample_keeps_why_the_judge_did_not_run() -> None:
    # T195: a judge's own message is kept; another error's text isn't, only its type
    samples = judge_samples(Scripted(["infra", "timeout", "pass"]), {}, {}, 3)
    assert [s.error for s in samples] == ["jev: 503", "TimeoutError", ""]


def test_the_kpi_table_says_why_judgments_did_not_run_most_common_first() -> None:
    from lgcov.sampling import render_kpi_table

    base, new = _cases(["infra", "infra", "pass"]), _cases(["infra", "timeout", "pass"])
    stats = kpi_stats(KPI_, 3, base=base, new=new)
    assert stats.infra_reasons == (("jev: 503", 3), ("TimeoutError", 1))
    lines = render_kpi_table([stats])
    at = lines.index("Infra errors, not counted toward k: grounded 4")
    assert lines[at + 1 :] == ["- grounded: 3 × jev: 503; 1 × TimeoutError"]
    assert kpi_stats(KPI_, 1, _cases(["pass"]), _cases(["pass"])).infra_reasons == ()


def test_a_kpi_with_mostly_infra_samples_shows_judge_unreliable() -> None:
    from lgcov.sampling import render_kpi_table

    cases = _cases(["pass", "timeout", "conn"])  # 2 of 3 judgments didn't run
    stats = kpi_stats(KPI_, 3, base=cases, new=cases)
    assert stats.outcome == "needs_human" and stats.judge_unreliable  # T150: 1 case
    assert "| ⚠️ judge unreliable: grounded (4 of 6 judgments didn't run) | | | | | |" in (
        render_kpi_table([stats])
    )
    steady = kpi_stats(KPI_, 3, base=_cases(["pass"] * 3), new=_cases(["pass"] * 3))
    assert not steady.judge_unreliable


def test_kpi_stats_counts_the_cases_each_side_lost() -> None:
    """The ruling on docs/design/gate-false-ship.md: a case scored on one side only is left
    out of the paired test, so the comment says how many each side lost."""
    base = _cases(["pass"], ["pass"], ["infra"], ["pass"], ["infra"])
    new = _cases(["infra"], ["pass"], ["pass"], ["infra"], ["infra"])
    stats = kpi_stats(KPI_, 1, base=base, new=new)
    assert (stats.lost_pr, stats.lost_base) == (2, 1)  # run-4, lost on both, is in neither


def test_a_case_only_one_side_ran_is_not_a_lost_result() -> None:
    base = _cases(["pass"], ["pass"])
    new = {"run-0": base["run-0"]}  # run-1 wasn't run on the PR: removed, not lost
    stats = kpi_stats(KPI_, 1, base=base, new=new)
    assert (stats.lost_pr, stats.lost_base) == (0, 0)


def test_the_gate_table_names_each_sides_lost_results() -> None:
    base, new = _drop(200, 20)
    for i in (0, 1, 199):
        new[f"run-{i}"] = judge_samples(Scripted(["infra"]), {}, {}, 1)
    lines = render_gate_table([kpi_stats(KPI_, 1, base, new)])
    row = "| ⚠️ lost results: grounded, 3 on the PR side and 0 on the base side, left out of Δ |"
    assert row + " |" * 10 in lines
    assert not any(
        "lost results" in line for line in render_gate_table([kpi_stats(KPI_, 1, *_drop(200, 20))])
    )


def _losing(
    n: int, pr_lost: int, base_lost: int = 0
) -> tuple[dict[str, tuple[Sample, ...]], dict[str, tuple[Sample, ...]]]:
    """n cases that pass on both sides, but the PR side lost the first pr_lost results and the
    base side the last base_lost."""
    base = _cases(*[["pass"]] * (n - base_lost), *[["infra"]] * base_lost)
    new = _cases(*[["infra"]] * pr_lost, *[["pass"]] * (n - pr_lost))
    return base, new


def test_a_pr_side_that_lost_too_many_more_results_cant_ship() -> None:
    """The interim rule (docs/design/gate-false-ship.md, ruling 4): more PR-side losses than
    base-side ones by over half the margin's worth of the cases both sides ran, at least 2,
    and the KPI can't SHIP. 200 cases: the tolerance is 5."""
    assert kpi_stats(KPI_, 1, *_losing(200, 0)).decision == "SHIP"
    assert kpi_stats(KPI_, 1, *_losing(200, 5)).decision == "SHIP"
    stats = kpi_stats(KPI_, 1, *_losing(200, 6))
    assert (stats.decision, stats.outcome) == ("INCONCLUSIVE", "needs_human")
    assert lost_too_many(stats)


def test_losses_on_both_sides_cancel_and_the_floor_is_two_cases() -> None:
    assert kpi_stats(KPI_, 1, *_losing(200, 8, base_lost=4)).decision == "SHIP"  # excess 4
    assert kpi_stats(KPI_, 1, *_losing(100, 2)).decision == "SHIP"  # 98 identical cases
    assert kpi_stats(KPI_, 1, *_losing(100, 3)).decision == "INCONCLUSIVE"  # over 2.5


def test_the_interim_rule_never_touches_a_block() -> None:
    base, new = _drop(200, 20)
    for i in range(190, 200):
        new[f"run-{i}"] = judge_samples(Scripted(["infra"]), {}, {}, 1)
    assert kpi_stats(KPI_, 1, base, new).decision == "BLOCK"


def test_the_lost_results_row_says_when_the_kpi_cant_ship() -> None:
    lines = render_gate_table([kpi_stats(KPI_, 1, *_losing(200, 6))])
    row = (
        "| ⚠️ lost results: grounded, 6 on the PR side and 0 on the base side, left out of Δ;"
        " over the tolerance of 5, so it can't SHIP |"
    )
    assert row + " |" * 10 in lines


# T091 PR B: the paired gate. Holm across blocking KPIs, Benjamini-Hochberg across advisory.
def _drop(
    n: int, fails: int
) -> tuple[dict[str, tuple[Sample, ...]], dict[str, tuple[Sample, ...]]]:
    """n cases that all pass on base; the first `fails` of them fail on the PR."""
    return _cases(*[["pass"]] * n), _cases(*[["fail"]] * fails, *[["pass"]] * (n - fails))


def test_a_ten_point_drop_on_200_cases_blocks() -> None:
    base, new = _drop(200, 20)
    stats = kpi_stats(KPI_, 1, base, new)
    assert stats.paired is not None and stats.paired.delta == pytest.approx(-0.10)
    assert (stats.paired.n, stats.decision, stats.outcome) == (200, "BLOCK", "fail")
    assert gate_exit_code([stats]) == 1


def test_the_same_drop_on_10_cases_is_inconclusive_and_prints_the_required_n() -> None:
    base, new = _drop(10, 1)
    stats = kpi_stats(KPI_, 1, base, new)
    assert (stats.decision, stats.outcome) == ("INCONCLUSIVE", "needs_human")
    assert stats.paired is not None and stats.paired.required_n == 71  # Eq. 6, Δ = -0.10
    assert "| ⚠️ underpowered: need 61 more cases for grounded (N*=71) |" + " |" * 10 in (
        render_gate_table([stats])
    )
    assert gate_exit_code([stats]) == 0  # INCONCLUSIVE exits 0 by default...
    assert gate_exit_code([stats], inconclusive_blocks=True) == 1  # ...1 with the switch, never 2


# A/A footer: Wilson CI + source/date from a committed results file (T305 shape, T314 source).
def test_aa_false_alarms_print_the_wilson_ci() -> None:
    lo, hi = wilson(0, 12)
    assert lo == 0.0 and hi == pytest.approx(0.2425, abs=1e-4)
    measured = AaFalseAlarms(alarms=0, runs=12, date="2026-01-02", source="aa.json")
    assert aa_false_alarms(measured) == (
        "A/A: 0/12 false alarms (95% CI 0.00-0.24, source: aa.json, 2026-01-02)"
    )


def test_aa_false_alarms_with_no_runs_are_not_measured_never_zero() -> None:
    text = aa_false_alarms(None)
    assert text == "A/A: not measured"
    assert "0/" not in text


def test_aa_footer_from_fixture_file() -> None:
    """(a) Fixture A/A file → exact footer line with Wilson CI, source, and date."""
    loaded = load_aa_false_alarms(_FIXTURE_AA)
    assert loaded == AaFalseAlarms(alarms=1, runs=20, date="2026-01-02", source=str(_FIXTURE_AA))
    assert aa_false_alarms(loaded) == (
        f"A/A: 1/20 false alarms (95% CI 0.01-0.24, source: {_FIXTURE_AA}, 2026-01-02)"
    )
    lines = render_gate_table([kpi_stats(KPI_, 1, *_drop(10, 1))], aa=loaded)
    assert lines[5] == (
        f"A/A: 1/20 false alarms (95% CI 0.01-0.24, source: {_FIXTURE_AA}, 2026-01-02)"
    )


def test_aa_footer_missing_file_is_not_measured(tmp_path: Path) -> None:
    """(b) Missing file → not measured (never a guessed 0/… rate)."""
    missing = tmp_path / "no-aa-false-alarms.json"
    assert load_aa_false_alarms(missing) is None
    text = aa_false_alarms(None)
    assert text == "A/A: not measured"
    assert "0/" not in text
    lines = render_gate_table([kpi_stats(KPI_, 1, *_drop(10, 1))])
    assert "A/A: not measured" in lines
    assert not any("0/" in line and "false alarms" in line for line in lines)


def test_the_aa_line_sits_below_the_gate_table_after_a_blank_line() -> None:
    base, new = _drop(10, 1)
    lines = render_gate_table([kpi_stats(KPI_, 1, base, new)])
    assert lines[2:7] == [
        "| grounded | 10 | 100% | 90% | -0.10 [-0.40, +0.21] | 1.000 | 0.05 | 0.27 | 71 "
        "| ⚠️ INCONCLUSIVE | — |",
        "| ⚠️ underpowered: need 61 more cases for grounded (N*=71) |" + " |" * 10,
        "",  # without it, markdown reads the next line as one more table row
        "A/A: not measured",
        "",
    ]
    measured = AaFalseAlarms(alarms=1, runs=20, date="2026-01-02", source="aa.json")
    with_aa = render_gate_table([kpi_stats(KPI_, 1, base, new)], aa=measured)
    assert with_aa[5] == ("A/A: 1/20 false alarms (95% CI 0.01-0.24, source: aa.json, 2026-01-02)")


def test_the_aa_line_shows_with_no_underpowered_kpi() -> None:
    base, new = _drop(200, 20)
    lines = render_gate_table([kpi_stats(KPI_, 1, base, new)])
    assert not any("underpowered" in line for line in lines)
    assert lines[3:5] == ["", "A/A: not measured"]


def test_the_aa_line_shows_once_under_two_underpowered_kpis() -> None:
    base, new = _drop(10, 1)
    gated = gate_kpis([kpi_stats(KPI_, 1, base, new), kpi_stats(POLITE, 1, base, new)])
    lines = render_gate_table(gated)
    assert sum("underpowered" in line for line in lines) == 2
    assert sum(line.startswith("A/A:") for line in lines) == 1


def test_holm_stops_a_borderline_kpi_from_blocking() -> None:
    base, new = _drop(60, 6)  # exact McNemar p = 2 / 2**6 = 0.031: blocks on its own
    grounded = kpi_stats(KPI_, 1, base, new)
    assert grounded.decision == "BLOCK"
    same = _cases(*[["pass"]] * 60)
    gated = gate_kpis([grounded, kpi_stats(POLITE, 1, same, same)])
    assert [(s.kpi, s.decision, s.outcome) for s in gated] == [
        ("grounded", "INCONCLUSIVE", "needs_human"),
        ("polite", "INCONCLUSIVE", "needs_human"),  # T150: 60 identical cases, under 74
    ]
    assert gated[0].p_adjusted == pytest.approx(0.0625)  # Holm with m = 2
    assert gate_exit_code(gated) == 0


def test_an_advisory_kpi_never_blocks() -> None:
    base, new = _drop(200, 20)
    [advisory] = gate_kpis([kpi_stats(KPI_, 1, base, new)], advisory={"grounded"})
    assert (advisory.blocking, advisory.decision, advisory.outcome) == (
        False,
        "BLOCK",
        "needs_human",
    )
    assert gate_exit_code([advisory], inconclusive_blocks=True) == 0


def test_a_blocking_infra_error_exits_two_unless_another_kpi_blocks() -> None:
    infra = kpi_stats(KPI_, 1, base=_cases(["pass"]), new=_cases(["infra"]))
    assert (infra.outcome, infra.decision) == ("infra_error", None)
    assert gate_exit_code([infra]) == 2
    base, new = _drop(200, 20)
    assert gate_exit_code([infra, kpi_stats(POLITE, 1, base, new)]) == 1


def test_gate_table_row_has_n_rates_delta_ci_p_margin_mde_n_star_verdict_and_root() -> None:
    base, new = _drop(200, 20)
    stats = kpi_stats(KPI_, 1, base, new, case_roots={"run-0": "respond", "run-50": "plan"})
    lines = render_gate_table([stats])
    assert lines[:3] == [
        "| KPI | n | base | PR | Δ (95% CI) | p adj. | δ | MDE | N* | verdict | root |",
        "|---|---|---|---|---|---|---|---|---|---|---|",
        "| grounded | 200 | 100% | 90% | -0.10 [-0.15, -0.07] | <0.001 | 0.05 | 0.06 | 71 "
        "| 🔴 BLOCK | `respond` |",  # run-50 didn't change: its root isn't this KPI's
    ]


# T063 PR B: a flag-band judge can stop a PR only as INCONCLUSIVE.
def test_a_flag_band_caps_a_block_at_inconclusive_and_still_counts_as_blocking() -> None:
    base, new = _drop(200, 20)
    [flagged] = gate_kpis([kpi_stats(KPI_, 1, base, new)], flagged={"grounded"})
    assert (flagged.decision, flagged.outcome, flagged.blocking) == ("BLOCK", "needs_human", True)
    assert gate_exit_code([flagged]) == 0
    assert gate_exit_code([flagged], inconclusive_blocks=True) == 1
    table = "\n".join(render_gate_table([flagged]))
    assert "| grounded (flag) |" in table
    assert "⚠️ INCONCLUSIVE (judge band: flag)" in table


# T150: identical sides are evidence of no drop once the 3.69/n bound is under the margin.
def test_identical_sides_under_74_cases_say_how_many_they_need() -> None:
    same = _cases(*[["pass"]] * 50)
    stats = kpi_stats(KPI_, 1, same, same)
    assert (stats.decision, stats.outcome) == ("INCONCLUSIVE", "needs_human")
    table = "\n".join(render_gate_table([stats]))
    assert "| 0.05 | — | 74 | ⚠️ INCONCLUSIVE |" in table
    assert "| ⚠️ underpowered: need 24 more cases for grounded (N*=74) |" in table
    hundred = _cases(*[["pass"]] * 100)
    shipped = kpi_stats(KPI_, 1, hundred, hundred)
    assert (shipped.decision, shipped.outcome) == ("SHIP", "pass")


# T114: Holm's m is K_gate, the blocking KPIs the run judges, fixed before any p is seen.
TONE = KPI.binary("tone", "the answer keeps a calm tone", "Is the tone calm?")


def test_k_gate_one_blocks_where_k_gate_three_cannot() -> None:
    base, new = _drop(60, 6)  # exact McNemar p = 2 / 2**6 = 0.031
    same = _cases(*[["pass"]] * 60)
    kpis = [kpi_stats(KPI_, 1, base, new), *(kpi_stats(k, 1, same, same) for k in (POLITE, TONE))]
    one = gate_kpis(kpis, advisory={"polite", "tone"})  # lgcov.yaml's gate.advisory_kpis
    three = gate_kpis(kpis)
    assert (k_gate(one), one[0].decision) == (1, "BLOCK")
    assert one[0].p_adjusted == pytest.approx(0.03125)
    assert (k_gate(three), three[0].decision) == (3, "INCONCLUSIVE")
    assert three[0].p_adjusted == pytest.approx(0.09375)
    assert "Holm across the K_gate = 3 blocking KPIs" in "\n".join(render_gate_table(three))


def test_n_star_for_a_blocking_kpi_is_sized_at_alpha_over_k_gate() -> None:
    base, new = _drop(10, 1)  # T215: the 10-case drop above, N* = 71 on its own
    same = _cases(*[["pass"]] * 10)
    kpis = [kpi_stats(KPI_, 1, base, new), *(kpi_stats(k, 1, same, same) for k in (POLITE, TONE))]
    one, three = gate_kpis(kpis, advisory={"polite", "tone"}), gate_kpis(kpis)
    assert one[0].paired is not None and three[0].paired is not None
    assert one[0].paired.required_n == 71  # K_gate = 1: alpha as it is
    assert three[0].paired.required_n == required_n(1.0, 0.9, 0.0, alpha=0.05 / 3)
    assert (three[0].paired.required_n or 0) > 71
    assert three[0].paired.mde == one[0].paired.mde  # the MDE column stays at alpha
    table = "\n".join(render_gate_table(three))
    assert f"(N*={three[0].paired.required_n})" in table
    assert "α/K_gate for a blocking KPI" in table and "MDE stays at α" in table
    # gating again with the other KPIs advisory sizes it at alpha again
    again = gate_kpis(three, advisory={"polite", "tone"})[0].paired
    assert again is not None and again.required_n == 71


def test_a_blocking_kpi_with_no_paired_case_still_counts_in_k_gate() -> None:
    base, new = _drop(60, 6)
    unpaired = kpi_stats(POLITE, 1, {}, {})  # its node never ran: no case on either side
    gated = gate_kpis([kpi_stats(KPI_, 1, base, new), unpaired])
    assert (k_gate(gated), gated[0].decision, gated[1].decision) == (2, "INCONCLUSIVE", None)
    assert gated[0].p_adjusted == pytest.approx(0.0625)  # Holm with m = 2, not 1


def test_the_gate_table_says_what_ship_and_block_guarantee() -> None:
    base, new = _drop(60, 6)
    same = _cases(*[["pass"]] * 60)
    gated = gate_kpis([kpi_stats(KPI_, 1, base, new), kpi_stats(POLITE, 1, same, same)])
    assert render_gate_table(gated)[-1] == (
        "**What SHIP and BLOCK guarantee.** SHIP needs every blocking KPI (K_gate = 2) to pass "
        "its own non-inferiority test: its 95% CI rules out a drop of δ. Since all of them "
        "must pass, a wrong SHIP is no likelier than one KPI's wrong pass, 2.5% (one side of "
        "the 95% CI), however many KPIs there are. That makes SHIP an intersection-union "
        "test, which needs no multiplicity correction. BLOCK is a claim about one KPI, and "
        "every blocking KPI is another chance of a false alarm, so BLOCK p-values are "
        "Holm-corrected across all K_gate = 2: the chance of even one false BLOCK stays at "
        "α = 0.05. A node or slice group never goes further than its KPIs' own verdicts."
    )
    looser = render_gate_table(gated, alpha=0.1)[-1]  # the no-drop bound's side is α/2
    assert "one KPI's wrong pass, 5% (α/2), however" in looser and "α = 0.1." in looser
    [advisory] = gate_kpis([kpi_stats(KPI_, 1, base, new)], advisory={"grounded"})
    assert render_gate_table([advisory])[-1] == (
        "No KPI blocks this PR (K_gate = 0), so the gate makes no SHIP or BLOCK claim."
    )


def _scored(score: float) -> Sample:
    return Sample(score >= 0.5, 1.0, 0.0, score=score)


def _dropping(n: int, drops: int) -> tuple[dict[str, list[Sample]], dict[str, list[Sample]]]:
    base = {f"c{i}": [_scored(1.0)] for i in range(n)}
    new = {f"c{i}": [_scored(0.0 if i < drops else 1.0)] for i in range(n)}
    return base, new


def test_a_code_judge_names_the_cases_that_newly_fail_and_only_those() -> None:
    base = {
        "new": [_scored(1.0)],
        "old": [_scored(0.0)],
        "fixed": [_scored(0.0)],
        "ok": [_scored(1.0)],
    }
    new = {
        "new": [_scored(0.0)],
        "old": [_scored(0.0)],
        "fixed": [_scored(1.0)],
        "ok": [_scored(1.0)],
    }
    assert kpi_stats(KPI_, 1, base, new, code=True).new_failures == ("new",)
    # A model judge's drop stays the paired test's to weigh.
    assert kpi_stats(KPI_, 1, base, new).new_failures == ()


def test_every_judge_names_the_cases_this_pr_scores_lower_and_only_those() -> None:
    base = {"worse": [_scored(1.0)], "same": [_scored(1.0)], "better": [_scored(0.0)]}
    new = {"worse": [_scored(0.0)], "same": [_scored(1.0)], "better": [_scored(1.0)]}
    assert kpi_stats(KPI_, 1, base, new).worse == ("worse",)
    assert kpi_stats(KPI_, 1, base, new, code=True).worse == ("worse",)


@pytest.mark.parametrize(
    ("n", "decision"), [(8, "INCONCLUSIVE"), (200, "SHIP")], ids=["small suite", "large suite"]
)
def test_a_new_code_failure_fails_the_gate_whatever_the_test_says(n: int, decision: str) -> None:
    stats = kpi_stats(KPI_, 1, *_dropping(n, 1), code=True)
    assert stats.decision == decision
    assert gate_exit_code([stats]) == 1
    [advisory] = gate_kpis([stats], advisory={"grounded"})
    assert gate_exit_code([advisory], inconclusive_blocks=True) == 0  # the opt-out
    assert gate_exit_code([kpi_stats(KPI_, 1, *_dropping(n, 1))]) == 0  # a model judge


def test_the_gate_table_shows_a_new_failure_the_rounded_rates_hide() -> None:
    stats = kpi_stats(KPI_, 1, *_dropping(200, 1), code=True)
    table = "\n".join(render_gate_table([stats]))
    assert "| grounded | 200 | 100% | 100% |" in table  # 99.5% rounds up
    assert "| 🔴 new failure: grounded on 1 of 200 cases: `c0` |" in table
    [advisory] = gate_kpis([stats], advisory={"grounded"})
    assert "| ⚠️ new failure: grounded on 1 of 200 cases: `c0` |" in "\n".join(
        render_gate_table([advisory])
    )
    many = kpi_stats(KPI_, 1, *_dropping(200, 5), code=True)
    assert "on 5 of 200 cases: `c0`, `c1`, `c2` and 2 more |" in "\n".join(
        render_gate_table([many])
    )


# T186: the report names the cases a model judge scored lower, with what it said, so a
# maintainer can answer with `/lgcov override`.


def test_a_sample_keeps_the_judge_s_label() -> None:
    samples = judge_samples(Scripted(["pass", "infra", "fail"]), {}, {}, 3)
    assert [s.label for s in samples] == ["pass", "", "fail"]


def test_a_model_judged_kpi_keeps_each_case_s_labels_on_both_sides() -> None:
    base, new = _cases(["pass"], ["pass", "pass"]), _cases(["fail"], ["pass", "infra"])
    stats = kpi_stats(KPI_, 1, base=base, new=new)
    assert stats.case_labels == (
        ("run-0", ("pass",), ("fail",)),
        ("run-1", ("pass", "pass"), ("pass",)),
    )


def test_a_code_judge_keeps_no_labels() -> None:
    cases = _cases(["pass"], ["fail"])
    assert kpi_stats(KPI_, 1, base=cases, new=cases, code=True).case_labels == ()


def test_the_report_names_each_case_a_model_judge_scored_lower() -> None:
    base, new = _cases(["pass"], ["pass"], ["fail"]), _cases(["fail"], ["pass"], ["fail"])
    assert worse_case_lines([kpi_stats(KPI_, 1, base=base, new=new)]) == [
        "Cases this PR scored lower than the base, `grounded`: `run-0` (judge: fail; base: pass)."
    ]


def test_a_case_judged_k_times_shows_every_label() -> None:
    base, new = _cases(["pass", "pass", "pass"]), _cases(["fail", "pass", "fail"])
    line = worse_case_lines([kpi_stats(KPI_, 3, base=base, new=new)])[0]
    assert line.endswith("`run-0` (judge: fail, pass, fail; base: pass, pass, pass).")


def test_the_list_stops_at_10_cases() -> None:
    base, new = _cases(*[["pass"]] * 15), _cases(*[["fail"]] * 15)
    line = worse_case_lines([kpi_stats(KPI_, 1, base=base, new=new)])[0]
    assert line.count("(judge: fail; base: pass)") == 10 and line.endswith(" +5 more.")


def test_no_line_for_a_code_judge_or_a_kpi_no_case_got_worse() -> None:
    base, new = _cases(["pass"]), _cases(["fail"])
    same = kpi_stats(POLITE, 1, base=base, new=base)
    code = kpi_stats(KPI_, 1, base=base, new=new, code=True)
    assert worse_case_lines([same, code]) == []
