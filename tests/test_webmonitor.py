"""Smoke tests for the local web monitor (webmonitor.py).

The monitor is a read surface over the plan store, monitor records,
audit trail and run outputs. These tests pin the honest empty states,
the prominent kill-switch banner, and — critically — that the Plans
page decision forms go through the real gate: approving via the web
form produces exactly the gate's outcome (plan APPROVED + audit
events), and a halted system refuses through the web form too.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from delhi_loop_agent.config import Settings
from delhi_loop_agent.plan import save_plan
from delhi_loop_agent.schemas import PlanStatus, StrategicPlan
from delhi_loop_agent.webmonitor import create_app


def _settings(tmp_path: Path) -> Settings:
    return Settings(
        data_dir=tmp_path / "data",
        audit_dir=tmp_path / "audit",
        halt_file=tmp_path / "HALT",
    )


def _client(settings: Settings) -> TestClient:
    return TestClient(create_app(settings))


def _pending_plan(settings: Settings) -> StrategicPlan:
    from delhi_loop_agent.plan import compute_plan_hash

    plan = StrategicPlan(
        plan_id="PLAN-TEST-v1",
        episode_id="DEL-TEST",
        status=PlanStatus.PENDING_APPROVAL,
        created_at=datetime.now(timezone.utc),
        recommended_grap_stage=2,
        trigger_summary="test trigger",
        forecast_line="test forecast",
    )
    plan.plan_hash = compute_plan_hash(plan)
    save_plan(settings, plan)
    return plan


def test_empty_stores_render_honest_empty_states(tmp_path):
    client = _client(_settings(tmp_path))
    for path, needle in [
        ("/", "No runs yet"),
        ("/plans", "No plans yet"),
        ("/results", "No monitoring records yet"),
        ("/audit", "No audit trail yet"),
    ]:
        resp = client.get(path)
        assert resp.status_code == 200, path
        assert needle in resp.text, path
        assert "Kill switch" in resp.text, path


def test_kill_switch_banner_is_prominent_when_halted(tmp_path):
    settings = _settings(tmp_path)
    settings.halt_file.write_text("halt", encoding="utf-8")
    resp = _client(settings).get("/")
    assert resp.status_code == 200
    assert "KILL SWITCH ENGAGED" in resp.text


def test_status_page_shows_latest_episode_and_attribution(tmp_path):
    settings = _settings(tmp_path)
    runs = settings.data_dir / "runs"
    runs.mkdir(parents=True)
    payload = {
        "mode": "live",
        "episode": {
            "episode_id": "DEL-20261127T23Z", "detected_at": "2026-11-27T23:00:00",
            "city_cluster": "Delhi (CAMS grid)", "cpcb_aqi_24h": 345.7,
            "aqi_band": "Very Poor", "grap_stage": 2, "persistence_hours": 68,
            "rate_of_rise_aqi_per_6h": 15.5, "peak_pm2_5_ugm3": 261.7,
            "current_pm2_5_ugm3": 221.2, "evidence": {}, "raw_refs": [],
        },
        "attribution": {
            "episode_id": "DEL-20261127T23Z",
            "hypotheses": [{
                "cause": "traffic", "rank": 1, "score": 0.8,
                "evidence": [{"cause": "traffic", "signal": "no2_rush_hour",
                              "finding": "NO2 peaks at rush hour", "strength": 0.8,
                              "raw_refs": []}],
                "counter_evidence": [],
            }],
            "margin_note": "clear margin", "top_two_separable": True,
            "signal_results": [],
            "amplifier": {"severity": 0.7, "factors": ["low boundary layer"]},
        },
    }
    (runs / "20261127T230000Z_live.json").write_text(json.dumps(payload), encoding="utf-8")
    resp = _client(settings).get("/")
    assert resp.status_code == 200
    assert "345.7" in resp.text
    assert "traffic" in resp.text
    assert "NO2 peaks at rush hour" in resp.text
    assert "low boundary layer" in resp.text


def test_web_approve_goes_through_the_real_gate(tmp_path):
    settings = _settings(tmp_path)
    plan = _pending_plan(settings)
    client = _client(settings)
    page = client.get("/plans")
    assert "PENDING_APPROVAL" in page.text

    resp = client.post(f"/plans/{plan.plan_id}/approve",
                       data={"decided_by": "Web Tester"}, follow_redirects=True)
    assert resp.status_code == 200
    assert "APPROVED" in resp.text

    from delhi_loop_agent.plan import load_plan

    decided = load_plan(settings, plan.plan_id)
    assert decided.status == PlanStatus.APPROVED
    assert decided.decision is not None
    assert decided.decision.decided_by == "Web Tester"
    audit_text = (settings.audit_dir / "audit.jsonl").read_text(encoding="utf-8")
    assert "plan_approved" in audit_text


def test_web_approve_refused_while_halted(tmp_path):
    settings = _settings(tmp_path)
    plan = _pending_plan(settings)
    settings.halt_file.write_text("halt", encoding="utf-8")
    client = _client(settings)
    resp = client.post(f"/plans/{plan.plan_id}/approve",
                       data={"decided_by": "Web Tester"}, follow_redirects=True)
    assert resp.status_code == 200
    assert "GATE REFUSED" in resp.text

    from delhi_loop_agent.plan import load_plan

    assert load_plan(settings, plan.plan_id).status == PlanStatus.PENDING_APPROVAL
    audit_text = (settings.audit_dir / "audit.jsonl").read_text(encoding="utf-8")
    assert "step_not_executed" in audit_text
    assert "plan_approved" not in audit_text
