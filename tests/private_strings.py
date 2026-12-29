# Copyright (C) 2026 Tyler Laprade. SPDX-License-Identifier: GPL-3.0-only
"""Runs the daily sync's private-strings check on a scratch public repo, with private terms planted in settings files."""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import final, override
from unittest import mock

from tests.lib.git_config import TEST_GIT_CONFIG

SCRIPT = Path(__file__).resolve().parents[1] / "scripts/sync/private-strings.py"


@final
class PrivateStringsTest(unittest.TestCase):
    @override
    def setUp(self) -> None:
        self.enterContext(
            mock.patch.dict(os.environ, {"GIT_CONFIG_GLOBAL": TEST_GIT_CONFIG})
        )
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        self.repo = root / "dotfiles"
        self.private = root / "dotfiles-private"
        (self.private / "hex").mkdir(parents=True)
        (self.private / "private-strings.txt").write_text(
            "# Never committed to dotfiles\nZorblat\n"
        )
        vocabulary: dict[str, list[str]] = {
            "Quillon": [],
            "Zorblat": [],
            "Claude": [],
            "Zephyrine": ["zephyr een"],
        }
        (self.private / "hex/vocabulary.json").write_text(json.dumps(vocabulary))
        self.git("init", "--quiet", str(self.repo), cwd=root)
        self.git("config", "user.name", "Test")
        self.git("config", "user.email", "test@example.com")
        (self.repo / "settings.json").write_text(
            '{\n  "spelling": ["Zorblat"],\n  "app": "Claude"\n}\n'
        )
        self.git("add", ".")
        self.git("commit", "--quiet", "-m", "base")

    def git(self, *arguments: str, cwd: Path | None = None) -> None:
        folder = self.repo if cwd is None else cwd
        subprocess.run(
            ["git", *arguments], cwd=folder, capture_output=True, text=True, check=True
        )

    def check(self, *paths: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [str(SCRIPT), str(self.repo), str(self.private), *paths],
            capture_output=True,
            text=True,
            check=False,
        )

    def test_a_planted_family_name_is_found_with_its_file_and_line(self) -> None:
        (self.repo / "settings.json").write_text(
            '{\n  "spelling": ["Zorblat"],\n  "app": "Claude",\n  "note": "for zorblat"\n}\n'
        )
        result = self.check("settings.json")
        self.assertEqual(
            (result.returncode, result.stdout), (1, "settings.json:4: Zorblat\n")
        )

    def test_a_vocabulary_term_the_repo_does_not_use_is_private(self) -> None:
        (self.repo / "dock.json").write_text(
            '{\n  "folder": "Zephyrine\'s drawings"\n}\n'
        )
        result = self.check("dock.json")
        self.assertEqual(
            (result.returncode, result.stdout), (1, "dock.json:2: Zephyrine\n")
        )

    def test_a_vocabulary_term_the_repo_already_uses_passes(self) -> None:
        (self.repo / "settings.json").write_text(
            '{\n  "spelling": ["Zorblat"],\n  "app": "Claude",\n  "editor": "Claude"\n}\n'
        )
        self.assertEqual(self.check("settings.json").returncode, 0)

    def test_a_vocabulary_term_on_the_pushed_default_branch_passes_on_an_older_branch(
        self,
    ) -> None:
        self.git("switch", "--quiet", "--create", "contribution")
        self.git("switch", "--quiet", "-")
        (self.repo / "dock.json").write_text('{\n  "folder": "Zephyrine"\n}\n')
        self.git("add", ".")
        self.git("commit", "--quiet", "-m", "public")
        self.git("update-ref", "refs/remotes/origin/HEAD", "HEAD")
        self.git("switch", "--quiet", "contribution")
        (self.repo / "dock.json").write_text('{\n  "folder": "Zephyrine"\n}\n')
        self.assertEqual(self.check("dock.json").returncode, 0)

    def test_a_private_string_already_committed_in_an_unchanged_line_passes(
        self,
    ) -> None:
        (self.repo / "settings.json").write_text(
            '{\n  "spelling": ["Zorblat"],\n  "app": "Claude",\n  "theme": "dark"\n}\n'
        )
        self.assertEqual(self.check("settings.json").returncode, 0)

    def test_a_changed_line_that_already_held_a_private_string_is_found(self) -> None:
        (self.repo / "settings.json").write_text(
            '{\n  "spelling": ["Zorblat", "Smith"],\n  "app": "Claude"\n}\n'
        )
        result = self.check("settings.json")
        self.assertEqual(
            (result.returncode, result.stdout), (1, "settings.json:2: Zorblat\n")
        )

    def test_a_name_inside_a_longer_word_passes(self) -> None:
        (self.repo / "browser.json").write_text(
            '{\n  "label": "quillon-label",\n  "kind": "Tranquillon"\n}\n'
        )
        self.assertEqual(self.check("browser.json").returncode, 0)

    def test_a_private_string_after_an_odd_line_break_is_found(self) -> None:
        settings = self.repo / "settings.json"
        for mark in ("\r", "\f", "\u2028"):
            with self.subTest(mark=ascii(mark)):
                settings.write_bytes(f'{{"app": "Claude{mark}Quillon"}}\n'.encode())
                result = self.check("settings.json")
                self.assertEqual(
                    (result.returncode, result.stdout),
                    (1, "settings.json:1: Quillon\n"),
                )

    def test_without_the_private_lists_it_cannot_check(self) -> None:
        (self.private / "private-strings.txt").unlink()
        (self.repo / "dock.json").write_text("{}\n")
        self.assertEqual(self.check("dock.json").returncode, 2)


if __name__ == "__main__":
    unittest.main()
