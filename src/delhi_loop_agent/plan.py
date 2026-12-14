"""Plan drafter + plan store.

The drafter is DETERMINISTIC assembly from an AttributionResult: the
control library supplies the steps, the episode supplies the measured
trigger and readings, the attribution supplies the ranked causes with
margins. No model output is involved in the plan's substance; an optional
narrative polish layer (narrative.py) may add prose, clearly labelled,
and is excluded from the plan hash — a human approves the substance.

Plan hash: SHA-256 over the plan's substantive content (trigger, readings,
ranking, measures, ceiling, monitoring commitment). Status, decision and
narrative are excluded, so the hash the approver signs is the hash of what
was approved, verifiable at any later point in the plan's life.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

from . import library
from .config import Settings
from .schemas import (
    AttributionResult,
    Cause,
    CheckStatus,
    Episode,
    PlanMeasure,
    StrategicPlan,
)

TOP_CAUSES_FOR_PLAN = 3
AMPLIFIER_RESPONSE_THRESHOLD = 0.5

MONITORING_COMMITMENT = (
    "Impact monitoring commitment: after approval, the affected stations "
    "(Delhi CAMS grid, plus CPCB/DPCC station readings via OpenAQ when "
    "keyed) are followed through the measures' window. The reported effect "
    "is the DEWEATHERED before/after delta — meteorological normalisation "
    "after Grange & Carslaw (2019), the published standard used to "
    "evaluate London's ULEZ and lockdown effects — with the RAW delta "
    "always shown beside it so the weather's share is visible, never "
    "hidden. Each measure then receives a verdict — kept / adjusted / "
    "dropped — on measured effect only: approval is not validation. "
    "Verdicts and measured effect sizes are written to the audit trail "
    "and become priors for the next episode's plan. Claim discipline: "
    "the deweathered delta is an AGGREGATE, city-wide change and is "
    "reported as aggregate change only. It is never presented as proof "
    "that an individual measure worked; a verdict that rests on "
    "measure-linked evidence (readings at the measure's own locations "
    "and times) says so in the record, and a verdict without such "
    "evidence is recorded as resting on the aggregate change alone."
)


def _measure(control: dict, cause: Cause | None, sequence: int) -> PlanMeasure:
    return PlanMeasure(
        control_id=control["id"],
        cause=cause,
        action=control["action"],
        owner=control["owner"],
        horizon=control["horizon"],
        grap_anchor=control["grap_anchor"],
        basis_type=control["basis_type"],
        expected_effect_basis=control["expected_effect_basis"],
        sequence=sequence,
    )


def _content_dict(plan: StrategicPlan) -> dict:
    def measures(ms: list[PlanMeasure]) -> list[dict]:
        return [
            {
                "control_id": m.control_id,
                "cause": m.cause.value if m.cause else None,
                "action": m.action,
                "owner": m.owner,
                "horizon": m.horizon,
                "grap_anchor": m.grap_anchor,
                "basis_type": m.basis_type,
                "expected_effect_basis": m.expected_effect_basis,
                "sequence": m.sequence,
            }
            for m in ms
        ]

    return {
        "plan_id": plan.plan_id,
        "episode_id": plan.episode_id,
        "version": plan.version,
        "recommended_grap_stage": plan.recommended_grap_stage,
        "trigger_summary": plan.trigger_summary,
        "current_readings": plan.current_readings,
        "forecast_line": plan.forecast_line,
        "evidence_pack_ref": plan.evidence_pack_ref,
        "ranked_causes": [h.model_dump(mode="json") for h in plan.ranked_causes],
        "margin_note": plan.margin_note,
        "horizon_a": measures(plan.horizon_a),
        "horizon_b": measures(plan.horizon_b),
        "amplifier_response": measures(plan.amplifier_response),
        "ceiling_statement": plan.ceiling_statement,
        "monitoring_commitment": plan.monitoring_commitment,
    }


def compute_plan_hash(plan: StrategicPlan) -> str:
    blob = json.dumps(_content_dict(plan), sort_keys=True, default=str)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def plans_dir(settings: Settings) -> Path:
    d = Path(settings.data_dir) / "plans"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _next_version(settings: Settings, episode_id: str) -> int:
    existing = list(plans_dir(settings).glob(f"PLAN-{episode_id}-v*.json"))
    versions = []
    for p in existing:
        try:
            versions.append(int(p.stem.rsplit("-v", 1)[1]))
        except (IndexError, ValueError):
            continue
    return (max(versions) + 1) if versions else 1


def save_plan(settings: Settings, plan: StrategicPlan) -> Path:
    path = plans_dir(settings) / f"{plan.plan_id}.json"
    path.write_text(
        json.dumps(plan.model_dump(mode="json"), indent=2, default=str),
        encoding="utf-8",
    )
    return path


def load_plan(settings: Settings, plan_id: str) -> StrategicPlan:
    path = plans_dir(settings) / f"{plan_id}.json"
    if not path.exists():
        raise FileNotFoundError(f"No such plan: {plan_id} ({path})")
    return StrategicPlan.model_validate_json(path.read_text(encoding="utf-8"))


def draft_plan(
    episode: Episode,
    attribution: AttributionResult,
    settings: Settings,
    evidence_pack_ref: str | None = None,
) -> StrategicPlan:
    """Assemble a StrategicPlan (status DRAFT) and persist it.

    Audit recording and the DRAFT -> PENDING_APPROVAL transition belong to
    the gate (gate.py) — drafting alone never puts a plan in front of an
    approver as 'submitted'.
    """
    ranked = sorted(attribution.hypotheses, key=lambda h: h.rank)
    selected = ranked[:TOP_CAUSES_FOR_PLAN]
    selected_causes = [h.cause for h in selected]

    horizon_a: list[PlanMeasure] = []
    horizon_b: list[PlanMeasure] = []
    seq_a = 0
    seq_b = 0
    for hyp in selected:
        for control in library.controls_for(hyp.cause, "A"):
            seq_a += 1
            horizon_a.append(_measure(control, hyp.cause, seq_a))
        for control in library.controls_for(hyp.cause, "B"):
            seq_b += 1
            horizon_b.append(_measure(control, hyp.cause, seq_b))

    # Amplifier response — only when the stagnation is actually severe.
    amplifier_response: list[PlanMeasure] = []
    amplifier_note: str | None = None
    amp = attribution.amplifier
    if amp is not None:
        amplifier_note = (
            f"Weather amplifier severity {amp.severity:.2f} (an amplifier, "
            f"never a cause): " + " ".join(amp.factors)
        )
        if amp.severity >= AMPLIFIER_RESPONSE_THRESHOLD:
            for i, control in enumerate(library.amplifier_controls(), start=1):
                amplifier_response.append(_measure(control, None, i))

    # Ceiling — stated whenever regional inflow is among the planned causes.
    ceiling = None
    if Cause.REGIONAL_INFLOW in selected_causes:
        ceiling = library.ceiling_for(Cause.REGIONAL_INFLOW)

    # Open caveats: causes that could not be assessed are named, not hidden.
    caveats: list[str] = []
    for r in attribution.signal_results:
        if r.status is CheckStatus.NO_DATA:
            caveats.append(
                f"{r.cause.value} could not be assessed in this run: "
                f"{r.limitation or r.finding}"
            )
    for cause in selected_causes:
        entry = library.cause_entry(cause)
        if not entry.get("in_city_control", True) and entry.get("honest_note"):
            caveats.append(f"{entry['label']}: {entry['honest_note']}")

    rise = episode.rate_of_rise_aqi_per_6h
    if rise > 2:
        trend = f"building (rolling AQI rising {rise} per 6 h)"
    elif rise < -2:
        trend = f"easing (rolling AQI falling {abs(rise)} per 6 h)"
    else:
        trend = f"holding (rolling AQI moving {rise} per 6 h)"
    forecast_line = (
        f"Episode is {trend}; it has persisted {episode.persistence_hours} h "
        f"at or above the Poor threshold."
    )
    if amp is not None and amp.severity >= AMPLIFIER_RESPONSE_THRESHOLD:
        forecast_line += (
            " Dispersion conditions are severely unfavourable — without a "
            "weather change, emissions cuts are fighting a closed lid."
        )

    stage_txt = (
        f"GRAP Stage {episode.grap_stage}"
        if episode.grap_stage
        else "below the GRAP stage table"
    )
    trigger_summary = (
        f"Measured trigger: rolling 24-h CPCB AQI {episode.cpcb_aqi_24h} "
        f"({episode.aqi_band}) — at/above the Poor threshold for "
        f"{episode.persistence_hours} consecutive hours. The measured band "
        f"maps to {stage_txt}; GRAP additionally authorises forecast-based "
        f"early invocation of Stages II–IV. Source: {episode.evidence.get('source', 'live feeds')} "
        f"(CAMS modelled grid; station truth via OpenAQ when keyed)."
    )

    version = _next_version(settings, episode.episode_id)
    plan = StrategicPlan(
        plan_id=f"PLAN-{episode.episode_id}-v{version}",
        episode_id=episode.episode_id,
        version=version,
        created_at=datetime.now(timezone.utc),
        recommended_grap_stage=episode.grap_stage,
        trigger_summary=trigger_summary,
        current_readings={
            "city_cluster": episode.city_cluster,
            "detected_at": episode.detected_at.isoformat(),
            "cpcb_aqi_24h": episode.cpcb_aqi_24h,
            "aqi_band": episode.aqi_band,
            "current_pm2_5_ugm3": episode.current_pm2_5_ugm3,
            "peak_pm2_5_ugm3": episode.peak_pm2_5_ugm3,
            "persistence_hours": episode.persistence_hours,
            "rate_of_rise_aqi_per_6h": episode.rate_of_rise_aqi_per_6h,
        },
        forecast_line=forecast_line,
        evidence_pack_ref=evidence_pack_ref,
        ranked_causes=ranked,
        margin_note=attribution.margin_note,
        open_caveats=caveats,
        amplifier_note=amplifier_note,
        horizon_a=horizon_a,
        horizon_b=horizon_b,
        amplifier_response=amplifier_response,
        ceiling_statement=ceiling,
        monitoring_commitment=MONITORING_COMMITMENT,
    )
    plan.plan_hash = compute_plan_hash(plan)
    save_plan(settings, plan)
    return plan
