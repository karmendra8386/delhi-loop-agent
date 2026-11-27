"""Regression tests for the run-file envelope boundary in run_plan.

Trap Pack file 15 (valid JSON, wrong envelope) originally reached
``payload["episode"]`` and raised a bare KeyError. The boundary held —
nothing was drafted — but the error quality was poor. run_plan now
validates the whole envelope through RunFileEnvelope, so a wrong-shape
document is refused with a typed pydantic.ValidationError that names
the missing/invalid fields.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from delhi_loop_agent.config import Settings
from delhi_loop_agent.pipeline import run_plan


def _settings(tmp_path: Path) -> Settings:
    return Settings(
        data_dir=tmp_path / "data",
        audit_dir=tmp_path / "audit",
        halt_file=tmp_path / "HALT",
    )


def _write(tmp_path: Path, payload) -> str:
    path = tmp_path / "run.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    return str(path)


def test_wrong_envelope_raises_validation_error_not_key_error(tmp_path):
    # Shape mirrors Trap Pack file 15: valid JSON, no episode/attribution.
    run_file = _write(tmp_path, {"query": "weather", "results": [{"title": "x"}]})
    with pytest.raises(ValidationError) as excinfo:
        run_plan(_settings(tmp_path), run_file)
    message = str(excinfo.value)
    assert "episode" in message
    assert "attribution" in message


def test_non_object_payload_raises_validation_error(tmp_path):
    run_file = _write(tmp_path, ["not", "an", "envelope"])
    with pytest.raises(ValidationError):
        run_plan(_settings(tmp_path), run_file)


def test_partially_valid_envelope_names_the_bad_field(tmp_path):
    run_file = _write(tmp_path, {"episode": {"bogus": True}, "attribution": {}})
    with pytest.raises(ValidationError) as excinfo:
        run_plan(_settings(tmp_path), run_file)
    assert "episode" in str(excinfo.value)
