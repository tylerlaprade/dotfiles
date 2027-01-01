"""Exercises .config/opencode/plugins/heavy-guard/index.js against live hook scripts."""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import cast, final, override

REPOSITORY = Path(__file__).resolve().parents[1]
PLUGIN = REPOSITORY / ".config/opencode/plugins/heavy-guard/index.js"
RUNNER = """
import { pathToFileURL } from "node:url";

const plugin = (await import(pathToFileURL(process.env.PLUGIN).href)).default;
let hook;
await plugin.setup({
  location: { directory: process.env.CWD },
  tool: {
    hook: async (_name, fn) => {
      hook = fn;
    },
  },
});
const event = {
  sessionID: "ses-opencode-fixture".repeat(Number(process.env.SESSION_REPEATS)),
  ...JSON.parse(process.env.CALL),
};
try {
  await hook(event);
  console.log(JSON.stringify({ decision: "allow", command: event.input.command }));
} catch (error) {
  console.log(JSON.stringify({ decision: "deny", reason: error.message }));
}
"""


@final
class OpenCodePluginTest(unittest.TestCase):
    @override
    def setUp(self) -> None:
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        snapshot = self.home / ".local/share/dotfiles/current"
        snapshot.parent.mkdir(parents=True)
        snapshot.symlink_to(REPOSITORY)

    def decide(self, command: str, *, session_repeats: int = 1) -> dict[str, str]:
        return self.decide_call(
            {"tool": "shell", "input": {"command": command}},
            session_repeats=session_repeats,
        )

    def decide_call(
        self, call: dict[str, object], *, session_repeats: int = 1
    ) -> dict[str, str]:
        env = {
            key: value
            for key, value in os.environ.items()
            if key
            not in (
                "CLAUDE_PID",
                "CODEX_THREAD_ID",
                "GROK_SESSION_ID",
                "OPENCODE_SESSION_ID",
                "MUSE_SESSION_ID",
            )
        }
        env |= {
            "HOME": str(self.home),
            "PLUGIN": str(PLUGIN),
            "CWD": str(self.home),
            "CALL": json.dumps(call),
            "SESSION_REPEATS": str(session_repeats),
        }
        ran = subprocess.run(
            ["node", "--input-type=module", "-e", RUNNER],
            env=env,
            capture_output=True,
            text=True,
            check=True,
        )
        return cast("dict[str, str]", json.loads(ran.stdout))

    def test_git_signing_off_is_denied(self) -> None:
        result = self.decide("git commit --no-gpg-sign -m x")
        self.assertEqual(result["decision"], "deny")
        self.assertIn("GPG-signed", result["reason"])

    def test_git_config_global_for_commit_is_denied(self) -> None:
        result = self.decide("GIT_CONFIG_GLOBAL=/dev/null git commit -m x")
        self.assertEqual(result["decision"], "deny")
        self.assertIn("GIT_CONFIG_GLOBAL", result["reason"])

    def test_no_verify_is_denied_by_heavy_guard(self) -> None:
        result = self.decide("git commit --no-verify -m x")
        self.assertEqual(result["decision"], "deny")
        self.assertIn("--no-verify", result["reason"])

    def test_heavy_command_is_denied_unless_wrapped(self) -> None:
        result = self.decide("cargo test")
        self.assertEqual(result["decision"], "deny")
        self.assertIn("heavy", result["reason"])

    def test_ordinary_git_status_is_allowed(self) -> None:
        result = self.decide("git status")
        self.assertEqual(result, {"decision": "allow", "command": "git status"})

    def test_git_config_global_for_fetch_is_allowed(self) -> None:
        result = self.decide("GIT_CONFIG_GLOBAL=/dev/null git fetch origin")
        self.assertEqual(
            result,
            {
                "decision": "allow",
                "command": "GIT_CONFIG_GLOBAL=/dev/null git fetch origin",
            },
        )

    def test_updated_input_rewrites_command(self) -> None:
        result = self.decide("rex run -- echo hi")
        self.assertEqual(result["decision"], "allow")
        self.assertIn("--focus=false", result["command"])

    def test_missing_guard_fails_closed(self) -> None:
        broken_home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.home = broken_home
        result = self.decide("git commit --no-gpg-sign -m x")
        self.assertEqual(result["decision"], "deny")
        self.assertIn("failed", result["reason"])

    def test_a_guard_can_reply_before_the_input_fits_in_the_pipe(self) -> None:
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        hooks = self.home / ".local/share/dotfiles/current/.claude/hooks"
        hooks.mkdir(parents=True)
        for name in ("git-signing-guard.sh", "heavy-guard.sh"):
            script = hooks / name
            _ = script.write_text('#!/bin/sh\nexec 0<&-\necho "{}"\n')
            script.chmod(0o755)
        self.assertEqual(
            self.decide("git status", session_repeats=100_000),
            {"decision": "allow", "command": "git status"},
        )
        refusal = json.dumps(
            {
                "hookSpecificOutput": {
                    "permissionDecision": "deny",
                    "permissionDecisionReason": "guard refused",
                }
            }
        )
        _ = (hooks / "heavy-guard.sh").write_text(
            f"#!/bin/sh\nexec 0<&-\necho '{refusal}'\n"
        )
        self.assertEqual(
            self.decide("git status", session_repeats=100_000),
            {"decision": "deny", "reason": "guard refused"},
        )
        _ = (hooks / "heavy-guard.sh").write_text("#!/bin/sh\nexec 0<&-\nexit 0\n")
        missing = self.decide("git status", session_repeats=100_000)
        self.assertEqual(missing["decision"], "deny")
        self.assertIn("EPIPE", missing["reason"])
        _ = (hooks / "heavy-guard.sh").write_text("#!/bin/sh\nexec 0<&-\nexit 7\n")
        failed = self.decide("git status", session_repeats=100_000)
        self.assertEqual(failed["decision"], "deny")
        self.assertIn("exited 7", failed["reason"])

    def stub(self, path: str, body: str) -> None:
        script = self.home / ".local/share" / path
        script.parent.mkdir(parents=True, exist_ok=True)
        _ = script.write_text(body)
        script.chmod(0o755)

    def test_file_tools_run_the_manifest_guard_on_their_own_fields(self) -> None:
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        seen = self.home / "seen.json"
        guard = "dotfiles/current/.claude/hooks/manifest-guard.sh"
        self.stub(guard, f"#!/bin/sh\ncat >'{seen}'\necho \"$@\" >'{seen}.args'\n")
        calls: dict[str, dict[str, object]] = {
            "edit": {"path": "package.json", "oldString": "a", "newString": "b"},
            "write": {"path": "package.json", "content": "{}"},
            "patch": {"patchText": "*** Begin Patch\n*** End Patch"},
        }
        for tool, fields in calls.items():
            with self.subTest(tool=tool):
                result = self.decide_call({"tool": tool, "input": fields})
                self.assertEqual(result["decision"], "allow")
                event = cast("dict[str, object]", json.loads(seen.read_text()))
                self.assertEqual(event["tool_input"], fields)
                self.assertEqual(event["session_id"], "ses-opencode-fixture")
                self.assertEqual(
                    Path(f"{seen}.args").read_text(), "--harness opencode\n"
                )
        self.stub(guard, "#!/bin/sh\ncat >/dev/null\nexit 3\n")
        result = self.decide_call({"tool": "write", "input": calls["write"]})
        self.assertEqual(result["decision"], "deny")
        self.assertIn("exited 3", result["reason"])

    def test_mcp_tools_reach_the_guards_under_their_shared_name(self) -> None:
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        refusal = (
            '{"hookSpecificOutput":{"permissionDecision":"deny",'
            '"permissionDecisionReason":"%s "}}'
        )
        self.stub(
            "agents/current/lib/outward_acts.py",
            "import json, sys\n"
            "name = json.load(sys.stdin)['tool_name']\n"
            f"print({refusal!r} % ('outward ' + name))\n",
        )
        self.stub(
            "dotfiles/current/.claude/hooks/failed-command-guard.sh",
            f"#!/bin/sh\ncat >/dev/null\nprintf '{refusal}' \"failed $*\"\n",
        )

        def call(server: str, tool: str) -> dict[str, str]:
            return self.decide_call(
                {
                    "tool": f"{server}_{tool}",
                    "input": {},
                    "info": {"name": tool, "options": {"namespace": server}},
                }
            )

        self.assertEqual(
            call("browse", "execute")["reason"], "outward mcp__browse__execute "
        )
        self.assertEqual(
            call("sites", "deploy_site")["reason"], "failed --harness opencode "
        )
        self.assertEqual(
            call("GitHub", "createIssue")["reason"], "outward mcp__GitHub__createIssue "
        )
        self.assertEqual(
            call("sites", "siteDeploy")["reason"], "failed --harness opencode "
        )
        for tool, reason in {
            "Browse_execute": "outward Browse_execute ",
            "sites_publishPage": "failed --harness opencode ",
        }.items():
            with self.subTest(tool=tool):
                result = self.decide_call({"tool": tool, "input": {}})
                self.assertEqual(result["reason"], reason)
        self.assertEqual(call("notes", "read")["decision"], "allow")

    def test_tools_without_a_guard_start_none(self) -> None:
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        result = self.decide_call({"tool": "read", "input": {"path": "package.json"}})
        self.assertEqual(result["decision"], "allow")

    def test_malformed_or_partial_guard_json_is_handled_safely(self) -> None:
        stub_home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        hooks = stub_home / ".local/share/dotfiles/current/.claude/hooks"
        hooks.mkdir(parents=True)
        for name, body in (
            (
                "git-signing-guard.sh",
                '#!/bin/sh\nprintf \'{"hookSpecificOutput":{"updatedInput":{}}}\\n\'\n',
            ),
            ("heavy-guard.sh", '#!/bin/sh\nprintf "{}\\n"\n'),
        ):
            script = hooks / name
            _ = script.write_text(body)
            script.chmod(0o755)
        self.home = stub_home
        result = self.decide("git status")
        self.assertEqual(result, {"decision": "allow", "command": "git status"})
        _ = (hooks / "heavy-guard.sh").write_text('#!/bin/sh\nprintf "not json\\n"\n')
        result = self.decide("git status")
        self.assertEqual(result["decision"], "deny")
        self.assertIn("invalid JSON", result["reason"])


if __name__ == "__main__":
    _ = unittest.main()
