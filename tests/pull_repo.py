# Copyright (C) 2026 Tyler Laprade. SPDX-License-Identifier: GPL-3.0-only
"""Runs the daily sync's pull on scratch repos, where another session's edits sit uncommitted."""

from __future__ import annotations

import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import final, override

SCRIPT = Path(__file__).resolve().parents[1] / "scripts/sync/pull-repo.sh"


@final
class PullRepoTest(unittest.TestCase):
    @override
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        self.origin = root / "origin.git"
        self.author = root / "author"
        self.checkout = root / "checkout"
        self.git(root, "init", "--quiet", "--bare", str(self.origin))
        self.git(root, "clone", "--quiet", str(self.origin), str(self.author))
        self.identify(self.author)
        for name in ("a.txt", "b.txt"):
            (self.author / name).write_text("base\n")
        self.git(self.author, "add", ".")
        self.git(self.author, "commit", "--quiet", "-m", "base")
        self.git(self.author, "push", "--quiet", "-u", "origin", "HEAD")
        self.git(root, "clone", "--quiet", str(self.origin), str(self.checkout))
        self.identify(self.checkout)

    def git(self, repo: Path, *arguments: str) -> str:
        return subprocess.run(["git", "-C", str(repo), *arguments], capture_output=True, text=True, check=True).stdout

    def identify(self, repo: Path) -> None:
        self.git(repo, "config", "user.name", "Test")
        self.git(repo, "config", "user.email", "test@example.com")

    def commit_upstream(self, name: str, text: str) -> None:
        (self.author / name).write_text(text)
        self.git(self.author, "add", name)
        self.git(self.author, "commit", "--quiet", "-m", f"change {name}")
        self.git(self.author, "push", "--quiet")

    def pull(self) -> subprocess.CompletedProcess[str]:
        return subprocess.run([str(SCRIPT), str(self.checkout)], capture_output=True, text=True, check=False)

    def head(self, repo: Path) -> str:
        return self.git(repo, "rev-parse", "HEAD").strip()

    def test_it_pulls_past_edits_to_other_files(self) -> None:
        self.commit_upstream("a.txt", "upstream\n")
        (self.checkout / "b.txt").write_text("in progress\n")
        result = self.pull()
        self.assertEqual((result.returncode, result.stdout), (0, ""))
        self.assertEqual(self.head(self.checkout), self.head(self.author))
        self.assertEqual((self.checkout / "b.txt").read_text(), "in progress\n")

    def test_it_waits_on_an_edit_to_a_file_the_pull_changes(self) -> None:
        before = self.head(self.checkout)
        self.commit_upstream("a.txt", "upstream\n")
        (self.checkout / "a.txt").write_text("in progress\n")
        result = self.pull()
        self.assertEqual((result.returncode, result.stdout), (0, "a.txt\n"))
        self.assertEqual(self.head(self.checkout), before)
        self.assertEqual((self.checkout / "a.txt").read_text(), "in progress\n")

    def test_it_waits_on_an_untracked_file_the_pull_adds(self) -> None:
        self.commit_upstream("c.txt", "upstream\n")
        (self.checkout / "c.txt").write_text("in progress\n")
        result = self.pull()
        self.assertEqual((result.returncode, result.stdout), (0, "c.txt\n"))
        self.assertEqual((self.checkout / "c.txt").read_text(), "in progress\n")

    def test_nothing_to_pull_is_quiet(self) -> None:
        result = self.pull()
        self.assertEqual((result.returncode, result.stdout), (0, ""))

    def test_a_checkout_with_its_own_commits_merges_the_upstream(self) -> None:
        self.commit_upstream("a.txt", "upstream\n")
        (self.checkout / "b.txt").write_text("local\n")
        self.git(self.checkout, "commit", "--quiet", "-am", "local")
        local = self.head(self.checkout)
        result = self.pull()
        self.assertEqual((result.returncode, result.stdout), (0, ""))
        for commit in (local, self.head(self.author)):
            self.git(self.checkout, "merge-base", "--is-ancestor", commit, "HEAD")
        self.assertEqual(((self.checkout / "a.txt").read_text(), (self.checkout / "b.txt").read_text()), ("upstream\n", "local\n"))

    def test_a_conflicting_merge_is_undone_and_fails(self) -> None:
        self.commit_upstream("a.txt", "upstream\n")
        (self.checkout / "a.txt").write_text("local\n")
        self.git(self.checkout, "commit", "--quiet", "-am", "local")
        local = self.head(self.checkout)
        (self.checkout / "b.txt").write_text("in progress\n")
        result = self.pull()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("left as it was", result.stderr)
        self.assertEqual(self.head(self.checkout), local)
        self.assertEqual((self.checkout / "a.txt").read_text(), "local\n")
        self.assertEqual((self.checkout / "b.txt").read_text(), "in progress\n")
        self.assertFalse((self.checkout / ".git/MERGE_HEAD").exists())


if __name__ == "__main__":
    unittest.main()
