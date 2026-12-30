from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import override
from unittest import mock

from scripts.sync import threeway
from tests.lib.settings_mac import SettingsHome

SCRIPT = Path(__file__).resolve().parents[1] / "scripts/sync/undo-settings.py"


class UndoTest(SettingsHome):
    @override
    def setUp(self) -> None:
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.state = self.home / ".local/state/dotfiles-sync"
        self.enterContext(mock.patch.object(threeway, "BASE_DIR", self.state))
        self.path = self.home / "prefs.json"

    def undo(self, name: str) -> int:
        return subprocess.run(
            [sys.executable, str(SCRIPT), name],
            capture_output=True,
            env={**os.environ, "HOME": str(self.home)},
            check=False,
        ).returncode

    def test_every_revision_can_be_undone_including_creation(self) -> None:
        threeway.write_json(self.path, {"choice": 1})
        original = self.path.read_bytes()
        threeway.write_json(self.path, {"choice": 2})
        first, second = sorted((self.state / "undo").glob("*.plist"))
        self.assertEqual(second.stat().st_mode & 0o777, 0o600)
        self.assertNotEqual(self.undo(first.stem), 0)
        self.assertEqual(self.undo(second.stem), 0)
        self.assertEqual(self.path.read_bytes(), original)
        self.assertEqual(self.undo(first.stem), 0)
        self.assertFalse(self.path.exists())
        self.assertEqual(len(list((self.state / "undo").glob("*.plist"))), 4)

    def test_public_and_private_repo_files_use_git_only(self) -> None:
        for root in ["dotfiles", "dotfiles-private"]:
            folder = Path.home() / "Code" / root
            folder.mkdir(parents=True)
            threeway.write_json(folder / "example.json", {"choice": 1})
        self.assertFalse((self.state / "undo").exists())

    def test_backup_failure_prevents_write(self) -> None:
        self.path.write_bytes(b"old")
        self.state.mkdir(parents=True)
        (self.state / "undo").touch()
        with self.assertRaises(OSError):
            threeway.write_json(self.path, {"choice": 3})
        self.assertEqual(self.path.read_bytes(), b"old")

    def test_simultaneous_edit_wins(self) -> None:
        self.path.write_bytes(b"newer")
        with self.assertRaises(ValueError):
            threeway.replace_file(self.path, b"old", b"sync")
        self.assertEqual(self.path.read_bytes(), b"newer")


class FileSyncTest(SettingsHome):
    @override
    def setUp(self) -> None:
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.repo = self.home / "repo"
        self.live = self.home / "live"

    def sync(self, script: str) -> int:
        return subprocess.run(
            [
                sys.executable,
                str(SCRIPT.with_name(script)),
                str(self.repo),
                str(self.live),
            ],
            capture_output=True,
            env={"HOME": str(self.home), "PATH": "/opt/homebrew/bin:/usr/bin:/bin"},
            check=False,
        ).returncode

    def test_graphite_keeps_local_id_and_merges_settings_by_key(self) -> None:
        self.live.write_text(
            '{"gtiConfigs":[{"key":"gti.install-uuid","value":"local"},{"key":"theme","value":"a"}]}'
        )
        self.repo.write_text('{"gtiConfigs":[{"key":"theme","value":"a"}]}')
        self.assertEqual(self.sync("sync-graphite.py"), 0)
        self.repo.write_text('{"gtiConfigs":[{"key":"theme","value":"b"}]}')
        self.assertEqual(self.sync("sync-graphite.py"), 0)
        self.assertIn('"local"', self.live.read_text())
        self.assertIn('"b"', self.live.read_text())
        self.repo.write_text('{"gtiConfigs":[]}')
        self.assertEqual(self.sync("sync-graphite.py"), 0)
        self.assertNotIn('"b"', self.live.read_text())
        self.assertIn('"local"', self.live.read_text())
        self.assertNotIn("local", self.repo.read_text())

    def test_helix_refuses_empty_store_and_accepts_new_arguments(self) -> None:
        initial = '[language-server.example]\nargs=["one","two"]\n'
        self.live.write_text(initial)
        self.repo.write_text(initial)
        self.assertEqual(self.sync("sync-helix-languages.py"), 0)
        replacement = initial.replace("two", "three")
        self.repo.write_text(replacement)
        self.assertEqual(self.sync("sync-helix-languages.py"), 0)
        self.assertEqual(self.live.read_text(), replacement)
        self.repo.write_text("[unrelated]\nargs=[]\n")
        self.assertNotEqual(self.sync("sync-helix-languages.py"), 0)
        self.assertEqual(self.live.read_text(), replacement)
