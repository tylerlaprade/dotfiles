# Copyright (C) 2026 Tyler Laprade. SPDX-License-Identifier: GPL-3.0-only
"""Runs the daily sync's push on scratch repos, where another push lands while this one runs its checks."""

from __future__ import annotations

import os
import shlex
import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import final, override
from unittest import mock

from tests.lib.git_config import TEST_GIT_CONFIG

REPOSITORY = Path(__file__).resolve().parents[1]
SCRIPT = REPOSITORY / "scripts/sync/push-repo.sh"


@final
class PushRepoTest(unittest.TestCase):
    @override
    def setUp(self) -> None:
        self.enterContext(
            mock.patch.dict(os.environ, {"GIT_CONFIG_GLOBAL": TEST_GIT_CONFIG})
        )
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

    def test_the_commits_another_push_left_behind_go_out_in_one_more(self) -> None:
        self.commit(self.checkout, "taken")
        taken = self.git(self.checkout, "rev-parse", "HEAD")
        self.commit(self.checkout, "left behind")
        branch = self.git(self.checkout, "branch", "--show-current")
        already_took = shlex.join(
            ["git", "-C", str(self.origin), "cat-file", "-e", taken]
        )
        take_the_first = shlex.join(
            [
                "git",
                "-C",
                str(self.origin),
                "fetch",
                "--quiet",
                str(self.checkout),
                f"{taken}:refs/heads/{branch}",
            ]
        )
        self.while_pushing(f"{already_took} 2>/dev/null || {take_the_first}")
        result = self.push()
        self.assertIn("cannot lock ref", result.stderr)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.upstream(), self.git(self.checkout, "rev-parse", "HEAD"))

    def test_a_commit_made_while_another_push_took_these_is_left_to_the_next_run(
        self,
    ) -> None:
        self.commit(self.checkout, "synced")
        synced = self.git(self.checkout, "rev-parse", "HEAD")
        branch = self.git(self.checkout, "branch", "--show-current")
        another_push = shlex.join(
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
        newer_commit = shlex.join(
            [
                "git",
                "-C",
                str(self.checkout),
                "commit",
                "--quiet",
                "--allow-empty",
                "-m",
                "newer",
            ]
        )
        self.while_pushing(f"{another_push} && {newer_commit}")
        result = self.push()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            result.stdout,
            "Another push already took checkout's commits to its upstream.\n",
        )
        self.assertEqual(self.upstream(), synced)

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

    def test_sync_ssh_has_connection_and_unresponsive_server_deadlines(self) -> None:
        transport = REPOSITORY / "scripts/sync/git-transport.gitconfig"
        self.assertTrue(transport.is_file())
        self.commit(self.checkout, "pending")
        self.git(
            self.checkout,
            "remote",
            "set-url",
            "origin",
            "ssh://git@127.0.0.1:1/unreachable",
        )
        for script, attempted_transfers in (
            (SCRIPT, ("git-receive-pack", "git-upload-pack")),
            (SCRIPT.with_name("pull-repo.sh"), ("git-upload-pack",)),
        ):
            with self.subTest(script=script.name):
                result = subprocess.run(
                    [str(script), str(self.checkout)],
                    capture_output=True,
                    text=True,
                    check=False,
                    env={**os.environ, "GIT_TRACE": "1"},
                    timeout=60,
                )
                self.assertNotEqual(result.returncode, 0)
                for transfer in attempted_transfers:
                    self.assertTrue(
                        any(
                            transfer in line
                            and "BatchMode=yes" in line
                            and "ConnectTimeout=10" in line
                            and "ServerAliveInterval=15" in line
                            and "ServerAliveCountMax=4" in line
                            for line in result.stderr.splitlines()
                        ),
                        result.stderr,
                    )
        self.assertEqual(self.git(self.checkout, "log", "-1", "--format=%s"), "pending")

    def test_an_upstream_that_cannot_be_read_fails(self) -> None:
        self.commit(self.checkout, "synced")
        self.origin.rename(self.origin.with_name("gone.git"))
        self.assertNotEqual(self.push().returncode, 0)


if __name__ == "__main__":
    unittest.main()
