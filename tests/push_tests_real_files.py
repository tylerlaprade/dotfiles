"""Checks the push hook against this repository's own files: its tests, its settings data and its git config."""

from __future__ import annotations

import shlex
import subprocess
import unittest
from pathlib import Path
from typing import final

from tests.lib.scratch_push import ScratchPush

REPOSITORY = Path(__file__).resolve().parents[1]
APP_SETTINGS = (
    ".claude/settings.json",
    ".config/zed/settings.json",
    ".gemini/antigravity-cli/settings.json",
    ".grok/config.toml",
)


@final
class CarriedDataTest(ScratchPush):
    def test_a_settings_sync_push_of_the_carried_data_runs_no_test(self) -> None:
        tests = [
            *REPOSITORY.glob("tests/*.py"),
            *REPOSITORY.glob("tests/*.zsh"),
            *REPOSITORY.glob("tests/lib/*.py"),
            *REPOSITORY.glob("tests/lib/*.zsh"),
            *REPOSITORY.glob(".agents/skills/recall/tests/test_*.py"),
        ]
        carried = [
            *APP_SETTINGS,
            *(
                path.relative_to(REPOSITORY).as_posix()
                for path in REPOSITORY.glob("scripts/setup/**/*.json")
            ),
        ]
        self.start(
            {
                **{
                    test.relative_to(REPOSITORY).as_posix(): test.read_text()
                    for test in tests
                },
                **dict.fromkeys(carried, "{}\n"),
            }
        )
        commit = self.commit(dict.fromkeys(carried, '{"synced": true}\n'))
        pushed = self.push()
        self.assertEqual(pushed.returncode, 0, pushed.stderr)
        self.assertIn(
            f"push-tests: no test covers what {commit[:8]} changes", pushed.stderr
        )
        self.assertEqual(self.heavy_runs(), [])


@final
class WaitingConnectionTest(unittest.TestCase):
    def test_ssh_keeps_the_connection_alive_while_the_tests_run(self) -> None:
        for name in ("dotfiles", "agents"):
            with self.subTest(repository=name):
                config = REPOSITORY / ".config" / "git" / f"{name}.gitconfig"
                command = subprocess.run(
                    ["git", "config", "--file", config, "--get", "core.sshCommand"],
                    check=False,
                    capture_output=True,
                    text=True,
                ).stdout
                self.assertNotEqual(command, "", f"{config} sets no core.sshCommand")
                settings = subprocess.run(
                    [*shlex.split(command), "-G", "github.com"],
                    check=True,
                    capture_output=True,
                    text=True,
                ).stdout.splitlines()
                self.assertIn("serveraliveinterval 15", settings)
                self.assertIn("serveralivecountmax 4", settings)


@final
class PushHookTest(unittest.TestCase):
    def configured(self, config: Path, key: str) -> list[str]:
        return subprocess.run(
            ["git", "config", "--file", str(config), "--get-all", key],
            check=True,
            capture_output=True,
            text=True,
        ).stdout.splitlines()

    def test_push_hooks(self) -> None:
        for repo, hook, command in (
            (
                "agents",
                "push-tests",
                "~/.local/share/dotfiles/current/scripts/push-tests.py",
            ),
            ("go2rust", "check-fixtures", "python3 tools/check_fixtures.py"),
        ):
            with self.subTest(repo=repo):
                config = REPOSITORY / ".config" / "git" / f"{repo}.gitconfig"
                self.assertEqual(
                    self.configured(
                        REPOSITORY / ".gitconfig",
                        f"includeif.gitdir:~/Code/{repo}/.path",
                    ),
                    [f"~/Code/dotfiles/.config/git/{repo}.gitconfig"],
                )
                self.assertEqual(
                    self.configured(config, f"hook.{hook}.event"), ["pre-push"]
                )
                self.assertEqual(
                    self.configured(config, f"hook.{hook}.command"), [command]
                )


if __name__ == "__main__":
    _ = unittest.main()
