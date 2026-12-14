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
  * ARGUS, wired in-process (v2): the narrative call passes through the
    Argus policy engine from the published `argus-gateway` library
    (`gateway.security.default_policy`) BEFORE any HTTP call — the
    facts prompt is screened on the way in (secrets block the call,
    PII is redacted out of the prompt) and the model's completion is
    screened on the way out (a blocked completion is discarded whole).
    The screening outcome is recorded in the plan's narrative_source.
    This is a library call in this process — verifiable in this file —
    not a claim about an external service.
  * Additionally, when ARGUS_BASE_URL is configured, the HTTP call
    itself is routed through a separately-run Argus gateway (the same
    package run as an OpenAI-compatible proxy) using ARGUS_API_KEY;
    otherwise it calls the OpenAI API directly with the user's key.
    Budget enforcement, when routed, is the proxy's own per-key budget
    (the gateway's configuration) — this codebase performs no spend
    metering of its own, and ARGUS_BUDGET_CAP_USD is read into Settings
    but enforced nowhere in this repo (see known_failures.md).
  * The kill switch is checked before the call. Any failure — including
    an Argus block — leaves the plan untouched and records
    narrative_skipped — never a fake narrative.
"""

from __future__ import annotations

import os

import httpx

from .audit import AuditTrail
from .config import Settings
from .kill_switch import check_not_halted
from .schemas import StrategicPlan

_POLICY_ENGINE = None


def _policy_engine():
    """The Argus policy engine (default profile), built once.

    Imported lazily so the rest of the agent never pays for — or breaks
    on — the optional layer's dependency.
    """
    global _POLICY_ENGINE
    if _POLICY_ENGINE is None:
        from gateway.security import default_policy

        _POLICY_ENGINE = default_policy()
    return _POLICY_ENGINE


class NarrativeBlocked(RuntimeError):
    """The Argus policy engine blocked the prompt or the completion."""


def screen_text(text: str, direction: str):
    """Run one text through the Argus policy engine.

    Returns the PolicyResult (possibly-redacted text, flags,
    redactions, blocked tag). Exposed for tests and reuse — this is
    the consultation point the wiring is proven against.
    """
    return _policy_engine().evaluate(text, direction)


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

        # Argus policy screen, IN — before any HTTP call is made.
        prompt = _facts_prompt(plan)
        screened_in = screen_text(prompt, "in")
        if screened_in.blocked:
            raise NarrativeBlocked(
                f"Argus policy blocked the narrative prompt "
                f"({screened_in.blocked}) — no model call was made")
        prompt = screened_in.text

        base = (settings.argus_base_url or "https://api.openai.com/v1").rstrip("/")
        key = settings.argus_api_key if settings.argus_base_url else settings.openai_api_key
        model = os.environ.get("DELHI_LOOP_MODEL", "gpt-4o-mini")
        resp = httpx.post(
            f"{base}/chat/completions",
            headers={"Authorization": f"Bearer {key}"},
            json={
                "model": model,
                "messages": [{"role": "user", "content": prompt}],
                "temperature": 0.2,
            },
            timeout=30.0,
        )
        resp.raise_for_status()
        text = resp.json()["choices"][0]["message"]["content"].strip()
        if not text:
            raise ValueError("empty model response")

        # Argus policy screen, OUT — a blocked completion is discarded.
        screened_out = screen_text(text, "out")
        if screened_out.blocked:
            raise NarrativeBlocked(
                f"Argus policy blocked the model completion "
                f"({screened_out.blocked}) — completion discarded")
        text = screened_out.text

        plan.narrative = text
        route = "Argus gateway" if settings.argus_base_url else "OpenAI API directly"
        plan.narrative_source = (
            f"model {model} via {route}; input was the plan's deterministic "
            f"facts only; Argus policy screen (argus-gateway library, "
            f"in-process): prompt {screened_in.findings_count} finding(s), "
            f"{len(screened_in.redactions)} redaction(s); completion "
            f"{screened_out.findings_count} finding(s), "
            f"{len(screened_out.redactions)} redaction(s)"
        )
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
