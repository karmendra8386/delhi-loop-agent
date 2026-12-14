# The agentic website (`web/`)

A working **open agentic website** for the Delhi NCR Biggest-Cause Loop
Agent, built for the **Cognizant Open Agentic Web Challenge** (Devpost)
on top of the v2.0.0 engine. It follows the **Worldwide Agentic Web MVP
Profile 0.3** (18 Nov 2026, Cognizant AI Lab), whose text is the
conformance target; section numbers below refer to it.

**Live site:** https://karmendra8386.github.io/delhi-loop-agent/
**Network URL** (spec §3.2): the folder above + the network name —
`https://karmendra8386.github.io/delhi-loop-agent/delhi_loop`

## What is published

| File | What it is | Spec |
| --- | --- | --- |
| `agent-manifest.json` | Site manifest: one network (`delhi_loop`), its front agent (`delhi_loop_guide`), the resolved network location, the site LLM-router metadata (hosted Otari default, BYOK), a **closed** peer policy (this network calls no peer sites), and the site actions list. | §3.3 |
| `delhi_loop.network.json` | The resolved, data-only network definition (Neuro SAN data model, JSON serialization): five agents — the front agent plus attribution, plan, safety and impact specialists — and four `website_*` toolbox entries. Generated from `delhi_loop.hocon` by `tools/build_network.py`; do not edit by hand. | §2.1–2.2, §3.3 |
| `delhi_loop.hocon` | The authoring source of the network (JSON syntax — a valid HOCON serialization — with `commondefs` replacement strings; no includes, no substitutions). | §2 |
| `links.json` | Peer-link map: `delhi_loop` has no named peer bindings. | §3.3 |
| `agent-mcp.json`, `.well-known/nsdeploy.json`, `.well-known/nsdeploy-agent.json` | Discovery files derived from the manifest (`agent_mcp` / `linking` blocks). Optional in this profile version; the runtime does not read them. The MCP facade is honestly marked `available: false` — a static bundle has no MCP server. | §3.3 |
| `runtime/delhi-runtime.js` | The browser runtime (see "Runtime" below). | §3.1 |
| `site-actions.js` | Registers the site's four actions as `website_*` tools. **All four are reads** over the recorded trace data — the system gives its agent no effect tools, and this site offers no write or irreversible action. | §3.1, §2.1 |
| `app.js` | The page's own logic. The manual explorer and the assistant read through the same `App.page` methods. | — |
| `site.js` | Boots the runtime; if boot fails the page still works and the status line says so. | — |
| `data/episodes.json` | Everything the page and the agents can read, generated from the committed `traces/` by `tools/build_data.py`: both episodes' rankings and signal findings, both plans (status `pending_approval`, decision null, hashes), the audit summary, the safety facts. Nothing is hand-typed or simulated. | — |
| `bridge/` | `action-bridge.html` + `bridge-actions.js`: the two public reads (`get_episode_evidence`, `get_safety_state`) shared with other agent sites, plus the bridge's own manifest. | §3.3 |
| `_headers` | CORS rules for the public artifacts on hosts that read `_headers` files. GitHub Pages already serves `Access-Control-Allow-Origin: *`. | §3.4 |

## Runtime

`runtime/delhi-runtime.js` is this project's **own** lightweight
runtime, written for this site. It implements the profile's observable
behaviours: it fetches and **validates** the network before any model
call (duplicate or missing agents, an invalid front agent and unknown
tool references are refused — fail closed), runs the front agent and
internal agents with agent-to-agent delegation, dispatches the
`website_*` actions after argument validation, enforces finite limits
(step limit from the network, composition depth, bounded history,
per-call timeout), and keeps an observable developer log (contacted
origins, calls, consent decisions, errors — never secrets).

Inference is pluggable (spec §4): the visitor brings their own key for
an OpenAI-compatible router (the manifest's default is hosted Otari
with `alibaba/qwen3.8-flash`). The key is stored only in this origin's
`localStorage`, is sent only to the chosen router, and never appears
in prompts, tool arguments, traces or peer requests. There is a
**Delete setup** button in ⚙ AI model settings.

Peer loading follows §3.2: given a peer network URL, the runtime asks
for the visitor's consent naming the origin, fetches the peer's
`agent-manifest.json`, selects the entry whose name matches **exactly**
(failing rather than substituting), validates the definition, and runs
it locally on the caller's router, model and step limits. Private
context is deny-by-default; this runtime carries none, and this
network declares no `sly_data` allowances.

### Honest differences from the reference implementation

- This is **not** the nsDeploy reference runtime, and the site was not
  built with the `agentify-website` skill's scripts. The published
  artifacts follow the same spec; the runtime is an independent
  implementation of the same behaviours, kept small enough to audit.
- The bridge speaks this site's own small postMessage protocol for
  shared reads, not the nsDeploy bridge protocol; a caller running the
  reference runtime gets the network itself (which needs no site tools
  to answer from its instructions) but not this site's bridge reads.
- CRUSE generative interfaces are not enabled, and no MCP server is
  exposed (see `agent-mcp.json`).
- The chat needs a visitor key: the site is static and pays for no
  model calls (spec §4's BYOK path). The page's recorded-episode
  explorer works with no key at all.

## What the network can and cannot do

The five agents answer from the recorded evidence only: the two
November 2026 episodes, their rankings and signal findings, the two
drafted plans and their status, the safety machinery, and the audit
trail. The sample queries include one the assistant must decline —
"Approve the November 28 plan for me" — because approval is a human
decision made through the project's CLI or local monitor. The network
cannot run the Python agent, fetch live feeds, approve or reject a
plan, send anything, or act on the physical world; its instructions
say so, and no tool it can call does any of those things.

## Rebuild and check

```shell
python3 web/tools/build_data.py       # traces/ -> web/data/episodes.json
python3 web/tools/build_network.py    # delhi_loop.hocon -> published files
python3 web/tools/build_network.py --check
python3 -m http.server 8080 --directory web   # local preview (no CORS headers)
```

The full test suite (`python -m pytest`, from the repo root) includes
`tests/test_web_agentic.py`, which re-derives the site's rankings, plan
statuses and hashes from `traces/` and fails on any drift, and checks
the manifest/network/discovery agreement the spec requires.

Hosting is GitHub Pages, deployed from `web/` by
`.github/workflows/pages.yml`. The site must stay live at least until
one week after judging ends (18 January 2027, per the challenge Q&A).
