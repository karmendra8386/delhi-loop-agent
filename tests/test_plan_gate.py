"""Phase 4 tests: control library, plan drafter, approval gate.

Properties under test:
  * the library covers every ranked cause, with owners and honest bases
  * fires controls are escalation/preparedness — never dressed up as an
    in-city emission control; regional inflow carries its ceiling
  * a drafted plan is complete: trigger, readings, ranked causes with
    margins, sequenced Horizon A/B with owners, monitoring commitment,
    every measure initialised PROPOSED
  * the gate is the only path to a decision: no approval while the kill
    switch is engaged (step recorded NOT_EXECUTED), no state skipping,
    no re-deciding, rejection needs a reason, and the decision record's
    hash matches the plan's content hash
"""

import json
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from delhi_loop_agent import gate, library
from delhi_loop_agent.audit import AuditTrail
from delhi_loop_agent.config import Settings
from delhi_loop_agent.kill_switch import HaltedError
from delhi_loop_agent.narrative import narrative_enabled, polish_plan_narrative
from delhi_loop_agent.plan import compute_plan_hash, draft_plan, load_plan
from delhi_loop_agent.schemas import (
    AmplifierAssessment,
    AttributionResult,
    Cause,
    CauseHypothesis,
    CheckStatus,
    Episode,
    EvidenceItem,
    MeasureStatus,
    PlanStatus,
    SignalResult,
)

START = datetime(2026, 11, 27, 23, 0)


def settings(tmp_path: Path) -> Settings:
    return Settings(
        data_dir=tmp_path / "data",
        audit_dir=tmp_path / "audit",
        halt_file=tmp_path / "HALT",
    )


def episode() -> Episode:
    return Episode(
        episode_id="DEL-TEST", detected_at=START, cpcb_aqi_24h=345.7,
        aqi_band="Very Poor", grap_stage=2, persistence_hours=68,
        rate_of_rise_aqi_per_6h=15.5, peak_pm2_5_ugm3=261.7,
        current_pm2_5_ugm3=221.2,
        evidence={"source": "open-meteo-cams"},
    )


def hyp(cause: Cause, rank: int, score: float) -> CauseHypothesis:
    return CauseHypothesis(
        cause=cause, rank=rank, score=score,
        evidence=[EvidenceItem(cause=cause, signal="test-check",
                               finding=f"{cause.value} signal fired", strength=0.8)],
    )


def attribution(with_inflow: bool = True) -> AttributionResult:
    hyps = [hyp(Cause.TRAFFIC, 1, 0.958), hyp(Cause.INDUSTRY, 2, 0.623)]
    if with_inflow:
        hyps.append(hyp(Cause.REGIONAL_INFLOW, 3, 0.247))
    else:
        hyps.append(hyp(Cause.CONSTRUCTION_DUST, 3, 0.31))
    return AttributionResult(
        episode_id="DEL-TEST",
        hypotheses=hyps,
        margin_note="traffic leads industry by 0.34 (separation threshold 0.10).",
        top_two_separable=True,
        signal_results=[
            SignalResult(cause=Cause.STUBBLE_BURNING, check="firms-fire-counts",
                         status=CheckStatus.NO_DATA,
                         finding="not assessed",
                         limitation="Requires FIRMS_MAP_KEY (free NASA FIRMS key)"),
        ],
        amplifier=AmplifierAssessment(
            severity=0.98,
            factors=["Boundary layer is only 10 m.", "Wind 0 km/h."],
        ),
    )


# ---------------------------------------------------------------- library

def test_library_covers_every_cause_with_owners_and_bases():
    allowed = {"measured_precedent", "unproven", "preparedness"}
    for cause in Cause:
        for horizon in ("A", "B"):
            controls = library.controls_for(cause, horizon)
            assert controls, f"{cause.value} has no Horizon {horizon} controls"
            for c in controls:
                assert c["action"] and c["owner"] and c["grap_anchor"]
                assert c["expected_effect_basis"]
                assert c["basis_type"] in allowed


def test_fires_controls_are_preparedness_never_in_city_control():
    entry = library.cause_entry(Cause.STUBBLE_BURNING)
    assert entry["in_city_control"] is False
    assert entry["honest_note"]
    for c in library.controls_for(Cause.STUBBLE_BURNING, "A"):
        assert c["basis_type"] == "preparedness", c["id"]


def test_regional_inflow_carries_its_ceiling():
    ceiling = library.ceiling_for(Cause.REGIONAL_INFLOW)
    assert ceiling and "54%" in ceiling
    assert library.cause_entry(Cause.REGIONAL_INFLOW)["in_city_control"] is False


def test_horizon_b_structural_steps_carry_precedent_or_unproven_label():
    beijing_found = False
    for cause in Cause:
        for c in library.controls_for(cause, "B"):
            assert c["basis_type"] in {"measured_precedent", "unproven", "preparedness"}
            if "Beijing" in c["expected_effect_basis"]:
                assert c["basis_type"] == "measured_precedent"
                assert "64%" in c["expected_effect_basis"] and "89.5" in c["expected_effect_basis"]
                beijing_found = True
    assert beijing_found, "the Beijing -64% (2013-2023) precedent must anchor Horizon B"


# ---------------------------------------------------------------- drafter

def test_plan_is_complete_and_measures_start_proposed(tmp_path):
    s = settings(tmp_path)
    plan = draft_plan(episode(), attribution(), s, evidence_pack_ref="run.json")
    assert plan.status is PlanStatus.DRAFT
    assert "345.7" in plan.trigger_summary
    assert plan.current_readings["cpcb_aqi_24h"] == 345.7
    assert [h.cause for h in plan.ranked_causes][:2] == [Cause.TRAFFIC, Cause.INDUSTRY]
    assert plan.horizon_a and plan.horizon_b
    for m in plan.horizon_a + plan.horizon_b:
        assert m.owner and m.action and m.grap_anchor
        assert m.status is MeasureStatus.PROPOSED
    # traffic leads, so its first library step leads Horizon A
    assert plan.horizon_a[0].control_id == "traffic-a1"
    assert plan.horizon_a[0].sequence == 1
    # monitoring commitment names the deweathering method
    assert "Grange" in plan.monitoring_commitment
    assert "deweathered" in plan.monitoring_commitment.lower()
    # regional inflow in top-3 -> ceiling stated
    assert plan.ceiling_statement and "54%" in plan.ceiling_statement
    # unassessed cause named as a caveat, not hidden
    assert any("stubble_burning" in c for c in plan.open_caveats)
    # severe amplifier -> amplifier response steps present
    assert plan.amplifier_response
    # persisted + hash self-consistent
    assert (tmp_path / "data" / "plans" / f"{plan.plan_id}.json").exists()
    assert plan.plan_hash == compute_plan_hash(plan)


def test_plan_without_inflow_top3_has_no_ceiling(tmp_path):
    s = settings(tmp_path)
    plan = draft_plan(episode(), attribution(with_inflow=False), s)
    assert plan.ceiling_statement is None


# ---------------------------------------------------------------- gate

def _draft_and_submit(tmp_path):
    s = settings(tmp_path)
    plan = draft_plan(episode(), attribution(), s)
    gate.submit_for_approval(s, plan.plan_id)
    return s, plan.plan_id


def test_gate_approve_happy_path_and_hash_matches(tmp_path):
    s, plan_id = _draft_and_submit(tmp_path)
    plan, issued = gate.approve_plan(s, plan_id, "Duty Officer A")
    assert plan.status is PlanStatus.APPROVED
    assert plan.decision is not None
    assert plan.decision.decided_by == "Duty Officer A"
    assert plan.decision.plan_hash == plan.plan_hash == compute_plan_hash(plan)
    assert all(
        m.status is MeasureStatus.APPROVED
        for m in plan.horizon_a + plan.horizon_b + plan.amplifier_response
    )
    text = issued.read_text(encoding="utf-8")
    assert "APPROVED — issued package" in text
    assert "Duty Officer A" in text
    assert AuditTrail.verify(tmp_path / "audit" / "audit.jsonl")


def test_gate_reject_records_reason(tmp_path):
    s, plan_id = _draft_and_submit(tmp_path)
    with pytest.raises(ValueError):
        gate.reject_plan(s, plan_id, "Duty Officer A", "")
    plan = gate.reject_plan(s, plan_id, "Duty Officer A", "Evidence pack incomplete")
    assert plan.status is PlanStatus.REJECTED
    assert plan.decision is not None and plan.decision.reason == "Evidence pack incomplete"
    assert plan.decision.plan_hash == plan.plan_hash


def test_gate_no_state_skipping_or_redeciding(tmp_path):
    s = settings(tmp_path)
    plan = draft_plan(episode(), attribution(), s)
    with pytest.raises(gate.GateError):
        gate.approve_plan(s, plan.plan_id, "Duty Officer A")  # still DRAFT
    gate.submit_for_approval(s, plan.plan_id)
    gate.approve_plan(s, plan.plan_id, "Duty Officer A")
    with pytest.raises(gate.GateError):
        gate.approve_plan(s, plan.plan_id, "Duty Officer A")  # already decided
    with pytest.raises(gate.GateError):
        gate.reject_plan(s, plan.plan_id, "Duty Officer A", "too late")


def test_gate_kill_switch_blocks_approval_and_records_not_executed(tmp_path):
    s, plan_id = _draft_and_submit(tmp_path)
    (tmp_path / "HALT").write_text("halt", encoding="utf-8")
    with pytest.raises(HaltedError):
        gate.approve_plan(s, plan_id, "Duty Officer A")
    plan = load_plan(s, plan_id)
    assert plan.status is PlanStatus.PENDING_APPROVAL
    assert plan.decision is None
    lines = (tmp_path / "audit" / "audit.jsonl").read_text(encoding="utf-8").splitlines()
    events = [json.loads(line) for line in lines if line.strip()]
    not_executed = [e for e in events if e["event"] == "step_not_executed"]
    assert not_executed and not_executed[-1]["payload"]["status"] == "NOT_EXECUTED"
    assert not_executed[-1]["payload"]["plan_id"] == plan_id
    assert AuditTrail.verify(tmp_path / "audit" / "audit.jsonl")


def test_gate_refuses_tampered_plan(tmp_path):
    s, plan_id = _draft_and_submit(tmp_path)
    path = tmp_path / "data" / "plans" / f"{plan_id}.json"
    doc = json.loads(path.read_text(encoding="utf-8"))
    doc["horizon_a"][0]["action"] = "TAMPERED — do something else entirely"
    path.write_text(json.dumps(doc), encoding="utf-8")
    with pytest.raises(gate.GateError):
        gate.approve_plan(s, plan_id, "Duty Officer A")
    assert load_plan(s, plan_id).status is PlanStatus.PENDING_APPROVAL


# ---------------------------------------------------------------- narrative

def test_narrative_layer_inactive_without_key_and_flag(tmp_path, monkeypatch):
    monkeypatch.delenv("DELHI_LOOP_MODEL_NARRATIVE", raising=False)
    s = settings(tmp_path)  # no OPENAI_API_KEY configured
    assert narrative_enabled(s) is False
    plan = draft_plan(episode(), attribution(), s)
    out = polish_plan_narrative(plan, s)
    assert out.narrative is None  # nothing faked; deterministic plan stands alone
