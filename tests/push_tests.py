"""Pushes from a scratch repo through push-tests.py as Git's pre-push hook, with a stand-in heavy that runs at once."""

from __future__ import annotations

import os
import shlex
import shutil
import signal
import subprocess
import tempfile
import time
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
GATED_TEST = """import os
import time
import unittest
from pathlib import Path

GATE = Path(os.environ["GATE"])


class GatedTest(unittest.TestCase):
    def test_waits_for_the_gate(self) -> None:
        widget = Path(__file__).resolve().parents[1] / "scripts/widget.sh"
        with (GATE / "runs").open("a") as runs:
            _ = runs.write(f"{{os.getppid()}}\\n")
        deadline = time.monotonic() + 30
        while not (GATE / "open").exists():
            self.assertLess(time.monotonic(), deadline, "the gate never opened")
            time.sleep(0.02)
        self.assertIn("{expected}", widget.read_text())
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

    def lose_the_next_push(self) -> None:
        lost = self.origin / "hooks" / "pre-receive"
        _ = lost.write_text('#!/bin/sh\nrm "$0"\necho connection lost >&2\nexit 1\n')
        lost.chmod(0o755)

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

    def test_a_test_covers_what_its_helpers_in_tests_lib_name(self) -> None:
        self.start(
            {
                "scripts/widget.sh": WIDGET,
                "scripts/deep/one.sh": WIDGET,
                "scripts/other.sh": WIDGET,
                "tests/lib/fixture.py": 'from tests.lib.deeper import WIDGETS\nUSED = "scripts/widget.sh"\n',
                "tests/lib/deeper.py": 'WIDGETS = REPOSITORY.glob("scripts/deep/*.sh")\n',
                "tests/lib/unused.py": 'UNUSED = "scripts/other.sh"\n',
                "tests/with_helper.py": PASSING_TEST.format(
                    names='"from tests.lib.fixture import USED"'
                ),
                "tests/without.py": PASSING_TEST.format(names='"nothing"'),
                "tests/reads_helpers.py": PASSING_TEST.format(
                    names='REPOSITORY.glob("tests/lib/*.py")'
                ),
            }
        )
        for changed in (
            "scripts/widget.sh",
            "scripts/deep/one.sh",
            "tests/lib/fixture.py",
            "tests/lib/deeper.py",
        ):
            with self.subTest(changed):
                _ = self.commit({changed: (self.work / changed).read_text() + "\n"})
                pushed = self.push()
                self.assertIn(
                    "push-tests: tests/with_helper.py passed in", pushed.stderr
                )
                self.assertNotIn("tests/without.py", pushed.stderr)
                self.assertEqual(
                    "tests/reads_helpers.py" in pushed.stderr,
                    changed.startswith("tests/lib/"),
                )
        unused = self.commit({"scripts/other.sh": WIDGET + "\n"})
        self.assertIn(
            f"push-tests: no test covers what {unused[:8]} changes", self.push().stderr
        )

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
class RememberedPassTest(ScratchPush):
    def start_two_widgets(self) -> None:
        self.start(
            {
                "scripts/one.sh": WIDGET,
                "scripts/two.sh": WIDGET,
                "tests/one.py": PASSING_TEST.format(names='"scripts/one.sh"'),
                "tests/two.py": PASSING_TEST.format(names='"scripts/two.sh"'),
            }
        )

    def commit_with_snapshot(self, files: dict[str, str]) -> str:
        commit = self.commit(files)
        self.snapshot(commit)
        return commit

    def test_a_push_lost_after_its_tests_passed_runs_none_of_them_again(self) -> None:
        self.start_two_widgets()
        commit = self.commit_with_snapshot({"scripts/one.sh": WIDGET + "\n"})
        self.lose_the_next_push()
        lost = self.push()
        self.assertNotEqual(lost.returncode, 0)
        self.assertIn("push-tests: tests/one.py passed in", lost.stderr)
        self.assertFalse(self.remote_has(commit))
        retried = self.push()
        self.assertEqual(retried.returncode, 0, retried.stderr)
        self.assertIn("already passed on the same content", retried.stderr)
        self.assertEqual(len(self.heavy_runs()), 1)
        self.assertTrue(self.remote_has(commit))

    def test_a_later_commit_runs_only_the_tests_whose_content_it_changes(self) -> None:
        self.start_two_widgets()
        _ = self.commit_with_snapshot({"scripts/one.sh": WIDGET + "\n"})
        self.lose_the_next_push()
        _ = self.push()
        commit = self.commit_with_snapshot({"scripts/two.sh": WIDGET + "\n"})
        pushed = self.push()
        self.assertEqual(pushed.returncode, 0, pushed.stderr)
        self.assertIn("push-tests: tests/two.py passed in", pushed.stderr)
        self.assertNotIn("tests/one.py passed in", pushed.stderr)
        self.assertTrue(self.remote_has(commit))

    def test_a_pass_does_not_outlive_a_change_to_the_test_or_what_it_covers(
        self,
    ) -> None:
        self.start_two_widgets()
        _ = self.commit_with_snapshot({"scripts/one.sh": WIDGET + "\n"})
        self.lose_the_next_push()
        _ = self.push()
        changes: list[dict[str, str]] = [
            {"scripts/one.sh": WIDGET + "\n\n"},
            {"tests/one.py": PASSING_TEST.format(names='"scripts/one.sh", "more"')},
        ]
        for files in changes:
            with self.subTest(changed=list(files)):
                _ = self.commit_with_snapshot(files)
                self.lose_the_next_push()
                self.assertIn("push-tests: tests/one.py passed in", self.push().stderr)

    def test_a_failure_is_never_remembered_as_a_pass(self) -> None:
        self.start({"scripts/bin/widget": WIDGET, "tests/widget.py": WIDGET_TEST})
        commit = self.commit_with_snapshot({"scripts/bin/widget": BROKEN_WIDGET})
        for attempt in (1, 2):
            with self.subTest(attempt=attempt):
                pushed = self.push()
                self.assertNotEqual(pushed.returncode, 0)
                self.assertIn("push-tests: tests/widget.py FAILED", pushed.stderr)
                self.assertFalse(self.remote_has(commit))
                self.assertEqual(len(self.heavy_runs()), attempt)

    def test_a_pass_in_the_working_tree_is_not_remembered(self) -> None:
        self.start_two_widgets()
        _ = self.commit({"scripts/one.sh": WIDGET + "\n"})
        for attempt in (1, 2):
            with self.subTest(attempt=attempt):
                self.lose_the_next_push()
                self.assertIn("push-tests: tests/one.py passed in", self.push().stderr)
                self.assertEqual(len(self.heavy_runs()), attempt)


@final
class SharedRunTest(ScratchPush):
    gate: Path

    @override
    def setUp(self) -> None:
        super().setUp()
        self.gate = self.home.parent / "gate"
        self.gate.mkdir()
        self.env["GATE"] = str(self.gate)

    def start_gated(self, expected: str) -> str:
        self.start(
            {
                "scripts/widget.sh": WIDGET,
                "tests/gated.py": GATED_TEST.format(expected=expected),
            }
        )
        commit = self.commit({"scripts/widget.sh": WIDGET + "\n"})
        self.snapshot(commit)
        return commit

    def begin_push(self, branch: str) -> subprocess.Popen[str]:
        push = subprocess.Popen(
            ["git", "push", "origin", f"HEAD:refs/heads/{branch}"],
            cwd=self.work,
            env=self.env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
        )
        if push.stderr is not None:
            self.addCleanup(push.stderr.close)
        self.addCleanup(push.wait)
        self.addCleanup((self.gate / "open").touch)
        return push

    def read_until(self, push: subprocess.Popen[str], text: str) -> str:
        said = ""
        for line in () if push.stderr is None else push.stderr:
            said += line
            if text in line:
                return said
        raise AssertionError(f"the push ended without saying {text!r}:\n{said}")

    def runs(self) -> list[int]:
        runs = self.gate / "runs"
        return [int(pid) for pid in runs.read_text().split()] if runs.exists() else []

    def wait_for_runs(self, count: int) -> None:
        deadline = time.monotonic() + 60
        while len(self.runs()) < count:
            self.assertLess(time.monotonic(), deadline, "the test never started")
            time.sleep(0.02)

    def two_pushes_at_once(
        self,
    ) -> tuple[subprocess.Popen[str], subprocess.Popen[str]]:
        first = self.begin_push("first")
        self.wait_for_runs(1)
        second = self.begin_push("second")
        _ = self.read_until(second, "waiting for another push's run of tests/gated.py")
        return first, second

    def test_a_second_push_takes_the_pass_of_the_run_under_way(self) -> None:
        _ = self.start_gated("echo ok")
        first, second = self.two_pushes_at_once()
        (self.gate / "open").touch()
        _, first_said = first.communicate()
        _, second_said = second.communicate()
        self.assertEqual(first.returncode, 0, first_said)
        self.assertEqual(second.returncode, 0, second_said)
        self.assertEqual(len(self.runs()), 1)

    def test_a_second_push_is_refused_by_the_failure_of_the_run_under_way(
        self,
    ) -> None:
        _ = self.start_gated("never there")
        first, second = self.two_pushes_at_once()
        (self.gate / "open").touch()
        _, first_said = first.communicate()
        _, second_said = second.communicate()
        self.assertNotEqual(first.returncode, 0, first_said)
        self.assertNotEqual(second.returncode, 0, second_said)
        self.assertIn("'never there' not found", second_said)
        self.assertIn("the push is refused because tests/gated.py failed", second_said)
        self.assertEqual(len(self.runs()), 1)

    def test_a_second_push_runs_the_test_itself_when_the_run_under_way_dies(
        self,
    ) -> None:
        _ = self.start_gated("echo ok")
        first, second = self.two_pushes_at_once()
        os.kill(self.runs()[0], signal.SIGKILL)
        _ = first.communicate()
        self.assertNotEqual(first.returncode, 0)
        self.wait_for_runs(2)
        (self.gate / "open").touch()
        _, second_said = second.communicate()
        self.assertEqual(second.returncode, 0, second_said)
        self.assertEqual(len(self.runs()), 2)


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

    def test_a_lost_push_keeps_its_passes_until_any_library_changes(self) -> None:
        self.start_library()
        self.snapshot(self.commit({"lib/shared.py": LIBRARY + "OTHER = 2\n"}))
        self.lose_the_next_push()
        _ = self.push()
        self.lose_the_next_push()
        self.assertIn("already passed on the same content", self.push().stderr)
        self.assertEqual(len(self.heavy_runs()), 1)
        self.snapshot(self.commit({"lib/other.py": LIBRARY + "OTHER = 2\n"}))
        pushed = self.push()
        self.assertEqual(pushed.returncode, 0, pushed.stderr)
        self.assertIn("push-tests: tests/test_shared.py passed in", pushed.stderr)
        self.assertIn("push-tests: tests/test_other.py passed in", pushed.stderr)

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
