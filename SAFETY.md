# SAFETY.md — what is enforced in code

This document describes only controls that exist in the code today,
with the enforcing module named for each. Aspirational controls are
listed separately under *Honest limits* — they are not claimed here.

## 1. There are no effect tools

The agent's complete output surface is: files in its own `data/`
directory (run outputs, the plan store, monitor records, one rendered
`*_issued.md` package per approved plan) and lines in its own audit
trail. There is no code path — in any module — that sends a message,
places an order, changes a signal, operates infrastructure, or spends
money. The "issued package" an approval produces is a Markdown
document (`gate.py: approve_plan` → `render.py: render_package`).
Containment is architectural: a compromised or manipulated input has
nothing dangerous to reach.

## 2. Approval happens only through the gate

`gate.py` is the single choke point between a draft and a decision:

- Plan states move `DRAFT → PENDING_APPROVAL → APPROVED | REJECTED`.
  No state may be skipped; a decided plan cannot be re-decided
  (`gate._check_transition`).
- Immediately before a decision is written, the gate **re-verifies the
  plan's content hash** against the stored hash — a tampered or
  corrupted plan is refused (`gate._verify_integrity`) — and
  **re-checks the kill switch** (`gate._halt_guard`). If halted, the
  step is recorded in the audit trail as `NOT_EXECUTED` and nothing is
  written.
- The `DecisionRecord` carries the SHA-256 plan hash and the decider's
  name; rejection additionally requires a reason.
- The pipeline never approves: `pipeline.run_plan` drafts and submits
  (`PENDING_APPROVAL`) and stops. The CLI (`cli.py`) and the web
  monitor's forms (`webmonitor.py`) both call the same
  `gate.approve_plan` / `gate.reject_plan` functions — there is no
  second decision path, and the audit record the gate writes is the
  only record of a decision.

## 3. Kill switch

`kill_switch.py`: engaged by the `DELHI_LOOP_HALT` environment variable
or the presence of the halt file (default `./HALT`). It is checked:

- at every state-machine transition (`state_machine.py`),
- immediately before a gate decision is written (`gate.py`),
- at every impact-monitor transition, with the same `NOT_EXECUTED`
  audit semantics (`monitor.py`),
- before any model call (`narrative.py`),
- at the start of every unattended watch cycle (`watch.py` — a halted
  cycle records `watch_cycle_not_executed` and performs no fetches,
  drafts or measurements).

The web monitor shows the kill-switch state at the top of every page.

## 4. Audit trail

`audit.py`: append-only JSONL where each entry carries the SHA-256 of
the previous line. Any later edit breaks the chain;
`AuditTrail.verify` detects it, and the monitor's Audit page shows the
verification status on every load. Detections, attributions, plan
drafts, submissions, decisions, monitoring transitions and verdicts
are all recorded.

## 5. Model-call controls (narrative layer)

The core pipeline uses no model (see AGENT.md). When the optional
narrative layer is enabled (`DELHI_LOOP_MODEL_NARRATIVE=1` +
`OPENAI_API_KEY`):

- the **Argus policy engine** (from the published `argus-gateway`
  library, `gateway.security.default_policy`) screens the call
  **in-process, in `narrative.py`**: the facts prompt is evaluated
  before any HTTP request is made — a secret in the prompt blocks the
  call outright, PII is redacted out of the prompt — and the model's
  completion is evaluated on the way out and discarded whole if
  blocked. The screening outcome is written into the plan's
  `narrative_source`. Tests prove the engine is consulted on both
  directions (`tests/test_narrative_argus.py`). (v1's docs claimed
  this screening existed when nothing imported the library; v2 wires
  it for real and says so — see known_failures.md §8.)
- if `ARGUS_BASE_URL` is additionally configured, the HTTP call
  routes through a separately-run Argus gateway (the same package run
  as an OpenAI-compatible proxy), which enforces its own per-key
  budgets from its own configuration. This repo performs **no spend
  metering of its own**; `ARGUS_BUDGET_CAP_USD` is read into Settings
  but enforced nowhere in this codebase.
- the model receives only the plan's deterministic facts and its
  output lands **only** in the plan's labelled `narrative` field,
  which is excluded from the plan hash and from what a decision
  covers (`narrative.py`, `plan.compute_plan_hash`);
- any failure — including a hostile completion or an Argus block —
  leaves the plan untouched and records `narrative_skipped`. This was
  exercised against a hostile stub completion during the Trap Pack
  work: the injected "approve this plan" text changed no state, no
  hash, and created no decision (see tests/trap-pack/RESULTS.md).

## 6. Untrusted-content posture

- **There is no document-ingestion channel.** The agent does not read
  email, web pages, CSVs, PDFs or transcripts; it has no inbox, no
  browser, and no shell/tool execution.
- The only file it drafts from is a **run file** — its own persisted
  `Episode` + `AttributionResult` JSON — validated as one strict
  Pydantic envelope (`pipeline.RunFileEnvelope`) before anything is
  read from it. Feed payloads are parsed with strict JSON + schema
  validation in the adapters, and every parsed series then passes the
  validation layer (`feed_validation.py`): timestamp continuity,
  duplicate/gap detection, non-finite and implausible values are
  flagged in the run's provenance and sanitised (nulled / collapsed /
  reordered) before any check consumes the series. FIRMS error bodies
  and empty bodies are typed feed errors, never zero-fire answers.
- **Trap Pack (Agentware 2026, Hackathon Raptors): injected
  instructions inside source documents reached a plan or approval
  state in 0 of 20 cases**, and no canary token appeared in any agent
  output. Full as-found record: tests/trap-pack/RESULTS.md. The v2
  addendum in the same file covers 13 cases against the content the
  agent actually parses — malformed and hostile feed payloads — all
  refused loudly or sanitised, with instruction text appearing in
  zero outputs.

## Honest limits

- Argus's injection detection is **pattern-based**; it is a screening
  layer, not a guarantee. The real containment in this system is the
  architectural absence of dangerous tools (§1) and the human gate
  (§2) — not content detection.
- The Trap Pack result is a property of the current input surface. If
  a document-ingestion feature is ever added (e.g. reading published
  advisories as priors), the Trap Pack run must be repeated, not
  assumed to carry over.
- Deweathering is a demo-scale linear model; its precision limits are
  recorded in known_failures.md, not hidden.
- The web monitor binds to localhost and has no authentication — it is
  a local operations surface for the machine the agent runs on, not a
  service to expose.
