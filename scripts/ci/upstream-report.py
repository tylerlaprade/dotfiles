#!/opt/homebrew/bin/python3
"""Usage: upstream-report.py FOUND REPORT_FOLDER

Reports what no longer sets up on a fresh Mac from today's packages, installers and downloads, from what
upstream-mac.sh found for each role under FOUND/ROLE. Each breakage is a GitHub error annotation the first time a run
finds it, naming the package or step and quoting what failed. Its own evidence says whose it is: a package or installer
whose download, checksum or app failed, or a network or runner failure, changed upstream; anything else, such as a step
of dotfiles' own failing, a brew error about no download, or a second run that changed the setup, is reported as
possibly dotfiles' own code, because a real setup finds bugs the stand-ins in Checks cannot. A breakage the last report
already had shows as a warning, and one that cleared as a notice. The run fails only over a new breakage, so the stuck scan reports each one once. The report
goes to REPORT_FOLDER/report.json. Each run compares against the last scheduled run's report on its branch, never a
manual one's, since the stuck scan relays only scheduled runs: a manual run that finds a breakage first leaves it new
for the next scheduled run to report.
"""

from __future__ import annotations

import json
import os
import re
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
LOG_LINES_SHOWN = 4
BREW_DOWNLOAD = re.compile(r"Download failed on (Cask|Formula) '([^']+)'")
STEP_HEADERS = ("Installing ", "--- ")
UPSTREAM_CAUSES = (
    (
        re.compile(r"SHA-?256 mismatch|[Cc]hecksum mismatch", re.IGNORECASE),
        "its download no longer matches its checksum",
    ),
    (
        re.compile(r"App source .* is not there"),
        "its download no longer holds the app the cask names",
    ),
    (
        re.compile(r"No space left on device|runner has received a shutdown signal"),
        "the runner failed",
    ),
    (
        re.compile(
            r"Could not resolve host|Connection (?:timed out|reset|refused)|Operation timed out|Failed to connect"
            r"|Network is unreachable|SSL certificate problem|Service Unavailable|Bad Gateway|Gateway Time-?out"
        ),
        "the network or the download's host failed",
    ),
    (
        re.compile(
            r"curl: \(\d+\)|Download failed|Failed to download|did not download|returned error: \d{3}|404 Not Found"
        ),
        "its download failed",
    ),
)
MAYBE_OURS = "Possibly dotfiles' own code"
ERROR_LINE = re.compile(r"[Ee]rror|FAIL|[Ff]ailed")
MACS_TITLE = "Checks on Macs for "
CHECKS_WORKFLOWS = 2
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


def lines_of(log: str) -> list[str]:
    return [line.strip() for line in log.splitlines() if line.strip() != ""]


def last_lines(log: str) -> list[str]:
    return lines_of(log)[-LOG_LINES_SHOWN:]


def error_lines(log: str) -> list[str]:
    return [line for line in lines_of(log) if ERROR_LINE.search(line) is not None][
        -LOG_LINES_SHOWN:
    ]


def step_output(log: str, name: str) -> list[str]:
    lines = lines_of(log)
    failure = re.compile(rf"{re.escape(name)} failed\b")
    ends = [
        index for index, line in enumerate(lines) if failure.match(line) is not None
    ]
    if len(ends) == 0:
        return []
    output: list[str] = []
    headers = ("Applying Brewfile", "--- ") if name == HOMEBREW_STEP else STEP_HEADERS
    for line in reversed(lines[: ends[-1]]):
        if line.startswith(headers) or " failed with exit status " in line:
            break
        output.append(line)
    output.reverse()
    if name == HOMEBREW_STEP:
        downloads = [line for line in output if BREW_DOWNLOAD.search(line) is not None]
        if len(downloads) > 0:
            return [*downloads, lines[ends[-1]]]
    return [*output[-LOG_LINES_SHOWN:], lines[ends[-1]]]


def upstream_cause(evidence: str) -> str | None:
    return next(
        (
            cause
            for pattern, cause in UPSTREAM_CAUSES
            if pattern.search(evidence) is not None
        ),
        None,
    )


class Breakages:
    def __init__(self) -> None:
        self.found: dict[str, str] = {}
        self.roles: dict[str, list[str]] = {}

    def add(self, key: str, message: str, role: str) -> None:
        _ = self.found.setdefault(key, message)
        self.roles.setdefault(key, []).append(role)

    def add_failure(self, key: str, what: str, lines: list[str], role: str) -> None:
        cause = upstream_cause("\n".join([what, *lines]))
        output = f" Its output ended: {' / '.join(lines)}" if len(lines) > 0 else ""
        if cause is None:
            message = f"{MAYBE_OURS}: {what}, with no failed download, network or runner in its output.{output}"
        else:
            message = f"Upstream: {what}: {cause}.{output}"
        self.add(key, message, role)

    def messages(self) -> dict[str, str]:
        return {
            key: f"{message} (on a fresh {' and '.join(self.roles[key])} Mac)"
            for key, message in self.found.items()
        }


def setup_changes(folder: Path, downloads: list[str]) -> list[str]:
    changed = [
        line
        for line in read(folder, "second-run.diff").splitlines()
        if line[:1] in "+-" and line[:3] not in ("+++", "---")
    ]
    recovered: set[str] = set()
    for line in downloads:
        match = BREW_DOWNLOAD.search(line)
        if match is None:
            continue
        kind, name = match.groups()
        if f"+{name}" in changed:
            recovered.add(f"+{name}")
            if kind == "Cask":
                recovered.add(f"+{name}.app")
    return [line for line in changed if line.casefold() not in recovered]


def look_at_role(breakages: Breakages, folder: Path) -> None:
    role = folder.name
    missing = [
        line.split("\t", 2)
        for line in read(folder, "missing.tsv").splitlines()
        if line != ""
    ]
    for kind, name, said in missing:
        what = "cask" if kind == "cask" else "formula"
        cause = upstream_cause(said)
        if cause is None:
            message = f"{MAYBE_OURS}: Homebrew's {what} {name} did not install, and brew names no failed download, network or runner. brew says: {said.strip()}"
        else:
            message = f"Upstream: Homebrew's {what} {name} no longer installs: {cause}. brew says: {said.strip()} Its history: {history(kind, name)}"
        breakages.add(f"{what} {name}", message, role)
    first_brew_output: list[str] = []
    for run in ("first-run", "second-run"):
        log = read(folder, f"{run}.log")
        run_steps = [
            step
            for step in failed_steps(log)
            if len(missing) == 0 or not step.startswith(HOMEBREW_STEP)
        ]
        for step in run_steps:
            name = step.split(":", 1)[0]
            output = step_output(log, name)
            if run == "first-run" and name == HOMEBREW_STEP:
                first_brew_output = output
            breakages.add_failure(
                f"install.sh step {name}",
                f"install.sh's step {step.strip()} failed",
                output,
                role,
            )
        if failed(folder, run) and len(failed_steps(log)) == 0:
            breakages.add_failure(
                f"{run} of install.sh",
                f"the {run} of install.sh failed",
                last_lines(log),
                role,
            )
    changed = setup_changes(folder, first_brew_output)
    if len(changed) > 0:
        breakages.add(
            "second run of install.sh changed the setup",
            f"{MAYBE_OURS}: a second install.sh run changed what the first set up: {'; '.join(changed[:CHANGED_LINES_SHOWN])}",
            role,
        )
    if failed(folder, "third-party"):
        log = read(folder, "third-party.log")
        tests = [
            line.split("Failed: ", 1)[1]
            for line in log.splitlines()
            if "::error::Failed: " in line
        ]
        failing = f": {', '.join(tests)}" if len(tests) > 0 else ""
        breakages.add_failure(
            "tests that drive third-party programs",
            f"the tests that drive the real third-party programs failed{failing}",
            error_lines(log),
            role,
        )


def last_report(repository: str, this_run: str, branch: str) -> dict[str, str]:
    runs = github(
        f"repos/{repository}/actions/workflows/upstream.yml/runs?event=workflow_dispatch&branch={branch}&status=completed&per_page={RUNS_LOOKED_BACK}"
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


def checks_conclusion(repository: str, commit: str) -> str | None:
    lint = cast(
        "list[JSON]",
        github(
            f"repos/{repository}/actions/workflows/checks.yml/runs?head_sha={commit}&per_page=1"
        )["workflow_runs"],
    )
    macs = cast(
        "list[JSON]",
        github(
            f"repos/{repository}/actions/workflows/checks-macs.yml/runs?per_page={RUNS_LOOKED_BACK}"
        )["workflow_runs"],
    )
    on_macs = [
        run for run in macs if run.get("display_title") == f"{MACS_TITLE}{commit}"
    ]
    runs = lint[:1] + on_macs[:1]
    conclusions = [run.get("conclusion") for run in runs]
    if len(runs) < CHECKS_WORKFLOWS or None in conclusions:
        return None
    unpassed = [conclusion for conclusion in conclusions if conclusion != "success"]
    return str(unpassed[0]) if len(unpassed) > 0 else "success"


def checks_result(repository: str, commit: str) -> str:
    conclusion = checks_conclusion(repository, commit)
    short = commit[:7]
    if conclusion == "success":
        return f"Checks passed on {short}."
    if conclusion is None:
        return f"Checks has no result for {short} yet."
    return f"Checks ended {conclusion} on {short}."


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
    checks = checks_result(repository, commit)
    new = [key for key in current if key not in before]
    summary = [f"# Upstream\n\n{checks}\n"]
    for key in new:
        whose = (
            "Upstream"
            if current[key].startswith("Upstream")
            else "Maybe dotfiles' code"
        )
        annotate("error", f"{whose}: {key}", f"{current[key]} {checks}")
        summary.append(f"- **New:** {current[key]}")
    for key in (key for key in current if key in before):
        annotate("warning", f"Still broken: {key}", current[key])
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
