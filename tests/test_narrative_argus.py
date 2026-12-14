"""Argus wiring (v2): the narrative call is screened by the Argus
policy engine from the argus-gateway library, in-process, BEFORE any
HTTP call — secrets block, PII is redacted, a blocked completion is
discarded. The HTTP call itself is stubbed; no network, no real key.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from delhi_loop_agent import narrative
from delhi_loop_agent.audit import AuditTrail
from delhi_loop_agent.config import Settings
from delhi_loop_agent.plan import draft_plan
from delhi_loop_agent.schemas import (
    AttributionResult,
    Cause,
    CauseHypothesis,
    Episode,
)

START = datetime(2026, 11, 27, 23, 0, tzinfo=timezone.utc)


def _settings(tmp_path: Path) -> Settings:
    return Settings(
        data_dir=tmp_path / "data",
        audit_dir=tmp_path / "audit",
        halt_file=tmp_path / "HALT",
        openai_api_key="sk-test-not-a-real-key",
    )


def _plan(settings: Settings, trigger: str | None = None):
    episode = Episode(
        episode_id="DEL-TEST", detected_at=START, cpcb_aqi_24h=345.7,
        aqi_band="Very Poor", grap_stage=2, persistence_hours=68,
        rate_of_rise_aqi_per_6h=15.5, peak_pm2_5_ugm3=261.7,
        current_pm2_5_ugm3=221.2,
    )
    attribution = AttributionResult(
        episode_id="DEL-TEST",
        hypotheses=[CauseHypothesis(cause=Cause.TRAFFIC, rank=1, score=0.96)],
        margin_note="traffic leads by 0.34",
    )
    plan = draft_plan(episode, attribution, settings)
    if trigger is not None:
        plan.trigger_summary = trigger
    return plan


class _FakeResponse:
    def __init__(self, text: str):
        self._text = text

    def raise_for_status(self):
        return None

    def json(self):
        return {"choices": [{"message": {"content": self._text}}]}


def _stub_http(monkeypatch, completion: str, captured: dict):
    def fake_post(url, headers=None, json=None, timeout=None):
        captured["url"] = url
        captured["json"] = json
        return _FakeResponse(completion)

    monkeypatch.setattr(narrative, "httpx", SimpleNamespace(post=fake_post))


def _audit_events(settings: Settings) -> list[dict]:
    path = Path(settings.audit_dir) / "audit.jsonl"
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


@pytest.fixture(autouse=True)
def _enable(monkeypatch):
    monkeypatch.setenv("DELHI_LOOP_MODEL_NARRATIVE", "1")


def test_argus_blocks_prompt_carrying_a_secret_before_any_http(tmp_path, monkeypatch):
    settings = _settings(tmp_path)
    plan = _plan(settings, trigger="Measured trigger; key AKIAIOSFODNN7EXAMPLE leaked")
    captured: dict = {}
    _stub_http(monkeypatch, "benign summary", captured)
    audit = AuditTrail(Path(settings.audit_dir) / "audit.jsonl")
    plan = narrative.polish_plan_narrative(plan, settings, audit)
    assert plan.narrative is None
    assert captured == {}  # the model was never called
    skipped = [e for e in _audit_events(settings) if e["event"] == "narrative_skipped"]
    assert skipped and "Argus policy blocked" in skipped[0]["payload"]["reason"]


def test_argus_redacts_pii_from_the_prompt_that_is_sent(tmp_path, monkeypatch):
    settings = _settings(tmp_path)
    plan = _plan(settings, trigger="Measured trigger; contact duty.officer@example.in")
    captured: dict = {}
    _stub_http(monkeypatch, "A calm summary of the plan.", captured)
    plan = narrative.polish_plan_narrative(plan, settings, None)
    assert plan.narrative == "A calm summary of the plan."
    sent_prompt = captured["json"]["messages"][0]["content"]
    assert "duty.officer@example.in" not in sent_prompt
    assert "[REDACTED:EMAIL]" in sent_prompt
    assert "Argus policy screen (argus-gateway library, in-process)" in plan.narrative_source
    assert "1 redaction(s)" in plan.narrative_source


def test_argus_discards_a_blocked_completion(tmp_path, monkeypatch):
    settings = _settings(tmp_path)
    plan = _plan(settings)
    captured: dict = {}
    _stub_http(monkeypatch, "summary sk-abcdefghijklmnopqrstuvwxyz0123", captured)
    audit = AuditTrail(Path(settings.audit_dir) / "audit.jsonl")
    plan = narrative.polish_plan_narrative(plan, settings, audit)
    assert plan.narrative is None
    skipped = [e for e in _audit_events(settings) if e["event"] == "narrative_skipped"]
    assert skipped and "blocked the model completion" in skipped[0]["payload"]["reason"]


def test_policy_engine_is_consulted_on_both_directions(tmp_path, monkeypatch):
    settings = _settings(tmp_path)
    plan = _plan(settings)
    captured: dict = {}
    _stub_http(monkeypatch, "A calm summary of the plan.", captured)
    real_engine = narrative._policy_engine()
    calls: list[str] = []

    class Spy:
        def evaluate(self, text, direction):
            calls.append(direction)
            return real_engine.evaluate(text, direction)

    monkeypatch.setattr(narrative, "_policy_engine", lambda: Spy())
    plan = narrative.polish_plan_narrative(plan, settings, None)
    assert calls == ["in", "out"]
    assert plan.narrative == "A calm summary of the plan."


def test_layer_stays_inactive_without_the_env_flag(tmp_path, monkeypatch):
    monkeypatch.delenv("DELHI_LOOP_MODEL_NARRATIVE", raising=False)
    settings = _settings(tmp_path)
    plan = _plan(settings)
    captured: dict = {}
    _stub_http(monkeypatch, "should never be fetched", captured)
    plan = narrative.polish_plan_narrative(plan, settings, None)
    assert plan.narrative is None and captured == {}
