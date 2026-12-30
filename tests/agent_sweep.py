from __future__ import annotations

import io
import json
import sqlite3
import subprocess
import tempfile
import unittest
from compression import zstd
from contextlib import closing, redirect_stdout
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


def review(turn: str, outcome: str, stamp: str) -> str:
    action = {"tool": "exec_command", "command": ["/bin/zsh", "-lc", turn]}
    request = {
        "role": "user",
        "type": "message",
        "internal_chat_message_metadata_passthrough": {"turn_id": turn},
        "content": [
            {"text": value}
            for value in (
                "Planned action JSON:\n",
                json.dumps(action),
                ">>> APPROVAL REQUEST END\n",
            )
        ],
    }
    done = {
        "type": "task_complete",
        "turn_id": turn,
        "last_agent_message": json.dumps(
            {"outcome": outcome, "rationale": "Outside scope"}
        ),
    }
    return "".join(
        json.dumps({"type": kind, "timestamp": stamp, "payload": row}) + "\n"
        for kind, row in (("response_item", request), ("event_msg", done))
    )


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

    def test_codex_worker_denials_join_claude_once_per_review(self) -> None:
        module = loaded()
        at = datetime.now(UTC).isoformat()
        with tempfile.TemporaryDirectory() as folder:
            module.HOME = Path(folder)
            codex = module.HOME / ".codex"
            codex.mkdir()
            (codex / "worker-worker.config.toml").symlink_to("trial.config.toml")
            (codex / "worker-lead.config.toml").touch()
            log = module.HOME / ".local/state/agents/auto-mode/blocks.jsonl"
            log.parent.mkdir(parents=True)
            log.write_text(
                json.dumps(
                    {
                        "session": "claude",
                        "time": at,
                        "cwd": "/work",
                        "reason": "Deploy",
                        "review_note": "Approved release. Policy updated.",
                    }
                )
                + "\n"
            )
            with closing(sqlite3.connect(codex / "state_5.sqlite")) as db:
                db.execute(
                    "CREATE TABLE threads(thread_source TEXT, rollout_path TEXT)"
                )
                db.executescript("""
                    CREATE TABLE thread_spawn_edges(parent_thread_id TEXT, child_thread_id TEXT);
                    INSERT INTO thread_spawn_edges VALUES ('worker','child'), ('child','helper'), ('lead','other');
                """)
                for parent, cwd in (
                    ("worker", "/work"),
                    ("helper", "/work"),
                    ("other", "/work"),
                    ("lead", "/work"),
                    ("worker", "/private/tmp/probe"),
                ):
                    path = codex / f"{parent}-{Path(cwd).name}.jsonl"
                    db.execute(
                        "INSERT INTO threads VALUES ('guardian_review', ?)",
                        (str(path),),
                    )
                    meta = {
                        "parent_thread_id": parent,
                        "cwd": cwd,
                        "thread_source": "guardian_review",
                    }
                    path.write_text(
                        json.dumps({"type": "session_meta", "payload": meta})
                        + "\n"
                        + review(
                            "first" if path.name == "worker-work.jsonl" else path.name,
                            "deny",
                            at,
                        )
                        + review("second", "allow", at)
                    )
                db.commit()
            first = module.auto_mode(1)
            self.assertEqual(module.auto_mode(1), first)
            blocks = cast("list[dict[str, object]]", first["blocks"])
            self.assertEqual(
                [b["session"] for b in blocks], ["claude", "worker", "helper"]
            )
            self.assertEqual(
                [blocks[1][key] for key in ("time", "tool", "reason")],
                [at, "exec_command", "Outside scope"],
            )
            self.assertEqual(
                cast("dict[str, list[str]]", json.loads(str(blocks[1]["input"])))[
                    "command"
                ][-1],
                "first",
            )
            with (codex / "worker-work.jsonl").open("a") as handle:
                handle.write(review("third", "deny", at))
            raw = codex / "worker-work.jsonl"
            compressed = raw.with_suffix(".jsonl.zst")
            compressed.write_bytes(zstd.compress(raw.read_bytes()))
            raw.unlink()
            with closing(sqlite3.connect(codex / "state_5.sqlite")) as db:
                db.execute(
                    "UPDATE threads SET rollout_path = ? WHERE rollout_path = ?",
                    (str(compressed), str(raw)),
                )
                db.commit()
            report = module.auto_mode(1)
            self.assertEqual(len(log.read_text().splitlines()), 4)
            printed = io.StringIO()
            with redirect_stdout(printed):
                module.print_auto_mode(report)
            self.assertIn("4 blocks", printed.getvalue())
            self.assertIn("Approved release. Policy updated.", printed.getvalue())
            self.assertIn("3 blocked: Outside scope", printed.getvalue())
            self.assertIn("Codex worker", printed.getvalue())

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
