"""T195: a fail counts only when the reason is lexically grounded; else needs_human."""

from __future__ import annotations

import pytest

from lgcov.fail_grounding import (
    CLAIM_JACCARD,
    TOKEN_OVERLAP,
    ground_fail,
    report_and_notes,
)
from lgcov.judge_reason import JudgeReason, ReasonStepError
from lgcov.judges import KPI, FakeJudge, JudgeInfraError, Verdict
from lgcov.sampling import case_stats, judge_samples, kpi_stats

GROUNDED = KPI.binary(
    "grounded",
    "Every claim in the answer has a source.",
    "pass = every claim is cited; fail = any uncited claim",
)

# Synthetic only: no private bench text.
REPORT = "The crate held 17 red widgets. Rain fell after dusk."
NOTES = (
    "Unrelated weather remark without digits.\n"
    "The crate held 17 red widgets.\n"
    "Another remark about lunch."
)
CLAIM = "The crate held 17 red widgets."
EVIDENCE = "The crate held 17 red widgets."
# Smart quotes / dashes: same sentence, curly punctuation.
CURLY_NOTES = "The crate held 17 red widgets \u2014 \u201ctagged\u201d.\n"
CURLY_EVIDENCE = "The crate held 17 red widgets \u2014 \u201ctagged\u201d."


def _fail_reason(claim: str, evidence: str | None) -> JudgeReason:
    return {
        "verdict": "fail",
        "failing_claim": claim,
        "evidence_from_notes": evidence,
        "type": "unsupported",
    }


def _io(report: str = REPORT, notes: str = NOTES) -> tuple[dict[str, str], dict[str, str]]:
    return {"notes": notes}, {"report": report}


class _ReasonJudge:
    """Always fail with a scripted four-field reason (no network)."""

    def __init__(self, reason: JudgeReason) -> None:
        self.kpi = GROUNDED
        self._reason = reason

    def judge(self, node_input: dict[str, object], node_output: dict[str, object]) -> Verdict:
        del node_input, node_output
        return Verdict(self.kpi, "fail", 0.0, 1.0, {"reason": dict(self._reason)})


def test_claim_jaccard_threshold_is_ninety() -> None:
    assert CLAIM_JACCARD == 0.90
    assert TOKEN_OVERLAP == 0.6


def test_grounded_fail_stays_fail() -> None:
    result = ground_fail(_fail_reason(CLAIM, EVIDENCE), REPORT, NOTES)
    assert result.grounded is True
    assert result.verdict == "fail"
    assert result.reason == ""
    assert result.notes_line == 1
    inp, out = _io()
    [sample] = judge_samples(_ReasonJudge(_fail_reason(CLAIM, EVIDENCE)), inp, out, 1)
    assert sample.passed is False
    assert sample.label == "fail"
    assert sample.reason is not None
    assert sample.reason["failing_claim"] == CLAIM


def test_invented_failing_claim_is_needs_human() -> None:
    claim = "The crate held 99 blue balloons."
    result = ground_fail(_fail_reason(claim, EVIDENCE), REPORT, NOTES)
    assert result.grounded is False
    assert "failing_claim" in result.reason
    inp, out = _io()
    [sample] = judge_samples(_ReasonJudge(_fail_reason(claim, EVIDENCE)), inp, out, 1)
    assert sample.passed is None
    assert sample.label == "needs_human"
    assert sample.reason is not None
    assert sample.reason["failing_claim"] == claim


def test_evidence_not_in_notes_is_needs_human() -> None:
    evidence = "This evidence line is absent from the notes."
    result = ground_fail(_fail_reason(CLAIM, evidence), REPORT, NOTES)
    assert result.grounded is False
    assert "evidence" in result.reason
    inp, out = _io()
    [sample] = judge_samples(_ReasonJudge(_fail_reason(CLAIM, evidence)), inp, out, 1)
    assert sample.passed is None
    assert sample.label == "needs_human"


def test_evidence_verbatim_but_supported_elsewhere_is_needs_human() -> None:
    notes = "Cited weather remark.\nThe crate held 17 red widgets.\n"
    evidence = "Cited weather remark."
    result = ground_fail(_fail_reason(CLAIM, evidence), REPORT, notes)
    assert result.grounded is False
    assert "supported elsewhere" in result.reason
    assert "1" in result.reason  # line index, not the notes text
    assert CLAIM not in result.reason
    assert "widgets" not in result.reason
    inp, out = _io(notes=notes)
    [sample] = judge_samples(_ReasonJudge(_fail_reason(CLAIM, evidence)), inp, out, 1)
    assert sample.passed is None
    assert sample.label == "needs_human"


def test_fail_never_becomes_pass() -> None:
    invented = ground_fail(_fail_reason("not in the report at all", None), REPORT, NOTES)
    missing = ground_fail(_fail_reason(CLAIM, "absent evidence"), REPORT, NOTES)
    elsewhere = ground_fail(
        _fail_reason(CLAIM, "Cited weather remark."),
        REPORT,
        "Cited weather remark.\nThe crate held 17 red widgets.\n",
    )
    kept = ground_fail(_fail_reason(CLAIM, EVIDENCE), REPORT, NOTES)
    for result in (invented, missing, elsewhere, kept):
        verdict: str = result.verdict
        assert verdict in {"fail", "needs_human"}
        assert verdict != "pass"
    inp, out = _io()
    pass_samples = judge_samples(FakeJudge(GROUNDED, "pass"), inp, out, 1)
    assert pass_samples[0].passed is True
    assert pass_samples[0].label == "pass"
    fail_samples = judge_samples(_ReasonJudge(_fail_reason("invented claim", None)), inp, out, 1)
    assert fail_samples[0].passed is not True
    assert fail_samples[0].label != "pass"


def test_evidence_smart_quotes_and_dashes_match_without_casefold() -> None:
    report = "Tagged crate note."
    claim = "Tagged crate note."
    result = ground_fail(_fail_reason(claim, CURLY_EVIDENCE), report, CURLY_NOTES)
    assert result.grounded is True
    ascii_evidence = 'The crate held 17 red widgets - "tagged".'
    folded = ground_fail(_fail_reason(claim, ascii_evidence), report, CURLY_NOTES)
    assert folded.grounded is True
    # No casefold: different case is not the same evidence line.
    cased = ground_fail(
        _fail_reason(claim, "THE CRATE HELD 17 RED WIDGETS \u2014 \u201cTAGGED\u201d."),
        report,
        CURLY_NOTES,
    )
    assert cased.grounded is False
    assert "evidence" in cased.reason


def test_claim_accepts_jaccard_or_normalized_substring() -> None:
    # Substring of a report sentence (after NFKC + whitespace collapse).
    claim = "crate held 17 red"
    sub = ground_fail(_fail_reason(claim, EVIDENCE), REPORT, NOTES)
    assert sub.grounded is True
    # Ten shared tokens, one extra → Jaccard 10/11 ≈ 0.909 ≥ 0.90.
    long_report = "Alpha beta gamma delta epsilon zeta eta theta iota crate."
    long_notes = "Alpha beta gamma delta epsilon zeta eta theta iota crate.\n"
    near = "Alpha beta gamma delta epsilon zeta eta theta iota crate extra."
    jac = ground_fail(
        _fail_reason(near, "Alpha beta gamma delta epsilon zeta eta theta iota crate."),
        long_report,
        long_notes,
    )
    assert jac.grounded is True


def test_support_search_is_all_notes_lines_not_plus_minus_two() -> None:
    # Cited evidence on line 0; supporting line far below (index 6), outside ±2.
    notes = "Cited weather remark.\nL2.\nL3.\nL4.\nL5.\nL6.\nThe crate held 17 red widgets.\n"
    result = ground_fail(_fail_reason(CLAIM, "Cited weather remark."), REPORT, notes)
    assert result.grounded is False
    assert result.notes_line == 6
    assert "supported elsewhere" in result.reason
    assert "6" in result.reason


def test_fail_without_report_and_notes_is_not_rewritten() -> None:
    """Grounding applies only to a report↔notes pair, not generic node I/O."""
    [sample] = judge_samples(FakeJudge(GROUNDED, "fail"), {"q": "synthetic"}, {"a": "synthetic"}, 1)
    assert sample.passed is False
    assert sample.label == "fail"


def test_ungrounded_fail_does_not_count_as_kpi_fail() -> None:
    inp, out = _io()
    ungrounded = judge_samples(_ReasonJudge(_fail_reason("invented claim", None)), inp, out, 1)
    stats = case_stats("c0", ungrounded)
    assert stats.k == 0
    assert stats.infra == 0
    assert ungrounded[0].passed is None
    kpi = kpi_stats(GROUNDED, 1, {"c0": ungrounded}, {"c0": ungrounded})
    assert kpi.outcome != "fail"
    assert kpi.infra == 0
    assert kpi.fail_reasons == ()


def test_reason_step_error_stays_counted_fail_not_ungrounded(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """ReasonStepError keeps the fail sample; grounding does not rewrite it."""
    from lgcov.jev_judge import JevJudge

    class _Resp:
        def __init__(self, payload: dict[str, object]) -> None:
            self.status_code = 200
            self._payload = payload

        def json(self) -> dict[str, object]:
            return self._payload

    class _Client:
        def post(
            self,
            url: str,
            *,
            json: dict[str, object],
            timeout: float,
            headers: dict[str, str],
        ) -> _Resp:
            del json, timeout, headers
            if "chat/completions" in url:
                return _Resp({"choices": [{"message": {"content": "not-json"}}]})
            return _Resp(
                {
                    "answers": {
                        GROUNDED.name: {"type": "choice", "choice": "fail", "confidence": 0.9}
                    }
                }
            )

    monkeypatch.setenv("JEV_API_URL", "https://jev.example/v1/score")
    monkeypatch.setenv("JEV_API_KEY", "test-key")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-not-real")
    judge = JevJudge(
        GROUNDED,
        client=_Client(),
        model="jev-2026-10",
        reason_model="reason-test",
        reason_base_url="https://llm.example/v1",
    )
    inp, out = _io()
    [sample] = judge_samples(judge, inp, out, 1)
    assert sample.passed is False
    assert sample.label == "fail"
    assert sample.reason is None
    assert sample.error
    assert sample.label != "needs_human"
    with pytest.raises(JudgeInfraError) as raised:
        judge.judge(inp, out)
    assert isinstance(raised.value, ReasonStepError)
    assert raised.value.verdict.label == "fail"


def test_report_and_notes_read_named_fields() -> None:
    report, notes = report_and_notes({"notes": NOTES}, {"report": REPORT})
    assert report == REPORT
    assert notes == NOTES
