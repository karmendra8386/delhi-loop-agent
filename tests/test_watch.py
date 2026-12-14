"""Watch loop (v2, reviewer items 1/6): one unattended cycle connects
acquisition -> analysis -> drafting -> submission, and later runs the
deweathered measurement on its own. It never approves and never
verdicts. All feed access is faked — no network in these tests.
"""

from __future__ import annotations

import json
import math
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest

from delhi_loop_agent import gate, monitor, pipeline, watch
from delhi_loop_agent.audit import AuditTrail
from delhi_loop_agent.config import Settings
from delhi_loop_agent.kill_switch import HaltedError
from delhi_loop_agent.plan import draft_plan, load_plan, plans_dir
from delhi_loop_agent.schemas import (
    AttributionResult,
    Cause,
    CauseHypothesis,
    Episode,
    HourlyAirSeries,
    HourlyWeatherSeries,
)

START = datetime(2026, 11, 27, 23, 0, tzinfo=timezone.utc)
NOW = datetime(2026, 12, 10, 6, 0, tzinfo=timezone.utc)


def _settings(tmp_path: Path) -> Settings:
    return Settings(data_dir=tmp_path / "data", audit_dir=tmp_path / "audit",
                    halt_file=tmp_path / "HALT")


def _episode() -> Episode:
    return Episode(
        episode_id="DEL-20261127T23Z", detected_at=START, cpcb_aqi_24h=345.7,
        aqi_band="Very Poor", grap_stage=2, persistence_hours=68,
        rate_of_rise_aqi_per_6h=15.5, peak_pm2_5_ugm3=261.7,
        current_pm2_5_ugm3=221.2)


def _attribution() -> AttributionResult:
    return AttributionResult(
        episode_id="DEL-20261127T23Z",
        hypotheses=[CauseHypothesis(cause=Cause.TRAFFIC, rank=1, score=0.958),
                    CauseHypothesis(cause=Cause.INDUSTRY, rank=2, score=0.623)],
        margin_note="traffic leads industry by 0.34.")


def _fake_run_live(episode: bool):
    def fake(settings):
        if not episode:
            return {"mode": "live", "episode": None, "attribution": None,
                    "note": "No episode at the current tail of the series.",
                    "run_file": "fake-run.json"}
        return {"mode": "live",
                "episode": _episode().model_dump(mode="json"),
                "attribution": _attribution().model_dump(mode="json"),
                "run_file": "fake-run.json"}
    return fake


def _events(settings: Settings) -> list[str]:
    path = Path(settings.audit_dir) / "audit.jsonl"
    if not path.exists():
        return []
    return [json.loads(line)["event"] for line in path.read_text().splitlines()
            if line.strip()]


def test_cycle_drafts_and_submits_but_never_approves(tmp_path, monkeypatch):
    s = _settings(tmp_path)
    monkeypatch.setattr(pipeline, "run_live", _fake_run_live(True))
    summary = watch.run_watch_cycle(s, now=NOW)
    assert summary["episode_id"] == "DEL-20261127T23Z"
    assert summary["plan"]["action"] == "drafted_and_submitted"
    plan = load_plan(s, summary["plan"]["plan_id"])
    assert plan.status.value == "pending_approval"
    assert plan.decision is None
    events = _events(s)
    assert "watch_cycle_started" in events and "watch_cycle_completed" in events
    assert "watch_plan_submitted" in events
    assert "plan_approved" not in events


def test_cycle_is_idempotent_for_identical_evidence(tmp_path, monkeypatch):
    s = _settings(tmp_path)
    monkeypatch.setattr(pipeline, "run_live", _fake_run_live(True))
    first = watch.run_watch_cycle(s, now=NOW)
    second = watch.run_watch_cycle(s, now=NOW + timedelta(hours=3))
    assert second["plan"]["action"] == "already_exists_identical_plan"
    assert second["plan"]["plan_id"] == first["plan"]["plan_id"]
    files = list(plans_dir(s).glob("PLAN-DEL-20261127T23Z-v*.json"))
    assert len(files) == 1  # no duplicate draft was left behind


def test_cycle_with_no_episode_drafts_nothing(tmp_path, monkeypatch):
    s = _settings(tmp_path)
    monkeypatch.setattr(pipeline, "run_live", _fake_run_live(False))
    summary = watch.run_watch_cycle(s, now=NOW)
    assert summary["episode_id"] is None and summary["plan"] is None
    assert "watch_no_episode" in _events(s)


def test_halted_cycle_refuses_and_records_not_executed(tmp_path, monkeypatch):
    s = _settings(tmp_path)
    (tmp_path / "HALT").write_text("halt", encoding="utf-8")
    monkeypatch.setattr(pipeline, "run_live", _fake_run_live(True))
    with pytest.raises(HaltedError):
        watch.run_watch_cycle(s, now=NOW)
    assert "watch_cycle_not_executed" in _events(s)
    assert not list(plans_dir(s).glob("*.json"))


def _backdate_in_force(s: Settings, plan_id: str, when: datetime) -> None:
    """Rewrite the monitor record's updated_at directly (monitor._save
    stamps real time, so a file edit is the honest way to simulate a
    plan that went in force days ago)."""
    path = Path(s.data_dir) / "monitor" / f"{plan_id}.json"
    doc = json.loads(path.read_text(encoding="utf-8"))
    doc["updated_at"] = when.isoformat()
    path.write_text(json.dumps(doc, indent=2), encoding="utf-8")


def _window_series(start: date, end: date, base_pm: float):
    days = (end - start).days + 1
    times = [datetime(start.year, start.month, start.day) + timedelta(hours=i)
             for i in range(days * 24)]
    wind = [5.0 + 4.0 * math.sin(i / 9.0) for i in range(days * 24)]
    wx = HourlyWeatherSeries(
        city="Delhi", times=times, temperature_c=[20.0] * len(times),
        wind_speed_kmh=wind, wind_direction_deg=[300.0] * len(times),
        boundary_layer_height_m=[500.0] * len(times), source="open-meteo")
    air = HourlyAirSeries(
        city="Delhi", times=times,
        pm2_5_ugm3=[base_pm - 6.0 * w for w in wind], source="open-meteo-cams")
    return {"Delhi": air}, {"Delhi": wx}, []


def test_cycle_measures_a_due_in_force_plan_on_its_own(tmp_path, monkeypatch):
    s = _settings(tmp_path)
    # Human-side setup (the parts that stay human): draft, approve,
    # register, put in force — then backdate the in-force stamp so the
    # measurement window has elapsed.
    plan = draft_plan(_episode(), _attribution(), s, evidence_pack_ref="run")
    gate.submit_for_approval(s, plan.plan_id)
    gate.approve_plan(s, plan.plan_id, "Duty Officer")
    monitor.register_plan(s, plan.plan_id)
    monitor.start_in_force(s, plan.plan_id, "Duty Officer")
    _backdate_in_force(s, plan.plan_id, NOW - timedelta(days=8))

    monkeypatch.setattr(pipeline, "run_live", _fake_run_live(False))

    def fake_range(settings, start, end):
        # baseline windows end before the episode (Nov 27); the period
        # window is in December and cleaner (measures had an effect)
        base = 200.0 if end < date(2026, 11, 27) else 170.0
        return _window_series(start, end, base)

    monkeypatch.setattr(pipeline, "_fetch_range", fake_range)
    summary = watch.run_watch_cycle(s, now=NOW)
    assert len(summary["measurements"]) == 1
    m = summary["measurements"][0]
    assert m["plan_id"] == plan.plan_id and m["claim_scope"] == "aggregate_only"
    rec = monitor.load_record(s, plan.plan_id)
    assert rec.state.value == "measured"
    assert rec.verdict is None  # the cycle measured; it did NOT verdict
    assert "watch_measurement_recorded" in _events(s)


def test_cycle_defers_measurement_when_data_is_insufficient(tmp_path, monkeypatch):
    s = _settings(tmp_path)
    plan = draft_plan(_episode(), _attribution(), s, evidence_pack_ref="run")
    gate.submit_for_approval(s, plan.plan_id)
    gate.approve_plan(s, plan.plan_id, "Duty Officer")
    monitor.register_plan(s, plan.plan_id)
    monitor.start_in_force(s, plan.plan_id, "Duty Officer")
    _backdate_in_force(s, plan.plan_id, NOW - timedelta(days=8))
    monkeypatch.setattr(pipeline, "run_live", _fake_run_live(False))

    def thin_range(settings, start, end):
        return _window_series(start, start, 200.0)  # 1 day: below the fit floor

    monkeypatch.setattr(pipeline, "_fetch_range", thin_range)
    summary = watch.run_watch_cycle(s, now=NOW)
    assert summary["measurements"] == []
    assert len(summary["measurements_deferred"]) == 1
    rec = monitor.load_record(s, plan.plan_id)
    assert rec.state.value == "in_force"  # left for a later cycle
    assert "watch_measurement_deferred" in _events(s)
