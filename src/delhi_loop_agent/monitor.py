"""Impact monitor — the second half of the loop, where approval stops
and evidence starts.

Lifecycle (enforced here and nowhere else, the same discipline as the
approval gate):

    APPROVED -> IN_FORCE -> MEASURED -> KEPT | ADJUSTED | DROPPED

  * A plan enters monitoring only from the gate's APPROVED state.
  * MEASURED requires a stored DeweatherComparison carrying its window
    reference (baseline + period windows). No windows, no measurement.
  * A verdict (KEPT / ADJUSTED / DROPPED) is refused unless the record
    is MEASURED — **approval alone never promotes a measure**. This is
    his IDO learning-loop rule applied to air: proposed -> approved ->
    in force -> measured window -> only then kept/adjusted/dropped.
  * Every transition is kill-switch-checked immediately before it is
    written; a halted system records the step NOT_EXECUTED in the audit
    trail and refuses. Every accepted transition is audit-recorded.
  * Per-measure statuses on the plan move with the record, so the plan
    document and the monitor record can never quietly disagree.

Episode accounting (`account_episodes`) reports each detected episode's
duration, episode-days and peak, and — when a deweathering model is
supplied — how long the episode would have lasted under baseline-typical
weather (duration vs deweathered expectation).
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from .audit import AuditTrail
from .config import Settings
from .detector import (
    MIN_PERSISTENCE_HOURS,
    POOR_THRESHOLD,
    VERY_POOR_THRESHOLD,
    _persistence_ending_at,
    rolling_aqi_series,
    scan_episodes,
)
from .deweather import DeweatherModel, deweathered_series
from .kill_switch import HaltedError, is_halted
from .plan import load_plan, save_plan
from .schemas import (
    DeweatherComparison,
    EpisodeAccount,
    HourlyAirSeries,
    HourlyWeatherSeries,
    MeasureStatus,
    MonitorRecord,
    MonitorState,
    PlanStatus,
)


class MonitorError(RuntimeError):
    """Raised when the monitor refuses a transition."""


_VERDICTS = {
    "kept": MonitorState.KEPT,
    "adjusted": MonitorState.ADJUSTED,
    "dropped": MonitorState.DROPPED,
}

_ALLOWED: dict[MonitorState, set[MonitorState]] = {
    MonitorState.APPROVED: {MonitorState.IN_FORCE},
    MonitorState.IN_FORCE: {MonitorState.MEASURED},
    MonitorState.MEASURED: {MonitorState.KEPT, MonitorState.ADJUSTED, MonitorState.DROPPED},
    MonitorState.KEPT: set(),
    MonitorState.ADJUSTED: set(),
    MonitorState.DROPPED: set(),
}


def monitor_dir(settings: Settings) -> Path:
    d = Path(settings.data_dir) / "monitor"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _audit(settings: Settings) -> AuditTrail:
    return AuditTrail(Path(settings.audit_dir) / "audit.jsonl")


def _halt_guard(settings: Settings, plan_id: str, step: str) -> None:
    if is_halted(settings.halt_file):
        _audit(settings).record("step_not_executed", {
            "plan_id": plan_id,
            "step": step,
            "status": "NOT_EXECUTED",
            "reason": "kill switch engaged at monitor transition time",
        })
        raise HaltedError(f"Kill switch engaged — {step} for {plan_id} NOT EXECUTED")


def _check(record: MonitorRecord, to: MonitorState) -> None:
    if to not in _ALLOWED[record.state]:
        raise MonitorError(
            f"Plan {record.plan_id} monitoring is {record.state.value}; "
            f"cannot move to {to.value} (no state skipping; verdicts "
            "require MEASURED)."
        )


def _save(settings: Settings, record: MonitorRecord) -> Path:
    record.updated_at = datetime.now(timezone.utc)
    path = monitor_dir(settings) / f"{record.plan_id}.json"
    path.write_text(
        json.dumps(record.model_dump(mode="json"), indent=2, default=str),
        encoding="utf-8",
    )
    return path


def load_record(settings: Settings, plan_id: str) -> MonitorRecord:
    path = monitor_dir(settings) / f"{plan_id}.json"
    if not path.exists():
        raise FileNotFoundError(f"No monitor record for plan: {plan_id} ({path})")
    return MonitorRecord.model_validate_json(path.read_text(encoding="utf-8"))


def _set_measure_statuses(settings: Settings, plan_id: str, status: MeasureStatus) -> None:
    plan = load_plan(settings, plan_id)
    for measure in plan.horizon_a + plan.horizon_b + plan.amplifier_response:
        measure.status = status
    save_plan(settings, plan)


def register_plan(settings: Settings, plan_id: str) -> MonitorRecord:
    """Enter an APPROVED plan into monitoring (state APPROVED)."""
    plan = load_plan(settings, plan_id)
    if plan.status is not PlanStatus.APPROVED:
        raise MonitorError(
            f"Plan {plan_id} is {plan.status.value}; only an APPROVED plan "
            "enters impact monitoring."
        )
    path = monitor_dir(settings) / f"{plan_id}.json"
    if path.exists():
        raise MonitorError(f"Plan {plan_id} is already registered for monitoring.")
    _halt_guard(settings, plan_id, "monitor_register")
    now = datetime.now(timezone.utc)
    record = MonitorRecord(
        plan_id=plan.plan_id,
        episode_id=plan.episode_id,
        state=MonitorState.APPROVED,
        registered_at=now,
        updated_at=now,
    )
    _save(settings, record)
    _audit(settings).record("monitor_registered", {
        "plan_id": plan.plan_id, "episode_id": plan.episode_id,
    })
    return record


def start_in_force(settings: Settings, plan_id: str, by: str) -> MonitorRecord:
    """APPROVED -> IN_FORCE: the measures are now in force in the world."""
    if not by or not by.strip():
        raise ValueError("start requires --by <name> (who put the measures in force)")
    record = load_record(settings, plan_id)
    _check(record, MonitorState.IN_FORCE)
    _halt_guard(settings, plan_id, "monitor_start_in_force")
    record.state = MonitorState.IN_FORCE
    record.started_by = by.strip()
    _set_measure_statuses(settings, plan_id, MeasureStatus.IN_FORCE)
    _save(settings, record)
    _audit(settings).record("monitor_in_force", {
        "plan_id": plan_id, "by": record.started_by,
    })
    return record


def record_measurement(
    settings: Settings, plan_id: str, comparison: DeweatherComparison
) -> MonitorRecord:
    """IN_FORCE -> MEASURED, storing the deweathered comparison. The
    comparison must carry its window reference — a delta without the
    windows it came from is not evidence."""
    record = load_record(settings, plan_id)
    _check(record, MonitorState.MEASURED)
    for window_name in ("baseline_window", "period_window"):
        window = getattr(comparison, window_name) or {}
        if not window.get("start") or not window.get("end"):
            raise MonitorError(
                f"MEASURED requires a stored deweathered-comparison window "
                f"reference; the comparison is missing its {window_name}."
            )
    _halt_guard(settings, plan_id, "monitor_record_measurement")
    record.state = MonitorState.MEASURED
    record.comparison = comparison
    record.evidence_scope = comparison.claim_scope
    _set_measure_statuses(settings, plan_id, MeasureStatus.MEASURED)
    _save(settings, record)
    _audit(settings).record("monitor_measured", {
        "plan_id": plan_id,
        "baseline_window": comparison.baseline_window,
        "period_window": comparison.period_window,
        "raw_delta_pm2_5": comparison.raw_delta_pm2_5,
        "deweathered_delta_pm2_5": comparison.deweathered_delta_pm2_5,
        "weather_effect_pm2_5": comparison.weather_effect_pm2_5,
        "model_r_squared": comparison.model_r_squared,
        "claim_scope": comparison.claim_scope,
        "measure_attribution": comparison.measure_attribution,
    })
    return record


def record_verdict(
    settings: Settings, plan_id: str, verdict: str, by: str, reason: str,
    measure_evidence: list[str] | None = None,
) -> MonitorRecord:
    """MEASURED -> KEPT | ADJUSTED | DROPPED. Refused in any other state:
    approval alone never promotes a measure.

    Claim discipline (v2): the stored comparison measures the
    AGGREGATE city-wide change. A verdict recorded without
    measure-linked evidence is stored with evidence_scope
    "aggregate_only" — the record states plainly that the verdict
    rests on the aggregate delta and the human's reason, not on proof
    that an individual measure caused the change. A human may attach
    measure-linked evidence (readings at the measures' own locations
    and times) via `measure_evidence`; only then does the record carry
    "aggregate_plus_measure_linked".
    """
    verdict = (verdict or "").strip().lower()
    if verdict not in _VERDICTS:
        raise ValueError(f"verdict must be one of {sorted(_VERDICTS)}")
    if not by or not by.strip():
        raise ValueError("verdict requires --by <name> (the human deciding)")
    if not reason or not reason.strip():
        raise ValueError("A verdict requires a reason — the record must say why.")
    evidence = [e.strip() for e in (measure_evidence or []) if e and e.strip()]
    record = load_record(settings, plan_id)
    if record.state is not MonitorState.MEASURED:
        raise MonitorError(
            f"Verdict refused for {plan_id}: monitoring state is "
            f"{record.state.value}, not MEASURED. Approval alone never "
            "promotes a measure — a stored deweathered measurement comes "
            "first."
        )
    _halt_guard(settings, plan_id, "monitor_record_verdict")
    record.state = _VERDICTS[verdict]
    record.verdict = verdict
    record.verdict_by = by.strip()
    record.verdict_reason = reason.strip()
    record.measure_evidence = evidence
    record.evidence_scope = (
        "aggregate_plus_measure_linked" if evidence else "aggregate_only"
    )
    _set_measure_statuses(settings, plan_id, MeasureStatus(verdict))
    _save(settings, record)
    _audit(settings).record("monitor_verdict", {
        "plan_id": plan_id,
        "verdict": verdict,
        "by": record.verdict_by,
        "reason": record.verdict_reason,
        "evidence_scope": record.evidence_scope,
        "measure_evidence": record.measure_evidence,
        "deweathered_delta_pm2_5": (
            record.comparison.deweathered_delta_pm2_5 if record.comparison else None
        ),
    })
    return record


# ---------------------------------------------------------------------------
# Episode accounting
# ---------------------------------------------------------------------------


def _firing_runs(aqis: list) -> list[tuple[int, int]]:
    """(first_idx, last_idx) runs where the detector's firing rule holds."""
    runs: list[tuple[int, int]] = []
    start: int | None = None
    for i, (_, aqi) in enumerate(aqis):
        fires = (
            _persistence_ending_at(aqis, i) >= MIN_PERSISTENCE_HOURS
            or aqi >= VERY_POOR_THRESHOLD
        )
        if fires and start is None:
            start = i
        elif not fires and start is not None:
            runs.append((start, i - 1))
            start = None
    if start is not None:
        runs.append((start, len(aqis) - 1))
    return runs


def _duration_above_threshold(aqis: list, lo: int, hi: int) -> float:
    """Hours at/above the Poor threshold inside the run's span, extended
    to the surrounding above-threshold stretch (the run's firing hours
    lag the actual crossing by the persistence window)."""
    start = lo
    while start > 0 and aqis[start - 1][1] >= POOR_THRESHOLD:
        start -= 1
    end = hi
    while end + 1 < len(aqis) and aqis[end + 1][1] >= POOR_THRESHOLD:
        end += 1
    return float(end - start + 1)


def account_episodes(
    air: HourlyAirSeries,
    wx: HourlyWeatherSeries | None = None,
    model: DeweatherModel | None = None,
) -> list[EpisodeAccount]:
    """Account for every episode in a series: duration, episode-days,
    peak — and, with a deweathering model, the duration the episode
    would have had under baseline-typical weather."""
    episodes = scan_episodes(air)
    aqis = rolling_aqi_series(air)
    runs = _firing_runs(aqis)

    norm_aqis = None
    if model is not None and wx is not None:
        norm_aqis = rolling_aqi_series(deweathered_series(model, air, wx))

    accounts: list[EpisodeAccount] = []
    for ep in episodes:
        # The episode is reported at its peak hour; find the run holding it.
        run = next(
            ((s, e) for s, e in runs if aqis[s][0] <= ep.detected_at <= aqis[e][0]),
            None,
        )
        if run is None:
            continue
        s, e = run
        duration = _duration_above_threshold(aqis, s, e)
        expected = None
        vs_expected = None
        note = None
        if norm_aqis is not None:
            # Deweathered expectation: hours at/above threshold in the
            # normalised series over the same span.
            span = [
                aqi for t, aqi in norm_aqis if aqis[s][0] <= t <= aqis[e][0]
            ]
            expected = float(sum(1 for a in span if a >= POOR_THRESHOLD))
            vs_expected = round(duration - expected, 1)
            note = (
                "Expected duration counts above-threshold hours in the "
                "weather-normalised series over the episode's firing span; "
                "PM10 is carried unadjusted (the model is a PM2.5 model)."
            )
        accounts.append(EpisodeAccount(
            episode_id=ep.episode_id,
            start=aqis[s][0],
            end=aqis[e][0],
            duration_hours=duration,
            episode_days=round(duration / 24.0, 2),
            peak_aqi=ep.cpcb_aqi_24h,
            peak_pm2_5_ugm3=ep.peak_pm2_5_ugm3,
            expected_duration_hours=expected,
            duration_vs_expected_hours=vs_expected,
            note=note,
        ))
    return accounts
