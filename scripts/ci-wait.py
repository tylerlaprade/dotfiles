#!/opt/homebrew/bin/python3
"""Usage: ci-wait [--timeout SECONDS] [--interval SECONDS] [COMMIT]

Waits for every GitHub Actions run that checks COMMIT (default: this repo's HEAD) in this repo's GitHub repository to
finish, and exits 0 only when each one succeeded. A run whose title names a commit checks that commit, as dotfiles'
Checks of a commit does, whatever commit was the newest when it started; any other run checks the commit it was started
for. Dotfiles' push run, Checks, succeeds as soon as it has started that run, so watching the push run alone reports
green before any check has run. A push's runs all exist once its push run has finished, so the wait
ends when every run it found has finished.

GitHub starts one run for a push of several commits, for the newest of them, and a newer push cancels the run an older
one still has waiting. So when COMMIT has no run, or a cancelled one and none that failed, the wait moves to the
nearest newer commit that has runs and contains it, and says so. A cancelled run that no newer run covers counts as a
failure, because nothing checked that commit.

A GitHub read that fails is said on stderr with gh's own message and tried again at the next interval. The third
failure in a row ends the wait.

It exits 1 when a run did not succeed, and 2 when it is misused, when GitHub can't be read, when no run covers the
commit within the timeout, or when a run is still going at the timeout.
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
CANCELLED = "cancelled"
RUN_FIELDS = "databaseId,displayTitle,headSha,status,conclusion,workflowName,url"
RUNS_LISTED = 100
READ_ATTEMPTS = 3
FULL_SHA = re.compile(r"[0-9a-f]{40}")
DEFAULT_TIMEOUT_SECONDS = 900.0
DEFAULT_INTERVAL_SECONDS = 15.0

type JSON = dict[str, object]


class Options(argparse.Namespace):
    commit: str | None = None
    timeout: float = DEFAULT_TIMEOUT_SECONDS
    interval: float = DEFAULT_INTERVAL_SECONDS


class UnreadableError(Exception):
    pass


def gh(*arguments: str) -> str:
    done = subprocess.run(
        ["gh", *arguments], capture_output=True, text=True, check=False
    )
    if done.returncode != 0:
        said = done.stderr.strip()
        raise UnreadableError(said if said != "" else f"exit {done.returncode}")
    return done.stdout


def listed_runs() -> list[JSON]:
    repository = gh("repo", "view", "--json", "nameWithOwner", "--jq", ".nameWithOwner")
    return cast(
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


def checked_by(run: JSON) -> str:
    named = re.search(rf"\b{FULL_SHA.pattern}\b", str(run.get("displayTitle")))
    return str(run.get("headSha")) if named is None else named[0]


def contains(newer: str, commit: str) -> bool:
    return (
        subprocess.run(
            ["git", "merge-base", "--is-ancestor", commit, newer],
            capture_output=True,
            check=False,
        ).returncode
        == 0
    )


def replaced(runs: list[JSON]) -> bool:
    conclusions = {
        run.get("conclusion") for run in runs if run.get("status") == "completed"
    }
    return len(runs) == 0 or (
        CANCELLED in conclusions and conclusions <= PASSING | {CANCELLED}
    )


def covering(commit: str, runs: list[JSON]) -> tuple[str, list[JSON]]:
    checking: dict[str, list[JSON]] = {}
    for run in reversed(runs):
        checking.setdefault(checked_by(run), []).append(run)
    own = checking.pop(commit, [])
    covered, covered_runs = commit, own
    for newer, newer_runs in checking.items():
        if not replaced(covered_runs):
            break
        if contains(newer, covered):
            covered, covered_runs = newer, newer_runs
    return covered, covered_runs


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
    covered, failures = commit, 0
    while True:
        try:
            listed = listed_runs()
        except UnreadableError as error:
            failures += 1
            print(f"ci-wait: gh couldn't read GitHub: {error}", file=sys.stderr)
            if failures == READ_ATTEMPTS:
                return UNFINISHED
            time.sleep(options.interval)
            continue
        failures = 0
        now_covered, runs = covering(commit, listed)
        if now_covered not in {commit, covered}:
            print(
                f"No run checked {commit[:7]}, so this waits on {now_covered[:7]}, a newer push that contains it."
            )
        covered = now_covered
        if len(runs) > 0 and all(run.get("status") == "completed" for run in runs):
            break
        if time.monotonic() >= deadline:
            print(trouble(covered, runs, options.timeout), file=sys.stderr)
            return UNFINISHED
        time.sleep(options.interval)
    for run in runs:
        print(describe(run))
    return (
        NOT_SUCCESS if any(run.get("conclusion") not in PASSING for run in runs) else 0
    )


if __name__ == "__main__":
    sys.exit(main())
