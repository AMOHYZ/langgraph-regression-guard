"""T311: langgraph 1.3.x run-derived input message ids must not false-drift / false-root.

Recorded on langgraph 1.2.25 (cassette beside this package). Cross-version experiment
(1.3.2 / 1.3.3) showed BaseMessage encode-form path: zero drift, 3/3 served, no root.
Plain/role message dicts with only a derived ``id`` must match under default ``key_view``
(same as BaseMessage). Non-message dicts (e.g. role=admin) are not coerced. Masking defaults
unchanged.
"""

from __future__ import annotations

import json
from pathlib import Path
from uuid import UUID, uuid5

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

_FIXTURE_DIR = Path(__file__).resolve().parent / "fixtures/cassettes/t311"
FIXTURE = _FIXTURE_DIR / "baseline-lg-1.2.25.json"
NODES = ("model", "tools", "answer")
_RUN_A = UUID("11111111-1111-4111-8111-111111111111")
_RUN_B = UUID("22222222-2222-4222-8222-222222222222")


def _derived(run: UUID, index: int = 0) -> str:
    """LangGraph 1.3 ``input_message_id`` form: uuid5(run_id, 'input:{channel}:{index}')."""
    return str(uuid5(run, f"input:messages:{index}"))


def _paths(left: object, right: object, prefix: str = "") -> list[str]:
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
        listed: list[str] = []
        if len(left) != len(right):
            listed.append(f"{prefix}: len {len(left)} vs {len(right)}")
        for i, (a, b) in enumerate(zip(left, right, strict=False)):
            listed.extend(_paths(a, b, f"{prefix}/{i}"))
        return listed
    if left != right:
        return [f"{prefix or '<root>'}: {left!r} vs {right!r}"]
    return []


def _load() -> Cassette:
    return Cassette.from_json(FIXTURE.read_text(encoding="utf-8"))


def test_t311_replay_1_2_25_cassette_zero_drift_no_root() -> None:
    """Cassette from 1.2.25 replays on the locked stack with no drift and no root."""
    base = _load()
    assert [s.node for s in base.steps] == list(NODES)
    raw = json.loads(FIXTURE.read_text(encoding="utf-8"))
    assert set(raw["steps"][0]["input"]["messages"][0]) == {"langchain_message"}

    graph = build()
    fresh = replay_run(graph, base, serve=True)
    assert fresh.drifts == ()
    assert [c.how for c in fresh.calls] == ["served", "served", "served"]
    assert fresh.rebind_skipped == ()

    live = replay_run(graph, base, serve=False)
    assert live.drifts == ()

    probes = probe_nodes(graph, [base], set(NODES))
    assert all(probes[n].drifted is False for n in NODES)
    labels = classify(
        (),
        ({s.node: s.code for s in base.steps}, {s.node: s.code for s in fresh.steps}),
        probes,
    )
    assert labels.root == ()


def test_t311_uuid5_derived_message_ids_ignored_on_base_message_and_encode() -> None:
    """1.3-style derived ids must not compare or key-mismatch for BaseMessage / encode form."""
    id_a, id_b = _derived(_RUN_A), _derived(_RUN_B)
    left = {
        "messages": [
            HumanMessage("hi", id=id_a),
            AIMessage(
                "thinking",
                id=id_a + "-ai",
                tool_calls=[
                    {"name": "search", "args": {"q": "x"}, "id": "call_1", "type": "tool_call"}
                ],
            ),
            ToolMessage("found", tool_call_id="call_1", name="search", id=id_a + "-t"),
        ]
    }
    right = {
        "messages": [
            HumanMessage("hi", id=id_b),
            AIMessage(
                "thinking",
                id=id_b + "-ai",
                tool_calls=[
                    {"name": "search", "args": {"q": "x"}, "id": "call_1", "type": "tool_call"}
                ],
            ),
            ToolMessage("found", tool_call_id="call_1", name="search", id=id_b + "-t"),
        ]
    }
    assert normalize(left) == normalize(right)
    assert key_view(left) == key_view(right)

    enc_l = {
        "messages": [
            {"langchain_message": message_to_dict(HumanMessage("hi", id=id_a))},
            {
                "langchain_message": message_to_dict(
                    AIMessage(
                        "thinking",
                        id=id_a + "-ai",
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
                    ToolMessage("found", tool_call_id="call_1", name="search", id=id_a + "-t")
                )
            },
        ]
    }
    enc_r = json.loads(json.dumps(enc_l))
    enc_r["messages"][0]["langchain_message"]["data"]["id"] = id_b
    enc_r["messages"][1]["langchain_message"]["data"]["id"] = id_b + "-ai"
    enc_r["messages"][2]["langchain_message"]["data"]["id"] = id_b + "-t"
    assert normalize(enc_l) == normalize(enc_r)
    if key_view(enc_l) != key_view(enc_r):
        dump = "\n".join(_paths(key_view(enc_l), key_view(enc_r)))
        raise AssertionError(f"encode-form key_view still sees derived ids:\n{dump}")

    base = Cassette(
        inputs=dict(PROMPT),
        steps=[Step(node="model", input={"messages": [enc_l["messages"][0]]}, output=enc_l)],
    )
    fresh = [
        Step(node="model", input={"messages": [enc_r["messages"][0]]}, output=enc_r),
    ]
    assert compared_run(base, fresh, (Call("model", "live"),), None).drifts == ()


def test_t311_plain_role_dict_bare_id_key_view_ignores_derived_id() -> None:
    """Serve key ignores derived uuid5 ids on allowlisted plain/role message dicts (T317)."""
    id_a, id_b = _derived(_RUN_A), _derived(_RUN_B)
    role_l = {"messages": [{"role": "user", "content": "hi", "id": id_a}]}
    role_r = {"messages": [{"role": "user", "content": "hi", "id": id_b}]}
    plain_l = {"messages": [{"type": "human", "content": "hi", "id": id_a}]}
    plain_r = {"messages": [{"type": "human", "content": "hi", "id": id_b}]}

    assert normalize(role_l) == normalize(role_r)
    assert normalize(plain_l) == normalize(plain_r)

    assert key_view(role_l) == key_view(role_r)
    assert key_view(plain_l) == key_view(plain_r)
    assert _paths(key_view(role_l), key_view(role_r)) == []
    assert _paths(key_view(plain_l), key_view(plain_r)) == []

    assert key_view(role_l, mask_volatile=True) == key_view(role_r, mask_volatile=True)
    assert key_view(plain_l, mask_volatile=True) == key_view(plain_r, mask_volatile=True)

    # Compare-side root labelling still ignores bare id (same input once normalized).
    base: dict[str, NodeIO] = {
        "n": NodeIO(input=role_l, output={"messages": [{"role": "assistant", "content": "ok"}]})
    }
    new: dict[str, NodeIO] = {
        "n": NodeIO(input=role_r, output={"messages": [{"role": "assistant", "content": "ok"}]})
    }
    assert diff_cassettes(base, new) == {}


def test_t311_plain_role_dict_content_change_still_changes_key_view() -> None:
    """Coerced message dicts must not hide real content diffs from serve matching."""
    id_a = _derived(_RUN_A)
    left = {"messages": [{"type": "human", "content": "hi", "id": id_a}]}
    right = {"messages": [{"type": "human", "content": "bye", "id": id_a}]}
    assert key_view(left) != key_view(right)


def test_t311_non_allowlisted_message_dict_not_coerced_for_key_view() -> None:
    """Unknown roles and dicts without content keep bare id visible in key_view (T177-style)."""
    id_a, id_b = _derived(_RUN_A), _derived(_RUN_B)
    admin_l = {"messages": [{"role": "admin", "content": "hi", "id": id_a}]}
    admin_r = {"messages": [{"role": "admin", "content": "hi", "id": id_b}]}
    assert key_view(admin_l) != key_view(admin_r)
    assert _paths(key_view(admin_l), key_view(admin_r)) == [f"/messages/0/id: {id_a!r} vs {id_b!r}"]

    no_content_l = {"messages": [{"role": "user", "id": id_a}]}
    no_content_r = {"messages": [{"role": "user", "id": id_b}]}
    assert key_view(no_content_l) != key_view(no_content_r)


def test_t311_content_change_still_drifts_as_root() -> None:
    base = _load()
    head = build(model_text="thinking harder")
    fresh = replay_run(head, base, serve=True)
    assert [d.node for d in fresh.drifts] == ["model"]
    probes = probe_nodes(head, [base], set(NODES))
    assert probes["model"].drifted is True
    labels = classify(
        {d.node for d in fresh.drifts},
        ({s.node: s.code for s in base.steps}, {s.node: s.code for s in fresh.steps}),
        probes,
    )
    assert "model" in labels.root
