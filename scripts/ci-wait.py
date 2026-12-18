#!/opt/homebrew/bin/python3
"""Usage: ci-wait [--timeout SECONDS] [--interval SECONDS] [COMMIT]

Waits for every GitHub Actions run that checks COMMIT (default: this repo's HEAD) in this repo's GitHub repository to
finish, and exits 0 only when each one succeeded. A run whose title names a commit checks that commit, as dotfiles'
Checks of a commit does, whatever commit was the newest when it started; any other run checks the commit it was started
for. Dotfiles' push run, Checks, succeeds as soon as it has started that run, so watching the push run alone reports
green before any check has run. Cancelled runs count as failures, because a commit
whose run was cancelled was not checked there. A push's runs all exist once its push run has finished, so the wait
ends when every run it found has finished. It exits 1 when a run did not succeed, and 2 when it is misused, when no
run for the commit appears within the timeout, or when a run is still going at the timeout.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import time
from typing import cast

NOT_SUCCESS = 1
UNFINISHED = 2
PASSING = {"success", "neutral", "skipped"}
RUN_FIELDS = "databaseId,displayTitle,headSha,status,conclusion,workflowName,url"
RUNS_LISTED = 100
FULL_SHA = re.compile(r"[0-9a-f]{40}")
DEFAULT_TIMEOUT_SECONDS = 900.0
DEFAULT_INTERVAL_SECONDS = 15.0

type JSON = dict[str, object]


class Options(argparse.Namespace):
    commit: str | None = None
    timeout: float = DEFAULT_TIMEOUT_SECONDS
    interval: float = DEFAULT_INTERVAL_SECONDS


def gh(*arguments: str) -> str:
    return subprocess.run(
        ["gh", *arguments], capture_output=True, text=True, check=True
    ).stdout


def checking(commit: str) -> list[JSON]:
    repository = gh("repo", "view", "--json", "nameWithOwner", "--jq", ".nameWithOwner")
    runs = cast(
        "list[JSON]",
        json.loads(
            gh(
                "run",
                "list",
                "--repo",
                repository.strip(),
                "--limit",
                str(RUNS_LISTED),
                "--json",
                RUN_FIELDS,
            )
        ),
    )
    return [run for run in runs if checked_by(run) == commit]


def checked_by(run: JSON) -> object:
    named = re.search(rf"\b{FULL_SHA.pattern}\b", str(run.get("displayTitle")))
    return run.get("headSha") if named is None else named[0]


def describe(run: JSON) -> str:
    conclusion = run.get("conclusion")
    outcome = (
        conclusion
        if isinstance(conclusion, str) and conclusion != ""
        else run.get("status")
    )
    return f"{run.get('workflowName')} {outcome}: {run.get('url')}"


def head_of(revision: str) -> str:
    if FULL_SHA.fullmatch(revision) is not None:
        return revision
    return subprocess.run(
        ["git", "rev-parse", revision], capture_output=True, text=True, check=True
    ).stdout.strip()


def trouble(commit: str, runs: list[JSON], timeout: float) -> str:
    found = (
        "unfinished runs: " + "; ".join(map(describe, runs))
        if len(runs) > 0
        else "no run"
    )
    return f"ci-wait: {commit[:7]} had {found} after {timeout:g} seconds"


def main() -> int:
    parser = argparse.ArgumentParser(prog="ci-wait", usage=__doc__)
    _ = parser.add_argument("commit", nargs="?")
    _ = parser.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT_SECONDS)
    _ = parser.add_argument("--interval", type=float, default=DEFAULT_INTERVAL_SECONDS)
    options = parser.parse_args(namespace=Options())
    commit = head_of("HEAD" if options.commit is None else options.commit)
    deadline = time.monotonic() + options.timeout
    while True:
        runs = checking(commit)
        if len(runs) > 0 and all(run.get("status") == "completed" for run in runs):
            break
        if time.monotonic() >= deadline:
            print(trouble(commit, runs, options.timeout), file=sys.stderr)
            return UNFINISHED
        time.sleep(options.interval)
    for run in runs:
        print(describe(run))
    return (
        NOT_SUCCESS if any(run.get("conclusion") not in PASSING for run in runs) else 0
    )


if __name__ == "__main__":
    sys.exit(main())
