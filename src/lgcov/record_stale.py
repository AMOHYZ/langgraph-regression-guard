"""T331: field-path diffs between a baseline and a fresh re-record.

Steps pair by (run, node, occurrence). Input and output go through `key_view` with
the same `ignore_paths` and `mask_volatile` replay uses, so timing, token and cost
fields that replay already masks are not listed. Pure: values in, rows out.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

from lgcov.cassette import Cassette, Step
from lgcov.normalize import key_view

Change = Literal["added", "removed", "changed"]


@dataclass(frozen=True)
class StaleRow:
    run: int
    node: str
    occurrence: int
    change: Change
    path: str


def stale_rows(
    baseline: Sequence[Cassette],
    fresh: Sequence[Cassette],
    ignore_paths: Sequence[str] = (),
    mask_volatile: bool = False,
) -> list[StaleRow]:
    """One row per added, removed or changed field, paired by (run, node, occurrence)."""
    rows: list[StaleRow] = []
    n = max(len(baseline), len(fresh))
    for i in range(n):
        old = _paired(baseline[i].steps) if i < len(baseline) else {}
        new = _paired(fresh[i].steps) if i < len(fresh) else {}
        for key in sorted(old.keys() | new.keys()):
            node, occ = key
            if key not in old:
                rows.append(StaleRow(i, node, occ, "added", "/"))
            elif key not in new:
                rows.append(StaleRow(i, node, occ, "removed", "/"))
            else:
                rows.extend(
                    _step_rows(i, node, occ, old[key], new[key], ignore_paths, mask_volatile)
                )
    return rows


def format_stale(rows: Sequence[StaleRow]) -> str:
    """Markdown table of stale fields, or a single line when nothing is stale."""
    if not rows:
        return "No stale cassette fields.\n"
    lines = [
        "| run | node | occurrence | change | path |",
        "|---|---|---|---|---|",
    ]
    for row in rows:
        lines.append(
            f"| {row.run} | `{row.node}` | occurrence {row.occurrence} | "
            f"{row.change} | `{row.path}` |"
        )
    return "\n".join(lines) + "\n"


def _paired(steps: Sequence[Step]) -> dict[tuple[str, int], Step]:
    seen: dict[str, int] = {}
    out: dict[tuple[str, int], Step] = {}
    for step in steps:
        seen[step.node] = seen.get(step.node, 0) + 1
        out[(step.node, seen[step.node])] = step
    return out


def _step_rows(
    run: int,
    node: str,
    occurrence: int,
    old: Step,
    new: Step,
    ignore_paths: Sequence[str],
    mask_volatile: bool,
) -> list[StaleRow]:
    rows: list[StaleRow] = []
    for prefix, left, right in (
        ("/input", old.input, new.input),
        ("", old.output, new.output),
    ):
        viewed_l = key_view(left, ignore_paths, mask_volatile)
        viewed_r = key_view(right, ignore_paths, mask_volatile)
        for change, path in _walk(viewed_l, viewed_r, prefix):
            rows.append(StaleRow(run, node, occurrence, change, path))
    if old.goto != new.goto:
        rows.append(StaleRow(run, node, occurrence, "changed", "/goto"))
    return rows


def _walk(old: object, new: object, prefix: str) -> list[tuple[Change, str]]:
    if old == new:
        return []
    if isinstance(old, dict) and isinstance(new, dict):
        found: list[tuple[Change, str]] = []
        for key in sorted(set(old) | set(new), key=str):
            path = f"{prefix}/{_escape(str(key))}"
            if key not in old:
                found.append(("added", path))
            elif key not in new:
                found.append(("removed", path))
            else:
                found.extend(_walk(old[key], new[key], path))
        return found
    if isinstance(old, list) and isinstance(new, list):
        found = []
        limit = max(len(old), len(new))
        for i in range(limit):
            path = f"{prefix}/{i}"
            if i >= len(old):
                found.append(("added", path))
            elif i >= len(new):
                found.append(("removed", path))
            else:
                found.extend(_walk(old[i], new[i], path))
        return found
    return [("changed", prefix or "/")]


def _escape(key: str) -> str:
    return key.replace("~", "~0").replace("/", "~1")
