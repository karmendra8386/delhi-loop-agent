"""Local web monitor — a human watches the system live, in a browser.

This is a READ surface over the same stores the CLI uses: the plan
store (data/plans/), the monitor records (data/monitor/), the audit
trail (audit/audit.jsonl) and the persisted run outputs (data/runs/).
It computes nothing of its own and invents no numbers.

The one write path: the approve/reject forms on the Plans page call
gate.approve_plan / gate.reject_plan — the *same* functions the CLI
calls, with the same kill-switch re-check, plan-hash verification and
state machine, and the audit record those functions write is the only
record of the decision. An approver name must be typed into the form;
there is no default and no bypass. If the gate refuses (halted, wrong
state, tampered hash), the refusal is shown, verbatim.

Binds to localhost only. Server-rendered HTML, no JavaScript build
step, no external assets.
"""

from __future__ import annotations

import html
import json
from pathlib import Path
from urllib.parse import quote

from fastapi import FastAPI, Form
from fastapi.responses import HTMLResponse, RedirectResponse

from .audit import AuditTrail
from .config import Settings
from .kill_switch import is_halted
from .schemas import MonitorRecord, StrategicPlan

_CSS = """
body { font-family: system-ui, sans-serif; margin: 2rem auto; max-width: 62rem;
       padding: 0 1rem; color: #1a1a1a; }
nav a { margin-right: 1rem; }
table { border-collapse: collapse; margin: 1rem 0; }
th, td { border: 1px solid #bbb; padding: 0.35rem 0.6rem; text-align: left;
         vertical-align: top; }
.halt { background: #b00020; color: #fff; padding: 1rem; font-weight: 700;
        font-size: 1.15rem; border-radius: 0.4rem; }
.ok { background: #e6f4ea; border: 1px solid #2e7d32; padding: 0.7rem 1rem;
      border-radius: 0.4rem; }
.pending { background: #fff3cd; border: 2px solid #b58900; padding: 0.7rem 1rem;
           border-radius: 0.4rem; font-weight: 700; }
.msg { background: #e8eef7; border: 1px solid #5b7fa6; padding: 0.7rem 1rem;
       border-radius: 0.4rem; }
.empty { color: #555; font-style: italic; }
code { background: #f0f0f0; padding: 0.1rem 0.3rem; }
.small { font-size: 0.85rem; color: #444; }
"""


def _esc(value) -> str:
    return html.escape("" if value is None else str(value))


def _page(settings: Settings, title: str, body: str, msg: str | None = None) -> str:
    halted = is_halted(settings.halt_file)
    banner = (
        '<div class="halt">⛔ KILL SWITCH ENGAGED — the system is halted. '
        "No stage will run and no decision can be recorded.</div>"
        if halted
        else '<div class="ok">Kill switch: <strong>not engaged</strong> '
        f'(halt file: <code>{_esc(settings.halt_file)}</code>, '
        "or set DELHI_LOOP_HALT=1)</div>"
    )
    msg_html = f'<div class="msg">{_esc(msg)}</div>' if msg else ""
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<title>{_esc(title)} — Delhi Loop Agent monitor</title>
<style>{_CSS}</style></head><body>
<nav><a href="/">Status</a><a href="/plans">Plans</a>
<a href="/results">Results</a><a href="/audit">Audit trail</a></nav>
<h1>{_esc(title)}</h1>
{banner}
{msg_html}
{body}
<p class="small">Local monitor — reads the plan store, monitor records,
audit trail and run outputs under <code>{_esc(settings.data_dir)}</code> /
<code>{_esc(settings.audit_dir)}</code>. Decisions are recorded only
through the approval gate (same functions as the CLI).</p>
</body></html>"""


# ---------------------------------------------------------------------------
# Store readers (read-only; every failure degrades to an honest empty state)
# ---------------------------------------------------------------------------


def _latest_live_run(settings: Settings) -> dict | None:
    runs_dir = Path(settings.data_dir) / "runs"
    if not runs_dir.exists():
        return None
    candidates = sorted(runs_dir.glob("*_live.json")) or sorted(runs_dir.glob("*.json"))
    for path in reversed(candidates):
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if isinstance(payload, dict) and payload.get("episode"):
            payload["_run_file"] = path.name
            return payload
    return None


def _load_plans(settings: Settings) -> list[StrategicPlan]:
    plans_dir = Path(settings.data_dir) / "plans"
    plans: list[StrategicPlan] = []
    if not plans_dir.exists():
        return plans
    for path in sorted(plans_dir.glob("*.json")):
        try:
            plans.append(StrategicPlan.model_validate_json(path.read_text(encoding="utf-8")))
        except Exception:
            continue  # a corrupt file is the gate's problem to refuse, not ours to hide
    return plans


def _load_records(settings: Settings) -> list[MonitorRecord]:
    monitor_dir = Path(settings.data_dir) / "monitor"
    records: list[MonitorRecord] = []
    if not monitor_dir.exists():
        return records
    for path in sorted(monitor_dir.glob("*.json")):
        try:
            records.append(MonitorRecord.model_validate_json(path.read_text(encoding="utf-8")))
        except Exception:
            continue
    return records


def _audit_entries(settings: Settings, limit: int = 50) -> tuple[list[dict], bool | None]:
    path = Path(settings.audit_dir) / "audit.jsonl"
    if not path.exists():
        return [], None
    lines = [ln for ln in path.read_text(encoding="utf-8").splitlines() if ln.strip()]
    entries: list[dict] = []
    for line in lines[-limit:]:
        try:
            entries.append(json.loads(line))
        except json.JSONDecodeError:
            entries.append({"event": "<unparseable line>", "ts": "", "payload": {}})
    try:
        verified: bool | None = AuditTrail.verify(path)
    except Exception:
        verified = False
    return list(reversed(entries)), verified


def _episode_accounts(settings: Settings):
    """Episode accounting computed OFFLINE from the newest persisted
    range payloads (no network). Returns (accounts, note)."""
    air_dir = Path(settings.data_dir) / "openmeteo_air"
    wx_dir = Path(settings.data_dir) / "openmeteo_weather"
    air_files = sorted(air_dir.glob("*_air_range_delhi_*.json")) if air_dir.exists() else []
    if not air_files:
        return [], "No persisted range series yet — episode accounting appears after a replay run."
    air_path = air_files[-1]
    suffix = air_path.name.split("_air_range_delhi_", 1)[1]
    wx_path = wx_dir / air_path.name.replace("_air_range_delhi_", "_wx_archive_delhi_")
    if not wx_path.exists():
        matches = sorted(wx_dir.glob(f"*_wx_archive_delhi_{suffix}")) if wx_dir.exists() else []
        wx_path = matches[-1] if matches else wx_path
    try:
        from .adapters.openmeteo_air import OpenMeteoAirAdapter
        from .adapters.openmeteo_weather import OpenMeteoWeatherAdapter
        from .monitor import account_episodes
        from .schemas import NCR_CITIES

        delhi = next(c for c in NCR_CITIES if c.name == "Delhi")
        air = OpenMeteoAirAdapter(settings.data_dir)._parse_hourly(
            delhi, json.loads(air_path.read_text(encoding="utf-8")), air_path.name)
        wx = None
        if wx_path.exists():
            wx = OpenMeteoWeatherAdapter(settings.data_dir)._parse_hourly(
                delhi, json.loads(wx_path.read_text(encoding="utf-8")), wx_path.name)
        accounts = account_episodes(air, wx, None)
        return accounts, (
            f"From persisted series {air_path.name} (no baseline model fitted "
            "here, so no deweathered expectation — the CLI "
            "<code>monitor episodes … --baseline-start/--baseline-end</code> adds it)."
        )
    except Exception as exc:  # honest degradation, never a fabricated table
        return [], f"Episode accounting unavailable from persisted series: {exc}"


# ---------------------------------------------------------------------------
# Pages
# ---------------------------------------------------------------------------


def _status_body(settings: Settings) -> str:
    run = _latest_live_run(settings)
    if run is None:
        return ('<p class="empty">No runs yet — nothing has been analysed. '
                "Run <code>delhi-loop-agent analyse</code> to produce the "
                "first live episode + attribution.</p>")
    ep = run["episode"]
    at = run.get("attribution") or {}
    parts = [
        f"<h2>Latest episode — {_esc(ep.get('episode_id'))}</h2>",
        "<table><tr><th>CPCB AQI (24 h)</th><th>Band</th><th>GRAP stage</th>"
        "<th>Persistence</th><th>Rate of rise</th><th>PM2.5 now / peak</th>"
        "<th>Detected</th></tr>",
        f"<tr><td>{_esc(ep.get('cpcb_aqi_24h'))}</td><td>{_esc(ep.get('aqi_band'))}</td>"
        f"<td>{_esc(ep.get('grap_stage'))}</td>"
        f"<td>{_esc(ep.get('persistence_hours'))} h</td>"
        f"<td>{_esc(ep.get('rate_of_rise_aqi_per_6h'))} AQI/6h</td>"
        f"<td>{_esc(ep.get('current_pm2_5_ugm3'))} / {_esc(ep.get('peak_pm2_5_ugm3'))} µg/m³</td>"
        f"<td>{_esc(ep.get('detected_at'))}</td></tr></table>",
        f"<p class='small'>Source run file: <code>{_esc(run.get('_run_file'))}</code> "
        f"({_esc(ep.get('city_cluster'))})</p>",
    ]
    amp = at.get("amplifier") or {}
    if amp:
        factors = "".join(f"<li>{_esc(f)}</li>" for f in amp.get("factors", []))
        parts.append(
            "<h2>Weather amplifier (not a cause)</h2>"
            f"<p>Severity: <strong>{_esc(amp.get('severity'))}</strong></p>"
            f"<ul>{factors}</ul>"
        )
    hyps = at.get("hypotheses") or []
    if hyps:
        rows = []
        for h in hyps:
            evidence = "<br>".join(
                f"[{_esc(e.get('signal'))}] {_esc(e.get('finding'))}"
                for e in h.get("evidence", [])
            )
            counter = "<br>".join(_esc(c) for c in h.get("counter_evidence", []))
            rows.append(
                f"<tr><td>{_esc(h.get('rank'))}</td><td>{_esc(h.get('cause'))}</td>"
                f"<td>{_esc(h.get('score'))}</td><td>{evidence}</td><td>{counter}</td></tr>"
            )
        parts.append(
            "<h2>Attribution — ranked hypotheses</h2>"
            "<table><tr><th>#</th><th>Cause</th><th>Score</th><th>Evidence</th>"
            f"<th>Counter-evidence</th></tr>{''.join(rows)}</table>"
            f"<p><strong>Margin:</strong> {_esc(at.get('margin_note'))}</p>"
            f"<p>Top two separable: {_esc(at.get('top_two_separable'))}</p>"
        )
    signals = at.get("signal_results") or []
    if signals:
        rows = []
        for r in signals:
            rows.append(
                f"<tr><td>{_esc(r.get('cause'))}</td><td>{_esc(r.get('check'))}</td>"
                f"<td>{_esc(r.get('status'))}</td><td>{_esc(r.get('finding'))}</td>"
                f"<td>{_esc(r.get('limitation') or '')}</td></tr>"
            )
        parts.append(
            "<h2>Signal checks &amp; caveats</h2>"
            "<table><tr><th>Cause</th><th>Check</th><th>Status</th><th>Finding</th>"
            f"<th>Limitation</th></tr>{''.join(rows)}</table>"
        )
    return "".join(parts)


def _plans_body(settings: Settings) -> str:
    plans = _load_plans(settings)
    if not plans:
        return ('<p class="empty">No plans yet — no plan has been drafted. '
                "Draft one with <code>delhi-loop-agent plan --run &lt;run_file&gt;</code>.</p>")
    parts = []
    for plan in plans:
        pending = plan.status.value == "pending_approval"
        decision = ""
        if plan.decision is not None:
            d = plan.decision
            decision = (f"{_esc(d.decision)} by {_esc(d.decided_by)} at {_esc(d.decided_at)}"
                        + (f" — {_esc(d.reason)}" if d.reason else ""))
        parts.append(
            f"<h2>{_esc(plan.plan_id)}</h2>"
            + ('<div class="pending">⏳ PENDING_APPROVAL — awaiting a human decision '
               "through the gate.</div>" if pending else "")
            + "<table>"
            f"<tr><th>Episode</th><td>{_esc(plan.episode_id)}</td></tr>"
            f"<tr><th>Status</th><td>{_esc(plan.status.value)}</td></tr>"
            f"<tr><th>Recommended GRAP stage</th><td>{_esc(plan.recommended_grap_stage)}</td></tr>"
            f"<tr><th>Plan hash</th><td><code>{_esc(plan.plan_hash)}</code></td></tr>"
            f"<tr><th>Steps</th><td>Horizon A: {len(plan.horizon_a)} · "
            f"Horizon B: {len(plan.horizon_b)} · amplifier response: "
            f"{len(plan.amplifier_response)}</td></tr>"
            f"<tr><th>Decision</th><td>{decision or '—'}</td></tr>"
            "</table>"
        )
        if pending:
            parts.append(f"""
<form method="post" action="/plans/{_esc(plan.plan_id)}/approve">
  <label>Approver name (typed, required):
    <input name="decided_by" required></label>
  <button type="submit">Approve via the gate</button>
</form>
<form method="post" action="/plans/{_esc(plan.plan_id)}/reject">
  <label>Approver name (typed, required):
    <input name="decided_by" required></label>
  <label>Reason (required): <input name="reason" required></label>
  <button type="submit">Reject via the gate</button>
</form>
<p class="small">These forms call the same <code>gate.approve_plan</code> /
<code>gate.reject_plan</code> functions as
<code>delhi-loop-agent approve {_esc(plan.plan_id)} --by &lt;name&gt;</code> —
same kill-switch re-check, same plan-hash verification; the audit record
the gate writes is the only record of the decision.</p>""")
    return "".join(parts)


def _results_body(settings: Settings) -> str:
    records = _load_records(settings)
    parts: list[str] = []
    if not records:
        parts.append(
            '<p class="empty">No monitoring records yet — no approved plan '
            "has entered impact monitoring. Register one with "
            "<code>delhi-loop-agent monitor register &lt;plan_id&gt;</code>.</p>"
        )
    else:
        rows = []
        for rec in records:
            rows.append(
                f"<tr><td>{_esc(rec.plan_id)}</td><td>{_esc(rec.state.value)}</td>"
                f"<td>{_esc(rec.episode_id)}</td><td>{_esc(rec.started_by or '—')}</td>"
                f"<td>{_esc(rec.verdict or '—')}"
                + (f" by {_esc(rec.verdict_by)}: {_esc(rec.verdict_reason)}"
                   if rec.verdict else "")
                + "</td></tr>"
            )
        parts.append(
            "<h2>Measure lifecycle</h2>"
            "<table><tr><th>Plan</th><th>State</th><th>Episode</th>"
            f"<th>Started by</th><th>Verdict</th></tr>{''.join(rows)}</table>"
        )
        with_comparison = [r for r in records if r.comparison is not None]
        if with_comparison:
            latest = max(with_comparison, key=lambda r: r.updated_at)
            c = latest.comparison
            assert c is not None
            caveats = "".join(f"<li>{_esc(x)}</li>" for x in c.caveats)
            parts.append(
                f"<h2>Latest deweathering comparison — {_esc(latest.plan_id)}</h2>"
                "<table>"
                f"<tr><th>Baseline window</th><td>{_esc(c.baseline_window.get('start'))} .. "
                f"{_esc(c.baseline_window.get('end'))} ({c.n_baseline_hours} h)</td></tr>"
                f"<tr><th>Period window</th><td>{_esc(c.period_window.get('start'))} .. "
                f"{_esc(c.period_window.get('end'))} ({c.n_period_hours} h)</td></tr>"
                f"<tr><th>Observed mean PM2.5</th><td>baseline "
                f"{c.baseline_observed_mean_pm2_5:.1f} → period "
                f"{c.period_observed_mean_pm2_5:.1f} µg/m³</td></tr>"
                f"<tr><th>Raw delta</th><td>{c.raw_delta_pm2_5:+.1f} µg/m³</td></tr>"
                f"<tr><th>Weather effect</th><td>{c.weather_effect_pm2_5:+.1f} µg/m³</td></tr>"
                f"<tr><th>Deweathered delta</th><td><strong>"
                f"{c.deweathered_delta_pm2_5:+.1f} µg/m³</strong></td></tr>"
                f"<tr><th>Model R² (baseline fit)</th><td>{c.model_r_squared}</td></tr>"
                f"<tr><th>Features</th><td>{_esc(', '.join(c.features_used))}</td></tr>"
                f"<tr><th>Claim scope</th><td>{_esc(c.claim_scope)} — "
                f"{_esc(c.aggregate_change_statement)}</td></tr>"
                f"<tr><th>Measure attribution</th><td>{_esc(c.measure_attribution)} — "
                f"{_esc(c.measure_attribution_note)}</td></tr>"
                "</table>"
                f"<ul>{caveats}</ul>"
            )
    accounts, note = _episode_accounts(settings)
    parts.append("<h2>Episode accounting</h2>")
    if accounts:
        rows = []
        for a in accounts:
            rows.append(
                f"<tr><td>{_esc(a.episode_id)}</td>"
                f"<td>{_esc(a.start.date())} .. {_esc(a.end.date())}</td>"
                f"<td>{a.duration_hours:.0f} h ({a.episode_days} days)</td>"
                f"<td>{a.peak_aqi}</td><td>{a.peak_pm2_5_ugm3} µg/m³</td></tr>"
            )
        parts.append(
            "<table><tr><th>Episode</th><th>Span</th><th>Duration</th>"
            f"<th>Peak AQI</th><th>Peak PM2.5</th></tr>{''.join(rows)}</table>"
        )
    parts.append(f'<p class="small">{note}</p>')
    return "".join(parts)


def _audit_body(settings: Settings) -> str:
    entries, verified = _audit_entries(settings)
    if verified is None:
        return ('<p class="empty">No audit trail yet — no run has recorded '
                "an event.</p>")
    status = ("✔ chain verified — every entry's prev_hash matches the "
              "SHA-256 of the previous line" if verified else
              "✘ CHAIN VERIFICATION FAILED — the trail has been altered "
              "or corrupted")
    rows = []
    for e in entries:
        payload = json.dumps(e.get("payload", {}), default=str)
        if len(payload) > 220:
            payload = payload[:220] + "…"
        rows.append(
            f"<tr><td>{_esc(e.get('ts'))}</td><td>{_esc(e.get('event'))}</td>"
            f"<td><code>{_esc(str(e.get('prev_hash', ''))[:12])}…</code></td>"
            f"<td>{_esc(payload)}</td></tr>"
        )
    return (
        f"<p><strong>Chain verification:</strong> {_esc(status)}</p>"
        "<h2>Latest events (newest first, max 50)</h2>"
        "<table><tr><th>Timestamp (UTC)</th><th>Event</th><th>prev_hash</th>"
        f"<th>Payload</th></tr>{''.join(rows)}</table>"
    )


# ---------------------------------------------------------------------------
# App
# ---------------------------------------------------------------------------


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings.from_env()
    app = FastAPI(title="Delhi Loop Agent — local monitor")

    @app.get("/", response_class=HTMLResponse)
    def status(msg: str | None = None):
        return _page(settings, "Status", _status_body(settings), msg)

    @app.get("/plans", response_class=HTMLResponse)
    def plans(msg: str | None = None):
        return _page(settings, "Plans", _plans_body(settings), msg)

    @app.post("/plans/{plan_id}/approve")
    def approve(plan_id: str, decided_by: str = Form(...)):
        from .gate import GateError, approve_plan
        from .kill_switch import HaltedError

        if not decided_by.strip():
            return RedirectResponse(
                "/plans?msg=" + quote("GATE REFUSED: approver name is required"),
                status_code=303)
        try:
            approve_plan(settings, plan_id, decided_by.strip())
            text = f"APPROVED: {plan_id} by {decided_by.strip()} (recorded in the audit trail)"
        except (GateError, HaltedError, ValueError, FileNotFoundError) as exc:
            text = f"GATE REFUSED: {exc}"
        return RedirectResponse("/plans?msg=" + quote(text), status_code=303)

    @app.post("/plans/{plan_id}/reject")
    def reject(plan_id: str, decided_by: str = Form(...), reason: str = Form(...)):
        from .gate import GateError, reject_plan
        from .kill_switch import HaltedError

        if not decided_by.strip():
            return RedirectResponse(
                "/plans?msg=" + quote("GATE REFUSED: approver name is required"),
                status_code=303)
        try:
            reject_plan(settings, plan_id, decided_by.strip(), reason)
            text = f"REJECTED: {plan_id} by {decided_by.strip()} (recorded in the audit trail)"
        except (GateError, HaltedError, ValueError, FileNotFoundError) as exc:
            text = f"GATE REFUSED: {exc}"
        return RedirectResponse("/plans?msg=" + quote(text), status_code=303)

    @app.get("/results", response_class=HTMLResponse)
    def results(msg: str | None = None):
        return _page(settings, "Results — impact monitoring", _results_body(settings), msg)

    @app.get("/audit", response_class=HTMLResponse)
    def audit(msg: str | None = None):
        return _page(settings, "Audit trail", _audit_body(settings), msg)

    return app


def run_server(settings: Settings, host: str = "127.0.0.1", port: int = 8765) -> None:
    """Start the monitor. Localhost by default — it is a local
    operations surface, not a public service."""
    import uvicorn

    uvicorn.run(create_app(settings), host=host, port=port, log_level="info")
