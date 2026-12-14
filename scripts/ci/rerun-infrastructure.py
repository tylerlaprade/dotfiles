#!/opt/homebrew/bin/python3
"""Usage: rerun-infrastructure.py RUN_ID ATTEMPT

Reruns the failed jobs of a failed workflow run in $GITHUB_REPOSITORY when every one of them failed outside the checks:
GitHub never gave the job a runner, its runner lost touch with GitHub, or it failed setting up or in a step that only
gets code or tools, whose name starts with "Get ". Such a failure says nothing about the code, so a run stays red only
when a check failed. A run on its last attempt stays as it is.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from typing import cast

LAST_ATTEMPT = 3
PASSED = {"success", "skipped", "neutral"}
NOT_ACQUIRED = "The job was not acquired by Runner of type hosted"
LOST_RUNNER = "The hosted runner lost communication with the server."
SET_UP = "Set up job"
GETS_TOOLS = "Get "
USAGE_ERROR = 2
ARGUMENTS = ("RUN_ID", "ATTEMPT")

type JSON = dict[str, object]


def github(path: str) -> JSON:
    answer = subprocess.run(
        ["gh", "api", path], capture_output=True, text=True, check=True
    )
    return cast("JSON", json.loads(answer.stdout))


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
        return "GitHub never gave it a runner"
    if any(message.startswith(LOST_RUNNER) for message in annotations):
        return "its runner lost touch with GitHub"
    if len(failed) > 0:
        return "it failed in " + ", ".join(failed)
    return None


def main() -> int:
    if len(sys.argv[1:]) != len(ARGUMENTS):
        print(__doc__, file=sys.stderr)
        return USAGE_ERROR
    run_id, attempt = sys.argv[1], int(sys.argv[2])
    repo = os.environ["GITHUB_REPOSITORY"]
    jobs = cast(
        "list[JSON]",
        github(
            f"repos/{repo}/actions/runs/{run_id}/attempts/{attempt}/jobs?per_page=100"
        )["jobs"],
    )
    unpassed = [job for job in jobs if job.get("conclusion") not in PASSED]
    if len(unpassed) == 0:
        print(f"Attempt {attempt} of run {run_id} has no failed job.")
        return 0
    reasons: list[str] = []
    for job in unpassed:
        reason = infrastructure_failure(job, failure_annotations(repo, job.get("id")))
        if reason is None:
            print(f"{job.get('name')} failed a check, so run {run_id} stays red.")
            return 0
        reasons.append(f"{job.get('name')}: {reason}")
    print("\n".join(reasons))
    if attempt >= LAST_ATTEMPT:
        print(f"Run {run_id} is on attempt {attempt}, its last, so it stays red.")
        return 0
    print(
        f"None of this is the code's doing, so run {run_id} runs its failed jobs again."
    )
    _ = subprocess.run(
        ["gh", "run", "rerun", run_id, "--failed", "--repo", repo], check=True
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
