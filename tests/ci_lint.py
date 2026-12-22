"""Runs scripts/ci/lint.sh with stand-ins for ruff and pyrefly, and reads the workflow that calls it."""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import final, override

REPOSITORY = Path(__file__).resolve().parents[1]
STAND_IN = """#!/bin/bash
echo "${0##*/} $* in ${PWD##*/}" >> "$LINT_LOG"
[[ ${FAIL_ON:-} == "${0##*/} $*" ]] && exit 1
exit 0
"""


@final
class LintTest(unittest.TestCase):
    @override
    def setUp(self) -> None:
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.checkout = root / "checkout"
        (self.checkout / "scripts/ci").mkdir(parents=True)
        (self.checkout / ".agents/skills/recall").mkdir(parents=True)
        _ = shutil.copy(
            REPOSITORY / "scripts/ci/lint.sh", self.checkout / "scripts/ci/lint.sh"
        )
        tools = root / "tools"
        tools.mkdir()
        for name in ("ruff", "pyrefly"):
            _ = (tools / name).write_text(STAND_IN)
            (tools / name).chmod(0o755)
        self.log = root / "log"
        self.environment = {
            **os.environ,
            "PATH": f"{tools}:{os.environ['PATH']}",
            "LINT_LOG": str(self.log),
        }

    def run_lint(self, **environment: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [self.checkout / "scripts/ci/lint.sh"],
            check=False,
            capture_output=True,
            text=True,
            env={**self.environment, **environment},
        )

    def test_ruff_checks_and_format_checks_the_whole_repository(self) -> None:
        ran = self.run_lint()
        self.assertEqual(ran.returncode, 0, ran.stderr)
        self.assertEqual(
            self.log.read_text().splitlines(),
            [
                f"ruff check . in {self.checkout.name}",
                f"ruff format --check . in {self.checkout.name}",
                f"pyrefly check in {self.checkout.name}",
                "pyrefly check in recall",
            ],
        )

    def test_a_failed_format_check_stops_the_lint(self) -> None:
        ran = self.run_lint(FAIL_ON="ruff format --check .")
        self.assertEqual(ran.returncode, 1)
        self.assertNotIn("pyrefly", self.log.read_text())

    def test_checks_of_a_commit_runs_this_script_through_the_quick_checks(self) -> None:
        workflow = (REPOSITORY / ".github/workflows/checks-commit.yml").read_text()
        quick_checks = (REPOSITORY / "scripts/ci/quick-checks.sh").read_text()
        self.assertIn("run: scripts/ci/quick-checks.sh\n", workflow)
        self.assertIn("\nscripts/ci/lint.sh || failed=1\n", quick_checks)
        self.assertNotIn("ruff format --check", workflow)


if __name__ == "__main__":
    _ = unittest.main()
