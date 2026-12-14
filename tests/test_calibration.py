"""T063: judge calibration against human labels (pure)."""

import json
from collections.abc import Sequence

import pytest

from lgcov.calibration import (
    Row,
    band,
    band_changes,
    bands_document,
    case_folds,
    cohen_kappa,
    cross_fit,
    filter_label_rows,
    fit_temperature,
    judge_bands,
    judge_stats,
    labels_needed,
    labels_needed_lines,
    moved_band,
    read_labels,
    recorded_bands,
    rows_from_overrides,
    saved_case_lines,
    tune_threshold,
    unknown_labeller_hint,
    upsert_case,
)


def _rows(pairs: list[tuple[str, str]], conf: float | None = None, form: str = "") -> list[Row]:
    return [Row(f"c{i}", "grounded", j, h, conf, form) for i, (j, h) in enumerate(pairs)]


def test_kappa_of_identical_labels_is_one_and_undefined_for_one_label_only() -> None:
    assert cohen_kappa([("pass", "pass"), ("fail", "fail"), ("pass", "pass")]) == 1.0
    assert cohen_kappa([("pass", "pass")] * 3) is None  # p_e = 1: no chance correction


def test_tpr_wilson_ci_for_9_of_10() -> None:
    # positive = a failure: TPR is the share of human-failed cases the judge also failed
    rows = _rows([("fail", "fail")] * 9 + [("pass", "fail")] + [("pass", "pass")] * 10)
    s = judge_stats("grounded", rows)
    assert (s.positives, s.negatives, s.tpr, s.tnr) == (10, 10, 0.9, 1.0)
    assert s.tpr_ci is not None and tuple(round(x, 2) for x in s.tpr_ci) == (0.60, 0.98)
    assert (s.prevalence, s.agreement) == (0.5, 0.95)


def test_kappa_ci_is_a_seeded_bootstrap_around_kappa() -> None:
    rows = _rows([("fail", "fail")] * 8 + [("pass", "fail")] * 2 + [("pass", "pass")] * 10)
    s = judge_stats("grounded", rows)
    assert s.kappa is not None and s.kappa_ci is not None
    assert s.kappa_ci[0] <= s.kappa <= s.kappa_ci[1]
    assert judge_stats("grounded", rows).kappa_ci == s.kappa_ci  # same seed, same interval


@pytest.mark.parametrize(("n", "half"), [(50, 0.22), (100, 0.16), (200, 0.11), (400, 0.08)])
def test_labels_needed_matches_the_anchors(n: int, half: float) -> None:
    needed = labels_needed(p_o=0.8, p_e=0.5, n=n)
    assert needed is not None and round(needed.half_width, 2) == half
    assert needed.n_for_010 == 246  # labels for a 95% CI of +-0.10 on kappa


def test_brier_and_reliability_bins_keep_the_pile_up_at_one() -> None:
    rows = [
        Row("a", "grounded", "fail", "fail", 0.62),
        Row("b", "grounded", "pass", "fail", 0.62),
        Row("c", "grounded", "pass", "pass", 1.0),
        Row("d", "grounded", "fail", "pass", 1.0),
    ]
    s = judge_stats("grounded", rows)
    # (0.62-1)^2 + (0.62-0)^2 + (1-1)^2 + (1-0)^2, over 4
    assert s.brier == pytest.approx((0.1444 + 0.3844 + 0 + 1) / 4)
    assert [(b.confidence, b.n, b.accuracy) for b in s.reliability] == [
        (0.62, 2, 0.5),
        (1.0, 2, 0.5),
    ]


def test_temperatures_are_fitted_per_question_form_and_never_pooled() -> None:
    yes_no = [(0.9, True)] * 9 + [(0.9, False)]  # 90% sure, 90% right: calibrated
    scale = [(0.9, True)] * 6 + [(0.9, False)] * 4  # 90% sure, 60% right: overconfident
    assert fit_temperature(yes_no) == pytest.approx(1.0, rel=1e-3)
    assert fit_temperature(scale) == pytest.approx(5.42, rel=1e-2)  # logit(.9) / logit(.6)
    rows = [
        Row(f"y{i}", "grounded", "pass" if ok else "fail", "pass", c, "yes_no")
        for i, (c, ok) in enumerate(yes_no)
    ]
    rows += [
        Row(f"s{i}", "grounded", "pass" if ok else "fail", "pass", c, "scale")
        for i, (c, ok) in enumerate(scale)
    ]
    temps = dict(judge_stats("grounded", rows).temperatures)
    assert temps["yes_no"] == pytest.approx(1.0, rel=1e-3)
    assert temps["scale"] == pytest.approx(5.42, rel=1e-2)


def test_threshold_tuning_needs_50_labels() -> None:
    few = [(0.9, True)] * 20 + [(0.1, False)] * 20
    assert tune_threshold(few) is None  # n = 40: too few labels to tune
    many = [(0.8, True)] * 35 + [(0.2, False)] * 30  # (P(fail) from the judge, human failed)
    t = tune_threshold(many)
    assert t is not None and t.cutoff == 0.8 and t.cv_balanced_accuracy == 1.0


def test_overrides_map_to_rows_and_older_records_are_counted_not_guessed() -> None:
    lines = [
        json.dumps(
            {
                "kpi": "grounded",
                "judge_label": "fail",
                "case_id": "run-0/answer",
                "human_label": 1.0,
                "node": "answer",
            }
        ),
        json.dumps({"kpi": "grounded", "judge_label": "pass", "human_label": 0.0, "node": "fmt"}),
        json.dumps({"human_label": 1.0, "node": "answer"}),  # before T063: no KPI, no judge label
        "",
    ]
    rows, skipped = rows_from_overrides(lines, {})
    assert rows == [
        Row("run-0/answer", "grounded", "fail", "pass"),
        Row("override-1", "grounded", "pass", "fail"),
    ]
    assert skipped == 1


def test_labels_csv_needs_its_columns_and_a_confidence_in_0_1() -> None:
    good = "case_id,judge_id,judge_label,human_label,judge_confidence,question_form\n"
    good += "c1,grounded,fail,fail,0.91,yes_no\nc2,grounded,pass,fail,,\n"
    assert read_labels(good) == [
        Row("c1", "grounded", "fail", "fail", 0.91, "yes_no"),
        Row("c2", "grounded", "pass", "fail"),
    ]
    with pytest.raises(ValueError, match=r"missing columns \['human_label'\]"):
        read_labels("case_id,judge_id,judge_label\nc1,grounded,fail\n")
    with pytest.raises(ValueError, match="line 2.*judge_confidence"):
        read_labels(
            "case_id,judge_id,judge_label,human_label,judge_confidence\nc1,g,fail,fail,1.5\n"
        )


def test_labels_outside_the_kpi_name_the_judge() -> None:
    with pytest.raises(ValueError, match="grounded.*'maybe'"):
        judge_stats("grounded", _rows([("maybe", "pass")]))


def test_schema2_label_with_empty_labeller_is_rejected() -> None:
    # Schema 2: header includes labeller; empty / missing cell is never guessed.
    header = "case_id,judge_id,judge_label,human_label,labeller\n"
    with pytest.raises(ValueError, match="line 2.*labeller"):
        read_labels(header + "c1,grounded,fail,fail,\n")
    with pytest.raises(ValueError, match="line 2.*labeller"):
        read_labels(header + "c1,grounded,fail,fail,robot\n")


def test_agent_labels_are_excluded_from_human_only_calibration() -> None:
    human = [Row(f"h{i}", "grounded", "fail", "fail", labeller="human") for i in range(8)] + [
        Row(f"h{i}", "grounded", "pass", "pass", labeller="human") for i in range(8, 16)
    ]
    agent = [Row(f"a{i}", "grounded", "pass", "fail", labeller="agent") for i in range(20)]
    rows = human + agent
    only_human = filter_label_rows(rows)
    assert [r.labeller for r in only_human] == ["human"] * 16
    s = judge_stats("grounded", only_human)
    assert s.n == 16 and s.kappa == 1.0
    with_agent = filter_label_rows(rows, include_agent_labels=True)
    assert len(with_agent) == 36
    assert judge_stats("grounded", with_agent).n == 36
    doc = json.loads(bands_document([s], None, labels_used="human-only"))
    assert (doc["version"], doc["labels_used"]) == (2, "human-only")


def test_old_labels_csv_loads_as_unknown_with_a_migration_hint() -> None:
    text = "case_id,judge_id,judge_label,human_label\nc1,grounded,fail,fail\n"
    text += "c2,grounded,pass,pass\n"
    rows = read_labels(text)
    assert [r.labeller for r in rows] == ["unknown", "unknown"]
    assert filter_label_rows(rows) == []
    assert filter_label_rows(rows, include_agent_labels=True) == []  # unknown always out
    hint = unknown_labeller_hint(rows)
    assert hint is not None and "never guessed" in hint and hint.startswith("2 labels")


# T063 PR B: bands, on the lower bounds of the TPR and TNR intervals.
def test_twenty_of_twenty_each_way_blocks() -> None:
    s = judge_stats("grounded", _rows([("fail", "fail")] * 20 + [("pass", "pass")] * 20))
    assert s.tpr_ci is not None and s.tpr_ci[0] > 0.80  # 0.84
    assert band(s) == "blocking"


def test_sixteen_of_twenty_is_a_flag_the_point_is_080_but_not_the_lower_bound() -> None:
    rows = _rows([("fail", "fail")] * 16 + [("pass", "fail")] * 4 + [("pass", "pass")] * 20)
    s = judge_stats("grounded", rows)
    assert s.tpr == 0.8 and s.tpr_ci is not None and s.tpr_ci[0] < 0.8
    assert band(s) == "flag"


def test_no_labels_or_a_point_rate_under_080_is_advisory() -> None:
    assert band(None) == "advisory"
    rows = _rows([("fail", "fail")] * 10 + [("pass", "fail")] * 10 + [("pass", "pass")] * 20)
    assert band(judge_stats("grounded", rows)) == "advisory"


def test_code_judges_block_and_unlabelled_model_judges_take_gate_uncalibrated() -> None:
    kinds = {"visits": "code", "tone": "fake", "grounded": "jev"}
    bands = judge_bands(kinds, None, None)
    assert bands.of == {"visits": "blocking", "tone": "advisory", "grounded": "advisory"}
    assert bands.uncalibrated == ("grounded", "tone")
    assert judge_bands(kinds, None, None, uncalibrated="flag").of["tone"] == "flag"


def test_a_jev_model_other_than_the_labels_caps_jev_judges_at_flag_with_a_warning() -> None:
    rows = _rows([("fail", "fail")] * 20 + [("pass", "pass")] * 20)
    doc = json.loads(bands_document([judge_stats("grounded", rows)], jev_model="jev-2026-10"))
    assert doc["judges"]["grounded"]["band"] == "blocking"
    same = judge_bands({"grounded": "jev"}, doc, "jev-2026-10")
    assert (same.of, same.warnings) == ({"grounded": "blocking"}, ())
    moved = judge_bands({"grounded": "jev"}, doc, "jev-2026-11")
    assert moved.of == {"grounded": "flag"}
    assert "jev-2026-11" in moved.warnings[0] and "jev-2026-10" in moved.warnings[0]


# T102: overrides move bands, through git; a band moves up only on enough agreed labels.
def _judge(caught: int, missed: int, cleared: int, alarms: int) -> list[Row]:
    rows = [("fail", "fail")] * caught + [("pass", "fail")] * missed
    return _rows(rows + [("pass", "pass")] * cleared + [("fail", "pass")] * alarms)


def test_twenty_agreeing_failures_raise_a_flag_judge_to_blocking() -> None:
    assert band(judge_stats("grounded", _judge(16, 1, 20, 0))) == "flag"
    s = judge_stats("grounded", _judge(16 + 20, 1, 20, 0))
    assert moved_band("flag", s) == "blocking"  # lower bounds 0.86 and 0.84; 36 and 20 agreed


def test_five_misses_lower_a_blocking_judge_to_flag_at_once() -> None:
    s = judge_stats("grounded", _judge(20, 5, 20, 0))  # TPR 0.80, lower bound 0.61
    assert moved_band("blocking", s) == "flag"


def test_a_band_moves_up_only_with_16_agreed_failures_and_16_agreed_passes() -> None:
    s = judge_stats("grounded", _judge(2, 0, 2, 0))
    assert band(s) == "flag"  # the point rates say flag...
    assert moved_band("advisory", s) == "advisory"  # ...but 2 and 2 is too few to move up


def test_the_band_change_line_names_the_judge_n_and_the_bound_that_moved() -> None:
    before = json.loads(bands_document([judge_stats("grounded", _judge(18, 2, 19, 1))], None))
    after = json.loads(bands_document([judge_stats("grounded", _judge(18, 5, 19, 1))], None))
    assert band_changes(before, after) == [
        "Judge `grounded`: flag → advisory (n 40 → 43, lower TPR 0.70 → 0.58)."
    ]
    assert band_changes(after, after) == []


def test_a_saved_case_appears_once_even_if_overridden_again() -> None:
    first = {"case_id": "run-0/respond", "human_label": "fail", "reviewer": "ahmed"}
    text = upsert_case("", first)
    text = upsert_case(text, {**first, "reviewer": "sara"})
    lines = [json.loads(line) for line in text.splitlines()]
    assert [(r["case_id"], r["reviewer"]) for r in lines] == [("run-0/respond", "sara")]


def test_saved_case_agreement_and_the_drift_line() -> None:
    assert saved_case_lines("grounded", 1, 3) == [
        "`grounded`: the judge agrees with the human on 1 of 3 saved cases."
    ]
    assert saved_case_lines("grounded", 1, 4)[1] == (
        "⚠️ `grounded`: judge drifting from human labels (1 of 4 saved cases agree)."
    )


def test_one_label_per_case_and_reviewer_the_latest_kept() -> None:
    record = {"kpi": "grounded", "judge_label": "pass", "case_id": "run-0/answer"}
    lines = [
        json.dumps({**record, "human_label": 1.0, "reviewer": "ahmed"}),
        json.dumps({**record, "human_label": 0.0, "reviewer": "ahmed"}),  # ahmed again: replaces
        json.dumps({**record, "human_label": 0.0, "reviewer": "sara"}),  # a second reviewer counts
    ]
    rows, skipped = rows_from_overrides(lines, {})
    assert [r.human_label for r in rows] == ["fail", "fail"] and skipped == 0


# T125: cross-fitting. Folds are split by case, so a case with several rows (one per judge,
# question form or sample) never has a row on both sides of a fold.
def _repeated(cases: int, rows_per_case: int) -> list[str]:
    return [f"case-{c:02d}" for c in range(cases) for _ in range(rows_per_case)]


def test_no_case_is_on_both_sides_of_a_fold_and_every_row_is_validated_once() -> None:
    ids = _repeated(cases=23, rows_per_case=3)
    folds = case_folds(ids, folds=5, seed=7)
    assert len(folds) == 5
    for fold in folds:
        fit, validate = {ids[i] for i in fold.fit}, {ids[i] for i in fold.validate}
        assert fit and validate and not fit & validate
        assert sorted((*fold.fit, *fold.validate)) == list(range(len(ids)))
    assert sorted(i for fold in folds for i in fold.validate) == list(range(len(ids)))


def test_folds_are_seeded_and_follow_the_case_not_the_row_order() -> None:
    ids = _repeated(cases=12, rows_per_case=2)
    assert case_folds(ids, seed=1) == case_folds(ids, seed=1)
    assert case_folds(ids, seed=1) != case_folds(ids, seed=2)

    def held_out(order: list[str]) -> set[frozenset[str]]:
        return {frozenset(order[i] for i in fold.validate) for fold in case_folds(order, seed=1)}

    assert held_out(ids) == held_out(ids[::-1])  # the same cases are held out together


def test_folds_need_at_least_two_and_a_case_for_each() -> None:
    with pytest.raises(ValueError, match="4 cases"):
        case_folds(_repeated(cases=4, rows_per_case=5), folds=5)
    with pytest.raises(ValueError, match="at least 2 folds"):
        case_folds(_repeated(cases=4, rows_per_case=1), folds=1)


def test_a_label_never_reaches_both_the_fit_and_the_estimate_of_its_fold() -> None:
    ids = _repeated(cases=30, rows_per_case=2)
    scored = [(0.6 + 0.3 * (i % 3 == 0), i % 4 != 0) for i in range(len(ids))]
    seen: list[tuple[list[int], list[int]]] = []

    def fit(rows: Sequence[tuple[int, tuple[float, bool]]]) -> float:
        seen.append(([i for i, _ in rows], []))
        return fit_temperature([s for _, s in rows])

    def estimate(t: float, rows: Sequence[tuple[int, tuple[float, bool]]]) -> float:
        seen[-1][1].extend(i for i, _ in rows)
        return t

    numbered = list(enumerate(scored))
    before = cross_fit(ids, numbered, fit, estimate, seed=3)
    for fitted, validated in seen:  # no row, and no case, on both sides
        assert not {ids[i] for i in fitted} & {ids[i] for i in validated}
    # change one label: only the folds that fit on it may move, never the one validating it
    row = case_folds(ids, seed=3)[0].validate[0]
    numbered[row] = (row, (scored[row][0], not scored[row][1]))
    after = cross_fit(ids, numbered, fit, estimate, seed=3)
    assert after[0] == before[0]
    assert all(a != b for a, b in zip(after[1:], before[1:], strict=True))


# T187: what a judge that can't block still needs, the band rule first and kappa second.
def _needs(entry: dict[str, object] | None, kind: str = "jev") -> list[str]:
    doc = {"version": 1, "jev_model": None, "judges": {"tone": entry} if entry else {}}
    kinds = {"tone": kind, "visits": "code"}
    return labels_needed_lines(judge_bands(kinds, doc, None), doc, kinds)


def test_bands_json_records_the_agreed_counts_and_a_reader_ignores_keys_it_does_not_know() -> None:
    doc = json.loads(bands_document([judge_stats("grounded", _judge(11, 2, 14, 1))], None))
    entry = doc["judges"]["grounded"]
    assert (entry["agreed_failures"], entry["agreed_passes"]) == (11, 14)
    entry["a_key_from_a_newer_lgcov"] = 1  # the base's lgcov reads the PR's file
    assert recorded_bands(doc)[0] == {"grounded": entry["band"]}


def test_the_labels_line_leads_with_the_agreed_counts_then_the_kappa_gap() -> None:
    entry: dict[str, object] = {"band": "advisory", "n": 46, "labels_for_kappa_010": 107}
    assert _needs({**entry, "agreed_failures": 11, "agreed_passes": 14}) == [
        "- `tone` (advisory): needs 5 more agreed failures (11 of 16) and 2 more agreed passes "
        "(14 of 16); κ ±0.10: 61 more labels (46 of 107)."
    ]
    assert _needs({**entry, "agreed_failures": 16, "agreed_passes": 3, "n": 120}) == [
        "- `tone` (advisory): needs 13 more agreed passes (3 of 16)."
    ]


def test_a_judge_with_both_counts_gets_no_needs_line_its_rates_hold_it_back() -> None:
    entry: dict[str, object] = {"band": "flag", "n": 46, "labels_for_kappa_010": 107}
    assert _needs({**entry, "agreed_failures": 18, "agreed_passes": 16}) == [
        "- `tone` (flag): has 16 agreed failures and 16 agreed passes; held by its TPR and TNR "
        "lower bounds, which must both reach 0.80; κ ±0.10: 61 more labels (46 of 107)."
    ]


def test_an_unlabelled_judge_and_a_bands_json_without_the_counts() -> None:
    assert _needs(None, "fake") == [
        "- `tone` (advisory): no labels yet; needs 16 agreed failures and 16 agreed passes."
    ]
    assert _needs({"band": "flag", "n": 40, "labels_for_kappa_010": 107}) == [
        "- `tone` (flag): κ ±0.10: 67 more labels (40 of 107); run `lgcov calibrate` to see "
        "the agreed counts."
    ]
    assert _needs({"band": "flag", "n": 40, "labels_for_kappa_010": None}) == [
        "- `tone` (flag): run `lgcov calibrate` to see the agreed counts."
    ]


def test_blocking_code_and_model_capped_judges_get_no_labels_line() -> None:
    assert _needs({"band": "blocking", "n": 40, "agreed_failures": 20, "agreed_passes": 20}) == []
    doc = {"jev_model": "jev-2026-10", "judges": {"tone": {"band": "blocking", "n": 40}}}
    capped = judge_bands({"tone": "jev"}, doc, "jev-2026-11")
    assert capped.of == {"tone": "flag"}  # recalibration lifts it, not labels
    assert labels_needed_lines(capped, doc, {"tone": "jev"}) == []
