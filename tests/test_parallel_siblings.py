"""Parallel sibling nodes that share a reducer key: Rule A (T162), never stream order."""

from __future__ import annotations

from collections.abc import Sequence

import fixtures.parallel_siblings as siblings
from fixtures.parallel_siblings import build

from lgcov.attribution import NodeLabels, verdict_json
from lgcov.cassette import Cassette, Step, probe_nodes, record, replay_run
from lgcov.cli import _node_labels, _run_root
from lgcov.unsupported import Unsupported, channel_fingerprints

SEED: dict[str, object] = {"seed": "x"}
GRAPH_NODES = ({"a", "b", "sink"}, {"a", "b", "sink"})


def _swap_ab_steps(cassette: Cassette) -> Cassette:
    steps = list(cassette.steps)
    i = next(n for n, s in enumerate(steps) if s.node == "a")
    j = next(n for n, s in enumerate(steps) if s.node == "b")
    steps[i], steps[j] = steps[j], steps[i]
    return Cassette(inputs=dict(cassette.inputs), steps=steps)


def _swap_ab_stream(fresh_steps: Sequence[Step]) -> list[Step]:
    steps = list(fresh_steps)
    i = next(n for n, s in enumerate(steps) if s.node == "a")
    j = next(n for n, s in enumerate(steps) if s.node == "b")
    steps[i], steps[j] = steps[j], steps[i]
    return steps


def _label(
    order: Sequence[str],
    *,
    a_tag: str = "a",
    a_extra: int = 0,
    swap_events: bool = False,
) -> tuple[Cassette, NodeLabels, Unsupported | None, str | None]:
    siblings.A_TAG, siblings.A_EXTRA = "a", 0
    try:
        base = record(build(order), dict(SEED))
        if swap_events:
            base = _swap_ab_steps(base)
        siblings.A_TAG, siblings.A_EXTRA = a_tag, a_extra
        head = build(order)
        fresh = replay_run(head, base, serve=True)
        steps = list(fresh.steps)
        if swap_events:
            steps = _swap_ab_stream(steps)
        probes = probe_nodes(head, [base], {"a", "b", "sink"})
        labels, bad = _node_labels(
            [base],
            [steps],
            [list(fresh.drifts)],
            probes,
            graphs=GRAPH_NODES,
            channels=(channel_fingerprints(build(order)), channel_fingerprints(head)),
        )
        first = _run_root(base, list(fresh.drifts))
        return base, labels, bad, first
    finally:
        siblings.A_TAG, siblings.A_EXTRA = "a", 0


def test_changed_sibling_is_root_and_merged_key_reader_is_propagated() -> None:
    # Rule A: A's fingerprint changed and A's own output drifted on the same input.
    _, labels, bad, _first = _label(("a", "b"), a_tag="A")
    assert bad is None
    assert labels.root == ("a",)
    assert "sink" in labels.propagated
    assert "sink" not in labels.root
    assert "b" not in labels.root

    # Fingerprint changed, A's list identical → no root (and sink is not named root).
    _, same, same_bad, _ = _label(("a", "b"), a_extra=1)
    assert same_bad is None
    assert same.root == ()
    assert "sink" not in same.root


def test_verdict_json_is_byte_identical_after_registration_and_event_swaps() -> None:
    _, ab, bad_ab, first_ab = _label(("a", "b"), a_tag="A", swap_events=False)
    _, ba, bad_ba, first_ba = _label(("b", "a"), a_tag="A", swap_events=True)
    left = verdict_json(ab, None if bad_ab is None else bad_ab.reason)
    right = verdict_json(ba, None if bad_ba is None else bad_ba.reason)
    assert left == right
    # Stream / `_run_root` order is not what the verdict uses (may differ; JSON must not).
    assert "a" in ab.root and "a" in ba.root
    _ = first_ab, first_ba


def test_neither_sibling_changed_is_not_root() -> None:
    _, labels, bad, _ = _label(("a", "b"))
    assert bad is None
    assert labels.root == ()
    assert "a" not in labels.root and "b" not in labels.root
    assert "sink" not in labels.root
