"""T343: score recorded reflect_on_summary steps with two input-aware checks.

Pinned source: langchain-ai/local-deep-researcher at
24db21faae75ccceb18b5a048e0416e2da45ab47. Each scored step must carry
input.research_topic, input.search_query, and output.search_query. Missing
keys raise; run inputs are not used as a substitute.

topic_overlap passes when the follow-up query shares at least MIN_SHARED_WORDS
tokens with research_topic. query_not_repeat passes when SequenceMatcher
similarity of the follow-up and the prior search_query is below MAX_SIMILARITY.
Outputs starting with FALLBACK_PREFIX are out of scope for both checks.
A check is a candidate only if its miss rate on in-scope steps is in
[0.10, 0.60] inclusive. Outside that band it is DROP. Thresholds stay
fixed. A check is kept only after Ahmed agrees on the 10 hand-read cases;
this module cannot mark a check kept.
"""

from __future__ import annotations

import argparse
import json
import random
import re
import sys
from collections.abc import Callable, Mapping, Sequence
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
SAMPLE_SEED = 343
SAMPLE_PER_SIDE = 5
SAMPLE_N = 10
_WORD = re.compile(r"[a-z0-9]+")
CANDIDATE = "candidate (in 10-60%; needs the 10-case read)"
DROP = "DROP (outside 10-60%; thresholds not tuned)"
KEEP_RULE = (
    "A check is a candidate only if its base miss rate on in-scope steps is in "
    "[0.10, 0.60] inclusive. Outside that band it is DROP. Thresholds stay "
    "untouched. A check is KEPT only after Ahmed agrees on the 10 hand-read "
    "cases; the code cannot mark it kept."
)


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
class SampleRow:
    topic: str
    prior: str
    query: str
    verdict: str
    sampled_as: str


@dataclass(frozen=True)
class ScoredStep:
    topic: str
    prior: str
    query: str
    topic_ok: bool
    repeat_ok: bool


@dataclass(frozen=True)
class CheckDecision:
    name: str
    n: int
    fails: int
    miss_rate: float | None
    in_band: bool
    sample: tuple[SampleRow, ...]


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


def _row(step: ScoredStep, *, ok: bool) -> SampleRow:
    side = "pass" if ok else "fail"
    return SampleRow(step.topic, step.prior, step.query, side, side)


def sample_check(
    steps: Sequence[ScoredStep],
    *,
    passed: Callable[[ScoredStep], bool],
    seed: int = SAMPLE_SEED,
) -> tuple[SampleRow, ...]:
    """Stratified sample of in-scope steps for one check. Fallbacks are not passed in."""
    fails = [step for step in steps if not passed(step)]
    passes = [step for step in steps if passed(step)]
    rng = random.Random(seed)
    rng.shuffle(fails)
    rng.shuffle(passes)
    n_total = len(fails) + len(passes)
    if n_total <= SAMPLE_N:
        chosen_fail = fails
        chosen_pass = passes
    else:
        take_fail = min(SAMPLE_PER_SIDE, len(fails))
        take_pass = min(SAMPLE_PER_SIDE, len(passes))
        chosen_fail = fails[:take_fail]
        chosen_pass = passes[:take_pass]
        need = SAMPLE_N - take_fail - take_pass
        extra_fail = fails[take_fail:]
        extra_pass = passes[take_pass:]
        if need and take_fail < SAMPLE_PER_SIDE:
            fill = extra_pass[:need]
            chosen_pass = [*chosen_pass, *fill]
            need -= len(fill)
            extra_pass = extra_pass[len(fill) :]
        if need and take_pass < SAMPLE_PER_SIDE:
            fill = extra_fail[:need]
            chosen_fail = [*chosen_fail, *fill]
            need -= len(fill)
            extra_fail = extra_fail[len(fill) :]
        if need:
            fill = extra_fail[:need]
            chosen_fail = [*chosen_fail, *fill]
            need -= len(fill)
        if need:
            chosen_pass = [*chosen_pass, *extra_pass[:need]]
    return tuple(_row(step, ok=False) for step in chosen_fail) + tuple(
        _row(step, ok=True) for step in chosen_pass
    )


def _decision(
    name: str,
    fails: int,
    n: int,
    sample: tuple[SampleRow, ...],
) -> CheckDecision:
    if n == 0:
        return CheckDecision(name, 0, 0, None, False, ())
    rate = fails / n
    in_band = DROP_LO <= rate <= DROP_HI
    return CheckDecision(name, n, fails, rate, in_band, sample)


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
    scored: list[ScoredStep] = []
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
            scored.append(ScoredStep(topic, prior, query, topic_ok, repeat_ok))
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
        topic=_decision(
            "topic_overlap",
            topic_fails,
            in_scope,
            sample_check(scored, passed=lambda step: step.topic_ok),
        ),
        repeat=_decision(
            "query_not_repeat",
            repeat_fails,
            in_scope,
            sample_check(scored, passed=lambda step: step.repeat_ok),
        ),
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
    status = CANDIDATE if decision.in_band else DROP
    return f"{decision.name}: fail {decision.fails}/{decision.n} ({pct}); {status}"


def _fmt_row(row: SampleRow) -> str:
    return f"{row.topic} | {row.prior} | {row.query} | {row.verdict} | {row.sampled_as}"


def _fmt_sample(decision: CheckDecision) -> list[str]:
    lines = [f"{decision.name} sample (seed {SAMPLE_SEED}):"]
    if not decision.sample:
        lines.append("  (none)")
        return lines
    lines.extend(f"  {_fmt_row(row)}" for row in decision.sample)
    return lines


def format_report(report: Report) -> str:
    lines = [
        f"T343 input-aware checks (pinned {PINNED[:7]})",
        f"defaults: shared words >= {MIN_SHARED_WORDS}, similarity < {MAX_SIMILARITY}",
        f"fallback outputs starting with {FALLBACK_PREFIX!r}: {report.fallback} (out of scope)",
        KEEP_RULE,
        *_fmt_tally("first reflection", report.first),
        *_fmt_tally("2nd and later", report.later),
        _fmt_decision(report.topic),
        *_fmt_sample(report.topic),
        _fmt_decision(report.repeat),
        *_fmt_sample(report.repeat),
    ]
    return "\n".join(lines) + "\n"


def _md_section(decision: CheckDecision) -> list[str]:
    lines = [f"## {decision.name}", "", "### Counts", ""]
    if decision.miss_rate is None:
        lines.append(f"{decision.name}: no in-scope steps")
    else:
        pct = f"{decision.miss_rate:.0%}"
        status = CANDIDATE if decision.in_band else DROP
        lines.append(f"in-scope: {decision.n}; fails: {decision.fails} ({pct}); {status}")
    lines.extend(
        ["", "### 10 cases", "", "| topic | previous query | new query | verdict | sampled-as |"]
    )
    lines.append("| --- | --- | --- | --- | --- |")
    for row in decision.sample:
        lines.append(
            f"| {row.topic} | {row.prior} | {row.query} | {row.verdict} | {row.sampled_as} |"
        )
    lines.extend(["", "### Ahmed", "", "agree/disagree:", ""])
    return lines


def format_md(report: Report) -> str:
    lines = ["# T343 input-aware checks", "", f"keep rule: {KEEP_RULE}", ""]
    lines.extend(_md_section(report.topic))
    lines.extend(_md_section(report.repeat))
    return "\n".join(lines) + "\n"


def load_recording(path: Path) -> Mapping[str, object]:
    raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise MissingFieldError(f"{path} is not a JSON object")
    return raw


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m lgcov.input_aware",
        description="Score recorded reflect_on_summary steps with T343 input-aware checks.",
    )
    parser.add_argument("cassette", type=Path)
    parser.add_argument("--write-md", type=Path, default=None)
    try:
        args = parser.parse_args(list(sys.argv[1:] if argv is None else argv))
    except SystemExit:
        return 2
    path: Path = args.cassette
    write_md: Path | None = args.write_md
    try:
        report = score_recording(load_recording(path))
    except (OSError, json.JSONDecodeError, MissingFieldError) as exc:
        print(f"input-aware: {exc}", file=sys.stderr)
        return 1
    print(format_report(report), end="")
    if write_md is not None:
        write_md.write_text(format_md(report), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
