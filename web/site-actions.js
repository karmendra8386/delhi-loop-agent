// Registers this website's operations with the agent runtime.
// agent-manifest.json loads this module through "actions.module". Only
// the names in "actions.agentTools" become model tools, called
// "website_" plus the action name. Every action here is a READ over the recorded trace
// data the page itself shows: this site has no write or irreversible
// actions, because the system it describes gives its agent no effect
// tools and reserves plan approval to a human at the project's own CLI.
import { App } from "./app.js";

const EPISODE_IDS = ["DEL-20261127T23Z", "DEL-20261128T23Z"];

class SiteActions {
  static registerActions(actions) {
    actions.register(SiteActions.episodeEvidenceAction());
    actions.register(SiteActions.planAction());
    actions.register(SiteActions.safetyStateAction());
    actions.register(SiteActions.auditTrailAction());
  }

  static episodeEvidenceAction() {
    return {
      name: "get_episode_evidence",
      description:
        "Read the recorded attribution evidence for one episode: headline AQI/GRAP readings, the ranked causes with scores, every signal check's status and finding, the separation margin, and the weather amplifier. Call it before answering anything about an episode's causes. With no episode_id it returns the latest recorded episode (2026-11-28).",
      effect: "read",
      inputSchema: {
        type: "object",
        additionalProperties: false,
        properties: {
          episode_id: {
            type: "string",
            enum: EPISODE_IDS,
            description: "The episode to read, from the recorded traces.",
          },
        },
      },
      execute: (args) => App.page.getEpisodeEvidence(args.episode_id),
    };
  }

  static planAction() {
    return {
      name: "get_plan",
      description:
        "Read the plan drafted for one episode: status (both recorded plans are pending_approval, decision null), trigger, Horizon A steps with owners and GRAP anchors, the regional-inflow ceiling statement, the monitoring commitment, and the plan's SHA-256 hash. Call it before answering anything about a plan. It cannot change the plan or its status.",
      effect: "read",
      inputSchema: {
        type: "object",
        additionalProperties: false,
        properties: {
          episode_id: {
            type: "string",
            enum: EPISODE_IDS,
            description: "The episode whose plan to read.",
          },
        },
      },
      execute: (args) => App.page.getPlan(args.episode_id),
    };
  }

  static safetyStateAction() {
    return {
      name: "get_safety_state",
      description:
        "Read the safety machinery as enforced in the Python code: the absence of effect tools, the single approval gate with hash re-verification, the kill switch and where it is checked, the Trap Pack results, the claim discipline for deweathered deltas, the recorded plans' statuses, and the audit entry count. Call it before answering anything about safety, approval, or what this site cannot do.",
      effect: "read",
      inputSchema: { type: "object", properties: {}, additionalProperties: false },
      execute: () => App.page.getSafetyState(),
    };
  }

  static auditTrailAction() {
    return {
      name: "get_audit_trail",
      description:
        "Read the audit trail summary: the total entry count, how the SHA-256 hash chain works, and the most recent recorded events. Call it when asked what the agent actually did, or to show the chain.",
      effect: "read",
      inputSchema: {
        type: "object",
        additionalProperties: false,
        properties: {
          limit: {
            type: "integer",
            minimum: 1,
            maximum: 47,
            description: "How many recent events to return (default 10).",
          },
        },
      },
      execute: (args) => App.page.getAuditTrail(args.limit ?? 10),
    };
  }
}

// The runtime calls the module's registerActions export.
export const registerActions = SiteActions.registerActions;
