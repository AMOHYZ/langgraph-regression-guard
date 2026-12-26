"""T101a: the attribution benchmark's scoring and report (pure). T100a: real rows, pending
human review. T100: rows whose labels a human reviewed but that can't run yet."""

import json
from dataclasses import replace
from pathlib import Path

import pytest
import yaml

from lgcov.attribution import (
    GRAPH_NOT_GIVEN,
    LIVE_PROBE_N,
    NEEDS_LIVE,
    NO_DRIFT_ABOVE_NOISE,
    NO_FINGERPRINT,
    NOT_PROBED,
    ROUTING,
    UNEXPLAINED,
    NodeLabels,
    NoiseCheck,
    Probe,
    Result,
    Score,
    apply_live_probe,
    classify,
    demote_merged_readers,
    drift_exceeds_noise,
    explain_runs,
    firsts_without_stream_order,
    live_probe_verdict,
    macro,
    micro,
    noise_check,
    parse_benchmark,
    pending_result,
    render_markdown,
    results_json,
    score,
    verdict_json,
    word_jaccard,
)


def _result(name: str, found: set[str], expected: set[str], hard: tuple[str, ...] = ()) -> Result:
    return Result(
        name,
        found_root=tuple(sorted(found)),
        found_propagated=("c",),
        root=score(found, expected),
        propagated=score({"c"}, {"c"}),
        seconds=0.25,
        expected_root=tuple(sorted(expected)),
        expected_propagated=("c",),
        hard_cases=hard,
        notes="the PR edits the inner node",
    )


def test_score_counts_tp_fp_fn_and_derives_precision_recall_f1() -> None:
    s = score({"b", "x"}, {"b", "c"})
    assert (s.tp, s.fp, s.fn) == (1, 1, 1)
    assert (s.precision, s.recall, s.f1) == (0.5, 0.5, 0.5)
    assert (score(set(), set()).precision, score(set(), set()).f1) == (1.0, 1.0)  # nothing to find


def test_macro_and_micro_differ_when_benchmarks_differ_in_size() -> None:
    small = _result("small", {"a"}, {"a"})
    big = _result("big", {"a", "b"}, {"a", "b", "c"})
    assert micro([small, big], "root").recall == 0.75  # 3 of 4 labels over both
    assert macro([small, big], "root")[1] == pytest.approx((1 + 2 / 3) / 2)  # mean of 1 and 2/3


def test_the_table_marks_a_miss_on_a_hard_case_as_a_known_gap() -> None:
    linear = _result("linear", {"b"}, {"b"})
    sub = _result("subgraph", {"sub"}, {"sub.inner"}, hard=("subgraph",))
    md = render_markdown([linear, sub], "lgcov bench tests/fixtures/bench", "2026-10-31")
    assert "| linear | 1.00 / 1.00 / 1.00 | 1.00 / 1.00 / 1.00 | `b` | `b` | 0.25 s | ✓ |" in md
    assert "| subgraph | 0.00 / 0.00 / 0.00 |" in md and "❌ known gap (subgraph) |" in md
    assert "## Known gaps" in md
    assert "- `subgraph` (subgraph): lgcov said root `sub`, expected `sub.inner`." in md
    assert "```bash\nlgcov bench tests/fixtures/bench\n```" in md


@pytest.mark.parametrize(
    ("raw", "match"),
    [
        ({"cases": [{}], "expected": {"root": [], "propagated": []}}, "graph"),
        (
            {"graph": "g.py:g", "cases": [{}], "expected": {"root": [], "propagated": []}},
            "base_patch",
        ),
        (
            {
                "graph": "g.py:g",
                "base_patch": "b.py",
                "head_patch": "h.py",
                "cases": [{}],
                "expected": {"root": [], "propagated": []},
                "hard_cases": ["wormhole"],
            },
            "hard_cases",
        ),
    ],
)
def test_a_benchmark_file_needs_a_graph_base_and_head(raw: dict[str, object], match: str) -> None:
    with pytest.raises(ValueError, match=match):
        parse_benchmark("x", raw, Path("."))


# T100: the first real row, langchain-ai/open_deep_research PR #163, labels reviewed by a human.
ROW_163 = Path(__file__).resolve().parents[1] / "docs" / "benchmark" / "open_deep_research-163.yaml"
_ROW: dict[str, object] = {
    "graph": "g.py:graph",
    "base_ref": "a1",
    "head_ref": "b2",
    "cases": [{"q": "hi"}],
    "expected": {"root": ["x"], "propagated": ["y"]},
}


PROMOTED_PACKS: tuple[tuple[str, frozenset[str], frozenset[str]], ...] = (
    (
        "gemini-fullstack-90",
        frozenset({"generate_query"}),
        frozenset({"web_research", "reflection", "finalize_answer"}),
    ),
    ("gemini-fullstack-35", frozenset({"finalize_answer"}), frozenset()),
    (
        "local-deep-researcher-81",
        frozenset({"summarize_sources", "reflect_on_summary", "finalize_summary"}),
        frozenset({"web_research"}),
    ),
)


@pytest.mark.parametrize(("stem", "root", "propagated"), PROMOTED_PACKS)
def test_promoted_t171_rows_are_labels_reviewed(
    stem: str, root: frozenset[str], propagated: frozenset[str]
) -> None:
    path = Path(__file__).resolve().parents[1] / "docs" / "benchmark" / f"{stem}.yaml"
    b = parse_benchmark(path.stem, yaml.safe_load(path.read_text("utf-8")), path.parent)
    # #90 holds agent-majority labels pending human review; other packs stay reviewed.
    if stem == "gemini-fullstack-90":
        assert b.status == "labels_pending_human_review"
    else:
        assert b.status == "labels_reviewed"
    assert b.root == root
    assert b.propagated == propagated
    if stem == "local-deep-researcher-81":
        assert b.repo == "repos/local-deep-researcher"


def test_the_163_row_validates_against_the_benchmark_schema() -> None:
    b = parse_benchmark(ROW_163.stem, yaml.safe_load(ROW_163.read_text("utf-8")), ROW_163.parent)
    assert b.status == "labels_reviewed"
    assert (b.base_ref, b.head_ref) == (
        "f95d200654b5c4733e87375be15b92822c6c4ff8",  # the merge commit's only parent
        "6532a4176a93cc9bb2102b3d825dcefa560c85d9",
    )
    assert b.graph == "src/open_deep_research/deep_researcher.py:deep_researcher"
    assert "research_supervisor.supervisor" in b.root
    assert b.propagated == {"final_report_generation"}
    assert set(b.hard_cases) == {"subgraph", "loop"}
    assert {(e.node, e.label) for e in b.evidence} == {(n, "root") for n in b.root} | {
        ("final_report_generation", "propagated")
    }
    assert b.changed_nodes and all(c.file.startswith("src/") for c in b.changed_nodes)


def test_every_label_needs_evidence_when_a_row_gives_some() -> None:
    evidence = [{"node": "x", "label": "root", "at": "g.py:3", "diff": "+    return 2"}]
    with pytest.raises(ValueError, match="no evidence for propagated `y`"):
        parse_benchmark("b", {**_ROW, "evidence": evidence}, Path("."))


@pytest.mark.parametrize(
    ("entry", "match"),
    [
        (
            {"node": "z", "label": "root", "at": "g.py:3", "diff": "+x"},
            "`z` isn't an expected root",
        ),
        ({"node": "x", "label": "root", "at": "g.py", "diff": "+x"}, "<file>:<line>"),
        ({"node": "x", "label": "root", "at": "g.py:3", "diff": "x"}, "start with"),
        ({"node": "x", "label": "maybe", "at": "g.py:3", "diff": "+x"}, "root or propagated"),
    ],
)
def test_an_evidence_entry_names_an_expected_label_a_line_and_diff_lines(
    entry: dict[str, str], match: str
) -> None:
    with pytest.raises(ValueError, match=match):
        parse_benchmark("b", {**_ROW, "evidence": [entry]}, Path("."))


def test_an_unknown_status_is_refused() -> None:
    with pytest.raises(
        ValueError,
        match=r"'status' must be one of \['labels_pending_human_review', 'labels_reviewed'\]",
    ):
        parse_benchmark("b", {**_ROW, "status": "done"}, Path("."))


def test_a_pending_row_is_listed_but_left_out_of_micro_and_macro() -> None:
    scored = _result("linear", {"b"}, {"b"})
    pending = pending_result(
        parse_benchmark("odr", {**_ROW, "status": "labels_pending_human_review"}, Path("."))
    )
    assert (pending.root, pending.seconds, pending.pending) == (Score(0, 0, 0), 0.0, True)
    assert micro([scored, pending], "root") == micro([scored], "root")
    assert macro([scored, pending], "propagated") == macro([scored], "propagated")
    md = render_markdown([scored, pending], "lgcov bench", "2026-10-31")
    assert "| odr | — | — | — | `x` | — | ⏳ pending review |" in md
    assert "⏳ 1 pending human review: listed, not run, and left out of micro and macro." in md
    assert "Known gaps" not in md  # waiting for labels isn't a gap
    alone = render_markdown([pending], "lgcov bench", "2026-10-31")
    assert "| **micro** | — | — | | | | |" in alone  # nothing scored, so no aggregate


def test_pending_reviewed_and_errored_rows_read_differently_and_none_is_scored() -> None:
    # T100: labels a human confirmed on a row that can't run yet (no clone, no API keys) must
    # not look like labels nobody checked, nor like a run that crashed.
    scored = _result("linear", {"b"}, {"b"})
    pending = pending_result(
        parse_benchmark("p", {**_ROW, "status": "labels_pending_human_review"}, Path("."))
    )
    reviewed = pending_result(
        parse_benchmark("r", {**_ROW, "status": "labels_reviewed"}, Path("."))
    )
    errored = replace(_result("e", set(), {"x"}), error="CalledProcessError: no such ref")
    rows = [scored, pending, reviewed, errored]
    assert (reviewed.status, reviewed.root, reviewed.seconds) == (
        "labels_reviewed",
        Score(0, 0, 0),
        0.0,
    )
    assert micro(rows, "root") == micro([scored], "root")
    assert macro(rows, "propagated") == macro([scored], "propagated")
    md = render_markdown(rows, "lgcov bench", "2026-11-02")
    assert "| p | — | — | — | `x` | — | ⏳ pending review |" in md
    assert "| r | — | — | — | `x` | — | 📝 labels reviewed, not run |" in md
    # An errored row shows no scores: Score(0, 0, 0) would read as a perfect 1.00.
    assert "| e | — | — | — | `x` | — | ❌ run error: CalledProcessError: no such ref |" in md
    assert "⏳ 1 pending human review: listed, not run, and left out of micro and macro." in md
    assert (
        "📝 1 with labels reviewed, not yet runnable: listed, not run, and left out of micro and"
        " macro." in md
    )
    assert "- `e`: run error: CalledProcessError: no such ref" in md


def test_pythonpath_defaults_to_nothing_and_is_read_when_given() -> None:
    raw = {**_ROW, "pythonpath": ["src", "lib/python"]}
    assert parse_benchmark("x", raw, Path(".")).pythonpath == ("src", "lib/python")
    assert parse_benchmark("x", dict(_ROW), Path(".")).pythonpath == ()


def test_ignore_paths_default_to_nothing_and_are_read_when_given() -> None:
    raw = {**_ROW, "ignore_paths": ["/meta/nonce"]}
    assert parse_benchmark("x", raw, Path(".")).ignore_paths == ("/meta/nonce",)
    assert parse_benchmark("x", dict(_ROW), Path(".")).ignore_paths == ()


@pytest.mark.parametrize("bad", ["/meta", [1], ["meta/nonce"]], ids=str)
def test_ignore_paths_must_be_json_pointers(bad: object) -> None:
    with pytest.raises(ValueError, match="ignore_paths"):
        parse_benchmark("x", {**_ROW, "ignore_paths": bad}, Path("."))


@pytest.mark.parametrize(
    "bad", ["src", [1], ["/abs/src"], ["../other"], ["src/../../other"]], ids=str
)
def test_pythonpath_must_be_folders_inside_the_side(bad: object) -> None:
    # A folder outside the side would give both sides one copy: what this field exists to stop.
    with pytest.raises(ValueError, match="pythonpath"):
        parse_benchmark("x", {**_ROW, "pythonpath": bad}, Path("."))


# T211: drift counts only above the node's own A/A spread: base's samples against each other.
def test_one_base_sample_has_no_spread_so_any_difference_is_drift() -> None:
    assert drift_exceeds_noise([{"x": 1}], [{"x": 2}])
    assert not drift_exceeds_noise([{"x": 1}], [{"x": 1}])
    assert word_jaccard({"x": "a b"}, {"x": "b a"}) > 0  # unequal is never distance 0


def test_head_no_further_from_base_than_base_is_from_itself_is_not_drift() -> None:
    base = [
        {"a": "the brief covers cats"},
        {"a": "the brief covers dogs"},
        {"a": "a brief on cats"},
    ]
    check = noise_check(base, [{"a": "the brief covers birds"}, {"a": "a brief on dogs"}])
    assert not check.drifted
    assert (check.k, check.spread > 0, check.min_head_to_base <= check.spread) == (2, True, True)
    assert check.verdict == NO_DRIFT_ABOVE_NOISE.format(2) == "no drift detected above noise (K=2)"


def test_head_outside_the_spread_is_drift_and_one_near_sample_withdraws_it() -> None:
    base = [{"a": "the brief covers cats"}, {"a": "the brief covers dogs"}]
    far = {"a": "refund policy: thirty days, receipt required"}
    assert noise_check(base, [far, far]).verdict == "drift above noise (K=2)"
    assert not drift_exceeds_noise(base, [far, {"a": "the brief covers cats"}])  # the smallest


def test_the_distance_is_a_parameter() -> None:
    def by_length(a: object, b: object) -> float:
        return float(abs(len(str(a)) - len(str(b))))

    assert not drift_exceeds_noise(["aa", "aa"], ["cc"], by_length)  # same length: distance 0
    assert drift_exceeds_noise(["aa", "aa"], ["cc"])


def test_a_short_changed_passage_in_a_long_output_registers_only_with_no_spread() -> None:
    # 100k+ characters. The default distance is over word sets, so one changed sentence is a
    # small distance: drift for a node that repeats exactly, under the spread of one that doesn't.
    report = " ".join(f"finding{i} holds." for i in range(9000))
    changed = report.replace("finding4500 holds.", "finding4500 was withdrawn in 2024.")
    assert len(report) > 100_000
    assert 0 < word_jaccard(report, changed) < 0.001
    assert drift_exceeds_noise([report], [changed])
    reworded = report.replace("finding7 holds.", "finding7 mostly holds, with two caveats.")
    assert not drift_exceeds_noise([report, reworded], [changed])


def test_verdict_json_omits_stream_order_and_demotes_merged_key_readers() -> None:
    labels = NodeLabels(root=("a", "sink"), propagated=("b",), inconclusive={})
    demoted = demote_merged_readers(labels, {"sink"})
    assert demoted.root == ("a",) and "sink" in demoted.propagated
    assert firsts_without_stream_order(["b"], {"parts": ("a", "b")}, {"sink"}) == (None,)
    text = verdict_json(demoted)
    assert text == verdict_json(NodeLabels(root=("a",), propagated=("b", "sink"), inconclusive={}))
    assert '"unsupported": null' in text


def test_classify_names_every_changed_node_that_drifts_on_its_own_input_root() -> None:
    labels = classify(
        drifted=["b", "c", "d", "e"],
        codes=(
            {"a": "1", "b": "1", "c": "1", "d": "1", "e": "1"},
            {"a": "1", "b": "2", "c": "2", "d": "2", "e": "1"},
        ),
        probes={"b": Probe(True), "c": Probe(True), "d": Probe(False)},
    )
    assert (labels.root, labels.propagated, labels.inconclusive) == (("b", "c"), ("d", "e"), {})


def test_classify_a_changed_node_with_no_offline_probe_is_inconclusive_not_root() -> None:
    labels = classify(
        drifted=["b", "c", "sub"],
        codes=({"b": "1", "c": "1", "sub": None}, {"b": "2", "c": "2", "sub": None}),
        probes={"b": Probe(None, NEEDS_LIVE)},
    )
    assert labels.root == labels.propagated == ()
    assert labels.inconclusive == {"b": NEEDS_LIVE, "c": NOT_PROBED, "sub": NO_FINGERPRINT}
    assert NEEDS_LIVE == "needs live probe; noise threshold pending T211"


def test_classify_a_node_only_one_side_ran_is_root() -> None:
    # T238: base's graph, given, has no such node: the PR added it.
    labels = classify(
        drifted=["new"], codes=({}, {"new": "1"}), probes={}, graphs=({"a"}, {"a", "new"})
    )
    assert labels.root == ("new",)


def test_classify_a_node_only_the_pr_ran_is_inconclusive_with_no_graphs() -> None:
    labels = classify(drifted=["new"], codes=({}, {"new": "1"}), probes={})
    assert (labels.root, labels.propagated) == ((), ())
    assert labels.inconclusive == {"new": GRAPH_NOT_GIVEN["base"]}
    assert "base's graph wasn't given" in GRAPH_NOT_GIVEN["base"]


def test_a_run_that_drifted_with_no_changed_node_still_has_an_inconclusive_node() -> None:
    # A change outside node code (an edge, a router, a Send) or an edited recording: nothing is
    # root, so the run's first drifted node is inconclusive and fail-on: root-drift still blocks.
    labels = NodeLabels(root=("b",), propagated=("c", "w"), inconclusive={})
    out = explain_runs(labels, first_drifts=["b", "w", None], drifted=[["b", "c"], ["w"], []])
    assert (out.root, out.propagated, out.inconclusive) == (("b",), ("c",), {"w": UNEXPLAINED})


# T175: a router is in no node's fingerprint, so it has one of its own, kept on its source node.
RAN = [["classify", "lookup", "respond"]]
UNEXPLAINED_RUN = NodeLabels(root=(), propagated=("lookup", "respond"), inconclusive={})


def _routed(labels: NodeLabels, base: str | None, head: str | None) -> NodeLabels:
    routers = ({"classify": base, "lookup": None}, {"classify": head, "lookup": None})
    return explain_runs(labels, ["lookup"], [["lookup", "respond"]], routers, RAN)


def test_a_changed_router_makes_its_source_node_root() -> None:
    out = _routed(UNEXPLAINED_RUN, "r1", "r2")
    assert (out.root, out.routing, out.inconclusive) == (("classify",), {"classify": 1}, {})
    assert out.propagated == ("lookup", "respond")
    assert ROUTING.format("classify") == "routing change at classify"


def test_a_changed_router_that_routes_as_before_is_not_named() -> None:
    # T221: with route_hits, a fingerprint-changed router is root only in runs whose route differed.
    routers = ({"classify": "r1"}, {"classify": "r2"})
    out = explain_runs(
        UNEXPLAINED_RUN, ["lookup"], [["lookup", "respond"]], routers, RAN, route_hits={}
    )
    assert (out.root, out.routing, out.inconclusive) == ((), {}, {"lookup": UNEXPLAINED})
    named = explain_runs(
        UNEXPLAINED_RUN,
        ["lookup"],
        [["lookup", "respond"]],
        routers,
        RAN,
        route_hits={"classify": {0}},
    )
    assert (named.root, named.routing) == (("classify",), {"classify": 1})


@pytest.mark.parametrize(("base", "head"), [("r1", "r1"), (None, "r2"), ("r1", None)])
def test_an_unchanged_or_unrecorded_router_leaves_the_run_unexplained(
    base: str | None, head: str | None
) -> None:
    # None: a recording from before routers were fingerprinted, or a router with no fingerprint.
    out = _routed(UNEXPLAINED_RUN, base, head)
    assert (out.root, out.routing, out.inconclusive) == ((), {}, {"lookup": UNEXPLAINED})


def test_a_router_root_joins_the_roots_changed_nodes_gave() -> None:
    labels = NodeLabels(root=("respond",), propagated=("lookup",), inconclusive={})
    out = _routed(labels, "r1", "r2")
    assert (out.root, out.routing) == (("classify", "respond"), {"classify": 1})


def test_a_changed_router_is_not_root_of_drift_that_came_before_it() -> None:
    routers = ({"respond": "r1"}, {"respond": "r2"})
    out = explain_runs(UNEXPLAINED_RUN, ["lookup"], [["lookup"]], routers, RAN)
    assert (out.root, out.inconclusive) == ((), {"lookup": UNEXPLAINED})


# T211 live probe: write the decision rule in comments and tests before any live #81 run.
# --live-probe is off by default; N=5; re-run only inconclusive nodes on recorded inputs.
def test_live_probe_decision_rule_is_written_before_any_live_run() -> None:
    doc = live_probe_verdict.__doc__ or ""
    assert LIVE_PROBE_N == 5
    root_rule = (
        "root if probe output differs from base beyond the A/A noise floor on the same inputs"
    )
    assert root_rule in doc
    assert "propagated if probe on head-inputs matches base behaviour" in doc
    assert "still inconclusive if probe noise ≥ the drift" in doc


def test_live_probe_names_root_when_drift_exceeds_the_aa_noise_floor() -> None:
    # Synthetic known root (not #81): same recorded inputs, head further than base's A/A spread.
    check = NoiseCheck(k=5, spread=0.1, min_head_to_base=0.4)
    assert live_probe_verdict(check) == "root"
    row = replace(
        _result("synth-root", set(), {"think"}),
        found_propagated=(),
        expected_propagated=(),
        propagated=score(set(), set()),
        inconclusive=(("think", NEEDS_LIVE),),
    )
    out = apply_live_probe(row, {"think": check})
    assert out.found_root == ("think",)
    assert out.inconclusive == ()
    assert out.live_probe == (("think", check),)


def test_live_probe_names_propagated_when_probe_on_head_inputs_matches_base() -> None:
    check = NoiseCheck(k=5, spread=0.2, min_head_to_base=0.0)
    assert live_probe_verdict(check) == "propagated"
    row = replace(
        _result("synth-prop", set(), set()),
        found_propagated=(),
        expected_propagated=("web",),
        propagated=score(set(), {"web"}),
        inconclusive=(("web", UNEXPLAINED),),
    )
    out = apply_live_probe(row, {"web": check})
    assert out.found_root == ()
    assert out.found_propagated == ("web",)
    assert out.inconclusive == ()


def test_live_probe_stays_inconclusive_when_probe_noise_covers_the_drift() -> None:
    check = NoiseCheck(k=5, spread=0.3, min_head_to_base=0.2)
    assert live_probe_verdict(check) == "inconclusive"
    assert check.min_head_to_base <= check.spread
    row = replace(_result("synth-noise", set(), {"think"}), inconclusive=(("think", NEEDS_LIVE),))
    out = apply_live_probe(row, {"think": check})
    assert out.found_root == ()
    assert "think" in dict(out.inconclusive)
    why = dict(out.inconclusive)["think"]
    assert "N=5" in why and "noise floor" in why and "drift" in why


def test_live_probe_does_not_relabel_a_node_that_was_already_root() -> None:
    check = NoiseCheck(k=5, spread=0.0, min_head_to_base=0.0)
    row = replace(_result("keep-root", {"done"}, {"done"}), inconclusive=(("think", NEEDS_LIVE),))
    out = apply_live_probe(row, {"done": check, "think": NoiseCheck(5, 0.0, 0.9)})
    assert "done" in out.found_root
    assert "think" in out.found_root


def test_live_probe_prints_n_noise_floor_and_drift_per_node() -> None:
    check = NoiseCheck(k=5, spread=0.25, min_head_to_base=0.8)
    row = replace(
        _result("synth-root", {"think"}, {"think"}),
        live_probe=(("think", check),),
    )
    md = render_markdown([row], "lgcov bench --live-probe", "2026-12-01")
    assert "## Live probe" in md
    assert "`think`: N=5, noise floor 0.250, drift 0.800" in md
    [saved] = json.loads(results_json([row]))["benchmarks"]
    assert saved["live_probe"]["think"]["k"] == 5
    assert saved["live_probe"]["think"]["spread"] == 0.25
    assert saved["live_probe"]["think"]["min_head_to_base"] == 0.8


def test_a_noise_check_s_evidence_is_in_the_results_json_and_the_report() -> None:
    # T211: the numbers behind the verdict, per repeated node, and never the word "cleared".
    row = replace(_result("aa", set(), set()), noise=(("a", NoiseCheck(3, 0.3, 0.0)),))
    [saved] = json.loads(results_json([row]))["benchmarks"]
    verdict = "no drift detected above noise (K=3)"
    assert saved["noise"] == {
        "a": {"k": 3, "spread": 0.3, "min_head_to_base": 0.0, "verdict": verdict}
    }
    md = render_markdown([row], "lgcov bench", "2026-11-13")
    assert f"- `aa`: `a`: {verdict}: spread 0.300, nearest head sample 0.000" in md
    assert "Noise checks" not in render_markdown([_result("x", set(), set())], "lgcov bench", "")


def test_search_misses_are_in_the_results_json_and_the_report() -> None:
    row = replace(_result("local-deep-researcher-81", set(), set()), search_misses=("q1", "q2"))
    [saved] = json.loads(results_json([row]))["benchmarks"]
    assert saved["search_misses"] == ["q1", "q2"]
    md = render_markdown([row], "lgcov bench", "2026-11-30")
    assert "## Search misses" in md
    assert "- `local-deep-researcher-81`: 2 live DuckDuckGo miss(es): `q1`, `q2`" in md
    assert "Search misses" not in render_markdown([_result("x", set(), set())], "lgcov bench", "")


# T230: "propagated" means the node's input differed. An unchanged node that drifts on the same
# input is unexplained, whatever else is in the run.
@pytest.mark.parametrize(
    "labels",
    [
        NodeLabels(root=(), propagated=("a", "c"), inconclusive={"b": NO_FINGERPRINT}),
        NodeLabels(root=("b",), propagated=("a", "c"), inconclusive={}),
    ],
)
def test_the_first_node_to_drift_is_not_propagated_from_a_node_after_it(
    labels: NodeLabels,
) -> None:
    out = explain_runs(labels, ["a"], [["a", "b", "c"]], ran=[["a", "b", "c"]])
    assert out.propagated == ("c",) and out.inconclusive["a"] == UNEXPLAINED
    assert out.root == labels.root


def test_a_changed_router_after_the_first_drifted_node_does_not_explain_it() -> None:
    labels = NodeLabels(root=(), propagated=("lookup", "respond"), inconclusive={})
    routers = ({"lookup": "r1"}, {"lookup": "r2"})
    ran = [["classify", "lookup", "respond"]]
    late = explain_runs(labels, ["classify"], [["classify", "respond"]], routers, ran)
    assert late.inconclusive == {"classify": UNEXPLAINED} and late.root == ("lookup",)


def test_an_unchanged_node_that_drifts_on_the_same_input_is_unexplained_in_any_branch() -> None:
    # Parallel branches: b is root, and c drifts after it on an input identical to base's.
    labels = NodeLabels(root=("b",), propagated=("c", "d"), inconclusive={})
    out = explain_runs(
        labels, ["b"], [["b", "c", "d"]], ran=[["a", "b", "c", "d"]], same_input=[{"a", "b", "c"}]
    )
    assert (out.root, out.propagated, out.inconclusive) == (("b",), ("d",), {"c": UNEXPLAINED})


def test_a_node_whose_input_differed_stays_propagated() -> None:
    labels = NodeLabels(root=("b",), propagated=("c",), inconclusive={})
    out = explain_runs(labels, ["b"], [["b", "c"]], ran=[["b", "c"]], same_input=[{"b"}])
    assert (out.propagated, out.inconclusive) == (("c",), {})


# T238: "added or removed" is read from the graphs, not from which nodes a run reached.
BOTH = ({"classify", "lookup", "respond"}, {"classify", "lookup", "respond"})


def test_a_node_in_both_graphs_that_one_side_did_not_reach_is_not_root() -> None:
    skipped = classify(["lookup"], ({"lookup": "1"}, {}), {}, graphs=BOTH)
    reached = classify(["lookup"], ({}, {"lookup": "1"}), {}, graphs=BOTH)
    assert skipped == reached == NodeLabels((), ("lookup",), {})


@pytest.mark.parametrize(
    ("codes", "graphs"),
    [
        (({"old": "1"}, {}), ({"old", "a"}, {"a"})),  # head's graph has no such node: removed
        (({}, {"new": "1"}), ({"a"}, {"new", "a"})),  # base's graph has none: added
    ],
)
def test_a_node_missing_from_one_graph_is_root(
    codes: tuple[dict[str, str | None], dict[str, str | None]],
    graphs: tuple[set[str], set[str]],
) -> None:
    labels = classify([*codes[0], *codes[1]], codes, {}, graphs=graphs)
    assert labels.root == (next(iter({**codes[0], **codes[1]})),) and not labels.inconclusive


def test_a_node_only_the_pr_ran_is_inconclusive_when_base_s_graph_is_not_given() -> None:
    labels = classify(["new"], ({}, {"new": "1"}), {}, graphs=(None, {"new"}))
    assert (labels.root, labels.propagated) == ((), ())
    assert labels.inconclusive == {"new": GRAPH_NOT_GIVEN["base"]}
    assert "base's graph wasn't given" in labels.inconclusive["new"]


def test_a_node_a_baseline_run_reached_is_known_to_be_in_base_s_graph() -> None:
    # Base ran it and the PR didn't: head's graph settles it, and base's isn't needed.
    labels = classify(["lookup"], ({"lookup": "1"}, {}), {}, graphs=(None, {"lookup"}))
    assert labels == NodeLabels((), ("lookup",), {})


def test_real_pr_metrics_from_json_marks_pending_and_keeps_narrative() -> None:
    """T101-B: offline fill of a Real PRs metrics subsection from results JSON."""
    from lgcov.attribution import (
        fill_real_pr_metrics,
        render_real_pr_metrics,
    )

    doc = {
        "benchmarks": [
            {
                "name": "open_deep_research-163",
                "root": {
                    "tp": 1,
                    "fp": 0,
                    "fn": 5,
                    "precision": 1.0,
                    "recall": 0.16666666666666666,
                    "f1": 0.2857142857142857,
                },
                "propagated": {
                    "tp": 1,
                    "fp": 1,
                    "fn": 0,
                    "precision": 0.5,
                    "recall": 1.0,
                    "f1": 0.6666666666666666,
                },
                "status": "",
                "error": "",
            },
            {
                "name": "gemini-fullstack-90",
                "root": {"tp": 0, "fp": 0, "fn": 0, "precision": 0.0, "recall": 0.0, "f1": 0.0},
                "propagated": {
                    "tp": 0,
                    "fp": 0,
                    "fn": 0,
                    "precision": 0.0,
                    "recall": 0.0,
                    "f1": 0.0,
                },
                "status": "labels_reviewed",
                "error": "",
            },
            {
                "name": "local-deep-researcher-81",
                "root": {"tp": 0, "fp": 0, "fn": 0, "precision": 0.0, "recall": 0.0, "f1": 0.0},
                "propagated": {
                    "tp": 0,
                    "fp": 0,
                    "fn": 0,
                    "precision": 0.0,
                    "recall": 0.0,
                    "f1": 0.0,
                },
                "status": "labels_pending_human_review",
                "error": "",
            },
        ]
    }
    section = render_real_pr_metrics(doc)
    assert "### Metrics from results (offline)" in section
    assert (
        "| open_deep_research-163 | 1.00 (1 of 1; 0.21–1.00) | 0.17 (1 of 6; 0.03–0.56) | "
        "0.50 (1 of 2; 0.09–0.91) | 1.00 (1 of 1; 0.21–1.00) |" in section
    )
    assert (
        "| gemini-fullstack-90 | pending labels | pending labels | pending labels |"
        " pending labels |" in section
    )
    assert (
        "| local-deep-researcher-81 | pending labels | pending labels | pending labels |"
        " pending labels |" in section
    )
    assert "first divergence" in section.lower()
    assert "Reenact" in section

    md = (
        "## Real PRs\n\n"
        "Hand narrative stays.\n\n"
        "### Metrics from results (offline)\n\n"
        "old table\n\n"
        "### Benchmark KPIs\n\n"
        "more hand text\n"
    )
    filled = fill_real_pr_metrics(md, section)
    assert "Hand narrative stays." in filled
    assert "### Benchmark KPIs" in filled
    assert "more hand text" in filled
    assert "old table" not in filled
    assert (
        "| open_deep_research-163 | 1.00 (1 of 1; 0.21–1.00) | 0.17 (1 of 6; 0.03–0.56) | "
        "0.50 (1 of 2; 0.09–0.91) | 1.00 (1 of 1; 0.21–1.00) |" in filled
    )


def test_labels_reviewed_with_expected_root_is_scored_not_pending_labels() -> None:
    """T101-B: reviewed labels plus a filled expected.root are scored, not 'pending labels'."""
    from lgcov.attribution import render_real_pr_metrics

    scored = {
        "name": "open_deep_research-163",
        "root": {
            "tp": 0,
            "fp": 0,
            "fn": 6,
            "precision": 0.0,
            "recall": 0.0,
            "f1": 0.0,
        },
        "propagated": {
            "tp": 0,
            "fp": 0,
            "fn": 1,
            "precision": 0.0,
            "recall": 0.0,
            "f1": 0.0,
        },
        "status": "",
        "error": "",
        "expected_root": [
            "write_research_brief",
            "research_supervisor.supervisor",
        ],
    }
    labelled = {
        "name": "gemini-fullstack-90",
        "root": {"tp": 0, "fp": 0, "fn": 0, "precision": 0.0, "recall": 0.0, "f1": 0.0},
        "propagated": {"tp": 0, "fp": 0, "fn": 0, "precision": 0.0, "recall": 0.0, "f1": 0.0},
        "status": "labels_reviewed",
        "error": "",
        "expected_root": ["generate_query"],
    }
    empty = {
        "name": "empty-expected",
        "root": {"tp": 0, "fp": 0, "fn": 0, "precision": 0.0, "recall": 0.0, "f1": 0.0},
        "propagated": {"tp": 0, "fp": 0, "fn": 0, "precision": 0.0, "recall": 0.0, "f1": 0.0},
        "status": "labels_reviewed",
        "error": "",
        "expected_root": [],
    }
    pending = {
        "name": "still-pending",
        "root": {"tp": 0, "fp": 0, "fn": 0, "precision": 0.0, "recall": 0.0, "f1": 0.0},
        "propagated": {"tp": 0, "fp": 0, "fn": 0, "precision": 0.0, "recall": 0.0, "f1": 0.0},
        "status": "labels_pending_human_review",
        "error": "",
        "expected_root": ["x"],
    }
    section = render_real_pr_metrics({"benchmarks": [scored, labelled, empty, pending]})
    assert "pending labels" not in [
        cell
        for line in section.splitlines()
        if line.startswith("| open_deep_research-163 |")
        for cell in line.split("|")
    ]
    assert (
        "| open_deep_research-163 | 0.00 (0 of 0) | 0.00 (0 of 6; 0.00–0.39) | 0.00 (0 of 0) | "
        "0.00 (0 of 1; 0.00–0.79) |" in section
    )
    not_recorded = "labelled, run not recorded"
    assert (
        f"| gemini-fullstack-90 | {not_recorded} | {not_recorded} | {not_recorded} |"
        f" {not_recorded} |" in section
    )
    assert (
        "| empty-expected | pending labels | pending labels | pending labels | pending labels |"
        in section
    )
    assert (
        "| still-pending | pending labels | pending labels | pending labels | pending labels |"
        in section
    )


def test_grounding_reports_status_0_pages_next_to_recorded_empty() -> None:
    row = replace(
        _result("p", {"b"}, {"b"}),
        recorded_empty=3,
        recorded_total=7,
        pages_status_0=1,
        pages_total=4,
    )
    md = render_markdown([row], "lgcov bench", "2026-12-04")
    assert "- `p`: recorded-empty 3 of 7; pinned pages with status 0: 1 of 4" in md
    [saved] = json.loads(results_json([row]))["benchmarks"]
    assert (saved["pages_status_0"], saved["pages_total"]) == (1, 4)


def test_grounding_reports_unstable_pages_and_partially_grounded() -> None:
    row = replace(
        _result("p", {"b"}, {"b"}),
        grounding="partially grounded",
        pages_unstable=1,
        pages_total=4,
    )
    md = render_markdown([row], "lgcov bench", "2026-12-05")
    assert "- `p`: grounding: partially grounded" in md
    assert "- `p`: unstable pages: 1" in md
    [saved] = json.loads(results_json([row]))["benchmarks"]
    assert saved["grounding"] == "partially grounded"
    assert saved["pages_unstable"] == 1


def test_grounding_reports_fixture_pages_not_fetched_counts() -> None:
    row = replace(
        _result("p", {"b"}, {"b"}),
        grounding="checked, VALID",
        pages_not_fetched_base=5,
        pages_not_fetched_head=0,
    )
    md = render_markdown([row], "lgcov bench", "2026-12-08")
    assert "- `p`: fixture pages not fetched: 5 (base) / 0 (head)" in md
    [saved] = json.loads(results_json([row]))["benchmarks"]
    assert (saved["pages_not_fetched_base"], saved["pages_not_fetched_head"]) == (5, 0)


def test_grounding_reports_pages_not_fetched_not_rechecked_for_legacy_saves() -> None:
    row = replace(
        _result("p", {"b"}, {"b"}),
        grounding="checked, VALID",
        pages_not_fetched_legacy=True,
    )
    md = render_markdown([row], "lgcov bench", "2026-12-08")
    assert "- `p`: fixture pages not fetched: not re-checked (saved runs)" in md
