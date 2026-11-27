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
    if argv and argv[0] == "plan":
        # plan --run <run_file.json> — draft + submit for approval (never approves)
        import json

        from .config import Settings
        from .pipeline import run_plan

        run_file = None
        rest = argv[1:]
        for i, tok in enumerate(rest):
            if tok == "--run" and i + 1 < len(rest):
                run_file = rest[i + 1]
        if not run_file:
            print("usage: delhi-loop-agent plan --run <run_file.json>")
            return 2
        out = run_plan(Settings.from_env(), run_file)
        print(f"PLAN {out['plan_id']} — status: {out['status']}")
        print(f"episode {out['episode_id']}, recommended GRAP stage "
              f"{out['recommended_grap_stage']}, hash {out['plan_hash'][:16]}…")
        print("Horizon A (top steps):")
        for m in out["horizon_a"][:5]:
            print(f"  {m['sequence']}. [{m['cause']}] {m['action']} — {m['owner']}")
        print(f"Horizon B steps: {out['horizon_b_count']}; "
              f"amplifier-response steps: {out['amplifier_response_count']}")
        print("Awaiting a human decision: "
              f"delhi-loop-agent approve {out['plan_id']} --by <name>")
        print(json.dumps({"plan_id": out["plan_id"], "status": out["status"]}))
        return 0
    if argv and argv[0] in ("approve", "reject"):
        # The ONLY path to a decision. Approval is a human act, typed by a human.
        from .config import Settings
        from .gate import GateError, approve_plan, reject_plan
        from .kill_switch import HaltedError

        if len(argv) < 2:
            print(f"usage: delhi-loop-agent {argv[0]} <plan_id> --by <name>"
                  + (" --reason <text>" if argv[0] == "reject" else ""))
            return 2
        plan_id = argv[1]
        opts: dict[str, str] = {}
        rest = argv[2:]
        i = 0
        while i < len(rest):
            if rest[i].startswith("--") and i + 1 < len(rest):
                opts[rest[i][2:]] = rest[i + 1]
                i += 2
            else:
                i += 1
        by = opts.get("by")
        if not by:
            print(f"{argv[0]} requires --by <name> (the human deciding)")
            return 2
        settings = Settings.from_env()
        try:
            if argv[0] == "approve":
                plan, issued = approve_plan(settings, plan_id, by)
                print(f"APPROVED: {plan.plan_id} by {by}")
                print(f"issued package: {issued}")
            else:
                reason = opts.get("reason")
                if not reason:
                    print("reject requires --reason <text>")
                    return 2
                plan = reject_plan(settings, plan_id, by, reason)
                print(f"REJECTED: {plan.plan_id} by {by} — {reason}")
        except (GateError, HaltedError, ValueError, FileNotFoundError) as exc:
            print(f"GATE REFUSED: {exc}")
            return 1
        return 0
    if argv and argv[0] == "show":
        if len(argv) < 2:
            print("usage: delhi-loop-agent show <plan_id>")
            return 2
        from .config import Settings
        from .plan import load_plan
        from .render import render_package

        print(render_package(load_plan(Settings.from_env(), argv[1])))
        return 0
    print("delhi-loop-agent — see README.md. "
          "Try: delhi-loop-agent stages | ingest | analyse | replay <start> <end> | "
          "plan --run <file> | show <plan_id> | approve <plan_id> --by <name> | "
          "reject <plan_id> --by <name> --reason <text>")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
