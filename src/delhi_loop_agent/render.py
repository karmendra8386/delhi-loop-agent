"""Render a StrategicPlan as the stage-recommendation package (Markdown).

This is the document a duty officer receives. The APPROVED rendering is the
only 'issued' artifact the system produces; a draft rendering is labelled
as a draft on its face. The agent issues nothing else — no order, no
message, no signal change.
"""

from __future__ import annotations

from .schemas import PlanMeasure, PlanStatus, StrategicPlan

_STAGE_ROMAN = {1: "I", 2: "II", 3: "III", 4: "IV"}


def _measures_table(measures: list[PlanMeasure]) -> str:
    if not measures:
        return "_None._"
    lines = [
        "| # | Step | Owner | GRAP anchor | Expected-effect basis |",
        "|---|------|-------|-------------|------------------------|",
    ]
    for m in measures:
        basis = m.expected_effect_basis.replace("|", "/")
        action = m.action.replace("|", "/")
        lines.append(
            f"| {m.sequence} | {action} | {m.owner} | {m.grap_anchor} | "
            f"[{m.basis_type}] {basis} |"
        )
    return "\n".join(lines)


def render_package(plan: StrategicPlan) -> str:
    r = plan.current_readings
    stage = _STAGE_ROMAN.get(plan.recommended_grap_stage or 0, "—")
    issued = plan.status is PlanStatus.APPROVED
    out: list[str] = []
    out.append(f"# GRAP stage-recommendation package — Episode {plan.episode_id}")
    out.append("")
    if issued:
        out.append("**Status: APPROVED — issued package.**")
    elif plan.status is PlanStatus.REJECTED:
        out.append("**Status: REJECTED — not issued.**")
    elif plan.status is PlanStatus.PENDING_APPROVAL:
        out.append("**Status: DRAFT awaiting a human decision — NOT issued.**")
    else:
        out.append("**Status: DRAFT — NOT issued.**")
    out.append("")
    out.append(f"Plan {plan.plan_id} (v{plan.version}), drafted {plan.created_at.isoformat()}")
    out.append("")
    out.append("## Measured trigger")
    out.append("")
    out.append(plan.trigger_summary)
    out.append("")
    out.append(
        f"Current readings — CPCB AQI (24-h): {r.get('cpcb_aqi_24h')} "
        f"({r.get('aqi_band')}); PM2.5 now {r.get('current_pm2_5_ugm3')} µg/m³, "
        f"peak {r.get('peak_pm2_5_ugm3')} µg/m³; persistence "
        f"{r.get('persistence_hours')} h; cluster: {r.get('city_cluster')}."
    )
    out.append("")
    out.append(f"**Recommended GRAP stage: {stage}**")
    out.append("")
    out.append(f"Forecast: {plan.forecast_line}")
    out.append("")
    if plan.evidence_pack_ref:
        out.append(f"Evidence pack: `{plan.evidence_pack_ref}`")
        out.append("")
    out.append("## Ranked causes (evidence-cited; signals decide, priors inform)")
    out.append("")
    for h in plan.ranked_causes:
        out.append(f"**#{h.rank} {h.cause.value}** — score {h.score}")
        for e in h.evidence:
            out.append(f"- evidence: {e.finding}")
        for c in h.counter_evidence:
            out.append(f"- counter-evidence: {c}")
    out.append("")
    out.append(f"Margin: {plan.margin_note}")
    out.append("")
    if plan.amplifier_note:
        out.append("## Weather amplifier (not a cause)")
        out.append("")
        out.append(plan.amplifier_note)
        out.append("")
    if plan.ceiling_statement:
        out.append("## Ceiling — what this package cannot promise")
        out.append("")
        out.append(plan.ceiling_statement)
        out.append("")
    out.append("## Horizon A — stop this episode worsening (hours to days)")
    out.append("")
    out.append(_measures_table(plan.horizon_a))
    out.append("")
    if plan.amplifier_response:
        out.append("### Amplifier response (timing + protection, not source control)")
        out.append("")
        out.append(_measures_table(plan.amplifier_response))
        out.append("")
    out.append("## Horizon B — shrink the next episode (weeks to seasons)")
    out.append("")
    out.append(_measures_table(plan.horizon_b))
    out.append("")
    if plan.open_caveats:
        out.append("## Open caveats")
        out.append("")
        for c in plan.open_caveats:
            out.append(f"- {c}")
        out.append("")
    out.append("## Impact-monitoring commitment")
    out.append("")
    out.append(plan.monitoring_commitment)
    out.append("")
    if plan.narrative:
        out.append("## Narrative (model-polished, optional layer)")
        out.append("")
        out.append(plan.narrative)
        out.append("")
        out.append(f"_Narrative source: {plan.narrative_source}. The plan's substance above is deterministic and stands without this section._")
        out.append("")
    out.append("## Decision")
    out.append("")
    if plan.decision:
        d = plan.decision
        out.append(f"- Decision: **{d.decision}** by {d.decided_by} at {d.decided_at.isoformat()}")
        if d.reason:
            out.append(f"- Reason: {d.reason}")
        out.append(f"- Plan hash at decision: `{d.plan_hash}`")
    else:
        out.append("- No decision recorded. This package has no effect until a human approves it through the approval gate.")
    out.append("")
    out.append("---")
    out.append(
        "_Drafted by delhi-loop-agent from live feed data. The agent holds no "
        "authority and operates no infrastructure; an approved package is a "
        "recommendation to the named owners, nothing more._"
    )
    return "\n".join(out) + "\n"
