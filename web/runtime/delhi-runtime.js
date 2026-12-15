// Delhi Loop browser runtime — an original, lightweight implementation of
// the Open Agentic Web MVP Profile 0.3 runtime behaviours (spec sections
// 3.1-3.2, 4, 5). It is NOT the nsDeploy reference runtime: it implements
// the same public artifacts and observable behaviours —
//
//   * fetch agent-manifest.json, resolve and validate the published
//     network definition before any model call (fail closed);
//   * run the front agent and internal agents in the browser, with
//     agent-to-agent delegation, website_* site actions, bounded steps,
//     depth, history and per-call timeouts;
//   * visitor Bring-Your-Own-Key inference against an OpenAI-compatible
//     router: the key stays in this origin's localStorage, is sent only
//     to the selected router, and never appears in prompts, tool
//     arguments, traces or peer requests;
//   * load a peer site's exact named network after explicit visitor
//     consent, running it locally on the caller's router, model and
//     step limits; private context (sly_data) is never forwarded —
//     this runtime carries none;
//   * confirmation owned by the runtime (via the site's dialog) before
//     any action whose effect is "irreversible";
//   * an observable developer log: contacted origins, agent and tool
//     calls, consent decisions and errors, with secrets never logged.
//
// Site actions marked "read" or "write" run after argument validation;
// "irreversible" actions wait for the site's confirmation dialog.

const LIMITS = {
  maxDepth: 3,
  maxHistory: 20,
  callTimeoutMs: 90000,
  maxToolCallsPerStep: 8,
};

const STORE_KEY = "delhi-loop-byok-v1";

function esc(text) {
  return String(text ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
}

export function validateNetwork(network, manifest) {
  const errors = [];
  if (!network || !Array.isArray(network.tools)) {
    return ["network definition has no tools array"];
  }
  const names = network.tools.map((t) => t.name);
  if (new Set(names).size !== names.length) errors.push("duplicate agent names");
  const nameSet = new Set(names);
  const entry = manifest?.networks?.[0];
  if (!entry) errors.push("manifest lists no network");
  if (entry && !nameSet.has(entry.front_man)) {
    errors.push(`front_man ${entry.front_man} is not in the network`);
  }
  for (const agent of network.tools) {
    if ("toolbox" in agent) continue;
    if (!agent.function?.description) errors.push(`${agent.name}: missing function.description`);
    if (!agent.instructions) errors.push(`${agent.name}: missing instructions`);
    for (const ref of agent.tools || []) {
      if (typeof ref !== "string") {
        errors.push(`${agent.name}: non-string tool reference`);
      } else if (
        !nameSet.has(ref) &&
        !ref.startsWith("http://") &&
        !ref.startsWith("https://")
      ) {
        errors.push(`${agent.name}: unknown tool ${ref}`);
      }
      if (ref === agent.name) errors.push(`${agent.name}: an agent must not call itself`);
    }
  }
  return errors;
}

function validateArgs(schema, args) {
  if (!schema) return null;
  const props = schema.properties || {};
  for (const key of schema.required || []) {
    if (!(key in args)) return `missing required argument: ${key}`;
  }
  if (schema.additionalProperties === false) {
    for (const key of Object.keys(args)) {
      if (!(key in props)) return `unexpected argument: ${key}`;
    }
  }
  for (const [key, value] of Object.entries(args)) {
    const spec = props[key];
    if (!spec) continue;
    if (spec.enum && !spec.enum.includes(value)) {
      return `argument ${key} must be one of: ${spec.enum.join(", ")}`;
    }
    if (spec.type === "integer" && !Number.isInteger(value)) return `argument ${key} must be an integer`;
    if (spec.type === "string" && typeof value !== "string") return `argument ${key} must be a string`;
  }
  return null;
}

class ActionRegistry {
  constructor() {
    this.actions = new Map();
  }
  register(definition) {
    if (!definition?.name || typeof definition.execute !== "function") {
      throw new Error("invalid action definition");
    }
    this.actions.set(definition.name, definition);
  }
  get(name) {
    return this.actions.get(name);
  }
}

export class Engine {
  constructor({ base, manifest, network, registry, ui }) {
    this.base = base;
    this.manifest = manifest;
    this.network = network;
    this.registry = registry;
    this.ui = ui;
    this.agents = new Map(
      network.tools.filter((t) => !("toolbox" in t)).map((t) => [t.name, t]),
    );
    this.maxSteps = network.max_steps || 12;
    this.setup = this.loadSetup();
    this.peers = new Map();
  }

  log(kind, detail) {
    this.ui?.log?.(kind, detail);
  }

  loadSetup() {
    try {
      const saved = JSON.parse(localStorage.getItem(STORE_KEY) || "null");
      if (saved) return saved;
    } catch {
      /* ignore */
    }
    return {
      baseUrl: this.manifest.llm_router?.base_url || "",
      model: this.network.llm_config?.model_name || "",
      apiKey: "",
    };
  }

  saveSetup(setup) {
    this.setup = setup;
    localStorage.setItem(STORE_KEY, JSON.stringify(setup));
  }

  deleteSetup() {
    localStorage.removeItem(STORE_KEY);
    this.setup = {
      baseUrl: this.manifest.llm_router?.base_url || "",
      model: this.network.llm_config?.model_name || "",
      apiKey: "",
    };
  }

  toolSchemas(agent) {
    const schemas = [];
    for (const ref of agent.tools || []) {
      if (this.agents.has(ref)) {
        const target = this.agents.get(ref);
        schemas.push({
          type: "function",
          function: {
            name: ref,
            description: target.function.description,
            parameters: target.function.parameters || {
              type: "object",
              properties: { request: { type: "string" } },
              required: ["request"],
            },
          },
        });
      } else if (ref.startsWith("website_")) {
        const action = this.registry.get(ref.slice("website_".length));
        if (action) {
          schemas.push({
            type: "function",
            function: {
              name: ref,
              description: action.description,
              parameters: action.inputSchema || { type: "object", properties: {} },
            },
          });
        }
      } else if (ref.startsWith("http://") || ref.startsWith("https://")) {
        schemas.push({
          type: "function",
          function: {
            name: `peer_${schemas.length}`,
            description: `Call the peer agent network at ${ref} (consent required).`,
            parameters: {
              type: "object",
              properties: { request: { type: "string" } },
              required: ["request"],
            },
            _peerUrl: ref,
          },
        });
      }
    }
    return schemas;
  }

  async callModel(messages, tools) {
    const { baseUrl, model, apiKey } = this.setup;
    if (!baseUrl || !model) {
      throw new Error("No AI model is configured. Open AI model settings and save a provider URL and model first.");
    }
    if (!apiKey) {
      throw new Error("No API key saved. Open AI model settings, paste your key, then Save and start. The key stays in your browser and is sent only to your provider.");
    }
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), LIMITS.callTimeoutMs);
    this.log("router", `${new URL(baseUrl).origin} model=${model}`);
    let response;
    try {
      response = await fetch(`${baseUrl.replace(/\/$/, "")}/chat/completions`, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Authorization: `Bearer ${apiKey}`,
        },
        body: JSON.stringify({
          model,
          messages,
          tools: tools.length ? tools : undefined,
          stream: true,
        }),
        signal: controller.signal,
      });
    } catch (err) {
      clearTimeout(timer);
      throw new Error(
        err.name === "AbortError"
          ? "The model call timed out; nothing was run."
          : `Could not reach the model provider: ${err.message}`,
      );
    }
    if (!response.ok) {
      clearTimeout(timer);
      const text = await response.text().catch(() => "");
      throw new Error(`The model provider refused the call (HTTP ${response.status}). ${text.slice(0, 200)}`);
    }
    // The abort timer stays live while the body streams: a stalled
    // stream aborts the pending read instead of hanging forever, so
    // LIMITS.callTimeoutMs bounds the whole call, not just connect.
    try {
      return await this.readCompletion(response);
    } catch (err) {
      throw new Error(
        err.name === "AbortError"
          ? "The model call timed out; nothing was run."
          : err.message || String(err),
      );
    } finally {
      clearTimeout(timer);
    }
  }

  async readCompletion(response) {
    const contentType = response.headers.get("content-type") || "";
    if (!contentType.includes("text/event-stream")) {
      const data = await response.json();
      return data.choices?.[0]?.message || { content: "" };
    }
    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";
    let content = "";
    const calls = new Map();
    for (;;) {
      const { done, value } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      const lines = buffer.split("\n");
      buffer = lines.pop();
      for (const line of lines) {
        const trimmed = line.trim();
        if (!trimmed.startsWith("data:")) continue;
        const payload = trimmed.slice(5).trim();
        if (payload === "[DONE]") continue;
        let chunk;
        try {
          chunk = JSON.parse(payload);
        } catch {
          continue;
        }
        const delta = chunk.choices?.[0]?.delta || {};
        if (delta.content) content += delta.content;
        for (const call of delta.tool_calls || []) {
          const idx = call.index ?? calls.size;
          const existing = calls.get(idx) || {
            id: call.id || `call_${idx}`,
            type: "function",
            function: { name: "", arguments: "" },
          };
          if (call.id) existing.id = call.id;
          if (call.function?.name) existing.function.name += call.function.name;
          if (call.function?.arguments) existing.function.arguments += call.function.arguments;
          calls.set(idx, existing);
        }
      }
    }
    const message = { role: "assistant", content: content || null };
    if (calls.size) message.tool_calls = [...calls.values()];
    return message;
  }

  async runAgent(name, request, depth, trace) {
    const agent = this.agents.get(name);
    if (!agent) throw new Error(`unknown agent: ${name}`);
    if (depth > LIMITS.maxDepth) {
      return `Error from tool: composition depth limit (${LIMITS.maxDepth}) reached; the call was not run.`;
    }
    const schemas = this.toolSchemas(agent);
    const byName = new Map(schemas.map((s) => [s.function.name, s]));
    const messages = [
      { role: "system", content: agent.instructions },
      { role: "user", content: request },
    ];
    for (let step = 0; step < this.maxSteps; step++) {
      const message = await this.callModel(messages, schemas);
      messages.push(message);
      const calls = (message.tool_calls || []).slice(0, LIMITS.maxToolCallsPerStep);
      if (!calls.length) {
        return message.content || "";
      }
      for (const call of calls) {
        const result = await this.dispatch(agent, call, byName, depth, trace);
        messages.push({
          role: "tool",
          tool_call_id: call.id,
          content: typeof result === "string" ? result : JSON.stringify(result),
        });
      }
      if (messages.length > LIMITS.maxHistory + 2) {
        messages.splice(2, messages.length - LIMITS.maxHistory - 2);
      }
    }
    return "The step limit was reached before the agent finished. Nothing further was run.";
  }

  async dispatch(agent, call, byName, depth, trace) {
    const name = call.function?.name;
    let args = {};
    try {
      args = JSON.parse(call.function?.arguments || "{}");
    } catch {
      return "Error from tool: the tool arguments were not valid JSON; nothing ran.";
    }
    trace.push(`${agent.name} -> ${name}`);
    this.log("call", `${agent.name} -> ${name}`);

    if (this.agents.has(name)) {
      const schemaError = validateArgs(this.agents.get(name).function.parameters, args);
      if (schemaError) return `Error from tool: ${schemaError}`;
      return this.runAgent(name, String(args.request ?? ""), depth + 1, trace);
    }

    if (name?.startsWith("website_")) {
      const action = this.registry.get(name.slice("website_".length));
      if (!action) return `Error from tool: action ${name} is not registered on this site.`;
      const schemaError = validateArgs(action.inputSchema, args);
      if (schemaError) return `Error from tool: ${schemaError}`;
      if (action.effect === "irreversible") {
        const approved = await this.ui.confirmAction({ action, arguments: args });
        if (!approved) return JSON.stringify({ status: "cancelled", note: "The visitor declined; nothing happened." });
      }
      try {
        const result = await action.execute(args);
        return { status: "succeeded", result };
      } catch (err) {
        this.log("error", `${name}: ${err.message}`);
        return `Error from tool: ${err.message}`;
      }
    }

    const schema = byName.get(name);
    if (schema?._peerUrl) {
      try {
        const peer = await this.loadPeer(schema._peerUrl);
        return await peer.runAgent(peer.front, String(args.request ?? ""), depth + 1, trace);
      } catch (err) {
        return `Error from tool: ${err.message}`;
      }
    }

    return `Error from tool: unknown tool ${name}.`;
  }

  // Spec section 3.2: resolve a peer network URL (site base + network
  // name) through the peer's agent-manifest.json, after consent, and run
  // it locally on this caller's router, model and step limits.
  async loadPeer(peerUrl) {
    const clean = peerUrl.replace(/\/$/, "");
    const name = decodeURIComponent(clean.split("/").pop());
    const base = clean.slice(0, clean.length - name.length);
    if (this.peers.has(clean)) return this.peers.get(clean);

    const origin = new URL(clean).origin;
    const consent = await this.ui.consent({
      kind: "network",
      peerOrigin: origin,
      peerLabel: name,
      requestText: `Load the agent network "${name}" from ${origin} and run it in this browser, on your own model and key.`,
    });
    if (consent === "decline") {
      throw new Error(`The user declined contact with ${origin}; the peer network was not loaded.`);
    }
    this.log("consent", `${consent} -> ${origin}`);

    const manifestResponse = await fetch(`${base}agent-manifest.json`);
    if (!manifestResponse.ok) throw new Error(`peer manifest not reachable at ${base}agent-manifest.json`);
    const manifest = await manifestResponse.json();
    const entry = (manifest.networks || []).find((n) => n.name === name);
    if (!entry) throw new Error(`peer site publishes no network named "${name}" exactly; failing rather than substituting another.`);
    const networkResponse = await fetch(new URL(entry.hocon, base).href);
    if (!networkResponse.ok) throw new Error("peer network definition not reachable");
    const network = await networkResponse.json();
    const errors = validateNetwork(network, manifest);
    if (errors.length) throw new Error(`peer network is invalid: ${errors.join("; ")}`);

    // The peer runs with the caller's inference and limits; its own
    // manifest router metadata is informational only, and it receives
    // no key and none of this site's actions (empty registry).
    const peerEngine = new Engine({
      base,
      manifest,
      network,
      registry: new ActionRegistry(),
      ui: this.ui,
    });
    peerEngine.setup = this.setup;
    peerEngine.maxSteps = Math.min(peerEngine.maxSteps, this.maxSteps);
    peerEngine.front = entry.front_man;
    this.peers.set(clean, peerEngine);
    this.log("peer", `loaded ${clean} (front agent ${entry.front_man})`);
    return peerEngine;
  }

  async chat(request, history) {
    const front = this.manifest.networks[0].front_man;
    const trace = [];
    const answer = await this.runAgent(front, request, 0, trace);
    return { answer, trace };
  }
}

async function fetchJson(url) {
  const response = await fetch(url);
  if (!response.ok) throw new Error(`${url} returned HTTP ${response.status}`);
  return response.json();
}

export async function boot(selector, options = {}) {
  const mount = document.querySelector(selector);
  if (!mount) throw new Error(`mount ${selector} not found`);
  const base = options.originUrl || new URL(".", document.baseURI).href;
  const manifest = await fetchJson(new URL("agent-manifest.json", base).href);
  const entry = manifest.networks?.[0];
  if (!entry) throw new Error("manifest lists no network");
  const network = await fetchJson(new URL(entry.hocon, base).href);
  const errors = validateNetwork(network, manifest);
  if (errors.length) {
    throw new Error(`network failed validation: ${errors.join("; ")}`);
  }

  const registry = new ActionRegistry();
  if (manifest.actions?.module) {
    const moduleUrl = new URL(manifest.actions.module, base).href;
    const actionsModule = await import(moduleUrl);
    if (typeof actionsModule.registerActions === "function") {
      actionsModule.registerActions(registry);
    }
  }

  const ui = new ChatUI(mount, { greeting: options.greeting, confirmAction: options.confirmAction });
  const engine = new Engine({ base, manifest, network, registry, ui });
  ui.bindEngine(engine);
  window.__delhiLoop = { engine };
  return engine;
}

class ChatUI {
  constructor(mount, { greeting, confirmAction }) {
    this.mount = mount;
    this.greeting = greeting || "";
    this.confirmAction =
      confirmAction ||
      (async ({ action, arguments: args }) =>
        window.confirm(`Confirm ${action.name} with ${JSON.stringify(args)}?`));
    this.messagesEl = mount.querySelector('[data-ns-slot="chat"]');
    this.settingsEl = mount.querySelector('[data-ns-slot="settings"]');
    this.headerEl = mount.querySelector('[data-ns-slot="header"]');
    this.logEl = null;
    this.history = [];
    this.renderSettings();
    if (this.greeting) this.addMessage("assistant", this.greeting);
  }

  bindEngine(engine) {
    this.engine = engine;
    this.renderSettings();
  }

  log(kind, detail) {
    if (!this.logEl) return;
    const line = document.createElement("div");
    line.textContent = `${new Date().toISOString()} ${kind}: ${detail}`;
    this.logEl.appendChild(line);
  }

  async consent(info) {
    const text =
      `This site wants to contact ${info.peerOrigin} (${info.peerLabel}).\n\n` +
      `${info.requestText}\n\nAllow this contact?`;
    return window.confirm(text) ? "allow" : "decline";
  }

  addMessage(role, text) {
    if (!this.messagesEl) return null;
    const el = document.createElement("div");
    el.className = `ns-msg ns-msg-${role}`;
    el.textContent = text;
    this.messagesEl.appendChild(el);
    this.messagesEl.scrollTop = this.messagesEl.scrollHeight;
    return el;
  }

  renderSettings() {
    if (!this.settingsEl) return;
    const setup = this.engine?.setup || {
      baseUrl: "https://api.otari.ai/api/v1",
      model: "alibaba/qwen3.8-flash",
      apiKey: "",
    };
    this.settingsEl.innerHTML = `
      <details class="ns-settings">
        <summary>⚙ AI model settings (bring your own key)</summary>
        <p class="ns-note">Your key stays in this browser (localStorage for this
        origin) and is sent only to the provider URL below — never to this
        site, other agent sites, prompts or tool arguments. Use a key with a
        spending limit. Delete the setup when you are done.</p>
        <label>Provider URL (OpenAI-compatible)
          <input data-ns="baseUrl" type="url" value="${esc(setup.baseUrl)}">
        </label>
        <label>Model
          <input data-ns="model" type="text" value="${esc(setup.model)}">
        </label>
        <label>API key
          <input data-ns="apiKey" type="password" autocomplete="off"
                 placeholder="${setup.apiKey ? "saved — type to replace" : "paste your key"}">
        </label>
        <div class="ns-settings-buttons">
          <button type="button" data-ns="save">Save and start</button>
          <button type="button" data-ns="delete">Delete setup</button>
        </div>
        <p class="ns-note" data-ns="status"></p>
        <details class="ns-devlog"><summary>Developer log</summary>
          <div data-ns="log" class="ns-log"></div>
        </details>
      </details>
      <form class="ns-chat-form">
        <label class="ns-visually-hidden" for="ns-input">Ask the assistant</label>
        <input id="ns-input" type="text" autocomplete="off"
               placeholder="Ask about the episodes, the plans, or the safety machinery">
        <button type="submit">Send</button>
      </form>`;
    this.logEl = this.settingsEl.querySelector('[data-ns="log"]');
    const status = this.settingsEl.querySelector('[data-ns="status"]');
    status.textContent = setup.apiKey
      ? `In use: ${setup.baseUrl} · ${setup.model} · key saved in this browser.`
      : "No key saved yet. The page below works without one; the chat needs your key.";
    this.settingsEl.querySelector('[data-ns="save"]').addEventListener("click", () => {
      const baseUrl = this.settingsEl.querySelector('[data-ns="baseUrl"]').value.trim();
      const model = this.settingsEl.querySelector('[data-ns="model"]').value.trim();
      const apiKey = this.settingsEl.querySelector('[data-ns="apiKey"]').value.trim();
      if (!this.engine) return;
      this.engine.saveSetup({
        baseUrl,
        model,
        apiKey: apiKey || this.engine.setup.apiKey,
      });
      this.renderSettings();
      this.addMessage("assistant", "Settings saved. Ask me about the episodes, the plans, or the safety machinery.");
    });
    this.settingsEl.querySelector('[data-ns="delete"]').addEventListener("click", () => {
      this.engine?.deleteSetup();
      this.renderSettings();
    });
    const form = this.settingsEl.querySelector(".ns-chat-form");
    form.addEventListener("submit", (event) => {
      event.preventDefault();
      const input = form.querySelector("#ns-input");
      const text = input.value.trim();
      if (!text || !this.engine) return;
      input.value = "";
      void this.send(text);
    });
  }

  async send(text) {
    this.addMessage("user", text);
    const pending = this.addMessage("assistant", "Working…");
    try {
      const { answer, trace } = await this.engine.chat(text, this.history);
      this.history.push({ user: text, assistant: answer });
      if (pending) pending.textContent = answer;
      if (trace.length) this.log("trace", trace.join(" | "));
    } catch (err) {
      if (pending) pending.textContent = err.message;
      this.log("error", err.message);
    }
  }
}
