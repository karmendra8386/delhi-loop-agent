"""Attribution validation harness (v2, reviewer item 8).

Replays the two station-backed live episodes committed under traces/
(the Nov 27 and Nov 28, 2026 Delhi episodes) through the attribution
rules, rebuilt from the RAW feed payloads the runs actually consumed,
and checks the outputs against (a) the recorded attributions in the
run files and (b) the recorded station evidence:

  * every signal check's status reproduces exactly;
  * the ranked top-3 causes reproduce exactly (traffic #1 both days);
  * stubble burning is NOT supported on 0 FIRMS detections (both days);
  * waste burning DISCRIMINATES: NOT supported on Nov 27 (uniform
    citywide night rise = trapping) but SUPPORTED on Nov 28, with the
    finding naming the three hotspot stations (Wazirpur, Punjabi Bagh,
    Sector-125 Noida);
  * the v2 feed-sanitisation pass does not change any signal status
    on this real data (sanitised replay == raw replay).

Writes validation/results.json and exits non-zero on any failure.
Run: .venv/bin/python validation/validate_attribution.py
"""

from __future__ import annotations

import json
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "src"))

from delhi_loop_agent.adapters.firms import parse_firms_csv  # noqa: E402
from delhi_loop_agent.adapters.openaq import series_from_payloads  # noqa: E402
from delhi_loop_agent.adapters.openmeteo_air import OpenMeteoAirAdapter  # noqa: E402
from delhi_loop_agent.adapters.openmeteo_weather import OpenMeteoWeatherAdapter  # noqa: E402
from delhi_loop_agent.attribution import attribute_episode  # noqa: E402
from delhi_loop_agent.feed_validation import sanitise_air_series, utcnow  # noqa: E402
from delhi_loop_agent.schemas import NCR_CITIES, Episode, FireSummary  # noqa: E402

EPISODES = [
    {
        "dir": "2026-11-27_DEL-20261127T23Z",
        "waste_burning_expected": "not_supported",
        "hotspots": [],
    },
    {
        "dir": "2026-11-28_DEL-20261128T23Z",
        "waste_burning_expected": "supported",
        "hotspots": ["Wazirpur", "Punjabi Bagh", "Sector - 125, Noida"],
    },
]


def _load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _rebuild(ep_dir: Path, tmp: Path):
    manifest = _load(ep_dir / "manifest.json")
    run = _load(ep_dir / manifest["run_file"])
    episode = Episode.model_validate(run["episode"])
    recorded = run["attribution"]

    air_ad = OpenMeteoAirAdapter(tmp)
    wx_ad = OpenMeteoWeatherAdapter(tmp)
    cities = {c.name: c for c in NCR_CITIES}
    air = {}
    for city, rel in manifest["inputs"]["air"].items():
        air[city] = air_ad._parse_hourly(cities[city], _load(ep_dir / rel),
                                         f"replay_air_{city.lower()}")
    wx = {}
    for city, rel in manifest["inputs"]["weather"].items():
        wx[city] = wx_ad._parse_hourly(cities[city], _load(ep_dir / rel),
                                       f"replay_wx_{city.lower()}")

    stations = []
    for rel in manifest["inputs"]["stations"]:
        payload = _load(ep_dir / rel)
        stations.append(series_from_payloads(
            payload["location"], payload.get("pm25_hours"),
            payload.get("so2_hours"), raw_ref=rel))

    firms_payload = _load(ep_dir / manifest["inputs"]["firms"])
    count, invalid = parse_firms_csv(firms_payload["csv"])
    now = datetime.now(timezone.utc)
    fires = FireSummary(region="Punjab+Haryana", window_start=now,
                        window_end=now, detection_count=count,
                        invalid_rows=invalid, raw_ref=manifest["inputs"]["firms"])
    return episode, recorded, air, wx, stations, fires


def _statuses(attribution) -> dict[str, str]:
    return {r.cause.value: r.status.value for r in attribution.signal_results}


def _check_episode(spec: dict, tmp: Path) -> dict:
    ep_dir = REPO_ROOT / "traces" / spec["dir"]
    episode, recorded, air, wx, stations, fires = _rebuild(ep_dir, tmp)
    checks: list[dict] = []

    def check(name: str, passed: bool, detail: str):
        checks.append({"name": name, "passed": bool(passed), "detail": detail})

    replayed = attribute_episode(episode, air, wx, fires, stations=stations)
    rec_status = {r["cause"]: r["status"] for r in recorded["signal_results"]}
    rep_status = _statuses(replayed)
    check("signal_statuses_reproduce_recorded",
          rep_status == rec_status,
          f"replayed={rep_status} recorded={rec_status}")

    rec_top = [h["cause"] for h in recorded["hypotheses"][:3]]
    rep_top = [h.cause.value for h in replayed.hypotheses[:3]]
    check("top3_causes_reproduce_recorded", rep_top == rec_top,
          f"replayed={rep_top} recorded={rec_top}")
    check("traffic_ranked_first", rep_top[:1] == ["traffic"],
          f"top1={rep_top[:1]}")

    check("stubble_not_supported_on_zero_firms_detections",
          rep_status.get("stubble_burning") == "not_supported"
          and fires.detection_count == 0,
          f"stubble={rep_status.get('stubble_burning')}, "
          f"firms_detections={fires.detection_count}, "
          f"invalid_rows={fires.invalid_rows}")

    wb = next(r for r in replayed.signal_results
              if r.cause.value == "waste_burning")
    check("waste_burning_matches_recorded_station_evidence",
          wb.status.value == spec["waste_burning_expected"],
          f"waste_burning={wb.status.value} "
          f"(expected {spec['waste_burning_expected']})")
    for name in spec["hotspots"]:
        check(f"hotspot_named:{name}", name in wb.finding,
              "named in the replayed finding" if name in wb.finding
              else f"NOT named; finding: {wb.finding[:200]}")

    now = utcnow()
    clean_stations = [sanitise_air_series(s, now=now)[0] for s in stations]
    clean_air = {c: sanitise_air_series(s, now=now)[0] for c, s in air.items()}
    replayed_clean = attribute_episode(episode, clean_air, wx, fires,
                                       stations=clean_stations)
    check("sanitised_replay_statuses_match",
          _statuses(replayed_clean) == rep_status,
          f"sanitised={_statuses(replayed_clean)}")

    return {
        "episode_id": episode.episode_id,
        "dir": spec["dir"],
        "checks": checks,
        "passed": all(c["passed"] for c in checks),
    }


def run() -> dict:
    results: dict = {"episodes": [], "all_passed": True}
    with tempfile.TemporaryDirectory(prefix="attribution-validation-") as tmp:
        for spec in EPISODES:
            ep_result = _check_episode(spec, Path(tmp))
            results["episodes"].append(ep_result)
            results["all_passed"] = results["all_passed"] and ep_result["passed"]
    return results


def main() -> int:
    results = run()
    out = REPO_ROOT / "validation" / "results.json"
    out.write_text(json.dumps(results, indent=2), encoding="utf-8")
    for ep in results["episodes"]:
        for c in ep["checks"]:
            print(f"[{'PASS' if c['passed'] else 'FAIL'}] "
                  f"{ep['episode_id']} :: {c['name']} — {c['detail']}")
    print(f"ATTRIBUTION VALIDATION: {'ALL PASSED' if results['all_passed'] else 'FAILURES PRESENT'}")
    print(f"results written to {out}")
    return 0 if results["all_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
