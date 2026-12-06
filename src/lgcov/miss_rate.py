"""T284: compare served invocations with two full replays of the same head and case."""

from __future__ import annotations

import hashlib
import json
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from lgcov.messages import encode
from lgcov.normalize import normalize
from lgcov.stats import wilson

if TYPE_CHECKING:
    from lgcov.cassette import Call, Replay, Step


@dataclass(frozen=True)
class Invocation:
    node: str
    occurrence: int
    served: bool
    digest: str | None

    @property
    def key(self) -> tuple[str, int]:
        return self.node, self.occurrence


@dataclass(frozen=True)
class MissRate:
    cases: int
    served: int
    misses: int
    noisy: int  # noisy live references among served invocations
    unmatched: int
    live_noisy: int  # all comparable live-reference invocations, served or not

    @property
    def compared(self) -> int:
        return self.served - self.noisy - self.unmatched

    @property
    def rate(self) -> float | None:
        return self.misses / self.compared if self.compared else None

    @property
    def interval(self) -> tuple[float, float] | None:
        return wilson(self.misses, self.compared) if self.compared else None


def trace(replay: Replay) -> tuple[Invocation, ...]:
    """Take output hashes alongside actual serving decisions, in node-occurrence order."""
    if replay.halt is not None or replay.unsupported is not None:
        raise ValueError("served-node miss rate needs a complete supported replay")
    calls: dict[str, list[Call]] = defaultdict(list)
    outputs: dict[str, list[Step]] = defaultdict(list)
    for call in replay.calls:
        if not call.raised:
            calls[call.node].append(call)
    for step in replay.steps:
        outputs[step.node].append(step)
    observed: list[Invocation] = []
    for node, invocations in calls.items():
        steps = outputs[node]
        # Some calls (such as a nested node) have no corresponding streamed step.
        # A missing output must not shift the remaining calls' occurrence numbers.
        aligned = len(steps) == len(invocations)
        for i, call in enumerate(invocations):
            digest = None
            if aligned:
                canonical = json.dumps(normalize(steps[i].output), sort_keys=True, default=encode)
                digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
            observed.append(Invocation(node, i, call.how == "served", digest))
    return tuple(observed)


def read_traces(path: Path) -> tuple[tuple[Invocation, ...], ...]:
    rows = json.loads(path.read_text(encoding="utf-8"))
    return tuple(tuple(Invocation(**item) for item in row) for row in rows)


def measure(
    served_runs: Sequence[Sequence[Invocation]],
    live_a: Sequence[Sequence[Invocation]],
    live_b: Sequence[Sequence[Invocation]],
) -> MissRate:
    served = misses = noisy = unmatched = live_noisy = 0
    for run, first, second in zip(served_runs, live_a, live_b, strict=True):
        if any(item.served for item in (*first, *second)):
            raise ValueError("a live miss-rate reference served an invocation")
        left = {item.key: item.digest for item in first if item.digest is not None}
        right = {item.key: item.digest for item in second if item.digest is not None}
        matched = left.keys() & right.keys()
        unstable = {key for key in matched if left[key] != right[key]}
        live_noisy += len(unstable)
        for item in run:
            if not item.served:
                continue
            served += 1
            if item.digest is None or item.key not in matched:
                unmatched += 1
            elif item.key in unstable:
                noisy += 1
            elif item.digest != left[item.key]:
                misses += 1
    return MissRate(len(served_runs), served, misses, noisy, unmatched, live_noisy)


def render(rows: Sequence[tuple[str, MissRate]]) -> str:
    lines = [
        "| PR | Cases | Served nodes | Comparable | Misses | Noisy (served / live) "
        "| Unmatched served | Served-node miss rate (Wilson 95%) |",
        "|---|---:|---:|---:|---:|---:|---:|---|",
    ]
    for name, result in rows:
        rate, interval = result.rate, result.interval
        summary = "N/A"
        if rate is not None and interval is not None:
            lo, hi = interval
            summary = f"{rate:.3f} [{lo:.3f}, {hi:.3f}]"
        lines.append(
            f"| {name} | {result.cases} | {result.served} | {result.compared} | {result.misses} "
            f"| {result.noisy} / {result.live_noisy} | {result.unmatched} | {summary} |"
        )
    return "\n".join(lines)
