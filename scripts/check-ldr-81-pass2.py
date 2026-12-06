#!/usr/bin/env python3
"""Audit the saved T289 LDR-81 pass-2 evidence without making live calls."""

import argparse
import hashlib
import json
import re
import sys
from collections import Counter
from pathlib import Path

FIXTURE = (
    Path(__file__).resolve().parents[1] / "tests/fixtures/search/local-deep-researcher-81.json"
)
# SHA-256 taken immediately before the 3 Dec strict replay.
SHA_BEFORE = "4b40ba2b21a51590f1e9329a493ab251f1a4b707838608b6e5a3e166f1baa776"
SPLIT = "Record base+head with --keep-runs --live-probe"
SEARCH_ERROR = re.compile(r"^\[(base|head)\] Error in DuckDuckGo search: (.*)$", re.MULTILINE)
MISS = "INVALID: search query not in the fixture:"
RUN_DIR = re.compile(r"^lgcov bench: runs kept in (.+)$", re.MULTILINE)
ROW = re.compile(r"^\| local-deep-researcher-81 \|.*$", re.MULTILINE)
FETCH = re.compile(r"Failed to fetch full page content for (\S+): (.*)$", re.MULTILINE)


def phases(log: str) -> tuple[str, str]:
    aa, marker, record = log.partition(SPLIT)
    if not marker or SPLIT in record:
        raise ValueError("expected one A/A section and one base/head section")
    return aa, record


def kept(phase: str) -> Path:
    [path] = RUN_DIR.findall(phase)
    return Path(path) / "local-deep-researcher-81"


def searches(path: Path) -> list[tuple[str, object]]:
    """Extract the ordered queries and page inputs consumed by web_research."""
    runs = json.loads(path.read_text(encoding="utf-8"))["runs"]
    found: list[tuple[str, object]] = []
    for run in runs:
        query = ""
        for step in run["steps"]:
            output = step.get("output")
            if isinstance(output, dict) and isinstance(output.get("search_query"), str):
                query = output["search_query"]
            if step["node"] == "web_research":
                if (
                    not query
                    or not isinstance(output, dict)
                    or "web_research_results" not in output
                ):
                    raise ValueError("web_research needs a raw query and page inputs")
                found.append((query, output["web_research_results"]))
    if not found:
        raise ValueError("expected web_research steps")
    return found


def check_raw(seed: str, replay: str, empty_queries: set[str], pinned: set[str]) -> list[str]:
    errors = [message for _, message in SEARCH_ERROR.findall(replay)]
    misses = sum(message.startswith(MISS) for message in errors)
    other = len(errors) - misses
    record_section = "## Search misses" in replay
    print(f"G1 strict misses: {misses}")
    print(f"G2 other search errors: {other}")
    print(f"G3 replay search-miss report present: {record_section}")

    seed_phases, replay_phases = phases(seed), phases(replay)
    rows = [ROW.findall(section) for section in replay_phases]
    bad_rows = sum("run error" in row for section in rows for row in section)
    rows_ok = all(len(section) == 1 for section in rows) and not bad_rows
    print(f"G5 replay rows: {sum(map(len, rows))}, with run error: {bad_rows}")

    seen: set[str] = set()
    failures_match = inputs_match = True
    for label, seed_phase, replay_phase in zip(
        ("A/A", "record"), seed_phases, replay_phases, strict=True
    ):
        before, after = Counter(FETCH.findall(seed_phase)), Counter(FETCH.findall(replay_phase))
        same_failures = before == after
        failures_match &= same_failures
        print(
            f"G6a {label} fetch failures: seed {sum(before.values())}, "
            f"replay {sum(after.values())}, match: {same_failures}"
        )
        seed_dir, replay_dir = kept(seed_phase), kept(replay_phase)
        for side in ("base.json", "head.json"):
            seed_search, replay_search = searches(seed_dir / side), searches(replay_dir / side)
            same_inputs = seed_search == replay_search
            inputs_match &= same_inputs
            seen.update(query for query, _ in replay_search)
            print(
                f"G6b {label}/{side}: seed {len(seed_search)}, "
                f"replay {len(replay_search)}, inputs match: {same_inputs}"
            )

    unpinned = len(seen - pinned)
    print(
        f"G4 unpinned queries: {unpinned}, pinned-empty queries used: {len(seen & empty_queries)}"
    )
    checks = {
        "G1": not misses,
        "G2": not other,
        "G3": not record_section,
        "G4": not unpinned,
        "G5": rows_ok,
        "G6a": failures_match,
        "G6b": inputs_match,
    }
    return [name for name, passed in checks.items() if not passed]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fixture", type=Path, default=FIXTURE)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument(
        "--fixture-only", action="store_true", help="verify the archived fixture hash"
    )
    mode.add_argument("--raw", nargs=2, type=Path, metavar=("SEED_LOG", "REPLAY_LOG"))
    args = parser.parse_args()
    try:
        data = args.fixture.read_bytes()
        if hashlib.sha256(data).hexdigest() != SHA_BEFORE:
            print("G3 fixture SHA-256 mismatch", file=sys.stderr)
            return 1
        fixture = json.loads(data)["by_query"]
        empty = {query for query, hits in fixture.items() if not hits}
        print(f"G3 fixture SHA-256 matches: {len(fixture)} pinned queries, {len(empty)} empty")
        if args.fixture_only:
            print("Fixture verified. Full G1–G6 validity requires the raw run evidence.")
            return 0
        seed, replay = (log.read_text(encoding="utf-8") for log in args.raw)
        failures = check_raw(seed, replay, empty, set(fixture))
    except (OSError, ValueError, TypeError, KeyError) as exc:
        print(f"INVALID: missing or malformed evidence ({type(exc).__name__})", file=sys.stderr)
        return 1
    print(f"VERDICT INVALID: {', '.join(failures)}" if failures else "VERDICT VALID")
    return int(bool(failures))


if __name__ == "__main__":
    sys.exit(main())
