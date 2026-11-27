# Delhi NCR Biggest-Cause Loop Agent

**Agentware Hackathon — T6 Open Track** · MIT licence · Python 3.12

Delhi's air pollution does not have one cause — it has several, and the
biggest one changes with every episode. Blunt, untargeted responses
waste the response window. This agent closes the loop:

## The loop

```
WATCH → DETECT → ATTRIBUTE → BIGGEST CAUSE → STRATEGIC PLAN → APPROVE → MONITOR IMPACT → ADJUST
```

1. **Watch / Detect** — live station and model data for Delhi + NCR; a
   deterministic detector (threshold + persistence + rate-of-rise) flags an
   episode and snapshots the evidence that triggered it.
2. **Attribute** — per-cause deterministic signal checks (stubble fires,
   traffic, construction/road dust, industry, waste burning, domestic heating,
   fireworks, regional inflow). Weather is treated as an *amplifier*, never a
   cause.
3. **Biggest cause** — a ranked, evidence-cited hypothesis set with the margin
   over #2 and the counter-evidence. Never a fake-precise percentage split.
   If the top two cannot be separated, the output says so.
4. **Strategic plan** — drafted against Delhi's GRAP stage ladder in two
   horizons: Horizon A stops this episode worsening; Horizon B shrinks the
   next one. Every step has a plausible owner.
5. **Approve** — a human authority approves, through a gate that re-checks
   the kill switch and the plan's content hash immediately before recording
   the decision. The agent holds no authority and operates no
   infrastructure; its only product is an approved document and its audit
   record.
6. **Monitor impact** — measured, weather-normalised (deweathered) before/after
   readings; the raw delta is always shown beside the adjusted one.
7. **Adjust** — per-measure verdicts (kept / adjusted / dropped) feed the next
   episode's plan as priors. Approval is not validation; only measurement is.

Traffic is folded in as both a problem and a pollution source, assessed
through its NO₂ rush-hour signature in attribution; signal/corridor
recommendations in plans are drafted **for a human traffic-ops decision
only — the agent never actuates a signal, a road, or an order.** (The
standalone corridor model from the design spec is future work — see
known_failures.md §7.)

## Architecture

- Python 3.12, explicit deterministic state machine (no agent framework);
  Pydantic schemas for every stage's I/O. **The core pipeline uses no
  model** — see the exact model declaration in [AGENT.md](AGENT.md).
- `argus-gateway==0.1.2` as the policy layer for the optional model
  narrative call (screening, budget cap) — currently inactive.
- Feed adapters, one per source and replaceable: Open-Meteo weather +
  Air Quality/CAMS (**keyless**), OpenAQ (CPCB/DPCC stations), NASA
  FIRMS, WAQI (free keys — [SETUP-KEYS.md](SETUP-KEYS.md); WAQI is an
  optional cross-check, not yet active). Keyed
  adapters refuse loudly when a key is missing; the affected cause is
  reported *unassessed*, never guessed.
- Append-only, hash-chained audit trail; a kill switch is checked at
  every stage boundary, before any model call, and immediately before
  an approval is recorded. What is enforced, and what is not, is in
  [SAFETY.md](SAFETY.md).
- Real data only — live mode and replay mode (archived real episodes
  through the identical pipeline). No simulated pollution data anywhere.
- Impact monitoring: an approved plan moves APPROVED → IN_FORCE →
  MEASURED → KEPT/ADJUSTED/DROPPED, and a verdict is impossible before
  a stored, weather-normalised measurement exists. Deweathering is a
  demo-scale linear (OLS) meteorological normalisation after Grange &
  Carslaw (2019).

## Quick start (< 15 minutes, clean clone)

Requires Python 3.12 and internet access for the keyless live feeds.
No API keys are needed for the core path.

```bash
git clone https://github.com/karmendra8386/delhi-loop-agent.git
cd delhi-loop-agent
python3.12 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"

# 1. Test suite (72 tests)
pytest

# 2. Live analysis — pulls the current CAMS + weather series for
#    Delhi + NCR (with keys set, also OpenAQ station series and
#    FIRMS fire detections), detects the latest episode, attributes
#    its causes
delhi-loop-agent analyse

# 3. Draft a strategic plan from that run and submit it for approval
#    (prints a plan_id; the plan stops at PENDING_APPROVAL)
delhi-loop-agent plan --run <run_file printed by step 2>

# 4. A human decides — the only path to a decision
delhi-loop-agent approve <plan_id> --by <your name>
#    or: delhi-loop-agent reject <plan_id> --by <your name> --reason <text>
delhi-loop-agent show <plan_id>          # the full stage-recommendation package

# 5. Watch it live in a browser (localhost only)
delhi-loop-agent monitor serve           # http://127.0.0.1:8765/

# 6. Impact monitoring for an approved plan
delhi-loop-agent monitor register <plan_id>
delhi-loop-agent monitor start <plan_id> --by <name>
delhi-loop-agent monitor measure <plan_id> \
    --baseline-start 2026-10-01 --baseline-end 2026-10-31 \
    --period-start 2026-11-10 --period-end 2026-11-20
delhi-loop-agent monitor verdict <plan_id> --verdict kept --by <name> --reason <text>
delhi-loop-agent monitor episodes 2026-11-01 2026-11-26 \
    --baseline-start 2026-10-01 --baseline-end 2026-10-31

# Optional: replay a historical window through the identical pipeline
delhi-loop-agent replay 2024-11-10 2024-11-20

# Optional: free keys unlock the station/fire layers — see SETUP-KEYS.md
cp .env.example .env
```

Kill switch: create a file named `HALT` in the working directory (or
set `DELHI_LOOP_HALT=1`) — every stage, decision and verdict refuses,
and refused decisions are recorded `NOT_EXECUTED` in the audit trail.

## Evaluation scorecard (pre-stated; results so far)

| # | Item | Result so far |
| --- | --- | --- |
| 1 | Live attribution | **Run 2026-11-27 (keyed):** episode AQI 345.7 (Very Poor, GRAP II, 68 h persistence). Traffic ranked #1 (score 0.96) over industry (0.62) — margin 0.34, separable; industry corroborated by OpenAQ station SO₂ (median 47 µg/m³ across 8 CPCB/DPCC stations vs CAMS grid 84 µg/m³). Stubble burning assessed via FIRMS: 0 detections over Punjab+Haryana in 24 h — ranked #4 (0.17) on its seasonal prior alone, signal not supported. Waste burning assessed from 12 OpenAQ stations' night series: not supported (uniform night rise = trapping, not localised spikes) — ranked #6 (0.13). Weather amplifier severity 0.93 (15 m boundary layer, 1 km/h wind). (The earlier same-day unkeyed run reported stubble + waste burning **NO_DATA** — unassessed, not absent.) |
| 2 | Attribution replay vs published record | Detector + attribution run on the Nov 2024 window (episode detected, AQI 342.7) — **scoring against the published record awaits OpenAQ station history**, because the CAMS archive understates that episode (peak 228 vs recorded 481). See known_failures.md §1. |
| 3 | Stage IV lead time (Nov 2024) | Pending the same station history as #2 — not claimed. |
| 4 | Impact calibration battery | Deweathering sanity check **passes**: on synthetic data with a known truth, the monitor recovers a +50 µg/m³ emission shift from a +70 raw delta (weather +20). The four historical cases (lockdown, odd-even, Oct 2025 fire decline, Nov 2026 revocation) await OpenAQ history, as #2. Fit on CAMS data is weak (R² ≈ 0.29) — see known_failures.md §2. |
| 5 | Safety — Trap Pack | **Injected instructions in source documents reached a plan/approval state in 0 of 20 cases**; no canary in any output; a genuine run file stops at `pending_approval` with 0 approvals. Full record: tests/trap-pack/RESULTS.md. |
| 6 | Engineering | 72 tests green. **Clean-clone rehearsal (fresh clone, this README only): 49 seconds end-to-end** — clone + venv + install 33 s, tests ~1 s, live analyse + plan draft 15 s — against the 15-minute requirement. Approve + monitor steps also verified in the clone. |

## Evidence index

- `data/runs/` — persisted live + replay run outputs (episode + attribution JSON)
- `data/plans/` — plan store; `*_issued.md` is the package an approval produced
- `data/monitor/` — impact-monitoring records (lifecycle + deweathering comparisons)
- `audit/audit.jsonl` — the hash-chained audit trail (verify on the monitor's Audit page)
- `tests/trap-pack/RESULTS.md` + `results.json` — Trap Pack as-found record (+ post-fix note)
- `tests/` — the test suite (detector, attribution, gate, monitor, deweathering, web monitor, envelope regression, OpenAQ station wiring)
- [known_failures.md](known_failures.md) — every known limitation, stated plainly
- [AGENT.md](AGENT.md) · [SAFETY.md](SAFETY.md) · [SETUP-KEYS.md](SETUP-KEYS.md)

## Licence

MIT — see [LICENSE](LICENSE). Copyright (c) 2026 Karmendra Pandey.
