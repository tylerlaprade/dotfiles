# Copyright (C) 2026 Tyler Laprade. SPDX-License-Identifier: GPL-3.0-only
"""Runs the daily sync's pull on scratch repos, where another session's edits sit uncommitted."""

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
from tests.lib.settings_mac import SettingsHome

SCRIPT = Path(__file__).resolve().parents[1] / "scripts/sync/pull-repo.sh"


@final
class PullRepoTest(SettingsHome):
    @override
    def setUp(self) -> None:
        self.enterContext(
            mock.patch.dict(os.environ, {"GIT_CONFIG_GLOBAL": TEST_GIT_CONFIG})
        )
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        self.enterContext(mock.patch.dict(os.environ, {"HOME": str(root)}))
        self.origin = root / "origin.git"
        self.author = root / "author"
        self.checkout = root / "Code/dotfiles"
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

    def git(self, repo: Path, *arguments: str, date: str | None = None) -> str:
        dated = {} if date is None else {"GIT_AUTHOR_DATE": date}
        return subprocess.run(
            ["git", "-C", str(repo), *arguments],
            capture_output=True,
            text=True,
            check=True,
            env={**os.environ, **dated},
        ).stdout

    def identify(self, repo: Path) -> None:
        self.git(repo, "config", "user.name", "Test")
        self.git(repo, "config", "user.email", "test@example.com")

    def commit_upstream(self, name: str, text: str) -> None:
        (self.author / name).write_text(text)
        self.git(self.author, "add", name)
        self.git(self.author, "commit", "--quiet", "-m", f"change {name}")
        self.git(self.author, "push", "--quiet")

    def pull(self) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [str(SCRIPT), str(self.checkout)],
            capture_output=True,
            text=True,
            check=False,
        )

    def head(self, repo: Path) -> str:
        return self.git(repo, "rev-parse", "HEAD").strip()

    def test_a_linked_skill_folder_can_be_retired(self) -> None:
        home = Path(os.environ["HOME"])
        skill = ".agents/skills/commit"
        link = ".claude/skills/commit"
        (self.author / skill).mkdir(parents=True)
        (self.author / link).parent.mkdir(parents=True)
        (self.author / link).symlink_to("../../.agents/skills/commit")
        self.git(self.author, "add", ".claude")
        self.commit_upstream(f"{skill}/SKILL.md", "Commit.\n")
        self.assertEqual(self.pull().returncode, 0)
        (home / link).parent.mkdir(parents=True)
        (home / link).symlink_to(self.checkout / link)
        self.git(self.author, "rm", "--quiet", "-r", skill, link)
        self.git(self.author, "commit", "--quiet", "-m", "retire the skill")
        self.git(self.author, "push", "--quiet")
        pulled = self.pull()
        self.assertEqual((pulled.returncode, pulled.stdout), (0, ""), pulled.stderr)
        self.assertEqual(self.head(self.checkout), self.head(self.author))

    def test_linked_settings_use_git_history_and_cannot_disappear(self) -> None:
        path = ".editor.toml"
        self.commit_upstream(path, "size=1\n")
        self.assertEqual(self.pull().returncode, 0)
        (Path.home() / path).symlink_to(self.checkout / path)
        self.commit_upstream(path, "size=2\n")
        self.assertEqual(self.pull().returncode, 0)
        self.assertFalse((Path.home() / ".local/state/dotfiles-sync/undo").exists())
        self.commit_upstream(path, "theme=1\n")
        self.assertNotEqual(self.pull().returncode, 0)
        self.assertEqual((Path.home() / path).read_text(), "size=2\n")

    def test_it_pulls_past_edits_to_other_files(self) -> None:
        self.commit_upstream("a.txt", "upstream\n")
        (self.checkout / "b.txt").write_text("in progress\n")
        result = self.pull()
        self.assertEqual((result.returncode, result.stdout), (0, ""))
        self.assertEqual(self.head(self.checkout), self.head(self.author))
        self.assertEqual((self.checkout / "b.txt").read_text(), "in progress\n")

    def test_a_pull_from_a_bare_path_runs_the_repos_config_hooks(self) -> None:
        fired = self.checkout.parent / "post-merge-fired"
        self.git(self.checkout, "config", "hook.snapshot.event", "post-merge")
        self.git(self.checkout, "config", "hook.snapshot.command", f"touch {fired}")
        self.commit_upstream("a.txt", "upstream\n")
        bare = {"HOME": os.environ["HOME"], "PATH": "/usr/bin:/bin:/usr/sbin:/sbin"}
        result = subprocess.run(
            [str(SCRIPT), str(self.checkout)],
            capture_output=True,
            text=True,
            check=False,
            env=bare,
        )
        self.assertEqual((result.returncode, result.stdout), (0, ""))
        self.assertEqual(self.head(self.checkout), self.head(self.author))
        self.assertTrue(fired.exists())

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

    def test_a_merge_of_one_file_changed_on_both_sides_prints_nothing(self) -> None:
        (self.author / "a.txt").write_text("upstream\n" + "\n" * 8 + "base\n")
        self.git(self.author, "commit", "--quiet", "-am", "upstream")
        self.git(self.author, "push", "--quiet")
        (self.checkout / "a.txt").write_text("base\n" + "\n" * 8 + "local\n")
        self.git(self.checkout, "commit", "--quiet", "-am", "local")
        result = self.pull()
        self.assertEqual((result.returncode, result.stdout), (0, ""))
        self.assertIn("Auto-merging a.txt", result.stderr)
        self.git(
            self.checkout, "merge-base", "--is-ancestor", self.head(self.author), "HEAD"
        )

    def test_a_checkout_with_its_own_commits_merges_the_upstream(self) -> None:
        self.commit_upstream("a.txt", "upstream\n")
        (self.checkout / "b.txt").write_text("local\n")
        self.git(self.checkout, "commit", "--quiet", "-am", "local")
        local = self.head(self.checkout)
        result = self.pull()
        self.assertEqual((result.returncode, result.stdout), (0, ""))
        for commit in (local, self.head(self.author)):
            self.git(self.checkout, "merge-base", "--is-ancestor", commit, "HEAD")
        self.assertEqual(
            (
                (self.checkout / "a.txt").read_text(),
                (self.checkout / "b.txt").read_text(),
            ),
            ("upstream\n", "local\n"),
        )

    def test_upstream_commits_that_change_no_file_are_still_taken(self) -> None:
        original = (self.author / "a.txt").read_text()
        self.commit_upstream("a.txt", "changed\n")
        self.commit_upstream("a.txt", original)
        (self.checkout / "b.txt").write_text("local\n")
        self.git(self.checkout, "commit", "--quiet", "-am", "local")
        result = self.pull()
        self.assertEqual((result.returncode, result.stdout), (0, ""))
        self.git(
            self.checkout, "merge-base", "--is-ancestor", self.head(self.author), "HEAD"
        )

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


@final
class SettingsConflictTest(SettingsHome):
    """Both Macs' sync commits change one settings file before either has the other's."""

    DOMAIN_FILE = "scripts/setup/macos-defaults/com.example.app.json"
    LOGIN_ITEMS = "scripts/setup/login-items.json"

    @override
    def setUp(self) -> None:
        self.enterContext(
            mock.patch.dict(os.environ, {"GIT_CONFIG_GLOBAL": TEST_GIT_CONFIG})
        )
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        self.enterContext(mock.patch.dict(os.environ, {"HOME": str(root)}))
        self.origin = root / "origin.git"
        self.other_mac = root / "other"
        self.checkout = root / "Code/dotfiles"
        self.git(root, "init", "--quiet", "--bare", str(self.origin))
        self.git(root, "clone", "--quiet", str(self.origin), str(self.other_mac))
        self.identify(self.other_mac)
        self.write(self.other_mac, self.DOMAIN_FILE, {"a": 1, "b": 1, "c": 1})
        self.write(
            self.other_mac,
            self.LOGIN_ITEMS,
            [{"name": "Rex", "path": "/Applications/Rex.app"}],
        )
        (self.other_mac / "notes.txt").write_text("base\n")
        self.git(self.other_mac, "add", ".")
        self.git(self.other_mac, "commit", "--quiet", "-m", "base", date="@1700000000")
        self.git(self.other_mac, "push", "--quiet", "-u", "origin", "HEAD")
        self.git(root, "clone", "--quiet", str(self.origin), str(self.checkout))
        self.identify(self.checkout)

    def git(self, repo: Path, *arguments: str, date: str | None = None) -> str:
        dated = {} if date is None else {"GIT_AUTHOR_DATE": date}
        return subprocess.run(
            ["git", "-C", str(repo), *arguments],
            capture_output=True,
            text=True,
            check=True,
            env={**os.environ, **dated},
        ).stdout

    def identify(self, repo: Path) -> None:
        self.git(repo, "config", "user.name", "Test")
        self.git(repo, "config", "user.email", "test@example.com")

    def write(self, repo: Path, name: str, value: object) -> None:
        path = repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(value, indent=2) + "\n")

    def read(self, name: str) -> object:
        return json.loads((self.checkout / name).read_text())

    def commit(self, repo: Path, name: str, value: object, date: str) -> None:
        self.write(repo, name, value)
        self.git(repo, "commit", "--quiet", "-am", f"Synced {name}", date=date)

    def pull(self) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [str(SCRIPT), str(self.checkout)],
            capture_output=True,
            text=True,
            check=False,
        )

    def test_each_setting_takes_the_side_that_changed_it_and_the_newer_commit_when_both_did(
        self,
    ) -> None:
        self.commit(
            self.other_mac, self.DOMAIN_FILE, {"a": 2, "b": 1, "c": 3}, "@1700001000"
        )
        self.git(self.other_mac, "push", "--quiet")
        self.commit(
            self.checkout, self.DOMAIN_FILE, {"a": 4, "b": 5, "c": 1}, "@1700002000"
        )
        result = self.pull()
        self.assertEqual((result.returncode, result.stdout), (0, ""))
        self.assertEqual(self.read(self.DOMAIN_FILE), {"a": 4, "b": 5, "c": 3})
        self.git(self.checkout, "merge-base", "--is-ancestor", "@{upstream}", "HEAD")
        self.assertEqual(self.git(self.checkout, "status", "--porcelain"), "")

    def test_missing_key_does_not_win_a_conflict(self) -> None:
        self.commit(
            self.checkout, self.DOMAIN_FILE, {"a": 4, "b": 1, "c": 1}, "@1700001000"
        )
        self.commit(self.other_mac, self.DOMAIN_FILE, {"b": 2, "c": 1}, "@1700002000")
        self.git(self.other_mac, "push", "--quiet")
        self.assertEqual(self.pull().returncode, 0)
        self.assertEqual(self.read(self.DOMAIN_FILE), {"a": 4, "b": 2, "c": 1})

    def test_the_other_macs_newer_change_wins(self) -> None:
        self.commit(
            self.checkout, self.DOMAIN_FILE, {"a": 4, "b": 1, "c": 1}, "@1700001000"
        )
        self.commit(
            self.other_mac, self.DOMAIN_FILE, {"a": 2, "b": 1, "c": 1}, "@1700002000"
        )
        self.git(self.other_mac, "push", "--quiet")
        self.assertEqual(self.pull().returncode, 0)
        self.assertEqual(self.read(self.DOMAIN_FILE), {"a": 2, "b": 1, "c": 1})

    def test_login_items_added_on_both_macs_are_both_kept(self) -> None:
        rex = {"name": "Rex", "path": "/Applications/Rex.app"}
        chrome = {"name": "Chrome", "path": "/Applications/Chrome.app"}
        discord = {"name": "Discord", "path": "/Applications/Discord.app"}
        self.commit(self.other_mac, self.LOGIN_ITEMS, [chrome, rex], "@1700001000")
        self.git(self.other_mac, "push", "--quiet")
        self.commit(self.checkout, self.LOGIN_ITEMS, [discord, rex], "@1700002000")
        self.assertEqual(self.pull().returncode, 0)
        self.assertEqual(self.read(self.LOGIN_ITEMS), [chrome, discord, rex])

    def test_a_conflict_in_any_other_file_still_undoes_the_merge(self) -> None:
        (self.other_mac / "notes.txt").write_text("theirs\n")
        self.git(self.other_mac, "commit", "--quiet", "-am", "theirs")
        self.git(self.other_mac, "push", "--quiet")
        (self.checkout / "notes.txt").write_text("ours\n")
        self.git(self.checkout, "commit", "--quiet", "-am", "ours")
        before = self.git(self.checkout, "rev-parse", "HEAD")
        result = self.pull()
        self.assertEqual(result.returncode, 1)
        self.assertIn("not settings files: notes.txt", result.stderr)
        self.assertEqual(self.git(self.checkout, "rev-parse", "HEAD"), before)
        self.assertEqual((self.checkout / "notes.txt").read_text(), "ours\n")


if __name__ == "__main__":
    unittest.main()
