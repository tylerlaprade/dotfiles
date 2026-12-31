"""Runs scripts/ci-wait.py against a stand-in gh that answers each run listing from a queue of canned answers, as the
dispatched Checks workflow's runs appear."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from typing import override
from unittest import mock

from tests.lib.git_config import TEST_GIT_CONFIG

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "ci-wait.py"
COMMIT = "a" * 40
OTHER = "b" * 40
GH = """
import json, sys, time
from pathlib import Path
state = Path(sys.argv[1])
arguments = sys.argv[2:]
if arguments[:2] != ["api", "--include"]:
    sys.exit(f"unexpected gh {arguments}")
path = arguments[-1]
if path == "rate_limit":
    (state / "asked-rate-limit").touch()
    core = {"limit": 5000, "used": 0, "remaining": 5000, "reset": int(time.time()) + 3600}
    answer(200, [], {"resources": {"core": core}})
condition = arguments[3] if arguments[2] == "--header" else None
def answer(status, headers, body):
    print(f"HTTP/2.0 {status} Said", *headers, "", json.dumps(body), sep="\\r\\n")
    sys.exit(status >= 300)
if "/actions/workflows?" in path:
    names = ["Checks", "Checks of a commit", "Offline Mac of a commit"]
    answer(200, [], {"workflows": [{"id": name, "name": name} for name in names]})
if "/jobs?" in path:
    steps = json.loads((state / "steps.json").read_text())
    ended = json.loads((state / "jobs.json").read_text())
    jobs = [{"id": 5 + place, "steps": steps, "conclusion": end} for place, end in enumerate(ended)]
    answer(200, [], {"jobs": jobs})
if path.endswith("/check-runs/6/annotations"):
    answer(200, [], json.loads((state / "other_annotations.json").read_text()))
if path.endswith("/check-runs/5/annotations"):
    answer(200, [], json.loads((state / "annotations.json").read_text()))
if "&head_sha=" in path:
    sha = path.partition("&head_sha=")[2]
    crowded_out = json.loads((state / "crowded-out.json").read_text())
    answer(200, [], {"workflow_runs": [run for run in crowded_out if run["head_sha"] == sha]})
queue = json.loads((state / "listings.json").read_text())
listing = queue.pop(0) if len(queue) > 1 else queue[0]
(state / "listings.json").write_text(json.dumps(queue))
if isinstance(listing, dict):
    print("gh: API rate limit exceeded for user ID 1. (HTTP 403)", file=sys.stderr)
    answer(403, [f"{name}: {value}" for name, value in listing.items()], {"status": "403"})
if isinstance(listing, str):
    sys.exit(listing)
tag = json.dumps(str(hash(json.dumps(listing))))
with (state / "reads").open("a") as reads:
    print("unchanged" if condition == f"If-None-Match: {tag}" else "read", file=reads)
if condition == f"If-None-Match: {tag}":
    answer(304, [], None)
answer(200, [f"ETag: {tag}"], {"workflow_runs": listing})
"""
START_CHECKS = {
    "name": "Start Checks of a commit, which fails naming what failed here",
    "conclusion": "success",
}
START_MAC = {
    "name": "Start Offline Mac of a commit in place of any run behind the first in line",
    "conclusion": "success",
}


def run(
    workflow: str,
    sha: str,
    status: str,
    conclusion: str,
    title: str = "A change",
) -> dict[str, str]:
    return {
        "id": f"{workflow} {sha}",
        "display_title": title,
        "head_sha": sha,
        "status": status,
        "conclusion": conclusion,
        "name": title if COMMIT in title else workflow,
        "workflow_id": workflow,
        "html_url": f"https://github.com/tylerlaprade/dotfiles/actions/runs/{workflow}",
    }


def push_run(status: str = "completed", conclusion: str = "success") -> dict[str, str]:
    return run("Checks", COMMIT, status, conclusion)


def dispatched(status: str, conclusion: str = "", sha: str = OTHER) -> dict[str, str]:
    return run(
        "Checks of a commit", sha, status, conclusion, f"Checks of a commit {COMMIT}"
    )


def on_a_mac(status: str, conclusion: str = "") -> dict[str, str]:
    title = f"Offline Mac of a commit {COMMIT}"
    return run("Offline Mac of a commit", OTHER, status, conclusion, title)


NO_MACHINE = (
    "The job was not acquired by Runner of type hosted even after multiple attempts"
)
HUNG = "The job has exceeded the maximum execution time of 1h30m0s"
WAITED_A_DAY = "The job has exceeded the maximum execution time while awaiting a runner for 24h0m0s"

HANG_SECONDS = 120


class CiWaitTest(unittest.TestCase):
    state: Path
    environment: dict[str, str]
    annotation: str = "Process completed with exit code 1."
    crowded_out: tuple[dict[str, str], ...] = ()
    other_annotation: str = "The run was canceled by @github-actions[bot]."
    jobs: tuple[str, ...] = ("failure",)

    @override
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.state = Path(folder.name)
        bin_folder = self.state / "bin"
        bin_folder.mkdir()
        gh = bin_folder / "gh"
        gh.write_text(
            f'#!/bin/sh\nexec "{sys.executable}" -c \'{GH}\' "{self.state}" "$@"\n'
        )
        gh.chmod(0o755)
        self.environment = os.environ | {
            "PATH": f"{bin_folder}:/usr/bin:/bin",
            "PYTHONHASHSEED": "0",
        }
        _ = self.environment.pop("CODEX_THREAD_ID", None)

    def wait_given(
        self,
        listings: list[list[dict[str, str]] | dict[str, str] | str],
        timeout: str | None = None,
        commit: str = COMMIT,
        options: tuple[str, ...] = (),
        steps: tuple[dict[str, str], ...] = (),
    ) -> subprocess.CompletedProcess[str]:
        _ = (self.state / "jobs.json").write_text(json.dumps(self.jobs))
        _ = (self.state / "other_annotations.json").write_text(
            json.dumps([{"message": self.other_annotation}])
        )
        _ = (self.state / "annotations.json").write_text(
            json.dumps([{"message": self.annotation}])
        )
        _ = (self.state / "listings.json").write_text(json.dumps(listings))
        _ = (self.state / "crowded-out.json").write_text(json.dumps(self.crowded_out))
        _ = (self.state / "steps.json").write_text(json.dumps(steps))
        return subprocess.run(
            [
                sys.executable,
                "-I",
                str(SCRIPT),
                commit,
                *options,
                "--interval",
                "0",
                *(() if timeout is None else ("--timeout", timeout)),
            ],
            capture_output=True,
            text=True,
            env=self.environment,
            cwd=self.state,
            timeout=HANG_SECONDS,
            check=False,
        )

    def codex_thread(self, status: str, *, send_exit: int = 0) -> None:
        codex_send = self.state / ".local/share/agents/current/bossman/bin/codex-send"
        native = {"kind": "thread", "thread": {"status": {"type": status}}}
        codex_send.parent.mkdir(parents=True, exist_ok=True)
        for tool, script in (
            (codex_send, f"echo '{json.dumps(native)}'"),
            (
                self.state / "bin/agent-send",
                f'printf "%s\\n" "$@" >> "{self.state}/sent"; exit {send_exit}',
            ),
        ):
            _ = tool.write_text(f"#!/bin/sh\n{script}\n")
            tool.chmod(0o755)
        self.environment |= {"HOME": str(self.state), "CODEX_THREAD_ID": "thread-1"}

    def test_an_idle_codex_thread_is_told_the_result_once(self) -> None:
        for send_exit in (0, 1):
            with self.subTest(send_exit=send_exit):
                self.codex_thread("idle", send_exit=send_exit)
                done = self.wait_given([[push_run(conclusion="failure")]])
                self.assertEqual((done.returncode, done.stderr), (1, ""))
                sent = (self.state / "sent").read_text()
                (self.state / "sent").unlink()
                self.assertEqual(sent.count("thread-1"), 1)
                self.assertIn("exited 1.", sent)
                self.assertTrue(sent.endswith(done.stdout), sent)

    def test_a_codex_thread_whose_turn_still_runs_is_told_nothing(self) -> None:
        self.codex_thread("active")
        done = self.wait_given([[push_run()]])
        self.assertEqual((done.returncode, done.stderr), (0, ""))
        self.assertFalse((self.state / "sent").exists())

    def pushed_in_turn(self, count: int) -> list[str]:
        self.enterContext(
            mock.patch.dict(os.environ, {"GIT_CONFIG_GLOBAL": TEST_GIT_CONFIG})
        )
        self.git("init", "--quiet")
        self.git("config", "user.name", "Test")
        self.git("config", "user.email", "test@example.com")
        workflow = self.state / ".github/workflows/checks.yml"
        workflow.parent.mkdir(parents=True)
        _ = workflow.write_text("name: Checks\n")
        self.git("add", str(workflow))
        commits: list[str] = []
        for number in range(count):
            self.git("commit", "--quiet", "--allow-empty", "-m", str(number))
            commits.append(self.git("rev-parse", "HEAD"))
        return commits

    def test_a_commit_with_no_workflow_ends_the_wait_without_asking_github(
        self,
    ) -> None:
        self.pushed_in_turn(1)
        self.git("rm", "--quiet", "-r", ".github")
        self.git("commit", "--quiet", "-m", "no workflow")
        commit = self.git("rev-parse", "HEAD")
        done = self.wait_given(["gh: Not Found (HTTP 404)"], commit=commit)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("no run checks it", done.stdout)
        self.assertFalse((self.state / "reads").exists())

    def test_a_commit_whose_workflows_never_start_from_a_push_ends_the_wait_at_once(
        self,
    ) -> None:
        self.pushed_in_turn(1)
        workflow = self.state / ".github/workflows/checks.yml"
        for events, status in (
            ("on:\n  schedule:\n    - cron: '0 9 * * *'\n  workflow_dispatch:\n", 0),
            ("on: workflow_dispatch\n", 0),
            ("on: [workflow_dispatch, push]\n", 2),
            ("on:\n  push:\n    branches: [main]\n  schedule: []\n", 2),
            ("on: [unclosed\n", 2),
        ):
            with self.subTest(events=events):
                _ = workflow.write_text(f"name: Checks\n{events}")
                self.git("commit", "--quiet", "--all", "-m", "events")
                commit = self.git("rev-parse", "HEAD")
                done = self.wait_given([[]], commit=commit, timeout="0")
                self.assertEqual(done.returncode, status, done.stdout + done.stderr)
                self.assertEqual(
                    "only on a schedule or by hand" in done.stdout, status == 0
                )
                failed = self.wait_given(
                    [[run("Checks", commit, "completed", "failure")]], commit=commit
                )
                self.assertEqual(failed.returncode, 1, failed.stdout)

    def git(self, *arguments: str) -> str:
        return subprocess.run(
            ["git", "-C", str(self.state), *arguments],
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()

    def test_a_finished_push_run_alone_does_not_end_the_wait_while_its_dispatched_run_runs(
        self,
    ) -> None:
        done = self.wait_given(
            [
                [push_run(), dispatched("in_progress")],
                [push_run(), dispatched("completed", "success")],
            ]
        )
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn(f"Checks of a commit of {COMMIT[:7]} success", done.stdout)

    def test_a_run_that_checked_another_commit_counts_for_that_one_though_it_started_at_this_one(
        self,
    ) -> None:
        checked_another = run(
            "Checks of a commit",
            COMMIT,
            "completed",
            "cancelled",
            f"Checks of a commit {OTHER}",
        )
        done = self.wait_given(
            [[push_run(), dispatched("completed", "success"), checked_another]]
        )
        self.assertEqual(done.returncode, 0, done.stdout)
        self.assertNotIn("cancelled", done.stdout)

    def test_a_failed_dispatched_run_fails_the_wait_though_the_push_run_passed(
        self,
    ) -> None:
        done = self.wait_given([[push_run(), dispatched("completed", "failure")]])
        self.assertEqual(done.returncode, 1)
        self.assertIn(f"Checks of a commit of {COMMIT[:7]} failure", done.stdout)

    def test_a_run_waiting_for_a_mac_is_named_and_does_not_hold_the_wait(self) -> None:
        listing = [push_run(), dispatched("completed", "success"), on_a_mac("queued")]
        done = self.wait_given([listing])
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn(
            f"Not waited for, since it needs a Mac: Offline Mac of a commit of {COMMIT[:7]} queued",
            done.stdout,
        )
        waited = self.wait_given(
            [listing, [*listing[:2], on_a_mac("completed", "failure")]],
            options=("--mac",),
        )
        self.assertEqual(waited.returncode, 1, waited.stdout)

    def test_a_mac_run_that_already_failed_fails_the_wait(self) -> None:
        done = self.wait_given([[push_run(), on_a_mac("completed", "failure")]])
        self.assertEqual(done.returncode, 1)
        self.assertIn(f"Offline Mac of a commit of {COMMIT[:7]} failure", done.stdout)

    def test_a_mac_run_alone_is_no_answer(self) -> None:
        done = self.wait_given([[on_a_mac("completed", "success")]], timeout="0")
        self.assertEqual(done.returncode, 2)

    def test_a_mac_run_a_push_run_started_on_the_same_commit_is_no_answer_alone(
        self,
    ) -> None:
        started = on_a_mac("completed", "success") | {"head_sha": COMMIT}
        self.assertEqual(self.wait_given([[started]], timeout="0").returncode, 2)

    def test_a_newer_push_does_not_hide_the_mac_run_that_checked_the_commit(
        self,
    ) -> None:
        older, newer = self.pushed_in_turn(2)
        done = self.wait_given(
            [
                [
                    run("Checks", newer, "completed", "success"),
                    run("Translator on Mac", older, "completed", "failure"),
                ]
            ],
            commit=older,
        )
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
        self.assertIn(f"Translator on Mac of {older[:7]} failure", done.stdout)

    def test_a_mac_run_started_on_a_commit_nothing_else_checks_is_waited_for(
        self,
    ) -> None:
        for conclusion, status in (("failure", 1), ("success", 0)):
            with self.subTest(conclusion=conclusion):
                done = self.wait_given(
                    [
                        [run("Translator on Mac", COMMIT, "in_progress", "")],
                        [run("Translator on Mac", COMMIT, "completed", conclusion)],
                    ],
                    timeout="20",
                )
                self.assertEqual(done.returncode, status, done.stderr)
                self.assertIn(
                    f"Translator on Mac of {COMMIT[:7]} {conclusion}", done.stdout
                )

    def test_a_cancelled_run_is_a_failure_because_the_commit_was_not_checked(
        self,
    ) -> None:
        done = self.wait_given([[push_run(), dispatched("completed", "cancelled")]])
        self.assertEqual(done.returncode, 1)

    def test_a_commit_pushed_along_with_a_newer_one_waits_on_the_nearest_push_that_contains_it(
        self,
    ) -> None:
        first, middle, head, later = self.pushed_in_turn(4)
        done = self.wait_given(
            [
                [
                    run("Lint", later, "completed", "failure"),
                    run("Lint", head, "in_progress", ""),
                    run("Lint", first, "completed", "success"),
                ],
                [
                    run("Lint", later, "completed", "failure"),
                    run("Lint", head, "completed", "success"),
                    run("Lint", first, "completed", "success"),
                ],
            ],
            commit=middle,
        )
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual(
            done.stdout.splitlines()[0],
            f"No run checked {middle[:7]}, so this waits on {head[:7]}, a newer push that contains it.",
        )

    def test_a_run_a_newer_push_cancelled_leaves_the_verdict_to_the_newer_run(
        self,
    ) -> None:
        older, newer = self.pushed_in_turn(2)
        for conclusion, status in (("success", 0), ("failure", 1)):
            with self.subTest(conclusion=conclusion):
                done = self.wait_given(
                    [
                        [
                            run("Lint", newer, "completed", conclusion),
                            run("Lint", older, "completed", "cancelled"),
                        ]
                    ],
                    commit=older,
                )
                self.assertEqual(done.returncode, status, done.stdout + done.stderr)
                self.assertIn(newer[:7], done.stdout)
                self.assertNotIn("cancelled", done.stdout)

    def test_a_cancelled_run_never_gives_way_to_another_branchs_run(self) -> None:
        older, newer = self.pushed_in_turn(2)
        for status, conclusion in (("completed", "success"), ("in_progress", "")):
            with self.subTest(status=status):
                done = self.wait_given(
                    [
                        [
                            run("Windows", newer, status, conclusion)
                            | {"head_branch": "cw/windows-positions"},
                            run("Windows", older, "completed", "cancelled")
                            | {"head_branch": "cw/windows"},
                        ]
                    ],
                    commit=older,
                )
                self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
                self.assertIn(f"Windows of {older[:7]} cancelled", done.stdout)

    def test_a_cancelled_run_waits_on_its_own_workflow_not_on_a_push_that_skipped_it(
        self,
    ) -> None:
        older, middle, newest = self.pushed_in_turn(3)
        for conclusion, status in (("success", 0), ("failure", 1)):
            with self.subTest(conclusion=conclusion):
                done = self.wait_given(
                    [
                        [
                            run("Offline Mac", newest, "completed", conclusion),
                            run("Lint", newest, "completed", "failure"),
                            run("Lint", middle, "completed", "success"),
                            run("Offline Mac", older, "completed", "cancelled"),
                            run("Lint", older, "completed", "success"),
                        ]
                    ],
                    commit=older,
                    options=("--mac",),
                )
                self.assertEqual(done.returncode, status, done.stdout + done.stderr)
                self.assertIn(f"Offline Mac of {newest[:7]} {conclusion}", done.stdout)
                self.assertIn(f"Lint of {older[:7]} success", done.stdout)

    def test_a_cancelled_run_waits_while_the_push_that_replaces_it_starts_its_own(
        self,
    ) -> None:
        older, newer = self.pushed_in_turn(2)
        cancelled = run("Offline Mac", older, "completed", "cancelled")
        done = self.wait_given(
            [
                [run("Checks", newer, "in_progress", ""), cancelled],
                [
                    run("Offline Mac", newer, "completed", "success"),
                    run("Checks", newer, "completed", "success"),
                    cancelled,
                ],
            ],
            commit=older,
            options=("--mac",),
        )
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertIn(f"Offline Mac of {newer[:7]} success", done.stdout)

    def test_a_failed_run_stays_a_failure_though_a_newer_push_passed(self) -> None:
        older, newer = self.pushed_in_turn(2)
        done = self.wait_given(
            [
                [
                    run("Lint", newer, "completed", "success"),
                    run("Lint", older, "completed", "failure"),
                    run("Checks", older, "completed", "cancelled"),
                ]
            ],
            commit=older,
        )
        self.assertEqual(done.returncode, 1)
        self.assertIn(f"Lint of {older[:7]} failure", done.stdout)

    def test_a_newer_run_of_a_commit_without_this_one_covers_nothing(self) -> None:
        older, newer = self.pushed_in_turn(2)
        done = self.wait_given(
            [
                [
                    run("Lint", older, "completed", "success"),
                    run("Lint", newer, "completed", "cancelled"),
                ]
            ],
            commit=newer,
        )
        self.assertEqual(done.returncode, 1)

    def test_one_failed_read_is_named_and_tried_again(self) -> None:
        done = self.wait_given(["error connecting to api.github.com", [push_run()]])
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("error connecting to api.github.com", done.stderr)

    def test_three_failed_reads_in_a_row_end_the_wait_with_ghs_message(self) -> None:
        done = self.wait_given(["gh: Bad credentials (HTTP 401)"])
        self.assertEqual(done.returncode, 2)
        self.assertEqual(
            done.stderr.splitlines(),
            ["ci-wait: gh couldn't read GitHub: gh: Bad credentials (HTTP 401)"] * 3,
        )

    def test_a_run_for_another_commit_is_ignored(self) -> None:
        elsewhere = run("Checks", OTHER, "completed", "failure", "Another change")
        done = self.wait_given([[elsewhere, push_run()]])
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertNotIn("failure", done.stdout)

    def test_a_skipped_retry_is_no_pass_while_newer_runs_crowd_out_the_real_ones(
        self,
    ) -> None:
        retry = run("Retry", COMMIT, "completed", "skipped")
        for status, conclusion, exit_status in (
            ("in_progress", "", 2),
            ("completed", "failure", 1),
            ("completed", "success", 0),
        ):
            with self.subTest(status=status, conclusion=conclusion):
                self.crowded_out = (retry, run("Checks", COMMIT, status, conclusion))
                done = self.wait_given(
                    [[run("Lint", OTHER, "completed", "success"), retry]], timeout="0"
                )
                self.assertEqual(done.returncode, exit_status, done.stdout)

    def test_a_newer_push_that_covers_the_commit_is_judged_by_its_crowded_out_runs(
        self,
    ) -> None:
        older, newer = self.pushed_in_turn(2)
        self.crowded_out = (run("Checks", newer, "completed", "failure"),)
        done = self.wait_given(
            [[run("Retry", newer, "completed", "skipped")]], commit=older
        )
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)

    def test_no_run_for_the_commit_ends_unfinished_at_the_timeout(self) -> None:
        done = self.wait_given([[]], timeout="0")
        self.assertEqual(done.returncode, 2)
        self.assertIn("no run", done.stderr)

    def test_a_run_still_going_at_the_timeout_ends_unfinished(self) -> None:
        done = self.wait_given([[push_run(), dispatched("in_progress")]], timeout="0")
        self.assertEqual(done.returncode, 2)
        self.assertIn("unfinished runs", done.stderr)

    def test_a_run_the_push_run_started_is_awaited_before_github_lists_it(self) -> None:
        done = self.wait_given(
            [
                [push_run()],
                [push_run()],
                [push_run(), dispatched("queued")],
                [push_run(), dispatched("completed", "failure")],
            ],
            steps=(START_CHECKS,),
        )
        self.assertEqual(done.returncode, 1, done.stderr)
        self.assertIn(f"Checks of a commit of {COMMIT[:7]} failure", done.stdout)

    def test_a_started_run_github_never_lists_is_no_pass(self) -> None:
        done = self.wait_given([[push_run()]], timeout="0", steps=(START_CHECKS,))
        self.assertEqual(done.returncode, 2)
        self.assertIn("started but not listed yet", done.stderr)

    def test_a_skipped_start_and_a_started_mac_run_hold_nothing(self) -> None:
        skipped = START_CHECKS | {"conclusion": "skipped"}
        done = self.wait_given([[push_run()]], steps=(skipped, START_MAC))
        self.assertEqual(done.returncode, 0, done.stderr)

    def test_an_unchanged_answer_is_asked_for_by_its_tag(self) -> None:
        waiting = [push_run(), dispatched("in_progress")]
        done = self.wait_given(
            [
                waiting,
                waiting,
                waiting,
                [push_run(), dispatched("completed", "success")],
            ]
        )
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(
            (self.state / "reads").read_text().split(),
            ["read", "unchanged", "unchanged", "read"],
        )

    def test_a_spent_limit_is_waited_out_past_the_timeout_and_is_no_failure(
        self,
    ) -> None:
        spent = {
            "X-Ratelimit-Remaining": "0",
            "X-Ratelimit-Reset": str(int(time.time()) + 1),
        }
        briefly_refused = {"Retry-After": "0"}
        done = self.wait_given(
            [spent, briefly_refused, spent, spent, [push_run()]], timeout="0"
        )
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("It resets at ", done.stderr)
        self.assertNotIn("couldn't read", done.stderr)

    def test_a_refusal_is_believed_though_rate_limit_shows_a_full_quota(self) -> None:
        resets_at = int(time.time()) + 2
        refusal_of_dec_22 = {
            "X-Ratelimit-Limit": "5000",
            "X-Ratelimit-Remaining": "0",
            "X-Ratelimit-Reset": str(resets_at),
            "X-Ratelimit-Resource": "core",
            "X-Ratelimit-Used": "5000",
        }
        done = self.wait_given([refusal_of_dec_22, [push_run()]])
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertGreater(time.time(), resets_at)
        self.assertEqual(done.stderr.count("It resets at "), 1)
        self.assertFalse((self.state / "asked-rate-limit").exists())

    def test_a_refusal_that_is_not_the_limit_is_a_failed_read(self) -> None:
        done = self.wait_given([{"X-Ratelimit-Remaining": "4000"}])
        self.assertEqual(done.returncode, 2)
        self.assertIn("couldn't read GitHub", done.stderr)

    def test_a_run_no_mac_ever_took_is_not_a_failed_check(self) -> None:
        self.annotation = NO_MACHINE
        listing = [push_run(), on_a_mac("completed", "failure")]
        done = self.wait_given([listing])
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertIn(
            f"Not a failed check, since no Mac ran it: Offline Mac of a commit of {COMMIT[:7]} got no machine",
            done.stdout,
        )

    def test_a_wait_for_the_mac_goes_on_until_a_retry_gets_one(self) -> None:
        self.annotation = NO_MACHINE
        without = [push_run(), on_a_mac("completed", "failure")]
        done = self.wait_given(
            [without, without, [push_run(), on_a_mac("completed", "success")]],
            options=("--mac",),
        )
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertIn(f"Offline Mac of a commit of {COMMIT[:7]} success", done.stdout)

    def test_a_wait_for_a_mac_that_never_comes_ends_unfinished(self) -> None:
        self.annotation = NO_MACHINE
        done = self.wait_given(
            [[push_run(), on_a_mac("completed", "failure")]],
            timeout="0",
            options=("--mac",),
        )
        self.assertEqual(done.returncode, 2, done.stdout)
        self.assertIn("got no machine", done.stderr)

    def test_a_canceled_run_is_judged_by_its_jobs_when_no_mac_came(self) -> None:
        for annotation, jobs, said, status in (
            (NO_MACHINE, ("cancelled", "cancelled"), "got no machine", 0),
            (NO_MACHINE, ("failure", "cancelled"), "got no machine", 0),
            (WAITED_A_DAY, ("cancelled", "cancelled"), "got no machine", 0),
            (WAITED_A_DAY, ("cancelled", "failure"), "failure", 1),
            ("The run was canceled by @someone.", ("cancelled", "failure"), "", 0),
        ):
            with self.subTest(annotation=annotation, jobs=jobs):
                self.annotation = annotation
                self.jobs = jobs
                done = self.wait_given(
                    [[push_run(), on_a_mac("completed", "cancelled")]]
                )
                self.assertEqual(done.returncode, status, done.stdout + done.stderr)
                self.assertIn(said, done.stdout)
                self.assertEqual("Offline Mac" in done.stdout, said != "", done.stdout)

    def test_a_job_that_hung_is_a_failure_beside_one_no_mac_took(self) -> None:
        self.jobs = ("cancelled", "cancelled")
        self.other_annotation = HUNG
        for annotation in (NO_MACHINE, WAITED_A_DAY):
            with self.subTest(annotation=annotation):
                self.annotation = annotation
                done = self.wait_given(
                    [[push_run(), on_a_mac("completed", "cancelled")]]
                )
                self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
                self.assertNotIn("got no machine", done.stdout)

    def test_a_wait_for_a_canceled_run_no_mac_took_ends_at_once(self) -> None:
        self.annotation = NO_MACHINE
        self.jobs = ("cancelled", "cancelled")
        done = self.wait_given(
            [[push_run(), on_a_mac("completed", "cancelled")]], options=("--mac",)
        )
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
        self.assertIn("got no machine", done.stdout)

    def test_a_run_no_mac_took_gives_way_to_the_newer_one(self) -> None:
        self.annotation = NO_MACHINE
        older, newer = self.pushed_in_turn(2)
        done = self.wait_given(
            [
                [
                    run("Offline Mac", newer, "completed", "success"),
                    run("Offline Mac", older, "completed", "failure"),
                    run("Checks", older, "completed", "success"),
                ]
            ],
            commit=older,
            options=("--mac",),
        )
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertIn(f"Offline Mac of {newer[:7]} success", done.stdout)


if __name__ == "__main__":
    unittest.main()
