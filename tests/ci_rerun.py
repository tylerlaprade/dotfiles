"""Runs scripts/ci/rerun-infrastructure.py against a stand-in gh that answers with jobs and annotations shaped like
real failed runs of this repo's workflows, and records whether the run was rerun. Follows a failed run of each workflow
the Actions bot starts through the workflow files' own commands to that script, since GitHub starts nothing for such a
run but what it dispatches itself."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from itertools import pairwise
from pathlib import Path
from typing import cast, override

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "ci" / "rerun-infrastructure.py"
WORKFLOWS = ROOT / ".github" / "workflows"
RERUN_WORKFLOW = "rerun-runner-failures.yml"
DISPATCH = re.compile(r"gh workflow run (?P<workflow>\S+\.yml)")
EXPRESSION = re.compile(r"\$\{\{ (?P<name>[^}]+) \}\}")
COMMIT = "c" * 40
NOT_ACQUIRED = (
    "The job was not acquired by Runner of type hosted even after multiple attempts"
)
CAPACITY = "Due to capacity constraints, jobs targeting macOS arm64 runners may experience longer queue times."
LOST_RUNNER = (
    "The hosted runner lost communication with the server. Anything in your workflow that terminates the runner "
    "process, starves it for CPU/Memory, or blocks its network access can cause this error."
)
EXIT_CODE = "Process completed with exit code 1."
GH = """
import json, subprocess, sys
from pathlib import Path
state = Path(sys.argv[1])
arguments = sys.argv[2:]
if arguments[:2] == ["run", "rerun"]:
    (state / "reruns").open("a").write(" ".join(arguments[2:]) + "\\n")
    sys.exit(0)
if arguments[:2] == ["workflow", "run"]:
    (state / "dispatches").open("a").write(json.dumps(arguments[2:]) + "\\n")
    sys.exit(0)
if arguments[:2] == ["run", "view"]:
    asked = dict(zip(arguments[3::2], arguments[4::2]))
    jobs = (state / "jobs.json").read_text()
    sys.exit(subprocess.run(["jq", "-r", asked["--jq"]], input=jobs, text=True).returncode)
answers = json.loads((state / "answers.json").read_text())
path = arguments[1]
if path not in answers:
    sys.exit(f"unexpected gh {arguments}")
queue = answers[path]
print(json.dumps(queue.pop(0) if len(queue) > 1 else queue[0]))
(state / "answers.json").write_text(json.dumps(answers))
"""

type JSON = dict[str, object]


def parsed(workflow: Path) -> JSON:
    read = "console.log(JSON.stringify(Bun.YAML.parse(await Bun.file(process.argv[1]).text())))"
    answer = subprocess.run(
        ["bun", "-e", read, str(workflow)], capture_output=True, text=True, check=True
    )
    return cast("JSON", json.loads(answer.stdout))


def jobs_of(workflow: JSON) -> dict[str, JSON]:
    return cast("dict[str, JSON]", workflow["jobs"])


def commands(job: JSON) -> list[JSON]:
    return [step for step in cast("list[JSON]", job.get("steps", [])) if "run" in step]


def dispatches(step: JSON) -> list[str]:
    return DISPATCH.findall(str(step["run"]))


def filled(text: object, values: dict[str, str]) -> str:
    return EXPRESSION.sub(lambda found: values[found["name"]], str(text))


def step(name: str, conclusion: str) -> dict[str, str]:
    return {"name": name, "conclusion": conclusion}


class StandInGitHub(unittest.TestCase):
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
        (bin_folder / "python3").symlink_to(sys.executable)
        self.environment = os.environ | {
            "PATH": f"{bin_folder}:/usr/bin:/bin",
            "GITHUB_REPOSITORY": "tylerlaprade/dotfiles",
        }

    def answer(
        self,
        attempt: int,
        jobs: list[dict[str, object]],
        annotations: dict[int, list[str]],
        runs: list[tuple[int, str, str | None]] | None = None,
    ) -> None:
        finished: list[tuple[int, str, str | None]] = [
            (attempt, "completed", "failure")
        ]
        answers: dict[str, list[object]] = {
            "repos/tylerlaprade/dotfiles/actions/runs/7": [
                {"run_attempt": latest, "status": status, "conclusion": conclusion}
                for latest, status, conclusion in (finished if runs is None else runs)
            ],
            f"repos/tylerlaprade/dotfiles/actions/runs/7/attempts/{attempt}/jobs?per_page=100": [
                {"jobs": jobs}
            ],
        }
        for job_id, messages in annotations.items():
            answers[f"repos/tylerlaprade/dotfiles/check-runs/{job_id}/annotations"] = [
                [
                    {
                        "annotation_level": "failure"
                        if message != CAPACITY
                        else "notice",
                        "message": message,
                    }
                    for message in messages
                ]
            ]
        (self.state / "answers.json").write_text(json.dumps(answers))

    def run_it(self, attempt: int = 1) -> tuple[str, list[str]]:
        result = subprocess.run(
            [sys.executable, str(SCRIPT), "7", str(attempt)],
            env=self.environment,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout, self.reruns()

    def reruns(self) -> list[str]:
        reruns = self.state / "reruns"
        return reruns.read_text().splitlines() if reruns.exists() else []


class RerunInfrastructureTest(StandInGitHub):
    def test_a_job_github_never_gave_a_runner_runs_again(self) -> None:
        self.answer(
            1,
            [
                {
                    "id": 1,
                    "name": "recall",
                    "conclusion": "success",
                    "steps": [step("Set up job", "success")],
                },
                {"id": 2, "name": "checks", "conclusion": "cancelled", "steps": []},
            ],
            {2: [NOT_ACQUIRED, CAPACITY]},
        )
        output, reruns = self.run_it()
        self.assertEqual(reruns, ["7 --failed --repo tylerlaprade/dotfiles"])
        self.assertIn("checks: GitHub never gave it a runner", output)

    def test_a_runner_that_lost_touch_mid_step_runs_again(self) -> None:
        self.answer(
            1,
            [
                {
                    "id": 3,
                    "name": "checks",
                    "conclusion": "failure",
                    "steps": [
                        step("Set up job", "success"),
                        step("Check every test in tests/", ""),
                    ],
                }
            ],
            {3: [LOST_RUNNER]},
        )
        output, reruns = self.run_it()
        self.assertEqual(reruns, ["7 --failed --repo tylerlaprade/dotfiles"])
        self.assertIn("lost touch with GitHub", output)

    def test_a_failed_download_of_tools_runs_again(self) -> None:
        self.answer(
            2,
            [
                {
                    "id": 4,
                    "name": "checks",
                    "conclusion": "failure",
                    "steps": [
                        step("Get the code", "success"),
                        step("Get the tools the scripts call", "failure"),
                        step("Check every test in tests/", "skipped"),
                    ],
                }
            ],
            {4: [EXIT_CODE]},
        )
        output, reruns = self.run_it(attempt=2)
        self.assertEqual(reruns, ["7 --failed --repo tylerlaprade/dotfiles"])
        self.assertIn("it failed in Get the tools the scripts call", output)

    def test_a_failed_check_stays_red(self) -> None:
        self.answer(
            1,
            [
                {
                    "id": 5,
                    "name": "checks",
                    "conclusion": "failure",
                    "steps": [
                        step("Get the tools the scripts call", "success"),
                        step("Check every test in tests/", "failure"),
                    ],
                }
            ],
            {5: [EXIT_CODE]},
        )
        output, reruns = self.run_it()
        self.assertEqual(reruns, [])
        self.assertIn("checks failed a check", output)

    def test_one_failed_check_keeps_the_whole_run_red(self) -> None:
        self.answer(
            1,
            [
                {
                    "id": 6,
                    "name": "setup (agent)",
                    "conclusion": "cancelled",
                    "steps": [],
                },
                {
                    "id": 8,
                    "name": "setup (personal)",
                    "conclusion": "failure",
                    "steps": [
                        step("Check install.sh on a fresh Mac, offline", "failure")
                    ],
                },
            ],
            {6: [NOT_ACQUIRED], 8: [EXIT_CODE]},
        )
        _, reruns = self.run_it()
        self.assertEqual(reruns, [])

    def test_a_job_that_ran_out_of_time_stays_red(self) -> None:
        self.answer(
            1,
            [
                {
                    "id": 9,
                    "name": "checks",
                    "conclusion": "cancelled",
                    "steps": [step("Check every test in tests/", "cancelled")],
                }
            ],
            {9: ["The job has exceeded the maximum execution time of 60m0s"]},
        )
        _, reruns = self.run_it()
        self.assertEqual(reruns, [])

    def test_a_missing_runner_is_retried_through_a_shortage_that_outlasts_three_attempts(
        self,
    ) -> None:
        for attempt, rerun in ((3, True), (7, True), (8, False)):
            with self.subTest(attempt=attempt):
                (self.state / "reruns").unlink(missing_ok=True)
                self.answer(
                    attempt,
                    [
                        {
                            "id": 10,
                            "name": "checks",
                            "conclusion": "cancelled",
                            "steps": [],
                        }
                    ],
                    {10: [NOT_ACQUIRED]},
                )
                output, reruns = self.run_it(attempt)
                self.assertEqual(len(reruns), 1 if rerun else 0)
                self.assertEqual("its last, so it stays red" in output, not rerun)

    def test_a_job_that_had_a_runner_gets_three_attempts(self) -> None:
        dropped: dict[str, object] = {
            "id": 11,
            "name": "scripts",
            "conclusion": "cancelled",
            "steps": [],
        }
        no_tools: dict[str, object] = {
            "id": 12,
            "name": "checks",
            "conclusion": "failure",
            "steps": [step("Get the tools the scripts call", "failure")],
        }
        self.answer(3, [dropped, no_tools], {11: [NOT_ACQUIRED], 12: [EXIT_CODE]})
        output, reruns = self.run_it(attempt=3)
        self.assertEqual(reruns, [])
        self.assertIn("its last, so it stays red", output)

    def test_it_waits_for_the_run_that_started_it_to_finish(self) -> None:
        self.answer(
            1,
            [
                {"id": 13, "name": "checks", "conclusion": "cancelled", "steps": []},
                {"id": 14, "name": "rerun", "conclusion": "success", "steps": []},
            ],
            {13: [NOT_ACQUIRED]},
            [
                (1, "in_progress", None),
                (1, "completed", "failure"),
            ],
        )
        _, reruns = self.run_it()
        self.assertEqual(reruns, ["7 --failed --repo tylerlaprade/dotfiles"])

    def test_a_run_a_newer_commit_cancelled_stays_cancelled(self) -> None:
        self.answer(
            1,
            [{"id": 15, "name": "checks", "conclusion": "cancelled", "steps": []}],
            {15: [NOT_ACQUIRED]},
            [(1, "completed", "cancelled")],
        )
        output, reruns = self.run_it()
        self.assertEqual(reruns, [])
        self.assertIn("ended cancelled", output)

    def test_a_run_someone_already_reran_is_left_alone(self) -> None:
        self.answer(
            1,
            [{"id": 16, "name": "checks", "conclusion": "cancelled", "steps": []}],
            {16: [NOT_ACQUIRED]},
            [(2, "queued", None)],
        )
        output, reruns = self.run_it()
        self.assertEqual(reruns, [])
        self.assertIn("already on attempt 2", output)

    def offline_mac_without_a_runner(self, *others: tuple[int, str | None]) -> None:
        self.answer(
            1,
            [{"id": 18, "name": "a Mac", "conclusion": "cancelled", "steps": []}],
            {18: [NOT_ACQUIRED]},
        )
        answers = cast("JSON", json.loads((self.state / "answers.json").read_text()))
        [run] = cast(
            "list[JSON]", answers["repos/tylerlaprade/dotfiles/actions/runs/7"]
        )
        run |= {
            "path": ".github/workflows/offline-mac.yml",
            "workflow_id": 70,
            "head_branch": "master",
            "run_number": 5,
        }
        answers[
            "repos/tylerlaprade/dotfiles/actions/workflows/70/runs?branch=master&per_page=20"
        ] = [
            {
                "workflow_runs": [
                    {"id": 100 + number, "run_number": number, "conclusion": conclusion}
                    for number, conclusion in (*others, (5, "failure"), (4, "success"))
                ]
            }
        ]
        (self.state / "answers.json").write_text(json.dumps(answers))

    def test_an_offline_mac_run_gives_way_to_a_newer_one(self) -> None:
        self.offline_mac_without_a_runner((6, None))
        output, reruns = self.run_it()
        self.assertEqual(reruns, [])
        self.assertIn("Run 106 checks a newer commit", output)

    def test_the_newest_offline_mac_run_runs_again(self) -> None:
        self.offline_mac_without_a_runner((6, "cancelled"))
        _, reruns = self.run_it()
        self.assertEqual(reruns, ["7 --failed --repo tylerlaprade/dotfiles"])


class ReachedFromBotRunsTest(StandInGitHub):
    def test_a_push_and_a_run_the_bot_started_reach_the_rerun_when_github_gives_no_runner(
        self,
    ) -> None:
        workflows = {path.name: parsed(path) for path in WORKFLOWS.glob("*.yml")}
        bot_started = {
            name
            for workflow in workflows.values()
            for job in jobs_of(workflow).values()
            for command in commands(job)
            for name in dispatches(command)
        } - {RERUN_WORKFLOW}
        self.assertGreaterEqual(
            bot_started,
            {
                "checks-commit.yml",
                "daily-mac.yml",
                "mac-tests.yml",
                "offline-mac.yml",
                "upstream.yml",
            },
        )
        for name in sorted(bot_started | {"checks.yml"}):
            with self.subTest(workflow=name):
                for recorded in ("reruns", "dispatches"):
                    (self.state / recorded).unlink(missing_ok=True)
                self.follow(workflows[name], workflows[RERUN_WORKFLOW])

    def test_a_newer_push_never_takes_the_place_of_the_run_first_in_line(self) -> None:
        self.assertEqual(
            parsed(WORKFLOWS / "offline-mac.yml")["concurrency"],
            {
                "group": "offline-mac-${{ github.ref_name }}",
                "cancel-in-progress": False,
            },
        )
        for path in WORKFLOWS.glob("*.yml"):
            self.assertNotIn("run cancel", path.read_text(), path.name)

    def run_step(self, step: JSON, values: dict[str, str]) -> None:
        given = {
            key: filled(value, values)
            for key, value in cast("JSON", step.get("env", {})).items()
        }
        result = subprocess.run(
            ["/bin/bash", "-e", "-c", filled(step["run"], values)],
            cwd=ROOT,
            env=self.environment
            | {
                "GITHUB_RUN_ID": "7",
                "GITHUB_RUN_ATTEMPT": "1",
            }
            | given,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)

    def follow(self, failing: JSON, rerun: JSON) -> None:
        jobs = jobs_of(failing)
        [(last, starter)] = [
            (name, command)
            for name, job in jobs.items()
            for command in commands(job)
            if RERUN_WORKFLOW in dispatches(command)
        ]
        self.assertEqual(
            set(cast("list[str]", jobs[last]["needs"])), set(jobs) - {last}
        )
        needed = cast("list[str]", jobs[last]["needs"])
        unpassed = " || ".join(
            f"needs.{name}.outputs.status != 'success'" for name in needed
        )
        if jobs[last]["if"] != "${{ always() }}":
            self.assertEqual(jobs[last]["if"], f"${{{{ always() && {unpassed} }}}}")
            for name in needed:
                self.assertEqual(jobs[name]["outputs"], {"status": "${{ job.status }}"})
        self.assertEqual(cast("JSON", jobs[last]["permissions"])["actions"], "write")
        title = filled(failing.get("run-name", failing["name"]), {"inputs.sha": COMMIT})
        values = {
            "github.token": "token",
            "github.ref_name": "master",
            "github.sha": COMMIT,
            "inputs.sha": COMMIT,
        }
        dispatched = self.state / "dispatches"
        for conclusion, starts in (("success", 0), ("failure", 1), ("cancelled", 1)):
            dispatched.unlink(missing_ok=True)
            (self.state / "jobs.json").write_text(
                json.dumps(
                    {
                        "jobs": [
                            {"name": "lint", "conclusion": "success"},
                            {"name": "a Mac", "conclusion": conclusion},
                            {"name": last, "conclusion": ""},
                        ]
                    }
                )
            )
            self.run_step(starter, values)
            lines = dispatched.read_text().splitlines() if dispatched.exists() else []
            self.assertEqual(len(lines), starts, conclusion)
        [line] = lines
        sent = cast("list[str]", json.loads(line))
        inputs = dict(
            value.split("=", 1) for flag, value in pairwise(sent) if flag == "-f"
        )
        dispatch = cast("dict[str, JSON]", rerun["on"])["workflow_dispatch"]
        self.assertEqual(set(inputs), set(cast("JSON", dispatch["inputs"])))
        given = {f"inputs.{name}": value for name, value in inputs.items()}
        self.assertIn(title, filled(rerun["run-name"], given))
        self.answer(
            1,
            [{"id": 17, "name": "a Mac", "conclusion": "cancelled", "steps": []}],
            {17: [NOT_ACQUIRED]},
        )
        for job in jobs_of(rerun).values():
            for command in commands(job):
                self.run_step(command, given | {"github.token": "token"})
        self.assertEqual(self.reruns(), ["7 --failed --repo tylerlaprade/dotfiles"])


if __name__ == "__main__":
    unittest.main()
