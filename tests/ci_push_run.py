"""Runs the commands of the push's own workflow, Checks, that decide what follows its checks, with a stand-in gh. A push
run that fails notifies Tyler, so a failed check there must leave the run green and start Checks of a commit, which the
Actions bot owns, to fail in its place."""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import cast, final, override

REPOSITORY = Path(__file__).resolve().parents[1]
WORKFLOWS = REPOSITORY / ".github" / "workflows"
COMMIT = "c" * 40
RUN = "https://github.com/tylerlaprade/dotfiles/actions/runs/7"
GH = """#!/bin/bash
printf '%s\\n' "$@" >"$SENT"
"""

type JSON = dict[str, object]


def steps(workflow: str) -> list[JSON]:
    read = "console.log(JSON.stringify(Bun.YAML.parse(await Bun.file(process.argv[1]).text())))"
    answer = subprocess.run(
        ["bun", "-e", read, str(WORKFLOWS / workflow)],
        capture_output=True,
        text=True,
        check=True,
    )
    jobs = cast("dict[str, JSON]", json.loads(answer.stdout)["jobs"])
    return cast("list[JSON]", jobs["linux"]["steps"])


def running(script: str) -> JSON:
    [step] = [step for step in steps("checks.yml") if script in str(step.get("run"))]
    return step


@final
class PushRunTest(unittest.TestCase):
    @override
    def setUp(self) -> None:
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        gh = self.folder / "gh"
        gh.write_text(GH)
        gh.chmod(0o755)
        self.sent = self.folder / "sent"

    def run_step(self, step: JSON, **environment: str) -> tuple[int, str]:
        ran = subprocess.run(
            ["/bin/bash", "-e", "-c", str(step["run"])],
            env=os.environ
            | {
                "PATH": f"{self.folder}:/usr/bin:/bin",
                "SENT": str(self.sent),
                "RUNNER_TEMP": str(self.folder),
                "GITHUB_REPOSITORY": "tylerlaprade/dotfiles",
            }
            | environment,
            capture_output=True,
            text=True,
            check=False,
        )
        return ran.returncode, ran.stdout

    def started_after(self, outcome: str, log: str) -> str:
        (self.folder / "checks.log").write_text(log)
        status, _ = self.run_step(
            running("checks-commit.yml"),
            SHA=COMMIT,
            BRANCH="master",
            CHECKS=outcome,
            RUN=RUN,
        )
        self.assertEqual(status, 0)
        sent = self.sent.read_text()
        self.assertIn(f"sha={COMMIT}\n", sent)
        return sent

    def test_a_failed_check_or_download_leaves_the_push_run_green(self) -> None:
        for script in ("get-linux-tools.sh", "linux-checks.sh"):
            self.assertEqual(running(script)["continue-on-error"], True)
        self.assertEqual(running("linux-checks.sh")["shell"], "bash")
        self.assertEqual(
            running("checks-commit.yml")["if"],
            "${{ steps.checks.outcome != 'success' }}",
        )

    def test_what_failed_is_named_by_the_run_that_fails_in_its_place(self) -> None:
        sent = self.started_after(
            "failure",
            "ok\n::error::Failed: scripts/ci/quick-checks.sh\nFAIL\n::error::Failed: tests/heavy.py\n",
        )
        failed = f"Failed: scripts/ci/quick-checks.sh;Failed: tests/heavy.py, in {RUN}"
        self.assertIn(f"failed={failed}\n", sent)
        report = steps("checks-commit.yml")[0]
        self.assertEqual(report["if"], "${{ inputs.failed != '' }}")
        status, said = self.run_step(report, FAILED=failed)
        self.assertEqual((status, said), (1, f"::error::{failed}\n"))

    def test_checks_that_stopped_early_still_fail(self) -> None:
        self.assertIn(
            f"failed=the checks stopped before naming what failed, in {RUN}\n",
            self.started_after("failure", "ok\n"),
        )

    def test_tools_that_did_not_come_start_the_checks_again_on_another_machine(
        self,
    ) -> None:
        self.assertIn("failed=\n", self.started_after("skipped", ""))


if __name__ == "__main__":
    _ = unittest.main()
