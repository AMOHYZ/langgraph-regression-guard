"""T195: a fail counts only when its reason is lexically grounded.

Deterministic: no LLM. Grounding may turn FAIL into needs_human; it never yields PASS.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Literal

from lgcov.judge_reason import JudgeReason

CLAIM_JACCARD = 0.90
TOKEN_OVERLAP = 0.6
_WS = re.compile(r"\s+")
_TOKEN = re.compile(r"\w+", re.UNICODE)
_NUM = re.compile(r"\d+(?:[./]\d+)*")
_MONTH = (
    r"(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|"
    r"Jul(?:y)?|Aug(?:ust)?|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|"
    r"Dec(?:ember)?)"
)
_NAMED_DATE = re.compile(rf"\b\d{{1,2}}\s+{_MONTH}\s+\d{{4}}\b", re.IGNORECASE)
_ISO_DATE = re.compile(r"\b\d{4}-\d{2}-\d{2}\b")
_NE = re.compile(r"\b(?:[A-Z][a-z]{2,}(?:\s+[A-Z][a-z]{2,})*|[A-Z]{2,})\b")
_NE_STOP = frozenset(
    {
        "The",
        "This",
        "That",
        "These",
        "Those",
        "And",
        "But",
        "For",
        "With",
        "From",
        "Into",
        "Not",
    }
)
_QUOTE_DASH = str.maketrans(
    {
        "\u2018": "'",
        "\u2019": "'",
        "\u201a": "'",
        "\u201b": "'",
        "\u201c": '"',
        "\u201d": '"',
        "\u201e": '"',
        "\u201f": '"',
        "\u2010": "-",
        "\u2011": "-",
        "\u2012": "-",
        "\u2013": "-",
        "\u2014": "-",
        "\u2015": "-",
        "\u2212": "-",
    }
)
_REPORT_KEYS = ("report", "final_report", "generated_report")
_NOTES_KEYS = ("notes", "research_notes", "gathered_notes")
_TEXT_KEYS = ("content", "text", "note", "body")


@dataclass(frozen=True)
class Grounding:
    grounded: bool
    reason: str = ""
    notes_line: int | None = None

    @property
    def verdict(self) -> Literal["fail", "needs_human"]:
        return "fail" if self.grounded else "needs_human"


def nfkc_ws(text: str) -> str:
    """NFKC + whitespace collapse. No casefold. Smart quotes/dashes fold to ASCII."""
    folded = unicodedata.normalize("NFKC", text).translate(_QUOTE_DASH)
    return _WS.sub(" ", folded).strip()


def tokens(text: str) -> frozenset[str]:
    return frozenset(_TOKEN.findall(nfkc_ws(text)))


def token_jaccard(left: str, right: str) -> float:
    a, b = tokens(left), tokens(right)
    if not a and not b:
        return 1.0
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def sentences(text: str) -> list[str]:
    parts = re.split(r"(?<=[.!?])\s+|\n+", text)
    return [p.strip() for p in parts if p.strip()]


def notes_lines(notes: str) -> list[str]:
    return notes.splitlines()


def claim_in_report(claim: str, report: str) -> bool:
    needle = nfkc_ws(claim)
    if not needle:
        return False
    for sent in sentences(report):
        hay = nfkc_ws(sent)
        if needle in hay or hay in needle:
            return True
        if token_jaccard(claim, sent) >= CLAIM_JACCARD:
            return True
    return False


def evidence_line_index(evidence: str | None, lines: Sequence[str]) -> int | None:
    if evidence is None:
        return None
    needle = nfkc_ws(evidence)
    if not needle:
        return None
    for i, line in enumerate(lines):
        hay = nfkc_ws(line)
        if not hay:
            continue
        if needle == hay or needle in hay or hay in needle:
            return i
    return None


def _numbers_dates(text: str) -> frozenset[str]:
    found = set(_NUM.findall(text))
    found.update(m.group(0) for m in _NAMED_DATE.finditer(text))
    found.update(m.group(0) for m in _ISO_DATE.finditer(text))
    return frozenset(found)


def _named_entities(text: str) -> frozenset[str]:
    return frozenset(m for m in _NE.findall(text) if m not in _NE_STOP)


def _supports_claim(claim: str, line: str) -> bool:
    if not nfkc_ws(line):
        return False
    claim_keys = _numbers_dates(claim) | _named_entities(claim)
    line_keys = _numbers_dates(line) | _named_entities(line)
    if claim_keys and line_keys and claim_keys & line_keys:
        return True
    return token_jaccard(claim, line) >= TOKEN_OVERLAP


def support_elsewhere(claim: str, lines: Sequence[str], cited: int) -> int | None:
    """Search every notes line except the cited evidence line. ±2 is not the window."""
    for i, line in enumerate(lines):
        if i == cited:
            continue
        if _supports_claim(claim, line):
            return i
    return None


def ground_fail(reason: JudgeReason, report: str, notes: str) -> Grounding:
    """FAIL stays FAIL only when claim and evidence are grounded and unique.

    Otherwise needs_human. Never pass.
    """
    claim = reason.get("failing_claim")
    evidence = reason.get("evidence_from_notes")
    if not isinstance(claim, str) or not nfkc_ws(claim):
        return Grounding(False, "ungrounded: failing_claim not in report")
    if not claim_in_report(claim, report):
        return Grounding(False, "ungrounded: failing_claim not in report")
    lines = notes_lines(notes)
    cited = evidence_line_index(evidence if isinstance(evidence, str) else None, lines)
    if cited is None:
        return Grounding(False, "ungrounded: evidence not in notes")
    other = support_elsewhere(claim, lines, cited)
    if other is not None:
        lo = max(0, other - 2)
        hi = min(len(lines) - 1, other + 2)
        return Grounding(
            False,
            f"ungrounded: supported elsewhere (line {other}, context {lo}-{hi})",
            other,
        )
    return Grounding(True, "", cited)


def _as_text(value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, list | tuple):
        return "\n".join(part for v in value if (part := _as_text(v)))
    if isinstance(value, Mapping):
        for key in _TEXT_KEYS:
            if key in value:
                return _as_text(value[key])
        return "\n".join(part for v in value.values() if (part := _as_text(v)))
    return ""


def _field(state: Mapping[str, object], keys: tuple[str, ...]) -> str:
    for key in keys:
        if key in state:
            text = _as_text(state[key])
            if text:
                return text
    return ""


def report_and_notes(
    node_input: Mapping[str, object], node_output: Mapping[str, object]
) -> tuple[str, str]:
    report = _field(node_output, _REPORT_KEYS) or _field(node_input, _REPORT_KEYS)
    notes = _field(node_input, _NOTES_KEYS) or _field(node_output, _NOTES_KEYS)
    return report, notes
