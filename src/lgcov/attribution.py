"""T101a: the attribution benchmark. Does lgcov name the node a change broke (root) and the
nodes that only inherited it (propagated)? Scoring and the report are pure; `lgcov bench`
in cli.py records each benchmark on base, replays head, and hands the labels here.

A benchmark file (YAML): `graph: <file.py>:<attr>`; base and head as `base_patch` and
`head_patch` (whole graph files, for fixtures) or `base_ref` and `head_ref` (git refs in
`repo`, default the file's folder); `cases` (graph inputs); `expected: {root, propagated}`
(node names, a subgraph's inner nodes as `<subgraph node>.<inner node>`); `notes`; and
`hard_cases` from HARD_CASES.

T100a, for real rows: `status: labels_pending_human_review` (listed, never run or scored,
left out of micro and macro), or T100's `status: labels_reviewed` (a human confirmed the
labels, but the row can't run yet: listed the same way, shown apart); `changed_nodes`
(each a diff change: `file`, `change`, the graph `nodes` it belongs to); and `evidence`,
the diff lines behind each label (`node`, `label`, `at` = <file>:<line> of the first + line
on head, `diff`, an optional `why`).
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from statistics import fmean
from typing import Any, Literal, Protocol, cast

from lgcov.miss_rate import MissRate
from lgcov.miss_rate import render as render_miss_rates
from lgcov.normalize import key_view
from lgcov.stats import wilson

HARD_CASES = ("send_fanout", "subgraph", "loop")
Labels = Literal["root", "propagated"]
PENDING_REVIEW = "labels_pending_human_review"  # T100a: labels a human hasn't checked
LABELS_REVIEWED = "labels_reviewed"  # T100: labels confirmed, the row can't run yet
STATUSES = (PENDING_REVIEW, LABELS_REVIEWED)  # no status: labels confirmed, and it runs


@dataclass(frozen=True)
class Changed:
    """T100a: one change in the PR's diff, and the graph nodes it belongs to."""

    file: str
    change: str
    nodes: tuple[str, ...]


@dataclass(frozen=True)
class Evidence:
    """T100a: diff lines behind a label. `at`: <file>:<line> of the first + line on head."""

    node: str
    label: Labels
    at: str
    diff: str  # verbatim diff lines, each starting with +, - or a space
    why: str = ""


@dataclass(frozen=True)
class Benchmark:
    name: str
    graph: str  # "<file.py>:<attr>", the path relative to the patches' or the repo's root
    cases: tuple[dict[str, object], ...]
    root: frozenset[str]  # expected
    propagated: frozenset[str]
    folder: Path  # the file's folder: patches and repo resolve against it
    base_patch: str | None = None
    head_patch: str | None = None
    base_ref: str | None = None
    head_ref: str | None = None
    repo: str = "."
    pythonpath: tuple[str, ...] = ()  # T166: folders to import from, inside each side's root
    notes: str = ""
    hard_cases: tuple[str, ...] = ()
    status: str = ""  # one of STATUSES, or "" once the labels are confirmed and it can run
    changed_nodes: tuple[Changed, ...] = ()
    evidence: tuple[Evidence, ...] = ()
    ignore_paths: tuple[str, ...] = ()  # JSON pointers `--from-runs` masks, as lgcov.yaml's


def _names(value: object, where: str) -> frozenset[str]:
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise ValueError(f"{where} must be a list of node names")
    return frozenset(value)


def _text(raw: Mapping[object, object], key: str) -> str | None:
    value = raw.get(key)
    if value is not None and not isinstance(value, str):
        raise ValueError(f"'{key}' must be a string")
    return value


def _changed(raw: object) -> tuple[Changed, ...]:
    if raw is None:
        return ()
    if not isinstance(raw, list) or not all(isinstance(c, dict) for c in raw):
        raise ValueError("'changed_nodes' must be a list of {file, change, nodes}")
    found = []
    for c in raw:
        file, change = _text(c, "file"), _text(c, "change")
        if not file or not change:
            raise ValueError("each of 'changed_nodes' needs a 'file' and a 'change'")
        found.append(Changed(file, change, tuple(sorted(_names(c.get("nodes"), "nodes")))))
    return tuple(found)


def _evidence(
    raw: object, root: frozenset[str], propagated: frozenset[str]
) -> tuple[Evidence, ...]:
    if raw is None:
        return ()
    if not isinstance(raw, list) or not all(isinstance(e, dict) for e in raw):
        raise ValueError("'evidence' must be a list of {node, label, at, diff}")
    expected: dict[str, frozenset[str]] = {"root": root, "propagated": propagated}
    found = []
    for e in raw:
        node, label, at, diff = (_text(e, k) or "" for k in ("node", "label", "at", "diff"))
        if label not in expected:
            raise ValueError(f"evidence for `{node}`: 'label' must be root or propagated")
        if node not in expected[label]:
            raise ValueError(f"evidence: `{node}` isn't an expected {label}")
        if not re.fullmatch(r"[^\s:]+:\d+", at):
            raise ValueError(f"evidence for `{node}`: 'at' must be <file>:<line>, got {at!r}")
        if not diff or not all(line[:1] in "+- " and line for line in diff.splitlines()):
            raise ValueError(f"evidence for `{node}`: each diff line must start with +, - or ' '")
        typed: Labels = "root" if label == "root" else "propagated"
        found.append(Evidence(node, typed, at, diff, _text(e, "why") or ""))
    if found:  # a row that gives evidence gives it for every label
        backed = {(e.node, e.label) for e in found}
        for label, nodes in expected.items():
            missing = sorted(n for n in nodes if (n, label) not in backed)
            if missing:
                raise ValueError(f"no evidence for {label} {_nodes(missing)}")
    return tuple(found)


def _pythonpath(value: object) -> tuple[str, ...]:
    # T166: a folder outside the side would give both sides one copy of its modules.
    if value is None:
        return ()
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise ValueError("'pythonpath' must be a list of folders inside the side's root")
    for v in value:
        if Path(v).is_absolute() or ".." in Path(v).parts:
            raise ValueError(f"'pythonpath' must stay inside the side's root, got {v!r}")
    return tuple(value)


def _ignore_paths(value: object) -> tuple[str, ...]:
    if value is None:
        return ()
    if not isinstance(value, list) or not all(isinstance(v, str) and v[:1] == "/" for v in value):
        raise ValueError("'ignore_paths' must be a list of JSON pointers starting with '/'")
    return tuple(value)


def parse_benchmark(name: str, raw: object, folder: Path) -> Benchmark:
    """One benchmark file, validated (pure)."""
    if not isinstance(raw, dict):
        raise ValueError("a benchmark file must be a mapping")
    graph = _text(raw, "graph")
    if not graph or ":" not in graph:
        raise ValueError("'graph' must be '<file.py>:<attr>'")
    patches = (_text(raw, "base_patch"), _text(raw, "head_patch"))
    refs = (_text(raw, "base_ref"), _text(raw, "head_ref"))
    if not all(patches) and not all(refs):
        raise ValueError("needs base_patch and head_patch, or base_ref and head_ref")
    cases = raw.get("cases")
    if not isinstance(cases, list) or not cases or not all(isinstance(c, dict) for c in cases):
        raise ValueError("'cases' must be a non-empty list of graph inputs")
    expected = raw.get("expected")
    if not isinstance(expected, dict):
        raise ValueError("'expected' must map root and propagated to node names")
    hard = raw.get("hard_cases") or []
    if not isinstance(hard, list) or not set(hard) <= set(HARD_CASES):
        raise ValueError(f"'hard_cases' must be a list from {list(HARD_CASES)}")
    status = _text(raw, "status") or ""
    if status and status not in STATUSES:
        raise ValueError(f"'status' must be one of {list(STATUSES)}, or left out, got {status!r}")
    root = _names(expected.get("root"), "expected.root")
    propagated = _names(expected.get("propagated"), "expected.propagated")
    return Benchmark(
        name=name,
        graph=graph,
        cases=tuple(cases),
        root=root,
        propagated=propagated,
        folder=folder,
        base_patch=patches[0],
        head_patch=patches[1],
        base_ref=refs[0],
        head_ref=refs[1],
        repo=_text(raw, "repo") or ".",
        pythonpath=_pythonpath(raw.get("pythonpath")),
        notes=_text(raw, "notes") or "",
        hard_cases=tuple(str(h) for h in hard),
        status=status,
        changed_nodes=_changed(raw.get("changed_nodes")),
        evidence=_evidence(raw.get("evidence"), root, propagated),
        ignore_paths=_ignore_paths(raw.get("ignore_paths")),
    )


@dataclass(frozen=True)
class Score:
    tp: int
    fp: int
    fn: int

    @property
    def precision(self) -> float:
        found = self.tp + self.fp
        return self.tp / found if found else (1.0 if not self.fn else 0.0)

    @property
    def recall(self) -> float:
        expected = self.tp + self.fn
        return self.tp / expected if expected else (1.0 if not self.fp else 0.0)

    @property
    def f1(self) -> float:
        p, r = self.precision, self.recall
        return 2 * p * r / (p + r) if p + r else 0.0


def score(found: Collection[str], expected: Collection[str]) -> Score:
    hit = set(found) & set(expected)
    return Score(len(hit), len(set(found) - hit), len(set(expected) - hit))


# T162: why a node whose code changed and that drifted is neither root nor propagated.
NEEDS_LIVE = "needs live probe; noise threshold pending T211"
NOT_PROBED = "not probed: scored from saved runs"
NO_FINGERPRINT = "no fingerprint: a subgraph or the like (T193)"
UNEXPLAINED = (
    "drifted with no changed node before it: a change outside node code, an edited recording, "
    "or a live call's variation"
)
# T238: a node only one side ran, when the other side's graph isn't known. By the missing graph.
_CANT_TELL = ": an added or removed node can't be told from one a run didn't reach"
GRAPH_NOT_GIVEN = {
    "base": "only the PR ran it, and base's graph wasn't given" + _CANT_TELL,
    "head": "only base ran it, and the PR's graph wasn't given" + _CANT_TELL,
}
ROUTING = "routing change at {}"  # T175: why a node whose own output didn't drift is root


# T211: what a node under its noise threshold reads as. Never "cleared": a one-number regression
# in a long report sits inside the spread, and the KPI judge decides that, not this check.
NO_DRIFT_ABOVE_NOISE = "no drift detected above noise (K={})"
DRIFT_ABOVE_NOISE = "drift above noise (K={})"
# T211 live probe: `lgcov bench --live-probe`, off by default. Re-runs only inconclusive nodes
# on recorded inputs, N=5, temperature 0 + fixed seed (Ollama $0 on #81).
LIVE_PROBE_N = 5
Distance = Callable[[object, object], float]


def _words(value: object) -> frozenset[str]:
    return frozenset(json.dumps(value, sort_keys=True, default=str).split())


def word_jaccard(a: object, b: object) -> float:
    """T211: 0 for equal outputs, else how little their word sets overlap, up to 1. Never 0 for
    unequal ones: the extra 1 below counts the difference a word set doesn't show, like order."""
    if a == b:
        return 0.0
    first, second = _words(a), _words(b)
    return 1 - len(first & second) / (len(first | second) + 1)


@dataclass(frozen=True)
class NoiseCheck:
    """T211: the evidence behind one node's verdict. `k`: head's samples."""

    k: int
    spread: float  # the largest distance between two of base's samples: the node's A/A spread
    min_head_to_base: float

    @property
    def drifted(self) -> bool:
        return self.min_head_to_base > self.spread

    @property
    def verdict(self) -> str:
        return (DRIFT_ABOVE_NOISE if self.drifted else NO_DRIFT_ABOVE_NOISE).format(self.k)


def noise_check(
    base: Sequence[object], head: Sequence[object], distance: Distance = word_jaccard
) -> NoiseCheck:
    """T211: `base`: the node's recorded output and base's code run again on the same input;
    `head`: head's code on that input. Drift needs head's nearest sample to be further from base
    than base's samples are from each other, so it misses a shift smaller than the spread. One
    base sample has no spread: any difference is drift, as for a node that repeats exactly."""
    spread = max((distance(a, b) for i, a in enumerate(base) for b in base[i + 1 :]), default=0.0)
    return NoiseCheck(len(head), spread, min(distance(a, b) for a in base for b in head))


def drift_exceeds_noise(
    base: Sequence[object], head: Sequence[object], distance: Distance = word_jaccard
) -> bool:
    """T162, T211: do head's samples of a node differ from base's by more than its own noise?"""
    return noise_check(base, head, distance).drifted


LiveProbeLabel = Literal["root", "propagated", "inconclusive"]


def live_probe_verdict(check: NoiseCheck) -> LiveProbeLabel:
    """T211 live probe (`--live-probe`, off by default; N=LIVE_PROBE_N; recorded inputs only).

    - root if probe output differs from base beyond the A/A noise floor on the same inputs
    - propagated if probe on head-inputs matches base behaviour
    - still inconclusive if probe noise ≥ the drift

    `check` is `noise_check` of one inconclusive node re-run on recorded inputs: `k` is N,
    `spread` is the A/A noise floor, `min_head_to_base` is drift. Matching base behaviour is
    distance 0 on those inputs (the recorded inputs when both sides used them; otherwise the
    base-input probe, which is what T162 uses for propagated).
    """
    if check.min_head_to_base > check.spread:
        return "root"
    if check.min_head_to_base == 0.0:
        return "propagated"
    return "inconclusive"


def apply_live_probe(row: Result, checks: Mapping[str, NoiseCheck]) -> Result:
    """Relabel only nodes that were inconclusive. Prints N, noise floor, and drift per node
    via `live_probe` on the row. Decision rule: see `live_probe_verdict`."""
    unsure = dict(row.inconclusive)
    root = set(row.found_root)
    propagated = set(row.found_propagated)
    used: dict[str, NoiseCheck] = {}
    for node, check in sorted(checks.items()):
        if node not in unsure:
            continue
        used[node] = check
        why = (
            f"{check.verdict}: N={check.k}, noise floor {check.spread:.3f}, "
            f"drift {check.min_head_to_base:.3f}"
        )
        del unsure[node]
        verdict = live_probe_verdict(check)
        if verdict == "root":
            root.add(node)
        elif verdict == "propagated":
            propagated.add(node)
        else:
            unsure[node] = why
    found_root, found_prop = tuple(sorted(root)), tuple(sorted(propagated))
    return replace(
        row,
        found_root=found_root,
        found_propagated=found_prop,
        root=score(found_root, row.expected_root),
        propagated=score(found_prop, row.expected_propagated),
        inconclusive=tuple(sorted(unsure.items())),
        live_probe=tuple(sorted(used.items())),
    )


@dataclass(frozen=True)
class Probe:
    """T162: a node run with head's code on the input base recorded for it. `drifted` is None
    when it couldn't run offline, and `reason` says why."""

    drifted: bool | None
    reason: str = ""


@dataclass(frozen=True)
class NodeLabels:
    root: tuple[str, ...]
    propagated: tuple[str, ...]
    inconclusive: dict[str, str]  # node: why
    # T175: the roots that are a changed router's source node, with the runs each is root of.
    routing: dict[str, int] = field(default_factory=dict)
    # T239: changed part names on a labelled unit (from the recording vs head's parts).
    parts: dict[str, tuple[str, ...]] = field(default_factory=dict)
    # T318: Send-sibling attribution detail (payload hashes / proven sibling), per node.
    notes: dict[str, str] = field(default_factory=dict)


def verdict_json(labels: NodeLabels, unsupported_reason: str | None = None) -> str:
    """Canonical labels for a run: root / propagated / inconclusive / unsupported, no
    stream or `_run_root` order. Byte-identical when only sibling event order differs."""
    doc = {
        "inconclusive": dict(sorted(labels.inconclusive.items())),
        "notes": dict(sorted(labels.notes.items())),
        "propagated": list(labels.propagated),
        "root": list(labels.root),
        "unsupported": unsupported_reason,
    }
    return json.dumps(doc, indent=2, sort_keys=True) + "\n"


def reducer_keys(channels: Mapping[str, str] | None) -> frozenset[str]:
    """State channels that merge concurrent writes (`BinaryOperatorAggregate`)."""
    if not channels:
        return frozenset()
    return frozenset(k for k, fp in channels.items() if fp.startswith("BinaryOperatorAggregate"))


def _stable(value: object) -> str:
    try:
        return json.dumps(value, sort_keys=True, default=str)
    except TypeError:
        return repr(value)


def shared_reducer_writers(
    steps: Sequence[tuple[str, object, object]],
    keys: Collection[str],
) -> dict[str, tuple[str, ...]]:
    """Reducer key → nodes that wrote it in one superstep (same recorded input)."""
    by_input: dict[str, list[tuple[str, object]]] = {}
    for node, inp, out in steps:
        by_input.setdefault(_stable(inp), []).append((node, out))
    found: dict[str, set[str]] = {}
    for group in by_input.values():
        if len({n for n, _ in group}) < 2:
            continue
        for key in keys:
            writers = [n for n, out in group if isinstance(out, Mapping) and key in out]
            if len(set(writers)) >= 2:
                found.setdefault(key, set()).update(writers)
    return {k: tuple(sorted(v)) for k, v in sorted(found.items())}


def merged_key_readers(
    steps: Sequence[tuple[str, object, object]],
    writers: Mapping[str, Collection[str]],
) -> frozenset[str]:
    """Nodes that read a shared reducer key but did not write it (downstream of the merge)."""
    writing = {n for group in writers.values() for n in group}
    keys = {k for k, group in writers.items() if len(group) >= 2}
    readers: set[str] = set()
    for node, inp, out in steps:
        if node in writing:
            continue
        held = inp if isinstance(inp, Mapping) else {}
        wrote = out if isinstance(out, Mapping) else {}
        if any(k in held and k not in wrote for k in keys):
            readers.add(node)
    return frozenset(readers)


def firsts_without_stream_order(
    firsts: Sequence[str | None],
    writers: Mapping[str, Collection[str]],
    readers: Collection[str] = (),
) -> tuple[str | None, ...]:
    """Drop a first-drift name that is only a sibling writer or a merged-key reader.

    Root is Rule A (fingerprint + own-output probe), never callback / stream / `_run_root`
    order among parallel reducer siblings.
    """
    sibling = {n for group in writers.values() if len(group) >= 2 for n in group}
    skip = sibling | set(readers)
    return tuple(None if f in skip else f for f in firsts)


def demote_merged_readers(labels: NodeLabels, readers: Collection[str]) -> NodeLabels:
    """A node that only reads the merged reducer key is propagated, never root."""
    extra = tuple(n for n in labels.root if n in readers)
    if not extra:
        return labels
    return NodeLabels(
        tuple(n for n in labels.root if n not in readers),
        tuple(dict.fromkeys((*labels.propagated, *extra))),
        {n: why for n, why in labels.inconclusive.items() if n not in readers},
        {n: k for n, k in labels.routing.items() if n not in readers},
        {n: p for n, p in labels.parts.items() if n not in readers},
        {n: t for n, t in labels.notes.items() if n not in readers},
    )


class _SendStep(Protocol):
    @property
    def node(self) -> str: ...

    @property
    def input(self) -> object: ...

    @property
    def output(self) -> object: ...

    @property
    def goto(self) -> list[Any] | None: ...

    @property
    def routed(self) -> list[Any] | None: ...


@dataclass(frozen=True)
class SendSiblingPairing:
    """T318: base↔head pairing of one Send-target node's visits on a reducer key."""

    node: str
    key: str
    paired: tuple[tuple[str, str], ...]  # (base_hash, head_hash) short ids
    added: tuple[str, ...]
    removed: tuple[str, ...]
    proven: tuple[str, ...]  # base-side short hashes that pass single-swap
    note: str
    channel_drifted: bool = False
    # T323: set when add_messages single-swap is unsafe (checked before the real fold).
    block_reason: str | None = None
    block_pattern: str | None = None


_ADD_FP = "BinaryOperatorAggregate:_operator:add"


def payload_hash(value: object) -> str:
    """Short stable id of a normalised Send payload (serve-key view, no ignore_paths)."""
    try:
        text = json.dumps(key_view(value, (), False), sort_keys=True, default=str)
    except TypeError:
        text = repr(value)
    return hashlib.sha256(text.encode()).hexdigest()[:12]


def send_targets(steps: Sequence[Any]) -> frozenset[str]:
    """Node names that appear as `Send` targets in `goto` / `routed`."""
    found: set[str] = set()
    for step in steps:
        for bag in (getattr(step, "goto", None), getattr(step, "routed", None)):
            if not bag:
                continue
            for item in bag:
                if isinstance(item, Mapping) and "send" in item:
                    found.add(str(item["send"]))
    return frozenset(found)


def _reducer_kind(fp: str) -> Literal["add", "add_messages", "custom"]:
    if fp == _ADD_FP:
        return "add"
    if not fp.startswith("BinaryOperatorAggregate:"):
        return "custom"
    from langgraph.graph.message import add_messages

    from lgcov.unsupported import _operator_id

    if fp == f"BinaryOperatorAggregate:{_operator_id(add_messages)}":
        return "add_messages"
    return "custom"


def _writes(steps: Sequence[_SendStep], node: str, key: str) -> list[tuple[str, object]]:
    """Fan-out-order (step order) payload hash + reducer write for `node`."""
    out: list[tuple[str, object]] = []
    for step in steps:
        if step.node != node:
            continue
        wrote = step.output if isinstance(step.output, Mapping) else {}
        if key not in wrote:
            continue
        out.append((payload_hash(step.input), wrote[key]))
    return out


def _pair_hashes(
    base: Sequence[tuple[str, object]], head: Sequence[tuple[str, object]]
) -> tuple[list[tuple[int, int]], list[int], list[int]]:
    """Pair by payload hash; position among equal hashes is the only tie-break. Never force."""
    used_head: set[int] = set()
    paired: list[tuple[int, int]] = []
    by_hash: dict[str, list[int]] = {}
    for i, (h, _) in enumerate(head):
        by_hash.setdefault(h, []).append(i)
    cursor: dict[str, int] = {}
    for bi, (bh, _) in enumerate(base):
        opts = by_hash.get(bh, [])
        at = cursor.get(bh, 0)
        if at < len(opts):
            hi = opts[at]
            cursor[bh] = at + 1
            used_head.add(hi)
            paired.append((bi, hi))
    removed = [i for i in range(len(base)) if i not in {p[0] for p in paired}]
    added = [i for i in range(len(head)) if i not in used_head]
    return paired, removed, added


def _fold_add(writes: Sequence[object]) -> object:
    """Fold operator.add over reducer chunk writes (lists / values)."""
    if not writes:
        return []
    acc: Any = writes[0]
    for chunk in writes[1:]:
        acc = acc + chunk
    return acc


def _write_items(write: object) -> list[object]:
    """Messages in one sibling write. Does not assign ids."""
    from langchain_core.messages import BaseMessage

    if isinstance(write, (str, bytes, BaseMessage)):
        return [write]
    if isinstance(write, Mapping):
        return [write]
    if isinstance(write, Sequence):
        return list(write)
    return [write]


def _present_id(mid: object) -> str | None:
    """A usable message id. ``None`` and blank count as missing.

    LangGraph's ``ensure_message_ids`` stamps ``id=None`` before the write is recorded
    and leaves ``id=""`` (``keep_empty`` on ``add_messages``). Blank is still no id.
    """
    if isinstance(mid, str) and mid != "":
        return mid
    return None


def _id_and_remove(item: object) -> tuple[str | None, bool]:
    """`(id, is_remove)` for a write item. ``None`` id means the message has none.

    Does not call ``add_messages``: that reducer would assign a uuid and hide a missing id.
    """
    from langchain_core.messages import BaseMessage, RemoveMessage
    from langgraph.graph.message import REMOVE_ALL_MESSAGES

    from lgcov.normalize import _encoded_message

    if isinstance(item, BaseMessage):
        remove = isinstance(item, RemoveMessage) or item.id == REMOVE_ALL_MESSAGES
        return _present_id(item.id), remove
    if isinstance(item, dict):
        encoded = _encoded_message(cast(dict[object, object], item))
        if encoded is not None:
            remove = isinstance(encoded, RemoveMessage) or encoded.id == REMOVE_ALL_MESSAGES
            return _present_id(encoded.id), remove
        raw = item.get("id")
        kind = item.get("type", item.get("role"))
        remove = kind in ("remove", "RemoveMessage") or raw == REMOVE_ALL_MESSAGES
        return _present_id(raw), remove
    return None, False


# visit index, sibling hash, message index, id, is_remove
_Peek = tuple[int, str, int, str | None, bool]


def _side_messages(writes: Sequence[tuple[str, object]]) -> list[_Peek]:
    rows: list[_Peek] = []
    for index, (sib, write) in enumerate(writes):
        for msg_i, item in enumerate(_write_items(write)):
            mid, remove = _id_and_remove(item)
            rows.append((index, sib, msg_i, mid, remove))
    return rows


def _collision(rows: Sequence[_Peek]) -> tuple[str, str] | None:
    owners: dict[str, tuple[int, str]] = {}
    for index, sib, _msg_i, mid, remove in rows:
        if remove or not isinstance(mid, str):
            continue
        prev = owners.get(mid)
        if prev is not None and prev[0] != index:
            left, right = sorted((prev[1], sib))
            return (
                f"siblings {left},{right} both write message id {mid}",
                "add_messages_id_collision",
            )
        owners[mid] = (index, sib)
    return None


def _remove_hit(rows: Sequence[_Peek]) -> tuple[str, str] | None:
    for _index, sib, _msg_i, _mid, remove in rows:
        if remove:
            return (
                f"sibling {sib} writes RemoveMessage/REMOVE_ALL_MESSAGES",
                "add_messages_remove",
            )
    return None


def _missing_hit(rows: Sequence[_Peek]) -> tuple[str, str] | None:
    for _index, sib, msg_i, mid, remove in rows:
        if mid is None and not remove:
            return (f"sibling {sib} message {msg_i} has no id", "add_messages_missing_id")
    return None


def _add_messages_block(
    base_w: Sequence[tuple[str, object]], head_w: Sequence[tuple[str, object]]
) -> tuple[str, str] | None:
    """Collision, then remove, then missing id.

    Each side is checked on its own: the same id on base and head is a normal replace.
    """
    sides = (_side_messages(base_w), _side_messages(head_w))
    for rows in sides:
        hit = _collision(rows)
        if hit is not None:
            return hit
    for rows in sides:
        hit = _remove_hit(rows)
        if hit is not None:
            return hit
    for rows in sides:
        hit = _missing_hit(rows)
        if hit is not None:
            return hit
    return None


def _message_fold_key(message: object) -> tuple[object, ...]:
    """`(id, type, content, tool_calls)` for one folded message.

    ``fields`` is the T300/T311 compare view (tool-call ids dropped). The message id is kept.
    """
    from langchain_core.messages import BaseMessage

    from lgcov.messages import fields

    if not isinstance(message, BaseMessage):
        return (None, type(message).__name__, message, ())
    body = fields(message)
    calls = body.get("tool_calls", [])
    frozen: tuple[tuple[object, object], ...] = ()
    if isinstance(calls, list):
        frozen = tuple(
            (call.get("name"), call.get("args")) for call in calls if isinstance(call, dict)
        )
    return (message.id, body.get("type"), body.get("content"), frozen)


def _fold_add_messages(writes: Sequence[object]) -> tuple[tuple[object, ...], ...]:
    """Fold with real ``add_messages`` (same id replaces, new id appends).

    Call only after ``_add_messages_block``: the reducer assigns a uuid to an id-less message.
    """
    import copy

    from langchain_core.messages import BaseMessage
    from langgraph.graph.message import Messages, add_messages

    acc: list[BaseMessage] = []
    for write in writes:
        nxt = add_messages(cast(Messages, acc), cast(Messages, copy.deepcopy(write)))
        if isinstance(nxt, BaseMessage):
            acc = [nxt]
        elif isinstance(nxt, list):
            acc = [item for item in nxt if isinstance(item, BaseMessage)]
        else:
            acc = []
    return tuple(_message_fold_key(message) for message in acc)


def pair_send_siblings(
    base_steps: Sequence[_SendStep],
    head_steps: Sequence[_SendStep],
    channels: Mapping[str, str] | None,
) -> SendSiblingPairing | None:
    """Pair one Send fan-out worker on a reducer key, or None when not applicable."""
    if not channels:
        return None
    targets = send_targets(base_steps) | send_targets(head_steps)
    keys = reducer_keys(channels)
    for node in sorted(targets):
        for key in sorted(keys):
            base_w = _writes(base_steps, node, key)
            head_w = _writes(head_steps, node, key)
            if len(base_w) < 1 and len(head_w) < 1:
                continue
            if len(base_w) + len(head_w) < 2:
                continue
            fp = channels.get(key, "")
            kind = _reducer_kind(fp)
            paired_ix, removed_ix, added_ix = _pair_hashes(base_w, head_w)
            paired = tuple((base_w[bi][0], head_w[hi][0]) for bi, hi in paired_ix)
            added = tuple(head_w[i][0] for i in added_ix)
            removed = tuple(base_w[i][0] for i in removed_ix)
            proven: list[str] = []
            drifted = False
            block_reason: str | None = None
            block_pattern: str | None = None
            if kind == "add_messages":
                blocked = _add_messages_block(base_w, head_w)
                if blocked is not None:
                    block_reason, block_pattern = blocked
            if kind == "add" and not added and not removed and paired_ix:
                base_fold = _fold_add([w for _, w in base_w])
                head_slots = [head_w[hi][1] for _, hi in sorted(paired_ix, key=lambda p: p[0])]
                if len(head_slots) == len(base_w):
                    drifted = _fold_add(head_slots) != base_fold
                    if drifted:
                        for bi, _hi in paired_ix:
                            trial = list(head_slots)
                            trial[bi] = base_w[bi][1]
                            if _fold_add(trial) == base_fold:
                                proven.append(base_w[bi][0])
            elif (
                kind == "add_messages"
                and block_reason is None
                and not added
                and not removed
                and paired_ix
            ):
                # Base fan-out order (paired by payload, slotted by base index). Never sort by hash.
                base_fold = _fold_add_messages([w for _, w in base_w])
                head_slots = [head_w[hi][1] for _, hi in sorted(paired_ix, key=lambda p: p[0])]
                if len(head_slots) == len(base_w):
                    drifted = _fold_add_messages(head_slots) != base_fold
                    if drifted:
                        for bi, _hi in paired_ix:
                            trial = list(head_slots)
                            trial[bi] = base_w[bi][1]
                            if _fold_add_messages(trial) == base_fold:
                                proven.append(base_w[bi][0])
            note = (
                f"paired [{', '.join(f'{a}/{b}' for a, b in paired)}]; "
                f"removed [{', '.join(removed)}]; "
                f"added [{', '.join(added)}]; "
                f"proven [{', '.join(proven)}]"
            )
            return SendSiblingPairing(
                node,
                key,
                paired,
                added,
                removed,
                tuple(proven),
                note,
                drifted,
                block_reason,
                block_pattern,
            )
    return None


def apply_send_sibling_labels(
    labels: NodeLabels,
    base_steps: Sequence[_SendStep],
    head_steps: Sequence[_SendStep],
    channels: Mapping[str, str] | None,
) -> tuple[NodeLabels, Any]:
    """T318/T323: label a Send fan-out worker by single-swap, or unsupported.

    ``operator.add`` folds with ``+``. ``add_messages`` folds with langgraph's reducer
    after collision / remove / missing-id checks. Custom reducers stay unsupported.
    ``add_messages_swap`` is retired.

    Second value is `Unsupported | None` (lazy import avoids a cycle with that module).
    """
    from lgcov.unsupported import Unsupported

    pairing = pair_send_siblings(base_steps, head_steps, channels)
    if pairing is None or not channels:
        return labels, None
    kind = _reducer_kind(channels.get(pairing.key, ""))
    empty = NodeLabels((), (), {}, dict(labels.routing), dict(labels.parts))
    if pairing.block_pattern is not None and pairing.block_reason is not None:
        return empty, Unsupported(pairing.block_reason, pairing.block_pattern)
    if kind == "custom":
        return empty, Unsupported(
            f"custom reducer on channel {pairing.key!r} is not supported for single-swap "
            "Send-sibling attribution",
            "custom_reducer",
        )
    node, notes = pairing.node, {**labels.notes, pairing.node: pairing.note}
    # Order-only / identical fold → notes only, no root/changed.
    if not pairing.added and not pairing.removed and not pairing.channel_drifted:
        return replace(labels, notes=notes), None
    if pairing.added or pairing.removed or not pairing.proven:
        unsure = {
            **{n: w for n, w in labels.inconclusive.items() if n != node},
            node: f"changed: {pairing.note}",
        }
        return NodeLabels(
            tuple(n for n in labels.root if n != node),
            tuple(n for n in labels.propagated if n != node),
            unsure,
            {n: k for n, k in labels.routing.items() if n != node},
            {n: p for n, p in labels.parts.items() if n != node},
            notes,
        ), None
    return NodeLabels(
        tuple(dict.fromkeys((*labels.root, node))),
        tuple(n for n in labels.propagated if n != node),
        {n: w for n, w in labels.inconclusive.items() if n != node},
        labels.routing,
        labels.parts,
        notes,
    ), None


def classify(
    drifted: Collection[str],
    codes: tuple[Mapping[str, str | None], Mapping[str, str | None]],
    probes: Mapping[str, Probe],
    graphs: tuple[Collection[str] | None, Collection[str] | None] = (None, None),
) -> NodeLabels:
    """T162: each drifted node is root when its fingerprint changed (base's code against head's)
    and it drifts on base's recorded input (`probes`), propagated when it only drifts because its
    input did. T212: a comment, a reformat or the node function's own docstring doesn't change a
    fingerprint.

    T238: a node only one side ran is root when the other side's graph (`graphs`: base's and
    head's node names, None when not known) doesn't have it: the PR added or removed it. In both
    graphs, a run just didn't reach it, which is its input's doing: propagated, unless
    `explain_runs` finds nothing before it. A side that ran a node has it, so only the other
    graph is needed; when that one isn't known, the node is inconclusive, never root."""
    base, head = codes
    root: list[str] = []
    propagated: list[str] = []
    inconclusive: dict[str, str] = {}
    for node in sorted(set(drifted)):
        probe = probes.get(node, Probe(None, NOT_PROBED))
        if node not in base or node not in head:
            missing = "head" if node in base else "base"
            other = graphs[1] if node in base else graphs[0]
            if other is None:
                inconclusive[node] = GRAPH_NOT_GIVEN[missing]
            elif node in other:
                propagated.append(node)
            else:
                root.append(node)
        elif base[node] is None or head[node] is None:
            inconclusive[node] = NO_FINGERPRINT
        elif base[node] == head[node] or probe.drifted is False:
            propagated.append(node)
        elif probe.drifted:
            root.append(node)
        else:
            inconclusive[node] = probe.reason
    return NodeLabels(tuple(root), tuple(propagated), inconclusive)


def explain_runs(
    labels: NodeLabels,
    first_drifts: Sequence[str | None],
    drifted: Sequence[Collection[str]],
    routers: tuple[Mapping[str, str | None], Mapping[str, str | None]] = ({}, {}),
    ran: Sequence[Sequence[str]] = (),
    same_input: Sequence[Collection[str]] = (),
    route_hits: Mapping[str, Collection[int]] | None = None,
) -> NodeLabels:
    """T162: a run whose first drifted node is neither root nor inconclusive has a cause no node's
    fingerprint shows: an edge, a router, a Send, an edited recording, or a live call's variation.
    That node is inconclusive, so `fail-on: root-drift` still fails on it, as first-drift
    attribution did. T230: a root or inconclusive node after it explains nothing about it.

    T230: propagated means the node's input differed. A node labelled propagated that drifted in a
    run where both sides gave it the same input (`same_input`, by run) is inconclusive too,
    wherever it ran: in a parallel branch it can come after an unrelated root. Empty when the
    inputs aren't known, which leaves the first-drift rule.

    T175 / T221: a node whose router fingerprint changed (`routers`: base's and head's, by source
    node) is root of each run where a node drifted after it, by base's order (`ran`), beside any
    root the run already has. A router with no fingerprint on either side, as in a recording from
    before they were kept, explains nothing. A router that ran after the run's first drifted node
    doesn't explain that node. With `route_hits` (T221), it is named only in the runs whose route
    differed (`route_changed_runs`); without it, T175's fingerprint-only rule stays for callers
    that don't pass probes."""
    base, head = routers
    edited = {n for n, code in base.items() if code and head.get(n) and head[n] != code}
    unsure = dict(labels.inconclusive)
    routing: dict[str, int] = {}
    for i, (first, nodes) in enumerate(zip(first_drifts, drifted, strict=True)):
        order = list(ran[i]) if i < len(ran) else []
        after = {r for r in edited & set(order) if set(nodes) - set(order[: order.index(r) + 1])}
        if route_hits is not None:
            after = {r for r in after if i in route_hits.get(r, ())}
        for router in after:
            routing[router] = routing.get(router, 0) + 1
        reached = order[: order.index(first) + 1] if first in order else order
        if first and not after & set(reached) and first not in {*labels.root, *unsure}:
            unsure[first] = UNEXPLAINED
        same = set(same_input[i]) if i < len(same_input) else set()
        for node in same & set(nodes) & set(labels.propagated):
            unsure[node] = UNEXPLAINED
    propagated = tuple(n for n in labels.propagated if n not in unsure)
    root = tuple(sorted({*labels.root, *routing}))
    return NodeLabels(
        root, propagated, unsure, dict(sorted(routing.items())), labels.parts, labels.notes
    )


@dataclass(frozen=True)
class Result:
    name: str
    found_root: tuple[str, ...]
    found_propagated: tuple[str, ...]
    root: Score
    propagated: Score
    seconds: float
    expected_root: tuple[str, ...] = ()
    expected_propagated: tuple[str, ...] = ()
    hard_cases: tuple[str, ...] = ()
    notes: str = ""
    error: str = ""  # the benchmark couldn't run: no scores
    status: str = ""  # one of STATUSES: listed, never run or scored
    first_drift: tuple[str, ...] = ()  # T162: the first node to drift in some run
    inconclusive: tuple[tuple[str, str], ...] = ()  # T162: (node, why), sorted
    noise: tuple[tuple[str, NoiseCheck], ...] = ()  # T211: each repeated node's evidence, sorted
    live_probe: tuple[tuple[str, NoiseCheck], ...] = ()  # T211: inconclusive-only live probe
    search_misses: tuple[str, ...] = ()  # T101-B: DuckDuckGo queries recorded live on #81
    invalid: tuple[str, ...] = ()  # T291: G1/G3/G6 — not scored
    grounding: str = ""  # "not checked" / "not re-checked (saved runs)" / ""
    recorded_empty: int = 0
    recorded_total: int = 0
    pages_status_0: int = 0  # T291: pinned pages recorded as status 0 (reported only)
    pages_total: int = 0
    pages_unstable: int = 0  # T292: 2xx pins whose two record fetches disagreed
    pages_not_fetched_base: int | None = None  # T295: None = omit line; int when known
    pages_not_fetched_head: int | None = None
    pages_not_fetched_legacy: bool = False  # --from-runs grounding.json without the key
    miss_rate: MissRate | None = None

    @property
    def pending(self) -> bool:
        """Not run because of its `status` (labels pending review, or reviewed but not runnable)."""
        return bool(self.status)

    @property
    def ok(self) -> bool:
        return (
            not self.error
            and not self.invalid
            and not (self.root.fp or self.root.fn)
            and not (self.propagated.fp or self.propagated.fn)
        )


def pending_result(b: Benchmark) -> Result:
    """T100a: the row for a benchmark with a `status`: never run, no scores."""
    zero = Score(0, 0, 0)
    expected = (tuple(sorted(b.root)), tuple(sorted(b.propagated)))
    return Result(b.name, (), (), zero, zero, 0.0, *expected, b.hard_cases, b.notes, "", b.status)


def _unscored(r: Result) -> bool:
    return bool(r.error or r.pending or r.invalid)


def _scored(results: Sequence[Result]) -> list[Result]:
    return [r for r in results if not _unscored(r)]


def micro(results: Sequence[Result], which: Labels) -> Score:
    """Every label of every benchmark counted together; errored and pending ones left out."""
    scores = [getattr(r, which) for r in _scored(results)]
    return Score(sum(s.tp for s in scores), sum(s.fp for s in scores), sum(s.fn for s in scores))


def macro(results: Sequence[Result], which: Labels) -> tuple[float, float, float]:
    """The mean of each benchmark's precision, recall and F1."""
    scores: list[Score] = [getattr(r, which) for r in _scored(results)]
    if not scores:
        return (0.0, 0.0, 0.0)
    return (
        fmean(s.precision for s in scores),
        fmean(s.recall for s in scores),
        fmean(s.f1 for s in scores),
    )


def _prf(p: float, r: float, f: float) -> str:
    return f"{p:.2f} / {r:.2f} / {f:.2f}"


def _nodes(names: Sequence[str]) -> str:
    return ", ".join(f"`{n}`" for n in names) or "—"


def _status(r: Result) -> str:
    if r.status == LABELS_REVIEWED:
        return "📝 labels reviewed, not run"
    if r.pending:
        return "⏳ pending review"
    if r.invalid:
        return "❌ INVALID"
    if r.error:
        return f"❌ run error: {r.error}"
    if r.ok:
        return "✓"
    return f"❌ known gap ({', '.join(r.hard_cases)})" if r.hard_cases else "❌"


def render_markdown(results: Sequence[Result], command: str, date: str, source: str = "") -> str:
    """docs/benchmark.md: a row per benchmark, micro and macro rows, the known gaps.
    `source` says where the benchmarks came from."""
    lines = [
        "# Attribution benchmark",
        "",
        f"Run {date}: does lgcov name the node a change broke (root) and the nodes that only "
        "inherited the damage (propagated)? Each benchmark records its cases on base, replays "
        "head, and compares lgcov's labels with hand-written ones"
        + (f": {source}" if source else "")
        + ". Precision / recall / F1:",
    ]
    invalid_rows = [r for r in results if r.invalid]
    if invalid_rows:
        n = len(invalid_rows)
        lines += [
            "",
            "## INVALID",
            "",
            f"{n} row{'s' if n != 1 else ''} INVALID (not scored):",
            "",
        ]
        lines += [f"- `{r.name}`: {'; '.join(r.invalid)}" for r in invalid_rows]
    g_lines: list[str] = []
    for r in results:
        if r.grounding:
            g_lines.append(f"- `{r.name}`: grounding: {r.grounding}")
        counts: list[str] = []
        if r.recorded_total:
            counts.append(f"recorded-empty {r.recorded_empty} of {r.recorded_total}")
        if r.pages_unstable:
            counts.append(f"unstable pages: {r.pages_unstable}")
        if r.pages_total:
            counts.append(f"pinned pages with status 0: {r.pages_status_0} of {r.pages_total}")
        if counts:
            g_lines.append(f"- `{r.name}`: {'; '.join(counts)}")
        if r.pages_not_fetched_legacy:
            g_lines.append(f"- `{r.name}`: fixture pages not fetched: not re-checked (saved runs)")
        elif r.pages_not_fetched_base is not None and r.pages_not_fetched_head is not None:
            g_lines.append(
                f"- `{r.name}`: fixture pages not fetched: "
                f"{r.pages_not_fetched_base} (base) / {r.pages_not_fetched_head} (head)"
            )
    if g_lines:
        lines += ["", "## Grounding", "", *g_lines]
    lines += [
        "",
        "| benchmark | root | propagated | found root | expected root | time | |",
        "|---|---|---|---|---|---|---|",
    ]
    for r in results:
        if _unscored(r):  # not scored: an errored row's zero Score would read as 1.00
            lines.append(f"| {r.name} | — | — | — | {_nodes(r.expected_root)} | — | {_status(r)} |")
            continue
        lines.append(
            f"| {r.name} | {_prf(r.root.precision, r.root.recall, r.root.f1)} "
            f"| {_prf(r.propagated.precision, r.propagated.recall, r.propagated.f1)} "
            f"| {_nodes(r.found_root)} | {_nodes(r.expected_root)} | {r.seconds:.2f} s "
            f"| {_status(r)} |"
        )
    root, prop = micro(results, "root"), micro(results, "propagated")
    if _scored(results):
        lines += [
            f"| **micro** | {_prf(root.precision, root.recall, root.f1)} "
            f"| {_prf(prop.precision, prop.recall, prop.f1)} | | | | |",
            f"| **macro** | {_prf(*macro(results, 'root'))} "
            f"| {_prf(*macro(results, 'propagated'))} | | | | |",
        ]
    else:  # nothing scored: no aggregate to show
        lines += ["| **micro** | — | — | | | | |", "| **macro** | — | — | | | | |"]
    misses = [(r.name, r.miss_rate) for r in results if r.miss_rate is not None]
    if misses:
        lines += ["", "## Served-node miss rate", "", render_miss_rates(misses)]
    pending = sum(r.status == PENDING_REVIEW for r in results)
    if pending:
        lines += [
            "",
            f"⏳ {pending} pending human review: listed, not run, and left out of micro and macro.",
        ]
    reviewed = sum(r.status == LABELS_REVIEWED for r in results)
    if reviewed:
        lines += [
            "",
            f"📝 {reviewed} with labels reviewed, not yet runnable: listed, not run, and left out"
            " of micro and macro.",
        ]
    gaps = [r for r in results if not r.ok and not r.pending and not r.invalid]
    if gaps:
        lines += ["", "## Known gaps", ""]
        for r in gaps:
            kinds = f" ({', '.join(r.hard_cases)})" if r.hard_cases else ""
            if r.error:
                lines.append(f"- `{r.name}`{kinds}: run error: {r.error}")
                continue
            unsure = "; ".join(f"`{n}` ({why})" for n, why in r.inconclusive)
            lines.append(
                f"- `{r.name}`{kinds}: lgcov said root {_nodes(r.found_root)}, expected "
                f"{_nodes(r.expected_root)}."
                + (f" Inconclusive: {unsure}." if unsure else "")
                + (f" {r.notes}" if r.notes else "")
            )
    if any(r.noise for r in results):  # T211: the evidence, whichever way each check went
        lines += ["", "## Noise checks", ""]
        lines += [
            f"- `{r.name}`: `{n}`: {c.verdict}: spread {c.spread:.3f}, nearest head sample "
            f"{c.min_head_to_base:.3f}"
            for r in results
            for n, c in r.noise
        ]
    if any(r.live_probe for r in results):
        lines += ["", "## Live probe", ""]
        lines += [
            f"- `{r.name}`: `{n}`: N={c.k}, noise floor {c.spread:.3f}, drift "
            f"{c.min_head_to_base:.3f}"
            for r in results
            for n, c in r.live_probe
        ]
    if any(r.search_misses for r in results):
        lines += ["", "## Search misses", ""]
        for r in results:
            if not r.search_misses:
                continue
            queries = ", ".join(f"`{q}`" for q in r.search_misses)
            lines.append(
                f"- `{r.name}`: {len(r.search_misses)} live DuckDuckGo miss(es): {queries}"
            )
    lines += ["", "Reproduce:", "", "```bash", command, "```", ""]
    return "\n".join(lines)


def _score_json(s: Score) -> dict[str, float]:
    return {
        "tp": s.tp,
        "fp": s.fp,
        "fn": s.fn,
        "precision": s.precision,
        "recall": s.recall,
        "f1": s.f1,
    }


def results_json(results: Sequence[Result]) -> str:
    """benchmark-results.json: per benchmark, then micro and macro."""
    doc = {
        "benchmarks": [
            {
                "name": r.name,
                "root": _score_json(r.root),
                "propagated": _score_json(r.propagated),
                "found_root": list(r.found_root),
                "found_propagated": list(r.found_propagated),
                "expected_root": list(r.expected_root),
                "expected_propagated": list(r.expected_propagated),
                "seconds": round(r.seconds, 3),
                "hard_cases": list(r.hard_cases),
                "notes": r.notes,
                "error": r.error,
                "status": r.status,
                "first_drift": list(r.first_drift),
                "inconclusive": dict(r.inconclusive),
                "noise": {n: {**asdict(c), "verdict": c.verdict} for n, c in r.noise},
                "live_probe": {n: {**asdict(c), "verdict": c.verdict} for n, c in r.live_probe},
                "search_misses": list(r.search_misses),
                "invalid": list(r.invalid),
                "grounding": r.grounding,
                "recorded_empty": r.recorded_empty,
                "recorded_total": r.recorded_total,
                "pages_status_0": r.pages_status_0,
                "pages_total": r.pages_total,
                "pages_unstable": r.pages_unstable,
                "pages_not_fetched_base": r.pages_not_fetched_base,
                "pages_not_fetched_head": r.pages_not_fetched_head,
                "pages_not_fetched_legacy": r.pages_not_fetched_legacy,
                **(
                    {
                        "miss_rate": {
                            **asdict(r.miss_rate),
                            "compared": r.miss_rate.compared,
                            "rate": r.miss_rate.rate,
                            "wilson_95": r.miss_rate.interval,
                        }
                    }
                    if r.miss_rate is not None
                    else {}
                ),
            }
            for r in results
        ],
        "micro": {w: _score_json(micro(results, w)) for w in ("root", "propagated")},
        "macro": {
            w: dict(zip(("precision", "recall", "f1"), macro(results, w), strict=True))
            for w in ("root", "propagated")
        },
    }
    return json.dumps(doc, indent=2) + "\n"


def _as_int(value: object, default: int = 0) -> int:
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value)
    if isinstance(value, str) and value.strip():
        return int(value)
    return default


def _as_float(value: object, default: float = 0.0) -> float:
    if isinstance(value, bool):
        return float(value)
    if isinstance(value, int | float):
        return float(value)
    if isinstance(value, str) and value.strip():
        return float(value)
    return default


def _prf_cell(score: Mapping[str, object], *, kind: Literal["precision", "recall"]) -> str:
    tp = _as_int(score.get("tp", 0))
    fp = _as_int(score.get("fp", 0))
    fn = _as_int(score.get("fn", 0))
    value = _as_float(score.get(kind, 0.0))
    denom = (tp + fp) if kind == "precision" else (tp + fn)
    if denom == 0:
        return f"{value:.2f} (0 of 0)"
    lo, hi = wilson(tp, denom)
    return f"{value:.2f} ({tp} of {denom}; {lo:.2f}–{hi:.2f})"


_REAL_PR_METRICS_HEADING = "### Metrics from results (offline)"


def _expected_root_names(raw: Mapping[str, object]) -> tuple[str, ...]:
    value = raw.get("expected_root", [])
    if not isinstance(value, list):
        return ()
    return tuple(str(n) for n in value if isinstance(n, str) and n)


def _metric_row(name: str, root: Mapping[str, object], prop: Mapping[str, object]) -> str:
    return (
        f"| {name} | {_prf_cell(root, kind='precision')} | {_prf_cell(root, kind='recall')} "
        f"| {_prf_cell(prop, kind='precision')} | {_prf_cell(prop, kind='recall')} |"
    )


def _zero_score() -> dict[str, float]:
    return {"tp": 0, "fp": 0, "fn": 0, "precision": 0.0, "recall": 0.0, "f1": 0.0}


def _add_score(total: dict[str, float], score: Mapping[str, object]) -> None:
    total["tp"] += _as_int(score.get("tp", 0))
    total["fp"] += _as_int(score.get("fp", 0))
    total["fn"] += _as_int(score.get("fn", 0))


def _finish_score(total: dict[str, float]) -> dict[str, float]:
    found = int(total["tp"] + total["fp"])
    expected = int(total["tp"] + total["fn"])
    precision = total["tp"] / found if found else (1.0 if not total["fn"] else 0.0)
    recall = total["tp"] / expected if expected else (1.0 if not total["fp"] else 0.0)
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    total["precision"] = precision
    total["recall"] = recall
    total["f1"] = f1
    return total


def render_real_pr_metrics(doc: Mapping[str, object]) -> str:
    """T101-B: markdown subsection from `benchmark-results.json` for the Real PRs section.

    `labels_pending_human_review`, or `labels_reviewed` with an empty expected.root, show
    **pending labels**. Reviewed rows with a filled expected.root but no scored run show
    **labelled, run not recorded**. Offline only — never runs agents. Reenact contrast =
    first-divergence baseline already used in the synthetic tables (not a product hook).
    """
    rows = doc.get("benchmarks", [])
    if not isinstance(rows, list):
        raise ValueError("benchmarks must be a list")
    lines = [
        _REAL_PR_METRICS_HEADING,
        "",
        "Filled offline from `benchmark-results.json` (T101-B). Does not rewrite the hand "
        "narrative below. **Reenact contrast** here means the same *first divergence* "
        "baseline the synthetic tables already compare against — not a Reenact product hook.",
        "",
        "| PR / benchmark | root precision | root recall | propagated precision | "
        "propagated recall |",
        "|---|---|---|---|---|",
    ]
    scored: list[Mapping[str, object]] = []
    for raw in rows:
        if not isinstance(raw, Mapping):
            raise ValueError("each benchmark must be an object")
        name = str(raw.get("name", ""))
        status = str(raw.get("status", "") or "")
        error = str(raw.get("error", "") or "")
        expected_root = _expected_root_names(raw)
        if error and not (status == LABELS_REVIEWED and expected_root):
            cell = f"error: {error}"
            lines.append(f"| {name} | {cell} | {cell} | {cell} | {cell} |")
            continue
        if status == PENDING_REVIEW or (status and not expected_root):
            cell = "pending labels"
            lines.append(f"| {name} | {cell} | {cell} | {cell} | {cell} |")
            continue
        if status:
            cell = "labelled, run not recorded"
            lines.append(f"| {name} | {cell} | {cell} | {cell} | {cell} |")
            continue
        root = raw.get("root", {})
        prop = raw.get("propagated", {})
        if not isinstance(root, Mapping) or not isinstance(prop, Mapping):
            raise ValueError(f"{name}: root/propagated must be objects")
        lines.append(_metric_row(name, root, prop))
        scored.append(raw)
    if scored:
        root_total, prop_total = _zero_score(), _zero_score()
        for raw in scored:
            root, prop = raw.get("root", {}), raw.get("propagated", {})
            if isinstance(root, Mapping) and isinstance(prop, Mapping):
                _add_score(root_total, root)
                _add_score(prop_total, prop)
        n = len(scored)
        lines.append(
            _metric_row(
                f"**scored total (n={n})**",
                _finish_score(root_total),
                _finish_score(prop_total),
            )
        )
    lines.append("")
    return "\n".join(lines)


def fill_real_pr_metrics(markdown: str, section: str) -> str:
    """Replace `### Metrics from results (offline)` under Real PRs; keep the rest intact."""
    body = section.rstrip("\n") + "\n"
    found = re.search(
        rf"^{re.escape(_REAL_PR_METRICS_HEADING)}\n(?:(?!^### |^## ).*\n?)*",
        markdown,
        re.MULTILINE,
    )
    if found:
        return markdown[: found.start()] + body + markdown[found.end() :]
    real = re.search(r"^## Real PRs\n", markdown, re.MULTILINE)
    if real:
        # Insert after the Real PRs heading line and one blank/intro paragraph if present.
        after = real.end()
        # Skip one blank line + first paragraph block so hand intro stays above metrics.
        rest = markdown[after:]
        para = re.match(r"(?:\n|.)*?\n\n", rest, re.DOTALL)
        insert_at = after + (para.end() if para else 0)
        return markdown[:insert_at] + body + "\n" + markdown[insert_at:]
    return markdown.rstrip("\n") + "\n\n" + body
