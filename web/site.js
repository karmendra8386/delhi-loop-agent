// Boots the assistant on this page. The page (explorer, safety card)
// works without it: if boot fails, the status line says so and the page
// is left alone.
import { boot } from "./runtime/delhi-runtime.js";

const GREETING =
  "Ask about the two recorded Delhi episodes — what caused each one, " +
  "what plan the agent drafted, why both plans are still pending human " +
  "approval, or how the approval gate, kill switch and audit chain work. " +
  "The chat needs your own model key (⚙ AI model settings); the key stays " +
  "in your browser and goes only to your provider.";

const status = document.querySelector("#assistant-status");

boot("#agent-app", {
  originUrl: new URL(".", document.baseURI).href,
  greeting: GREETING,
  // This site registers no irreversible actions, so this dialog is the
  // generic guard the runtime would use if one were ever added: it
  // shows the action and its arguments and lets the visitor decide.
  confirmAction: ({ action, arguments: args }) =>
    new Promise((resolve) => {
      const dialog = document.createElement("dialog");
      dialog.className = "assistant-review";
      dialog.innerHTML = `
        <h3>Confirm this action?</h3>
        <p><strong></strong></p>
        <pre></pre>
        <div>
          <button type="button" data-choice="yes">Run it</button>
          <button type="button" data-choice="no">Do not run it</button>
        </div>`;
      dialog.querySelector("strong").textContent = action.name;
      dialog.querySelector("pre").textContent = JSON.stringify(args, null, 2);
      dialog.querySelector('[data-choice="yes"]').addEventListener("click", () => {
        dialog.close();
        resolve(true);
      });
      dialog.querySelector('[data-choice="no"]').addEventListener("click", () => {
        dialog.close();
        resolve(false);
      });
      document.body.appendChild(dialog);
      dialog.showModal();
    }),
}).catch((err) => {
  console.error("assistant failed to boot", err);
  if (status) {
    status.textContent =
      "The assistant could not start (" + err.message + "). The recorded episodes and safety summary above still work.";
  }
});
