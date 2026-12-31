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
commit on its own branch that contains COMMIT. Another branch's run of the same workflow may check something else. A cancelled run that no newer run covers counts as a failure, because nothing checked that
commit.

A run that failed only because GitHub never gave its jobs a machine checked nothing, so it is no failure. Neither is a
canceled run in which a job never got a machine, unless another of its jobs failed or ran out of time, which makes it one. No retry is sure
to follow a canceled run, so the wait doesn't go on for one. It gives way
to a newer run the same way. With none, its retry is still to come, so the wait goes on, or for a run that needs a Mac,
ends without it and says so.

A run whose workflow has the word Mac in its name can wait an hour for one of GitHub's Macs, and an agent's own Mac ran
the tests that cover the change before the push. So the wait ends without such a run and names it. If it later fails,
the stuck scan tells the lead whose push it checked. One that has already failed fails the wait. With --mac, the wait
includes those runs, for a change to the setup itself. When the only runs that check COMMIT are Mac runs and one was
started on COMMIT itself, as by hand on a branch no push workflow covers, the wait is for those.

The newest 100 runs of a busy repo can leave out some of COMMIT's own, so the wait also reads the runs GitHub started for
COMMIT, and for the newer commit that covers it.

A push run's step whose name begins with Start and a workflow's name ending in "of a commit", such as Start Checks of a
commit, starts that workflow's run, which GitHub can list a moment later. So once such a step has run, the wait does not
end until that run is listed.

Each read of the runs sends the tag of the last answer, and GitHub counts no request whose answer has not changed
against the hourly limit every session and the agent ledger share. When that limit is spent, the wait says when it
resets, sleeps until then, and does not count that time toward the timeout. Any other GitHub read that fails is said on
stderr with gh's own message and tried again at the next interval. The third failure in a row ends the wait.

A COMMIT whose files hold no workflow gets no run, so it exits 0 at once and says so. One whose workflows all start only
on a schedule or by hand gets none from its push either, so when no run covers it yet, it exits 0 and says that.

It exits 1 when a run did not succeed, and 2 when it is misused, when GitHub can't be read, when no run covers the
commit within the timeout, or when a run is still going at the timeout.

Codex never tells a session that its background job ended once the turn that started it is over. So when CODEX_THREAD_ID
names a thread that Codex's server calls idle as the wait ends, ci-wait sends that thread what it printed, once, with
agent-send. While a turn runs, that turn sees the output itself and nothing is sent. A send that fails changes neither
the output nor the exit status.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import cast, final

NOT_SUCCESS = 1
UNFINISHED = 2
PASSING = {"success", "neutral", "skipped"}
CANCELLED = "cancelled"
FAILURE = "failure"
NO_MACHINE = "got no machine"
CANCELED_WITHOUT_ONE = "was canceled because it got no machine"
NEVER_STARTED = (
    "The job was not acquired by Runner of type hosted",
    "The job has exceeded the maximum execution time while awaiting a runner",
)
TIMED_OUT = "The job has exceeded the maximum execution time of "
RUNS = "repos/{owner}/{repo}/actions/runs"
CHECK_RUNS = "repos/{owner}/{repo}/check-runs"
WORKFLOWS = "repos/{owner}/{repo}/actions/workflows?per_page=100"
LISTED = f"{RUNS}?per_page=100&exclude_pull_requests=true"
NOT_MODIFIED = 304
OVER_THE_LIMIT = {403, 429}
RESET_MARGIN_SECONDS = 1.0
STARTS = re.compile(r"Start (.+? of a commit)\b")
READ_ATTEMPTS = 3
NEEDS_A_MAC = re.compile(r"\bMac\b")
FULL_SHA = re.compile(r"[0-9a-f]{40}")
NEVER_FROM_A_PUSH = {
    "repository_dispatch",
    "schedule",
    "workflow_call",
    "workflow_dispatch",
}
EVENTS_OF_A_WORKFLOW = """
require "json"
workflow = YAML.load($stdin.read)
events = workflow.is_a?(Hash) ? workflow["on"] || workflow[true] : nil
puts JSON.dump(events.is_a?(Hash) ? events.keys : Array(events))
"""
DEFAULT_TIMEOUT_SECONDS = 900.0
DEFAULT_INTERVAL_SECONDS = 5.0

CODEX_SEND = Path.home() / ".local/share/agents/current/bossman/bin/codex-send"
TELL_SECONDS = 60
SAID: list[str] = []

type JSON = dict[str, object]


class Options(argparse.Namespace):
    commit: str | None = None
    mac: bool = False
    timeout: float = DEFAULT_TIMEOUT_SECONDS
    interval: float = DEFAULT_INTERVAL_SECONDS


class UnreadableError(Exception):
    pass


@final
class LimitError(Exception):
    def __init__(self, resets_at: float) -> None:
        super().__init__()
        self.resets_at = resets_at


@dataclass(frozen=True)
class Answer:
    status: int
    headers: dict[str, str]
    body: str


def answer_in(said: str) -> Answer | None:
    head, _, body = said.replace("\r\n", "\n").partition("\n\n")
    first, *lines = head.split("\n")
    status = re.match(r"HTTP/\S+ (\d+)", first)
    if status is None:
        return None
    headers = {
        name.lower(): value.strip()
        for name, _, value in (line.partition(":") for line in lines)
    }
    return Answer(int(status[1]), headers, body)


def limit_reset(answer: Answer) -> float | None:
    if answer.status not in OVER_THE_LIMIT:
        return None
    if "retry-after" in answer.headers:
        return time.time() + float(answer.headers["retry-after"])
    if answer.headers.get("x-ratelimit-remaining") == "0":
        return float(answer.headers["x-ratelimit-reset"])
    return None


def read(path: str, tag: str | None = None) -> Answer:
    condition = [] if tag is None else ["--header", f"If-None-Match: {tag}"]
    done = subprocess.run(
        ["gh", "api", "--include", *condition, path],
        capture_output=True,
        text=True,
        check=False,
    )
    answer = answer_in(done.stdout)
    if answer is not None:
        if answer.status == NOT_MODIFIED:
            return answer
        resets_at = limit_reset(answer)
        if resets_at is not None:
            raise LimitError(resets_at)
    if done.returncode != 0 or answer is None:
        said = done.stderr.strip()
        raise UnreadableError(said if said != "" else f"exit {done.returncode}")
    return answer


@dataclass
class GitHub:
    tags: dict[str, str | None] = field(default_factory=dict)
    runs: dict[str, list[JSON]] = field(default_factory=dict)
    workflows: dict[object, object] = field(default_factory=dict)
    started: dict[object, list[str]] = field(default_factory=dict)
    judgments: dict[tuple[object, object], str] = field(default_factory=dict)

    def runs_at(self, path: str) -> list[JSON]:
        answer = read(path, self.tags.get(path))
        if answer.status != NOT_MODIFIED:
            runs = cast("list[JSON]", json.loads(answer.body)["workflow_runs"])
            self.runs[path] = [run | {"name": self.workflow_of(run)} for run in runs]
            self.tags[path] = answer.headers.get("etag")
        return self.runs[path]

    def listed_runs(self, *commits: str) -> list[JSON]:
        listed = list(self.runs_at(LISTED))
        for commit in commits:
            known = {run.get("id") for run in listed}
            listed += [
                run
                for run in self.runs_at(f"{LISTED}&head_sha={commit}")
                if run.get("id") not in known
            ]
        return listed

    def workflow_of(self, run: JSON) -> object:
        number = run.get("workflow_id")
        if number not in self.workflows:
            named = cast("list[JSON]", json.loads(read(WORKFLOWS).body)["workflows"])
            self.workflows |= {each.get("id"): each.get("name") for each in named}
        return self.workflows.setdefault(number, run.get("name"))

    def jobs_of(self, run: JSON) -> list[JSON]:
        answer = read(f"{RUNS}/{run.get('id')}/jobs?per_page=100")
        return cast("list[JSON]", json.loads(answer.body)["jobs"])

    def was_told(self, job: JSON, words: str | tuple[str, ...]) -> bool:
        answer = read(f"{CHECK_RUNS}/{job.get('id')}/annotations")
        return any(
            str(note.get("message")).startswith(words)
            for note in cast("list[JSON]", json.loads(answer.body))
        )

    def never_got_a_machine(self, job: JSON) -> bool:
        return self.was_told(job, NEVER_STARTED)

    def failed(self, job: JSON) -> bool:
        return job.get("conclusion") != CANCELLED or self.was_told(job, TIMED_OUT)

    def judged(self, run: JSON) -> JSON:
        conclusion = run.get("conclusion")
        if conclusion not in {FAILURE, CANCELLED}:
            return run
        attempt = run.get("id"), run.get("run_attempt")
        if attempt not in self.judgments:
            unpassed = [
                job for job in self.jobs_of(run) if job.get("conclusion") not in PASSING
            ]
            self.judgments[attempt] = (
                self.judge_canceled(unpassed)
                if conclusion == CANCELLED
                else self.judge_failed(unpassed)
            )
        return run | {"conclusion": self.judgments[attempt]}

    def judge_failed(self, unpassed: list[JSON]) -> str:
        without_machine = len(unpassed) > 0 and all(
            map(self.never_got_a_machine, unpassed)
        )
        return NO_MACHINE if without_machine else FAILURE

    def judge_canceled(self, unpassed: list[JSON]) -> str:
        had_one = [job for job in unpassed if not self.never_got_a_machine(job)]
        if len(had_one) == len(unpassed):
            return CANCELLED
        return FAILURE if any(map(self.failed, had_one)) else CANCELED_WITHOUT_ONE

    def workflows_started_by(self, run: JSON) -> list[str]:
        number = run.get("id")
        if number not in self.started:
            jobs = self.jobs_of(run)
            self.started[number] = [
                started[1]
                for job in jobs
                for step in cast("list[JSON]", job.get("steps", []))
                if step.get("conclusion") == "success"
                and (started := STARTS.match(str(step.get("name")))) is not None
            ]
        return self.started[number]


def checked_by(run: JSON) -> str:
    named = re.search(rf"\b{FULL_SHA.pattern}\b", str(run.get("display_title")))
    return str(run.get("head_sha")) if named is None else named[0]


def started_on(run: JSON, commit: str) -> bool:
    title = str(run.get("display_title"))
    return run.get("head_sha") == commit and FULL_SHA.search(title) is None


def contains(newer: str, commit: str) -> bool:
    return (
        subprocess.run(
            ["git", "merge-base", "--is-ancestor", commit, newer],
            capture_output=True,
            check=False,
        ).returncode
        == 0
    )


def checked_nothing(run: JSON) -> bool:
    return run.get("status") == "completed" and run.get("conclusion") in {
        CANCELLED,
        NO_MACHINE,
        CANCELED_WITHOUT_ONE,
    }


def replacing(github: GitHub, run: JSON, newer: list[JSON]) -> list[JSON]:
    same_workflow = next(
        (
            other
            for other in map(github.judged, newer)
            if other.get("name") == run.get("name") and not checked_nothing(other)
        ),
        None,
    )
    if same_workflow is not None:
        return [same_workflow]
    unfinished = [other for other in newer if other.get("status") != "completed"]
    return unfinished if len(unfinished) > 0 else [run]


def covering(github: GitHub, commit: str, runs: list[JSON]) -> tuple[str, list[JSON]]:
    oldest_first = list(reversed(runs))
    checked = list(dict.fromkeys(map(checked_by, oldest_first)))
    covered = (
        commit
        if commit in checked
        else next((newer for newer in checked if contains(newer, commit)), commit)
    )
    own = [github.judged(run) for run in oldest_first if checked_by(run) == covered]
    if not any(map(checked_nothing, own)):
        return covered, own
    containing = {
        newer for newer in checked if newer != covered and contains(newer, covered)
    }
    newer_runs = [run for run in oldest_first if checked_by(run) in containing]
    decided: list[JSON] = []
    for run in own:
        same_branch = [
            newer
            for newer in newer_runs
            if newer.get("head_branch") == run.get("head_branch")
        ]
        for deciding in (
            replacing(github, run, same_branch) if checked_nothing(run) else [run]
        ):
            if deciding not in decided:
                decided.append(deciding)
    return covered, decided


def needs_a_mac(workflow: object) -> bool:
    return NEEDS_A_MAC.search(str(workflow)) is not None


def split_by_mac(listed: list[JSON], *, mac: bool) -> tuple[list[JSON], list[JSON]]:
    on_macs = [run for run in listed if not mac and needs_a_mac(run.get("name"))]
    return on_macs, [run for run in listed if run not in on_macs]


def started_but_unlisted(
    github: GitHub, runs: list[JSON], listed: list[JSON], *, mac: bool
) -> list[str]:
    known = {(run.get("name"), checked_by(run)) for run in listed}
    return [
        f"{workflow} of {checked_by(run)[:7]} started but not listed yet"
        for run in runs
        for workflow in github.workflows_started_by(run)
        if (mac or not needs_a_mac(workflow))
        and (workflow, checked_by(run)) not in known
    ]


def describe(run: JSON) -> str:
    conclusion = run.get("conclusion")
    outcome = (
        conclusion
        if isinstance(conclusion, str) and conclusion != ""
        else run.get("status")
    )
    return (
        f"{run.get('name')} of {checked_by(run)[:7]} {outcome}: {run.get('html_url')}"
    )


def head_of(revision: str) -> str:
    if FULL_SHA.fullmatch(revision) is not None:
        return revision
    return subprocess.run(
        ["git", "rev-parse", revision], capture_output=True, text=True, check=True
    ).stdout.strip()


def workflow_files(commit: str) -> list[str] | None:
    """The workflows in COMMIT's files, or None when this repo doesn't hold COMMIT."""
    listed = subprocess.run(
        ["git", "ls-tree", "--full-tree", "--name-only", commit, ".github/workflows/"],
        capture_output=True,
        text=True,
        check=False,
    )
    return listed.stdout.splitlines() if listed.returncode == 0 else None


def may_start_from_a_push(commit: str, workflow: str) -> bool:
    """Whether WORKFLOW names an event a push can cause. One whose events can't be read may."""
    written = subprocess.run(
        ["git", "show", f"{commit}:{workflow}"], capture_output=True, check=True
    ).stdout
    read_events = subprocess.run(
        ["/usr/bin/ruby", "-ryaml", "-e", EVENTS_OF_A_WORKFLOW],
        input=written,
        capture_output=True,
        check=False,
    )
    if read_events.returncode != 0:
        return True
    events = cast("list[str]", json.loads(read_events.stdout))
    return len(events) == 0 or not NEVER_FROM_A_PUSH.issuperset(events)


def say(line: str, *, error: bool = False) -> None:
    print(line, file=sys.stderr if error else sys.stdout, flush=True)
    SAID.append(line)


def tell_idle_codex_thread(status: int) -> None:
    thread = os.environ.get("CODEX_THREAD_ID", "")
    if thread == "":
        return
    try:
        described = subprocess.run(
            [str(CODEX_SEND), "--describe", thread],
            capture_output=True,
            text=True,
            check=True,
            timeout=TELL_SECONDS,
        )
        native = cast("dict[str, dict[str, object]]", json.loads(described.stdout))
        if native["thread"]["status"] != {"type": "idle"}:
            return
        body = "\n".join([f"ci-wait in {Path.cwd()} exited {status}.", *SAID])
        _ = subprocess.run(
            ["agent-send", "--harness", "codex", thread, body],
            capture_output=True,
            check=False,
            timeout=TELL_SECONDS,
        )
    except OSError, ValueError, KeyError, subprocess.SubprocessError:
        return


def trouble(commit: str, runs: list[str], timeout: float) -> str:
    found = "unfinished runs: " + "; ".join(runs) if len(runs) > 0 else "no run"
    return f"ci-wait: {commit[:7]} had {found} after {timeout:g} seconds"


def wait_for_the_limit(resets_at: float) -> float:
    waited = max(0.0, resets_at - time.time()) + RESET_MARGIN_SECONDS
    resets = datetime.fromtimestamp(resets_at).astimezone()
    print(
        f"ci-wait: GitHub's request limit for this account is spent, which says nothing about the commit. It resets at {resets:%-I:%M:%S %p}, and this waits until then.",
        file=sys.stderr,
        flush=True,
    )
    time.sleep(waited)
    return waited


@dataclass(frozen=True)
class Look:
    covered: str
    runs: list[JSON]
    unfinished: list[str]
    not_awaited: list[JSON]

    def is_final(self) -> bool:
        return len(self.runs) > 0 and len(self.unfinished) == 0


def look(github: GitHub, commit: str, *, mac: bool) -> Look:
    listed = github.listed_runs(commit)
    on_macs, awaited = split_by_mac(listed, mac=mac)
    covered, runs = covering(github, commit, awaited)
    if covered != commit:
        listed = github.listed_runs(commit, covered)
        on_macs, awaited = split_by_mac(listed, mac=mac)
        covered, runs = covering(github, commit, awaited)
    if any(started_on(run, commit) for run in on_macs) and not any(
        checked_by(run) == commit for run in awaited
    ):
        return look(github, commit, mac=True)
    unfinished = [
        describe(run)
        for run in runs
        if run.get("status") != "completed" or run.get("conclusion") == NO_MACHINE
    ]
    if len(unfinished) == 0:
        unfinished = started_but_unlisted(github, runs, listed, mac=mac)
    return Look(
        covered,
        runs,
        unfinished,
        [github.judged(run) for run in on_macs if checked_by(run) == covered],
    )


def final_look(commit: str, options: Options, *, push_starts_none: bool) -> Look | None:
    deadline = time.monotonic() + options.timeout
    github, covered, failures = GitHub(), commit, 0
    while True:
        try:
            seen = look(github, commit, mac=options.mac)
        except LimitError as limit:
            deadline += wait_for_the_limit(limit.resets_at)
            continue
        except UnreadableError as error:
            failures += 1
            say(f"ci-wait: gh couldn't read GitHub: {error}", error=True)
            if failures == READ_ATTEMPTS:
                return None
            time.sleep(options.interval)
            continue
        failures = 0
        if seen.covered not in {commit, covered}:
            say(
                f"No run checked {commit[:7]}, so this waits on {seen.covered[:7]}, a newer push that contains it."
            )
        covered = seen.covered
        if seen.is_final() or (push_starts_none and len(seen.runs) == 0):
            return seen
        if time.monotonic() >= deadline:
            say(trouble(covered, seen.unfinished, options.timeout), error=True)
            return None
        time.sleep(options.interval)


def main() -> int:
    parser = argparse.ArgumentParser(prog="ci-wait", usage=__doc__)
    _ = parser.add_argument("commit", nargs="?")
    _ = parser.add_argument("--mac", action="store_true")
    _ = parser.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT_SECONDS)
    _ = parser.add_argument("--interval", type=float, default=DEFAULT_INTERVAL_SECONDS)
    options = parser.parse_args(namespace=Options())
    commit = head_of("HEAD" if options.commit is None else options.commit)
    workflows = workflow_files(commit)
    if workflows == []:
        say(f"{commit[:7]} has no GitHub workflow, so no run checks it.")
        return 0
    push_starts_none = workflows is not None and not any(
        may_start_from_a_push(commit, workflow) for workflow in workflows
    )
    seen = final_look(commit, options, push_starts_none=push_starts_none)
    if seen is None:
        return UNFINISHED
    if len(seen.runs) == 0:
        say(
            f"No workflow in {commit[:7]} starts on a push, only on a schedule or by hand, and no run has checked it."
        )
    failed_already = [
        run for run in seen.not_awaited if run.get("conclusion") == FAILURE
    ]
    for run in seen.runs + failed_already:
        say(describe(run))
    for run in seen.not_awaited:
        if run.get("status") != "completed":
            say(f"Not waited for, since it needs a Mac: {describe(run)}")
        elif run.get("conclusion") in {NO_MACHINE, CANCELED_WITHOUT_ONE}:
            say(f"Not a failed check, since no Mac ran it: {describe(run)}")
    return (
        NOT_SUCCESS
        if len(failed_already) > 0
        or any(run.get("conclusion") not in PASSING for run in seen.runs)
        else 0
    )


if __name__ == "__main__":
    exit_status = main()
    tell_idle_codex_thread(exit_status)
    sys.exit(exit_status)
