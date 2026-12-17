"""Pushes from a scratch repo through push-tests.py as Git's pre-push hook, with a stand-in heavy that runs at once."""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import final, override

REPOSITORY = Path(__file__).resolve().parents[1]
HOOK = REPOSITORY / "scripts" / "push-tests.py"
APP_SETTINGS = (
    ".claude/settings.json",
    ".config/zed/settings.json",
    ".gemini/antigravity-cli/settings.json",
    ".grok/config.toml",
)
FAKE_HEAVY = '#!/bin/sh\necho "$*" >> "$HEAVY_LOG"\nexec "$@"\n'
WIDGET = "#!/bin/sh\necho ok\n"
BROKEN_WIDGET = "#!/bin/sh\necho broken\n"
WIDGET_TEST = """import subprocess
import unittest
from pathlib import Path

FIXTURE = "settings.json"


class WidgetTest(unittest.TestCase):
    def test_widget_says_ok(self) -> None:
        widget = Path(__file__).resolve().parents[1] / "scripts/bin/widget"
        self.assertEqual(subprocess.run([widget], capture_output=True, text=True, check=False).stdout, "ok\\n")
"""
PASSING_TEST = """import unittest

NAMES = '''{names}'''


class NamesTest(unittest.TestCase):
    def test_passes(self) -> None:
        pass
"""
CONFIG = """[user]
\tname = Tyler
\temail = tyler@example.com
[commit]
\tgpgsign = false
[init]
\tdefaultBranch = master
"""


class ScratchPush(unittest.TestCase):
    repository_name = "work"
    snapshot_name = "dotfiles"
    hook: Path
    home: Path
    config: Path
    heavy_log: Path
    origin: Path
    work: Path
    env: dict[str, str]

    @override
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        tools = root / "tools" / "scripts"
        (tools / "bin").mkdir(parents=True)
        _ = shutil.copy(HOOK, tools / "push-tests.py")
        _ = (tools / "bin" / "heavy").write_text(FAKE_HEAVY)
        (tools / "bin" / "heavy").chmod(0o755)
        self.hook = tools / "push-tests.py"
        self.home = root / "home"
        self.home.mkdir()
        self.config = root / "gitconfig"
        _ = self.config.write_text(CONFIG)
        self.heavy_log = root / "heavy.log"
        self.origin = root / "origin.git"
        self.work = root / self.repository_name
        outside_git = {
            name: value
            for name, value in os.environ.items()
            if not name.startswith("GIT_")
        }
        self.env = {
            **outside_git,
            "HOME": str(self.home),
            "GIT_CONFIG_GLOBAL": str(self.config),
            "GIT_CONFIG_NOSYSTEM": "1",
            "HEAVY_LOG": str(self.heavy_log),
        }
        _ = subprocess.run(
            ["git", "init", "--quiet", "--bare", self.origin], env=self.env, check=True
        )
        _ = subprocess.run(
            ["git", "init", "--quiet", self.work], env=self.env, check=True
        )
        _ = self.git("remote", "add", "origin", str(self.origin))

    def git(self, *arguments: str) -> str:
        return subprocess.run(
            ["git", *arguments],
            cwd=self.work,
            env=self.env,
            check=True,
            capture_output=True,
            text=True,
        ).stdout

    def write(self, files: dict[str, str]) -> None:
        for name, text in files.items():
            path = self.work / name
            path.parent.mkdir(parents=True, exist_ok=True)
            _ = path.write_text(text)
            path.chmod(0o755 if text.startswith("#!") else 0o644)

    def commit(self, files: dict[str, str]) -> str:
        self.write(files)
        _ = self.git("add", "--all")
        _ = self.git("commit", "--quiet", "--message", "change")
        return self.git("rev-parse", "HEAD").strip()

    def start(self, files: dict[str, str]) -> None:
        _ = self.commit(files)
        _ = self.git("push", "--quiet", "origin", "master")
        with self.config.open("a") as config:
            _ = config.write(
                f'[hook "push-tests"]\n\tevent = pre-push\n\tcommand = {self.hook}\n'
            )

    def push(self) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["git", "push", "origin", "master"],
            cwd=self.work,
            env=self.env,
            check=False,
            capture_output=True,
            text=True,
        )

    def snapshot(self, commit: str) -> None:
        snapshot = self.home / ".local" / "share" / self.snapshot_name / commit
        snapshot.mkdir(parents=True)
        archive = subprocess.run(
            ["git", "archive", commit],
            cwd=self.work,
            env=self.env,
            check=True,
            capture_output=True,
        )
        _ = subprocess.run(
            ["tar", "-x", "-C", snapshot], input=archive.stdout, check=True
        )
        (snapshot / ".in-use").touch()

    def heavy_runs(self) -> list[str]:
        return (
            self.heavy_log.read_text().splitlines() if self.heavy_log.exists() else []
        )

    def remote_has(self, commit: str) -> bool:
        heads = subprocess.run(
            ["git", "--git-dir", self.origin, "rev-parse", "master"],
            env=self.env,
            check=True,
            capture_output=True,
            text=True,
        )
        return heads.stdout.strip() == commit


@final
class PushTestsTest(ScratchPush):
    def start_widget(self) -> None:
        (self.work / "scripts" / "bin").mkdir(parents=True)
        (self.work / "scripts" / "bin" / "widget").symlink_to("../widget.sh")
        self.start(
            {
                "scripts/widget.sh": WIDGET,
                "tests/widget.py": WIDGET_TEST,
                "config/settings.json": "{}\n",
                "docs/notes.md": "Notes\n",
            }
        )

    def test_a_push_whose_covering_test_fails_is_refused_with_the_tests_output(
        self,
    ) -> None:
        self.start_widget()
        commit = self.commit({"scripts/widget.sh": BROKEN_WIDGET})
        pushed = self.push()
        self.assertNotEqual(pushed.returncode, 0)
        self.assertIn("'broken\\n' != 'ok\\n'", pushed.stderr)
        self.assertIn("push-tests: tests/widget.py FAILED", pushed.stderr)
        self.assertIn(
            "the push is refused because tests/widget.py failed", pushed.stderr
        )
        self.assertFalse(self.remote_has(commit))
        self.assertEqual(len(self.heavy_runs()), 1)

    def test_a_push_the_remote_has_moved_past_is_refused_before_any_test_runs(
        self,
    ) -> None:
        self.start_widget()
        other = self.home.parent / "other"
        _ = subprocess.run(
            ["git", "clone", "--quiet", self.origin, other], env=self.env, check=True
        )
        _ = (other / "docs" / "notes.md").write_text("Theirs\n")
        for arguments in (
            ["add", "--all"],
            ["commit", "--quiet", "--message", "theirs"],
            ["push", "--quiet", "origin", "master"],
        ):
            _ = subprocess.run(["git", *arguments], cwd=other, env=self.env, check=True)
        commit = self.commit({"scripts/widget.sh": BROKEN_WIDGET})
        pushed = self.push()
        self.assertNotEqual(pushed.returncode, 0)
        self.assertIn("Pull first, then push again; no test ran.", pushed.stderr)
        self.assertEqual(self.heavy_runs(), [])
        self.assertFalse(self.remote_has(commit))

    def test_a_push_no_test_names_runs_nothing(self) -> None:
        self.start_widget()
        commit = self.commit(
            {
                "docs/notes.md": "More notes\n",
                "config/settings.json": '{"theme": "dark"}\n',
            }
        )
        pushed = self.push()
        self.assertEqual(pushed.returncode, 0, pushed.stderr)
        self.assertIn(
            f"push-tests: no test covers what {commit[:8]} changes", pushed.stderr
        )
        self.assertEqual(self.heavy_runs(), [])
        self.assertTrue(self.remote_has(commit))

    def test_a_changed_test_runs_itself(self) -> None:
        self.start_widget()
        commit = self.commit({"tests/widget.py": WIDGET_TEST + "\n"})
        pushed = self.push()
        self.assertEqual(pushed.returncode, 0, pushed.stderr)
        self.assertIn("push-tests: tests/widget.py passed in", pushed.stderr)
        self.assertTrue(self.heavy_runs()[0].endswith(" tests/widget.py"))
        self.assertTrue(self.remote_has(commit))

    def test_the_tests_run_in_the_pushed_commits_snapshot_not_the_working_tree(
        self,
    ) -> None:
        self.start_widget()
        commit = self.commit({"scripts/widget.sh": WIDGET + "\n"})
        self.snapshot(commit)
        self.write({"scripts/widget.sh": BROKEN_WIDGET})
        pushed = self.push()
        self.assertEqual(pushed.returncode, 0, pushed.stderr)
        self.assertIn("in its snapshot", pushed.stderr)
        self.assertIn("push-tests: tests/widget.py passed in", pushed.stderr)
        self.assertTrue(self.remote_has(commit))

    def test_without_a_snapshot_a_failure_names_the_working_trees_uncommitted_files(
        self,
    ) -> None:
        self.start_widget()
        _ = self.commit({"scripts/widget.sh": WIDGET + "\n"})
        self.write({"scripts/widget.sh": BROKEN_WIDGET})
        pushed = self.push()
        self.assertNotEqual(pushed.returncode, 0)
        self.assertIn("in the working tree, since it has no snapshot", pushed.stderr)
        self.assertIn(
            "uncommitted changes the push does not carry:\n  scripts/widget.sh",
            pushed.stderr,
        )

    def test_a_basename_two_files_share_counts_only_as_a_full_path(self) -> None:
        self.start(
            {
                "scripts/one/run.sh": WIDGET,
                "scripts/two/run.sh": WIDGET,
                "tests/one.py": PASSING_TEST.format(
                    names='"scripts/one/run.sh", "run.sh"'
                ),
            }
        )
        other = self.commit({"scripts/two/run.sh": BROKEN_WIDGET})
        self.assertIn(
            f"push-tests: no test covers what {other[:8]} changes", self.push().stderr
        )
        _ = self.commit({"scripts/one/run.sh": BROKEN_WIDGET})
        self.assertIn("push-tests: tests/one.py passed in", self.push().stderr)

    def test_a_data_file_counts_where_a_test_reads_it_from_the_repository(
        self,
    ) -> None:
        self.start(
            {
                "config/settings.json": "{}\n",
                "tests/reads.py": PASSING_TEST.format(
                    names='REPOSITORY / "config/settings.json"'
                ),
                "tests/fixture.py": PASSING_TEST.format(
                    names='HOME / "config/settings.json"'
                ),
            }
        )
        _ = self.commit({"config/settings.json": '{"theme": "dark"}\n'})
        pushed = self.push()
        self.assertEqual(pushed.returncode, 0, pushed.stderr)
        self.assertIn("push-tests: tests/reads.py passed in", pushed.stderr)
        self.assertNotIn("tests/fixture.py", pushed.stderr)

    def test_a_glob_a_test_joins_to_the_repository_covers_the_code_it_matches(
        self,
    ) -> None:
        self.start(
            {
                "scripts/deep/one.sh": WIDGET,
                "scripts/deep/notes.json": "{}\n",
                "tests/every_script.py": PASSING_TEST.format(
                    names='REPOSITORY / "scripts/**/*.sh", REPOSITORY.glob("scripts/**/*.json")'
                ),
            }
        )
        data = self.commit({"scripts/deep/notes.json": '{"more": true}\n'})
        self.assertIn(
            f"push-tests: no test covers what {data[:8]} changes", self.push().stderr
        )
        _ = self.commit({"scripts/deep/one.sh": WIDGET + "\n"})
        self.assertIn("push-tests: tests/every_script.py passed in", self.push().stderr)

    def test_a_settings_sync_push_of_the_carried_data_runs_no_test(self) -> None:
        tests = [
            *REPOSITORY.glob("tests/*.py"),
            *REPOSITORY.glob("tests/*.zsh"),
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


LIBRARY = "VALUE = 1\n"
BROKEN_LIBRARY = "VALUE = 2\n"
LIBRARY_TEST = """import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))
import {module}


class LibraryTest(unittest.TestCase):
    def test_value(self) -> None:
        self.assertEqual({module}.VALUE, 1)
"""
GITCONFIG = REPOSITORY / ".config" / "git" / "agents.gitconfig"


@final
class AgentsPushTestsTest(ScratchPush):
    repository_name = "agents"
    snapshot_name = "agents"

    def start_library(self) -> None:
        self.start(
            {
                "lib/shared.py": LIBRARY,
                "lib/other.py": LIBRARY,
                "tests/test_shared.py": LIBRARY_TEST.format(module="shared"),
                "tests/test_other.py": LIBRARY_TEST.format(module="other"),
                "AGENTS.md": "Notes\n",
            }
        )

    def test_a_library_change_that_breaks_a_test_is_refused_naming_the_test(
        self,
    ) -> None:
        self.start_library()
        commit = self.commit({"lib/shared.py": BROKEN_LIBRARY})
        pushed = self.push()
        self.assertNotEqual(pushed.returncode, 0)
        self.assertIn("push-tests: tests/test_shared.py FAILED", pushed.stderr)
        self.assertIn(
            "the push is refused because tests/test_shared.py failed", pushed.stderr
        )
        self.assertFalse(self.remote_has(commit))

    def test_a_library_change_that_breaks_no_test_is_let_through_running_every_test(
        self,
    ) -> None:
        self.start_library()
        commit = self.commit({"lib/shared.py": LIBRARY + "OTHER = 2\n"})
        pushed = self.push()
        self.assertEqual(pushed.returncode, 0, pushed.stderr)
        self.assertIn("push-tests: tests/test_shared.py passed in", pushed.stderr)
        self.assertIn("push-tests: tests/test_other.py passed in", pushed.stderr)
        self.assertTrue(self.remote_has(commit))

    def test_a_push_of_prose_runs_no_test(self) -> None:
        self.start_library()
        commit = self.commit({"AGENTS.md": "More notes\n"})
        pushed = self.push()
        self.assertEqual(pushed.returncode, 0, pushed.stderr)
        self.assertIn(
            f"push-tests: no test covers what {commit[:8]} changes", pushed.stderr
        )
        self.assertEqual(self.heavy_runs(), [])

    def test_a_changed_test_runs_only_itself(self) -> None:
        self.start_library()
        _ = self.commit(
            {"tests/test_shared.py": LIBRARY_TEST.format(module="shared") + "\n"}
        )
        pushed = self.push()
        self.assertEqual(pushed.returncode, 0, pushed.stderr)
        self.assertIn("push-tests: tests/test_shared.py passed in", pushed.stderr)
        self.assertNotIn("tests/test_other.py", pushed.stderr)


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
