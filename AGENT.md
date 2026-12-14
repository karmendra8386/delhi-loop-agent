# AGENT.md — stack declaration

**Project:** Delhi NCR Biggest-Cause Loop Agent (Agentware Hackathon, T6 Open Track)
**Author:** Karmendra Pandey · **Licence:** MIT (see [LICENSE](LICENSE))

## Stack

| Layer | Choice |
| --- | --- |
| Language | Python 3.12 |
| Orchestration | Explicit deterministic state machine (`src/delhi_loop_agent/state_machine.py`) — no agent framework |
| Schemas | Pydantic v2 for every stage's input/output (`schemas.py`) |
| Model-call policy screening | `argus-gateway==0.1.2` (published on PyPI) — its policy engine (`gateway.security.default_policy`) is called **in-process** by `narrative.py` around the optional narrative call (prompt screened in, completion screened out). Optionally, the HTTP call can also be routed through a separately-run Argus proxy via `ARGUS_BASE_URL` |
| HTTP | httpx (feed adapters, one per source, replaceable) behind one shared retry/timeout policy (`adapters/base.py`) |
| Feed validation | `feed_validation.py` — timestamp-continuity + value-sanity checks and sanitisation for every parsed series; records travel in run files |
| Unattended operation | `watch.py` — one full cycle (fetch → analyse → draft → submit → due measurements) per invocation, built for cron/systemd; never approves, never verdicts |
| Web monitor | FastAPI 0.165 + uvicorn 0.54, server-rendered HTML, localhost only (`webmonitor.py`) |
| Storage | Local files only: JSON plan store + monitor records under `data/`, append-only hash-chained JSONL audit trail under `audit/` |
| Tests | pytest (120 tests) |

## Model declaration (exact)

**The core pipeline is deterministic and uses NO model.** Detection,
attribution signal checks, ranking, plan drafting, the approval gate,
deweathering and verdicts are plain code over the feed data — they run
identically with no API key of any kind.

An **optional narrative layer** exists (`narrative.py`): it polishes a
plan's prose from the plan's own deterministic facts. It activates
**only** when `DELHI_LOOP_MODEL_NARRATIVE=1` **and** `OPENAI_API_KEY`
are both set. When it runs, the Argus policy engine from the
`argus-gateway` library screens the prompt in-process before any HTTP
call (secrets block the call; PII is redacted) and screens the
completion on the way out (a blocked completion is discarded); the
screening outcome is recorded in the plan's `narrative_source`. If
`ARGUS_BASE_URL` is also configured, the HTTP call itself routes
through a separately-run Argus proxy. The narrative writes only into
the plan's labelled `narrative` field (excluded from the plan hash
and from what a decision covers), and is **currently INACTIVE** in
this deployment. No result in this repo depends on it.

## Data sources

| Source | What it provides | Key |
| --- | --- | --- |
| Open-Meteo Air Quality (CAMS) | Hourly PM2.5/PM10/NO₂/SO₂/dust/AQI for Delhi + 4 NCR cities; historical range pulls for replay | **None (keyless)** |
| Open-Meteo weather + archive | Temperature, wind, boundary-layer height, humidity; archive for replay/deweathering | **None (keyless)** |
| OpenAQ v3 (CPCB/DPCC stations) | Station-level readings — the station-truth layer; station night series feed the waste-burning check and station SO₂ corroborates the industry check | Free key: `OPENAQ_API_KEY` (see SETUP-KEYS.md) |
| NASA FIRMS | Active-fire detections (stubble-burning check) | Free key: `FIRMS_MAP_KEY` |
| WAQI (aqicn) | Station cross-check / gap filling — **not yet active in this deployment** (token pending) | Free token: `WAQI_TOKEN` |
| Published record (bundled priors) | TERI–ARAI, CAQM synthesis, IITM DSS readings, Rouse Avenue supersite findings — cited priors, not polled | n/a |

Keyed adapters **refuse loudly** when their key is missing, and the
affected cause is reported `NO_DATA` / unassessed — never guessed.
Sentinel-5P is excluded (gated). Real data only: live mode and replay
mode (archived real episodes) run the identical pipeline; there is no
simulated pollution data anywhere in this project.

## What the agent can and cannot do

It can: read the feeds above, detect episodes, rank causes, draft a
GRAP-tied strategic plan, record a human's approval decision through
the gate, and monitor measured impact. It cannot: send anything, actuate
anything, spend anything, or approve its own plans. See SAFETY.md.
