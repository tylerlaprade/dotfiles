"""Runs scripts/ci/run-tests.sh, which runs every test on GitHub's Macs, in a scratch checkout."""

from __future__ import annotations

import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import final, override

REPOSITORY = Path(__file__).resolve().parents[1]
MEETING_TEST = """import time
import unittest
from pathlib import Path

FOLDER = Path(__file__).resolve().parents[1]


class MeetingTest(unittest.TestCase):
    def test_the_other_runs_meanwhile(self) -> None:
        (FOLDER / "{own}").touch()
        deadline = time.monotonic() + 20
        while not (FOLDER / "{other}").exists():
            self.assertLess(time.monotonic(), deadline, "the other test never started")
            time.sleep(0.02)
"""


@final
class RunTestsTest(unittest.TestCase):
    @override
    def setUp(self) -> None:
        self.checkout = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        (self.checkout / "scripts/ci").mkdir(parents=True)
        (self.checkout / "tests").mkdir()
        for script in ("scripts/ci/run-tests.sh", "scripts/push-tests.py"):
            _ = shutil.copy(REPOSITORY / script, self.checkout / script)
        self.add_test("quiet.zsh", "#!/usr/bin/env zsh\nexit 0\n")

    def add_test(self, name: str, text: str) -> None:
        _ = (self.checkout / "tests" / name).write_text(text)

    def run_tests(self, *arguments: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [self.checkout / "scripts/ci/run-tests.sh", *arguments],
            check=False,
            capture_output=True,
            text=True,
        )

    def test_tests_run_at_the_same_time(self) -> None:
        self.add_test("one.py", MEETING_TEST.format(own="one", other="two"))
        self.add_test("two.py", MEETING_TEST.format(own="two", other="one"))
        ran = self.run_tests()
        self.assertEqual((ran.returncode, ran.stdout), (0, ""), ran.stderr)

    def test_each_failure_is_named_on_one_line_after_its_output(self) -> None:
        self.add_test("bad.zsh", "print the reason\nexit 3\n")
        self.add_test("worse.py", "raise SystemExit('no test here')\n")
        ran = self.run_tests()
        self.assertEqual(ran.returncode, 1, ran.stderr)
        line = ran.stdout.strip()
        self.assertTrue(line.startswith("::error::Failed: tests/"), line)
        self.assertEqual(
            set(line.removeprefix("::error::Failed: ").split(" ")),
            {"tests/bad.zsh", "tests/worse.py"},
        )
        self.assertIn("the reason", ran.stderr)
        self.assertIn("no test here", ran.stderr)
        self.assertNotIn("the push is refused", ran.stderr)

    def test_a_test_of_a_third_party_tool_runs_only_when_asked_for(self) -> None:
        self.add_test("probe_purge.py", "raise SystemExit('drove the tool')\n")
        self.assertEqual(self.run_tests().returncode, 0)
        ran = self.run_tests("--third-party")
        self.assertEqual(ran.returncode, 1)
        self.assertEqual(ran.stdout, "::error::Failed: tests/probe_purge.py\n")
        self.assertNotIn("tests/quiet.zsh", ran.stderr)


if __name__ == "__main__":
    _ = unittest.main()
