"""T195: structured fail reason, separate from the verdict choice question.

Jev's verdict question stays a choice enum. A fail then asks a second model (LLM
fallback today: Jev is choice-only) for four fields. A malformed reason is infra
for that step and must not invent a pass or change the already-decided verdict.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Literal, TypedDict

from lgcov.judges import KPI, JudgeInfraError, NodeState, Verdict

FAIL_REASON_TYPES = frozenset({"unsupported", "contradicted", "other"})
COMMENT_MAX = 160
_VERDICTS = frozenset({"pass", "fail"})


class JudgeReason(TypedDict):
    verdict: Literal["pass", "fail"]
    failing_claim: str | None
    evidence_from_notes: str | None
    type: Literal["unsupported", "contradicted", "other"] | None


class ReasonStepError(JudgeInfraError):
    """The reason step failed; `verdict` is the choice already returned."""

    def __init__(self, message: str, verdict: Verdict) -> None:
        super().__init__(message)
        self.verdict = verdict


def pass_reason() -> JudgeReason:
    return {
        "verdict": "pass",
        "failing_claim": None,
        "evidence_from_notes": None,
        "type": None,
    }


def with_pass_reason(verdict: Verdict) -> Verdict:
    raw = dict(verdict.raw)
    raw["reason"] = dict(pass_reason())
    return Verdict(verdict.kpi, verdict.label, verdict.score, verdict.confidence, raw)


def with_fail_reason(verdict: Verdict, reason: JudgeReason, source: str) -> Verdict:
    raw = dict(verdict.raw)
    raw["reason"] = dict(reason)
    raw["reason_source"] = source
    return Verdict(verdict.kpi, verdict.label, verdict.score, verdict.confidence, raw)


def parse_judge_reason(
    body: object, expected: Literal["pass", "fail"] | None = None
) -> JudgeReason:
    """Strict four-field reason. Never infers a pass from a missing or empty claim."""
    if not isinstance(body, dict):
        raise JudgeInfraError("reason: reply is not a JSON object")
    verdict = body.get("verdict")
    if verdict not in _VERDICTS:
        raise JudgeInfraError("reason: verdict must be pass or fail")
    if expected is not None and verdict != expected:
        raise JudgeInfraError(f"reason: verdict {verdict!r} does not match {expected}")
    claim = body.get("failing_claim")
    evidence = body.get("evidence_from_notes")
    kind = body.get("type")
    if claim is not None and not isinstance(claim, str):
        raise JudgeInfraError("reason: failing_claim must be a string or null")
    if evidence is not None and not isinstance(evidence, str):
        raise JudgeInfraError("reason: evidence_from_notes must be a string or null")
    if kind is not None and kind not in FAIL_REASON_TYPES:
        raise JudgeInfraError("reason: type must be unsupported, contradicted, other, or null")
    if verdict == "pass":
        if claim is not None or evidence is not None or kind is not None:
            raise JudgeInfraError("reason: pass keeps failing_claim, evidence, and type null")
        return pass_reason()
    if not isinstance(claim, str) or not claim.strip():
        raise JudgeInfraError("reason: failing_claim must be non-empty on fail")
    typed: Literal["unsupported", "contradicted", "other"] | None
    if kind is None:
        typed = None
    elif kind == "unsupported":
        typed = "unsupported"
    elif kind == "contradicted":
        typed = "contradicted"
    else:
        typed = "other"
    return {
        "verdict": "fail",
        "failing_claim": claim,
        "evidence_from_notes": evidence,
        "type": typed,
    }


def parse_llm_reason_content(
    content: object, expected: Literal["pass", "fail"] = "fail"
) -> JudgeReason:
    if isinstance(content, str):
        try:
            parsed: object = json.loads(content)
        except json.JSONDecodeError:
            raise JudgeInfraError("reason: reply is not JSON") from None
    else:
        parsed = content
    return parse_judge_reason(parsed, expected=expected)


def reason_from_raw(raw: Mapping[str, object]) -> JudgeReason | None:
    body = raw.get("reason")
    if not isinstance(body, dict):
        return None
    try:
        return parse_judge_reason(body)
    except JudgeInfraError:
        return None


def reason_chat_messages(
    kpi: KPI, node_input: NodeState, node_output: NodeState
) -> list[dict[str, str]]:
    """Prompt for the fail-reason step. Must not re-ask the verdict question."""
    types = ", ".join(sorted(FAIL_REASON_TYPES))
    return [
        {
            "role": "system",
            "content": (
                "The KPI verdict is already fail and must not be changed. "
                "Reply with JSON only: "
                '{"verdict": "fail", "failing_claim": non-empty string, '
                '"evidence_from_notes": string or null, '
                f'"type": one of [{types}] or null}}.'
            ),
        },
        {
            "role": "user",
            "content": (
                f"KPI: {kpi.name}\nDescription: {kpi.description}\nRubric: {kpi.rubric}\n\n"
                f"Node input:\n{json.dumps(node_input, default=str)}\n\n"
                f"Node output:\n{json.dumps(node_output, default=str)}"
            ),
        },
    ]


def fail_reason_comment_line(
    case_id: str, reason: JudgeReason | Mapping[str, object] | None
) -> str:
    """One public PR-comment line for a failing case, at most COMMENT_MAX characters."""
    kind: object = None if reason is None else reason.get("type")
    claim: object = None if reason is None else reason.get("failing_claim")
    line = f"`{case_id}` fail type={kind}"
    if isinstance(claim, str) and claim:
        line = f"{line}: {claim}"
    return line[:COMMENT_MAX]
