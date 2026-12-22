#!/opt/homebrew/bin/python3
"""Usage: cancel-superseded.py WORKFLOW_FILE BRANCH SHA

Cancels the runs of a workflow in $GITHUB_REPOSITORY on BRANCH that a run for SHA replaces: those with no job started and
no job failed, because every job is still waiting for a runner or has passed. A run with a job running or failed is
left alone, so a failure is never cancelled away and no running job is cut short. So is a run with only its last job,
rerun, still waiting: its checks have all finished, and GitHub lists that job only then. The run for SHA itself is left
alone.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from typing import cast

WAITING = {"queued", "waiting", "pending"}
PASSED = {"success", "skipped"}
LAST_JOB = "rerun"
USAGE_ERROR = 2
ARGUMENTS = ("WORKFLOW_FILE", "BRANCH", "SHA")
STATUSES = ("queued", "in_progress", "waiting", "pending")

type JSON = dict[str, object]


def github(path: str) -> JSON:
    answer = subprocess.run(
        ["gh", "api", path], capture_output=True, text=True, check=True
    )
    return cast("JSON", json.loads(answer.stdout))


def untouched(jobs: list[JSON]) -> bool:
    waiting = [job for job in jobs if job.get("status") in WAITING]
    others = [job for job in jobs if job.get("status") not in WAITING]
    return any(job.get("name") != LAST_JOB for job in waiting) and all(
        job.get("status") == "completed" and job.get("conclusion") in PASSED
        for job in others
    )


def main() -> int:
    if len(sys.argv[1:]) != len(ARGUMENTS):
        print(__doc__, file=sys.stderr)
        return USAGE_ERROR
    workflow, branch, sha = sys.argv[1:]
    repo = os.environ["GITHUB_REPOSITORY"]
    for status in STATUSES:
        runs = cast(
            "list[JSON]",
            github(
                f"repos/{repo}/actions/workflows/{workflow}/runs?branch={branch}&status={status}&per_page=100"
            )["workflow_runs"],
        )
        for run in runs:
            if str(run.get("display_title")).endswith(sha):
                continue
            jobs = cast(
                "list[JSON]",
                github(f"repos/{repo}/actions/runs/{run.get('id')}/jobs?per_page=100")[
                    "jobs"
                ],
            )
            if untouched(jobs):
                print(f"Run {run.get('id')} ({run.get('display_title')}) is replaced.")
                _ = subprocess.run(
                    ["gh", "run", "cancel", str(run.get("id")), "--repo", repo],
                    check=True,
                )
    return 0


if __name__ == "__main__":
    sys.exit(main())
