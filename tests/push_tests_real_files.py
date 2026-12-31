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
GITCONFIG = REPOSITORY / ".config" / "git" / "agents.gitconfig"


@final
class CarriedDataTest(ScratchPush):
    def test_settings_select_only_the_checks_that_read_them(self) -> None:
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
        for path, test in (
            ("scripts/setup/codex-settings.json", "tests/codex_settings.py"),
            (".gemini/antigravity-cli/settings.json", "tests/app_settings.py"),
        ):
            with self.subTest(path=path):
                carried.remove(path)
                selected = subprocess.run(
                    [self.hook, "--covering", "dotfiles", "HEAD"],
                    input=path + "\n",
                    cwd=self.work,
                    env=self.env,
                    text=True,
                    capture_output=True,
                    check=True,
                )
                self.assertEqual(selected.stdout.splitlines(), [test])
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
        for config in REPOSITORY.glob(".config/git/*.gitconfig"):
            events = subprocess.run(
                [
                    "git",
                    "config",
                    "--file",
                    config,
                    "--get-regexp",
                    r"^hook\..*\.event$",
                ],
                check=False,
                capture_output=True,
                text=True,
            ).stdout.split()
            if "pre-push" not in events:
                continue
            with self.subTest(config=config.name):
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
class StaticHookTest(unittest.TestCase):
    def test_pushes_run_the_project_checks(self) -> None:
        for name, mode in (
            ("commit-fix", "--clippy"),
            ("train-game", "--clippy"),
            ("nulspace-io", "--clippy"),
            ("Fondly", "--python"),
            ("good-as-new", "--python-compile"),
            ("blood-lab", "--blood"),
            ("nulspace-blood", "--blood"),
            ("decision-queue", "--bun-check"),
            ("scrollfondly.com", "--biome"),
            ("tylerlaprade.com", "--biome"),
            ("word-roots", "--biome"),
        ):
            with self.subTest(project=name):
                include = subprocess.run(
                    [
                        "git",
                        "config",
                        "--file",
                        REPOSITORY / ".gitconfig",
                        "--get",
                        f"includeif.gitdir:~/Code/{name}/.path",
                    ],
                    capture_output=True,
                    text=True,
                    check=True,
                ).stdout.strip()
                config = REPOSITORY / include.removeprefix("~/Code/dotfiles/")
                commands = subprocess.run(
                    ["git", "config", "--file", config, "--list"],
                    capture_output=True,
                    text=True,
                    check=True,
                ).stdout.splitlines()
                self.assertIn("hook.push-tests.event=pre-push", commands)
                self.assertIn(
                    f"hook.push-tests.command=~/.local/share/dotfiles/current/scripts/push-tests.py {mode}",
                    commands,
                )


@final
class AgentsHookTest(unittest.TestCase):
    def test_agents_runs_push_tests_before_each_push(self) -> None:
        def configured(name: str) -> list[str]:
            return subprocess.run(
                ["git", "config", "--file", str(GITCONFIG), "--get-all", name],
                check=True,
                capture_output=True,
                text=True,
            ).stdout.split("\n")[:-1]

        self.assertEqual(configured("hook.push-tests.event"), ["pre-push"])
        self.assertEqual(
            configured("hook.push-tests.command"),
            ["~/.local/share/dotfiles/current/scripts/push-tests.py"],
        )

    def test_the_global_config_includes_it_for_agents(self) -> None:
        included = subprocess.run(
            [
                "git",
                "config",
                "--file",
                str(REPOSITORY / ".gitconfig"),
                "--get",
                "includeif.gitdir:~/Code/agents/.path",
            ],
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()
        self.assertEqual(included, "~/Code/dotfiles/.config/git/agents.gitconfig")


if __name__ == "__main__":
    _ = unittest.main()
