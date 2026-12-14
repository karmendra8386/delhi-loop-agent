# Traces — real run artifacts

Reviewers asked (Agentware 2026 AI review, Dec 2026): *commit real run
artifacts so we can see what the agent saw and decided on live
episodes.* This folder is that. Everything here is a real artifact of
a real run against the live feeds — nothing is simulated, regenerated
or hand-written. (`data/` stays gitignored for day-to-day runs; these
were selected, checked for secrets, and committed deliberately.)

The run files' internal `raw_refs` name the original `data/…` paths
the payloads were persisted under during the run. In this folder the
same payloads live under each episode's `inputs/` with the **same
filenames**, and each episode's `manifest.json` maps them explicitly.

## 2026-11-27_DEL-20261127T23Z/ — episode DEL-20261127T23Z

Delhi rolling 24-h CPCB AQI 345.7 (Very Poor, GRAP Stage II), 68 h
persistence, weather-amplifier severity 0.93.

- `run-unkeyed.json` — the day's first live run (18:51 UTC), **before
  any API keys were configured**. This is the degraded-mode trace:
  stubble burning and waste burning are `no_data` — reported
  *unassessed, not absent* — because FIRMS and OpenAQ were unreachable
  without keys. Traffic still ranked #1 on the CAMS NO₂ signature.
- `run-keyed-stations.json` — the same episode re-run at 21:41 UTC
  with OpenAQ + FIRMS keys set and station series wired in. FIRMS
  returned a header-only CSV (0 detections — see
  `inputs/20261127T214113Z_fires_punjab_haryana.json`), so stubble
  burning was assessed and **not supported**; the waste-burning check
  consumed night series from 12 OpenAQ stations and found a uniform
  citywide rise (trapping), so it was **not supported** either;
  industry was supported and corroborated by station SO₂.
- `plan-PLAN-DEL-20261127T23Z-v1.json` — the plan drafted from the
  earlier run and submitted through the gate. Status at commit time:
  `pending_approval`, `decision: null` — no human has decided it, and
  the agent cannot decide it itself.
- `inputs/` — the raw feed payloads this run consumed: CAMS hourly
  series for all five NCR cities, Delhi weather, the FIRMS CSV
  payload, and the 12 OpenAQ station payloads (each holds the location
  record plus the raw pm25/so2 sensor-hours responses). One omission,
  stated plainly: the OpenAQ *locations listing* response (~375 KB,
  mostly long-dead stations) is not included; the selected stations'
  own payloads are.

## 2026-11-28_DEL-20261128T23Z/ — episode DEL-20261128T23Z

Delhi AQI 348.9 (Very Poor, GRAP Stage II), 73 h persistence.

- `run-keyed-stations.json` — the 11:33 UTC live run. Same feeds, one
  day later, and the evidence **discriminates**: the waste-burning
  check found localised night spikes at 3 of 12 stations — Wazirpur,
  Punjabi Bagh, and Sector-125 Noida (night peak 992 µg/m³ against a
  140 µg/m³ peer mean) — and reported waste burning **supported**,
  ranked #2; the drafted plan added a night-patrol step aimed at
  those locations. Stubble burning again not supported (0 FIRMS
  detections). Traffic #1 again.
- `plan-PLAN-DEL-20261128T23Z-v1.json` — the plan drafted from this
  run; `pending_approval`, undecided.
- `inputs/` — the raw payloads, same layout as Nov 27.

These two episodes are the replay fixtures for the attribution
validation harness (`validation/validate_attribution.py`): it rebuilds
the inputs from `inputs/`, re-runs the attribution rules, and checks
the outputs against the recorded attributions and the recorded station
evidence.

## 2026-12-14_watch-cycle/

- `run-no-episode.json` — output of one live `delhi-loop-agent watch`
  cycle (the v2 unattended loop) run on 2026-12-14 for verification:
  22 feed series fetched, validated and sanitised (see the
  `feed_validation` provenance block — it flags, among other things,
  the two forecast hours at the tail of the CAMS live window), no
  episode at the tail of the series, so no plan was drafted and no
  measurement was due. A cycle that finds nothing still leaves a
  trace.

## audit-log.jsonl

The complete hash-chained audit log from the first live run
(2026-11-27) through the 2026-12-14 watch cycles: detections,
attributions, plan drafts, submissions, the demonstration-copy gate
decisions made during the demo filming (plan ids containing `DEMO`),
feed-validation records and the watch-cycle events. Verify it with
`AuditTrail.verify` (see `src/delhi_loop_agent/audit.py`).

**Disclosure — the chain forks at line 41, and the log is published
as-is anyway.** Lines 1–40 verify as one chain. Line 41
(`watch_no_episode`, from the 2026-12-14 watch cycle) chains to line
38 instead of line 40: the watch cycle held one `AuditTrail` instance
while `run_live` wrote through a second, and the first instance
chained onto its stale tail. No entry is missing and no content was
altered — the events are all present, in order, with their payloads —
but the hash chain has two heads from that point, so whole-file
verification fails. Rewriting the log to hide this would defeat the
chain's purpose, so it stands as the evidence of the bug. The bug is
fixed in v2 (`AuditTrail.record` refreshes the tail hash before
appending; regression tests in `tests/test_audit_chain.py`), and
`known_failures.md` §11 records it. The entries after the fork
(lines 42+, the second watch cycle, run under the fixed code) chain
correctly again — the same interleaving that forked at line 41 now
links onto the true tail.

## Secret hygiene

Before committing, every file in this folder was scanned for the
actual values of the deployment's API keys (and for key-shaped
strings): no key material is present. Feed payloads never contain
keys — keys travel in request headers/URLs, which are not persisted;
the FIRMS raw payload stores only the CSV body.
