"""T300: langgraph 1.2.25 / langchain-core 1.9.0 default message ids must not false-root.

The committed cassette was recorded on langgraph 1.2.24 + langchain-core 1.8.5. CI job
``t300-message-ids`` replays it under ``--with langgraph==1.2.25 --with langchain-core==1.9.0``.
Default pytest also runs these tests on the locked stack (regression guard).
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fixtures.cassettes.t300.agent import PROMPT, build
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage, message_to_dict

from lgcov.attribution import classify
from lgcov.cassette import (
    Call,
    Cassette,
    NodeIO,
    Step,
    compared_run,
    diff_cassettes,
    probe_nodes,
    replay_run,
)
from lgcov.normalize import key_view, normalize

_FIXTURE_DIR = Path(__file__).resolve().parent / "fixtures/cassettes/t300"
FIXTURE = _FIXTURE_DIR / "baseline-lg-1.2.24-lcc-1.8.json"
NODES = ("model", "tools", "answer")


def _load() -> Cassette:
    return Cassette.from_json(FIXTURE.read_text(encoding="utf-8"))


def _paths(left: object, right: object, prefix: str = "") -> list[str]:
    """Field paths where normalize/key_view trees differ (STOP-gate dump helper)."""
    if type(left) is not type(right) and not (
        isinstance(left, (int, float)) and isinstance(right, (int, float))
    ):
        return [f"{prefix or '<root>'}: type {type(left).__name__} vs {type(right).__name__}"]
    if isinstance(left, dict) and isinstance(right, dict):
        out: list[str] = []
        for key in sorted(set(left) | set(right), key=str):
            path = f"{prefix}/{key}"
            if key not in left:
                out.append(f"{path}: missing in left")
            elif key not in right:
                out.append(f"{path}: missing in right")
            else:
                out.extend(_paths(left[key], right[key], path))
        return out
    if isinstance(left, list) and isinstance(right, list):
        out = []
        if len(left) != len(right):
            out.append(f"{prefix}: len {len(left)} vs {len(right)}")
        for i, (a, b) in enumerate(zip(left, right, strict=False)):
            out.extend(_paths(a, b, f"{prefix}/{i}"))
        return out
    if left != right:
        return [f"{prefix or '<root>'}: {left!r} vs {right!r}"]
    return []


def _dump_stop_gate(base: Cassette, fresh_steps: tuple[Step, ...] | list[Step]) -> str:
    lines: list[str] = []
    by_fresh = {s.node: s for s in fresh_steps}
    for step in base.steps:
        other = by_fresh.get(step.node)
        if other is None:
            lines.append(f"{step.node}: missing on fresh")
            continue
        for label, view in (
            ("normalize/output", normalize),
            ("normalize/input", normalize),
            ("key_view/input", key_view),
        ):
            side = "output" if label.endswith("output") else "input"
            left = view(getattr(step, side))
            right = view(getattr(other, side))
            if left == right:
                continue
            lines.append(f"{step.node} {label}:")
            lines.extend(f"  {p}" for p in _paths(left, right))
    return "\n".join(lines)


@pytest.mark.t300
def test_t300_replay_serves_all_nodes_with_zero_drift() -> None:
    """Test 2: old cassette + current (or --with) stack → no drift, every node served."""
    base = _load()
    assert [s.node for s in base.steps] == list(NODES)
    # Cassette stays dict-shaped on disk (encode form).
    raw = json.loads(FIXTURE.read_text(encoding="utf-8"))
    tool_msg = raw["steps"][1]["output"]["messages"][0]
    assert set(tool_msg) == {"langchain_message"}
    assert tool_msg["langchain_message"]["data"]["tool_call_id"] == "call_t300_fixed"
    assert isinstance(base.steps[0].output["messages"][0], AIMessage)

    graph = build()
    fresh = replay_run(graph, base, serve=True)
    if fresh.drifts:
        dump = _dump_stop_gate(base, fresh.steps)
        pytest.fail(f"STOP gate: unexpected drift; differing paths:\n{dump}")
    assert [c.how for c in fresh.calls] == ["served", "served", "served"]
    assert fresh.rebind_skipped == ()

    live = replay_run(graph, base, serve=False)
    if live.drifts:
        dump = _dump_stop_gate(base, live.steps)
        pytest.fail(f"STOP gate: live replay drifted; differing paths:\n{dump}")

    probes = probe_nodes(graph, [base], set(NODES))
    assert all(probes[n].drifted is False for n in NODES)
    base_codes = {s.node: s.code for s in base.steps}
    head_codes = {s.node: s.code for s in fresh.steps}
    labels = classify((), (base_codes, head_codes), probes)
    assert labels.root == ()


@pytest.mark.t300
def test_t300_content_change_still_drifts_as_root() -> None:
    """A real content edit still drifts and is labelled root (fingerprint + probe)."""
    base = _load()
    head = build(model_text="thinking harder")
    fresh = replay_run(head, base, serve=True)
    assert [d.node for d in fresh.drifts] == ["model"]
    # Model ran live (fingerprint changed); tools/answer may still serve or run after.
    assert fresh.calls[0].node == "model"
    assert fresh.calls[0].how != "served"

    probes = probe_nodes(head, [base], set(NODES))
    assert probes["model"].drifted is True
    base_codes = {s.node: s.code for s in base.steps}
    head_codes = {s.node: s.code for s in fresh.steps}
    drifted = {d.node for d in fresh.drifts}
    labels = classify(drifted, (base_codes, head_codes), probes)
    assert "model" in labels.root


def test_t300_dict_shaped_id_only_diff_is_not_drift() -> None:
    """Undecoded encode-form JSON: id-only edits must not compare as drift."""
    saved = message_to_dict(
        AIMessage(
            "thinking",
            id="old-a",
            tool_calls=[
                {"name": "search", "args": {"q": "x"}, "id": "call_1", "type": "tool_call"}
            ],
        )
    )
    left = {"messages": [{"langchain_message": saved}]}
    right_saved = json.loads(json.dumps(saved))
    right_saved["data"]["id"] = "lc_new-a"
    right = {"messages": [{"langchain_message": right_saved}]}
    assert normalize(left) == normalize(right)

    human = {"langchain_message": message_to_dict(HumanMessage("hi", id="h-old"))}
    human_new = json.loads(json.dumps(human))
    human_new["langchain_message"]["data"]["id"] = "h-new"
    tool = {
        "langchain_message": message_to_dict(
            ToolMessage("found", tool_call_id="call_1", name="search", id="t-old")
        )
    }
    tool_new = json.loads(json.dumps(tool))
    tool_new["langchain_message"]["data"]["id"] = "t-new"
    base_io: dict[str, NodeIO] = {
        "model": NodeIO(input={"messages": [human]}, output=left),
    }
    new_io: dict[str, NodeIO] = {
        "model": NodeIO(input={"messages": [human_new]}, output=right),
    }
    assert diff_cassettes(base_io, new_io) == {}

    base = Cassette(
        inputs=dict(PROMPT),
        steps=[Step(node="model", input={"messages": [human]}, output=left)],
    )
    fresh = [
        Step(node="model", input={"messages": [human_new]}, output=right),
    ]
    assert compared_run(base, fresh, (Call("model", "live"),), None).drifts == ()


def test_t300_dict_shaped_content_change_is_root() -> None:
    human = {"langchain_message": message_to_dict(HumanMessage("hi", id="h1"))}
    out = {
        "messages": [
            {
                "langchain_message": message_to_dict(
                    AIMessage(
                        "thinking",
                        id="a1",
                        tool_calls=[
                            {
                                "name": "search",
                                "args": {"q": "x"},
                                "id": "call_1",
                                "type": "tool_call",
                            }
                        ],
                    )
                )
            }
        ]
    }
    changed = json.loads(json.dumps(out))
    changed["messages"][0]["langchain_message"]["data"]["content"] = "CHANGED"
    base: dict[str, NodeIO] = {"model": NodeIO(input={"messages": [human]}, output=out)}
    new: dict[str, NodeIO] = {"model": NodeIO(input={"messages": [human]}, output=changed)}
    assert diff_cassettes(base, new) == {"model": "root"}


def test_t300_key_view_ignores_message_ids_in_encode_form() -> None:
    """Serve matching must ignore encode-form message ids (key_view), not only compare."""
    left = {
        "messages": [
            {"langchain_message": message_to_dict(HumanMessage("hi", id="old-h"))},
            {
                "langchain_message": message_to_dict(
                    AIMessage(
                        "thinking",
                        id="old-a",
                        tool_calls=[
                            {
                                "name": "search",
                                "args": {"q": "x"},
                                "id": "call_1",
                                "type": "tool_call",
                            }
                        ],
                    )
                )
            },
            {
                "langchain_message": message_to_dict(
                    ToolMessage("found", tool_call_id="call_1", name="search", id="old-t")
                )
            },
        ]
    }
    right = json.loads(json.dumps(left))
    right["messages"][0]["langchain_message"]["data"]["id"] = "lc_new-h"
    right["messages"][1]["langchain_message"]["data"]["id"] = "lc_new-a"
    right["messages"][2]["langchain_message"]["data"]["id"] = "lc_new-t"
    if key_view(left) != key_view(right):
        dump = "\n".join(_paths(key_view(left), key_view(right)))
        pytest.fail(f"STOP gate: key_view still sees message ids:\n{dump}")
