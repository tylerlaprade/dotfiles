# Copyright (C) 2026 Tyler Laprade. SPDX-License-Identifier: GPL-3.0-only
"""Runs the daily sync's push on scratch repos, where another push lands while this one runs its checks."""

from __future__ import annotations

import shlex
import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import final, override

SCRIPT = Path(__file__).resolve().parents[1] / "scripts/sync/push-repo.sh"


@final
class PushRepoTest(unittest.TestCase):
    @override
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        self.origin = root / "origin.git"
        self.checkout = root / "checkout"
        self.other = root / "other"
        self.git(root, "init", "--quiet", "--bare", str(self.origin))
        self.git(root, "clone", "--quiet", str(self.origin), str(self.checkout))
        self.identify(self.checkout)
        self.commit(self.checkout, "base")
        self.git(self.checkout, "push", "--quiet", "-u", "origin", "HEAD")
        self.git(root, "clone", "--quiet", str(self.origin), str(self.other))
        self.identify(self.other)

    def git(self, repo: Path, *arguments: str) -> str:
        return subprocess.run(
            ["git", "-C", str(repo), *arguments],
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()

    def identify(self, repo: Path) -> None:
        self.git(repo, "config", "user.name", "Test")
        self.git(repo, "config", "user.email", "test@example.com")

    def commit(self, repo: Path, name: str) -> None:
        (repo / name).write_text(f"{name}\n")
        self.git(repo, "add", name)
        self.git(repo, "commit", "--quiet", "-m", name)

    def while_pushing(self, command: str) -> None:
        self.git(self.checkout, "config", "hook.during.event", "pre-push")
        self.git(
            self.checkout,
            "config",
            "hook.during.command",
            shlex.join(["sh", "-c", command]),
        )

    def push(self) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [str(SCRIPT), str(self.checkout)],
            capture_output=True,
            text=True,
            check=False,
        )

    def upstream(self) -> str:
        branch = self.git(self.checkout, "branch", "--show-current")
        return self.git(self.origin, "rev-parse", branch)

    def test_it_pushes_this_macs_commits(self) -> None:
        self.commit(self.checkout, "synced")
        result = self.push()
        self.assertEqual((result.returncode, result.stdout), (0, ""), result.stderr)
        self.assertEqual(self.upstream(), self.git(self.checkout, "rev-parse", "HEAD"))

    def test_a_push_another_session_made_first_is_no_failure(self) -> None:
        self.commit(self.checkout, "synced")
        branch = self.git(self.checkout, "branch", "--show-current")
        self.while_pushing(
            shlex.join(
                [
                    "git",
                    "-C",
                    str(self.origin),
                    "fetch",
                    "--quiet",
                    str(self.checkout),
                    f"HEAD:refs/heads/{branch}",
                ]
            )
        )
        result = self.push()
        self.assertIn("cannot lock ref", result.stderr)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            result.stdout,
            "Another push already took checkout's commits to its upstream.\n",
        )

    def test_newer_upstream_commits_leave_the_push_to_the_next_run(self) -> None:
        self.commit(self.other, "from the other Mac")
        self.commit(self.checkout, "synced")
        self.while_pushing(
            shlex.join(["git", "-C", str(self.other), "push", "--quiet"])
        )
        result = self.push()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            result.stdout,
            "Another push of checkout landed first, so the next run merges it and pushes this Mac's commits.\n",
        )
        self.assertEqual(self.upstream(), self.git(self.other, "rev-parse", "HEAD"))

    def test_a_push_its_checks_refuse_fails(self) -> None:
        self.commit(self.checkout, "synced")
        self.while_pushing("echo push-tests: a test failed >&2; exit 1")
        result = self.push()
        self.assertEqual(result.returncode, 1)
        self.assertIn("push-tests: a test failed", result.stderr)

    def test_an_upstream_that_cannot_be_read_fails(self) -> None:
        self.commit(self.checkout, "synced")
        self.origin.rename(self.origin.with_name("gone.git"))
        self.assertNotEqual(self.push().returncode, 0)


if __name__ == "__main__":
    unittest.main()
