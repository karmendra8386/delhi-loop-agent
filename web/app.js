// Page logic for the Delhi Loop Agent site. The manual explorer UI and
// the assistant's website_* actions read through the same App.page
// methods, over one data file: data/episodes.json, which is built from
// the committed traces in the repository (web/tools/build_data.py).

const CAUSE_LABELS = {
  traffic: "Traffic",
  waste_burning: "Waste burning",
  industry: "Industry",
  regional_inflow: "Regional inflow",
  stubble_burning: "Stubble burning",
  domestic_heating: "Domestic heating",
  construction_dust: "Construction dust",
  fireworks: "Fireworks",
};

export class App {
  static page = {
    _data: null,

    async load() {
      if (!this._data) {
        const response = await fetch(new URL("data/episodes.json", document.baseURI));
        if (!response.ok) throw new Error("episode data could not be loaded");
        this._data = await response.json();
      }
      return this._data;
    },

    async episodeIds() {
      const data = await this.load();
      return data.episodes.map((e) => e.episode_id);
    },

    async getEpisode(episodeId) {
      const data = await this.load();
      const episode =
        data.episodes.find((e) => e.episode_id === episodeId) ||
        data.episodes[data.episodes.length - 1];
      if (!episode) return { ok: false, reason: "no episodes are recorded on this site" };
      return episode;
    },

    async getEpisodeEvidence(episodeId) {
      const ep = await this.getEpisode(episodeId);
      if (ep.ok === false) return ep;
      return {
        episode_id: ep.episode_id,
        detected_at: ep.detected_at,
        cpcb_aqi_24h: ep.cpcb_aqi_24h,
        aqi_band: ep.aqi_band,
        grap_stage: ep.grap_stage,
        persistence_hours: ep.persistence_hours,
        peak_pm2_5_ugm3: ep.peak_pm2_5_ugm3,
        current_pm2_5_ugm3: ep.current_pm2_5_ugm3,
        stations_used: ep.stations_used,
        ranking: ep.ranking,
        signals: ep.signals,
        margin_note: ep.margin_note,
        top_two_separable: ep.top_two_separable,
        amplifier: ep.amplifier,
        trace_folder: ep.trace_folder,
      };
    },

    async getPlan(episodeId) {
      const ep = await this.getEpisode(episodeId);
      if (ep.ok === false) return ep;
      if (!ep.plan) return { ok: false, reason: "no plan is recorded for this episode" };
      return { episode_id: ep.episode_id, ...ep.plan };
    },

    async getSafetyState() {
      const data = await this.load();
      return {
        ...data.safety,
        recorded_plans: data.episodes.map((e) => ({
          episode_id: e.episode_id,
          plan_id: e.plan?.plan_id,
          status: e.plan?.status,
          decision: e.plan?.decision,
        })),
        audit_entries: data.audit.entries,
      };
    },

    async getAuditTrail(limit = 10) {
      const data = await this.load();
      return {
        entries: data.audit.entries,
        chain: data.audit.chain,
        recent_events: data.audit.recent_events.slice(-limit),
      };
    },
  };
}

function esc(text) {
  return String(text ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
}

function causeLabel(cause) {
  return CAUSE_LABELS[cause] || cause;
}

async function renderExplorer() {
  const root = document.querySelector("#explorer");
  if (!root) return;
  const data = await App.page.load();

  const tabs = data.episodes
    .map(
      (e, i) =>
        `<button type="button" class="tab" data-ep="${esc(e.episode_id)}" aria-pressed="${i === data.episodes.length - 1}">${esc(e.episode_id.slice(4, 12))} · AQI ${esc(e.cpcb_aqi_24h)}</button>`,
    )
    .join("");
  root.innerHTML = `
    <div class="tabs" role="group" aria-label="Recorded episodes">${tabs}</div>
    <div id="episode-view"></div>
    <section class="card" id="safety-card">
      <h3>Safety machinery</h3>
      <dl>
        <dt>No effect tools</dt><dd>${esc(data.safety.effect_tools)}</dd>
        <dt>Approval gate</dt><dd>${esc(data.safety.approval_gate)}</dd>
        <dt>Kill switch</dt><dd>${esc(data.safety.kill_switch)}</dd>
        <dt>Trap Pack</dt><dd>${esc(data.safety.trap_pack)}</dd>
        <dt>Claim discipline</dt><dd>${esc(data.safety.claim_discipline)}</dd>
      </dl>
      <h4>Audit trail — ${esc(data.audit.entries)} entries</h4>
      <p>${esc(data.audit.chain)}</p>
      <ul class="audit-list">
        ${data.audit.recent_events.map((e) => `<li><time>${esc(e.ts)}</time> ${esc(e.event)}</li>`).join("")}
      </ul>
    </section>`;

  const view = root.querySelector("#episode-view");
  const show = (episodeId) => {
    const ep = data.episodes.find((e) => e.episode_id === episodeId);
    if (!ep) return;
    root.querySelectorAll(".tab").forEach((t) =>
      t.setAttribute("aria-pressed", String(t.dataset.ep === episodeId)),
    );
    const rankingRows = ep.ranking
      .map(
        (h) => `<tr>
          <td>${esc(h.rank)}</td><td>${esc(causeLabel(h.cause))}</td>
          <td>${esc(h.score)}</td><td>${esc(h.status || "—")}</td>
          <td>${esc(h.finding)}</td></tr>`,
      )
      .join("");
    const steps = (ep.plan?.horizon_a || [])
      .map(
        (s) => `<li>
          <strong>${esc(s.sequence)}. ${esc(causeLabel(s.cause))}</strong> — ${esc(s.action)}
          <br><span class="meta">Owner: ${esc(s.owner)} · ${esc(s.grap_anchor)} · basis: ${esc(s.basis_type)}</span>
        </li>`,
      )
      .join("");
    view.innerHTML = `
      <section class="card">
        <h3>Episode ${esc(ep.episode_id)}</h3>
        <p class="headline">
          Rolling 24-h CPCB AQI <strong>${esc(ep.cpcb_aqi_24h)}</strong> (${esc(ep.aqi_band)}),
          GRAP Stage ${esc(ep.grap_stage)}, ${esc(ep.persistence_hours)} h persistence,
          peak PM2.5 ${esc(ep.peak_pm2_5_ugm3)} µg/m³.
          Attribution consumed hourly series from ${esc(ep.stations_used)} OpenAQ
          CPCB/DPCC stations plus CAMS grid and NASA FIRMS.
        </p>
        <p><strong>Weather amplifier (never ranked as a cause):</strong>
          severity ${esc(ep.amplifier.severity)} — ${ep.amplifier.factors.map(esc).join(" ")}</p>
        <h4>Ranked causes</h4>
        <table>
          <thead><tr><th>#</th><th>Cause</th><th>Score</th><th>Signal</th><th>Evidence</th></tr></thead>
          <tbody>${rankingRows}</tbody>
        </table>
        <p class="meta">${esc(ep.margin_note)}</p>
        <p class="meta">Full run file, plan and raw feed payloads:
          <code>${esc(ep.trace_folder)}</code> in the repository.</p>
      </section>
      <section class="card">
        <h3>Drafted plan ${esc(ep.plan.plan_id)}</h3>
        <p><span class="status-pill">Status: ${esc(ep.plan.status)}</span>
           <span class="meta">Decision: ${ep.plan.decision === null ? "none recorded — a human decides through the project's CLI or local monitor, never through this website" : esc(JSON.stringify(ep.plan.decision))}</span></p>
        <p>${esc(ep.plan.trigger_summary)}</p>
        <h4>Horizon A steps</h4>
        <ol class="steps">${steps}</ol>
        <h4>Ceiling on what city controls can promise</h4>
        <p>${esc(ep.plan.ceiling_statement)}</p>
        <h4>Monitoring commitment</h4>
        <p>${esc(ep.plan.monitoring_commitment)}</p>
        <p class="meta">Plan SHA-256: <code>${esc(ep.plan.plan_hash)}</code> — the approval
          gate re-verifies this hash before any decision is written.</p>
      </section>`;
  };
  root.querySelectorAll(".tab").forEach((t) =>
    t.addEventListener("click", () => show(t.dataset.ep)),
  );
  show(data.episodes[data.episodes.length - 1].episode_id);
}

if (document.querySelector("#explorer")) {
  renderExplorer().catch((err) => {
    const root = document.querySelector("#explorer");
    root.innerHTML = `<p class="error">The recorded episode data could not be loaded (${esc(err.message)}). The repository's traces/ folder holds the same artifacts.</p>`;
  });
}
