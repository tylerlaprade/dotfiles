#!/opt/homebrew/bin/python3
"""Starts again each loaded launch agent running code older than its repo's, so a pulled or committed change reaches it.

launchd reads a plist only when it loads it, so an agent whose committed plist differs from the settings launchd holds
for it (launch_agents.py) is loaded again. A running agent also keeps the program it started with: one whose program
arguments name a file in a git repo that changed after the agent started, and is committed as it stands, is restarted.
A program run from a repo's snapshot changes when its commit lands, and any other when its file is written. An edit not
yet committed waits for its commit. An agent is also restarted when the program file running in its main process, or in
any process under it, has been deleted from disk, as Homebrew does to the old build of Node.js or Python when it
upgrades one; the running process is found by the file it was loaded from, not by the path it was started through,
which a symlink may still serve.

A job on a schedule starts its program fresh each time, so it is never cut off while it runs: only its plist matters,
and a changed one waits for a run that finds the job idle. When loading an agent again fails after it was unloaded, the
next run loads it. --leave names the job running this, the daily sync, which a restart would end; the settings-only run
passes --only with that job, so it is loaded again from outside itself. An agent in NEVER_RESTARTED is one Tyler would
notice restarting, so it is only listed on stdout as waiting for its restart, which Bossman tells him about first,
unless IDLE_ANSWERS shows that nothing is using it; what was restarted goes to stderr. A link whose plist is gone is left for the sync's sweep of stale links.

  restart-changed-agents.py [--leave LABEL | --only LABEL]
"""

from __future__ import annotations

import argparse
import ctypes
import errno
import os
import plistlib
import re
import shutil
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import cast

import launch_agents

AGENTS = Path.home() / "Library" / "LaunchAgents"
SNAPSHOT_SOURCES = {
    Path.home() / ".local" / "share" / name: Path.home() / "Code" / name
    for name in ("agents", "dotfiles")
}
DOMAIN = f"gui/{os.getuid()}"
UNLOADED = Path.home() / ".local/state/dotfiles-sync/unloaded-agents"
DEFAULTED = re.compile(r"\$\{(\w+):-([^}]*)\}")
NAMED = re.compile(r"\$\{(\w+)\}|\$(\w+)")
TILDE = re.compile(r"(?<![\w/])~/")
WORD_BREAK = re.compile(r"[\s\"'();=]+")
PROCESS_ID = re.compile(r"^\tpid = (\d+)$", re.MULTILINE)
# A label, or the start of one up to a dot, that only Tyler's say restarts, with what he would notice.
NEVER_RESTARTED = {
    "com.superlogical.rex": "the Rex server, whose restart cuts every session",
    "application.com.superlogical.rex": "the Rex app",
    "application.anomaly.hex": "Hex, his dictation",
    "com.tylerlaprade.opencode-service": "OpenCode's service, which runs Hex's rewrite",
    "com.tylerlaprade.kanata": "Kanata, which remaps his keyboard",
    "org.pqrs.Karabiner-VirtualHIDDevice-Daemon": "the driver that carries Kanata's keystrokes",
    "com.tylerlaprade.kid-trackpad": "the kid trackpad lock, which handles his trackpad",
    "com.tylerlaprade.lspmux": "lspmux, which serves his editor's language servers",
    "com.tylerlaprade.bossman-mini": "Bossman Mini's charm on the desktop",
}
IDLE_ANSWERS = {
    "com.tylerlaprade.bossman-mini": (
        ("opencharm", "status"),
        "No charms paired yet",
    ),
}
LIBPROC = ctypes.CDLL("/usr/lib/libproc.dylib", use_errno=True)
PROC_PIDREGIONPATHINFO = 8
PATH_BUFFER_SIZE = 4096
REGION_INFO_SIZE = 1272
REGION_PATH_OFFSET = 248
UNLOAD_TRIES = 100
UNLOAD_POLL_SECONDS = 0.1


class Options(argparse.Namespace):
    leave: str | None = None
    only: str | None = None


def idle(label: str) -> bool:
    if label not in IDLE_ANSWERS:
        return False
    (program, *arguments), answer = IDLE_ANSWERS[label]
    if shutil.which(program) is None:
        return False
    shown = run(program, *arguments)
    return shown.returncode == 0 and answer in shown.stdout


def never_restarted(label: str) -> str | None:
    for start, noticed in NEVER_RESTARTED.items():
        if label == start or label.startswith(f"{start}."):
            return noticed
    return None


def run(*command: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(command, capture_output=True, text=True, check=False)


def defaulted(match: re.Match[str]) -> str:
    value = os.environ.get(match[1], "")
    return value if value != "" else match[2]


def named(match: re.Match[str]) -> str:
    name = match[1] if match[1] is not None else match[2]
    return os.environ.get(name, match[0])


def expanded(text: str) -> str:
    return TILDE.sub(
        f"{Path.home()}/", NAMED.sub(named, DEFAULTED.sub(defaulted, text))
    )


def snapshot_source(path: Path) -> Path | None:
    """A program repo-snapshot extracted is its file in the repo it came from, as committed."""
    for snapshots, repository in SNAPSHOT_SOURCES.items():
        if path.is_relative_to(snapshots):
            _commit, *rest = path.relative_to(snapshots).parts
            return repository.joinpath(*rest)
    return None


def program_files(job: dict[str, object]) -> dict[Path, bool]:
    """Each file the agent's command names, and whether it runs from its repo's snapshot."""
    arguments = job.get("ProgramArguments")
    words = (
        [str(argument) for argument in cast("list[object]", arguments)]
        if isinstance(arguments, list)
        else []
    )
    program = job.get("Program")
    if isinstance(program, str):
        words.append(program)
    named: dict[Path, bool] = {}
    for argument in words:
        for word in WORD_BREAK.split(expanded(argument)):
            if word.startswith("/") and Path(word).is_file():
                source = snapshot_source(Path(word))
                file = Path(word) if source is None else source
                named[file.resolve()] = source is not None
    return named


def repo_of(path: Path) -> Path | None:
    top = run("git", "-C", str(path.parent), "rev-parse", "--show-toplevel")
    return Path(top.stdout.strip()) if top.returncode == 0 else None


def committed(path: Path, repo: Path) -> bool:
    changes = run("git", "-C", str(repo), "status", "--porcelain", "--", str(path))
    return changes.returncode == 0 and changes.stdout == ""


def committed_at(path: Path, repo: Path) -> float:
    landed = run("git", "-C", str(repo), "log", "-1", "--format=%ct", "--", str(path))
    return float(landed.stdout) if landed.stdout.strip() != "" else 0.0


def changed_since(path: Path, started: datetime, *, in_snapshot: bool) -> bool:
    repo = repo_of(path)
    if repo is None or not path.exists():
        return False
    newer = path.stat().st_mtime > started.timestamp() or (
        in_snapshot and committed_at(path, repo) > started.timestamp()
    )
    return newer and committed(path, repo)


def started_at(process: int) -> datetime | None:
    shown = run("ps", "-o", "lstart=", "-p", str(process))
    if shown.returncode != 0:
        return None
    return datetime.strptime(
        " ".join(shown.stdout.split()), "%a %b %d %H:%M:%S %Y"
    ).astimezone()


def removed_program(process: int) -> Path | None:
    buffer = ctypes.create_string_buffer(PATH_BUFFER_SIZE)
    if LIBPROC.proc_pidpath(process, buffer, PATH_BUFFER_SIZE) > 0:
        return None
    if ctypes.get_errno() != errno.ENOENT:
        return None
    region = ctypes.create_string_buffer(REGION_INFO_SIZE)
    filled = cast(
        "int",
        LIBPROC.proc_pidinfo(
            process,
            PROC_PIDREGIONPATHINFO,
            ctypes.c_uint64(0),
            region,
            REGION_INFO_SIZE,
        ),
    )
    named_path = (
        region.raw[REGION_PATH_OFFSET:].split(b"\0")[0]
        if filled == REGION_INFO_SIZE
        else b"unknown program"
    )
    return Path(os.fsdecode(named_path))


def children_of(process: int) -> list[int]:
    listed = run("pgrep", "-P", str(process))
    return [int(word) for word in listed.stdout.split()]


def removed_programs(process: int) -> set[Path]:
    removed = removed_program(process)
    found = set() if removed is None else {removed}
    return found.union(*map(removed_programs, children_of(process)))


def load(label: str, plist: Path, job: dict[str, object]) -> str | None:
    loaded = run("launchctl", "bootstrap", DOMAIN, str(plist))
    if loaded.returncode != 0:
        return f"launchctl bootstrap {DOMAIN} {plist}: {loaded.stderr.strip()}"
    (UNLOADED / label).unlink(missing_ok=True)
    held = run("launchctl", "print", f"{DOMAIN}/{label}")
    differs = launch_agents.outdated(job, held.stdout)
    return (
        None
        if len(differs) == 0
        else f"{label} was loaded again, and launchctl print still shows another {', '.join(differs)} than {plist}"
    )


def reload(label: str, plist: Path, job: dict[str, object]) -> str | None:
    UNLOADED.mkdir(parents=True, exist_ok=True)
    (UNLOADED / label).touch()
    unloaded = run("launchctl", "bootout", f"{DOMAIN}/{label}")
    if unloaded.returncode != 0:
        return f"launchctl bootout {DOMAIN}/{label}: {unloaded.stderr.strip()}"
    for _ in range(UNLOAD_TRIES):
        if run("launchctl", "print", f"{DOMAIN}/{label}").returncode != 0:
            break
        time.sleep(UNLOAD_POLL_SECONDS)
    return load(label, plist, job)


def restart(label: str) -> str | None:
    restarted = run("launchctl", "kickstart", "-k", f"{DOMAIN}/{label}")
    return (
        None
        if restarted.returncode == 0
        else f"launchctl kickstart -k {DOMAIN}/{label}: {restarted.stderr.strip()}"
    )


def reasons(changed: set[Path], removed: set[Path]) -> str:
    return ", ".join(
        [
            *(f"{path} changed" for path in sorted(changed)),
            *(f"{path} removed" for path in sorted(removed)),
        ]
    )


def waiting_line(
    label: str, noticed: str, plist: Path, changed: set[Path], removed: set[Path]
) -> str:
    files = ", ".join(sorted(map(str, changed)))
    programs = ", ".join(sorted(map(str, removed)))
    runs = " and ".join(
        [
            *([f"code older than {files}"] if len(changed) > 0 else []),
            *([f"{programs}, removed"] if len(removed) > 0 else []),
        ]
    )
    command = (
        f"launchctl bootout {DOMAIN}/{label} && launchctl bootstrap {DOMAIN} {plist}"
        if plist.resolve() in changed
        else f"launchctl kickstart -k {DOMAIN}/{label}"
    )
    return f"{label}, {noticed}, runs {runs}; once Tyler agrees: {command}"


def brought_up_to_date(
    plist: Path, repo: Path, label: str, job: dict[str, object]
) -> str | None:
    status = run("launchctl", "print", f"{DOMAIN}/{label}")
    if status.returncode != 0:
        return load(label, plist, job) if (UNLOADED / label).exists() else None
    (UNLOADED / label).unlink(missing_ok=True)
    running = PROCESS_ID.search(status.stdout)
    if running is not None and launch_agents.runs_on_a_schedule(job):
        return None
    changed: set[Path] = set()
    if len(launch_agents.outdated(job, status.stdout)) > 0 and committed(
        plist.resolve(), repo
    ):
        changed.add(plist.resolve())
    removed: set[Path] = set()
    started = None if running is None else started_at(int(running[1]))
    if running is not None and started is not None:
        removed = removed_programs(int(running[1]))
        changed |= {
            path
            for path, in_snapshot in program_files(job).items()
            if changed_since(path, started, in_snapshot=in_snapshot)
        }
    if len(changed) + len(removed) == 0:
        return None
    noticed = never_restarted(label)
    if noticed is not None and not idle(label):
        print(waiting_line(label, noticed, plist, changed, removed))
        return None
    replanned = plist.resolve() in changed
    failure = reload(label, plist, job) if replanned else restart(label)
    if failure is None:
        verb = "loaded again" if replanned else "restarted"
        print(f"{label} {verb}: {reasons(changed, removed)}", file=sys.stderr)
    return failure


def main() -> None:
    parser = argparse.ArgumentParser()
    chosen = parser.add_mutually_exclusive_group()
    chosen.add_argument("--leave")
    chosen.add_argument("--only")
    options = parser.parse_args(namespace=Options())
    failures: list[str] = []
    for plist in sorted(AGENTS.glob("*.plist")):
        repo = repo_of(plist.resolve()) if plist.exists() else None
        if repo is None:
            continue
        job = cast("dict[str, object]", plistlib.loads(plist.read_bytes()))
        label = str(job["Label"])
        if label == options.leave or options.only not in {None, label}:
            continue
        try:
            failure = brought_up_to_date(plist, repo, label, job)
        except ValueError as error:
            failure = f"{label}: {error}"
        if failure is not None:
            failures.append(failure)
    if len(failures) > 0:
        sys.exit("restart-changed-agents: " + "; ".join(failures))


if __name__ == "__main__":
    main()
