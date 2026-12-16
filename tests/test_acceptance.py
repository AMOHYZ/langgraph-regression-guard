"""Human accept is gray "accepted, not proven" with expiry — never green/pass."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from lgcov.adoption import (
    MAX_ACCEPT_DAYS,
    Approval,
    ChangeRecord,
    acceptance_status,
    acceptance_ttl_days,
    approve_bind,
    expires_at_for,
    expires_date_utc,
    load_change_record,
    save_change_record,
    stamp_accept,
)
from lgcov.ci_report import CiResult, render_ci_report
from lgcov.review import ReviewDecision, apply_decision
from lgcov.verdict_actions import Evidence, decide_action

FIXED_NOW = datetime(2026, 12, 16, 12, 0, 0, tzinfo=UTC)


def test_ttl_91_rejected_90_allowed() -> None:
    with pytest.raises(ValueError, match="cannot exceed 90 days"):
        acceptance_ttl_days(91)
    assert acceptance_ttl_days(90) == 90
    assert acceptance_ttl_days(None) == 30
    expiry = expires_at_for(FIXED_NOW, 90)
    assert (expiry - FIXED_NOW).days == 90


def test_stamp_accept_writes_utc_iso_and_caps_ttl() -> None:
    a = stamp_accept(
        base_sha="b" * 40,
        candidate_sha="c" * 40,
        base_hash="hb",
        candidate_hash="hc",
        approver="alice",
        nodes=("respond",),
        kpis=("tone",),
        expires_days=30,
        now=FIXED_NOW,
    )
    assert a.accepted_at == "2026-12-16T12:00:00+00:00"
    assert a.expires_at == "2027-01-15T12:00:00+00:00"
    assert expires_date_utc(a.expires_at) == "2027-01-15"
    assert a.nodes == ("respond",)
    assert a.kpis == ("tone",)
    with pytest.raises(ValueError, match="cannot exceed 90 days \\(got 91\\)"):
        stamp_accept(
            base_sha="b" * 40,
            candidate_sha="c" * 40,
            base_hash="hb",
            candidate_hash="hc",
            approver="alice",
            expires_days=91,
            now=FIXED_NOW,
        )


def test_approve_bind_rejects_91_and_allows_90() -> None:
    record = ChangeRecord.new(pr=1, base_sha="b" * 40, candidate_sha="c" * 40)
    with pytest.raises(ValueError, match="cannot exceed 90 days"):
        approve_bind(
            record,
            base_sha="b" * 40,
            candidate_sha="c" * 40,
            base_hash="hb",
            candidate_hash="hc",
            approver="alice",
            expires_days=91,
            now=FIXED_NOW,
        )
    approved = approve_bind(
        record,
        base_sha="b" * 40,
        candidate_sha="c" * 40,
        base_hash="hb",
        candidate_hash="hc",
        approver="alice",
        expires_days=90,
        now=FIXED_NOW,
    )
    assert approved.approval is not None
    assert acceptance_status(approved.approval, FIXED_NOW) == "active"
    assert expires_date_utc(approved.approval.expires_at) == "2027-03-16"


def test_legacy_without_expires_at_loads_as_expired(tmp_path: Path) -> None:
    path = tmp_path / "change-record.json"
    path.write_text(
        json.dumps(
            {
                "pr": 1,
                "base_sha": "b" * 40,
                "candidate_sha": "c" * 40,
                "state": "approved",
                "history": ["eligible", "approved"],
                "approval": {
                    "base_sha": "b" * 40,
                    "candidate_sha": "c" * 40,
                    "base_hash": "hb",
                    "candidate_hash": "hc",
                    "approver": "alice",
                    "risk_acceptance": None,
                },
                "statistical_verdict": "SHIP",
            }
        )
        + "\n",
        encoding="utf-8",
    )
    loaded = load_change_record(path)
    assert loaded.approval is not None
    assert loaded.approval.expires_at is None
    assert acceptance_status(loaded.approval, FIXED_NOW) == "expired"


def test_expired_accept_is_needs_human_acceptance_expired() -> None:
    past = FIXED_NOW - timedelta(days=1)
    e = Evidence(
        statistical="SHIP",
        k_gate=1,
        acceptance_status="expired",
        acceptance_approver="alice",
        acceptance_expires=expires_date_utc(past.isoformat()),
    )
    action = decide_action(e)
    assert action.state == "acceptance_expired"
    assert action.verdict == "needs_human"
    assert action.exit_code == 0
    assert "acceptance expired" in action.next_step
    assert "🟢" not in action.headline
    switched = decide_action(
        Evidence(
            statistical="SHIP",
            k_gate=1,
            acceptance_status="expired",
            acceptance_approver="alice",
            acceptance_expires="2026-01-01",
            inconclusive_blocks=True,
        )
    )
    assert switched.exit_code == 1


def test_active_accept_is_gray_not_green() -> None:
    e = Evidence(
        statistical="SHIP",
        k_gate=1,
        acceptance_status="active",
        acceptance_approver="alice",
        acceptance_expires="2027-01-15",
        acceptance_kpis=("tone",),
        cassettes_edited=True,
    )
    action = decide_action(e)
    assert action.state == "accepted_not_proven"
    assert action.verdict == "needs_human"
    assert action.exit_code == 0
    assert "accepted, not proven" in action.headline
    assert "🟢" not in action.headline
    assert "alice" in action.next_step
    assert "expires 2027-01-15" in action.next_step
    # Always exit 0, even with the INCONCLUSIVE switch.
    switched = decide_action(
        Evidence(
            statistical="SHIP",
            k_gate=1,
            acceptance_status="active",
            acceptance_approver="alice",
            acceptance_expires="2027-01-15",
            inconclusive_blocks=True,
        )
    )
    assert switched.exit_code == 0


def test_approved_by_never_turns_green() -> None:
    """Plain approved-by must never promote a run to pass/green."""
    undecided = decide_action(
        Evidence(statistical="INCONCLUSIVE", k_gate=1, approved_by=("alice",))
    )
    assert undecided.verdict == "needs_human"
    assert "🟢" not in undecided.headline
    ship = decide_action(Evidence(statistical="SHIP", k_gate=1, approved_by=("alice",)))
    # approved-by does not change a real SHIP — and does not create accepted_not_proven.
    assert ship.state == "ship"
    assert ship.verdict == "pass"


def test_override_still_appends_one_calibration_label(tmp_path: Path) -> None:
    cal = tmp_path / "overrides.jsonl"
    decision = ReviewDecision(
        node="answer",
        action="override",
        reviewer="alice",
        label=1.0,
        kpi="grounded",
        judge_label="fail",
        case_id="run-0/answer",
    )
    baseline = {"answer": {"input": {}, "output": {"a": 1}}}
    candidate = {"answer": {"input": {}, "output": {"a": 2}}}
    apply_decision(decision, baseline, candidate, cal)
    lines = [ln for ln in cal.read_text(encoding="utf-8").splitlines() if ln.strip()]
    assert len(lines) == 1
    row = json.loads(lines[0])
    assert row["labeller"] == "human"
    # Accept stamp does not block overrides / calibration.
    stamped = stamp_accept(
        base_sha="b" * 40,
        candidate_sha="c" * 40,
        base_hash="hb",
        candidate_hash="hc",
        approver="alice",
        risk_acceptance="risk ok",
        now=FIXED_NOW,
    )
    assert stamped.risk_acceptance == "risk ok"
    record = approve_bind(
        ChangeRecord.new(pr=2, base_sha="b" * 40, candidate_sha="c" * 40),
        base_sha="b" * 40,
        candidate_sha="c" * 40,
        base_hash="hb",
        candidate_hash="hc",
        approver="alice",
        override=True,
        note="risk ok",
        statistical_verdict="BLOCK",
        now=FIXED_NOW,
    )
    assert record.statistical_verdict == "BLOCK"
    assert record.approval is not None
    assert record.approval.risk_acceptance == "risk ok"


def test_pr_comment_gray_demotes_accepted_kpi_cells_only() -> None:
    result = CiResult(
        "root-drift",
        gate=__import__("lgcov.verdict_actions", fromlist=["GateFindings"]).GateFindings("SHIP", 1),
        l2_lines=(
            "| KPI | n | verdict |",
            "|---|---|---|",
            "| tone | 8 | 🟢 SHIP |",
            "| polite | 8 | 🟢 SHIP |",
        ),
        acceptance_status="active",
        acceptance_approver="alice",
        acceptance_expires="2027-01-15",
        acceptance_kpis=("tone",),
        replay_lines=("### Cassette replay", "", "No cassette drift (2 runs)."),
        tally=__import__("lgcov.ci_report", fromlist=["Tally"]).Tally(2, 0, worse=0),
        tier="pr",
    )
    body = render_ci_report(result)
    assert "## ⬜ lgcov: accepted, not proven" in body
    assert "alice" in body and "expires 2027-01-15" in body
    assert "| tone | 8 | ⬜ accepted, not proven |" in body
    assert "| polite | 8 | 🟢 SHIP |" in body  # not covered — stays green
    assert "verdict: **needs_human**" in body
    assert "Statistical verdict: SHIP" in body
    assert body.count("🟢") == 1  # only the uncovered KPI


def test_accept_round_trip_preserves_expiry(tmp_path: Path) -> None:
    path = tmp_path / "change-record.json"
    record = approve_bind(
        ChangeRecord.new(pr=9, base_sha="b" * 40, candidate_sha="c" * 40),
        base_sha="b" * 40,
        candidate_sha="c" * 40,
        base_hash="hb",
        candidate_hash="hc",
        approver="alice",
        nodes=("respond",),
        kpis=("tone",),
        expires_days=MAX_ACCEPT_DAYS,
        now=FIXED_NOW,
    )
    save_change_record(path, record)
    loaded = load_change_record(path)
    assert loaded.approval == record.approval
    assert isinstance(loaded.approval, Approval)
    assert acceptance_status(loaded.approval, FIXED_NOW) == "active"
