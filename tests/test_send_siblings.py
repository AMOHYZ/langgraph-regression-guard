"""T318: Send-sibling attribution — payload-first pairing + single-swap root."""

from __future__ import annotations

from collections.abc import Sequence
from unittest.mock import Mock

import fixtures.send_siblings as sib
from fixtures.replay_audit import loop
from fixtures.send_siblings import build, build_custom_reducer

from lgcov.attribution import NodeLabels, pair_send_siblings, payload_hash
from lgcov.cassette import Cassette, Step, probe_nodes, record, replay_run
from lgcov.cli import _node_labels
from lgcov.unsupported import Unsupported, channel_fingerprints, visit_counts

GRAPH = ({"plan", "worker", "collect"}, {"plan", "worker", "collect"})
SEED: dict[str, object] = {}


def _reset() -> None:
    sib.WORKER_TAGS.clear()
    sib.WORKER_EXTRA = 0


def _label(
    names: Sequence[str] = ("a", "b"),
    *,
    tags: dict[str, str] | None = None,
    order: Sequence[str] | None = None,
    head_names: Sequence[str] | None = None,
    graph_fn: object = build,
) -> tuple[Cassette, NodeLabels, Unsupported | None, list[Step]]:
    _reset()
    try:
        base_g = build(names) if graph_fn is build else graph_fn(names)  # type: ignore[operator]
        base = record(base_g, dict(SEED))
        if tags:
            sib.WORKER_TAGS.update(tags)
        head_n = head_names if head_names is not None else names
        head = (
            build(head_n, order=order) if graph_fn is build else graph_fn(head_n)  # type: ignore[operator]
        )
        fresh = replay_run(head, base, serve=True)
        steps = list(fresh.steps)
        probes = probe_nodes(head, [base], {"plan", "worker", "collect"})
        labels, bad = _node_labels(
            [base],
            [steps],
            [list(fresh.drifts)],
            probes,
            graphs=GRAPH,
            channels=(channel_fingerprints(base_g), channel_fingerprints(head)),
        )
        return base, labels, bad, steps
    finally:
        _reset()


def test_send_siblings_swapped_order_pair_by_payload_no_drift() -> None:
    """Same payloads in another Send order: pair by payload hash; no root/changed."""
    base, labels, bad, steps = _label(("a", "b"), order=("b", "a"))
    assert bad is None
    # Payload hashes pair a↔a and b↔b despite stream / Send order.
    pairing = pair_send_siblings(base.steps, steps, channel_fingerprints(build(("a", "b"))))
    assert pairing is not None
    assert pairing.added == () and pairing.removed == ()
    assert len(pairing.paired) == 2
    assert "worker" not in labels.root
    note = labels.notes.get("worker", labels.inconclusive.get("worker", ""))
    assert "changed" not in note.lower() or labels.inconclusive.get("worker", "") == ""


def test_send_sibling_swap_restores_base_is_root() -> None:
    """One sibling write changed; swapping it back restores base channel → worker root."""
    _, labels, bad, _ = _label(("a", "b"), tags={"a": "A"})
    assert bad is None
    assert "worker" in labels.root
    note = labels.notes.get("worker", "")
    assert note, "expected sibling detail on notes"
    assert "proven" in note.lower()
    # Short payload hash for the changed sibling appears in the note.
    h_a = payload_hash({"task": "a"})
    assert h_a[:8] in note or h_a in note
    assert "collect" not in labels.root


def test_send_sibling_swap_does_not_restore_is_changed_not_root() -> None:
    """Two siblings changed: swapping one does not restore base → changed, not root."""
    _, labels, bad, _ = _label(("a", "b"), tags={"a": "A", "b": "B"})
    assert bad is None
    assert "worker" not in labels.root
    why = labels.inconclusive.get("worker", "")
    assert "changed" in why.lower()
    assert payload_hash({"task": "a"})[:8] in why or "paired" in why.lower()


def test_send_sibling_custom_reducer_is_unsupported() -> None:
    """Custom reducer on the Send fan-out channel → unsupported, no label."""
    _, labels, bad, _ = _label(("a", "b"), tags={"a": "A"}, graph_fn=build_custom_reducer)
    assert bad is not None
    assert bad.pattern == "custom_reducer"
    assert "custom" in bad.reason.lower()
    assert labels.root == () and labels.propagated == () and not labels.inconclusive


def test_send_unequal_visits_are_added_removed_not_occurrence_unsupported() -> None:
    """Send fan-out visit mismatch → added/removed siblings, not whole-run occurrence."""
    base, labels, bad, steps = _label(("a", "b"), head_names=("a", "b", "c"))
    assert visit_counts(base.steps)["worker"] != visit_counts(steps)["worker"]
    assert bad is None or bad.pattern != "occurrence"
    assert "worker" not in labels.root
    why = labels.inconclusive.get("worker", labels.notes.get("worker", ""))
    assert "added" in why.lower() or "removed" in why.lower() or "changed" in why.lower()


def test_non_send_visit_mismatch_still_occurrence_unsupported() -> None:
    """Control: loop (non-Send) visit mismatch stays whole-run occurrence unsupported."""
    spy = Mock()
    base = Cassette.from_json(record(loop.build(("t1", "t2", "t3"), spy), {}).to_json())
    spy.reset_mock()
    fresh = replay_run(
        loop.build(("t1", "t2"), spy), Cassette(inputs={}, steps=list(base.steps)), serve=True
    )
    labels, bad = _node_labels(
        [base],
        [list(fresh.steps)],
        [list(fresh.drifts)],
        {},
        graphs=({"plan", "worker", "check"}, {"plan", "worker", "check"}),
        channels=(channel_fingerprints(loop.build(("t1", "t2"), spy)),) * 2,
    )
    assert bad is not None
    assert bad.pattern == "occurrence"
    assert labels == NodeLabels((), (), {})
