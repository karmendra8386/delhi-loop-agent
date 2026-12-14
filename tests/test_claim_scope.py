"""Claim discipline (v2, reviewer item 8): a deweathered comparison is
an AGGREGATE city-wide change and says so in its own fields; a verdict
record states whether it rests on the aggregate alone or on attached
measure-linked evidence. An aggregate delta is never upgraded, in
code, into proof that an individual measure worked.
"""

from __future__ import annotations

import math
from datetime import datetime, timedelta, timezone
from pathlib import Path

from delhi_loop_agent import gate, monitor
from delhi_loop_agent.config import Settings
from delhi_loop_agent.deweather import compare_period, fit_baseline
from delhi_loop_agent.plan import draft_plan
from delhi_loop_agent.schemas import (
    AttributionResult,
    Cause,
    CauseHypothesis,
    DeweatherComparison,
    Episode,
    HourlyAirSeries,
    HourlyWeatherSeries,
)

START = datetime(2026, 11, 27, 23, 0, tzinfo=timezone.utc)


def _settings(tmp_path: Path) -> Settings:
    return Settings(data_dir=tmp_path / "data", audit_dir=tmp_path / "audit",
                    halt_file=tmp_path / "HALT")


def _series(days: int, base_pm: float, start: datetime):
    """Deterministic weather-driven series: PM falls as wind rises, so
    the OLS fit has something real to learn."""
    times = [start + timedelta(hours=i) for i in range(days * 24)]
    wind = [5.0 + 4.0 * math.sin(i / 9.0) for i in range(days * 24)]
    wx = HourlyWeatherSeries(
        city="Delhi", times=times,
        temperature_c=[20.0] * len(times), wind_speed_kmh=wind,
        wind_direction_deg=[300.0] * len(times),
        boundary_layer_height_m=[500.0] * len(times),
        source="open-meteo")
    air = HourlyAirSeries(
        city="Delhi", times=times,
        pm2_5_ugm3=[base_pm - 6.0 * w for w in wind],
        source="open-meteo-cams")
    return air, wx


def test_compare_period_states_aggregate_scope():
    b_air, b_wx = _series(10, 260.0, datetime(2026, 10, 1))
    model = fit_baseline(b_air, b_wx)
    p_air, p_wx = _series(5, 230.0, datetime(2026, 11, 10))  # emissions lower
    c = compare_period(model, p_air, p_wx)
    assert c.claim_scope == "aggregate_only"
    assert c.measure_attribution == "not_established"
    assert c.deweathered_delta_pm2_5 < -20  # the real shift is recovered
    assert "Aggregate PM2.5" in c.aggregate_change_statement
    assert "not, by itself, evidence that any individual measure worked" \
        in c.aggregate_change_statement
    assert "NOT evidence that any individual measure" in c.measure_attribution_note


def _measured_plan(s: Settings) -> str:
    episode = Episode(
        episode_id="DEL-TEST", detected_at=START, cpcb_aqi_24h=345.7,
        aqi_band="Very Poor", grap_stage=2, persistence_hours=68,
        rate_of_rise_aqi_per_6h=15.5, peak_pm2_5_ugm3=261.7,
        current_pm2_5_ugm3=221.2)
    attribution = AttributionResult(
        episode_id="DEL-TEST",
        hypotheses=[CauseHypothesis(cause=Cause.TRAFFIC, rank=1, score=0.96)],
        margin_note="traffic leads")
    plan = draft_plan(episode, attribution, s, evidence_pack_ref="run")
    gate.submit_for_approval(s, plan.plan_id)
    gate.approve_plan(s, plan.plan_id, "Duty Officer")
    monitor.register_plan(s, plan.plan_id)
    monitor.start_in_force(s, plan.plan_id, "Duty Officer")
    comparison = DeweatherComparison(
        baseline_window={"start": "2026-10-01", "end": "2026-10-31"},
        period_window={"start": "2026-11-10", "end": "2026-11-20"},
        n_baseline_hours=744, n_period_hours=264,
        baseline_observed_mean_pm2_5=180.0, period_observed_mean_pm2_5=150.0,
        baseline_predicted_mean_pm2_5=175.0, period_predicted_mean_pm2_5=185.0,
        weather_effect_pm2_5=10.0, raw_delta_pm2_5=-30.0,
        deweathered_delta_pm2_5=-40.0, deweathered_period_mean_pm2_5=140.0,
        model_r_squared=0.62)
    monitor.record_measurement(s, plan.plan_id, comparison)
    return plan.plan_id


def test_verdict_without_measure_evidence_records_aggregate_only(tmp_path):
    s = _settings(tmp_path)
    plan_id = _measured_plan(s)
    rec = monitor.record_verdict(s, plan_id, "kept", "Duty Officer",
                                 "aggregate improvement held")
    assert rec.evidence_scope == "aggregate_only"
    assert rec.measure_evidence == []
    # and the stored comparison itself refuses the stronger claim
    assert rec.comparison.measure_attribution == "not_established"


def test_verdict_with_measure_evidence_records_the_wider_scope(tmp_path):
    s = _settings(tmp_path)
    plan_id = _measured_plan(s)
    rec = monitor.record_verdict(
        s, plan_id, "kept", "Duty Officer", "corridor readings confirm",
        measure_evidence=[
            "Wazirpur station night-mean PM2.5 fell 38% in the patrol "
            "window while peer stations were flat",
        ])
    assert rec.evidence_scope == "aggregate_plus_measure_linked"
    assert len(rec.measure_evidence) == 1
