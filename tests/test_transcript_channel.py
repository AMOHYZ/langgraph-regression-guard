"""TranscriptChannel (langgraph 1.3): cassette sees full messages; checkpointer stays unsupported.

Skip on the locked 1.2.25 stack (no ``langgraph.channels.transcript``). Run with::

    uv run --with langgraph==1.3.3 --with langgraph-checkpoint==4.4.0 \\
      pytest -q tests/test_transcript_channel.py

(1.3.3 alone leaves the lock's checkpoint without ``_Transcript``).
"""

from __future__ import annotations

import importlib.util

import pytest
from fixtures.cassettes.transcript_channel.agent import NODES, PROMPT, build
from langgraph.checkpoint.memory import MemorySaver

from lgcov.attribution import classify
from lgcov.cassette import Cassette, probe_nodes, record, replay_run
from lgcov.unsupported import UnsupportedError

pytestmark = pytest.mark.skipif(
    importlib.util.find_spec("langgraph.channels.transcript") is None,
    reason=(
        "langgraph.channels.transcript requires langgraph>=1.3 "
        "(uv run --with langgraph==1.3.3 --with langgraph-checkpoint==4.4.0)"
    ),
)


def _recorded() -> Cassette:
    return Cassette.from_json(record(build(), PROMPT).to_json())


def test_transcript_channel_unchanged_replay_zero_drift_all_served() -> None:
    """(a) Record then replay the same graph: zero drift, no root, every node served."""
    base = _recorded()
    assert [s.node for s in base.steps] == list(NODES)
    assert all(s.code is not None for s in base.steps)

    graph = build()
    fresh = replay_run(graph, base, serve=True)
    assert fresh.unsupported is None
    assert fresh.drifts == ()
    assert [c.how for c in fresh.calls] == ["served", "served", "served"]

    probes = probe_nodes(graph, [base], set(NODES))
    assert all(probes[n].drifted is False for n in NODES)
    labels = classify(
        (),
        ({s.node: s.code for s in base.steps}, {s.node: s.code for s in fresh.steps}),
        probes,
    )
    assert labels.root == ()
    assert labels.propagated == ()


def test_transcript_channel_b_prompt_change_reruns_c_live() -> None:
    """(b) Only b's prompt changes: b is root, c is propagated and never served stale."""
    base = _recorded()
    head = build(b_prompt="reply-v2")
    fresh = replay_run(head, base, serve=True)

    assert fresh.unsupported is None
    how = {c.node: c.how for c in fresh.calls}
    assert how["a"] == "served"
    assert how["b"] == "live"
    assert how["c"] != "served"
    assert how["c"] in {"diverged", "after_divergence", "live"}

    drifted = {d.node for d in fresh.drifts}
    assert "b" in drifted
    assert "c" in drifted

    probes = probe_nodes(head, [base], set(NODES))
    assert probes["b"].drifted is True
    assert probes["c"].drifted is False
    labels = classify(
        drifted,
        ({s.node: s.code for s in base.steps}, {s.node: s.code for s in fresh.steps}),
        probes,
    )
    assert labels.root == ("b",)
    assert "c" in labels.propagated
    assert "c" not in labels.root


def test_transcript_channel_with_memory_saver_is_unsupported() -> None:
    """Same graph with MemorySaver: unsupported with a clear reason; no crash, no labels."""
    with pytest.raises(UnsupportedError) as caught:
        record(build(checkpointer=MemorySaver()), PROMPT)
    assert caught.value.unsupported.pattern == "checkpointer"
    assert "checkpointer" in caught.value.unsupported.reason.lower()

    cassette = _recorded()
    fresh = replay_run(build(checkpointer=MemorySaver()), cassette, serve=True)
    assert fresh.unsupported is not None
    assert fresh.unsupported.pattern == "checkpointer"
    assert "checkpointer" in fresh.unsupported.reason.lower()
    assert fresh.drifts == ()
    assert fresh.calls == ()
