"""T120 v0: `lgcov propose` JSON, prompt overlay resolution, and state rules (pure + CLI)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from langgraph.graph import END, START, StateGraph

from lgcov.propose import (
    PROMPT_ATTRS,
    ProposeKpi,
    ProposeNode,
    ProposeReport,
    declared_prompt,
    report_to_json,
    resolve_state,
    validate_against_schema,
)
from lgcov.taxonomy import load_taxonomy

SCHEMA = Path(__file__).resolve().parents[1] / "docs" / "guard-schema.json"


def test_schema_file_exists_and_validates_propose_json() -> None:
    schema = json.loads(SCHEMA.read_text(encoding="utf-8"))
    kpi = ProposeKpi(
        name="respond_runs",
        verdict="INCONCLUSIVE",
        delta_hat=0.0,
        ci=(0.0, 0.0),
        mde=0.5,
        n_star=74,
        ni_n_star=74,
        q=2 / 74,
        p_adj=1.0,
    )
    report = ProposeReport(
        kpis=(kpi,),
        nodes=(ProposeNode("respond", "root"),),
        state="blocked",
        reasons=("root drift on respond",),
        exposure_recorded=False,
        k_gate=1,
    )
    doc = json.loads(report_to_json(report))
    validate_against_schema(doc, schema)
    assert doc["exposure_recorded"] is False
    assert doc["kpis"][0]["q"] == pytest.approx(2 / 74)
    assert "p_adj" in doc["kpis"][0]


def test_inconclusive_is_needs_human_never_eligible() -> None:
    state, reasons = resolve_state(
        statistical="INCONCLUSIVE",
        drift_roots=(),
        overlay=False,
        locked=True,
        pools_edited=False,
        unsupported=(),
        infra="",
    )
    assert state == "needs_human"
    assert state != "eligible"
    assert any("inconclusive" in r.lower() for r in reasons)


def test_overlay_never_eligible_candidate_not_locked() -> None:
    """`--node --prompt` vs `--ref` on an equivalent commit: same per-node drift labels.

    Overlay still cannot be eligible (reason candidate not locked) even if --ref would be
    eligible or blocked — drift labels should match; state may differ because of the lock cap.
    """
    blocked, _ = resolve_state(
        statistical="SHIP",
        drift_roots=("respond",),
        overlay=False,
        locked=True,
        pools_edited=False,
        unsupported=(),
        infra="",
        fail_on="root-drift",
    )
    overlay, reasons = resolve_state(
        statistical="SHIP",
        drift_roots=("respond",),
        overlay=True,
        locked=False,
        pools_edited=False,
        unsupported=(),
        infra="",
        fail_on="root-drift",
    )
    assert blocked == "blocked"
    assert overlay == "needs_human"
    assert any("candidate not locked" in r for r in reasons)


def test_no_declared_prompt_is_unsupported_without_guessing() -> None:
    graph = _prompt_graph(declare=False)
    found = declared_prompt(graph, "respond", parts=None)
    assert found is None


def test_declared_prompt_attribute_is_found_not_scraped_from_body() -> None:
    graph = _prompt_graph(declare=True)
    found = declared_prompt(graph, "respond", parts=None)
    assert found is not None
    assert found.attr in PROMPT_ATTRS
    assert found.value == "You are a concise support agent."
    assert declared_prompt(graph, "classify", parts=None) is None


def test_optimiser_proposal_sets_k_gate_one_in_report() -> None:
    from lgcov.sampling import KpiStats, gate_kpis
    from lgcov.stats import PairedResult

    def row(name: str) -> KpiStats:
        paired = PairedResult(
            n=8,
            base_rate=0.8,
            new_rate=0.7,
            delta=-0.1,
            ci=(-0.3, 0.1),
            p=0.2,
            method="mcnemar",
            rho=0.3,
            sd=0.4,
            required_n=40,
            mde=0.2,
            discordant=2,
        )
        return KpiStats(
            kpi=name,
            n=8,
            k=1,
            pass_at_k=0.7,
            pass_hat_k=0.7,
            infra=0,
            outcome="pass",
            paired=paired,
            ms_total=0.0,
            ms_mean=0.0,
            tokens_total=None,
            tokens_mean=None,
            flaky_cases=(),
        )

    gated = gate_kpis([row("a"), row("b")], k_gate_n=1)
    assert len(gated) == 2
    # Holm with m=1 leaves p unchanged; m=2 would inflate the larger p.
    assert gated[0].p_adjusted == pytest.approx(0.2)
    assert gated[1].p_adjusted == pytest.approx(0.2)


def _prompt_graph(*, declare: bool) -> Any:
    from typing import TypedDict

    class State(TypedDict, total=False):
        question: str
        answer: str

    prompt = "You are a concise support agent."

    def classify(state: State) -> State:
        return {"question": state["question"]}

    def respond(state: State) -> State:
        return {"answer": f"{prompt}:{state['question']}"}

    if declare:
        respond.system_prompt = prompt  # type: ignore[attr-defined]  # a prompt attribute on the node function, as a user graph sets it
    builder = StateGraph(State)
    builder.add_node("classify", classify)
    builder.add_node("respond", respond)
    builder.add_edge(START, "classify")
    builder.add_edge("classify", "respond")
    builder.add_edge("respond", END)
    return builder.compile()


def test_report_json_names_root_drift_rule() -> None:
    report = ProposeReport(
        kpis=(),
        nodes=(ProposeNode("respond", "root"),),
        state="blocked",
        reasons=("root drift on respond",),
        exposure_recorded=False,
    )
    doc = json.loads(report_to_json(report))
    assert doc["state"] == "blocked"
    assert any("root drift" in r and "respond" in r for r in doc["reasons"])
    assert doc["exposure_recorded"] is False


def test_fake_or_uncalibrated_block_is_capped() -> None:
    from lgcov.propose import cap_non_blocking_judges

    assert cap_non_blocking_judges("BLOCK", judge="fake") == "INCONCLUSIVE"
    assert cap_non_blocking_judges("BLOCK", judge="jev", uncalibrated=True) == "INCONCLUSIVE"
    assert cap_non_blocking_judges("BLOCK", judge="code") == "BLOCK"


T328_RESULTS = (
    Path(__file__).resolve().parents[1] / "docs" / "benchmark" / "ldr81-reflect" / "results"
)
T328_TAXONOMY = T328_RESULTS.parent / "taxonomy.yaml"
T328_ROOT = "reflect_on_summary"
DEMO_TAXONOMY = Path(__file__).parent / "fixtures" / "demo_taxonomy.yaml"


def _kpi_from_propose_json(row: dict[str, Any]) -> ProposeKpi:
    ci = row["ci"]
    return ProposeKpi(
        name=str(row["name"]),
        verdict=row["verdict"],
        delta_hat=row["delta_hat"],
        ci=(float(ci[0]), float(ci[1])) if isinstance(ci, list) and len(ci) == 2 else None,
        mde=row["mde"],
        n_star=row["n_star"],
        ni_n_star=row["ni_n_star"],
        q=row["q"],
        p_adj=row["p_adj"],
    )


def _t328_locked_ref(name: str, fail_on: str | None = None) -> tuple[str, tuple[str, ...]]:
    """Interpret committed overlay JSON as a locked --ref (same KPIs and root)."""
    doc = json.loads((T328_RESULTS / f"{name}.json").read_text(encoding="utf-8"))
    rows = doc["kpis"]
    assert isinstance(rows, list)
    kpis = tuple(_kpi_from_propose_json(row) for row in rows if isinstance(row, dict))
    kpi_block = any(k.verdict == "BLOCK" for k in kpis)
    statistical = "BLOCK" if kpi_block else "SHIP"
    tax = load_taxonomy(T328_TAXONOMY)
    harm = "harmed" if kpi_block else "no harm seen"
    failed = tuple(k.name for k in kpis if k.verdict == "BLOCK")
    kpi_n = {
        k.name: int(round(k.q * k.n_star)) for k in kpis if k.q is not None and k.n_star is not None
    }
    kwargs: dict[str, Any] = {
        "statistical": statistical,
        "drift_roots": (T328_ROOT,),
        "overlay": False,
        "locked": True,
        "pools_edited": False,
        "unsupported": (),
        "infra": "",
        "kpi_block": kpi_block,
        "harm_status": {T328_ROOT: harm},
        "harm_reasons": {},
        "kpis": kpis,
        "kpi_nodes": {s.name: s.node for s in tax.kpi_specs},
        "kpi_checks": {s.name: s.check for s in tax.kpi_specs},
        "kpi_judges": {s.name: s.judge for s in tax.kpi_specs},
        "failed_kpis": failed,
        "kpi_n": kpi_n,
    }
    if fail_on is not None:
        kwargs["fail_on"] = fail_on
    return resolve_state(**kwargs)


@pytest.mark.parametrize("name", ["A", "B", "D"])
def test_t328_no_harm_locked_ref_is_needs_human(name: str) -> None:
    state, reasons = _t328_locked_ref(name)
    assert state == "needs_human"
    assert state != "eligible"
    assert any("root drift on reflect_on_summary: no harm seen" in r for r in reasons)


def test_t328_c_harmed_locked_ref_is_blocked() -> None:
    doc = json.loads((T328_RESULTS / "C.json").read_text(encoding="utf-8"))
    names = [row["name"] for row in doc["kpis"]]
    assert "reflect_not_fallback" in names
    state, reasons = _t328_locked_ref("C")
    assert state == "blocked"
    assert any("KPI BLOCK" in r for r in reasons)
    assert any(
        "root drift on reflect_on_summary: harmed by reflect_not_fallback" in r for r in reasons
    )


@pytest.mark.parametrize("name", ["A", "B", "C", "D"])
def test_t328_locked_ref_fail_on_root_drift_is_blocked(name: str) -> None:
    state, reasons = _t328_locked_ref(name, fail_on="root-drift")
    assert state == "blocked"
    assert any(r == "root drift on reflect_on_summary" for r in reasons)


def test_unmeasured_root_is_needs_human_with_reason() -> None:
    tax = load_taxonomy(DEMO_TAXONOMY)
    state, reasons = resolve_state(
        statistical="SHIP",
        drift_roots=("respond",),
        overlay=False,
        locked=True,
        pools_edited=False,
        unsupported=(),
        infra="",
        harm_status={"respond": "unmeasured"},
        harm_reasons={"respond": "only non-observing checks cover this node"},
        kpis=(),
        kpi_nodes={s.name: s.node for s in tax.kpi_specs},
        kpi_checks={s.name: s.check for s in tax.kpi_specs},
        kpi_judges={s.name: s.judge for s in tax.kpi_specs},
    )
    assert state == "needs_human"
    assert state != "eligible"
    assert any(
        "root drift on respond: unmeasured (only non-observing checks cover this node)" in r
        for r in reasons
    )


def test_missing_harm_map_entry_is_unmeasured_needs_human() -> None:
    state, reasons = resolve_state(
        statistical="SHIP",
        drift_roots=("respond",),
        overlay=False,
        locked=True,
        pools_edited=False,
        unsupported=(),
        infra="",
        harm_status={},
        harm_reasons={},
    )
    assert state == "needs_human"
    assert any("root drift on respond: unmeasured" in r for r in reasons)


def test_harmed_root_without_kpi_block_is_blocked() -> None:
    kpi = ProposeKpi("order_lookup_runs", "SHIP", 0.0, (0.0, 0.0), 0.0, 74, None, 1.0, 1.0)
    state, reasons = resolve_state(
        statistical="SHIP",
        drift_roots=("classify",),
        overlay=False,
        locked=True,
        pools_edited=False,
        unsupported=(),
        infra="",
        kpi_block=False,
        harm_status={"classify": "harmed"},
        harm_reasons={},
        kpis=(kpi,),
        kpi_nodes={"order_lookup_runs": "lookup_order"},
        kpi_checks={"order_lookup_runs": {"type": "node_visited", "node": "lookup_order"}},
        kpi_judges={"order_lookup_runs": "code"},
        failed_kpis=("order_lookup_runs",),
        path=("classify", "lookup_order", "respond"),
    )
    assert state == "blocked"
    assert any("root drift on classify: harmed by order_lookup_runs" in r for r in reasons)
    assert not any("KPI BLOCK" in r for r in reasons)


def test_inconclusive_observing_kpi_is_no_harm_proven_not_no_harm_seen() -> None:
    kpi = ProposeKpi("respond_answer", "INCONCLUSIVE", 0.0, (0.0, 0.0), 0.5, 74, None, 2 / 74, 1.0)
    state, reasons = resolve_state(
        statistical="INCONCLUSIVE",
        drift_roots=("respond",),
        overlay=False,
        locked=True,
        pools_edited=False,
        unsupported=(),
        infra="",
        harm_status={"respond": "no harm seen"},
        harm_reasons={},
        kpis=(kpi,),
        kpi_nodes={"respond_answer": "respond"},
        kpi_checks={"respond_answer": {"type": "output_contains", "text": "["}},
        kpi_judges={"respond_answer": "code"},
        kpi_n={"respond_answer": 2},
    )
    joined = " ".join(reasons)
    assert state == "needs_human"
    assert state != "eligible"
    assert "inconclusive" in joined.lower()
    assert "no harm seen" not in joined
    assert "root drift on respond: no harm proven" in joined
    assert "2 of 74" in joined
    assert any("inconclusive KPI" in r for r in reasons)


def test_overlay_harmed_root_is_needs_human_not_blocked() -> None:
    kpi = ProposeKpi("reflect_not_fallback", "BLOCK", -0.9, (-1.0, -0.8), 0.1, 1, None, 74.0, 0.0)
    state, reasons = resolve_state(
        statistical="BLOCK",
        drift_roots=(T328_ROOT,),
        overlay=True,
        locked=False,
        pools_edited=False,
        unsupported=(),
        infra="",
        kpi_block=True,
        harm_status={T328_ROOT: "harmed"},
        harm_reasons={},
        kpis=(kpi,),
        kpi_nodes={"reflect_not_fallback": T328_ROOT},
        kpi_checks={"reflect_not_fallback": {"type": "output_matches", "pattern": "."}},
        kpi_judges={"reflect_not_fallback": "code"},
        failed_kpis=("reflect_not_fallback",),
    )
    assert state == "needs_human"
    assert state != "blocked"
    assert state != "eligible"
    assert any("candidate not locked" in r for r in reasons)
    assert any("harmed by reflect_not_fallback" in r for r in reasons)
