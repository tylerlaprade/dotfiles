#!/opt/homebrew/bin/python3
"""Usage: daily-mac-result.py REPOSITORY WORKFLOW

Exits 1 when the newest finished run of a repository's daily Mac checks did not pass, saying on stderr which jobs failed and what
GitHub says of each, or when none started in the last 36 hours has finished, saying since when. The agent Mac's daily
sync runs it, so either reaches the agent ledger once. The words name no run and no count, since the sync files
different words again. A run GitHub gave no Mac ends as a failed run that quotes GitHub saying so.
"""

from __future__ import annotations

import json
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from typing import cast

USAGE_ERROR = 2
ARGUMENTS = ("REPOSITORY", "WORKFLOW")
LONGEST_WITHOUT_A_RESULT = timedelta(hours=36)
PASSED = {"success", "skipped", "neutral"}

type JSON = dict[str, object]


def github(repository: str, path: str) -> object:
    answer = subprocess.run(
        ["gh", "api", f"repos/{repository}/{path}"],
        stdout=subprocess.PIPE,
        text=True,
        check=True,
    )
    return cast("object", json.loads(answer.stdout))


def what_failed(repository: str, run: JSON) -> list[str]:
    listed = cast(
        "JSON", github(repository, f"actions/runs/{run['id']}/jobs?per_page=100")
    )
    failed = [
        job
        for job in cast("list[JSON]", listed["jobs"])
        if job["conclusion"] not in PASSED
    ]
    return [
        f"{job['name']} ended {job['conclusion']}: "
        + " / ".join(
            str(annotation["message"])
            for annotation in cast(
                "list[JSON]", github(repository, f"check-runs/{job['id']}/annotations")
            )
            if annotation["annotation_level"] == "failure"
        )
        for job in failed
    ]


def main() -> int:
    if len(sys.argv[1:]) != len(ARGUMENTS):
        print(__doc__, file=sys.stderr)
        return USAGE_ERROR
    repository, workflow = sys.argv[1:]
    checks = f"{repository.partition('/')[2]}'s daily Mac checks"
    finished = cast(
        "JSON",
        github(
            repository,
            f"actions/workflows/{workflow}/runs?branch=master&status=completed&per_page=1",
        ),
    )
    runs = cast("list[JSON]", finished["workflow_runs"])
    where = f"https://github.com/{repository}/actions/workflows/{workflow}"
    if len(runs) == 0:
        print(f"No run of {checks} has finished yet: {where}", file=sys.stderr)
        return 1
    [newest] = runs
    started = datetime.fromisoformat(str(newest["created_at"]))
    if datetime.now(UTC) - started > LONGEST_WITHOUT_A_RESULT:
        print(
            f"No run of {checks} has finished since the one of {started:%Y-%m-%d}: {where}",
            file=sys.stderr,
        )
        return 1
    if newest["conclusion"] == "success":
        return 0
    print(
        f"The newest run of {checks} did not pass:",
        *what_failed(repository, newest),
        where,
        sep="\n",
        file=sys.stderr,
    )
    return 1


if __name__ == "__main__":
    sys.exit(main())
