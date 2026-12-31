import { spawn } from "node:child_process";
import { homedir } from "node:os";

const HOOKS = `${homedir()}/.local/share/dotfiles/current/.claude/hooks`;
const GUARDS = [
  [`${HOOKS}/git-signing-guard.sh`, []],
  [`${HOOKS}/heavy-guard.sh`, ["--harness", "opencode"]],
];

function runGuard(script, args, event) {
  return new Promise((resolve, reject) => {
    const child = spawn(script, args, {
      stdio: ["pipe", "pipe", "inherit"],
    });
    let answer = "";
    let closedInput;
    child.stdin.on("error", (error) => {
      if (error.code === "EPIPE") {
        closedInput = error;
      } else {
        reject(error);
      }
    });
    child.stdout.on("data", (chunk) => {
      answer += chunk;
    });
    child.on("error", reject);
    child.on("close", (code, signal) => {
      if (code !== 0 || signal !== null) {
        reject(new Error(`${script} exited ${signal ?? code}`));
        return;
      }
      const reply = answer.trim();
      if (closedInput && !reply) {
        reject(closedInput);
        return;
      }
      resolve(reply);
    });
    child.stdin.end(JSON.stringify(event));
  });
}

export default {
  id: "heavy-guard",
  async setup(ctx) {
    await ctx.tool.hook("execute.before", async (event) => {
      if (event.tool !== "shell") {
        return;
      }
      const payload = {
        hook_event_name: "PreToolUse",
        tool_name: "Bash",
        tool_input: { command: event.input.command },
        session_id: event.sessionID,
        cwd: ctx.location.directory,
      };
      for (const [script, args] of GUARDS) {
        let answer;
        try {
          answer = await runGuard(script, args, payload);
        } catch (error) {
          throw new Error(`guard ${script} failed: ${error.message}`, {
            cause: error,
          });
        }
        if (answer === "") {
          continue;
        }
        let parsed;
        try {
          parsed = JSON.parse(answer);
        } catch (error) {
          throw new Error(
            `guard ${script} returned invalid JSON: ${error.message}`,
            { cause: error },
          );
        }
        const decision = parsed?.hookSpecificOutput;
        if (!decision || typeof decision !== "object") {
          continue;
        }
        if (decision.permissionDecision === "deny") {
          throw new Error(
            typeof decision.permissionDecisionReason === "string"
              ? decision.permissionDecisionReason
              : `denied by ${script}`,
          );
        }
        if (typeof decision.updatedInput?.command === "string") {
          event.input.command = decision.updatedInput.command;
          payload.tool_input.command = decision.updatedInput.command;
        }
      }
    });
  },
};
