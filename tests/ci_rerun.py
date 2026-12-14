"""Runs scripts/ci/rerun-infrastructure.py against a stand-in gh that answers with jobs and annotations shaped like
real failed runs of this repo's workflows, and records whether the run was rerun."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import override

SCRIPT = (
    Path(__file__).resolve().parents[1] / "scripts" / "ci" / "rerun-infrastructure.py"
)
NOT_ACQUIRED = (
    "The job was not acquired by Runner of type hosted even after multiple attempts"
)
CAPACITY = "Due to capacity constraints, jobs targeting macOS arm64 runners may experience longer queue times."
LOST_RUNNER = (
    "The hosted runner lost communication with the server. Anything in your workflow that terminates the runner "
    "process, starves it for CPU/Memory, or blocks its network access can cause this error."
)
EXIT_CODE = "Process completed with exit code 1."
GH = """
import json, sys
from pathlib import Path
state = Path(sys.argv[1])
arguments = sys.argv[2:]
if arguments[:2] == ["run", "rerun"]:
    (state / "reruns").open("a").write(" ".join(arguments[2:]) + "\\n")
    sys.exit(0)
answers = json.loads((state / "answers.json").read_text())
path = arguments[1]
if path not in answers:
    sys.exit(f"unexpected gh {arguments}")
print(json.dumps(answers[path]))
"""


def step(name: str, conclusion: str) -> dict[str, str]:
    return {"name": name, "conclusion": conclusion}


class RerunInfrastructureTest(unittest.TestCase):
    state: Path
    environment: dict[str, str]

    @override
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.state = Path(folder.name)
        bin_folder = self.state / "bin"
        bin_folder.mkdir()
        gh = bin_folder / "gh"
        gh.write_text(
            f'#!/bin/sh\nexec "{sys.executable}" -I -c \'{GH}\' "{self.state}" "$@"\n'
        )
        gh.chmod(0o755)
        self.environment = os.environ | {
            "PATH": f"{bin_folder}:/usr/bin:/bin",
            "GITHUB_REPOSITORY": "tylerlaprade/dotfiles",
        }

    def answer(
        self,
        attempt: int,
        jobs: list[dict[str, object]],
        annotations: dict[int, list[str]],
    ) -> None:
        answers: dict[str, object] = {
            f"repos/tylerlaprade/dotfiles/actions/runs/7/attempts/{attempt}/jobs?per_page=100": {
                "jobs": jobs
            }
        }
        for job_id, messages in annotations.items():
            answers[f"repos/tylerlaprade/dotfiles/check-runs/{job_id}/annotations"] = [
                {
                    "annotation_level": "failure" if message != CAPACITY else "notice",
                    "message": message,
                }
                for message in messages
            ]
        (self.state / "answers.json").write_text(json.dumps(answers))

    def run_it(self, attempt: int = 1) -> tuple[str, list[str]]:
        result = subprocess.run(
            [sys.executable, str(SCRIPT), "7", str(attempt)],
            env=self.environment,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        reruns = self.state / "reruns"
        return result.stdout, reruns.read_text().splitlines() if reruns.exists() else []

    def test_a_job_github_never_gave_a_runner_runs_again(self) -> None:
        self.answer(
            1,
            [
                {
                    "id": 1,
                    "name": "recall",
                    "conclusion": "success",
                    "steps": [step("Set up job", "success")],
                },
                {"id": 2, "name": "checks", "conclusion": "cancelled", "steps": []},
            ],
            {2: [NOT_ACQUIRED, CAPACITY]},
        )
        output, reruns = self.run_it()
        self.assertEqual(reruns, ["7 --failed --repo tylerlaprade/dotfiles"])
        self.assertIn("checks: GitHub never gave it a runner", output)

    def test_a_runner_that_lost_touch_mid_step_runs_again(self) -> None:
        self.answer(
            1,
            [
                {
                    "id": 3,
                    "name": "checks",
                    "conclusion": "failure",
                    "steps": [
                        step("Set up job", "success"),
                        step("Check every test in tests/", ""),
                    ],
                }
            ],
            {3: [LOST_RUNNER]},
        )
        output, reruns = self.run_it()
        self.assertEqual(reruns, ["7 --failed --repo tylerlaprade/dotfiles"])
        self.assertIn("lost touch with GitHub", output)

    def test_a_failed_download_of_tools_runs_again(self) -> None:
        self.answer(
            2,
            [
                {
                    "id": 4,
                    "name": "checks",
                    "conclusion": "failure",
                    "steps": [
                        step("Get the code", "success"),
                        step("Get the tools the scripts call", "failure"),
                        step("Check every test in tests/", "skipped"),
                    ],
                }
            ],
            {4: [EXIT_CODE]},
        )
        output, reruns = self.run_it(attempt=2)
        self.assertEqual(reruns, ["7 --failed --repo tylerlaprade/dotfiles"])
        self.assertIn("it failed in Get the tools the scripts call", output)

    def test_a_failed_check_stays_red(self) -> None:
        self.answer(
            1,
            [
                {
                    "id": 5,
                    "name": "checks",
                    "conclusion": "failure",
                    "steps": [
                        step("Get the tools the scripts call", "success"),
                        step("Check every test in tests/", "failure"),
                    ],
                }
            ],
            {5: [EXIT_CODE]},
        )
        output, reruns = self.run_it()
        self.assertEqual(reruns, [])
        self.assertIn("checks failed a check", output)

    def test_one_failed_check_keeps_the_whole_run_red(self) -> None:
        self.answer(
            1,
            [
                {
                    "id": 6,
                    "name": "setup (agent)",
                    "conclusion": "cancelled",
                    "steps": [],
                },
                {
                    "id": 8,
                    "name": "setup (personal)",
                    "conclusion": "failure",
                    "steps": [
                        step("Check install.sh on a fresh Mac, offline", "failure")
                    ],
                },
            ],
            {6: [NOT_ACQUIRED], 8: [EXIT_CODE]},
        )
        _, reruns = self.run_it()
        self.assertEqual(reruns, [])

    def test_a_job_that_ran_out_of_time_stays_red(self) -> None:
        self.answer(
            1,
            [
                {
                    "id": 9,
                    "name": "checks",
                    "conclusion": "cancelled",
                    "steps": [step("Check every test in tests/", "cancelled")],
                }
            ],
            {9: ["The job has exceeded the maximum execution time of 60m0s"]},
        )
        _, reruns = self.run_it()
        self.assertEqual(reruns, [])

    def test_the_last_attempt_stays_red_even_for_a_missing_runner(self) -> None:
        self.answer(
            3,
            [{"id": 10, "name": "checks", "conclusion": "cancelled", "steps": []}],
            {10: [NOT_ACQUIRED]},
        )
        output, reruns = self.run_it(attempt=3)
        self.assertEqual(reruns, [])
        self.assertIn("its last, so it stays red", output)


if __name__ == "__main__":
    unittest.main()
