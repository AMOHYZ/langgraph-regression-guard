"""Bench-side evidence for failures an agent can catch before a case ends."""

from __future__ import annotations

import json
import os
import re
from contextlib import suppress
from dataclasses import asdict, dataclass
from pathlib import Path

ERRORS_ENV = "LGCOV_GROUNDING_ERRORS"
ERRORS_FILE = "grounding-errors.jsonl"
_CODES = {"G2", "PAGE_ERROR", "G1_AFTER_PAGE_ERROR"}
_PAYLOAD = re.compile(
    r"[\r\n<]|&lt;|\b(?:body|payload|raw_content|page_content)['\"]?\s*[:=]", re.I
)
_CREDENTIAL = re.compile(
    r"(?<=://)[^\s/@]+@|\b(?:bearer|basic)\s+[^\s,;]+|"
    r"\b(?:api[-_ ]?key|token|secret|password|credential)['\"]?\s*[:=]\s*"
    r"(?:\"[^\"]*\"|'[^']*'|[^\s&,;]+)|"
    r"\b(?:sk-[\w-]{10,}|gh[pousr]_\w{30,}|github_pat_\w{22,}|(?:AKIA|ASIA)[A-Z0-9]{16})",
    re.I,
)


@dataclass(frozen=True)
class GroundingError:
    code: str
    query: str = ""
    exception_type: str = ""
    message: str = ""


# The bench side runs one case at a time. Retain identities for nested wrappers in that case.
_seen: list[tuple[Exception, str]] = []


def start_case() -> None:
    _seen.clear()


def safe_diagnostic(text: str) -> str:
    prefix = _PAYLOAD.split(text, maxsplit=1)[0]
    return _CREDENTIAL.sub("[redacted]", prefix).strip()[:200]


def _append(path: str, error: GroundingError) -> None:
    ledger = Path(path)
    ledger.parent.mkdir(parents=True, exist_ok=True)
    with ledger.open("a", encoding="utf-8") as out:
        out.write(json.dumps(asdict(error)) + "\n")


def note_error(code: str, exc: Exception, query: str = "") -> None:
    if not (path := os.environ.get(ERRORS_ENV)) or any(exc is old for old, _ in _seen):
        return
    # Page exceptions can embed an entire response, even as plain text in their message.
    message = ""
    if code == "G2":
        with suppress(Exception):  # Some exception types cannot format their payload.
            message = safe_diagnostic(str(exc))
    _append(path, GroundingError(code, safe_diagnostic(query), type(exc).__name__, message))
    _seen.append((exc, code))


def note_miss_after_page_error(query: str) -> bool:
    path = os.environ.get(ERRORS_ENV)
    if not path or not any(code == "PAGE_ERROR" for _, code in _seen):
        return False
    _append(path, GroundingError("G1_AFTER_PAGE_ERROR", safe_diagnostic(query)))
    return True


def parse_errors(raw: object) -> tuple[GroundingError, ...]:
    if not isinstance(raw, list):
        raise ValueError("invalid grounding error list")
    errors: list[GroundingError] = []
    for entry in raw:
        match entry:
            case {
                "code": str(code),
                "query": str(query),
                "exception_type": str(kind),
                "message": str(message),
            } if code in _CODES:
                errors.append(
                    GroundingError(
                        code,
                        safe_diagnostic(query),
                        safe_diagnostic(kind),
                        safe_diagnostic(message) if code == "G2" else "",
                    )
                )
            case _:
                raise ValueError("invalid grounding error entry")
    return tuple(dict.fromkeys(errors))


def read_errors(path: Path) -> tuple[GroundingError, ...]:
    if not path.is_file():
        return ()
    return parse_errors(
        [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    )
