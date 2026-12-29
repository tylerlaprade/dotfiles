# Copyright (C) 2026 Tyler Laprade. SPDX-License-Identifier: GPL-3.0-only
"""Runs private-strings-check.sh, Git's commit-msg hook, on staged changes in scratch repositories with a fake gh and private list."""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import final, override

from tests.lib.git_config import TEST_GIT_CONFIG

REPOSITORY = Path(__file__).resolve().parents[1]
HOOK = REPOSITORY / "scripts" / "private-strings-check.sh"
COMMENT_CHECK = REPOSITORY / "scripts" / "comment-check.sh"
AGENT_TRAILERS = "\n\nAgent-Session: Test\nAgent-Harness: Claude Code\n"
HARNESS_ONLY_TRAILER = "\n\nAgent-Harness: unknown (no session)\n"
PUBLIC_ORIGIN = "git@github.com:someone/scratch.git"


@final
class PrivateStringsCheckTest(unittest.TestCase):
    @override
    def setUp(self) -> None:
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.repository = root / "repository"
        self.repository.mkdir()
        self.private = root / "private"
        (self.private / "hex").mkdir(parents=True)
        (self.private / "private-strings.txt").write_text(
            "# Never committed\nZorblat\n"
        )
        vocabulary: dict[str, list[str]] = {"Quillon": []}
        (self.private / "hex" / "vocabulary.json").write_text(json.dumps(vocabulary))
        self.fake_bin = root / "bin"
        self.fake_bin.mkdir()
        self.environment = {
            "PATH": f"{self.fake_bin}:{os.environ['PATH']}",
            "HOME": str(root),
            "GIT_CONFIG_GLOBAL": TEST_GIT_CONFIG,
            "GIT_CONFIG_SYSTEM": os.devnull,
            "PRIVATE_STRINGS_FOLDER": str(self.private),
        }
        self.git("init", "--quiet")
        self.git("config", "user.name", "Test")
        self.git("config", "user.email", "test@example.com")
        self.git("config", "commit.gpgsign", "false")
        self.git("remote", "add", "origin", PUBLIC_ORIGIN)
        self.stage("base.txt", "base\n")
        self.git("commit", "--quiet", "-m", "base")
        self.fake_gh("false")

    def fake_gh(self, visibility: str) -> None:
        gh = self.fake_bin / "gh"
        gh.write_text(f"#!/bin/sh\necho {visibility}\n")
        gh.chmod(0o755)

    def git(self, *arguments: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["git", *arguments],
            cwd=self.repository,
            env=self.environment,
            capture_output=True,
            text=True,
            check=True,
        )

    def stage(self, path: str, content: str) -> None:
        (self.repository / path).write_text(content)
        self.git("add", "--", path)

    def run_hook(
        self, message: str, hook: Path = HOOK
    ) -> subprocess.CompletedProcess[str]:
        message_file = self.repository / ".git" / "COMMIT_EDITMSG"
        message_file.write_text(message)
        return subprocess.run(
            [hook, message_file],
            cwd=self.repository,
            env=self.environment,
            capture_output=True,
            text=True,
            check=False,
        )

    def test_an_agent_commit_to_a_public_repository_adding_a_private_string_is_refused_with_its_file_and_line(
        self,
    ) -> None:
        self.stage("notes.txt", "fine\nfor zorblat\n")
        result = self.run_hook(f"Add notes{AGENT_TRAILERS}")
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("  notes.txt:2", result.stderr)
        self.assertIn("someone/scratch is public", result.stderr)
        self.assertNotIn("Zorblat", result.stderr + result.stdout)
        self.assertNotIn("zorblat", result.stderr + result.stdout)

    def test_a_private_string_in_the_commit_message_is_refused_with_its_line(
        self,
    ) -> None:
        self.stage("notes.txt", "fine\n")
        result = self.run_hook(f"Add notes\n\nFor Zorblat{AGENT_TRAILERS}")
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("  commit message:3", result.stderr)

    def assert_refused_at(self, place: str, message: str = "Add notes") -> None:
        result = self.run_hook(f"{message}{AGENT_TRAILERS}")
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn(f"  {place}\n", result.stderr)
        self.assertNotIn("zorblat", result.stderr.lower())

    def test_a_private_string_after_an_odd_line_break_is_refused(self) -> None:
        for mark in ("\r", "\f", "\v", "\x1c", "\x85", "\u2028"):
            with self.subTest(mark=ascii(mark)):
                (self.repository / "notes.txt").write_bytes(
                    f"fine\none{mark}for Zorblat\n".encode()
                )
                self.git("add", "notes.txt")
                self.assert_refused_at("notes.txt:2")

    def test_a_private_string_in_a_new_file_name_is_refused(self) -> None:
        self.stage("Zorblat party.txt", "fine\n")
        self.assert_refused_at("the file name … party.txt")

    def test_a_private_string_in_a_renamed_or_binary_file_name_is_refused(
        self,
    ) -> None:
        self.git("mv", "base.txt", "zorblat.txt")
        self.assert_refused_at("the file name ….txt")
        self.git("mv", "zorblat.txt", "base.txt")
        (self.repository / "Zorblat.png").write_bytes(b"\x89PNG\x00\x01")
        self.git("add", ".")
        self.assert_refused_at("the file name ….png")

    def test_an_edit_to_a_file_already_named_with_a_private_string_is_allowed(
        self,
    ) -> None:
        self.stage("zorblat.txt", "one\n")
        self.git("commit", "--quiet", "-m", "old")
        self.stage("zorblat.txt", "two\n")
        self.assertEqual(self.run_hook(f"Edit{AGENT_TRAILERS}").returncode, 0)

    def test_a_hit_names_its_file_when_the_name_is_odd(self) -> None:
        for name in ("my notes.txt", "café.txt", "a\tb.txt", 'say "hi".txt'):
            with self.subTest(name=name):
                self.stage("aaa.txt", "fine\n")
                self.stage(name, "for Zorblat\n")
                self.assert_refused_at(f"{name}:1")
                self.git("rm", "--quiet", "--cached", "--", name)

    def test_a_private_string_in_any_line_of_the_message_is_refused(self) -> None:
        self.stage("notes.txt", "fine\n")
        for line in ("#12 is for Zorblat", "Agent-facing notes for Zorblat"):
            with self.subTest(line=line):
                self.assert_refused_at("commit message:3", f"Add notes\n\n{line}")

    def test_a_string_allowed_in_this_repository_passes_in_its_files_and_message(
        self,
    ) -> None:
        (self.private / "private-strings.txt").write_text("Zorblat\nZephyrine\n")
        (self.private / "private-strings-allowed.txt").write_text(
            "Someone/Scratch Zorblat\n"
        )
        self.stage("notes.txt", "Zorblat's page\n")
        result = self.run_hook(f"Title Zorblat's page{AGENT_TRAILERS}")
        self.assertEqual((result.returncode, result.stderr), (0, ""))
        self.stage("notes.txt", "Zorblat's page\nZephyrine's page\n")
        result = self.run_hook(f"Add a page{AGENT_TRAILERS}")
        self.assertEqual(result.returncode, 1)
        self.assertIn("  notes.txt:2", result.stderr)

    def test_a_string_is_still_refused_where_only_another_repository_allows_it(
        self,
    ) -> None:
        self.stage("old.txt", "Zorblat\n")
        self.git("commit", "--quiet", "--no-verify", "-m", "old")
        (self.private / "private-strings-allowed.txt").write_text(
            "someone/other Zorblat\n"
        )
        self.stage("notes.txt", "Zorblat's page\n")
        self.assertEqual(self.run_hook(f"Add notes{AGENT_TRAILERS}").returncode, 1)

    def test_a_vocabulary_term_the_repository_does_not_use_is_refused(self) -> None:
        self.stage("notes.txt", "Quillon\n")
        self.assertEqual(self.run_hook(f"Add notes{AGENT_TRAILERS}").returncode, 1)

    def test_the_trailers_agents_add_are_not_scanned(self) -> None:
        (self.private / "private-strings.txt").write_text("Test\n")
        self.stage("notes.txt", "fine\n")
        result = self.run_hook(
            f"Add notes{AGENT_TRAILERS}Co-Authored-By: Test <noreply@example.com>\n"
        )
        self.assertEqual((result.returncode, result.stderr), (0, ""))

    def test_an_agent_commit_with_no_private_string_is_allowed(self) -> None:
        self.stage("notes.txt", "fine\n")
        result = self.run_hook(f"Add notes{AGENT_TRAILERS}")
        self.assertEqual((result.returncode, result.stderr), (0, ""))

    def test_a_private_string_in_a_line_the_commit_does_not_add_is_allowed(
        self,
    ) -> None:
        self.stage("old.txt", "Zorblat\n")
        self.git("commit", "--quiet", "--no-verify", "-m", "old")
        self.stage("notes.txt", "fine\n")
        self.assertEqual(self.run_hook(f"Add notes{AGENT_TRAILERS}").returncode, 0)

    def test_a_commit_with_only_a_harness_trailer_is_still_an_agent_commit(
        self,
    ) -> None:
        self.stage("notes.txt", "zorblat\n")
        self.assertEqual(
            self.run_hook(f"Add notes{HARNESS_ONLY_TRAILER}").returncode, 1
        )

    def test_a_human_commit_with_no_agent_trailer_is_never_checked(self) -> None:
        self.stage("notes.txt", "zorblat\n")
        result = self.run_hook("Add notes about Zorblat\n")
        self.assertEqual((result.returncode, result.stderr), (0, ""))

    def test_a_private_repository_is_never_checked(self) -> None:
        self.fake_gh("true")
        self.stage("notes.txt", "zorblat\n")
        self.assertEqual(self.run_hook(f"Add notes{AGENT_TRAILERS}").returncode, 0)

    def test_a_repository_whose_visibility_gh_cannot_read_is_checked(self) -> None:
        (self.fake_bin / "gh").write_text("#!/bin/sh\nexit 1\n")
        self.stage("notes.txt", "zorblat\n")
        self.assertEqual(self.run_hook(f"Add notes{AGENT_TRAILERS}").returncode, 1)

    def test_a_repository_with_no_github_origin_is_never_checked(self) -> None:
        self.git("remote", "set-url", "origin", "git@example.com:someone/scratch.git")
        self.stage("notes.txt", "zorblat\n")
        self.assertEqual(self.run_hook(f"Add notes{AGENT_TRAILERS}").returncode, 0)

    def test_missing_private_lists_refuse_the_commit_and_say_so(self) -> None:
        (self.private / "private-strings.txt").unlink()
        self.stage("notes.txt", "fine\n")
        result = self.run_hook(f"Add notes{AGENT_TRAILERS}")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("cannot be checked", result.stderr)

    def test_the_first_commit_of_a_repository_is_checked(self) -> None:
        fresh = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.repository = fresh
        self.git("init", "--quiet")
        self.git("remote", "add", "origin", PUBLIC_ORIGIN)
        self.stage("notes.txt", "zorblat\n")
        self.assertEqual(self.run_hook(f"Add notes{AGENT_TRAILERS}").returncode, 1)

    def test_comment_check_runs_the_private_strings_check_so_no_new_hook_path_exists(
        self,
    ) -> None:
        self.stage("notes.txt", "fine\nfor zorblat\n")
        refused = self.run_hook(f"Add notes{AGENT_TRAILERS}", COMMENT_CHECK)
        self.assertEqual(refused.returncode, 1, refused.stderr)
        self.assertIn("  notes.txt:2", refused.stderr)
        self.stage("notes.txt", "fine\n")
        allowed = self.run_hook(f"Add notes{AGENT_TRAILERS}", COMMENT_CHECK)
        self.assertEqual(allowed.returncode, 0, allowed.stderr)

    def test_gitconfig_names_only_the_commit_msg_hook_that_is_already_live(
        self,
    ) -> None:
        configured = subprocess.run(
            [
                "git",
                "config",
                "--file",
                REPOSITORY / ".gitconfig",
                "--get-regexp",
                r"^hook\..*\.command$",
            ],
            capture_output=True,
            text=True,
            check=True,
        ).stdout
        self.assertNotIn("private-strings-check", configured)
        self.assertIn("scripts/comment-check.sh", configured)


if __name__ == "__main__":
    unittest.main()
