# Copyright (C) 2026 Tyler Laprade. SPDX-License-Identifier: GPL-3.0-only
"""Runs keep-shell-files.sh around commands that touch a throwaway home folder's shell startup files."""

from __future__ import annotations

import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import final, override

REPOSITORY = Path(__file__).resolve().parents[1]
GUARD = REPOSITORY / "scripts/setup/keep-shell-files.sh"
ZSHRC = "export PATH=$HOME/.local/bin:$PATH\n"


@final
class KeepShellFilesTest(unittest.TestCase):
    @override
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        self.home = root / "home"
        self.repo = root / "dotfiles"
        self.home.mkdir()
        self.repo.mkdir()
        (self.repo / ".zshrc").write_text(ZSHRC)
        (self.home / ".zshrc").symlink_to(self.repo / ".zshrc")
        (self.home / ".profile").write_text("umask 022\n")

    def guard(self, script: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["/bin/bash", str(GUARD), "Example's installer", "/bin/bash", "-c", script],
            capture_output=True,
            text=True,
            check=False,
            env={"HOME": str(self.home), "PATH": os.environ["PATH"]},
        )

    def assert_untouched(self) -> None:
        self.assertTrue((self.home / ".zshrc").is_symlink())
        self.assertEqual(
            (self.home / ".zshrc").resolve(), (self.repo / ".zshrc").resolve()
        )
        self.assertEqual((self.repo / ".zshrc").read_text(), ZSHRC)
        self.assertEqual((self.home / ".profile").read_text(), "umask 022\n")
        self.assertFalse((self.home / ".bash_profile").exists())

    def test_a_command_that_leaves_them_alone_exits_as_it_does(self) -> None:
        self.assertEqual(self.guard("true").returncode, 0)
        result = self.guard("exit 7")
        self.assertEqual((result.returncode, result.stderr), (7, ""))
        self.assert_untouched()

    def test_a_line_added_through_the_link_is_taken_out_of_the_repo(self) -> None:
        result = self.guard(
            'echo "export PATH=$HOME/.example/bin:$PATH" >> "$HOME/.zshrc"'
        )
        self.assertEqual(result.returncode, 1)
        self.assertIn(
            "Example's installer changed .zshrc in the home folder", result.stderr
        )
        self.assert_untouched()

    def test_a_link_replaced_with_a_copy_is_linked_again(self) -> None:
        result = self.guard(
            'cp "$HOME/.zshrc" /dev/null; rm "$HOME/.zshrc"; printf "copy\\n" > "$HOME/.zshrc"'
        )
        self.assertEqual(result.returncode, 1)
        self.assert_untouched()

    def test_new_and_changed_files_are_put_back_and_each_named(self) -> None:
        result = self.guard(
            'echo extra >> "$HOME/.profile"; echo new > "$HOME/.bash_profile"'
        )
        self.assertEqual(result.returncode, 1)
        self.assertIn(
            "changed .bash_profile .profile in the home folder", result.stderr
        )
        self.assert_untouched()

    def test_a_removed_file_comes_back(self) -> None:
        self.assertEqual(self.guard('rm "$HOME/.profile" "$HOME/.zshrc"').returncode, 1)
        self.assert_untouched()

    def test_a_failing_command_that_also_changed_them_keeps_its_status(self) -> None:
        result = self.guard('echo extra >> "$HOME/.zshrc"; exit 5')
        self.assertEqual(result.returncode, 5)
        self.assert_untouched()


if __name__ == "__main__":
    unittest.main()
