"""Runs back-up-agent-history.sh between scratch homes and folders, and against a host that can't be reached."""

from __future__ import annotations

import os
import re
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from typing import final, override

SCRIPT = (
    Path(__file__).resolve().parents[1]
    / "scripts"
    / "sync"
    / "back-up-agent-history.sh"
)
UNREACHABLE = "unreachable.invalid:Backups/air/"
DAY = 24 * 60 * 60
PEBIBYTE = 2**50


@final
class AgentHistoryBackupTest(unittest.TestCase):
    @override
    def setUp(self) -> None:
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.home = root / "home"
        self.other_home = root / "other-home"
        self.backup = root / "backup"
        self.backup.mkdir()
        self.transcript = self.home / ".claude/projects/-Users-tyler-Code/session.jsonl"
        self.saved = (
            self.home / ".local/share/recall/gone/2026-06-03_claude_Code_gone.md"
        )
        for path, text in (
            (self.transcript, "turn one\n"),
            (self.saved, "only copy\n"),
        ):
            path.parent.mkdir(parents=True)
            path.write_text(text)

    def last_copied(self, destination: str) -> Path:
        name = "last-copied-" + re.sub("[^A-Za-z0-9]", "-", destination)
        return self.home / ".local/state/agent-history-backup" / name

    def run_backup(
        self,
        destination: str,
        source_home: Path | str | None = None,
        tools: Path | None = None,
    ) -> subprocess.CompletedProcess[str]:
        source = self.home if source_home is None else source_home
        path = os.environ["PATH"] if tools is None else f"{tools}:{os.environ['PATH']}"
        return subprocess.run(
            [SCRIPT, str(source), destination],
            env={**os.environ, "HOME": str(self.home), "PATH": path},
            capture_output=True,
            text=True,
            check=False,
        )

    def test_each_folder_is_copied_under_its_path_in_the_home_folder(self) -> None:
        self.assertEqual(self.run_backup(f"{self.backup}/").returncode, 0)
        self.assertEqual(
            (
                self.backup / ".claude/projects/-Users-tyler-Code/session.jsonl"
            ).read_text(),
            "turn one\n",
        )
        self.assertEqual(
            (
                self.backup / ".local/share/recall/gone/2026-06-03_claude_Code_gone.md"
            ).read_text(),
            "only copy\n",
        )
        self.assertFalse((self.backup / ".codex").exists())

    def test_another_macs_history_is_copied_into_a_folder_here(self) -> None:
        theirs = (
            self.other_home / ".grok/sessions/%2FUsers%2Ftyler/abc/chat_history.jsonl"
        )
        theirs.parent.mkdir(parents=True)
        theirs.write_text("grok turn\n")
        destination = self.home / "Backups" / "pro"
        result = self.run_backup(f"{destination}/", self.other_home)
        self.assertEqual(result.returncode, 0)
        copied = destination / ".grok/sessions/%2FUsers%2Ftyler/abc/chat_history.jsonl"
        self.assertEqual(copied.read_text(), "grok turn\n")

    def test_a_destination_whose_folders_are_missing_is_made(self) -> None:
        destination = self.backup / "Backups" / "air"
        self.assertEqual(self.run_backup(f"{destination}/").returncode, 0)
        copied = destination / ".claude/projects/-Users-tyler-Code/session.jsonl"
        self.assertTrue(copied.exists())

    def test_a_transcript_gone_here_stays_there_and_a_grown_one_is_updated(
        self,
    ) -> None:
        self.run_backup(f"{self.backup}/")
        self.saved.unlink()
        self.transcript.write_text("turn one\nturn two\n")
        os.utime(self.transcript, (time.time() + 60, time.time() + 60))
        self.assertEqual(self.run_backup(f"{self.backup}/").returncode, 0)
        self.assertTrue(
            (
                self.backup / ".local/share/recall/gone/2026-06-03_claude_Code_gone.md"
            ).exists()
        )
        self.assertEqual(
            (
                self.backup / ".claude/projects/-Users-tyler-Code/session.jsonl"
            ).read_text(),
            "turn one\nturn two\n",
        )

    def test_a_copy_that_would_leave_under_10_gb_free_is_refused(self) -> None:
        huge = self.home / ".claude/projects/-Users-tyler-Code/huge.jsonl"
        with huge.open("wb") as sparse:
            sparse.truncate(PEBIBYTE)
        result = self.run_backup(f"{self.backup}/")
        self.assertEqual(result.returncode, 1)
        self.assertIn(
            "under the 10 GB this copy keeps free, so nothing was copied",
            result.stderr,
        )
        self.assertFalse((self.backup / ".claude").exists())

    def test_a_copy_records_when_it_was_made(self) -> None:
        destination = f"{self.backup}/"
        self.run_backup(destination)
        copied_at = int(self.last_copied(destination).read_text())
        self.assertAlmostEqual(copied_at, time.time(), delta=60)

    def test_an_unreachable_host_waits_while_the_last_copy_is_recent(self) -> None:
        self.last_copied(UNREACHABLE).parent.mkdir(parents=True)
        self.last_copied(UNREACHABLE).write_text(f"{int(time.time()) - DAY}\n")
        result = self.run_backup(UNREACHABLE)
        self.assertEqual(result.returncode, 0)
        self.assertIn(
            "unreachable.invalid is not reachable over SSH; the last copy at",
            result.stdout,
        )

    def test_an_unreachable_host_fails_once_the_last_copy_is_a_week_old(self) -> None:
        self.last_copied(UNREACHABLE).parent.mkdir(parents=True)
        self.last_copied(UNREACHABLE).write_text(f"{int(time.time()) - 8 * DAY}\n")
        result = self.run_backup(UNREACHABLE)
        self.assertEqual(result.returncode, 1)
        self.assertIn("has not been reachable over SSH for a week", result.stderr)

    def copy_that_breaks_off(
        self, *, copies_that_break: int, answers_after: bool
    ) -> tuple[subprocess.CompletedProcess[str], int]:
        tools = self.home / "tools"
        tools.mkdir()
        tried = tools / "tried"
        answers = "exit 0" if answers_after else f"[ ! -e {tried} ]"
        for name, body in (
            ("ssh", answers),
            (
                "rsync",
                f"echo x >> {tried}\n[ $(wc -l < {tried}) -gt {copies_that_break} ] || exit 12",
            ),
        ):
            (tools / name).write_text(f"#!/bin/sh\n{body}\n")
            (tools / name).chmod(0o755)
        self.last_copied(UNREACHABLE).parent.mkdir(parents=True)
        self.last_copied(UNREACHABLE).write_text(f"{int(time.time()) - DAY}\n")
        result = self.run_backup(UNREACHABLE, tools=tools)
        return result, len(tried.read_text().splitlines())

    def test_a_copy_that_breaks_off_is_tried_once_more(self) -> None:
        result, tries = self.copy_that_breaks_off(
            copies_that_break=1, answers_after=True
        )
        self.assertEqual((result.returncode, tries), (0, 2))
        copied_at = int(self.last_copied(UNREACHABLE).read_text())
        self.assertAlmostEqual(copied_at, time.time(), delta=60)

    def test_a_copy_that_breaks_off_twice_fails(self) -> None:
        result, tries = self.copy_that_breaks_off(
            copies_that_break=2, answers_after=True
        )
        self.assertEqual((result.returncode, tries), (12, 2))

    def test_a_copy_cut_off_by_the_host_going_away_waits_for_a_later_run(self) -> None:
        result, tries = self.copy_that_breaks_off(
            copies_that_break=1, answers_after=False
        )
        self.assertEqual((result.returncode, tries), (0, 1))
        self.assertIn("is not reachable over SSH; the last copy at", result.stdout)

    def test_an_unreachable_source_mac_is_handled_the_same_way(self) -> None:
        result = self.run_backup(f"{self.backup}/", "unreachable.invalid:")
        self.assertEqual(result.returncode, 1)
        self.assertIn("has not been reachable over SSH for a week", result.stderr)

    def test_a_mac_never_copied_fails_while_the_host_is_unreachable(self) -> None:
        self.assertEqual(self.run_backup(UNREACHABLE).returncode, 1)


if __name__ == "__main__":
    unittest.main()
