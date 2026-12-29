from __future__ import annotations

import io
import json
import subprocess
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import UTC, datetime, timedelta
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from typing import TYPE_CHECKING, Protocol, cast
from unittest import mock

if TYPE_CHECKING:
    from collections.abc import Callable

REPOSITORY = Path(__file__).resolve().parents[1]
SCRIPT = REPOSITORY / "scripts/agent-sweep.py"


class Sweep(Protocol):
    HOME: Path
    LEADS: Path
    runtime_records: Callable[[], list[dict[str, object]]]
    auto_mode: Callable[[float], dict[str, object]]
    print_auto_mode: Callable[[dict[str, object]], None]

    def sweep(self) -> list[dict[str, object]]: ...


def loaded() -> Sweep:
    spec = spec_from_file_location("agent_sweep", SCRIPT)
    if spec is None or spec.loader is None:
        raise ImportError(SCRIPT)
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return cast("Sweep", module)


class NativeSweepTest(unittest.TestCase):
    def test_distinct_native_threads_share_a_server_without_collapsing(self) -> None:
        module = loaded()
        with tempfile.TemporaryDirectory() as folder:
            module.HOME = Path(folder)
            module.LEADS = Path(folder) / "leads"
            module.LEADS.touch()
            records = {
                "01a25b82-first": {
                    "sessionId": "01a25b82-first",
                    "name": "First",
                    "harness": "codex",
                    "status": "busy",
                    "statusUpdatedAt": 1000,
                    "serverPid": 123,
                },
                "01a25b82-second": {
                    "sessionId": "01a25b82-second",
                    "name": "Second",
                    "harness": "codex",
                    "status": "idle",
                    "statusUpdatedAt": 1000,
                    "serverPid": 123,
                    "turn": {
                        "id": "failed-turn",
                        "status": "failed",
                        "error": {"message": "Quota"},
                    },
                },
            }
            result = subprocess.CompletedProcess(
                [str(module.LEADS), "sessions"], 0, json.dumps(records), ""
            )
            with mock.patch("subprocess.run", return_value=result) as requested:
                found = module.sweep()
            requested.assert_called_once()
            self.assertEqual([row["session"] for row in found], list(records))
            self.assertEqual(found[0]["status"], "busy")
            self.assertEqual(found[1]["problems"], ["api error"])

    def test_missing_required_native_discovery_is_not_an_empty_session_list(
        self,
    ) -> None:
        module = loaded()
        with tempfile.TemporaryDirectory() as folder:
            module.LEADS = Path(folder) / "absent-leads"
            with self.assertRaisesRegex(RuntimeError, "required native"):
                module.runtime_records()

    def test_a_broken_native_discovery_reports_failure_instead_of_hiding_threads(
        self,
    ) -> None:
        module = loaded()
        with tempfile.TemporaryDirectory() as folder:
            module.LEADS = Path(folder) / "leads"
            module.LEADS.touch()
            result = subprocess.CompletedProcess(
                [str(module.LEADS), "sessions"], 2, "", "native failure"
            )
            with (
                mock.patch("subprocess.run", return_value=result),
                self.assertRaisesRegex(RuntimeError, "native failure"),
            ):
                module.runtime_records()

    def test_auto_mode_counts_its_calls_blocks_and_prompts_and_leaves_out_probes(
        self,
    ) -> None:
        module = loaded()
        now = datetime.now(UTC)

        def at(minutes: int) -> str:
            return (now - timedelta(minutes=minutes)).isoformat()

        def call(name: str, minutes: int) -> dict[str, object]:
            return {
                "type": "assistant",
                "timestamp": at(minutes),
                "message": {"content": [{"type": "tool_use", "id": name}]},
            }

        def mode(value: str, minutes: int, cwd: str) -> dict[str, object]:
            return {
                "type": "user",
                "timestamp": at(minutes),
                "cwd": cwd,
                "permissionMode": value,
            }

        def blocked(session: str, minutes: int, cwd: str) -> dict[str, object]:
            return {
                "time": at(minutes),
                "session": session,
                "name": "Kid tabs",
                "cwd": cwd,
                "tool": "Bash",
                "input": json.dumps({"command": "make deploy"}),
                "reason": "[Production Deploy]",
            }

        def prompted(
            number: str, session: str, minutes: int, tool: str = "Bash"
        ) -> dict[str, object]:
            asked = int((now - timedelta(minutes=minutes)).timestamp())
            return {
                "prompt_id": f"{asked}{number}",
                "session_id": session,
                "permission_mode": "auto",
                "cwd": "/work",
                "tool_name": tool,
                "tool_input": {"command": "make deploy"},
            }

        with tempfile.TemporaryDirectory() as folder:
            module.HOME = Path(folder)
            files: dict[str, list[dict[str, object]]] = {
                ".claude/projects/work/worker.jsonl": [
                    {"type": "custom-title", "customTitle": "Kid tabs"},
                    mode("bypassPermissions", 90, "/work"),
                    call("before", 80),
                    mode("auto", 70, "/work"),
                    call("first", 60),
                    call("first", 60),
                ],
                ".claude/projects/work/worker/subagents/agent-1.jsonl": [
                    call("early", 85),
                    call("helper", 50),
                ],
                ".claude/projects/work/old.jsonl": [
                    mode("auto", 5000, "/work"),
                    call("old", 4990),
                    mode("bypassPermissions", 4980, "/work"),
                ],
                ".claude/projects/tmp/probe.jsonl": [
                    mode("auto", 30, "/private/tmp/probe"),
                    call("probe", 20),
                ],
                ".local/state/agents/auto-mode/blocks.jsonl": [
                    blocked("worker", 5000, "/work"),
                    blocked("worker", 40, "/work"),
                    blocked("worker", 39, "/work"),
                    blocked("probe", 20, "/private/tmp/probe"),
                ],
                ".local/state/agents/claude-permission-prompts.jsonl": [
                    prompted("1-7", "worker", 38),
                    prompted("1-7", "worker", 38),
                    prompted("2-7", "worker", 30),
                    prompted("3-7", "worker", 25, "AskUserQuestion"),
                ],
            }
            for name, rows in files.items():
                path = Path(folder) / name
                path.parent.mkdir(parents=True, exist_ok=True)
                lines = [json.dumps(row, separators=(",", ":")) for row in rows]
                path.write_text("\n".join(lines) + "\n")
            report = module.auto_mode(1)
        self.assertEqual(
            report["sessions"],
            [
                {
                    "session": "worker",
                    "name": "Kid tabs",
                    "cwd": "/work",
                    "tool_calls": 2,
                }
            ],
        )
        blocks = cast("list[dict[str, object]]", report["blocks"])
        self.assertEqual([block["session"] for block in blocks], ["worker", "worker"])
        prompts = cast("list[dict[str, object]]", report["prompts"])
        self.assertEqual([prompt["blocks_before"] for prompt in prompts], [3, 0])
        printed = io.StringIO()
        with redirect_stdout(printed):
            module.print_auto_mode(report)
        self.assertIn(
            "1 sessions in auto mode, 2 tool calls, 2 blocks, 2 approval prompts, 1 of them after repeated blocks.",
            printed.getvalue(),
        )
        self.assertIn("2 blocked: [Production Deploy]", printed.getvalue())
        self.assertIn("Kid tabs Bash: make deploy", printed.getvalue())


if __name__ == "__main__":
    unittest.main()
