"""T195: structured fail reason is a second step; the verdict choice payload stays frozen."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from lgcov.jev_judge import JevJudge
from lgcov.judge_reason import (
    FAIL_REASON_TYPES,
    JudgeReason,
    ReasonStepError,
    fail_reason_comment_line,
    parse_judge_reason,
)
from lgcov.judges import KPI, FakeJudge, JudgeInfraError
from lgcov.sampling import Sample, fail_reason_lines, judge_samples, kpi_stats

GOLDEN = Path(__file__).parent / "fixtures" / "jev_choice_payload.golden.json"

GROUNDED = KPI.binary(
    "grounded",
    "Every claim in the answer has a source.",
    "pass = every claim is cited; fail = any uncited claim",
)


def _reason_fields(raw: dict[str, Any]) -> JudgeReason:
    body = raw["reason"]
    assert isinstance(body, dict)
    return parse_judge_reason(body)


# --- (a) fake fail → 4 fields, failing_claim not empty ---


def test_fake_fail_reason_has_four_fields() -> None:
    verdict = FakeJudge(GROUNDED, "fail").judge({"q": "synthetic"}, {"a": "synthetic"})
    reason = _reason_fields(verdict.raw)
    assert set(reason) == {"verdict", "failing_claim", "evidence_from_notes", "type"}
    assert reason["verdict"] == "fail"
    assert reason["failing_claim"]
    assert reason["type"] in FAIL_REASON_TYPES or reason["type"] is None


# --- (b) pass → last three null; no reason API call ---


def test_fake_pass_reason_nulls_and_makes_no_reason_call() -> None:
    verdict = FakeJudge(GROUNDED, "pass").judge({"q": "synthetic"}, {"a": "synthetic"})
    reason = _reason_fields(verdict.raw)
    assert reason["verdict"] == "pass"
    assert reason["failing_claim"] is None
    assert reason["evidence_from_notes"] is None
    assert reason["type"] is None
    assert "reason_source" not in verdict.raw


class _FakeResponse:
    def __init__(self, payload: dict[str, Any], status_code: int = 200) -> None:
        self.status_code = status_code
        self._payload = payload

    def json(self) -> dict[str, Any]:
        return self._payload


class _RecordingClient:
    """Each post pops a queued response; records every JSON body."""

    def __init__(self, outcomes: list[_FakeResponse]) -> None:
        self._outcomes = outcomes
        self.payloads: list[dict[str, Any]] = []
        self.urls: list[str] = []

    def post(
        self,
        url: str,
        *,
        json: dict[str, Any],
        timeout: float,
        headers: dict[str, str],
    ) -> _FakeResponse:
        self.urls.append(url)
        self.payloads.append(json)
        return self._outcomes.pop(0)


def _choice_body(label: str, confidence: float = 0.9) -> dict[str, Any]:
    return {
        "answers": {
            GROUNDED.name: {
                "type": "choice",
                "choice": label,
                "confidence": confidence,
            }
        }
    }


def _set_jev(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("JEV_API_URL", "https://jev.example/v1/score")
    monkeypatch.setenv("JEV_API_KEY", "test-key")


def test_jev_pass_posts_only_the_choice_question(monkeypatch: pytest.MonkeyPatch) -> None:
    _set_jev(monkeypatch)
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-not-real")
    client = _RecordingClient([_FakeResponse(_choice_body("pass"))])
    judge = JevJudge(
        GROUNDED,
        client=client,
        model="jev-2026-10",
        reason_model="reason-test",
        reason_base_url="https://llm.example/v1",
    )
    verdict = judge.judge({"q": "x"}, {"a": "y"})
    assert verdict.label == "pass"
    assert len(client.payloads) == 1
    reason = _reason_fields(verdict.raw)
    assert reason["failing_claim"] is None
    assert reason["evidence_from_notes"] is None
    assert reason["type"] is None


def test_jev_choice_payload_is_byte_identical_to_the_golden(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _set_jev(monkeypatch)
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-not-real")
    client = _RecordingClient([_FakeResponse(_choice_body("pass"))])
    JevJudge(
        GROUNDED,
        client=client,
        model="jev-2026-10",
        reason_model="reason-test",
        reason_base_url="https://llm.example/v1",
    ).judge({"q": "x"}, {"a": "y"})
    expected = GOLDEN.read_text(encoding="utf-8")
    assert json.dumps(client.payloads[0], indent=2) + "\n" == expected
    assert json.dumps(client.payloads[0]) == json.dumps(json.loads(expected))


# --- (c) malformed reason → JudgeInfraError, never silent pass; keep fail ---


def _reason_chat(content: str) -> dict[str, Any]:
    return {"choices": [{"message": {"content": content}}]}


def test_malformed_reason_is_infra_and_does_not_invent_a_pass(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _set_jev(monkeypatch)
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-not-real")
    client = _RecordingClient(
        [
            _FakeResponse(_choice_body("fail")),
            _FakeResponse(_reason_chat("not-json")),
        ]
    )
    judge = JevJudge(
        GROUNDED,
        client=client,
        model="jev-2026-10",
        reason_model="reason-test",
        reason_base_url="https://llm.example/v1",
    )
    with pytest.raises(JudgeInfraError, match="reason") as raised:
        judge.judge({"q": "x"}, {"a": "y"})
    assert not isinstance(raised.value, ReasonStepError) or raised.value.verdict.label == "fail"
    assert isinstance(raised.value, ReasonStepError)
    assert raised.value.verdict.label == "fail"
    assert raised.value.verdict.score == 0.0


def test_bad_choice_label_is_judge_infra_error(monkeypatch: pytest.MonkeyPatch) -> None:
    _set_jev(monkeypatch)
    client = _RecordingClient([_FakeResponse(_choice_body("awful"))])
    with pytest.raises(JudgeInfraError, match="grounded"):
        JevJudge(GROUNDED, client=client).judge({"q": "x"}, {"a": "y"})


def test_parse_judge_reason_rejects_empty_failing_claim() -> None:
    with pytest.raises(JudgeInfraError, match="failing_claim"):
        parse_judge_reason(
            {
                "verdict": "fail",
                "failing_claim": "",
                "evidence_from_notes": "notes",
                "type": "unsupported",
            }
        )


def test_reason_that_claims_pass_on_a_fail_is_infra() -> None:
    with pytest.raises(JudgeInfraError, match="verdict"):
        parse_judge_reason(
            {
                "verdict": "pass",
                "failing_claim": None,
                "evidence_from_notes": None,
                "type": None,
            },
            expected="fail",
        )


def test_jev_fail_records_llm_reason_without_changing_the_choice_payload(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _set_jev(monkeypatch)
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-not-real")
    reason_json = json.dumps(
        {
            "verdict": "fail",
            "failing_claim": "synthetic claim X is not in the notes",
            "evidence_from_notes": "notes list Y, not X",
            "type": "unsupported",
        }
    )
    client = _RecordingClient(
        [
            _FakeResponse(_choice_body("fail")),
            _FakeResponse(_reason_chat(reason_json)),
        ]
    )
    verdict = JevJudge(
        GROUNDED,
        client=client,
        model="jev-2026-10",
        reason_model="reason-test",
        reason_base_url="https://llm.example/v1",
    ).judge({"q": "x"}, {"a": "y"})
    assert verdict.label == "fail"
    assert verdict.raw["choice"] == "fail"
    assert verdict.raw["reason_source"] == "llm"
    assert _reason_fields(verdict.raw)["failing_claim"] == "synthetic claim X is not in the notes"
    expected = json.loads(GOLDEN.read_text(encoding="utf-8"))
    expected["questions"]["grounded"]  # frozen shape
    assert client.payloads[0] == json.loads(GOLDEN.read_text(encoding="utf-8"))
    assert "choice" not in json.dumps(client.payloads[1].get("messages", client.payloads[1]))
    assert client.urls[1].endswith("/chat/completions")


def test_judge_samples_keeps_the_fail_reason() -> None:
    samples = judge_samples(FakeJudge(GROUNDED, "fail"), {"q": "s"}, {"a": "s"}, 1)
    assert samples[0].passed is False
    assert samples[0].reason is not None
    assert samples[0].reason["failing_claim"]


def test_judge_samples_keeps_fail_when_reason_step_errors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _set_jev(monkeypatch)
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-not-real")
    client = _RecordingClient(
        [
            _FakeResponse(_choice_body("fail")),
            _FakeResponse(_reason_chat("{")),
        ]
    )
    judge = JevJudge(
        GROUNDED,
        client=client,
        model="jev-2026-10",
        reason_model="reason-test",
        reason_base_url="https://llm.example/v1",
    )
    [sample] = judge_samples(judge, {"q": "x"}, {"a": "y"}, 1)
    assert sample.passed is False
    assert sample.label == "fail"
    assert sample.reason is None
    assert sample.error


def test_a_failing_case_gets_one_short_pr_comment_line() -> None:
    inp = {"notes": "notes do not contain that synthetic claim"}
    out = {"report": "synthetic claim is not supported by the notes"}
    samples = judge_samples(FakeJudge(GROUNDED, "fail"), inp, out, 1)
    assert samples[0].passed is False
    stats = kpi_stats(GROUNDED, 1, {"c0": samples}, {"c0": samples})
    [line] = fail_reason_lines([stats])
    assert line.startswith("`c0` fail")
    assert len(line) <= 160
    assert fail_reason_comment_line("c0", samples[0].reason) == line


def test_pass_cases_add_no_fail_reason_comment_line() -> None:
    samples = judge_samples(FakeJudge(GROUNDED, "pass"), {"q": "s"}, {"a": "s"}, 1)
    stats = kpi_stats(GROUNDED, 1, {"c0": samples}, {"c0": samples})
    assert fail_reason_lines([stats]) == []


def test_comment_line_uses_only_type_and_synthetic_claim() -> None:
    reason: JudgeReason = {
        "verdict": "fail",
        "failing_claim": "synthetic claim",
        "evidence_from_notes": "synthetic notes span",
        "type": "contradicted",
    }
    line = fail_reason_comment_line("R6", reason)
    assert line == "`R6` fail type=contradicted: synthetic claim"
    assert len(line) <= 160
    padded: JudgeReason = {
        "verdict": "fail",
        "failing_claim": "x" * 200,
        "evidence_from_notes": None,
        "type": "other",
    }
    assert len(fail_reason_comment_line("case", padded)) == 160


def test_scripted_sample_reason_round_trip() -> None:
    """A Sample built without a reason still type-checks and stays empty."""
    blank = Sample(True, 1.0, 0.0, score=1.0, label="pass")
    assert blank.reason is None
