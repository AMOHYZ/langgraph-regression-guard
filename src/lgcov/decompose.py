"""T324: pure rows for `lgcov decompose` — facts, decides, today's checks."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from langgraph.graph import END, START
from langgraph.pregel import Pregel

from lgcov.cassette import Cassette, with_units
from lgcov.lint import Router, routers_of
from lgcov.snapshot import GraphSnapshot
from lgcov.taxonomy import KPISpec

_EMPTY, _SKIP = "–", {START, END, str(START), str(END)}


@dataclass(frozen=True)
class NodeRow:
    name: str
    facts: str
    decides: str
    checks: str


def graph_routers(graph: Any, prefix: str = "") -> tuple[Router, ...]:
    found = [
        Router(
            r.name,
            f"{prefix}{r.source}",
            None
            if r.targets is None
            else tuple(t if t in _SKIP else f"{prefix}{t}" for t in r.targets),
        )
        for r in routers_of(graph)
    ]
    for name, spec in getattr(graph, "nodes", {}).items():
        bound = getattr(spec, "bound", None)
        if isinstance(bound, Pregel):
            found.extend(graph_routers(bound, f"{prefix}{name}."))
    return tuple(found)


def _walk(shape: Mapping[str, object], prefix: str = "") -> list[tuple[str, Mapping[str, object]]]:
    nodes = shape.get("nodes")
    if not isinstance(nodes, Mapping):
        return []
    out: list[tuple[str, Mapping[str, object]]] = []
    for name, body in nodes.items():
        path, body_m = f"{prefix}{name}", body if isinstance(body, Mapping) else {}
        out.append((path, body_m))
        if "nodes" in body_m:
            out.extend(_walk(body_m, f"{path}."))
    return out


def _qualify(node: str, dests: set[str]) -> set[str]:
    """Prefix local destinations under a nested unit (`sub.a` → `sub.b`); leave END alone."""
    if "." not in node:
        return dests
    prefix = node.rsplit(".", 1)[0] + "."
    return {d if d in _SKIP else f"{prefix}{d}" for d in dests}


def decompose(
    snapshot: GraphSnapshot,
    routers: Sequence[Router],
    tools: Mapping[str, tuple[str, ...]],
    shape: dict[str, object] | None,
    runs: Sequence[Cassette] | None,
    kpi_specs: Sequence[KPISpec] | None,
    chat_by_node: Mapping[str, Sequence[str]] | None = None,
) -> tuple[NodeRow, ...]:
    """One row per node (incl. nested paths), sorted by name."""
    walked = (
        _walk(shape) if shape is not None else [(n, {}) for n in sorted(snapshot.nodes - _SKIP)]
    )
    writes: dict[str, set[str]] = {}
    routed: dict[str, set[str]] = {}
    gotos: dict[str, set[str]] = {}

    def bag(items: Sequence[Any] | None) -> set[str]:
        return {
            str(i["send"]) if isinstance(i, Mapping) and "send" in i else str(i)
            for i in items or ()
        }

    for run in runs or ():
        for step in with_units(run.steps):
            if isinstance(step.output, Mapping):
                writes.setdefault(step.node, set()).update(map(str, step.output))
            if step.routed is not None:
                routed.setdefault(step.node, set()).update(_qualify(step.node, bag(step.routed)))
            if step.goto is not None:
                gotos.setdefault(step.node, set()).update(_qualify(step.node, bag(step.goto)))
    chat, kpis = chat_by_node or {}, list(kpi_specs or ())
    rows: list[NodeRow] = []
    for name, body in walked:
        if "nodes" in body:
            parts = ["subgraph"]
        elif name in tools or "tools" in body:
            raw = body.get("tools", ())
            tip = tools.get(name) or (tuple(map(str, raw)) if isinstance(raw, list | tuple) else ())
            parts = ["tools " + ", ".join(tip)]
        else:
            parts = [f"router `{r.name}`" for r in routers if r.source == name]
            parts.append("model: seen" if name in chat else "model: not seen")
            if name in writes:
                parts.append("writes " + ", ".join(sorted(writes[name])))
        decided: set[str] = set(gotos.get(name, ()))
        for r in routers:
            if r.source == name:
                decided.update(r.targets if r.targets is not None else routed.get(name, ()))
        check = ", ".join(f"{s.name} ({s.judge})" for s in kpis if s.node == name)
        rows.append(
            NodeRow(
                name,
                "; ".join(parts) or _EMPTY,
                " | ".join(sorted(decided)) or _EMPTY,
                check or _EMPTY,
            )
        )
    return tuple(sorted(rows, key=lambda r: r.name))


def render(rows: Sequence[NodeRow], kpi_specs: Sequence[KPISpec] | None = None) -> str:
    headers = ("node", "facts", "decides", "check today")
    cells = [(r.name, r.facts, r.decides, r.checks) for r in rows]
    w = [max(len(headers[i]), max((len(c[i]) for c in cells), default=0)) for i in range(4)]

    def line(cols: tuple[str, ...]) -> str:
        return "  ".join(c.ljust(w[i]) for i, c in enumerate(cols)).rstrip()

    out = [line(headers), *(line(c) for c in cells)]
    names = {r.name for r in rows}
    orphans = [s for s in kpi_specs or () if s.node not in names]
    if orphans:
        out.append(
            "KPI with no matching row: " + ", ".join(f"{s.name} (node {s.node})" for s in orphans)
        )
    return "\n".join(out) + "\n"
