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
    if argv and argv[0] == "watch":
        # watch — ONE unattended cycle: fetch + analyse, draft + submit
        # the plan for a new/changed episode (never approves), and run
        # due deweathered measurements for in-force plans (never
        # verdicts). Built to be run from cron / a systemd timer.
        import json

        from .adapters.base import FeedError
        from .config import Settings
        from .kill_switch import HaltedError
        from .watch import run_watch_cycle

        try:
            summary = run_watch_cycle(Settings.from_env())
        except (HaltedError, FeedError, ValueError, FileNotFoundError) as exc:
            print(f"WATCH REFUSED: {exc}")
            return 1
        if summary["episode_id"] is None:
            print("WATCH: no episode at the current tail of the series.")
        else:
            plan = summary["plan"] or {}
            print(f"WATCH: episode {summary['episode_id']} — plan "
                  f"{plan.get('plan_id')}: {plan.get('action')} "
                  f"(status {plan.get('status')})")
        for m in summary["measurements"]:
            print(f"WATCH: measured {m['plan_id']} — deweathered delta "
                  f"{m['deweathered_delta_pm2_5']:+.2f} µg/m³ PM2.5 "
                  f"(claim scope: {m['claim_scope']})")
        for d in summary["measurements_deferred"]:
            print(f"WATCH: measurement for {d['plan_id']} deferred: {d['reason']}")
        print(json.dumps({"watch": summary}, default=str))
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
    if argv and argv[0] == "monitor":
        # monitor register|start|measure|verdict|status <plan_id> [opts]
        # monitor episodes <start> <end> [--baseline-start D --baseline-end D]
        # The impact-monitoring lifecycle: APPROVED -> IN_FORCE -> MEASURED
        # -> KEPT/ADJUSTED/DROPPED. Verdicts are refused before MEASURED.
        import json
        from datetime import date

        from .config import Settings
        from .kill_switch import HaltedError
        from .monitor import MonitorError

        def _opts(rest: list[str]) -> dict[str, str]:
            opts: dict[str, str] = {}
            i = 0
            while i < len(rest):
                if rest[i].startswith("--") and i + 1 < len(rest):
                    opts[rest[i][2:]] = rest[i + 1]
                    i += 2
                else:
                    i += 1
            return opts

        sub = argv[1] if len(argv) > 1 else ""
        settings = Settings.from_env()
        if sub == "serve":
            # monitor serve [--port 8765] — the local web monitor
            # (localhost only; see webmonitor.py). Read-only except the
            # plan decision forms, which call the same gate functions
            # as the approve/reject commands above.
            from .webmonitor import run_server

            opts = _opts(argv[2:])
            port = int(opts.get("port", "8765"))
            print(f"Delhi Loop Agent monitor: http://127.0.0.1:{port}/  (Ctrl+C to stop)")
            run_server(settings, host="127.0.0.1", port=port)
            return 0
        try:
            if sub == "episodes":
                from .deweather import fit_baseline
                from .monitor import account_episodes
                from .pipeline import _fetch_range

                if len(argv) < 4:
                    print("usage: delhi-loop-agent monitor episodes <start> <end> "
                          "[--baseline-start D --baseline-end D]")
                    return 2
                start, end = date.fromisoformat(argv[2]), date.fromisoformat(argv[3])
                opts = _opts(argv[4:])
                air, wx, _ = _fetch_range(settings, start, end)
                model = None
                if opts.get("baseline-start") and opts.get("baseline-end"):
                    b_air, b_wx, _ = _fetch_range(
                        settings,
                        date.fromisoformat(opts["baseline-start"]),
                        date.fromisoformat(opts["baseline-end"]),
                    )
                    model = fit_baseline(b_air["Delhi"], b_wx["Delhi"])
                accounts = account_episodes(air["Delhi"], wx["Delhi"], model)
                print(f"episodes {start}..{end}: {len(accounts)}")
                for a in accounts:
                    line = (f"  {a.episode_id}: {a.start.date()}..{a.end.date()}, "
                            f"{a.duration_hours:.0f} h ({a.episode_days} episode-days), "
                            f"peak AQI {a.peak_aqi}, peak PM2.5 {a.peak_pm2_5_ugm3} µg/m³")
                    if a.expected_duration_hours is not None:
                        line += (f"; deweathered expectation "
                                 f"{a.expected_duration_hours:.0f} h "
                                 f"(observed - expected = {a.duration_vs_expected_hours:+.0f} h)")
                    print(line)
                return 0
            if len(argv) < 3:
                print("usage: delhi-loop-agent monitor "
                      "register|start|measure|verdict|status <plan_id> [opts] | "
                      "monitor serve [--port 8765] | monitor episodes <start> <end>")
                return 2
            plan_id = argv[2]
            opts = _opts(argv[3:])
            if sub == "register":
                from .monitor import register_plan

                rec = register_plan(settings, plan_id)
                print(f"MONITORING REGISTERED: {rec.plan_id} (state {rec.state.value})")
            elif sub == "start":
                from .monitor import start_in_force

                if not opts.get("by"):
                    print("monitor start requires --by <name>")
                    return 2
                rec = start_in_force(settings, plan_id, opts["by"])
                print(f"IN FORCE: {rec.plan_id} (measures in force, by {rec.started_by})")
            elif sub == "measure":
                from .deweather import compare_period, fit_baseline
                from .monitor import record_measurement
                from .pipeline import _fetch_range

                needed = ("baseline-start", "baseline-end", "period-start", "period-end")
                if any(not opts.get(k) for k in needed):
                    print("monitor measure requires --baseline-start D --baseline-end D "
                          "--period-start D --period-end D")
                    return 2
                b_air, b_wx, _ = _fetch_range(
                    settings,
                    date.fromisoformat(opts["baseline-start"]),
                    date.fromisoformat(opts["baseline-end"]),
                )
                model = fit_baseline(b_air["Delhi"], b_wx["Delhi"])
                p_air, p_wx, _ = _fetch_range(
                    settings,
                    date.fromisoformat(opts["period-start"]),
                    date.fromisoformat(opts["period-end"]),
                )
                comparison = compare_period(model, p_air["Delhi"], p_wx["Delhi"])
                rec = record_measurement(settings, plan_id, comparison)
                c = rec.comparison
                print(f"MEASURED: {rec.plan_id}")
                print(f"  raw delta:        {c.raw_delta_pm2_5:+.2f} µg/m³ PM2.5")
                print(f"  weather effect:   {c.weather_effect_pm2_5:+.2f} µg/m³")
                print(f"  deweathered delta:{c.deweathered_delta_pm2_5:+.2f} µg/m³ "
                      f"(model R² {c.model_r_squared})")
                print(f"  claim scope:      {c.claim_scope} — {c.aggregate_change_statement}")
                print(f"  measure attribution: {c.measure_attribution} "
                      "(no measure-linked evidence attached to this comparison)")
            elif sub == "verdict":
                from .monitor import record_verdict

                if not opts.get("verdict") or not opts.get("by") or not opts.get("reason"):
                    print("monitor verdict requires --verdict kept|adjusted|dropped "
                          "--by <name> --reason <text> "
                          "[--measure-evidence <text>]")
                    return 2
                evidence = [opts["measure-evidence"]] if opts.get("measure-evidence") else None
                rec = record_verdict(
                    settings, plan_id, opts["verdict"], opts["by"], opts["reason"],
                    measure_evidence=evidence,
                )
                print(f"VERDICT: {rec.plan_id} -> {rec.state.value} "
                      f"(by {rec.verdict_by}: {rec.verdict_reason})")
                print(f"  evidence scope: {rec.evidence_scope}"
                      + (" — rests on the aggregate deweathered change plus "
                         "the stated reason; not proof an individual measure "
                         "caused the change"
                         if rec.evidence_scope == "aggregate_only" else
                         " — measure-linked evidence attached"))
            elif sub == "status":
                from .monitor import load_record

                rec = load_record(settings, plan_id)
                print(f"{rec.plan_id}: state {rec.state.value}, episode {rec.episode_id}")
                if rec.comparison:
                    c = rec.comparison
                    print(f"  measured: raw {c.raw_delta_pm2_5:+.2f} / deweathered "
                          f"{c.deweathered_delta_pm2_5:+.2f} µg/m³ PM2.5 "
                          f"(baseline {c.baseline_window['start']}..{c.baseline_window['end']}, "
                          f"period {c.period_window['start']}..{c.period_window['end']})")
                    print(f"  claim scope: {c.claim_scope}; measure attribution: "
                          f"{c.measure_attribution}; verdict evidence scope: "
                          f"{rec.evidence_scope}")
                print(json.dumps({"plan_id": rec.plan_id, "state": rec.state.value}))
            else:
                print(f"unknown monitor subcommand: {sub}")
                return 2
        except (MonitorError, HaltedError, ValueError, FileNotFoundError) as exc:
            print(f"MONITOR REFUSED: {exc}")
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
          "Try: delhi-loop-agent stages | ingest | analyse | watch | replay <start> <end> | "
          "plan --run <file> | show <plan_id> | approve <plan_id> --by <name> | "
          "reject <plan_id> --by <name> --reason <text> | "
          "monitor register|start|measure|verdict|status <plan_id> | "
          "monitor episodes <start> <end> | monitor serve [--port 8765]")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
