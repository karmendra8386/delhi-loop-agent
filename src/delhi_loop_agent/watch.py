"""The watch loop — one unattended cycle of the whole loop (v2).

    delhi-loop-agent watch

Run it from cron or a systemd timer (see README "Running unattended").
One cycle:

  1. Fetches the live feeds, detects the current episode and attributes
     its causes (pipeline.run_live — validation, provenance and audit
     included, exactly as the interactive `analyse` command).
  2. If the episode is new or its evidence has changed, drafts the
     strategic plan and SUBMITS it for approval through the gate. The
     cycle is idempotent: if a plan with identical substantive content
     (same version-independent content fingerprint) already exists for
     the episode — pending, approved, rejected or an unsubmitted draft
     from an interrupted cycle — no duplicate is created; an existing
     unsubmitted draft is submitted, a decided/pending one is left
     exactly as it is.
  3. For every plan whose measures are IN_FORCE and whose measurement
     window has elapsed, runs the deweathered measurement on its own
     and stores the comparison (monitor lifecycle IN_FORCE -> MEASURED).
     Windows: baseline = the BASELINE_DAYS days before the episode's
     detection date; period = the first MEASURE_AFTER_DAYS days from
     the day the measures went in force. Insufficient data defers the
     measurement to a later cycle — recorded, never faked.

What the cycle NEVER does: approve or reject a plan, or record a
verdict. Those remain human acts through the gate and the monitor,
exactly as before — the human's whole job is now: approve, and later
record verdicts. The kill switch is checked at the start of the cycle
and again inside every gate/monitor write it triggers; a halted cycle
records watch_cycle_not_executed and refuses.
"""

from __future__ import annotations

import os
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from . import pipeline
from .audit import AuditTrail
from .config import Settings
from .deweather import compare_period, fit_baseline
from .gate import submit_for_approval
from .kill_switch import HaltedError, is_halted
from .monitor import load_record, monitor_dir, record_measurement
from .narrative import polish_plan_narrative
from .plan import _content_dict, draft_plan, load_plan, plans_dir, save_plan
from .schemas import AttributionResult, Episode, MonitorState, StrategicPlan

BASELINE_DAYS = 7


def _fingerprint(plan: StrategicPlan) -> str:
    """Substantive-content fingerprint for idempotency: the plan-hash
    content minus plan_id and version (a re-draft of identical evidence
    is version N+1 with a different id, so the stored plan_hash can
    never match across cycles — this fingerprint can)."""
    import hashlib
    import json

    content = _content_dict(plan)
    content.pop("plan_id", None)
    content.pop("version", None)
    blob = json.dumps(content, sort_keys=True, default=str)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def measure_after_days() -> int:
    """Days measures must be in force before the cycle measures them
    (env DELHI_LOOP_MEASURE_AFTER_DAYS, default 7)."""
    try:
        return max(1, int(os.environ.get("DELHI_LOOP_MEASURE_AFTER_DAYS", "7")))
    except ValueError:
        return 7


def _audit(settings: Settings) -> AuditTrail:
    return AuditTrail(Path(settings.audit_dir) / "audit.jsonl")


def _ensure_plan(settings: Settings, out: dict, audit: AuditTrail) -> dict:
    """Draft + submit a plan for the cycle's episode, idempotently."""
    episode = Episode.model_validate(out["episode"])
    attribution = AttributionResult.model_validate(out["attribution"])
    plan = draft_plan(episode, attribution, settings,
                      evidence_pack_ref=out.get("run_file"))
    audit.record("plan_drafted", {
        "plan_id": plan.plan_id,
        "episode_id": plan.episode_id,
        "plan_hash": plan.plan_hash,
        "recommended_grap_stage": plan.recommended_grap_stage,
        "horizon_a_steps": len(plan.horizon_a),
        "horizon_b_steps": len(plan.horizon_b),
        "via": "watch",
    })

    siblings: list = []
    for path in sorted(plans_dir(settings).glob(f"PLAN-{episode.episode_id}-v*.json")):
        if path.stem == plan.plan_id:
            continue
        try:
            siblings.append(load_plan(settings, path.stem))
        except Exception:  # noqa: BLE001 — an unreadable sibling must not kill the cycle
            continue
    fingerprint = _fingerprint(plan)
    same = [p for p in siblings if _fingerprint(p) == fingerprint]

    new_path = plans_dir(settings) / f"{plan.plan_id}.json"
    for existing in same:
        if existing.status.value in ("pending_approval", "approved", "rejected"):
            new_path.unlink(missing_ok=True)
            audit.record("watch_plan_duplicate_skipped", {
                "episode_id": episode.episode_id,
                "existing_plan_id": existing.plan_id,
                "existing_status": existing.status.value,
                "plan_hash": plan.plan_hash,
            })
            return {"plan_id": existing.plan_id,
                    "status": existing.status.value,
                    "action": "already_exists_identical_plan"}
    for existing in same:
        if existing.status.value == "draft":
            # An earlier cycle drafted this exact plan but was
            # interrupted before submitting: submit that draft, drop
            # the duplicate we just made.
            new_path.unlink(missing_ok=True)
            plan = existing
            break

    plan = polish_plan_narrative(plan, settings, audit)
    if plan.narrative:
        save_plan(settings, plan)  # narrative is outside the plan hash
    plan = submit_for_approval(settings, plan.plan_id)
    audit.record("watch_plan_submitted", {
        "plan_id": plan.plan_id, "episode_id": plan.episode_id,
        "plan_hash": plan.plan_hash,
    })
    return {"plan_id": plan.plan_id, "status": plan.status.value,
            "action": "drafted_and_submitted"}


def _measure_due_plans(settings: Settings, now: datetime,
                       audit: AuditTrail) -> tuple[list[dict], list[dict]]:
    """Run due deweathered measurements for IN_FORCE plans."""
    measured: list[dict] = []
    deferred: list[dict] = []
    mdir = monitor_dir(settings)
    for path in sorted(mdir.glob("*.json")):
        try:
            record = load_record(settings, path.stem)
        except Exception:  # noqa: BLE001 — one bad record must not kill the cycle
            continue
        if record.state is not MonitorState.IN_FORCE:
            continue
        due_at = record.updated_at + timedelta(days=measure_after_days())
        if now < due_at:
            continue
        plan = load_plan(settings, record.plan_id)
        detected = datetime.fromisoformat(
            str(plan.current_readings.get("detected_at")))
        episode_day = detected.date()
        baseline_start = episode_day - timedelta(days=BASELINE_DAYS)
        baseline_end = episode_day - timedelta(days=1)
        period_start = record.updated_at.date()
        period_end = period_start + timedelta(days=measure_after_days() - 1)
        try:
            b_air, b_wx, _ = pipeline._fetch_range(settings, baseline_start, baseline_end)
            model = fit_baseline(b_air["Delhi"], b_wx["Delhi"])
            p_air, p_wx, _ = pipeline._fetch_range(settings, period_start, period_end)
            comparison = compare_period(model, p_air["Delhi"], p_wx["Delhi"])
            rec = record_measurement(settings, record.plan_id, comparison)
            measured.append({
                "plan_id": rec.plan_id,
                "deweathered_delta_pm2_5": comparison.deweathered_delta_pm2_5,
                "raw_delta_pm2_5": comparison.raw_delta_pm2_5,
                "claim_scope": comparison.claim_scope,
            })
            audit.record("watch_measurement_recorded", {
                "plan_id": rec.plan_id,
                "baseline_window": comparison.baseline_window,
                "period_window": comparison.period_window,
                "deweathered_delta_pm2_5": comparison.deweathered_delta_pm2_5,
            })
        except Exception as exc:  # noqa: BLE001 — deferred, recorded, retried next cycle
            reason = f"{type(exc).__name__}: {exc}"[:300]
            deferred.append({"plan_id": record.plan_id, "reason": reason})
            audit.record("watch_measurement_deferred", {
                "plan_id": record.plan_id, "reason": reason,
            })
    return measured, deferred


def run_watch_cycle(settings: Settings, now: datetime | None = None) -> dict:
    """One full unattended cycle. Returns a summary dict; raises
    HaltedError (after recording it) when the kill switch is engaged."""
    now = now or datetime.now(timezone.utc)
    audit = _audit(settings)
    if is_halted(settings.halt_file):
        audit.record("watch_cycle_not_executed", {
            "status": "NOT_EXECUTED",
            "reason": "kill switch engaged at watch cycle start",
        })
        raise HaltedError("Kill switch engaged — watch cycle NOT EXECUTED")
    audit.record("watch_cycle_started", {"at": now.isoformat()})
    summary: dict = {
        "episode_id": None,
        "plan": None,
        "measurements": [],
        "measurements_deferred": [],
    }
    out = pipeline.run_live(settings)
    if out.get("episode") is None:
        audit.record("watch_no_episode", {"note": out.get("note")})
    else:
        summary["episode_id"] = out["episode"]["episode_id"]
        summary["plan"] = _ensure_plan(settings, out, audit)
    measured, deferred = _measure_due_plans(settings, now, audit)
    summary["measurements"] = measured
    summary["measurements_deferred"] = deferred
    audit.record("watch_cycle_completed", {
        "episode_id": summary["episode_id"],
        "plan": summary["plan"],
        "measurements": len(measured),
        "measurements_deferred": len(deferred),
    })
    return summary
