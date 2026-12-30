# Copyright (C) 2026 Tyler Laprade. SPDX-License-Identifier: GPL-3.0-only
"""Runs the daily sync's check for uncommitted edits to the settings syncs' own code on a scratch repo."""

from __future__ import annotations

import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import final, override
from unittest import mock

from tests.lib.git_config import TEST_GIT_CONFIG

SCRIPT = Path(__file__).resolve().parents[1] / "scripts/sync/settings-code-edits.sh"
FILES = (
    "scripts/sync/sync-hex.py",
    "scripts/sync/sync-dotfiles.sh",
    "scripts/sync/threeway.py",
    "scripts/sync/antigravity_rules.py",
    "scripts/sync/codex_app_server.py",
    "scripts/sync/merge-settings.py",
    "scripts/sync/private_settings.py",
    "scripts/sync/prune-caches.sh",
    "scripts/setup/night-shift.swift",
    "scripts/setup/macos-defaults.conf",
    "scripts/setup/night-shift.json",
    "scripts/setup/macos-defaults/com.apple.dock.json",
    "scripts/bin/machine-role.sh",
    "scripts/commit-own.sh",
    "AGENTS.md",
)


@final
class SettingsCodeEditsTest(unittest.TestCase):
    @override
    def setUp(self) -> None:
        self.enterContext(
            mock.patch.dict(os.environ, {"GIT_CONFIG_GLOBAL": TEST_GIT_CONFIG})
        )
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.repo = Path(directory.name)
        self.git("init", "--quiet")
        self.git("config", "user.name", "Test")
        self.git("config", "user.email", "test@example.com")
        for name in FILES:
            (self.repo / name).parent.mkdir(parents=True, exist_ok=True)
            (self.repo / name).write_text("committed\n")
        self.git("add", ".")
        self.git("commit", "--quiet", "-m", "base")

    def git(self, *arguments: str) -> None:
        subprocess.run(
            ["git", "-C", str(self.repo), *arguments], capture_output=True, check=True
        )

    def edit(self, *names: str) -> None:
        for name in names:
            (self.repo / name).write_text("in progress\n")

    def edits(self) -> list[str]:
        result = subprocess.run(
            [str(SCRIPT), str(self.repo)], capture_output=True, text=True, check=True
        )
        return result.stdout.splitlines()

    def test_a_clean_checkout_lists_nothing(self) -> None:
        self.assertEqual(self.edits(), [])

    def test_edits_to_the_settings_code_are_listed(self) -> None:
        code = [
            "scripts/bin/machine-role.sh",
            "scripts/commit-own.sh",
            "scripts/setup/macos-defaults.conf",
            "scripts/setup/night-shift.swift",
            "scripts/sync/antigravity_rules.py",
            "scripts/sync/codex_app_server.py",
            "scripts/sync/merge-settings.py",
            "scripts/sync/private_settings.py",
            "scripts/sync/sync-dotfiles.sh",
            "scripts/sync/sync-hex.py",
            "scripts/sync/threeway.py",
        ]
        self.edit(*code)
        self.assertEqual(self.edits(), code)

    def test_a_staged_edit_counts(self) -> None:
        self.edit("scripts/sync/threeway.py")
        self.git("add", "scripts/sync/threeway.py")
        self.assertEqual(self.edits(), ["scripts/sync/threeway.py"])

    def test_settings_data_and_other_files_are_left_out(self) -> None:
        self.edit(
            "scripts/setup/night-shift.json",
            "scripts/setup/macos-defaults/com.apple.dock.json",
            "scripts/sync/prune-caches.sh",
            "AGENTS.md",
        )
        self.assertEqual(self.edits(), [])


if __name__ == "__main__":
    unittest.main()
