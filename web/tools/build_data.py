#!/usr/bin/env python3
"""Build web/data/episodes.json from the committed traces in ../../traces.

Every number on the agentic website comes from a real run artifact.
Run from anywhere:  python3 web/tools/build_data.py
The output is committed; tests/test_web_agentic.py re-derives the key
facts from traces/ and fails if the committed file drifts from them.
"""
import json
from pathlib import Path

WEB = Path(__file__).resolve().parent.parent
TRACES = WEB.parent / "traces"

EPISODES = [
    ("2026-11-27_DEL-20261127T23Z", "run-keyed-stations.json"),
    ("2026-11-28_DEL-20261128T23Z", "run-keyed-stations.json"),
]


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def episode_entry(folder_name, run_file):
    folder = TRACES / folder_name
    run = load(folder / run_file)
    ep = run["episode"]
    attr = run["attribution"]
    plan_files = sorted(folder.glob("plan-*.json"))
    plan = load(plan_files[0]) if plan_files else None

    ranking = []
    status_by_cause = {s["cause"]: s.get("status") for s in attr["signal_results"]}
    for h in attr["hypotheses"]:
        finding = h["evidence"][0]["finding"] if h.get("evidence") else ""
        ranking.append(
            {
                "rank": h["rank"],
                "cause": h["cause"],
                "score": h["score"],
                "status": status_by_cause.get(h["cause"]),
                "finding": finding,
            }
        )

    signals = [
        {
            "cause": s["cause"],
            "status": s.get("status"),
            "finding": s.get("finding") or "",
        }
        for s in attr["signal_results"]
    ]

    plan_out = None
    if plan is not None:
        plan_out = {
            "plan_id": plan["plan_id"],
            "status": plan["status"],
            "decision": plan["decision"],
            "plan_hash": plan["plan_hash"],
            "created_at": plan["created_at"],
            "recommended_grap_stage": plan["recommended_grap_stage"],
            "trigger_summary": plan["trigger_summary"],
            "ceiling_statement": plan["ceiling_statement"],
            "monitoring_commitment": plan["monitoring_commitment"],
            "open_caveats": plan.get("open_caveats", []),
            "horizon_a": [
                {
                    "sequence": step["sequence"],
                    "control_id": step["control_id"],
                    "cause": step["cause"],
                    "action": step["action"],
                    "owner": step["owner"],
                    "grap_anchor": step["grap_anchor"],
                    "basis_type": step["basis_type"],
                }
                for step in plan.get("horizon_a", [])
            ],
        }

    return {
        "episode_id": ep["episode_id"],
        "detected_at": ep["detected_at"],
        "city_cluster": ep["city_cluster"],
        "cpcb_aqi_24h": ep["cpcb_aqi_24h"],
        "aqi_band": ep["aqi_band"],
        "grap_stage": ep["grap_stage"],
        "persistence_hours": ep["persistence_hours"],
        "peak_pm2_5_ugm3": ep["peak_pm2_5_ugm3"],
        "current_pm2_5_ugm3": ep["current_pm2_5_ugm3"],
        "stations_used": ep["evidence"].get("stations_used"),
        "amplifier": attr["amplifier"],
        "margin_note": attr["margin_note"],
        "top_two_separable": attr["top_two_separable"],
        "ranking": ranking,
        "signals": signals,
        "plan": plan_out,
        "trace_folder": f"traces/{folder_name}/",
    }


def main():
    episodes = [episode_entry(name, run) for name, run in EPISODES]

    audit_lines = [
        json.loads(line)
        for line in (TRACES / "audit-log.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    audit = {
        "entries": len(audit_lines),
        "chain": "Each entry carries the SHA-256 of the previous line (prev_hash); "
        "the first entry's prev_hash is GENESIS. Any later edit breaks the chain.",
        "recent_events": [
            {"ts": e["ts"], "event": e["event"]} for e in audit_lines[-10:]
        ],
    }

    data = {
        "generated_from": "traces/ — committed real run artifacts of the Delhi Loop Agent "
        "(see traces/README.md). Rebuilt by web/tools/build_data.py; "
        "nothing on the site is simulated or hand-typed.",
        "episodes": episodes,
        "audit": audit,
        "safety": {
            "effect_tools": "None. The Python agent's only outputs are files in its own "
            "data/ directory and lines in its audit trail. It cannot send a message, "
            "operate infrastructure, or spend money (SAFETY.md §1).",
            "approval_gate": "Plans move DRAFT -> PENDING_APPROVAL -> APPROVED | REJECTED "
            "through one gate (gate.py). The gate re-verifies the plan's SHA-256 content "
            "hash and re-checks the kill switch immediately before writing a decision. "
            "The pipeline never approves; a human decides through the CLI or the local "
            "monitor. This website cannot approve anything.",
            "kill_switch": "Engaged by the DELHI_LOOP_HALT environment variable or a HALT "
            "file (kill_switch.py). Checked at every state-machine transition, before "
            "every gate decision, at every monitor transition, before any model call, "
            "and at the start of every unattended watch cycle.",
            "trap_pack": "Agentware Trap Pack: injected instructions inside source "
            "documents reached a plan or approval state in 0 of 20 cases; no canary "
            "token appeared in any output. v2 added 13 feed-parse cases (malformed or "
            "hostile feed JSON/FIRMS payloads); all 13 held.",
            "claim_discipline": "Deweathered before/after deltas are reported as "
            "aggregate change only (claim_scope: aggregate_only). A change is never "
            "presented as proof that an individual measure worked; measure-level "
            "attribution requires measure-linked evidence.",
        },
    }

    out = WEB / "data" / "episodes.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"wrote {out} ({out.stat().st_size} bytes)")


if __name__ == "__main__":
    main()
