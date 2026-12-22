"""Runs scripts/ci/cancel-superseded.py against a stand-in gh that answers with runs and jobs shaped like the
dispatched Offline Mac workflow's, and records which runs it cancelled."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import override

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "ci" / "cancel-superseded.py"
REPOSITORY = "tylerlaprade/dotfiles"
NEWEST = "b" * 40
NEWEST_RUN = 9
GH = """
import json, sys
from pathlib import Path
state = Path(sys.argv[1])
arguments = sys.argv[2:]
if arguments[:2] == ["run", "cancel"]:
    (state / "cancelled").open("a").write(arguments[2] + "\\n")
    sys.exit(0)
answers = json.loads((state / "answers.json").read_text())
path = arguments[1]
if path not in answers:
    sys.exit(f"unexpected gh {arguments}")
print(json.dumps(answers[path]))
"""


def job(
    status: str, conclusion: str | None = None, name: str = "scripts"
) -> dict[str, str | None]:
    return {"name": name, "status": status, "conclusion": conclusion}


class CancelSupersededTest(unittest.TestCase):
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
            "GITHUB_REPOSITORY": REPOSITORY,
        }

    def cancelled_given(
        self, runs: dict[int, list[dict[str, str | None]]]
    ) -> list[str]:
        base = f"repos/{REPOSITORY}/actions"
        answers: dict[str, object] = {
            f"{base}/workflows/offline-mac.yml/runs?branch=master&status={status}&per_page=100": {
                "workflow_runs": []
            }
            for status in ("queued", "waiting", "pending")
        }
        answers[
            f"{base}/workflows/offline-mac.yml/runs?branch=master&status=in_progress&per_page=100"
        ] = {
            "workflow_runs": [
                {
                    "id": run_id,
                    "display_title": f"Offline Mac of a commit {NEWEST if run_id == NEWEST_RUN else 'a' * 40}",
                }
                for run_id in runs
            ]
        }
        for run_id, jobs in runs.items():
            answers[f"{base}/runs/{run_id}/jobs?per_page=100"] = {"jobs": jobs}
        _ = (self.state / "answers.json").write_text(json.dumps(answers))
        result = subprocess.run(
            [sys.executable, SCRIPT, "offline-mac.yml", "master", NEWEST],
            capture_output=True,
            text=True,
            env=self.environment,
            check=False,
        )
        self.assertEqual(result.stderr, "")
        self.assertEqual(result.returncode, 0)
        cancelled = self.state / "cancelled"
        return cancelled.read_text().split() if cancelled.exists() else []

    def test_a_run_waiting_for_runners_is_replaced(self) -> None:
        runs = {
            1: [
                job("completed", "skipped"),
                job("completed", "success"),
                job("queued"),
            ]
        }
        self.assertEqual(self.cancelled_given(runs), ["1"])

    def test_a_run_with_a_job_running_is_left_alone(self) -> None:
        runs = {1: [job("completed", "success"), job("in_progress"), job("queued")]}
        self.assertEqual(self.cancelled_given(runs), [])

    def test_a_run_with_a_failed_job_is_left_alone_so_the_failure_is_heard(
        self,
    ) -> None:
        runs = {1: [job("completed", "failure"), job("queued")]}
        self.assertEqual(self.cancelled_given(runs), [])

    def test_a_run_whose_checks_all_finished_is_left_to_end_green(self) -> None:
        runs = {
            1: [
                job("completed", "success"),
                job("completed", "success"),
                job("queued", name="rerun"),
            ]
        }
        self.assertEqual(self.cancelled_given(runs), [])

    def test_the_run_for_the_new_commit_is_left_alone(self) -> None:
        runs = {NEWEST_RUN: [job("queued"), job("queued")]}
        self.assertEqual(self.cancelled_given(runs), [])


if __name__ == "__main__":
    unittest.main()
