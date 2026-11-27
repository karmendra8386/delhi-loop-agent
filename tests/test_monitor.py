"""Phase 5 tests: impact monitor lifecycle + episode accounting.

Properties under test:
  * only an APPROVED plan enters monitoring;
  * the lifecycle cannot skip states, and a verdict is refused unless
    the record is MEASURED — approval alone never promotes a measure;
  * MEASURED requires a stored deweathered comparison carrying its
    window reference;
  * every transition is kill-switch-checked (a halted attempt is
    recorded NOT_EXECUTED) and audit-recorded;
  * per-measure statuses on the plan move with the monitor record;
  * episode accounting reports duration / episode-days / peak, and a
    deweathered expectation when a model is supplied.
"""

from __future__ import annotations

import json
import math
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from delhi_loop_agent import gate, monitor
from delhi_loop_agent.audit import AuditTrail
from delhi_loop_agent.config import Settings
from delhi_loop_agent.deweather import fit_baseline
from delhi_loop_agent.kill_switch import HaltedError
from delhi_loop_agent.plan import draft_plan, load_plan
from delhi_loop_agent.schemas import (
    AmplifierAssessment,
    AttributionResult,
    Cause,
    CauseHypothesis,
    CheckStatus,
    DeweatherComparison,
    Episode,
    EvidenceItem,
    HourlyAirSeries,
    HourlyWeatherSeries,
    MeasureStatus,
    SignalResult,
)

START = datetime(2026, 11, 27, 23, 0, tzinfo=timezone.utc)


def settings(tmp_path: Path) -> Settings:
    return Settings(
        data_dir=tmp_path / "data",
        audit_dir=tmp_path / "audit",
        halt_file=tmp_path / "HALT",
    )


def _episode() -> Episode:
    return Episode(
        episode_id="DEL-TEST", detected_at=START, cpcb_aqi_24h=345.7,
        aqi_band="Very Poor", grap_stage=2, persistence_hours=68,
        rate_of_rise_aqi_per_6h=15.5, peak_pm2_5_ugm3=261.7,
        current_pm2_5_ugm3=221.2, evidence={"source": "open-meteo-cams"},
    )


def _attribution() -> AttributionResult:
    def hyp(cause: Cause, rank: int, score: float) -> CauseHypothesis:
        return CauseHypothesis(
            cause=cause, rank=rank, score=score,
            evidence=[EvidenceItem(cause=cause, signal="test-check",
                                   finding=f"{cause.value} signal fired",
                                   strength=0.8)],
        )

    return AttributionResult(
        episode_id="DEL-TEST",
        hypotheses=[hyp(Cause.TRAFFIC, 1, 0.958), hyp(Cause.INDUSTRY, 2, 0.623),
                    hyp(Cause.REGIONAL_INFLOW, 3, 0.247)],
        margin_note="traffic leads industry by 0.34.",
        top_two_separable=True,
        signal_results=[
            SignalResult(cause=Cause.STUBBLE_BURNING, check="firms-fire-counts",
                         status=CheckStatus.NO_DATA, finding="not assessed",
                         limitation="Requires FIRMS_MAP_KEY"),
        ],
        amplifier=AmplifierAssessment(severity=0.98, factors=["Boundary layer is only 10 m."]),
    )


def _approved_plan(s: Settings) -> str:
    plan = draft_plan(_episode(), _attribution(), s, evidence_pack_ref="test-run")
    gate.submit_for_approval(s, plan.plan_id)
    gate.approve_plan(s, plan.plan_id, "Duty Officer")
    return plan.plan_id


def _comparison(with_windows: bool = True) -> DeweatherComparison:
    return DeweatherComparison(
        baseline_window={"start": "2026-10-01T00:00:00+00:00",
                         "end": "2026-10-31T23:00:00+00:00"} if with_windows else {},
        period_window={"start": "2026-11-10T00:00:00+00:00",
                       "end": "2026-11-20T23:00:00+00:00"} if with_windows else {},
        n_baseline_hours=744, n_period_hours=264,
        baseline_observed_mean_pm2_5=180.0, period_observed_mean_pm2_5=150.0,
        baseline_predicted_mean_pm2_5=175.0, period_predicted_mean_pm2_5=185.0,
        weather_effect_pm2_5=10.0, raw_delta_pm2_5=-30.0,
        deweathered_delta_pm2_5=-40.0, deweathered_period_mean_pm2_5=140.0,
        model_r_squared=0.62, features_used=["intercept", "wind_speed_kmh"],
    )


def _audit_events(s: Settings) -> list[str]:
    path = Path(s.audit_dir) / "audit.jsonl"
    return [json.loads(line)["event"] for line in path.read_text().splitlines() if line.strip()]


# ---------------------------------------------------------------- lifecycle


def test_only_an_approved_plan_enters_monitoring(tmp_path):
    s = settings(tmp_path)
    plan = draft_plan(_episode(), _attribution(), s, evidence_pack_ref="test-run")
    with pytest.raises(monitor.MonitorError, match="only an APPROVED plan"):
        monitor.register_plan(s, plan.plan_id)


def test_verdict_refused_until_measured(tmp_path):
    s = settings(tmp_path)
    plan_id = _approved_plan(s)
    monitor.register_plan(s, plan_id)
    with pytest.raises(monitor.MonitorError, match="Approval alone never promotes"):
        monitor.record_verdict(s, plan_id, "kept", "Duty Officer", "looked fine")
    monitor.start_in_force(s, plan_id, "Duty Officer")
    with pytest.raises(monitor.MonitorError, match="Approval alone never promotes"):
        monitor.record_verdict(s, plan_id, "kept", "Duty Officer", "still too early")


def test_measured_requires_the_window_reference(tmp_path):
    s = settings(tmp_path)
    plan_id = _approved_plan(s)
    monitor.register_plan(s, plan_id)
    monitor.start_in_force(s, plan_id, "Duty Officer")
    with pytest.raises(monitor.MonitorError, match="window"):
        monitor.record_measurement(s, plan_id, _comparison(with_windows=False))


def test_full_lifecycle_moves_measures_and_writes_audit(tmp_path):
    s = settings(tmp_path)
    plan_id = _approved_plan(s)
    rec = monitor.register_plan(s, plan_id)
    assert rec.state.value == "approved"

    rec = monitor.start_in_force(s, plan_id, "Duty Officer")
    assert rec.state.value == "in_force"
    plan = load_plan(s, plan_id)
    assert {m.status for m in plan.horizon_a} == {MeasureStatus.IN_FORCE}

    rec = monitor.record_measurement(s, plan_id, _comparison())
    assert rec.state.value == "measured"
    assert rec.comparison is not None
    assert rec.comparison.deweathered_delta_pm2_5 == -40.0

    rec = monitor.record_verdict(s, plan_id, "kept", "Duty Officer",
                                 "Deweathered delta -40 µg/m³ over the window.")
    assert rec.state.value == "kept"
    plan = load_plan(s, plan_id)
    assert {m.status for m in plan.horizon_a} == {MeasureStatus.KEPT}

    events = _audit_events(s)
    for expected in ("monitor_registered", "monitor_in_force",
                     "monitor_measured", "monitor_verdict"):
        assert expected in events, events
    assert AuditTrail.verify(Path(s.audit_dir) / "audit.jsonl")


def test_no_state_skipping_and_no_double_verdict(tmp_path):
    s = settings(tmp_path)
    plan_id = _approved_plan(s)
    monitor.register_plan(s, plan_id)
    with pytest.raises(monitor.MonitorError):
        monitor.record_measurement(s, plan_id, _comparison())  # skips IN_FORCE
    monitor.start_in_force(s, plan_id, "Duty Officer")
    monitor.record_measurement(s, plan_id, _comparison())
    monitor.record_verdict(s, plan_id, "dropped", "Duty Officer", "No measured effect.")
    with pytest.raises(monitor.MonitorError):
        monitor.record_verdict(s, plan_id, "kept", "Duty Officer", "changed my mind")


def test_kill_switch_blocks_a_transition_and_records_not_executed(tmp_path):
    s = settings(tmp_path)
    plan_id = _approved_plan(s)
    monitor.register_plan(s, plan_id)
    Path(s.halt_file).write_text("halt", encoding="utf-8")
    with pytest.raises(HaltedError):
        monitor.start_in_force(s, plan_id, "Duty Officer")
    assert "step_not_executed" in _audit_events(s)
    rec = monitor.load_record(s, plan_id)
    assert rec.state.value == "approved"  # nothing moved


# ---------------------------------------------------------- episode accounting


def _episode_series():
    """10 days hourly: clean, then a 3-day PM2.5 plateau at 300, then clean.
    PM2.5 also carries a small wind-driven wiggle so a weather model fits."""
    start = datetime(2026, 11, 1, tzinfo=timezone.utc)
    times, pm25, pm10 = [], [], []
    temp, wind, wdir, blh = [], [], [], []
    for h in range(10 * 24):
        w = 9.0 + 3.0 * math.sin(h / 24.0 * 2 * math.pi)
        base = 55.0 - 2.0 * w
        if 4 * 24 <= h < 7 * 24:
            base += 265.0
        times.append(start + timedelta(hours=h))
        pm25.append(round(base, 2))
        pm10.append(round(base * 1.6, 2))
        temp.append(20.0 + 3.0 * math.sin(h / 24.0 * 2 * math.pi))
        wind.append(w)
        wdir.append((h * 10) % 360)
        blh.append(800.0 + 200.0 * math.sin(h / 24.0 * 2 * math.pi + 1.0))
    air = HourlyAirSeries(city="Delhi", times=times, pm2_5_ugm3=pm25, pm10_ugm3=pm10)
    wx = HourlyWeatherSeries(city="Delhi", times=times, temperature_c=temp,
                             wind_speed_kmh=wind, wind_direction_deg=wdir,
                             boundary_layer_height_m=blh)
    return air, wx, start


def test_episode_accounting_reports_duration_and_peak():
    air, wx, _ = _episode_series()
    accounts = monitor.account_episodes(air)
    assert len(accounts) == 1
    a = accounts[0]
    assert a.peak_pm2_5_ugm3 > 250
    assert a.duration_hours >= 48
    assert a.episode_days == round(a.duration_hours / 24.0, 2)
    assert a.expected_duration_hours is None  # no model supplied


def test_episode_accounting_with_deweathered_expectation():
    air, wx, start = _episode_series()
    clean_air = air.model_copy(update={
        "times": air.times[: 4 * 24],
        "pm2_5_ugm3": air.pm2_5_ugm3[: 4 * 24],
        "pm10_ugm3": air.pm10_ugm3[: 4 * 24],
    })
    clean_wx = wx.model_copy(update={
        "times": wx.times[: 4 * 24],
        "temperature_c": wx.temperature_c[: 4 * 24],
        "wind_speed_kmh": wx.wind_speed_kmh[: 4 * 24],
        "wind_direction_deg": wx.wind_direction_deg[: 4 * 24],
        "boundary_layer_height_m": wx.boundary_layer_height_m[: 4 * 24],
    })
    model = fit_baseline(clean_air, clean_wx)
    accounts = monitor.account_episodes(air, wx, model)
    assert len(accounts) == 1
    a = accounts[0]
    assert a.expected_duration_hours is not None
    assert a.expected_duration_hours >= 0
    assert a.duration_vs_expected_hours is not None
