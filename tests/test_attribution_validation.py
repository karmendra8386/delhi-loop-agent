"""Attribution validation as a test: replaying the committed
station-backed episodes (traces/) through the attribution rules must
reproduce the recorded attributions and the recorded station
evidence. The full harness is validation/validate_attribution.py;
this wrapper keeps it inside the suite so a regression in the rules
fails CI, not just a manual run.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent


def _load_harness():
    spec = importlib.util.spec_from_file_location(
        "validate_attribution", REPO_ROOT / "validation" / "validate_attribution.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_station_backed_episodes_replay_to_the_recorded_attribution():
    results = _load_harness().run()
    failures = [
        f"{ep['episode_id']}::{c['name']}: {c['detail']}"
        for ep in results["episodes"] for c in ep["checks"] if not c["passed"]
    ]
    assert results["all_passed"], f"validation failures: {failures}"
    assert len(results["episodes"]) == 2
