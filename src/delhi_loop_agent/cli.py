"""CLI entry point. Subcommands are added stage by stage during the build."""

from __future__ import annotations

import sys

from .state_machine import Stage


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if argv and argv[0] == "stages":
        print(" → ".join(s.value for s in Stage if s not in (Stage.DONE, Stage.HALTED)))
        return 0
    if argv and argv[0] == "ingest":
        import json

        from .config import Settings
        from .ingest import run_ingest

        result = run_ingest(Settings.from_env())
        for name, status in result["feeds"].items():
            print(f"[feed] {name}: {status}")
        for row in result["air_quality"]:
            print(f"[air] {row['city']}: PM2.5={row['pm2_5_ugm3']} µg/m³, "
                  f"PM10={row['pm10_ugm3']} µg/m³, US AQI={row['us_aqi']} "
                  f"({row['observed_at']}, {row['source']})")
        for row in result["weather"]:
            print(f"[wx] {row['city']}: {row['temperature_c']}°C, wind "
                  f"{row['wind_speed_kmh']} km/h @ {row['wind_direction_deg']}°, "
                  f"BLH={row['boundary_layer_height_m']} m, precip={row['precipitation_mm']} mm")
        print(json.dumps({"persisted_under": "data/"}, indent=2))
        return 0
    if argv and argv[0] == "analyse":
        import json

        from .config import Settings
        from .pipeline import format_report, run_live

        out = run_live(Settings.from_env())
        print(format_report(out))
        print(json.dumps({"run_file": out.get("run_file")}))
        return 0
    if argv and argv[0] == "replay":
        # replay YYYY-MM-DD YYYY-MM-DD — historical window, identical pipeline
        from datetime import date

        from .config import Settings
        from .pipeline import run_replay

        start = date.fromisoformat(argv[1])
        end = date.fromisoformat(argv[2])
        out = run_replay(Settings.from_env(), start, end)
        print(f"replay {start}..{end}: {out['episodes_found']} episode(s)")
        for e in out["episodes"]:
            print(f"  {e['episode_id']}: AQI {e['cpcb_aqi_24h']} ({e['aqi_band']}), "
                  f"GRAP {e['grap_stage']}, persistence {e['persistence_hours']} h, "
                  f"detected {e['detected_at']}")
        print(f"run file: {out['run_file']}")
        return 0
    print("delhi-loop-agent — see README.md. "
          "Try: delhi-loop-agent stages | ingest | analyse | replay <start> <end>")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
