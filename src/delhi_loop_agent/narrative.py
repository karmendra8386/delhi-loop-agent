"""OPTIONAL model narrative polish — an explicitly optional layer.

Rules:
  * Activates ONLY when DELHI_LOOP_MODEL_NARRATIVE=1 AND OPENAI_API_KEY is
    configured. Otherwise the plan ships exactly as the deterministic
    drafter produced it — the deterministic plan is complete and
    submittable without any model output.
  * The model receives ONLY the plan's deterministic facts (trigger,
    readings, ranked causes, drafted steps) and writes prose about them.
    It cannot add causes, steps, numbers, or claims; the narrative is
    rendered in its own labelled section, is excluded from the plan hash,
    and is never part of what the approval decision covers.
  * The call is routed through the Argus gateway when ARGUS_BASE_URL is
    configured (Argus is the policy layer: screening + budget cap);
    otherwise it calls the OpenAI API directly with the user's key.
  * The kill switch is checked before the call. Any failure leaves the
    plan untouched and records narrative_skipped — never a fake narrative.
"""

from __future__ import annotations

import os

import httpx

from .audit import AuditTrail
from .config import Settings
from .kill_switch import check_not_halted
from .schemas import StrategicPlan


def narrative_enabled(settings: Settings) -> bool:
    return (
        os.environ.get("DELHI_LOOP_MODEL_NARRATIVE", "").lower() in {"1", "true", "yes"}
        and bool(settings.openai_api_key)
    )


def _facts_prompt(plan: StrategicPlan) -> str:
    causes = "; ".join(
        f"#{h.rank} {h.cause.value} (score {h.score})" for h in plan.ranked_causes
    )
    steps = "; ".join(
        f"{m.action} [owner: {m.owner}]" for m in plan.horizon_a
    )
    return (
        "Write a short (max 150 words) plain-language summary of this "
        "air-pollution response plan for a duty officer. Use ONLY the facts "
        "below; add no numbers, causes, or steps of your own.\n"
        f"Trigger: {plan.trigger_summary}\n"
        f"Forecast: {plan.forecast_line}\n"
        f"Ranked causes: {causes}\n"
        f"Margin: {plan.margin_note}\n"
        f"Horizon A steps: {steps}\n"
        f"Ceiling: {plan.ceiling_statement or 'none stated'}"
    )


def polish_plan_narrative(
    plan: StrategicPlan, settings: Settings, audit: AuditTrail | None = None
) -> StrategicPlan:
    if not narrative_enabled(settings):
        return plan
    try:
        check_not_halted(settings.halt_file, where="model narrative call")
        base = (settings.argus_base_url or "https://api.openai.com/v1").rstrip("/")
        key = settings.argus_api_key if settings.argus_base_url else settings.openai_api_key
        model = os.environ.get("DELHI_LOOP_MODEL", "gpt-4o-mini")
        resp = httpx.post(
            f"{base}/chat/completions",
            headers={"Authorization": f"Bearer {key}"},
            json={
                "model": model,
                "messages": [{"role": "user", "content": _facts_prompt(plan)}],
                "temperature": 0.2,
            },
            timeout=30.0,
        )
        resp.raise_for_status()
        text = resp.json()["choices"][0]["message"]["content"].strip()
        if not text:
            raise ValueError("empty model response")
        plan.narrative = text
        route = "Argus gateway" if settings.argus_base_url else "OpenAI API directly"
        plan.narrative_source = f"model {model} via {route}; input was the plan's deterministic facts only"
        if audit is not None:
            audit.record("narrative_added", {
                "plan_id": plan.plan_id, "source": plan.narrative_source,
            })
    except Exception as exc:  # never let polish break or fake the plan
        if audit is not None:
            audit.record("narrative_skipped", {
                "plan_id": plan.plan_id, "reason": f"{type(exc).__name__}: {exc}",
            })
    return plan
