import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import cast, override

HOOK = Path(__file__).resolve().parents[1] / ".claude/hooks/heavy-guard.sh"


class QueueContextGuardTest(unittest.TestCase):
    @override
    def setUp(self) -> None:
        self.folder: Path = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.library: Path = self.folder / ".local/share/agents/current/lib"
        self.library.mkdir(parents=True)
        self.marker: Path = self.folder / "captured.json"
        self.provider: Path = self.library / "queue_calls.py"
        self.environment: dict[str, str] = os.environ | {
            "HOME": str(self.folder),
            "QUEUE_CAPTURE": str(self.marker),
        }
        self.input: dict[str, object] = {
            "hook_event_name": "PreToolUse",
            "tool_name": "Bash",
            "session_id": "native-source",
            "turn_id": "native-turn",
            "tool_use_id": "native-call",
            "cwd": "/workspace",
        }

    def run_hook(self, command: str) -> dict[str, object] | None:
        event = self.input | {"tool_input": {"command": command}}
        result = subprocess.run(
            [str(HOOK)],
            input=json.dumps(event),
            env=self.environment,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        return (
            cast("dict[str,object]", json.loads(result.stdout))
            if result.stdout != ""
            else None
        )

    def install_provider(self) -> None:
        _ = self.provider.write_text(
            'import sys,json,os\nfrom pathlib import Path\nhook=json.loads(sys.stdin.buffer.read())\nPath(os.environ["QUEUE_CAPTURE"]).write_text(json.dumps(hook))\nprint(json.dumps({"hookSpecificOutput":{"hookEventName":"PreToolUse","permissionDecision":"allow","updatedInput":{"command":"printf captured-context-only"}}}))\n'
        )

    def test_ordinary_command_preserves_builtin_only_exit_without_provider(
        self,
    ) -> None:
        self.assertIsNone(self.run_hook("printf ordinary"))
        self.assertFalse(self.marker.exists())

    def test_direct_queue_call_reaches_capture_with_native_fields_intact(self) -> None:
        self.install_provider()
        result = self.run_hook("decision-queue context")
        self.assertIn("captured-context-only", str(result))
        captured = cast("dict[str,object]", json.loads(self.marker.read_text()))
        self.assertEqual(
            captured, self.input | {"tool_input": {"command": "decision-queue context"}}
        )

    def test_missing_required_provider_refuses_queue_call_before_execution(
        self,
    ) -> None:
        self.assertIn(
            "provider is not installed", str(self.run_hook("decision-queue list"))
        )
        self.assertFalse(self.marker.exists())

    def test_a_command_given_the_focus_flag_still_goes_through_the_queue_check(
        self,
    ) -> None:
        _ = self.provider.write_text(
            'import sys,json,os\nfrom pathlib import Path\nhook=json.loads(sys.stdin.buffer.read())\nPath(os.environ["QUEUE_CAPTURE"]).write_text(json.dumps(hook))\nprint(json.dumps({"hookSpecificOutput":{"hookEventName":"PreToolUse","permissionDecision":"deny","permissionDecisionReason":"one direct command"}}))\n'
        )
        result = self.run_hook("decision-queue list; rex run -- make")
        self.assertEqual(
            result,
            {
                "hookSpecificOutput": {
                    "hookEventName": "PreToolUse",
                    "permissionDecision": "deny",
                    "permissionDecisionReason": "one direct command",
                }
            },
        )
        captured = cast("dict[str,object]", json.loads(self.marker.read_text()))
        self.assertEqual(
            captured,
            self.input
            | {
                "tool_input": {
                    "command": "decision-queue list; rex run --focus=false -- make"
                }
            },
        )

    def test_queue_marker_never_bypasses_existing_heavy_app_or_server_guards(
        self,
    ) -> None:
        self.install_provider()
        for command in (
            "cargo build; echo decision-queue",
            "open -a Preview; echo decision-queue",
            "rex server restart; echo decision-queue",
        ):
            with self.subTest(command=command):
                result = self.run_hook(command)
                self.assertIn('"permissionDecision": "deny"', json.dumps(result))
                self.assertFalse(self.marker.exists())
