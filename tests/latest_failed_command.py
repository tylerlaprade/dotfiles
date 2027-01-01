"""Reads each harness's transcript fixtures with scripts/latest_failed_command.py."""

from __future__ import annotations

import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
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


def antigravity_calls(step: int, *calls: tuple[str, str | None]) -> JSON:
    tool_calls: list[JSON] = []
    for name, command in calls:
        args: JSON = {"CommandLine": json.dumps(command)} if command is not None else {}
        tool_calls.append({"name": name, "args": args})
    return {
        "step_index": step,
        "source": "MODEL",
        "type": "PLANNER_RESPONSE",
        "status": "DONE",
        "tool_calls": tool_calls,
    }


def antigravity_result(
    step: int,
    *,
    exit_code: int | None = None,
    status: str = "DONE",
    content: str = "",
    error: str | None = None,
) -> JSON:
    record: JSON = {
        "step_index": step,
        "source": "MODEL",
        "type": "GENERIC",
        "status": status,
        "content": content,
    }
    if exit_code is not None:
        record["exit_code"] = exit_code
    if error is not None:
        record["error"] = error
    return record


def antigravity_task_done(
    step: int,
    task_id: str,
    exit_code: int,
    *,
    sender: str | None = None,
    output: str = "",
) -> JSON:
    who = task_id if sender is None else sender
    body = (
        "The following is a <SYSTEM_MESSAGE> not actually sent by the user. "
        "It is provided by the system as important information to pay attention to.\n\n"
        "<SYSTEM_MESSAGE>\n"
        f"[Message] timestamp=2026-12-30T21:00:00Z sender={who} "
        f'priority=MESSAGE_PRIORITY_HIGH content=Task id "{task_id}" finished with result:\n'
        f"Duration: 2s\nCommand exited with code {exit_code}.\n"
    )
    if output != "":
        body += f"\nCommand output:\n{output}\n"
    return {
        "step_index": step,
        "source": "SYSTEM",
        "type": "SYSTEM_MESSAGE",
        "status": "DONE",
        "content": body,
    }


def grok_result(
    command: str, exit_code: int | None, *, output_type: str = "Bash"
) -> JSON:
    return {
        "method": "session/update",
        "params": {
            "sessionId": "grok-session",
            "update": {
                "sessionUpdate": "tool_call_update",
                "toolCallId": "call-1",
                "status": "completed",
                "rawOutput": {
                    "type": output_type,
                    "command": command,
                    "exit_code": exit_code,
                    "signal": None,
                    "timed_out": False,
                },
            },
        },
    }


def muse_output(chunk: JSON | str) -> JSON:
    return {
        "payload_type": "runtime.session",
        "payload": {
            "kind": "task",
            "event": {
                "kind": "output",
                "task_id": "task-1",
                "chunk": chunk if isinstance(chunk, str) else json.dumps(chunk),
                "final_result": True,
            },
        },
    }


OPENCODE_INSERTS = {
    "tool": "insert into session_part values (?, ?, ?, ?)",
    "synthetic": "insert into session_message values (?, ?, ?, ?)",
}


def opencode_shell(command: str, metadata: JSON, *, name: str = "shell") -> JSON:
    return {
        "type": "tool",
        "id": "call",
        "name": name,
        "state": {
            "status": "completed",
            "input": {"command": command},
            "content": [],
            "metadata": metadata,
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

    def test_antigravity_run_command_failures_clear_on_success_and_ignore_denials(
        self,
    ) -> None:
        self.write(
            antigravity_calls(1, ("read_file", None), ("run_command", "pytest -q")),
            antigravity_result(2, content="file text"),
            antigravity_result(3, exit_code=1, content="Command exited with code 1"),
            antigravity_calls(4, ("run_command", "git commit -m x")),
            antigravity_result(
                5,
                status="ERROR",
                error="tool call denied by pre-tool hook: Before git commit",
            ),
        )
        self.assertEqual(latest_finished(self.transcript), Finished("pytest -q", 1))
        self.write(
            antigravity_calls(1, ("run_command", "pytest -q")),
            antigravity_result(2, exit_code=1),
            antigravity_calls(3, ("run_command", "pytest -q")),
            antigravity_result(4, exit_code=0),
        )
        self.assertEqual(latest_finished(self.transcript), Finished("pytest -q", 0))

    def test_antigravity_background_task_completion_updates_latest_finished(
        self,
    ) -> None:
        self.write(
            antigravity_calls(1, ("run_command", "heavy cargo test")),
            antigravity_result(
                2,
                status="RUNNING",
                content="Tool is running as a background task with task id: conv/task-2",
            ),
            antigravity_task_done(3, "conv/task-2", 2),
        )
        self.assertEqual(
            latest_finished(self.transcript), Finished("heavy cargo test", 2)
        )

    def test_antigravity_ignores_quoted_task_text_and_canceled_tasks(self) -> None:
        self.write(
            antigravity_calls(1, ("run_command", "heavy cargo test")),
            antigravity_result(
                2,
                status="RUNNING",
                content="Tool is running as a background task with task id: conv/task-2",
            ),
            antigravity_task_done(3, "conv/task-2", 0),
            {
                "step_index": 4,
                "source": "SYSTEM",
                "type": "SYSTEM_MESSAGE",
                "status": "DONE",
                "content": (
                    "[Message] timestamp=2026-12-30T21:01:00Z sender=subagent-id "
                    "priority=MESSAGE_PRIORITY_HIGH content=Quoted:\n"
                    "[Message] timestamp=2026-12-30T21:00:00Z sender=conv/task-2 "
                    'priority=MESSAGE_PRIORITY_HIGH content=Task id "conv/task-2" finished with result:\n'
                    "Duration: 2s\nCommand exited with code 1.\n"
                ),
            },
            {
                "step_index": 5,
                "source": "SYSTEM",
                "type": "SYSTEM_MESSAGE",
                "status": "DONE",
                "content": (
                    "[Message] timestamp=2026-12-30T21:02:00Z sender=conv/task-9 "
                    'priority=MESSAGE_PRIORITY_LOW content=Task id "conv/task-9" was canceled with result:\n'
                    "Tool execution was canceled\n"
                ),
            },
        )
        self.assertEqual(
            latest_finished(self.transcript), Finished("heavy cargo test", 0)
        )

    def test_antigravity_handles_truncated_command_and_tail_split(self) -> None:
        self.write(
            {
                "step_index": 1,
                "source": "MODEL",
                "type": "PLANNER_RESPONSE",
                "status": "DONE",
                "tool_calls": [
                    {
                        "name": "run_command",
                        "args": {
                            "CommandLine": '"pytest -q\\nsecond line<truncated 500 bytes>'
                        },
                    }
                ],
            },
            antigravity_result(2, exit_code=1),
        )
        self.assertEqual(
            latest_finished(self.transcript), Finished("pytest -q\nsecond line", 1)
        )
        self.write(antigravity_result(99, exit_code=0))
        self.assertEqual(
            latest_finished(self.transcript), Finished("(earlier command)", 0)
        )
        self.write(antigravity_task_done(100, "conv/task-7", 3))
        self.assertEqual(
            latest_finished(self.transcript),
            Finished("background task conv/task-7", 3),
        )

    def test_grok_shell_results_carry_exit_codes_and_a_success_clears_one(
        self,
    ) -> None:
        self.write(grok_result("npm test", 1))
        self.assertEqual(latest_finished(self.transcript), Finished("npm test", 1))
        self.write(grok_result("npm test", 1), grok_result("true", 0))
        self.assertEqual(latest_finished(self.transcript), Finished("true", 0))

    def test_grok_searches_and_unfinished_commands_are_not_counted(self) -> None:
        self.write(
            grok_result("npm test", 0),
            grok_result("needle", 1, output_type="GrepSearch"),
            grok_result("sleep 60", None),
        )
        self.assertEqual(latest_finished(self.transcript), Finished("npm test", 0))

    def muse_session(self, *records: JSON) -> Path:
        sessions = self.transcript.with_name("sessions")
        folder = sessions / "2026/12/31/muse-session"
        folder.mkdir(parents=True)
        _ = (folder / "session.jsonl").write_text(
            "".join(json.dumps(record) + "\n" for record in records)
        )
        return sessions

    def test_muse_is_read_from_the_session_its_event_names(self) -> None:
        sessions = self.muse_session(
            muse_output("wrote 11 bytes"),
            muse_output({"chunk_id": "exec-1-1", "command": "true", "exit_code": 0}),
            muse_output(
                {"chunk_id": "exec-2-1", "command": "npm test", "exit_code": 3}
            ),
        )
        self.assertEqual(
            latest_finished(sessions, "muse-session"), Finished("npm test", 3)
        )
        with self.assertRaises(OSError):
            _ = latest_finished(sessions, "another-session")
        with self.assertRaises(OSError):
            _ = latest_finished(sessions.with_name("missing.db"), "muse-session")

    def test_muse_session_names_cannot_leave_the_session_folder(self) -> None:
        sessions = self.muse_session(
            muse_output({"chunk_id": "exec-1-1", "command": "true", "exit_code": 0})
        )
        outside = sessions.parent / "outside"
        outside.mkdir()
        _ = (outside / "session.jsonl").write_text(
            (sessions / "2026/12/31/muse-session/session.jsonl").read_text()
        )
        for name in (
            "",
            ".",
            "..",
            "../../../../outside",
            "./muse-session",
            "muse-session/",
            "muse-*",
            str(outside),
        ):
            with self.subTest(name=name), self.assertRaises(FileNotFoundError):
                _ = latest_finished(sessions, name)

    def test_muse_running_and_already_reported_results_are_not_counted(self) -> None:
        sessions = self.muse_session(
            muse_output({"chunk_id": "exec-1-1", "command": "bad", "exit_code": 3}),
            muse_output({"chunk_id": "exec-2-1", "command": "good", "exit_code": 0}),
            muse_output(
                {
                    "chunk_id": "exec-3-1",
                    "command": "sleep 60",
                    "execution_state": "background_running",
                }
            ),
            muse_output(
                {
                    "chunk_id": "exec-1-2",
                    "command": "bad",
                    "exit_code": 3,
                    "terminal_already_reported": True,
                }
            ),
        )
        self.assertEqual(latest_finished(sessions, "muse-session"), Finished("good", 0))

    def opencode_database(self, *rows: tuple[str, int, str, JSON]) -> Path:
        database = self.transcript.with_name("opencode.db")
        with closing(sqlite3.connect(database)) as connection, connection:
            for table in ("session_part", "session_message"):
                _ = connection.execute(
                    f"create table {table} (session_id text, type text, time_created integer, data text)"
                )
            _ = connection.execute("create table session_v2 (id text)")
            _ = connection.executemany(
                "insert into session_v2 values (?)", [("mine",), ("other",), ("new",)]
            )
            for session, at, kind, data in rows:
                stored = {**data, "time": {"completed": at}}
                _ = connection.execute(
                    OPENCODE_INSERTS[kind],
                    (session, kind, 0 if kind == "tool" else at, json.dumps(stored)),
                )
        return database

    def test_opencode_reads_the_sessions_own_shell_results(self) -> None:
        database = self.opencode_database(
            ("mine", 1, "tool", opencode_shell("true", {"exit": 0})),
            ("mine", 2, "tool", opencode_shell("npm test", {"exit": 3})),
            ("mine", 3, "tool", opencode_shell("sleep 60", {"status": "running"})),
            ("mine", 4, "tool", opencode_shell("", {"exit": 0}, name="execute")),
            ("other", 5, "tool", opencode_shell("true", {"exit": 0})),
        )
        self.assertEqual(latest_finished(database, "mine"), Finished("npm test", 3))
        self.assertEqual(latest_finished(database, "other"), Finished("true", 0))
        self.assertIsNone(latest_finished(database, "new"))
        with self.assertRaises(LookupError):
            _ = latest_finished(database, "unknown")

    def test_opencode_background_result_counts_when_it_arrives(self) -> None:
        database = self.opencode_database(
            ("mine", 1, "tool", opencode_shell("npm test", {"status": "running"})),
            ("mine", 2, "tool", opencode_shell("true", {"exit": 0})),
            (
                "mine",
                3,
                "synthetic",
                {
                    "metadata": {"source": "shell", "state": "completed", "exit": 5},
                    "description": "npm test",
                },
            ),
        )
        self.assertEqual(latest_finished(database, "mine"), Finished("npm test", 5))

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
