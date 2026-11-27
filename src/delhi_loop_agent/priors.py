"""Loader for the published-record priors (data/priors.json).

Priors are seasonal plausibility weights from the published
source-apportionment record (TERI–ARAI 2018, CAQM synthesis to the Supreme
Court, IITM DSS readings, Rouse Avenue supersite study). They say what
usually drives Delhi pollution in a season — never what is driving a
specific episode. The ranking weights signal evidence 0.85 to prior 0.15:
priors inform, signals decide.
"""

from __future__ import annotations

import json
from datetime import datetime
from importlib import resources

from .schemas import Cause

_CACHE: dict | None = None


def load_priors() -> dict:
    global _CACHE
    if _CACHE is None:
        text = (
            resources.files("delhi_loop_agent")
            .joinpath("data/priors.json")
            .read_text(encoding="utf-8")
        )
        _CACHE = json.loads(text)
    return _CACHE


def season_for(when: datetime) -> str:
    """Coarse season bucket matching the priors file: Nov–Feb = winter."""
    return "winter" if when.month in (11, 12, 1, 2) else "summer"


def prior_for(cause: Cause, when: datetime) -> tuple[float, str]:
    """(prior weight, published-share note with citation) for a cause."""
    data = load_priors()
    season = season_for(when)
    entry = data["seasons"][season]["causes"].get(cause.value)
    if entry is None:
        return 0.0, "No published prior encoded for this cause/season."
    return float(entry["prior"]), entry["published_share"]


def ranking_weights() -> tuple[float, float]:
    """(signal weight, prior weight) used by the ranking."""
    w = load_priors()["ranking_weights"]
    return float(w["signal"]), float(w["prior"])
