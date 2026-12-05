"""Runs back-up-agent-history.sh with a scratch home, against a folder here or a host that can't be reached."""

from __future__ import annotations

import os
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


@final
class AgentHistoryBackupTest(unittest.TestCase):
    @override
    def setUp(self) -> None:
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.home = root / "home"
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
        self.last_copied = self.home / ".local/state/agent-history-backup/last-copied"

    def run_backup(self, destination: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [SCRIPT, destination],
            env={**os.environ, "HOME": str(self.home)},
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

    def test_a_destination_whose_folders_are_missing_is_made(self) -> None:
        destination = self.backup / "Backups" / "air"
        self.assertEqual(self.run_backup(f"{destination}/").returncode, 0)
        self.assertTrue(
            (destination / ".claude/projects/-Users-tyler-Code/session.jsonl").exists()
        )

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

    def test_a_copy_records_when_it_was_made(self) -> None:
        self.run_backup(f"{self.backup}/")
        self.assertAlmostEqual(int(self.last_copied.read_text()), time.time(), delta=60)

    def test_an_unreachable_host_waits_while_the_last_copy_is_recent(self) -> None:
        self.run_backup(f"{self.backup}/")
        result = self.run_backup(UNREACHABLE)
        self.assertEqual(result.returncode, 0)
        self.assertIn(
            "unreachable.invalid is not reachable over SSH; the last copy there is from",
            result.stdout,
        )

    def test_an_unreachable_host_fails_once_the_last_copy_is_a_week_old(self) -> None:
        self.last_copied.parent.mkdir(parents=True)
        self.last_copied.write_text(f"{int(time.time()) - 8 * DAY}\n")
        result = self.run_backup(UNREACHABLE)
        self.assertEqual(result.returncode, 1)
        self.assertIn("has not been reachable over SSH for a week", result.stderr)

    def test_a_mac_never_copied_fails_while_the_host_is_unreachable(self) -> None:
        self.assertEqual(self.run_backup(UNREACHABLE).returncode, 1)


if __name__ == "__main__":
    unittest.main()
