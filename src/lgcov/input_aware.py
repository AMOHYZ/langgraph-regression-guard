"""T343: score recorded reflect_on_summary steps with two input-aware checks.

Pinned source: langchain-ai/local-deep-researcher at
24db21faae75ccceb18b5a048e0416e2da45ab47. Each scored step must carry
input.research_topic, input.search_query, and output.search_query. Missing
keys raise; run inputs are not used as a substitute.

topic_overlap passes when the follow-up query shares at least MIN_SHARED_WORDS
tokens with research_topic. query_not_repeat passes when SequenceMatcher
similarity of the follow-up and the prior search_query is below MAX_SIMILARITY.
Outputs starting with FALLBACK_PREFIX are out of scope for both checks.
A check whose miss rate on in-scope steps is in [0.10, 0.60] is dropped;
thresholds stay fixed.
"""

from __future__ import annotations

import json
import re
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from difflib import SequenceMatcher
from pathlib import Path

PINNED = "24db21faae75ccceb18b5a048e0416e2da45ab47"
NODE = "reflect_on_summary"
FALLBACK_PREFIX = "Tell me more about "
MIN_SHARED_WORDS = 1
MAX_SIMILARITY = 0.8
DROP_LO = 0.10
DROP_HI = 0.60
_WORD = re.compile(r"[a-z0-9]+")


class MissingFieldError(ValueError):
    """A reflect_on_summary step is missing a required pinned field."""


@dataclass(frozen=True)
class OccurrenceTally:
    n_in_scope: int
    n_fallback: int
    topic_pass: int
    topic_fail: int
    repeat_pass: int
    repeat_fail: int
    shared_words: tuple[int, int, int, int]
    similarity_deciles: tuple[int, int, int, int, int, int, int, int, int, int]


@dataclass(frozen=True)
class CheckDecision:
    name: str
    n: int
    fails: int
    miss_rate: float | None
    dropped: bool


@dataclass(frozen=True)
class Report:
    fallback: int
    first: OccurrenceTally
    later: OccurrenceTally
    topic: CheckDecision
    repeat: CheckDecision


def words(text: str) -> frozenset[str]:
    return frozenset(_WORD.findall(text.casefold()))


def shared_word_count(left: str, right: str) -> int:
    return len(words(left) & words(right))


def similarity_ratio(left: str, right: str) -> float:
    return SequenceMatcher(None, left.casefold(), right.casefold()).ratio()


def _keys(value: object) -> str:
    if isinstance(value, Mapping):
        return ", ".join(sorted(str(k) for k in value))
    return type(value).__name__


def _require_mapping(value: object, where: str) -> Mapping[str, object]:
    if not isinstance(value, Mapping):
        raise MissingFieldError(f"{where} is {type(value).__name__}, not a mapping")
    return value


def _require_str(mapping: Mapping[str, object], key: str, where: str) -> str:
    if key not in mapping:
        raise MissingFieldError(f"{where}.{key} missing; keys: {_keys(mapping)}")
    value = mapping[key]
    if not isinstance(value, str):
        raise MissingFieldError(
            f"{where}.{key} is {type(value).__name__}, not str; keys: {_keys(mapping)}"
        )
    return value


def step_fields(step: Mapping[str, object]) -> tuple[str, str, str]:
    """Return (research_topic, prior search_query, output search_query) or raise."""
    raw_in = step.get("input")
    raw_out = step.get("output")
    inp = _require_mapping(raw_in, "input")
    out = _require_mapping(raw_out, "output")
    topic = _require_str(inp, "research_topic", "input")
    prior = _require_str(inp, "search_query", "input")
    query = _require_str(out, "search_query", "output")
    return topic, prior, query


def _empty_tally() -> OccurrenceTally:
    return OccurrenceTally(0, 0, 0, 0, 0, 0, (0, 0, 0, 0), (0, 0, 0, 0, 0, 0, 0, 0, 0, 0))


def _add(
    tally: OccurrenceTally,
    *,
    fallback: bool,
    shared: int = 0,
    ratio: float = 0.0,
    topic_ok: bool = False,
    repeat_ok: bool = False,
) -> OccurrenceTally:
    if fallback:
        return OccurrenceTally(
            tally.n_in_scope,
            tally.n_fallback + 1,
            tally.topic_pass,
            tally.topic_fail,
            tally.repeat_pass,
            tally.repeat_fail,
            tally.shared_words,
            tally.similarity_deciles,
        )
    buckets = list(tally.shared_words)
    buckets[min(shared, 3)] += 1
    deciles = list(tally.similarity_deciles)
    idx = 9 if ratio >= 1.0 else min(int(ratio * 10), 9)
    deciles[idx] += 1
    return OccurrenceTally(
        tally.n_in_scope + 1,
        tally.n_fallback,
        tally.topic_pass + int(topic_ok),
        tally.topic_fail + int(not topic_ok),
        tally.repeat_pass + int(repeat_ok),
        tally.repeat_fail + int(not repeat_ok),
        (buckets[0], buckets[1], buckets[2], buckets[3]),
        (
            deciles[0],
            deciles[1],
            deciles[2],
            deciles[3],
            deciles[4],
            deciles[5],
            deciles[6],
            deciles[7],
            deciles[8],
            deciles[9],
        ),
    )


def _decision(name: str, fails: int, n: int) -> CheckDecision:
    if n == 0:
        return CheckDecision(name, 0, 0, None, False)
    rate = fails / n
    dropped = DROP_LO <= rate <= DROP_HI
    return CheckDecision(name, n, fails, rate, dropped)


def score_recording(recording: Mapping[str, object]) -> Report:
    runs = recording.get("runs")
    if not isinstance(runs, list):
        raise MissingFieldError("recording has no runs list")
    first = _empty_tally()
    later = _empty_tally()
    fallback = 0
    topic_fails = 0
    repeat_fails = 0
    in_scope = 0
    for run in runs:
        if not isinstance(run, Mapping):
            raise MissingFieldError("run is not a mapping")
        steps = run.get("steps")
        if not isinstance(steps, list):
            raise MissingFieldError("run has no steps list")
        seen = 0
        for step in steps:
            if not isinstance(step, Mapping) or step.get("node") != NODE:
                continue
            seen += 1
            topic, prior, query = step_fields(step)
            is_fallback = query.startswith(FALLBACK_PREFIX)
            if is_fallback:
                fallback += 1
                if seen == 1:
                    first = _add(first, fallback=True)
                else:
                    later = _add(later, fallback=True)
                continue
            shared = shared_word_count(query, topic)
            ratio = similarity_ratio(query, prior)
            topic_ok = shared >= MIN_SHARED_WORDS
            repeat_ok = ratio < MAX_SIMILARITY
            in_scope += 1
            topic_fails += int(not topic_ok)
            repeat_fails += int(not repeat_ok)
            updated = _add(
                first if seen == 1 else later,
                fallback=False,
                shared=shared,
                ratio=ratio,
                topic_ok=topic_ok,
                repeat_ok=repeat_ok,
            )
            if seen == 1:
                first = updated
            else:
                later = updated
    return Report(
        fallback=fallback,
        first=first,
        later=later,
        topic=_decision("topic_overlap", topic_fails, in_scope),
        repeat=_decision("query_not_repeat", repeat_fails, in_scope),
    )


def _fmt_tally(title: str, tally: OccurrenceTally) -> list[str]:
    lines = [
        title,
        f"  in scope: {tally.n_in_scope}",
        f"  fallback (out of scope): {tally.n_fallback}",
        f"  topic_overlap pass/fail: {tally.topic_pass}/{tally.topic_fail}",
        f"  query_not_repeat pass/fail: {tally.repeat_pass}/{tally.repeat_fail}",
        f"  shared words 0: {tally.shared_words[0]}",
        f"  shared words 1: {tally.shared_words[1]}",
        f"  shared words 2: {tally.shared_words[2]}",
        f"  shared words 3+: {tally.shared_words[3]}",
    ]
    for i, count in enumerate(tally.similarity_deciles):
        lo = i / 10
        hi = 1.0 if i == 9 else (i + 1) / 10
        lines.append(f"  similarity {lo:.1f}-{hi:.1f}: {count}")
    return lines


def _fmt_decision(decision: CheckDecision) -> str:
    if decision.miss_rate is None:
        return f"{decision.name}: no in-scope steps"
    pct = f"{decision.miss_rate:.0%}"
    status = "DROP (miss rate in 10-60%; thresholds not tuned)" if decision.dropped else "keep"
    return f"{decision.name}: fail {decision.fails}/{decision.n} ({pct}); {status}"


def format_report(report: Report) -> str:
    lines = [
        f"T343 input-aware checks (pinned {PINNED[:7]})",
        f"defaults: shared words >= {MIN_SHARED_WORDS}, similarity < {MAX_SIMILARITY}",
        f"fallback outputs starting with {FALLBACK_PREFIX!r}: {report.fallback} (out of scope)",
        *_fmt_tally("first reflection", report.first),
        *_fmt_tally("2nd and later", report.later),
        _fmt_decision(report.topic),
        _fmt_decision(report.repeat),
    ]
    return "\n".join(lines) + "\n"


def load_recording(path: Path) -> Mapping[str, object]:
    raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise MissingFieldError(f"{path} is not a JSON object")
    return raw


def main(argv: Sequence[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) != 1:
        print("usage: python -m lgcov.input_aware CASSETTE.json", file=sys.stderr)
        return 2
    path = Path(args[0])
    try:
        report = score_recording(load_recording(path))
    except (OSError, json.JSONDecodeError, MissingFieldError) as exc:
        print(f"input-aware: {exc}", file=sys.stderr)
        return 1
    print(format_report(report), end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
