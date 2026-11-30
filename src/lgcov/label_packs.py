"""T171: parse blind labelling packs under docs/benchmark/label-packs/."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

VOTE_LABELS: frozenset[str] = frozenset({"root", "propagated", "unaffected", "unsure"})
REQUIRED_SOURCE = "agent-panel-3"
PACK_DIR = Path("docs") / "benchmark" / "label-packs"
PACK_FILES: tuple[str, ...] = (
    "gemini-fullstack-90.md",
    "gemini-fullstack-35.md",
    "local-deep-researcher-81.md",
)

_SOURCE = re.compile(r"(?im)^\s*(?:\*\*)?label_source(?:\*\*)?\s*:\s*`?([A-Za-z0-9._-]+)`?")
_SEP = re.compile(r"^:?-+:?$")


@dataclass(frozen=True)
class Vote:
    """One panel vote: a label and the one-line reason for it."""

    label: str
    reason: str


@dataclass(frozen=True)
class LabelPack:
    """A pack file: optional source, worksheet nodes, and any filled votes."""

    label_source: str | None
    nodes: tuple[str, ...]
    votes: Mapping[str, tuple[Vote, ...]]


def parse_label_pack(text: str) -> LabelPack:
    """Read label_source, the per-node worksheet, and any non-empty votes."""
    match = _SOURCE.search(text)
    source = match.group(1) if match else None
    nodes = _worksheet_nodes(text)
    return LabelPack(label_source=source, nodes=nodes, votes=_votes_by_node(text))


def load_label_pack(path: Path) -> LabelPack:
    return parse_label_pack(path.read_text(encoding="utf-8"))


def _cells(line: str) -> list[str]:
    return [part.strip().strip("`") for part in line.strip().strip("|").split("|")]


def _is_separator(cells: list[str]) -> bool:
    return bool(cells) and all(_SEP.match(cell.replace(" ", "")) for cell in cells)


def _tables(text: str) -> list[list[list[str]]]:
    tables: list[list[list[str]]] = []
    current: list[list[str]] = []
    for line in text.splitlines():
        if line.strip().startswith("|"):
            cells = _cells(line)
            if _is_separator(cells):
                continue
            current.append(cells)
            continue
        if current:
            tables.append(current)
            current = []
    if current:
        tables.append(current)
    return tables


def _header_index(header: list[str], names: tuple[str, ...]) -> int | None:
    for i, cell in enumerate(header):
        word = cell.lower().split()[0] if cell else ""
        if word in names:
            return i
    return None


def _worksheet_nodes(text: str) -> tuple[str, ...]:
    lower = text.lower()
    marker = "per-node worksheet"
    at = lower.find(marker)
    if at < 0:
        return ()
    rest = text[at + len(marker) :]
    tables = _tables(rest)
    if not tables:
        return ()
    header, *rows = tables[0]
    node_i = _header_index(header, ("node",))
    if node_i is None:
        return ()
    nodes: list[str] = []
    for row in rows:
        if node_i >= len(row):
            continue
        name = row[node_i].strip()
        if name and name not in nodes:
            nodes.append(name)
    return tuple(nodes)


def _votes_by_node(text: str) -> dict[str, tuple[Vote, ...]]:
    collected: dict[str, list[Vote]] = {}
    for table in _tables(text):
        if not table:
            continue
        header, *rows = table
        node_i = _header_index(header, ("node",))
        label_i = _header_index(header, ("label",))
        reason_i = _header_index(header, ("reason", "why"))
        if node_i is None or label_i is None or reason_i is None:
            continue
        for row in rows:
            if max(node_i, label_i, reason_i) >= len(row):
                continue
            node = row[node_i].strip()
            label = row[label_i].strip()
            reason = row[reason_i].strip()
            if not node or not label or not reason:
                continue
            collected.setdefault(node, []).append(Vote(label=label, reason=reason))
    return {node: tuple(votes) for node, votes in collected.items()}
