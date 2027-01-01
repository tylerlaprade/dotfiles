import { spawn } from "node:child_process";
import { homedir } from "node:os";

const SHARE = `${homedir()}/.local/share`;
const HOOKS = `${SHARE}/dotfiles/current/.claude/hooks`;
const HARNESS = ["--harness", "opencode"];
const SHELL_GUARDS = [
  [`${HOOKS}/git-signing-guard.sh`, []],
  [`${HOOKS}/heavy-guard.sh`, HARNESS],
];
const EDIT_GUARDS = [[`${HOOKS}/manifest-guard.sh`, HARNESS]];
const OUTWARD_GUARD = [
  "/opt/homebrew/bin/python3",
  ["-I", `${SHARE}/agents/current/lib/outward_acts.py`],
];
const FAILED_COMMAND_GUARD = [`${HOOKS}/failed-command-guard.sh`, HARNESS];
const MCP_GUARDS = [
  [/chrome|browse|playwright|puppeteer|github/iu, OUTWARD_GUARD],
  [/deploy|publish/iu, FAILED_COMMAND_GUARD],
];

function guardedCall(event) {
  const namespace = event.info?.options?.namespace;
  switch (namespace ? "mcp" : event.tool) {
    case "shell":
      return {
        name: "Bash",
        input: { command: event.input.command },
        guards: SHELL_GUARDS,
      };
    case "edit":
    case "write":
    case "patch":
      return { name: event.tool, input: event.input, guards: EDIT_GUARDS };
    default: {
      const name = namespace
        ? `mcp__${namespace}__${event.info.name ?? event.tool}`
        : event.tool;
      const guards = MCP_GUARDS.filter(([pattern]) => pattern.test(name));
      return {
        name,
        input: event.input,
        guards: guards.map(([, guard]) => guard),
      };
    }
  }
}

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
      const { name, input, guards } = guardedCall(event);
      const payload = {
        hook_event_name: "PreToolUse",
        session_id: event.sessionID,
        cwd: ctx.location.directory,
        tool_name: name,
        tool_input: input,
      };
      for (const [script, args] of guards) {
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
        if (typeof decision.updatedInput?.command !== "string") {
          continue;
        }
        event.input.command = decision.updatedInput.command;
        payload.tool_input.command = decision.updatedInput.command;
      }
    });
  },
};
