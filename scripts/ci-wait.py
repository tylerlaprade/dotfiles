#!/opt/homebrew/bin/python3
"""Usage: ci-wait [--mac] [--timeout SECONDS] [--interval SECONDS] [COMMIT]

Waits for the GitHub Actions runs that check COMMIT (default: this repo's HEAD) in this repo's GitHub repository to
finish, and exits 0 only when each one succeeded. A run whose title names a commit checks that commit, as dotfiles'
Checks of a commit does, whatever commit was the newest when it started; any other run checks the commit it was started
for. Dotfiles' push run, Checks, succeeds even when a check in it failed, and starts Checks of a commit to fail in its
place, so watching the push run alone reports green. A push's runs all exist once its push run has finished, so the wait
ends when every run it found has finished.

GitHub starts one run for a push of several commits, for the newest of them, so when COMMIT has no run, the wait moves
to the nearest newer commit that has runs and contains it, and says so. A newer push that needs the same workflow
cancels the older push's run still waiting, so a cancelled run gives way to that workflow's run of the nearest newer
commit that contains COMMIT. A cancelled run that no newer run covers counts as a failure, because nothing checked that
commit.

A run whose workflow has the word Mac in its name can wait an hour for one of GitHub's Macs, and an agent's own Mac ran
the tests that cover the change before the push. So the wait ends without such a run and names it. If it later fails,
the stuck scan tells the lead whose push it checked. One that has already failed fails the wait. With --mac, the wait
includes those runs, for a change to the setup itself.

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
from functools import cache
from typing import cast

NOT_SUCCESS = 1
UNFINISHED = 2
PASSING = {"success", "neutral", "skipped"}
CANCELLED = "cancelled"
FAILURE = "failure"
RUN_FIELDS = "databaseId,displayTitle,headSha,status,conclusion,workflowName,url"
RUNS_LISTED = 100
READ_ATTEMPTS = 3
NEEDS_A_MAC = re.compile(r"\bMac\b")
FULL_SHA = re.compile(r"[0-9a-f]{40}")
DEFAULT_TIMEOUT_SECONDS = 900.0
DEFAULT_INTERVAL_SECONDS = 5.0

type JSON = dict[str, object]


class Options(argparse.Namespace):
    commit: str | None = None
    mac: bool = False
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


@cache
def repository_name() -> str:
    return gh(
        "repo", "view", "--json", "nameWithOwner", "--jq", ".nameWithOwner"
    ).strip()


def listed_runs() -> list[JSON]:
    return cast(
        "list[JSON]",
        json.loads(
            gh(
                "run",
                "list",
                "--repo",
                repository_name(),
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


def is_cancelled(run: JSON) -> bool:
    return run.get("status") == "completed" and run.get("conclusion") == CANCELLED


def replacing(run: JSON, newer: list[JSON]) -> list[JSON]:
    same_workflow = [
        other
        for other in newer
        if other.get("workflowName") == run.get("workflowName")
        and not is_cancelled(other)
    ]
    if len(same_workflow) > 0:
        return same_workflow[:1]
    unfinished = [other for other in newer if other.get("status") != "completed"]
    return unfinished if len(unfinished) > 0 else [run]


def covering(commit: str, runs: list[JSON]) -> tuple[str, list[JSON]]:
    oldest_first = list(reversed(runs))
    checked = list(dict.fromkeys(map(checked_by, oldest_first)))
    covered = (
        commit
        if commit in checked
        else next((newer for newer in checked if contains(newer, commit)), commit)
    )
    own = [run for run in oldest_first if checked_by(run) == covered]
    if not any(map(is_cancelled, own)):
        return covered, own
    containing = {
        newer for newer in checked if newer != covered and contains(newer, covered)
    }
    newer_runs = [run for run in oldest_first if checked_by(run) in containing]
    decided: list[JSON] = []
    for run in own:
        for deciding in replacing(run, newer_runs) if is_cancelled(run) else [run]:
            if deciding not in decided:
                decided.append(deciding)
    return covered, decided


def needs_a_mac(run: JSON) -> bool:
    return NEEDS_A_MAC.search(str(run.get("workflowName"))) is not None


def describe(run: JSON) -> str:
    conclusion = run.get("conclusion")
    outcome = (
        conclusion
        if isinstance(conclusion, str) and conclusion != ""
        else run.get("status")
    )
    return f"{run.get('workflowName')} of {checked_by(run)[:7]} {outcome}: {run.get('url')}"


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
    _ = parser.add_argument("--mac", action="store_true")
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
        on_macs = [] if options.mac else list(filter(needs_a_mac, listed))
        now_covered, runs = covering(
            commit, [run for run in listed if run not in on_macs]
        )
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
    not_awaited = [run for run in on_macs if checked_by(run) == covered]
    failed_already = [run for run in not_awaited if run.get("conclusion") == FAILURE]
    for run in runs + failed_already:
        print(describe(run))
    for run in not_awaited:
        if run.get("status") != "completed":
            print(f"Not waited for, since it needs a Mac: {describe(run)}")
    return (
        NOT_SUCCESS
        if len(failed_already) > 0
        or any(run.get("conclusion") not in PASSING for run in runs)
        else 0
    )


if __name__ == "__main__":
    sys.exit(main())
