// The reads this site shares with other agent sites, loaded by
// bridge/action-bridge.html. Everything shared here returns only what
// the public page itself shows (the recorded episode evidence and the
// safety summary), so reads are shared with every caller origin ("*").
// No write is shared, and there is nothing to write to: plan approval
// belongs to a human at the project's own CLI, never to a website.
import { App } from "../app.js";

export const SHARED_READS = {
  callerOrigins: ["*"],
  actions: {
    get_episode_evidence: {
      description:
        "Recorded attribution evidence for one Delhi episode (ranked causes, signal findings, margin, amplifier).",
      execute: (args) => App.page.getEpisodeEvidence(args?.episode_id),
    },
    get_safety_state: {
      description:
        "The safety machinery as enforced in code, the recorded plans' statuses, and the audit entry count.",
      execute: () => App.page.getSafetyState(),
    },
  },
};
