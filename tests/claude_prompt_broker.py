# Copyright (C) 2026 Tyler Laprade. SPDX-License-Identifier: GPL-3.0-only
from __future__ import annotations

import json
import os
import signal
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from typing import IO, TYPE_CHECKING, cast, final, override

if TYPE_CHECKING:
    from collections.abc import Callable

REPOSITORY = Path(__file__).resolve().parents[1]
BROKER = REPOSITORY / "scripts" / "bin" / "claude-prompt-broker.sh"
SESSION = "5a014de1-090b-4ca8-bae3-2ddea65b6331"
HELD_COMMAND = {"command": "touch marker", "description": "Make a marker"}
OTHER_COMMAND = {"command": "touch other", "description": "Make another marker"}
SETTLE_SECONDS = 2.5
DEADLINE_SECONDS = 10.0
ALLOW = {
    "hookSpecificOutput": {
        "hookEventName": "PermissionRequest",
        "decision": {"behavior": "allow"},
    }
}
parse_json: Callable[[str], object] = json.loads


def tool_use(use_id: str, tool_input: dict[str, str]) -> dict[str, object]:
    block = {"type": "tool_use", "id": use_id, "name": "Bash", "input": tool_input}
    return {"type": "assistant", "message": {"role": "assistant", "content": [block]}}


def tool_result(use_id: str) -> dict[str, object]:
    block = {"type": "tool_result", "tool_use_id": use_id, "content": "done"}
    return {"type": "user", "message": {"role": "user", "content": [block]}}


def append(transcript: Path, *entries: dict[str, object]) -> None:
    transcript.parent.mkdir(parents=True, exist_ok=True)
    with transcript.open("a") as lines:
        lines.writelines(
            json.dumps(entry, separators=(",", ":")) + "\n" for entry in entries
        )


def alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def kill_if_alive(pid: int) -> None:
    if alive(pid):
        os.kill(pid, signal.SIGKILL)


@final
class BrokerTest(unittest.TestCase):
    @override
    def setUp(self) -> None:
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.temporary = root / "tmp"
        self.held = self.temporary / "claude-prompts"
        self.transcript = root / "projects" / f"{SESSION}.jsonl"
        leads = root / "home" / "Code" / "agents" / "bossman" / "bin" / "leads"
        leads.parent.mkdir(parents=True)
        leads.write_text(f"#!/bin/sh\necho '{os.getpid()} Bossman'\n")
        leads.chmod(0o755)
        self.temporary.mkdir()
        self.environment = {
            **os.environ,
            "HOME": str(root / "home"),
            "TMPDIR": f"{self.temporary}/",
        }

    def request(self, agent: str | None = None) -> str:
        fields = {
            "session_id": SESSION,
            "transcript_path": str(self.transcript),
            "hook_event_name": "PermissionRequest",
            "tool_name": "Bash",
            "tool_input": HELD_COMMAND,
        }
        return json.dumps(fields | ({} if agent is None else {"agent_id": agent}))

    def hold(self, agent: str | None = None) -> subprocess.Popen[str]:
        broker = subprocess.Popen(
            [BROKER],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            env=self.environment,
            text=True,
        )
        self.addCleanup(self.end, broker)
        _ = cast("IO[str]", broker.stdin).write(self.request(agent))
        cast("IO[str]", broker.stdin).close()
        self.held_prompt()
        return broker

    def end(self, broker: subprocess.Popen[str]) -> None:
        if broker.poll() is None:
            broker.kill()
        _ = broker.communicate()

    def held_prompt(self) -> Path:
        deadline = time.monotonic() + DEADLINE_SECONDS
        while len(held := self.holding()) == 0:
            self.assertLess(time.monotonic(), deadline, "the broker never held it")
            time.sleep(0.05)
        return held[0]

    def holding(self) -> list[Path]:
        return [
            fifo
            for fifo in self.held.glob("*.fifo")
            if fifo.with_suffix(".json").exists()
        ]

    def released(self, broker: subprocess.Popen[str]) -> str:
        output, _ = broker.communicate(timeout=DEADLINE_SECONDS)
        self.assertEqual(broker.returncode, 0)
        self.assertEqual(list(self.held.iterdir()), [])
        return output

    def test_a_dialog_answered_by_hand_ends_the_hold_without_a_decision(self) -> None:
        append(self.transcript, tool_use("toolu_held", HELD_COMMAND))
        broker = self.hold()
        append(self.transcript, tool_result("toolu_held"))
        self.assertEqual(self.released(broker), "")

    def test_a_tool_call_recorded_after_the_hold_began_is_found(self) -> None:
        append(self.transcript, {"type": "system", "subtype": "turn_duration"})
        broker = self.hold()
        append(
            self.transcript,
            tool_use("toolu_held", HELD_COMMAND),
            tool_result("toolu_held"),
        )
        self.assertEqual(self.released(broker), "")

    def test_a_subagents_dialog_is_read_from_its_own_transcript(self) -> None:
        agent = self.transcript.with_suffix("") / "subagents" / "agent-a1b2.jsonl"
        append(agent, tool_use("toolu_held", HELD_COMMAND))
        broker = self.hold("a1b2")
        append(self.transcript, tool_result("toolu_held"))
        time.sleep(SETTLE_SECONDS)
        self.assertIsNone(broker.poll())
        append(agent, tool_result("toolu_held"))
        self.assertEqual(self.released(broker), "")

    def test_other_results_leave_the_hold_for_the_lead(self) -> None:
        append(
            self.transcript,
            tool_use("toolu_earlier", HELD_COMMAND),
            tool_result("toolu_earlier"),
            tool_use("toolu_held", HELD_COMMAND),
        )
        broker = self.hold()
        append(
            self.transcript,
            tool_use("toolu_other", OTHER_COMMAND),
            tool_result("toolu_other"),
        )
        time.sleep(SETTLE_SECONDS)
        self.assertIsNone(broker.poll())
        _ = self.held_prompt().write_text("allow\n")
        self.assertEqual(parse_json(self.released(broker)), ALLOW)

    def test_the_hold_ends_when_claude_code_is_gone(self) -> None:
        request = self.temporary / "request.json"
        _ = request.write_text(self.request())
        claude = subprocess.Popen(
            ["/bin/sh", "-c", '"$0" < "$1" > /dev/null & wait', BROKER, request],
            env=self.environment,
        )
        broker = int(self.held_prompt().stem.rpartition("-")[2])
        self.addCleanup(kill_if_alive, broker)
        claude.kill()
        _ = claude.wait()
        deadline = time.monotonic() + DEADLINE_SECONDS
        while alive(broker) and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertFalse(alive(broker))
        self.assertEqual(list(self.held.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
