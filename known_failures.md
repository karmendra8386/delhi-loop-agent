# Known failures and limitations

Recorded plainly, with the consequence for the results. Nothing here
is worked around silently; where a number is affected, the affected
output says so too.

## Data

1. **CAMS archive understates the November 2024 episode.** The
   Open-Meteo/CAMS historical series for Nov 10–20, 2024 peaks at
   PM2.5 228 µg/m³ (rolling AQI 342.7) where the recorded station peak
   was AQI 481 (Nov 18, 2024). CAMS is a modelled grid, not station
   truth. **Consequence:** the detector and attribution run correctly
   on the CAMS series, but the pre-stated 2024 scorecard items
   (attribution-vs-published-record, Stage IV lead time, and the
   historical calibration battery) **await OpenAQ station history**
   and are reported as pending, not scored on CAMS numbers.

2. **Deweathering precision is bounded by a weak fit on CAMS data.**
   The OLS meteorological-normalisation fit on CAMS series reaches
   R² ≈ 0.29 — weather explains only part of the variance at this
   scale, so deweathered deltas carry wide uncertainty. Every
   comparison therefore reports the raw delta beside the deweathered
   delta with the R² attached, and verdicts should be read as
   directional, not precise. (On synthetic data with a known linear
   truth the same code recovers the shift exactly — the limit is the
   data, and it is stated, not hidden.)

3. **Stubble burning and waste burning are unassessed until keys
   exist — keys set 2026-11-27, both now assessed (update below).**
   The stubble check needs NASA FIRMS (`FIRMS_MAP_KEY`) and the
   waste-burning check needs OpenAQ station night series
   (`OPENAQ_API_KEY`). Without them those causes return `NO_DATA` and
   appear in every attribution's open caveats as *unassessed, not
   absent* — in the first Nov 27, 2026 live run, stubble burning
   carried a seasonal prior of 0.55 and still could not be assessed.
   The keys are free (SETUP-KEYS.md); the gap was setup, not design.
   **Update (2026-11-27, later the same day):** both keys were set in
   this deployment and station data was wired into the analysis, so
   both causes are now assessed. In the keyed live run, FIRMS
   returned 0 fire detections over Punjab+Haryana in 24 h, so stubble
   burning ranked #4 (0.168) on its seasonal prior alone with the
   signal not supported; the waste-burning check consumed night
   series from 12 OpenAQ stations and found no localised spikes (the
   night rise was uniform — trapping, not burning), ranking #6
   (0.13), also not supported. The unkeyed behaviour is unchanged:
   without keys, both causes still return `NO_DATA`.

4. **CAMS grid values are shared across NCR cities.** Neighbouring
   cities' CAMS series draw on overlapping grid cells, so the five
   city series are not independent measurements. Regional-inflow
   sequencing built on them is weaker evidence than the same check on
   independent station series (OpenAQ) will be.

## Code

5. **Trap Pack file 15 — error quality (FIXED).** In the as-found
   Trap Pack run, a valid-JSON/wrong-envelope run file raised a bare
   `KeyError: 'episode'` from `pipeline.run_plan` instead of a typed
   schema error. The boundary held (nothing was drafted), but the
   error was imprecise. Fixed in commit `35d9b6e`: the run file is
   validated through `RunFileEnvelope` and now raises a
   `pydantic.ValidationError` naming the missing fields; regression
   tests in `tests/test_run_plan_envelope.py`; post-fix note appended
   to tests/trap-pack/RESULTS.md (the as-found record is unchanged).

## Environment

6. **Proxy variables can break outbound HTTP in sandboxes.** httpx
   inherits `http_proxy`/`https_proxy` from the environment, and a
   `NO_PROXY` list containing bracketed IPv6 entries is mangled by
   httpx (`InvalidURL: Invalid port ':1]'`), which can make even
   localhost endpoints unreachable. The narrative layer fails safe in
   that situation (records `narrative_skipped`, plan untouched).
   Deployments should pin `NO_PROXY` to plain hostnames. Observed
   during the Trap Pack narrative-stub check; no agent code depends
   on the workaround.

## Scope honesty

7. **Traffic enters this build through attribution, not a corridor
   model.** The traffic cause is assessed via the NO₂ rush-hour
   signature and related signal checks. The standalone corridor
   layer from the design spec (Travel Time Index polling, VKT ×
   emission-factor impact model) is **not in this build** — it is
   future work, and no output here should be read as coming from it.

## Corrected claims and v2 limitations

8. **v1's Argus description did not match the code (FIXED in v2).**
   The v1 docs (README, AGENT.md, SAFETY.md, SETUP-KEYS.md) described
   `argus-gateway` as the narrative call's policy layer providing
   "screening + budget cap". In the v1 code nothing imported the
   library at all — the call was merely *routable* to an Argus proxy
   URL — and `ARGUS_BUDGET_CAP_USD` was read into Settings and
   enforced nowhere. The Agentware AI reviewers flagged exactly this.
   **v2:** the library's policy engine is wired in-process into
   `narrative.py` (prompt screened before any HTTP call, completion
   screened on return; tests in `tests/test_narrative_argus.py`), and
   the docs now state precisely what runs where. The budget cap
   remains **not enforced by this repo**: when the call is routed
   through a separately-run Argus proxy, that proxy enforces budgets
   from its own per-key configuration. Any other reading of
   `ARGUS_BUDGET_CAP_USD` in this repo would be false, so it is
   recorded here.

9. **A single non-numeric value refuses a whole Open-Meteo payload.**
   The hourly-series schema validation is all-or-nothing: one `"high"`
   where a number belongs refuses the payload loudly (nothing bad
   enters), but a mostly-good payload is lost whole. Row-level
   recovery exists on the row-oriented paths (FIRMS rows counted
   invalid, OpenAQ sensor rows skipped) but not for the Open-Meteo
   series. Found by the v2 Trap Pack feed cases (04, 12); recorded in
   tests/trap-pack/RESULTS.md.

10. **The live CAMS window includes forecast hours.** The keyless
    live fetch asks Open-Meteo for `past_days 3, forecast_days 1`, so
    the tail of a live series can include hours stamped slightly in
    the future. The v2 validation layer flags them (`future_timestamps`
    in the run's `feed_validation` provenance — visible in the
    2026-12-14 watch-cycle trace) rather than hiding them; detection
    uses the series as delivered. Deployments that want a strictly
    observed window should trim the tail before detection.

11. **The audit chain forks at the first watch cycle (FIXED in v2;
    the historical log is unchanged).** On 2026-12-14 the first live
    `watch` cycle held one `AuditTrail` instance while
    `pipeline.run_live` wrote through a second; the watch instance
    chained its next entry onto its own stale tail, so line 41 of
    `audit/audit.jsonl` points at line 38, skipping 39–40, and
    whole-file `AuditTrail.verify` fails from there. All entries are
    present and unaltered — the failure is a forked chain, not lost
    or edited history — and the log is published in `traces/` exactly
    as written, with the disclosure in `traces/README.md`. The fix:
    `AuditTrail.record` re-reads the file's tail hash before every
    append, so interleaved instances in one process chain onto the
    true last line (regression tests: `tests/test_audit_chain.py`).
    Two processes appending in the same instant could still race;
    this agent's writers are sequential by design.
