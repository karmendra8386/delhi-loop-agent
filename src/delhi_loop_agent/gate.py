"""The approval gate — the single choke point between a draft and an
'issued' package.

Semantics (blueprint §2/§5, enforced here and nowhere else):
  * Plan states move DRAFT -> PENDING_APPROVAL -> APPROVED | REJECTED.
    No state may be skipped; a decided plan cannot be re-decided.
  * A decision is recorded ONLY through this module (the CLI calls it).
    Nothing in the pipeline auto-approves — there is no code path from
    drafting to APPROVED that does not pass through a human invoking
    approve/reject.
  * Immediately before the Decision record is written, the gate re-checks
    the kill switch and the plan's run state, and verifies the plan's
    content hash. If the kill switch is engaged, the step is recorded in
    the audit trail as NOT_EXECUTED and nothing is written.
  * The Decision record carries the plan hash; the hash covers the plan's
    substance, so what was approved is exactly what can be re-verified
    later.
"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

from .audit import AuditTrail
from .config import Settings
from .kill_switch import HaltedError, is_halted
from .plan import compute_plan_hash, load_plan, plans_dir, save_plan
from .render import render_package
from .schemas import DecisionRecord, MeasureStatus, PlanStatus, StrategicPlan


class GateError(RuntimeError):
    """Raised when the gate refuses a transition (wrong state, tampering)."""


_ALLOWED: dict[PlanStatus, set[PlanStatus]] = {
    PlanStatus.DRAFT: {PlanStatus.PENDING_APPROVAL},
    PlanStatus.PENDING_APPROVAL: {PlanStatus.APPROVED, PlanStatus.REJECTED},
    PlanStatus.APPROVED: set(),
    PlanStatus.REJECTED: set(),
}


def _audit(settings: Settings) -> AuditTrail:
    return AuditTrail(Path(settings.audit_dir) / "audit.jsonl")


def _check_transition(plan: StrategicPlan, to: PlanStatus) -> None:
    if to not in _ALLOWED[plan.status]:
        raise GateError(
            f"Plan {plan.plan_id} is {plan.status.value}; "
            f"cannot move to {to.value} (no state skipping, no re-deciding)."
        )


def _halt_guard(settings: Settings, plan_id: str, step: str) -> None:
    """Re-check the kill switch immediately before a write. A halted
    system records the step NOT_EXECUTED and refuses."""
    if is_halted(settings.halt_file):
        _audit(settings).record("step_not_executed", {
            "plan_id": plan_id,
            "step": step,
            "status": "NOT_EXECUTED",
            "reason": "kill switch engaged at decision time",
        })
        raise HaltedError(f"Kill switch engaged — {step} for {plan_id} NOT EXECUTED")


def _verify_integrity(plan: StrategicPlan) -> None:
    if compute_plan_hash(plan) != plan.plan_hash:
        raise GateError(
            f"Plan {plan.plan_id} content does not match its recorded hash — "
            "refusing to decide on a tampered or corrupted plan."
        )


def submit_for_approval(settings: Settings, plan_id: str) -> StrategicPlan:
    plan = load_plan(settings, plan_id)
    _check_transition(plan, PlanStatus.PENDING_APPROVAL)
    _halt_guard(settings, plan_id, "submit_for_approval")
    plan.status = PlanStatus.PENDING_APPROVAL
    save_plan(settings, plan)
    _audit(settings).record("plan_submitted", {
        "plan_id": plan.plan_id, "plan_hash": plan.plan_hash,
        "episode_id": plan.episode_id,
    })
    return plan


def approve_plan(settings: Settings, plan_id: str, decided_by: str) -> tuple[StrategicPlan, Path]:
    plan = load_plan(settings, plan_id)
    _verify_integrity(plan)
    _check_transition(plan, PlanStatus.APPROVED)
    _halt_guard(settings, plan_id, "approve")  # re-check immediately before writing
    decision = DecisionRecord(
        plan_id=plan.plan_id,
        decision="approved",
        decided_by=decided_by,
        decided_at=datetime.now(timezone.utc),
        plan_hash=plan.plan_hash,
    )
    plan.decision = decision
    plan.status = PlanStatus.APPROVED
    for measure in plan.horizon_a + plan.horizon_b + plan.amplifier_response:
        measure.status = MeasureStatus.APPROVED
    save_plan(settings, plan)
    audit = _audit(settings)
    audit.record("plan_approved", decision.model_dump(mode="json"))
    issued_path = plans_dir(settings) / f"{plan.plan_id}_issued.md"
    issued_path.write_text(render_package(plan), encoding="utf-8")
    audit.record("package_issued", {
        "plan_id": plan.plan_id, "path": str(issued_path),
        "plan_hash": plan.plan_hash,
    })
    return plan, issued_path


def reject_plan(
    settings: Settings, plan_id: str, decided_by: str, reason: str
) -> StrategicPlan:
    if not reason or not reason.strip():
        raise ValueError("Rejection requires a reason — the record must say why.")
    plan = load_plan(settings, plan_id)
    _verify_integrity(plan)
    _check_transition(plan, PlanStatus.REJECTED)
    _halt_guard(settings, plan_id, "reject")  # re-check immediately before writing
    decision = DecisionRecord(
        plan_id=plan.plan_id,
        decision="rejected",
        decided_by=decided_by,
        decided_at=datetime.now(timezone.utc),
        reason=reason.strip(),
        plan_hash=plan.plan_hash,
    )
    plan.decision = decision
    plan.status = PlanStatus.REJECTED
    save_plan(settings, plan)
    _audit(settings).record("plan_rejected", decision.model_dump(mode="json"))
    return plan
