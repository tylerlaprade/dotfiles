"""Runs scripts/ci/mac-work.py on pushes to a copy of this repository's checkout, and breaks a copy's unused files the
way the offline Mac check does."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import final, override
from unittest import mock

from tests.lib.git_config import TEST_GIT_CONFIG

REPOSITORY = Path(__file__).resolve().parents[1]
SETUP_FILES = REPOSITORY / "scripts/ci/offline-mac/setup_files.py"
HOOKED = "\n\nAgent-Harness: Claude Code"


@final
class MacWorkTest(unittest.TestCase):
    @override
    def setUp(self) -> None:
        self.enterContext(
            mock.patch.dict(os.environ, {"GIT_CONFIG_GLOBAL": TEST_GIT_CONFIG})
        )
        self.checkout = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        for folder in ("scripts", "tests"):
            _ = shutil.copytree(
                REPOSITORY / folder,
                self.checkout / folder,
                symlinks=True,
                ignore=shutil.ignore_patterns("__pycache__"),
            )
        (self.checkout / "scripts/push-tests.py").chmod(0o644)
        _ = self.git("init", "--quiet", "--initial-branch=master")
        _ = self.git("config", "user.name", "Test")
        _ = self.git("config", "user.email", "test@example.com")
        self.before = self.commit("start", {"notes.md": "Notes\n"})
        _ = self.git("update-ref", "refs/remotes/origin/HEAD", self.before)

    def git(self, *arguments: str) -> str:
        return subprocess.run(
            ["git", *arguments],
            cwd=self.checkout,
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()

    def commit(self, message: str, files: dict[str, str]) -> str:
        for name, text in files.items():
            path = self.checkout / name
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("a") as file:
                _ = file.write(text)
        _ = self.git("add", "--all")
        _ = self.git("commit", "--quiet", "--message", message)
        return self.git("rev-parse", "HEAD")

    def work(self, before: str, commit: str) -> dict[str, str]:
        said = subprocess.run(
            [
                sys.executable,
                self.checkout / "scripts/ci/mac-work.py",
                before,
                commit,
            ],
            capture_output=True,
            text=True,
            check=True,
        ).stdout
        return dict(line.split("=", 1) for line in said.splitlines())

    def test_a_push_the_setup_never_uses_needs_no_mac(self) -> None:
        commit = self.commit(
            f"Change a tool{HOOKED}",
            {
                "scripts/share-file.py": "\n",
                "tests/share_file.py": "\n",
                "scripts/setup/dock.json": "\n",
                "AGENTS.md": "More\n",
            },
        )
        self.assertEqual(
            self.work(self.before, commit), {"offline_mac": "false", "tests": ""}
        )

    def test_any_file_of_a_push_the_setup_may_use_needs_the_offline_mac(self) -> None:
        for name in (
            "install.sh",
            "scripts/sync/upgrade-tools.sh",
            "scripts/ci/offline-mac/standin.py",
            "a-new-file.sh",
        ):
            with self.subTest(name):
                before = self.git("rev-parse", "HEAD")
                _ = self.commit(f"Change it{HOOKED}", {name: "\n"})
                commit = self.commit(f"Notes{HOOKED}", {"notes.md": "More\n"})
                self.assertEqual(self.work(before, commit)["offline_mac"], "true")

    def test_a_commit_made_without_our_hooks_gets_its_covering_mac_tests(self) -> None:
        hooked = self.commit(f"Hooked{HOOKED}", {"scripts/heavy.py": "\n"})
        commit = self.commit("From the cloud", {"scripts/share-file.py": "\n"})
        self.assertEqual(self.work(self.before, commit)["tests"], "tests/share_file.py")
        self.assertEqual(self.work(self.before, hooked)["tests"], "")

    def test_a_new_branch_counts_what_the_default_branch_lacks(self) -> None:
        commit = self.commit("On a branch", {"install.sh": "\n"})
        self.assertEqual(self.work("0" * 40, commit)["offline_mac"], "true")
        _ = self.git("update-ref", "refs/remotes/origin/HEAD", commit)
        self.assertEqual(self.work("0" * 40, commit)["offline_mac"], "false")

    def test_a_run_started_by_hand_needs_the_offline_mac(self) -> None:
        self.assertEqual(self.work("", self.before)["offline_mac"], "true")

    def test_a_broken_unused_file_reports_itself_when_it_runs(self) -> None:
        _ = subprocess.run([SETUP_FILES, self.checkout], check=True)
        reports = self.checkout / "reports"
        reporter = self.checkout / "not-part-of-the-setup"
        _ = reporter.write_text(f'#!/bin/sh\necho "$1" >>"{reports}"\nexit 1\n')
        reporter.chmod(0o755)
        for name in ("scripts/share-file.py", "scripts/commit-own.sh"):
            with self.subTest(name):
                ran = subprocess.run(
                    [self.checkout / name],
                    env={**os.environ, "PATH": f"{self.checkout}:{os.environ['PATH']}"},
                    capture_output=True,
                    check=False,
                )
                self.assertNotEqual(ran.returncode, 0)
                self.assertIn(name, reports.read_text())
        changed = self.git("diff", "--name-only").splitlines()
        self.assertIn("scripts/share-file.py", changed)
        self.assertNotIn("scripts/sync/sync-dotfiles.sh", changed)


if __name__ == "__main__":
    _ = unittest.main()
