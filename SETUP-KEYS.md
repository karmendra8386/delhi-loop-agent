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

## 4. OpenAI — `OPENAI_API_KEY` (for later phases)

Used only by the optional narrative layer, which polishes a drafted
plan's prose (plan drafting itself is deterministic and uses no model —
see AGENT.md), routed through the Argus policy layer with a hard budget
cap (`ARGUS_BUDGET_CAP_USD`).
Set a small spend cap on the key in the OpenAI dashboard.

## Verify

```bash
python -m delhi_loop_agent.cli ingest
```

Feeds without keys report `unconfigured` and are skipped — the keyless
feeds still run and no data is ever fabricated.
