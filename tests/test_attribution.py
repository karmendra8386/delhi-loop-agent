"""Attribution tests: honesty properties of the ranking.

  * weather is an amplifier, never a ranked cause
  * inseparable top two -> the output says so, explicitly
  * no_data checks never guess: strength 0, cause excluded from ranking,
    high-prior gaps named as open caveats
"""

from datetime import datetime, timedelta

from delhi_loop_agent import signals
from delhi_loop_agent.attribution import attribute_episode, rank_hypotheses
from delhi_loop_agent.schemas import (
    Cause,
    CheckStatus,
    Episode,
    HourlyAirSeries,
    HourlyWeatherSeries,
    SignalResult,
)

START = datetime(2026, 11, 24)  # UTC-naive, as the CAMS adapter returns


def air_series(pm25=200.0, pm10=210.0, no2_rush=False, days=4) -> HourlyAirSeries:
    n = days * 24
    times = [START + timedelta(hours=i) for i in range(n)]
    no2 = []
    for t in times:
        ist_h = (t + timedelta(hours=5, minutes=30)).hour
        if no2_rush and ist_h in (8, 9, 18, 19, 20):
            no2.append(80.0)
        elif no2_rush and ist_h in (12, 13, 14):
            no2.append(15.0)
        else:
            no2.append(30.0)
    return HourlyAirSeries(
        city="Delhi", times=times,
        pm2_5_ugm3=[pm25] * n, pm10_ugm3=[pm10] * n,
        no2_ugm3=no2, so2_ugm3=[10.0] * n, dust_ugm3=[2.0] * n,
        raw_ref="test-fixture",
    )


def wx_series(blh=800.0, wind=10.0, days=4) -> HourlyWeatherSeries:
    n = days * 24
    times = [START + timedelta(hours=i) for i in range(n)]
    return HourlyWeatherSeries(
        city="Delhi", times=times,
        temperature_c=[18.0] * n, wind_speed_kmh=[wind] * n,
        wind_direction_deg=[270.0] * n, boundary_layer_height_m=[blh] * n,
        raw_ref="test-fixture",
    )


def episode() -> Episode:
    return Episode(
        episode_id="DEL-TEST", detected_at=START + timedelta(days=3),
        cpcb_aqi_24h=340.0, aqi_band="Very Poor", grap_stage=2,
        persistence_hours=48, rate_of_rise_aqi_per_6h=10.0,
        peak_pm2_5_ugm3=220.0, current_pm2_5_ugm3=200.0,
    )


def five_cities(air: HourlyAirSeries) -> dict[str, HourlyAirSeries]:
    out = {"Delhi": air}
    for name in ("Gurugram", "Noida", "Ghaziabad", "Faridabad"):
        out[name] = air.model_copy(update={"city": name})
    return out


def test_amplifier_is_never_a_cause():
    # Filthy air, extreme trapping weather. Weather must appear ONLY as an
    # amplifier — there is no weather cause in the ranking.
    air = air_series()
    wx = wx_series(blh=10.0, wind=0.0)
    result = attribute_episode(episode(), five_cities(air), {"Delhi": wx}, None)
    causes = {h.cause for h in result.hypotheses}
    assert causes <= set(Cause)  # enum membership only — no weather entry exists
    assert result.amplifier is not None
    assert result.amplifier.severity > 0.9
    assert any("Boundary layer" in f for f in result.weather_amplifiers)
    # And clean air + trapping weather still yields no 'weather cause':
    clean = attribute_episode(episode(), five_cities(air_series(pm25=25.0, pm10=30.0)),
                              {"Delhi": wx}, None)
    assert all(h.cause in set(Cause) for h in clean.hypotheses)


def test_traffic_signature_supported():
    r = signals.check_traffic(air_series(no2_rush=True))
    assert r.status is CheckStatus.SUPPORTED
    assert r.strength > 0.5
    flat = signals.check_traffic(air_series(no2_rush=False))
    assert flat.status is CheckStatus.NOT_SUPPORTED


def test_dust_rejected_when_fine_particles_dominate():
    r = signals.check_dust(air_series(pm25=260.0, pm10=262.0))
    assert r.status is CheckStatus.NOT_SUPPORTED


def test_fires_no_data_without_key():
    r = signals.check_fires(None, wx_series())
    assert r.status is CheckStatus.NO_DATA
    assert r.strength == 0.0
    assert "FIRMS_MAP_KEY" in (r.limitation or "")


def test_waste_burning_honest_no_data_on_grid():
    r = signals.check_waste_burning(air_series())
    assert r.status is CheckStatus.NO_DATA
    assert "OpenAQ" in (r.limitation or "")


def test_no_data_cause_excluded_but_flagged():
    # Stubble (winter prior 0.55) is NO_DATA: it must not be ranked, and the
    # margin note must name it as an open caveat.
    result = attribute_episode(episode(), five_cities(air_series(no2_rush=True)),
                               {"Delhi": wx_series()}, None)
    assert Cause.STUBBLE_BURNING not in {h.cause for h in result.hypotheses}
    assert "stubble burning" in result.margin_note
    assert "could not be assessed" in result.margin_note


def test_inseparable_top_two_says_so():
    when = START + timedelta(days=3)  # winter priors
    results = [
        SignalResult(cause=Cause.TRAFFIC, check="c1", status=CheckStatus.SUPPORTED,
                     strength=0.80, finding="traffic evidence"),
        SignalResult(cause=Cause.INDUSTRY, check="c2", status=CheckStatus.SUPPORTED,
                     strength=0.79, finding="industry evidence"),
        SignalResult(cause=Cause.CONSTRUCTION_DUST, check="c3",
                     status=CheckStatus.NOT_SUPPORTED, strength=0.05,
                     finding="no dust"),
    ]
    result = rank_hypotheses(episode(), results, when)
    assert result.top_two_separable is False
    assert "CANNOT be separated" in result.margin_note


def test_clear_margin_separates():
    when = START + timedelta(days=3)
    results = [
        SignalResult(cause=Cause.TRAFFIC, check="c1", status=CheckStatus.SUPPORTED,
                     strength=0.95, finding="traffic evidence"),
        SignalResult(cause=Cause.INDUSTRY, check="c2", status=CheckStatus.SUPPORTED,
                     strength=0.30, finding="weak industry evidence"),
    ]
    result = rank_hypotheses(episode(), results, when)
    assert result.top_two_separable is True
    assert result.hypotheses[0].cause is Cause.TRAFFIC


def test_counter_evidence_attached():
    when = START + timedelta(days=3)
    results = [
        SignalResult(cause=Cause.CONSTRUCTION_DUST, check="c",
                     status=CheckStatus.NOT_SUPPORTED, strength=0.05,
                     finding="ratio 1.01 — fine particles dominate"),
    ]
    result = rank_hypotheses(episode(), results, when)
    dust = result.hypotheses[0]
    assert any("fine particles dominate" in c for c in dust.counter_evidence)
    assert any("TERI" in c or "Published" in c for c in dust.counter_evidence)
