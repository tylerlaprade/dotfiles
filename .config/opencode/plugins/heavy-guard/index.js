import { spawn } from "node:child_process";
import { homedir } from "node:os";

const HEAVY_GUARD = `${homedir()}/.local/share/dotfiles/current/.claude/hooks/heavy-guard.sh`;

function runGuard(event) {
  return new Promise((resolve, reject) => {
    const child = spawn(HEAVY_GUARD, ["--harness", "opencode"], {
      stdio: ["pipe", "pipe", "inherit"],
    });
    let answer = "";
    child.stdout.on("data", (chunk) => {
      answer += chunk;
    });
    child.on("error", reject);
    child.on("close", () => resolve(answer.trim()));
    child.stdin.end(JSON.stringify(event));
  });
}

export default {
  id: "heavy-guard",
  async setup(ctx) {
    await ctx.tool.hook("execute.before", async (event) => {
      if (event.tool !== "shell") return;
      let answer;
      try {
        answer = await runGuard({
          hook_event_name: "PreToolUse",
          tool_name: "Bash",
          tool_input: { command: event.input.command },
          session_id: event.sessionID,
          cwd: ctx.location.directory,
        });
      } catch (error) {
        console.error(`heavy-guard could not run: ${error.message}`);
        return;
      }
      if (answer === "") return;
      const decision = JSON.parse(answer).hookSpecificOutput;
      if (decision.permissionDecision === "deny") {
        throw new Error(decision.permissionDecisionReason);
      }
      if (decision.updatedInput) {
        event.input.command = decision.updatedInput.command;
      }
    });
  },
};
