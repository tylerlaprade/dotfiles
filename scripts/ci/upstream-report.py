#!/opt/homebrew/bin/python3
"""Usage: upstream-report.py FOUND REPORT_FOLDER

Reports what no longer sets up on a fresh Mac from today's packages, installers and downloads, from what
upstream-mac.sh found for each role under FOUND/ROLE. Each breakage is a GitHub error annotation the first time a run
finds it, naming the package or step and quoting what failed, and saying whether Checks passed on the same commit, which
tells an outside change from dotfiles' own code. A breakage the last report already had shows as a warning, and one
that cleared as a notice. The run fails only over a new breakage, so the stuck scan reports each one once. The report
goes to REPORT_FOLDER/report.json. Each run compares against the last scheduled run's report on its branch, never a
manual one's, since the stuck scan relays only scheduled runs: a manual run that finds a breakage first leaves it new
for the next scheduled run to report.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import cast

ARGUMENTS = ("FOUND", "REPORT_FOLDER")
USAGE_ERROR = 2
REPORT_ARTIFACT = "upstream-report"
FAILED_STEPS = "These steps failed."
STEP_PREFIX = "  - "
HOMEBREW_STEP = "Homebrew packages"
CHANGED_LINES_SHOWN = 5
LOG_LINES_SHOWN = 3
RUNS_LOOKED_BACK = 10

type JSON = dict[str, object]


def gh(*arguments: str) -> str:
    return subprocess.run(
        ["gh", *arguments], capture_output=True, text=True, check=True
    ).stdout


def github(path: str) -> JSON:
    return cast("JSON", json.loads(gh("api", path)))


def history(kind: str, name: str) -> str:
    if name.count("/") > 1:
        user, tap, formula = name.split("/")
        return f"https://github.com/{user}/homebrew-{tap}/commits/HEAD (its formula {formula})"
    shard = "lib" if kind == "brew" and name.startswith("lib") else name[0]
    if kind == "cask":
        return f"https://github.com/Homebrew/homebrew-cask/commits/main/Casks/{shard}/{name}.rb"
    return f"https://github.com/Homebrew/homebrew-core/commits/main/Formula/{shard}/{name}.rb"


def read(folder: Path, name: str) -> str:
    path = folder / name
    return path.read_text() if path.exists() else ""


def failed(folder: Path, run: str) -> bool:
    status = read(folder, f"{run}.status").strip()
    return status not in ("", "0")


def failed_steps(log: str) -> list[str]:
    _, found, rest = log.partition(FAILED_STEPS)
    if found == "":
        return []
    lines = rest.splitlines()[1:]
    return [
        line.removeprefix(STEP_PREFIX) for line in lines if line.startswith(STEP_PREFIX)
    ]


def last_lines(log: str) -> str:
    return " / ".join(
        [line.strip() for line in log.splitlines() if line.strip() != ""][
            -LOG_LINES_SHOWN:
        ]
    )


class Breakages:
    def __init__(self) -> None:
        self.found: dict[str, str] = {}
        self.roles: dict[str, list[str]] = {}

    def add(self, key: str, message: str, role: str) -> None:
        _ = self.found.setdefault(key, message)
        self.roles.setdefault(key, []).append(role)

    def messages(self) -> dict[str, str]:
        return {
            key: f"{message} (on a fresh {' and '.join(self.roles[key])} Mac)"
            for key, message in self.found.items()
        }


def look_at_role(breakages: Breakages, folder: Path) -> None:
    role = folder.name
    missing = [
        line.split("\t", 2)
        for line in read(folder, "missing.tsv").splitlines()
        if line != ""
    ]
    for kind, name, said in missing:
        what = "cask" if kind == "cask" else "formula"
        breakages.add(
            f"{what} {name}",
            f"Homebrew's {what} {name} no longer installs. brew says: {said.strip()} Its history: {history(kind, name)}",
            role,
        )
    steps: list[str] = []
    for run in ("first-run", "second-run"):
        log = read(folder, f"{run}.log")
        run_steps = [
            step
            for step in failed_steps(log)
            if len(missing) == 0 or not step.startswith(HOMEBREW_STEP)
        ]
        steps.extend(step for step in run_steps if step not in steps)
        if failed(folder, run) and len(run_steps) == 0 and len(missing) == 0:
            breakages.add(
                f"{run} of install.sh",
                f"The {run} of install.sh failed. It ended: {last_lines(log)}",
                role,
            )
    for step in steps:
        breakages.add(
            f"install.sh step {step.split(':', 1)[0]}",
            f"install.sh's step {step} failed.",
            role,
        )
    changed = [
        line
        for line in read(folder, "second-run.diff").splitlines()
        if line[:1] in "+-" and line[:3] not in ("+++", "---")
    ]
    if len(changed) > 0:
        shown = "; ".join(changed[:CHANGED_LINES_SHOWN])
        breakages.add(
            "second run of install.sh changed the setup",
            f"A second install.sh run changed what the first set up from today's downloads: {shown}",
            role,
        )
    if failed(folder, "third-party"):
        log = read(folder, "third-party.log")
        tests = [
            line.split("Failed: ", 1)[1]
            for line in log.splitlines()
            if "::error::Failed: " in line
        ]
        breakages.add(
            "tests that drive third-party programs",
            f"The tests that drive the real third-party programs failed: {', '.join(tests) if len(tests) > 0 else last_lines(log)}",
            role,
        )


def last_report(repository: str, this_run: str, branch: str) -> dict[str, str]:
    runs = github(
        f"repos/{repository}/actions/workflows/upstream.yml/runs?event=schedule&branch={branch}&status=completed&per_page={RUNS_LOOKED_BACK}"
    )
    for run in cast("list[JSON]", runs["workflow_runs"]):
        run_id = str(run["id"])
        if run_id == this_run:
            continue
        artifacts = github(f"repos/{repository}/actions/runs/{run_id}/artifacts")
        if not any(
            artifact["name"] == REPORT_ARTIFACT
            for artifact in cast("list[JSON]", artifacts["artifacts"])
        ):
            continue
        with tempfile.TemporaryDirectory() as folder:
            _ = gh(
                "run",
                "download",
                run_id,
                "--repo",
                repository,
                "--name",
                REPORT_ARTIFACT,
                "--dir",
                folder,
            )
            report = cast(
                "JSON", json.loads((Path(folder) / "report.json").read_text())
            )
            return cast("dict[str, str]", report["breakages"])
    return {}


def checks_verdict(repository: str, commit: str) -> str:
    runs = github(
        f"repos/{repository}/actions/workflows/checks.yml/runs?head_sha={commit}&per_page=1"
    )
    latest = cast("list[JSON]", runs["workflow_runs"])
    conclusion = latest[0].get("conclusion") if len(latest) > 0 else None
    short = commit[:7]
    if conclusion == "success":
        return f"Checks passed on {short}, so dotfiles' own code is fine and this changed upstream."
    if conclusion is None:
        return f"Checks has no result for {short} yet, so this may still be dotfiles' own code."
    return (
        f"Checks ended {conclusion} on {short} too, so this may be dotfiles' own code."
    )


def escape(text: str, *, in_property: bool = False) -> str:
    escaped = text.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
    return escaped.replace(":", "%3A").replace(",", "%2C") if in_property else escaped


def annotate(level: str, title: str, message: str) -> None:
    print(f"::{level} title={escape(title, in_property=True)}::{escape(message)}")


def main() -> int:
    if len(sys.argv[1:]) != len(ARGUMENTS):
        print(__doc__, file=sys.stderr)
        return USAGE_ERROR
    found, report_folder = Path(sys.argv[1]), Path(sys.argv[2])
    repository, this_run, commit = (
        os.environ["GITHUB_REPOSITORY"],
        os.environ["GITHUB_RUN_ID"],
        os.environ["GITHUB_SHA"],
    )
    branch = os.environ["GITHUB_REF_NAME"]
    breakages = Breakages()
    for folder in sorted(path for path in found.iterdir() if path.is_dir()):
        look_at_role(breakages, folder)
    current = breakages.messages()
    before = last_report(repository, this_run, branch)
    verdict = checks_verdict(repository, commit)
    new = [key for key in current if key not in before]
    summary = [f"# Upstream\n\n{verdict}\n"]
    for key in new:
        annotate("error", f"Upstream: {key}", f"{current[key]} {verdict}")
        summary.append(f"- **New:** {current[key]}")
    for key in (key for key in current if key in before):
        annotate("warning", f"Still broken upstream: {key}", current[key])
        summary.append(f"- Still broken, reported before: {current[key]}")
    for key in (key for key in before if key not in current):
        annotate("notice", f"Sets up again: {key}", f"No longer broken: {before[key]}")
        summary.append(f"- Sets up again: {before[key]}")
    if len(current) == 0:
        summary.append(
            "Everything in the Brewfiles and every installer set up a fresh Mac for each role."
        )
    report_folder.mkdir(parents=True, exist_ok=True)
    _ = (report_folder / "report.json").write_text(
        json.dumps({"breakages": current}, indent=2, sort_keys=True) + "\n"
    )
    step_summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if step_summary is not None:
        with Path(step_summary).open("a") as summary_file:
            _ = summary_file.write("\n".join(summary) + "\n")
    return 1 if len(new) > 0 else 0


if __name__ == "__main__":
    sys.exit(main())
