"""Reads Claude Code and Codex transcript fixtures with scripts/latest_failed_command.py."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from typing import cast, override

from scripts.latest_failed_command import Finished, latest_finished, refusal

type JSON = dict[str, object]


def claude_call(identifier: str, command: str) -> JSON:
    return {
        "type": "assistant",
        "message": {
            "content": [
                {
                    "type": "tool_use",
                    "id": identifier,
                    "name": "Bash",
                    "input": {"command": command},
                }
            ]
        },
    }


def claude_result(
    identifier: str, *, error: str | None = None, sidechain: bool = False
) -> JSON:
    result: JSON = {"type": "tool_result", "tool_use_id": identifier}
    if error is not None:
        result |= {"is_error": True, "content": error}
    return {"type": "user", "isSidechain": sidechain, "message": {"content": [result]}}


def codex_command(command: str, exit_code: int | None) -> JSON:
    return {
        "type": "event_msg",
        "payload": {
            "type": "item_completed",
            "item": {
                "type": "CommandExecution",
                "command": ["/bin/zsh", "-lc", command],
                "parsed_cmd": [{"type": "unknown", "cmd": command}],
                "exit_code": exit_code,
            },
        },
    }


class LatestFailedCommandTest(unittest.TestCase):
    @override
    def setUp(self) -> None:
        self.transcript: Path = (
            Path(self.enterContext(tempfile.TemporaryDirectory())) / "session.jsonl"
        )

    def write(self, *records: JSON) -> None:
        _ = self.transcript.write_text(
            "".join(json.dumps(record) + "\n" for record in records)
        )

    def test_a_claude_bash_failure_is_the_latest_finished_command(self) -> None:
        self.write(
            claude_call("a", "true"),
            claude_result("a"),
            claude_call("b", "npm test"),
            claude_result("b", error="Exit code 1\n1 failing"),
        )
        self.assertEqual(latest_finished(self.transcript), Finished("npm test", 1))

    def test_a_later_success_clears_a_claude_failure(self) -> None:
        self.write(
            claude_call("a", "npm test"),
            claude_result("a", error="Exit code 2"),
            claude_call("b", "npm test"),
            claude_result("b"),
        )
        self.assertEqual(latest_finished(self.transcript), Finished("npm test", 0))

    def test_a_denied_command_and_a_subagents_command_are_not_counted(self) -> None:
        self.write(
            claude_call("a", "rg missing"),
            claude_result("a", error="Exit code 1"),
            claude_call("b", "git commit -m x"),
            claude_result("b", error="Hook PreToolUse:Bash denied this tool"),
            claude_call("c", "true"),
            claude_result("c", sidechain=True),
        )
        self.assertEqual(latest_finished(self.transcript), Finished("rg missing", 1))

    def test_codex_command_executions_carry_their_own_exit_codes(self) -> None:
        self.write(
            codex_command("pnpm check", 0),
            codex_command("pnpm check", 1),
            codex_command("git push", None),
        )
        self.assertEqual(latest_finished(self.transcript), Finished("pnpm check", 1))
        self.write(codex_command("pnpm check", 1), codex_command("pnpm check", 0))
        self.assertEqual(latest_finished(self.transcript), Finished("pnpm check", 0))

    def test_no_finished_command_or_no_transcript_reads_as_nothing(self) -> None:
        self.write({"type": "summary"})
        self.assertIsNone(latest_finished(self.transcript))
        with self.assertRaises(OSError):
            _ = latest_finished(self.transcript.with_name("missing.jsonl"))

    def test_the_refusal_names_the_step_the_command_and_its_exit_code(self) -> None:
        decision = cast(
            "dict[str, dict[str, str]]",
            json.loads(refusal(Finished("rg needle\nsecond line", 1), "git commit")),
        )
        output = decision["hookSpecificOutput"]
        reason = output["permissionDecisionReason"]
        self.assertEqual(output["permissionDecision"], "deny")
        self.assertTrue(
            reason.startswith(
                "Before git commit, fix what made the last command exit 1"
            )
        )
        self.assertTrue(reason.endswith("It was: rg needle …"))
        self.assertNotIn("second line", reason)

    def test_a_long_command_is_cut_so_grok_shows_the_whole_refusal(self) -> None:
        deploy = "mcp__codex_apps__sites_save_version_and_deploy_private"
        decision = cast(
            "dict[str, dict[str, str]]",
            json.loads(refusal(Finished("x" * 1000, 2), deploy)),
        )
        reason = decision["hookSpecificOutput"]["permissionDecisionReason"]
        self.assertLess(len(reason), 256)
        self.assertTrue(reason.startswith(f"Before {deploy}, fix"))
        self.assertTrue(reason.endswith("x …"))


if __name__ == "__main__":
    _ = unittest.main()
