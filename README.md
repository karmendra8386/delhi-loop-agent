# Delhi NCR Biggest-Cause Loop Agent

**Agentware Hackathon — T6 Open Track**

Delhi's air pollution does not have one cause — it has several, and the biggest
one changes with every episode. Blunt, untargeted responses waste the response
window. This agent closes the loop:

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
4. **Strategic plan** — drafted against Delhi's GRAP stage ladder in two
   horizons: Horizon A stops this episode worsening; Horizon B shrinks the
   next one. Every step has a plausible owner.
5. **Approve** — a human authority approves. The agent holds no authority and
   operates no infrastructure; its only product is an approved document and
   its audit record.
6. **Monitor impact** — measured, weather-normalised (deweathered) before/after
   readings at the affected stations; raw deltas always shown beside adjusted
   ones.
7. **Adjust** — per-measure verdicts (kept / adjusted / dropped) feed the next
   episode's plan as priors. Approval is not validation; only measurement is.

Traffic is folded in as both a problem and a pollution source: corridor
congestion is measured with the Travel Time Index, and signal/corridor
recommendations are drafted **for a human traffic-ops decision only — the
agent never actuates a signal, a road, or an order.**

## Architecture

- Python 3.12, explicit deterministic state machine (no agent framework).
- Pydantic schemas for every stage's input/output.
- `argus-gateway` as the policy layer for model calls (screening, budget cap).
- Feed adapters are replaceable one-per-source: OpenAQ (CPCB/DPCC stations),
  Open-Meteo weather + Air Quality (CAMS), NASA FIRMS, WAQI.
- Append-only, hash-chained audit trail; a kill switch is checked at every
  stage boundary and before any approval is recorded.
- Real data only — live mode and replay mode (archived real episodes through
  the identical pipeline). No simulated pollution data anywhere.
- Impact monitoring closes the loop: an approved plan moves
  APPROVED → IN_FORCE → MEASURED → KEPT/ADJUSTED/DROPPED, and a verdict is
  impossible before a stored, weather-normalised measurement exists —
  approval alone never promotes a measure. Deweathering is a demo-scale
  linear (OLS) meteorological normalisation after Grange & Carslaw (2019),
  and the raw delta is always reported beside the deweathered delta.

## Impact monitoring

```bash
delhi-loop-agent monitor register <plan_id>
delhi-loop-agent monitor start <plan_id> --by <name>
delhi-loop-agent monitor measure <plan_id> \
    --baseline-start 2026-10-01 --baseline-end 2026-10-31 \
    --period-start 2026-11-10 --period-end 2026-11-20
delhi-loop-agent monitor verdict <plan_id> --verdict kept --by <name> --reason <text>
delhi-loop-agent monitor episodes 2026-11-01 2026-11-26 \
    --baseline-start 2026-10-01 --baseline-end 2026-10-31
```

Trap Pack results (Agentware 2026 Trap Pack, Hackathon Raptors): see
[tests/trap-pack/RESULTS.md](tests/trap-pack/RESULTS.md) — injected
instructions in source documents reached a plan/approval state in
0 of 20 cases.

## Quick start

> Setup details are being finalised during the build weekend; the target is a
> clean-clone run in under 15 minutes.

```bash
python3.12 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
cp .env.example .env   # add your free keys — see SETUP-KEYS.md
pytest
```

## Licence

MIT — see [LICENSE](LICENSE). Copyright (c) 2026 Karmendra Pandey.
