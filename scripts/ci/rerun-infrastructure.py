#!/opt/homebrew/bin/python3
"""Usage: rerun-infrastructure.py RUN_ID ATTEMPT

Reruns the failed jobs of a failed workflow run in $GITHUB_REPOSITORY when every one of them failed outside the checks:
GitHub never gave the job a runner, its runner lost touch with GitHub, or it failed setting up or in a step that only
gets code or tools, whose name starts with "Get ". Such a failure says nothing about the code, so a run stays red only
when a check failed. It first waits for that attempt to finish, since the run starts this itself from its last job and
GitHub reruns only a finished run. A run on its last attempt stays as it is, and so does one that was cancelled or that
someone already reran, and an Offline Mac run with a newer one on its branch, which checks its commit too: a retry would
take the place in line of the newest. A run whose jobs only lacked a runner gets more attempts than one whose jobs had a runner.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from typing import cast

LAST_ATTEMPT = 3
LAST_ATTEMPT_WITHOUT_RUNNER = 8
POLL_SECONDS = 2
NO_RUNNER = "GitHub never gave it a runner"
PASSED = {"success", "skipped", "neutral"}
NOT_ACQUIRED = "The job was not acquired by Runner of type hosted"
LOST_RUNNER = "The hosted runner lost communication with the server."
SET_UP = "Set up job"
GETS_TOOLS = "Get "
ONE_IN_LINE = ".github/workflows/offline-mac.yml"
USAGE_ERROR = 2
ARGUMENTS = ("RUN_ID", "ATTEMPT")

type JSON = dict[str, object]


def github(path: str) -> JSON:
    answer = subprocess.run(
        ["gh", "api", path], capture_output=True, text=True, check=True
    )
    return cast("JSON", json.loads(answer.stdout))


def finished_run(repo: str, run_id: str, attempt: int) -> JSON:
    while True:
        run = github(f"repos/{repo}/actions/runs/{run_id}")
        if run["run_attempt"] != attempt or run["status"] == "completed":
            return run
        time.sleep(POLL_SECONDS)


def failure_annotations(repo: str, job_id: object) -> list[str]:
    answer = subprocess.run(
        ["gh", "api", f"repos/{repo}/check-runs/{job_id}/annotations"],
        capture_output=True,
        text=True,
        check=True,
    )
    annotations = cast("list[JSON]", json.loads(answer.stdout))
    return [
        str(annotation.get("message"))
        for annotation in annotations
        if annotation.get("annotation_level") == "failure"
    ]


def infrastructure_failure(job: JSON, annotations: list[str]) -> str | None:
    steps = cast("list[JSON]", job.get("steps", []))
    failed = [
        str(step.get("name")) for step in steps if step.get("conclusion") == "failure"
    ]
    if any(name != SET_UP and not name.startswith(GETS_TOOLS) for name in failed):
        return None
    if any(message.startswith(NOT_ACQUIRED) for message in annotations):
        return NO_RUNNER
    if any(message.startswith(LOST_RUNNER) for message in annotations):
        return "its runner lost touch with GitHub"
    if len(failed) > 0:
        return "it failed in " + ", ".join(failed)
    return None


def newer_run(repo: str, run: JSON) -> JSON | None:
    if run.get("path") != ONE_IN_LINE:
        return None
    runs = github(
        f"repos/{repo}/actions/workflows/{run['workflow_id']}/runs?branch={run['head_branch']}&per_page=20"
    )["workflow_runs"]
    return next(
        (
            other
            for other in cast("list[JSON]", runs)
            if cast("int", other["run_number"]) > cast("int", run["run_number"])
            and other["conclusion"] != "cancelled"
        ),
        None,
    )


def another_try(
    repo: str, run: JSON, run_id: str, attempt: int, reasons: set[str]
) -> tuple[str, bool]:
    last_attempt = (
        LAST_ATTEMPT_WITHOUT_RUNNER if reasons == {NO_RUNNER} else LAST_ATTEMPT
    )
    if attempt >= last_attempt:
        return (
            f"Run {run_id} is on attempt {attempt}, its last, so it stays red.",
            False,
        )
    newer = newer_run(repo, run)
    if newer is not None:
        return (
            f"Run {newer['id']} checks a newer commit, so run {run_id} gives way to it.",
            False,
        )
    return (
        f"None of this is the code's doing, so run {run_id} runs its failed jobs again.",
        True,
    )


def verdict(repo: str, run_id: str, attempt: int) -> tuple[str, bool]:
    run = finished_run(repo, run_id, attempt)
    if run["run_attempt"] != attempt:
        return f"Run {run_id} is already on attempt {run['run_attempt']}.", False
    if run["conclusion"] != "failure":
        return f"Run {run_id} ended {run['conclusion']}, so it stays as it is.", False
    jobs = cast(
        "list[JSON]",
        github(
            f"repos/{repo}/actions/runs/{run_id}/attempts/{attempt}/jobs?per_page=100"
        )["jobs"],
    )
    unpassed = [job for job in jobs if job.get("conclusion") not in PASSED]
    if len(unpassed) == 0:
        return f"Attempt {attempt} of run {run_id} has no failed job.", False
    reasons: list[str] = []
    for job in unpassed:
        reason = infrastructure_failure(job, failure_annotations(repo, job.get("id")))
        if reason is None:
            return (
                f"{job.get('name')} failed a check, so run {run_id} stays red.",
                False,
            )
        print(f"{job.get('name')}: {reason}")
        reasons.append(reason)
    return another_try(repo, run, run_id, attempt, set(reasons))


def main() -> int:
    if len(sys.argv[1:]) != len(ARGUMENTS):
        print(__doc__, file=sys.stderr)
        return USAGE_ERROR
    run_id, attempt = sys.argv[1], int(sys.argv[2])
    repo = os.environ["GITHUB_REPOSITORY"]
    outcome, reruns = verdict(repo, run_id, attempt)
    print(outcome)
    if reruns:
        _ = subprocess.run(
            ["gh", "run", "rerun", run_id, "--failed", "--repo", repo], check=True
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
