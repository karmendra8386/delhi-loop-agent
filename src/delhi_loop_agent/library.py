"""Loader for the control library (data/control_library.json).

The library is DATA, not code: cause → practical controls → GRAP stage
anchor, each control carrying its owner, horizon, and an honest
expected-effect basis (a measured precedent citation, or 'unproven', or
'preparedness' for escalation/exposure steps that are NOT emission
controls). Source: the Nov 22, 2026 research set — biggest-cause
reframing §3 and full-loop §2.
"""

from __future__ import annotations

import json
from importlib import resources

from .schemas import Cause

_CACHE: dict | None = None


def load_control_library() -> dict:
    global _CACHE
    if _CACHE is None:
        text = (
            resources.files("delhi_loop_agent")
            .joinpath("data/control_library.json")
            .read_text(encoding="utf-8")
        )
        _CACHE = json.loads(text)
    return _CACHE


def cause_entry(cause: Cause) -> dict:
    """Library entry for a cause (label, in_city_control, controls...)."""
    return load_control_library()["causes"][cause.value]


def controls_for(cause: Cause, horizon: str) -> list[dict]:
    """Controls for one cause + horizon, in library sequence order."""
    entries = [
        c for c in cause_entry(cause)["controls"] if c["horizon"] == horizon
    ]
    return sorted(entries, key=lambda c: c["sequence"])


def ceiling_for(cause: Cause) -> str | None:
    return cause_entry(cause).get("ceiling_statement")


def amplifier_controls() -> list[dict]:
    entries = load_control_library()["amplifier_response"]["controls"]
    return sorted(entries, key=lambda c: c["sequence"])
