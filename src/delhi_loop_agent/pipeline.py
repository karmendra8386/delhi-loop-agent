"""Pipeline: fetch -> detect -> attribute, for live data or a replay window.

Live mode pulls the recent hourly CAMS + weather series for all five NCR
cities. Replay mode pulls an explicit historical date range through the
same adapters (Open-Meteo air-quality history + weather archive) and runs
the identical detector + attribution code — no simulated data anywhere.

Outputs (episode + attribution JSON) are persisted under data/runs/ and
recorded in the audit trail.
"""

from __future__ import annotations

import json
from datetime import date, datetime, timezone
from pathlib import Path

from .adapters.base import MissingKeyError
from .adapters.firms import FirmsAdapter
from .adapters.openaq import OpenAQAdapter
from .adapters.openmeteo_air import OpenMeteoAirAdapter
from .adapters.openmeteo_weather import OpenMeteoWeatherAdapter
from .attribution import attribute_episode
from .audit import AuditTrail
from .config import Settings
from .detector import detect_latest, scan_episodes
from .feed_validation import (
    SeriesValidation,
    sanitise_air_series,
    sanitise_weather_series,
    utcnow,
)
from pydantic import BaseModel, ConfigDict

from .schemas import NCR_CITIES, AttributionResult, Episode


class RunFileEnvelope(BaseModel):
    """The run-file contract: exactly what run_live / run_replay persist.

    Validating the envelope as one model (instead of indexing into the
    raw dict) means a well-formed JSON document with the wrong shape is
    refused with a typed pydantic.ValidationError naming the missing or
    invalid fields — never a bare KeyError. Extra keys (mode, run_file,
    window, …) are part of the persisted record and are ignored here.
    """

    model_config = ConfigDict(extra="ignore")

    episode: Episode
    attribution: AttributionResult


def _sanitise_fetched(air: dict, wx: dict) -> list[SeriesValidation]:
    """Run every fetched series through feed validation/sanitisation
    IN PLACE (dict values replaced by their sanitised copies) and
    return the validation records — the run's provenance for feed
    integrity (gaps flagged, unusable values nulled, never hidden)."""
    now = utcnow()
    validations: list[SeriesValidation] = []
    for city, series in air.items():
        air[city], v = sanitise_air_series(series, now=now)
        validations.append(v)
    for city, series in wx.items():
        wx[city], v = sanitise_weather_series(series, now=now)
        validations.append(v)
    return validations


def _fetch_live(settings: Settings):
    """Live fetch -> (air, wx, validations). Every series is sanitised
    before use; the validation records travel with the run file."""
    air_ad = OpenMeteoAirAdapter(settings.data_dir)
    wx_ad = OpenMeteoWeatherAdapter(settings.data_dir)
    air = {c.name: air_ad.fetch_hourly(c) for c in NCR_CITIES}
    wx = {c.name: wx_ad.fetch_hourly(c) for c in NCR_CITIES}
    validations = _sanitise_fetched(air, wx)
    return air, wx, validations


def _fetch_range(settings: Settings, start: date, end: date):
    """Range fetch -> (air, wx, validations), sanitised like live."""
    air_ad = OpenMeteoAirAdapter(settings.data_dir)
    wx_ad = OpenMeteoWeatherAdapter(settings.data_dir)
    air = {c.name: air_ad.fetch_range(c, start, end) for c in NCR_CITIES}
    wx = {c.name: wx_ad.fetch_archive(c, start, end) for c in NCR_CITIES}
    validations = _sanitise_fetched(air, wx)
    return air, wx, validations


def _fetch_fires(settings: Settings):
    try:
        return FirmsAdapter(settings).fetch_fire_counts(days=1)
    except MissingKeyError:
        return None  # the fires check reports NO_DATA — never a guess


def _fetch_stations(settings: Settings):
    """OpenAQ station series for the live run.

    Returns (series_or_None, error_or_None, validations):
      * (None, None, [])  — key not configured; checks keep CAMS-only text.
      * (list, None, [...])  — fetch ran (possibly empty: no live stations).
      * ([], "…", [])     — fetch failed; the failure is surfaced in the
        waste-burning limitation and the audit trail, never hidden, and
        never allowed to kill a run the keyless feeds can complete.
    Fetched station series are sanitised like every other feed.
    """
    delhi = NCR_CITIES[0]
    try:
        fetched = OpenAQAdapter(settings).fetch_station_series(
            delhi.latitude, delhi.longitude)
    except MissingKeyError:
        return None, None, []
    except Exception as exc:  # noqa: BLE001 — reported, not swallowed
        return [], f"{type(exc).__name__}: {exc}"[:200], []
    now = utcnow()
    series, validations = [], []
    for s in fetched:
        clean, v = sanitise_air_series(s, now=now)
        series.append(clean)
        validations.append(v)
    return series, None, validations


def _persist_run(settings: Settings, kind: str, payload: dict) -> Path:
    out_dir = Path(settings.data_dir) / "runs"
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    path = out_dir / f"{stamp}_{kind}.json"
    path.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    return path


def _validation_payload(validations: list[SeriesValidation]) -> list[dict]:
    return [v.model_dump(mode="json") for v in validations]


def _record_validation(audit: AuditTrail, validations: list[SeriesValidation]) -> None:
    with_issues = [v for v in validations if v.issues]
    audit.record("feed_validation", {
        "series_checked": len(validations),
        "series_with_issues": len(with_issues),
        "issues": {f"{v.feed}/{v.subject}": v.issues for v in with_issues},
    })


def run_live(settings: Settings) -> dict:
    air, wx, validations = _fetch_live(settings)
    fires = _fetch_fires(settings)
    stations, station_error, station_validations = _fetch_stations(settings)
    validations = validations + station_validations
    episode = detect_latest(air["Delhi"])
    audit = AuditTrail(Path(settings.audit_dir) / "audit.jsonl")
    _record_validation(audit, validations)
    out: dict = {"mode": "live", "episode": None, "attribution": None,
                 "feed_validation": _validation_payload(validations)}
    if episode is None:
        audit.record("detection_none", {"mode": "live"})
        out["note"] = "No episode at the current tail of the series."
        out["run_file"] = str(_persist_run(settings, "live", out))
        return out
    attribution = attribute_episode(episode, air, wx, fires,
                                    stations=stations,
                                    station_fetch_error=station_error)
    if station_error:
        audit.record("station_fetch_failed", {"error": station_error})
    if stations:
        # The evidence note must reflect what this run actually consumed:
        # detection stays on the CAMS grid, attribution additionally used
        # OpenAQ station series (waste-burning + industry checks).
        episode.evidence["stations_used"] = len(stations)
        episode.evidence["note"] = (
            "CAMS modelled grid values for detection; attribution also "
            f"consumed hourly series from {len(stations)} OpenAQ "
            "CPCB/DPCC stations (waste-burning and industry checks).")
        for s in stations:
            if s.raw_ref and s.raw_ref not in episode.raw_refs:
                episode.raw_refs.append(s.raw_ref)
    audit.record("episode_detected", episode.model_dump(mode="json"))
    audit.record("attribution_completed", {
        "episode_id": episode.episode_id,
        "top": attribution.hypotheses[0].cause.value if attribution.hypotheses else None,
        "separable": attribution.top_two_separable,
    })
    out["episode"] = episode.model_dump(mode="json")
    out["attribution"] = attribution.model_dump(mode="json")
    out["run_file"] = str(_persist_run(settings, "live", out))
    return out


def run_replay(settings: Settings, start: date, end: date) -> dict:
    air, wx, validations = _fetch_range(settings, start, end)
    episodes: list[Episode] = scan_episodes(air["Delhi"])
    audit = AuditTrail(Path(settings.audit_dir) / "audit.jsonl")
    _record_validation(audit, validations)
    audit.record("replay_scanned", {
        "start": start.isoformat(), "end": end.isoformat(),
        "episodes": len(episodes),
    })
    out: dict = {
        "mode": "replay",
        "window": {"start": start.isoformat(), "end": end.isoformat()},
        "episodes_found": len(episodes),
        "episodes": [e.model_dump(mode="json") for e in episodes],
        "feed_validation": _validation_payload(validations),
    }
    if episodes:
        peak = max(episodes, key=lambda e: e.cpcb_aqi_24h)
        attribution = attribute_episode(peak, air, wx, None)
        out["peak_episode_attribution"] = attribution.model_dump(mode="json")
        audit.record("replay_peak_attributed", {"episode_id": peak.episode_id})
    out["run_file"] = str(_persist_run(settings, "replay", out))
    return out


def run_plan(settings: Settings, run_file: str) -> dict:
    """Draft a strategic plan from a persisted run (episode + attribution)
    and submit it for approval. The plan is left PENDING_APPROVAL —
    approval is a human act performed through the gate's CLI commands,
    never by this pipeline."""
    from .gate import submit_for_approval
    from .narrative import polish_plan_narrative
    from .plan import draft_plan, save_plan

    payload = json.loads(Path(run_file).read_text(encoding="utf-8"))
    envelope = RunFileEnvelope.model_validate(payload)
    episode = envelope.episode
    attribution = envelope.attribution
    audit = AuditTrail(Path(settings.audit_dir) / "audit.jsonl")
    plan = draft_plan(episode, attribution, settings, evidence_pack_ref=run_file)
    audit.record("plan_drafted", {
        "plan_id": plan.plan_id,
        "episode_id": plan.episode_id,
        "plan_hash": plan.plan_hash,
        "recommended_grap_stage": plan.recommended_grap_stage,
        "horizon_a_steps": len(plan.horizon_a),
        "horizon_b_steps": len(plan.horizon_b),
    })
    plan = polish_plan_narrative(plan, settings, audit)
    if plan.narrative:
        save_plan(settings, plan)  # narrative is outside the plan hash
    plan = submit_for_approval(settings, plan.plan_id)
    return {
        "plan_id": plan.plan_id,
        "status": plan.status.value,
        "plan_hash": plan.plan_hash,
        "episode_id": plan.episode_id,
        "recommended_grap_stage": plan.recommended_grap_stage,
        "horizon_a": [
            {"sequence": m.sequence, "action": m.action, "owner": m.owner,
             "cause": m.cause.value if m.cause else None}
            for m in plan.horizon_a
        ],
        "horizon_b_count": len(plan.horizon_b),
        "amplifier_response_count": len(plan.amplifier_response),
        "ceiling_statement": plan.ceiling_statement,
    }


def format_report(out: dict) -> str:
    """Plain-language report of a live run, for the console / demo."""
    lines: list[str] = []
    ep = out.get("episode")
    if ep is None:
        return out.get("note", "No episode detected.")
    lines.append(f"EPISODE {ep['episode_id']} — {ep['city_cluster']}")
    lines.append(
        f"CPCB AQI (24-h rolling): {ep['cpcb_aqi_24h']} ({ep['aqi_band']}), "
        f"GRAP stage {ep['grap_stage']}, persistence {ep['persistence_hours']} h, "
        f"rate of rise {ep['rate_of_rise_aqi_per_6h']} AQI/6h, "
        f"PM2.5 now {ep['current_pm2_5_ugm3']} µg/m³, peak {ep['peak_pm2_5_ugm3']} µg/m³")
    at = out.get("attribution") or {}
    amp = at.get("amplifier") or {}
    if amp:
        lines.append(f"\nWEATHER AMPLIFIER (not a cause) — severity {amp.get('severity')}")
        for f in amp.get("factors", []):
            lines.append(f"  · {f}")
    lines.append("\nSIGNAL CHECKS")
    for r in at.get("signal_results", []):
        lines.append(f"  [{r['status']}] {r['cause']} ({r['check']}): {r['finding']}")
        if r.get("limitation"):
            lines.append(f"      limitation: {r['limitation']}")
    lines.append("\nRANKED HYPOTHESES (signals decide; priors inform)")
    for h in at.get("hypotheses", []):
        lines.append(f"  #{h['rank']} {h['cause']} — score {h['score']}")
        for e in h.get("evidence", []):
            lines.append(f"      evidence: {e['finding']}")
        for c in h.get("counter_evidence", []):
            lines.append(f"      counter: {c}")
    lines.append(f"\nMARGIN: {at.get('margin_note')}")
    return "\n".join(lines)
