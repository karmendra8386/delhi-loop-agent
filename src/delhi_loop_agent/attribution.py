"""Attribution engine: deterministic signal checks -> ranked hypotheses.

Rules (blueprint §2, priors.json):
  * score = 0.85 * signal_strength + 0.15 * seasonal_prior. Signals decide.
  * A NO_DATA cause is never ranked as if assessed; it is reported in the
    signal results and, when its seasonal prior is high, named in the
    margin note as an open caveat.
  * If the top two scores differ by less than SEPARATION_MARGIN, the
    output says so explicitly instead of crowning a winner.
  * Weather is assessed separately as an amplifier and can never appear
    in the ranking — there is no weather entry in the Cause enum at all.
"""

from __future__ import annotations

from datetime import datetime

from . import priors as priors_mod
from . import signals
from .schemas import (
    AttributionResult,
    Cause,
    CauseHypothesis,
    CheckStatus,
    Episode,
    EvidenceItem,
    FireSummary,
    HourlyAirSeries,
    HourlyWeatherSeries,
    NCR_CITIES,
    SignalResult,
)

SEPARATION_MARGIN = 0.10

CITY_COORDS = {c.name: (c.latitude, c.longitude) for c in NCR_CITIES}


def run_signal_checks(
    air_by_city: dict[str, HourlyAirSeries],
    weather_by_city: dict[str, HourlyWeatherSeries],
    fires: FireSummary | None,
    stations: list[HourlyAirSeries] | None = None,
    station_fetch_error: str | None = None,
) -> list[SignalResult]:
    delhi_air = air_by_city["Delhi"]
    delhi_wx = weather_by_city.get("Delhi")
    return [
        signals.check_fires(fires, delhi_wx),
        signals.check_traffic(delhi_air),
        signals.check_dust(delhi_air),
        signals.check_industry(delhi_air, stations),
        signals.check_waste_burning(delhi_air, stations, station_fetch_error),
        signals.check_heating(delhi_air, delhi_wx),
        signals.check_fireworks(air_by_city),
        signals.check_regional_inflow(air_by_city, delhi_wx, CITY_COORDS),
    ]


def rank_hypotheses(
    episode: Episode,
    results: list[SignalResult],
    when: datetime,
) -> AttributionResult:
    sig_w, prior_w = priors_mod.ranking_weights()
    scored: list[tuple[Cause, float, SignalResult, float, str]] = []
    no_data_high_prior: list[str] = []
    for r in results:
        prior, prior_note = priors_mod.prior_for(r.cause, when)
        if r.status is CheckStatus.NO_DATA:
            if prior >= 0.5:
                no_data_high_prior.append(
                    f"{r.cause.value.replace('_', ' ')} (seasonal prior "
                    f"{prior:.2f}) could not be assessed in this run — "
                    f"{r.limitation or 'feed unavailable'}")
            continue
        score = sig_w * r.strength + prior_w * prior
        scored.append((r.cause, score, r, prior, prior_note))

    scored.sort(key=lambda row: -row[1])
    hypotheses: list[CauseHypothesis] = []
    for i, (cause, score, r, prior, prior_note) in enumerate(scored):
        evidence: list[EvidenceItem] = []
        counter: list[str] = []
        if r.status is CheckStatus.SUPPORTED:
            evidence.append(EvidenceItem(
                cause=cause, signal=r.check, finding=r.finding,
                strength=r.strength, raw_refs=r.raw_refs))
            if r.limitation:
                counter.append(f"Feed limitation: {r.limitation}")
        else:  # NOT_SUPPORTED — the finding itself is counter-evidence
            counter.append(r.finding)
            if r.limitation:
                counter.append(f"Feed limitation: {r.limitation}")
        counter.append(f"Published seasonal prior ({prior:.2f}): {prior_note}")
        hypotheses.append(CauseHypothesis(
            cause=cause, rank=i + 1, score=round(score, 3),
            evidence=evidence, counter_evidence=counter))

    separable = True
    if len(scored) >= 2:
        margin = scored[0][1] - scored[1][1]
        top, second = scored[0][0].value.replace("_", " "), scored[1][0].value.replace("_", " ")
        if margin < SEPARATION_MARGIN:
            separable = False
            margin_note = (
                f"The top two hypotheses — {top} and {second} — CANNOT be "
                f"separated on current evidence (score margin {margin:.2f} < "
                f"{SEPARATION_MARGIN:.2f}). Treat them as joint drivers until "
                "a sharper feed (station-level data) is available.")
        else:
            margin_note = (
                f"{top} leads {second} by {margin:.2f} "
                f"(separation threshold {SEPARATION_MARGIN:.2f}).")
    elif scored:
        margin_note = "Only one cause could be assessed in this run."
    else:
        margin_note = "No cause could be assessed in this run."
    if no_data_high_prior:
        margin_note += " Open caveats: " + " ".join(no_data_high_prior)

    return AttributionResult(
        episode_id=episode.episode_id,
        hypotheses=hypotheses,
        margin_note=margin_note,
        top_two_separable=separable,
        signal_results=results,
    )


def attribute_episode(
    episode: Episode,
    air_by_city: dict[str, HourlyAirSeries],
    weather_by_city: dict[str, HourlyWeatherSeries],
    fires: FireSummary | None,
    stations: list[HourlyAirSeries] | None = None,
    station_fetch_error: str | None = None,
) -> AttributionResult:
    """Full attribution for one episode: checks + amplifier + ranking.

    `stations` carries OpenAQ station series when the live run fetched
    them (keyed runs); None keeps the CAMS-only behaviour.
    """
    results = run_signal_checks(air_by_city, weather_by_city, fires,
                                stations, station_fetch_error)
    result = rank_hypotheses(episode, results, episode.detected_at)
    amplifier = signals.assess_amplifier(weather_by_city.get("Delhi"))
    result.amplifier = amplifier
    result.weather_amplifiers = amplifier.factors
    return result
