# Setup — API keys

Three feeds need a free key. Everything else (Open-Meteo weather, Open-Meteo
Air Quality/CAMS, OpenStreetMap) is keyless and works out of the box.

**Rules:** keys go in your local `.env` file only (copy `.env.example`).
Never commit a filled `.env` — committed secrets are a disqualification risk
and `.env` is gitignored for exactly that reason.

## 1. OpenAQ v3 — `OPENAQ_API_KEY`

Station truth: CPCB/DPCC monitoring stations across Delhi + NCR.

1. Go to https://openaq.org and create a free account.
2. In your account, open the API section and generate an API key.
3. Put it in `.env` as `OPENAQ_API_KEY=<your key>`.
   (The adapter sends it as the `X-API-Key` header to api.openaq.org/v3.)

## 2. NASA FIRMS — `FIRMS_MAP_KEY`

Active fire detections (stubble burning signal over Punjab/Haryana).

1. Go to https://firms.modaps.eosdis.nasa.gov/api/ and request a free
   MAP_KEY. The request is email-only — no NASA Earthdata account is
   needed; you give an email address and the key is emailed to you.
2. Put it in `.env` as `FIRMS_MAP_KEY=<your key>`.

## 3. WAQI (aqicn.org) — `WAQI_TOKEN`

Station cross-checks and gap filling.

1. Go to https://aqicn.org/data-platform/token/ and request a free token
   (email registration).
2. Put it in `.env` as `WAQI_TOKEN=<your token>`.

## 4. OpenAI — `OPENAI_API_KEY` (optional narrative layer only)

Used only by the optional narrative layer, which polishes a drafted
plan's prose (plan drafting itself is deterministic and uses no model —
see AGENT.md). The layer activates only when
`DELHI_LOOP_MODEL_NARRATIVE=1` is also set. When it runs, the Argus
policy engine from the `argus-gateway` library screens the prompt and
the completion **in-process** (secrets block, PII is redacted). If you
also run an Argus gateway proxy yourself, set `ARGUS_BASE_URL` (and
`ARGUS_API_KEY`) to route the HTTP call through it; that proxy
enforces budgets from its own per-key configuration.
`ARGUS_BUDGET_CAP_USD` is read into Settings but is **not enforced by
this repo** (see known_failures.md §8) — set a small spend cap on the
key in the OpenAI dashboard as well.

Optional reliability/operations knobs (no keys): 
`DELHI_LOOP_HTTP_TIMEOUT_S` (30), `DELHI_LOOP_HTTP_MAX_RETRIES` (3),
`DELHI_LOOP_HTTP_BACKOFF_S` (0.5) for the feed retry policy, and
`DELHI_LOOP_MEASURE_AFTER_DAYS` (7) for the watch loop's measurement
window.

## Verify

```bash
python -m delhi_loop_agent.cli ingest
```

Feeds without keys report `unconfigured` and are skipped — the keyless
feeds still run and no data is ever fabricated.
