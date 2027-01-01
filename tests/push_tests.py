"""Runs scripts/push-tests.py as the pre-push hook of scratch repositories."""

from __future__ import annotations

import os
import select
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import closing
from importlib.machinery import SourceFileLoader
from pathlib import Path
from types import ModuleType
from typing import TYPE_CHECKING, Protocol, cast, final, override
from unittest import mock

from tests.lib.scratch_push import (
    BROKEN_WIDGET,
    GATED_TEST,
    PASSING_TEST,
    PAUSED_CHECK,
    WIDGET,
    WIDGET_TEST,
    ScratchPush,
)

if TYPE_CHECKING:
    from collections.abc import Callable

PUSH_TESTS = Path(__file__).resolve().parents[1] / "scripts" / "push-tests.py"
QUICK_CHECKS = """#!/bin/sh
cd "$(dirname "$0")/../.." || exit
grep -q good ../../.config/ruff/ruff.toml || exit 2
! grep -n bad docs/notes.md /dev/null
"""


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

    def test_a_push_that_fails_the_quick_checks_is_refused_whatever_it_changes(
        self,
    ) -> None:
        self.start(
            {
                "scripts/ci/quick-checks.sh": QUICK_CHECKS,
                ".config/ruff/ruff.toml": "good\n",
                "docs/notes.md": "good\n",
            }
        )
        commit = self.commit({"docs/notes.md": "bad\n"})
        self.write({"docs/notes.md": "good\n"})
        pushed = self.push()
        self.assertNotEqual(pushed.returncode, 0)
        self.assertIn("docs/notes.md:1:bad\n", pushed.stderr)
        self.assertIn(
            f"the push is refused because scripts/ci/quick-checks.sh failed on {commit[:8]}",
            pushed.stderr,
        )
        self.assertFalse(self.remote_has(commit))
        mended = self.commit({"docs/notes.md": "good\n"})
        self.write({"docs/notes.md": "bad\n"})
        pushed = self.push()
        self.assertEqual(pushed.returncode, 0, pushed.stderr)
        self.assertTrue(self.remote_has(mended))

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
                "tools/deep/one.sh": WIDGET,
                "tools/deep/notes.json": "{}\n",
                "tests/every_script.py": PASSING_TEST.format(
                    names='REPOSITORY / "tools/**/*.sh", REPOSITORY.glob("tools/**/*.json")'
                ),
            }
        )
        data = self.commit({"tools/deep/notes.json": '{"more": true}\n'})
        self.assertIn(
            f"push-tests: no test covers what {data[:8]} changes", self.push().stderr
        )
        _ = self.commit({"tools/deep/one.sh": WIDGET + "\n"})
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


FLAKY_TEST = """import unittest
from pathlib import Path


class WidgetTest(unittest.TestCase):
    def test_widget(self) -> None:
        self.assertFalse((Path.home() / "weather").exists(), "scripts/bin/widget")
"""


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

    def test_a_new_test_runs_the_test_that_reads_every_test(self) -> None:
        self.start(
            {
                "scripts/one.sh": WIDGET,
                "tests/one.py": PASSING_TEST.format(names='"scripts/one.sh"'),
                "tests/reader.py": PASSING_TEST.format(
                    names='REPOSITORY.glob("tests/*.py")'
                ),
            }
        )
        _ = self.commit_with_snapshot(
            {"tests/new.py": PASSING_TEST.format(names='"new"')}
        )
        pushed = self.push()
        self.assertEqual(pushed.returncode, 0, pushed.stderr)
        self.assertIn("push-tests: tests/reader.py passed in", pushed.stderr)
        self.assertNotIn("tests/one.py passed in", pushed.stderr)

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

    def test_only_a_failure_that_passes_on_the_same_content_is_kept_as_a_flake(
        self,
    ) -> None:
        steady = "WEATHER = ''\n"
        self.start({"scripts/bin/widget": WIDGET, "tests/widget.py": FLAKY_TEST})
        weather = self.home / "weather"
        _ = weather.write_text("rain")
        _ = self.commit_with_snapshot({"scripts/bin/widget": WIDGET + "\n"})
        self.assertNotEqual(self.push().returncode, 0)
        _ = self.commit_with_snapshot({"tests/widget.py": steady + FLAKY_TEST})
        self.assertNotEqual(self.push().returncode, 0)
        self.assertEqual(self.flakes(), [])
        weather.unlink()
        self.assertEqual(self.push().returncode, 0)
        [flake] = self.flakes()
        self.assertEqual(flake.parent.name, "tests+widget.py")
        self.assertIn("FAIL: test_widget", flake.read_text())
        self.assertTrue(
            (self.results() / flake.relative_to(self.results() / "flakes")).exists()
        )

    def test_a_pass_in_the_working_tree_is_not_remembered(self) -> None:
        self.start_two_widgets()
        _ = self.commit({"scripts/one.sh": WIDGET + "\n"})
        for attempt in (1, 2):
            with self.subTest(attempt=attempt):
                self.lose_the_next_push()
                self.assertIn("push-tests: tests/one.py passed in", self.push().stderr)
                self.assertEqual(len(self.heavy_runs()), attempt)


class WaitingPushCase(ScratchPush):
    gate: Path
    owner: int

    @override
    def setUp(self) -> None:
        super().setUp()
        self.gate = self.home.parent / "gate"
        self.gate.mkdir()
        self.env["GATE"] = str(self.gate)

    def read_until(self, push: subprocess.Popen[str], *texts: str) -> str:
        said = ""
        for line in () if push.stderr is None else push.stderr:
            said += line
            if any(text in line for text in texts):
                return said
        raise AssertionError(f"the push ended without saying any of {texts!r}:\n{said}")


@final
class SharedRunTest(WaitingPushCase):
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

    def runs(self) -> list[int]:
        runs = self.gate / "runs"
        return [int(pid) for pid in runs.read_text().split()] if runs.exists() else []

    def wait_for_runs(self, count: int) -> None:
        deadline = time.monotonic() + 60
        while len(self.runs()) < count:
            self.assertLess(time.monotonic(), deadline, "the test never started")
            time.sleep(0.02)

    def queue_first(self) -> subprocess.Popen[str]:
        self.env["PUSH_TEST_QUEUE"] = str(self.gate / "submit")
        os.mkfifo(self.env["PUSH_TEST_QUEUE"])
        first = self.begin_push("first")
        del self.env["PUSH_TEST_QUEUE"]
        said = self.read_until(first, "queued in heavy")
        self.owner = int(said.split()[-1])
        self.addCleanup(self.release_queue)
        return first

    def release_queue(self, answer: str = "run") -> None:
        submit = self.gate / "submit"
        if submit.exists():
            with os.fdopen(os.open(submit, os.O_RDWR), "w") as pipe:
                print(answer, file=pipe)
            submit.unlink()

    def join_queue(self, answer: str = "run") -> subprocess.Popen[str]:
        second = self.begin_push("second")
        said = self.read_until(second, "waiting for another push", "queued in heavy")
        self.assertNotIn("queued in heavy", said)
        if answer == "die":
            os.kill(self.owner, signal.SIGKILL)
        self.release_queue(answer)
        (self.gate / "open").touch()
        return second

    def test_queued_owner_dies_before_any_result(self) -> None:
        _ = self.start_gated("echo ok")
        first = self.queue_first()
        second = self.join_queue("die")
        _ = first.communicate()
        self.assertNotEqual(first.returncode, 0)
        _, said = second.communicate()
        self.assertEqual(second.returncode, 0, said)
        self.assertEqual(len(self.heavy_runs()), 2)
        self.assertEqual(len(self.runs()), 1)

    def test_queued_pushes_share_one_submission(self) -> None:
        _ = self.start_gated("echo ok")
        first = self.queue_first()
        second = self.join_queue()
        for push in (first, second):
            _, said = push.communicate()
            self.assertEqual(push.returncode, 0, said)
        self.assertEqual(len(self.heavy_runs()), 1)
        self.assertEqual(len(self.runs()), 1)

    def test_queued_failure_refuses_both_pushes_but_allows_a_fresh_retry(self) -> None:
        _ = self.start_gated("never there")
        first = self.queue_first()
        second = self.join_queue()
        for push in (first, second):
            _, said = push.communicate()
            self.assertNotEqual(push.returncode, 0, said)
            self.assertIn("'never there' not found", said)
        self.assertEqual(len(self.heavy_runs()), 1)
        self.assertNotEqual(self.push().returncode, 0)
        self.assertEqual(len(self.heavy_runs()), 2)

    def test_queued_push_runs_its_extra_test_when_the_remote_moves(self) -> None:
        partial = self.start_gated("echo ok")
        head = self.commit({"tests/extra.py": PASSING_TEST.format(names="")})
        self.snapshot(head)
        ref = "refs/remotes/origin/partial"
        _ = self.git("update-ref", ref, partial)
        first = self.queue_first()
        _ = self.git("update-ref", "-d", ref)
        second = self.join_queue()
        for push in (first, second):
            _, said = push.communicate()
            self.assertEqual(push.returncode, 0, said)
        initial, added = self.heavy_runs()
        self.assertIn("tests/extra.py=", initial)
        self.assertNotIn("tests/gated.py=", initial)
        self.assertIn("tests/gated.py=", added)
        self.assertNotIn("tests/extra.py=", added)

    def test_queued_different_snapshots_submit_independently(self) -> None:
        _ = self.start_gated("echo ok")
        first = self.queue_first()
        self.snapshot(self.commit({"scripts/widget.sh": WIDGET + "\n\n"}))
        second = self.begin_push("second")
        said = self.read_until(second, "waiting for another push", "queued in heavy")
        self.assertIn("queued in heavy", said)
        self.release_queue()
        (self.gate / "open").touch()
        for push in (first, second):
            _, said = push.communicate()
            self.assertEqual(push.returncode, 0, said)
        self.assertEqual(len(self.heavy_runs()), 2)
        self.assertEqual(len(self.runs()), 2)

    def two_pushes_at_once(
        self,
    ) -> tuple[subprocess.Popen[str], subprocess.Popen[str]]:
        first = self.begin_push("first")
        self.wait_for_runs(1)
        self.snapshot(self.commit({"notes.md": "another snapshot"}))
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


@final
class CarriedPushTest(WaitingPushCase):
    def start_line(self) -> None:
        self.start(
            {
                "scripts/widget.sh": WIDGET,
                "tests/widget.py": WIDGET_TEST.replace("bin/widget", "widget.sh"),
            }
        )
        _ = self.git("fetch", "--quiet")

    def commit_ready(self, files: dict[str, str]) -> str:
        commit = self.commit(files)
        self.snapshot(commit)
        return commit

    def queued(self, commit: str, branch: str = "master") -> subprocess.Popen[str]:
        queue = self.gate / commit
        os.mkfifo(queue)
        self.env["PUSH_TEST_QUEUE"] = str(queue)
        push = subprocess.Popen(
            ["git", "push", "origin", f"{commit}:refs/heads/{branch}"],
            cwd=self.work,
            env=self.env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
        )
        del self.env["PUSH_TEST_QUEUE"]
        if push.stderr is not None:
            self.addCleanup(push.stderr.close)
        self.addCleanup(push.wait)
        self.addCleanup(self.start_turn, commit)
        said = self.read_until(push, "queued in heavy")
        self.owner = int(said.split()[-1])
        return push

    def start_turn(self, commit: str) -> None:
        with os.fdopen(os.open(self.gate / commit, os.O_RDWR), "w") as pipe:
            print("run", file=pipe)
            time.sleep(0.3)

    def ended(self, push: subprocess.Popen[str]) -> str:
        _, said = push.communicate(timeout=30)
        return said

    def ran_tests_of(self, commit: str, said: str) -> bool:
        return f"running the tests of {commit[:8]}" in said

    def test_the_older_pushs_turn_lands_the_newest_and_every_push_it_contains(
        self,
    ) -> None:
        self.start_line()
        commits = [
            self.commit_ready({"scripts/widget.sh": WIDGET + "\n" * count})
            for count in (1, 2, 3)
        ]
        oldest, middle, newest = [self.queued(commit) for commit in commits]
        self.start_turn(commits[0])
        said = self.ended(newest)
        self.assertEqual(newest.returncode, 0, said)
        self.assertTrue(self.remote_has(commits[2]))
        oldest_said, middle_said = self.ended(oldest), self.ended(middle)
        self.assertTrue(self.ran_tests_of(commits[2], oldest_said), oldest_said)
        for older in (oldest_said, middle_said):
            self.assertIn("already on the remote's refs/heads/master", older)
        passes = list((self.results() / "dotfiles/tests+widget.py").iterdir())
        self.assertEqual(len(passes), 1)

    def test_an_older_push_runs_its_own_tests_when_the_newer_one_fails(self) -> None:
        self.start_line()
        good = self.commit_ready({"scripts/widget.sh": WIDGET + "\n"})
        bad = self.commit_ready({"scripts/widget.sh": BROKEN_WIDGET})
        older, newer = self.queued(good), self.queued(bad)
        self.start_turn(good)
        newer_said, older_said = self.ended(newer), self.ended(older)
        self.assertNotEqual(newer.returncode, 0)
        self.assertIn("'broken\\n' != 'ok\\n'", newer_said)
        self.assertIn("refused because tests/widget.py failed", newer_said)
        self.assertEqual(older.returncode, 0, older_said)
        self.assertIn(f"{bad[:8]} can't carry {good[:8]}", older_said)
        self.assertTrue(self.remote_has(good))

    def test_a_shared_failure_refuses_both_without_running_twice(self) -> None:
        self.start_line()
        bad = self.commit_ready({"scripts/widget.sh": BROKEN_WIDGET})
        later = self.commit_ready({"notes.md": "later"})
        older, newer = self.queued(bad), self.queued(later)
        self.start_turn(bad)
        newer_said, older_said = self.ended(newer), self.ended(older)
        self.assertIn("refused because tests/widget.py failed", newer_said)
        self.assertIn("refused because tests/widget.py failed", older_said)
        self.assertEqual(older_said.count("tests/widget.py FAILED"), 1)

    def test_a_newer_push_that_is_gone_carries_nothing(self) -> None:
        self.start_line()
        good = self.commit_ready({"scripts/widget.sh": WIDGET + "\n"})
        later = self.commit_ready({"scripts/widget.sh": WIDGET + "\n\n"})
        older, newer = self.queued(good), self.queued(later)
        os.kill(self.owner, signal.SIGKILL)
        _ = newer.wait(timeout=30)
        self.start_turn(good)
        said = self.ended(older)
        self.assertEqual(older.returncode, 0, said)
        self.assertFalse(self.ran_tests_of(later, said))
        self.assertTrue(self.remote_has(good))
        self.start_turn(later)
        self.assertIn("is gone, so none ran", self.ended(newer))

    def test_a_newer_push_whose_git_died_before_its_hook_holds_up_nothing(self) -> None:
        self.start_line()
        good = self.commit_ready({"scripts/widget.sh": WIDGET + "\n"})
        later = self.commit_ready({"scripts/widget.sh": WIDGET + "\n\n"})
        older, newer = self.queued(good), self.queued(later)
        self.addCleanup(older.kill)
        newer.kill()
        _ = newer.wait(timeout=30)
        self.start_turn(good)
        said = self.read_until(older, "queued in heavy")
        deadline = time.monotonic() + 30
        while len(list((self.results() / "line").glob("*/*"))) > 1:
            self.assertLess(time.monotonic(), deadline, "the newer hook never ended")
            time.sleep(0.02)
        self.start_turn(good)
        said += self.ended(older)
        self.assertEqual(older.returncode, 0, said)
        self.assertTrue(self.ran_tests_of(later, said))
        self.assertTrue(self.remote_has(good))

    def test_tests_already_running_finish_when_a_newer_push_lands(self) -> None:
        self.start(
            {
                "scripts/widget.sh": WIDGET,
                "tests/gated.py": GATED_TEST.format(expected="echo ok"),
            }
        )
        _ = self.git("fetch", "--quiet")
        good = self.commit_ready({"scripts/widget.sh": WIDGET + "\n"})
        older = self.queued(good)
        self.addCleanup((self.gate / "open").touch)
        self.start_turn(good)
        runs, deadline = self.gate / "runs", time.monotonic() + 30
        while not runs.exists():
            self.assertLess(time.monotonic(), deadline, "the test never started")
            time.sleep(0.02)
        _ = self.commit({"notes.md": "later"})
        landed = ("fetch", "--quiet", str(self.work), "master:master")
        _ = self.git("--git-dir", str(self.origin), *landed)
        _ = self.git("fetch", "--quiet")
        [place] = (self.results() / "line").glob("*/*")
        with place.open("a") as news:
            print('{"carrier": 1}', file=news)
        time.sleep(0.5)
        (self.gate / "open").touch()
        said = self.ended(older)
        self.assertIn("already on the remote's", said)
        self.assertIn("tests/gated.py passed in", said)

    def test_a_newer_push_of_another_branch_carries_nothing(self) -> None:
        self.start_line()
        good = self.commit_ready({"scripts/widget.sh": WIDGET + "\n"})
        later = self.commit_ready({"scripts/widget.sh": WIDGET + "\n\n"})
        older = self.queued(good)
        _ = self.queued(later, "other")
        self.start_turn(good)
        said = self.ended(older)
        self.assertEqual(older.returncode, 0, said)
        self.assertFalse(self.ran_tests_of(later, said))

    def test_an_older_push_goes_on_when_the_newer_one_passes_and_never_lands(
        self,
    ) -> None:
        self.start_line()
        broken = self.commit_ready({"scripts/widget.sh": BROKEN_WIDGET})
        mended = self.commit_ready({"scripts/widget.sh": WIDGET + "\n"})
        self.lose_the_next_push()
        older, newer = self.queued(broken), self.queued(mended)
        self.start_turn(broken)
        newer_said = self.ended(newer)
        self.assertIn("connection lost", newer_said)
        _ = self.read_until(older, "queued in heavy")
        self.start_turn(broken)
        said = self.ended(older)
        self.assertNotEqual(older.returncode, 0)
        self.assertIn("refused because tests/widget.py failed", said)
        self.assertFalse(self.remote_has(broken))

    def test_a_push_that_already_passed_takes_the_older_ones_out_of_line(
        self,
    ) -> None:
        self.start_line()
        good = self.commit_ready({"scripts/widget.sh": WIDGET + "\n"})
        later = self.commit_ready({"scripts/widget.sh": WIDGET + "\n\n"})
        self.lose_the_next_push()
        _ = self.push()
        older = self.queued(good)
        landed = self.push()
        self.assertEqual(landed.returncode, 0, landed.stderr)
        self.assertTrue(self.remote_has(later))
        self.assertIn("already on the remote's", self.ended(older))
        self.assertFalse(
            list((self.results() / "line").glob("*/*")), "a place was left behind"
        )


class TakesTurns(Protocol):
    def take_turn(
        self, repository: object, folder: Path, tests: list[str]
    ) -> tuple[int, list[object]]: ...


@final
class TurnTest(unittest.TestCase):
    def test_a_turn_ends_when_heavy_exits_before_it_can_be_reaped(self) -> None:
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        heavy = folder / "heavy"
        _ = heavy.write_text("#!/bin/sh\nsleep 0.2\n")
        heavy.chmod(0o755)
        loader = SourceFileLoader("push_tests_under_test", str(PUSH_TESTS))
        hook = ModuleType(loader.name)
        hook.__file__ = str(PUSH_TESTS)
        sys.modules[loader.name] = hook
        self.addCleanup(sys.modules.pop, loader.name)
        loader.exec_module(hook)
        known = cast("dict[str, Callable[..., object]]", vars(hook))
        push = known["WaitingPush"](folder / "1", "", known["Destination"](), 1, {})

        def hung(_signum: int, _frame: object) -> None:
            raise AssertionError("the turn outlived heavy")

        before = signal.signal(signal.SIGALRM, hung)
        self.addCleanup(signal.signal, signal.SIGALRM, before)
        self.addCleanup(signal.alarm, 0)
        with (
            (folder / "1").open("w+") as news,
            closing(select.kqueue()) as queue,
            mock.patch.object(hook, "HEAVY", heavy),
            mock.patch.object(subprocess.Popen, "poll", return_value=None),
        ):
            _ = signal.alarm(10)
            place = cast("TakesTurns", known["Place"](push, news, queue))
            turn = place.take_turn(known["DOTFILES"], folder, [])
        self.assertEqual(turn, (0, []))


PAUSED_TEST = """import subprocess
import unittest
from pathlib import Path


class PausedTest(unittest.TestCase):
    def test_paused_check_passes(self) -> None:
        check = Path(__file__).resolve().parents[1] / "scripts/paused.py"
        self.assertEqual(subprocess.run([check], check=False).returncode, 0)
"""


@final
class PausedForMemoryTest(ScratchPush):
    def push_paused(self) -> tuple[bool, str]:
        self.start({"notes.md": "Notes\n"})
        commit = self.commit(
            {
                "scripts/paused.py": PAUSED_CHECK,
                "tests/paused.py": PAUSED_TEST,
                "tests/other.py": PASSING_TEST.format(names="scripts/paused.py"),
            }
        )
        self.snapshot(commit)
        pushed = self.push()
        self.assertEqual(pushed.returncode == 0, self.remote_has(commit))
        return pushed.returncode == 0, pushed.stderr

    def test_a_test_that_fails_after_a_memory_pause_runs_once_more_and_says_so(
        self,
    ) -> None:
        self.pause_during_the_first_run()
        went_out, said = self.push_paused()
        self.assertTrue(went_out, said)
        self.assertIn(
            "tests/paused.py failed after memory-watch paused it because memory was strained, so it runs once more",
            said,
        )
        self.assertIn("push-tests: tests/paused.py passed in", said)
        self.assertEqual(self.paused_check_runs(), 2)
        self.assertEqual(said.count("push-tests: tests/other.py passed in"), 1)
        [flake] = self.flakes()
        self.assertEqual(flake.parent.name, "tests+paused.py")
        self.assertIn("FAIL: test_paused_check_passes", flake.read_text())

    def test_a_test_that_fails_again_after_a_memory_pause_refuses_the_push(
        self,
    ) -> None:
        self.pause_during_the_first_run(passes_on_run=3)
        went_out, said = self.push_paused()
        self.assertFalse(went_out)
        self.assertIn("the push is refused because tests/paused.py failed", said)
        self.assertEqual(self.paused_check_runs(), 2)

    def test_a_failure_with_no_pause_of_this_job_during_the_test_stands(self) -> None:
        self.pause_during_the_first_run(paused=False)
        self.assertFalse(self.push_paused()[0])
        self.assertEqual(self.paused_check_runs(), 1)

    def test_a_pause_of_another_job_excuses_no_failure(self) -> None:
        self.pause_during_the_first_run(started="2026-12-04T21:00:00+00:00")
        self.assertFalse(self.push_paused()[0])
        self.assertEqual(self.paused_check_runs(), 1)

    def test_a_pause_before_the_test_began_excuses_no_failure(self) -> None:
        self.pause_during_the_first_run(at="2026-12-04T22:00:01+00:00")
        self.assertFalse(self.push_paused()[0])
        self.assertEqual(self.paused_check_runs(), 1)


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

LINT = """#!/bin/sh
cd "$(dirname "$0")" || exit
grep -q good ../../.config/ruff/ruff.toml || exit 2
! git grep --untracked -n bad -- notes.md
"""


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

    def test_javascript_changes_select_the_agent_tests(self) -> None:
        self.start_library()
        _ = self.commit({"lib/queue-runtime/router.mjs": "export const version = 1;"})
        pushed = self.push()
        self.assertEqual(pushed.returncode, 0, pushed.stderr)
        self.assertIn("tests/test_shared.py passed", pushed.stderr)
        self.assertIn("tests/test_other.py passed", pushed.stderr)

    def test_a_push_that_fails_lint_under_dotfiles_policy_is_refused(self) -> None:
        policy = self.home / "Code/dotfiles/.config/ruff/ruff.toml"
        policy.parent.mkdir(parents=True)
        _ = policy.write_text("good\n")
        self.start({"lint": LINT, "notes.md": "good\n"})
        commit = self.commit({"notes.md": "bad\n"})
        pushed = self.push()
        self.assertNotEqual(pushed.returncode, 0)
        self.assertIn("notes.md:1:bad\n", pushed.stderr)
        self.assertIn("the push is refused because lint failed", pushed.stderr)
        self.assertFalse(self.remote_has(commit))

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

    def test_the_slow_review_test_waits_for_a_change_to_what_it_names(self) -> None:
        self.start(
            {
                "lib/shared.py": LIBRARY,
                "lib/review_program.py": LIBRARY,
                "tests/test_shared.py": LIBRARY_TEST.format(module="shared"),
                "tests/test_review_tabs.py": LIBRARY_TEST.format(
                    module="review_program"
                ),
            }
        )
        self.snapshot(self.commit({"lib/shared.py": LIBRARY + "OTHER = 2\n"}))
        pushed = self.push()
        self.assertEqual(pushed.returncode, 0, pushed.stderr)
        self.assertIn("push-tests: tests/test_shared.py passed in", pushed.stderr)
        self.assertNotIn("tests/test_review_tabs.py", pushed.stderr)
        self.snapshot(self.commit({"lib/review_program.py": LIBRARY + "OTHER = 2\n"}))
        pushed = self.push()
        self.assertEqual(pushed.returncode, 0, pushed.stderr)
        self.assertIn("push-tests: tests/test_shared.py passed in", pushed.stderr)
        self.assertIn("push-tests: tests/test_review_tabs.py passed in", pushed.stderr)

    def test_a_changed_test_runs_only_itself(self) -> None:
        self.start_library()
        _ = self.commit(
            {"tests/test_shared.py": LIBRARY_TEST.format(module="shared") + "\n"}
        )
        pushed = self.push()
        self.assertEqual(pushed.returncode, 0, pushed.stderr)
        self.assertIn("push-tests: tests/test_shared.py passed in", pushed.stderr)
        self.assertNotIn("tests/test_other.py", pushed.stderr)


CHECK = """#!/bin/sh
echo checked >>"$HOME/checks"
! grep -n bad src/main.rs /dev/null
"""


FLAKY_CHECK = """#!/bin/sh
cat "$HOME/weather"
! grep -q FAILED "$HOME/weather"
"""


@final
class StaticPushTestsTest(ScratchPush):
    def start_project_check(self, mode: str) -> None:
        self.start({"biome.jsonc": "{}", "src/card.js": "pass"})
        self.env["PATH"] = f"{self.hook.parent}:{self.env['PATH']}"
        _ = self.git(
            "config",
            "--file",
            str(self.config),
            "hook.push-tests.command",
            f"{self.hook} {mode}",
        )

    def install_tool(self, name: str, body: str) -> None:
        tool = self.hook.parent / name
        _ = tool.write_text("#!/bin/sh\nset -e\n" + body)
        tool.chmod(0o755)

    def test_python_checks_include_new_modules_but_leave_media_out_of_the_snapshot(
        self,
    ) -> None:
        self.start_project_check("--python")
        self.install_tool(
            "ruff",
            """
test ! -e media/movie.mov
test -f pyrefly.toml
echo "$1" >> "$HOME/ruff-runs"
""",
        )
        self.install_tool(
            "pyrefly",
            """
[ "$*" = "check ." ]
grep -q typed fresh/tool.py
""",
        )
        commit = self.commit(
            {"pyrefly.toml": "", "media/movie.mov": "large", "fresh/tool.py": "wrong"}
        )
        self.assertNotEqual(self.push().returncode, 0)
        self.assertFalse(self.remote_has(commit))
        _ = self.commit({"fresh/tool.py": "typed"})
        self.assertEqual(self.push().returncode, 0)
        self.assertEqual(
            (self.home / "ruff-runs").read_text().splitlines(),
            ["check", "format", "check", "format"],
        )

    def test_creative_scripts_compile_without_importing_or_running_the_renderer(
        self,
    ) -> None:
        self.start_project_check("--python-compile")
        source = "room in 3D/shot.py"
        broken = self.commit({source: "def render(\n"})
        self.assertNotEqual(self.push().returncode, 0)
        self.assertFalse(self.remote_has(broken))
        fixed = self.commit(
            {source: 'import bpy\nraise RuntimeError("must not run")\n'}
        )
        self.assertEqual(self.push().returncode, 0)
        self.assertTrue(self.remote_has(fixed))

    def test_clippy_checks_the_locked_project_at_the_pushed_revision(self) -> None:
        self.start_project_check("--clippy")
        self.install_tool(
            "cargo",
            """
[ "$1" = clippy ]
[ "$2" = --locked ]
[ "$3" = --jobs=2 ]
[ "$4" = --target-dir ]
test -f Cargo.lock
grep -q finished src/main.rs
""",
        )
        revision = self.commit(
            {"Cargo.toml": "[package]", "Cargo.lock": "", "src/main.rs": "placeholder"}
        )
        self.write({"src/main.rs": "finished"})
        self.assertNotEqual(self.push().returncode, 0)
        self.assertFalse(self.remote_has(revision))
        _ = self.commit({"src/main.rs": "finished"})
        self.assertEqual(self.push().returncode, 0)

    def test_blood_checks_nested_packages_and_refuses_a_lint_failure(self) -> None:
        self.start_project_check("--blood")
        compiler = self.home / ".blood/bin/blood"
        compiler.parent.mkdir(parents=True)
        _ = compiler.write_text("""#!/bin/sh
echo "${PWD##*/} $1" >> "$HOME/checked"
[ "$1" = check ] || grep -q clean main.blood
""")
        compiler.chmod(0o755)
        revision = self.commit(
            {
                "package.blood": "root",
                "main.blood": "clean",
                "shader/package.blood": "nested",
                "shader/main.blood": "bad",
            }
        )
        self.assertNotEqual(self.push().returncode, 0)
        self.assertFalse(self.remote_has(revision))
        _ = self.commit({"shader/main.blood": "clean"})
        self.assertEqual(self.push().returncode, 0)
        self.assertEqual(
            (self.home / "checked").read_text().splitlines()[-4:],
            ["work check", "work lint", "shader check", "shader lint"],
        )

    def test_checks_the_commit_not_an_unrelated_working_change(self) -> None:
        self.start_project_check("--biome")
        self.install_tool(
            "biome",
            """
[ "$*" = 'check --error-on-warnings .' ]
grep -q good ../../.config/biome/biome.jsonc
grep -q pass src/card.js
""",
        )
        policy = self.home / "Code/dotfiles/.config/biome/biome.jsonc"
        policy.parent.mkdir(parents=True)
        _ = policy.write_text("good")
        broken = self.commit({"src/card.js": "fail"})
        self.write({"src/card.js": "pass"})
        self.assertNotEqual(self.push().returncode, 0)
        self.assertFalse(self.remote_has(broken))
        fixed = self.commit({"src/card.js": "pass"})
        self.write({"src/card.js": "fail"})
        self.assertEqual(self.push().returncode, 0)
        self.assertTrue(self.remote_has(fixed))

    def test_no_project_policy_does_not_silently_select_defaults(self) -> None:
        self.start_project_check("--biome")
        self.install_tool("biome", "exit 0\n")
        _ = self.git("rm", "biome.jsonc")
        commit = self.commit({})
        self.assertNotEqual(self.push().returncode, 0)
        self.assertFalse(self.remote_has(commit))

    def test_bun_checks_use_the_installed_modules_and_fail_closed(self) -> None:
        self.start_project_check("--bun-check")
        self.install_tool(
            "bun",
            """
[ "$*" = 'run check' ]
test -f node_modules/installed
grep -q pass src/card.js
""",
        )
        commit = self.commit({"package.json": "{}", "tsconfig.json": "{}"})
        self.assertNotEqual(self.push().returncode, 0)
        self.assertFalse(self.remote_has(commit))
        self.write({"node_modules/installed": "present"})
        self.assertEqual(self.push().returncode, 0)
        self.assertTrue(self.remote_has(commit))
        self.assertEqual(len(self.heavy_runs()), 1)


@final
class CargoPushTestsTest(ScratchPush):
    repository_name = "session-guard"

    def start_project(self) -> None:
        self.start({"check": CHECK, "src/main.rs": "good\n", "README.md": "Notes\n"})

    def checks(self) -> int:
        log = self.home / "checks"
        return len(log.read_text().splitlines()) if log.exists() else 0

    def test_a_push_that_fails_the_check_is_refused_and_a_mended_one_goes_out(
        self,
    ) -> None:
        self.start_project()
        commit = self.commit({"src/main.rs": "bad\n"})
        pushed = self.push()
        self.assertNotEqual(pushed.returncode, 0)
        self.assertIn("src/main.rs:1:bad", pushed.stderr)
        self.assertIn("the push is refused because check failed", pushed.stderr)
        self.assertFalse(self.remote_has(commit))
        mended = self.commit({"src/main.rs": "mended\n"})
        self.assertEqual(self.push().returncode, 0)
        self.assertTrue(self.remote_has(mended))
        self.assertEqual(len(self.heavy_runs()), 2)

    def test_a_check_that_fails_after_a_memory_pause_runs_once_more(self) -> None:
        for paused, runs in ((True, 2), (False, 1)):
            with self.subTest(paused=paused):
                self.setUp()
                self.pause_during_the_first_run(paused=paused)
                self.start({"README.md": "Notes\n"})
                commit = self.commit({"check": PAUSED_CHECK})
                pushed = self.push()
                self.assertEqual(self.remote_has(commit), paused, pushed.stderr)
                self.assertEqual("so it runs once more" in pushed.stderr, paused)
                self.assertEqual(len(self.flakes()), int(paused))
                self.assertEqual(self.paused_check_runs(), runs)

    def test_a_check_that_fails_and_then_passes_on_the_same_tree_is_kept_as_a_flake(
        self,
    ) -> None:
        self.start({"check": FLAKY_CHECK, "README.md": "Notes\n"})
        weather = self.home / "weather"
        _ = weather.write_text("test in_the_rain ... FAILED\n")
        _ = self.commit({"src/main.rs": "good\n"})
        pushed = self.push()
        self.assertNotEqual(pushed.returncode, 0)
        self.assertIn("test in_the_rain ... FAILED", pushed.stderr)
        self.assertEqual(self.flakes(), [])
        _ = weather.write_text("")
        self.assertEqual(self.push().returncode, 0)
        [flake] = self.flakes()
        self.assertEqual(flake.parent.name, "check")
        self.assertIn("test in_the_rain ... FAILED", flake.read_text())

    def test_a_push_of_prose_runs_nothing(self) -> None:
        self.start_project()
        _ = self.commit({"README.md": "More\n"})
        self.assertEqual(self.push().returncode, 0)
        self.assertEqual(self.checks(), 0)

    def test_a_push_of_a_workflow_that_does_not_parse_is_refused(self) -> None:
        self.start_project()
        job = "jobs:\n  lint:\n    if: ${{ contains(github.ref, 'Release%s') }}\n"
        _ = self.commit({".github/workflows/ci.yml": job % ": "})
        pushed = self.push()
        self.assertNotEqual(pushed.returncode, 0)
        self.assertIn("because .github/workflows/ci.yml failed", pushed.stderr)
        self.assertEqual(self.checks(), 0)
        _ = self.commit({".github/workflows/ci.yml": job % ""})
        self.assertEqual(self.push().returncode, 0)

    def test_a_push_whose_links_lead_nowhere_is_refused(self) -> None:
        self.start_project()
        _ = self.commit({"README.md": "[Setup](docs/setup.md#on-a-mac)\n"})
        pushed = self.push()
        self.assertNotEqual(pushed.returncode, 0)
        self.assertIn(
            "README.md: docs/setup.md#on-a-mac leads to no file", pushed.stderr
        )
        _ = self.commit({"docs/setup.md": "# On a Mac\n"})
        self.assertEqual(self.push().returncode, 0)
        self.assertEqual(self.checks(), 0)

    def test_a_changed_shared_policy_invalidates_a_pass_on_the_same_tree(self) -> None:
        self.start_project()
        rules = self.home / ".config/biome/biome.jsonc"
        clippy = self.home / ".cargo/bin/cargo-clippy"
        for policy in (rules, clippy):
            policy.parent.mkdir(parents=True, exist_ok=True)
            _ = policy.write_text("first")
        _ = self.commit({"src/main.rs": "good change"})
        for expected, policy in enumerate((rules, clippy), start=1):
            self.lose_the_next_push()
            self.assertNotEqual(self.push().returncode, 0)
            self.assertEqual(self.checks(), expected)
            _ = policy.write_text("second")
        self.assertEqual(self.push().returncode, 0)
        self.assertEqual(self.checks(), 3)

    def test_a_lost_push_keeps_its_pass_unless_the_tree_held_uncommitted_work(
        self,
    ) -> None:
        self.start_project()
        for uncommitted, runs in ((False, 1), (True, 3)):
            with self.subTest(uncommitted=uncommitted):
                _ = self.commit({"src/main.rs": f"good, {uncommitted}\n"})
                if uncommitted:
                    self.write({"src/main.rs": "someone else's work\n"})
                self.lose_the_next_push()
                self.assertNotEqual(self.push().returncode, 0)
                self.assertEqual(self.push().returncode, 0)
                self.assertEqual(self.checks(), runs)


if __name__ == "__main__":
    _ = unittest.main()
