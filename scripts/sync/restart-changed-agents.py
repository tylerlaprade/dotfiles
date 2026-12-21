#!/opt/homebrew/bin/python3
"""Starts again each loaded launch agent running code older than its repo's, so a pulled or committed change reaches it.

A running agent keeps the plist and program it started with. One whose plist, or a file in a git repo that its program
arguments name, was written after the agent started and is committed as it stands, as a pull or checkout leaves it, is
started again: its plist loaded again when that changed, since launchd reads a plist only when it loads it, and the job
restarted otherwise. An edit not yet committed waits for its commit. An agent is also restarted when the program file
running in its main process, or in any process under it, has been deleted from disk, as Homebrew does to the old build
of Node.js or Python when it upgrades one; the running process is found by the file it was loaded from, not by the
path it was started through, which a symlink may still serve. A loaded agent that isn't running starts its
program fresh each time, so only its plist matters: it is loaded again when this run's pull changed it. --leave names
the job running this, the daily sync, which restarting would end; the sync starts again from the pulled script itself.
An agent in NEVER_RESTARTED is one Tyler would notice restarting, so it is only listed on stdout as waiting for its
restart, which Bossman tells him about first; what was restarted goes to stderr. A link whose plist the pull removed is
left for the sync's sweep of stale links.

  restart-changed-agents.py [--pulled REPO BEFORE] [--leave LABEL]   BEFORE is REPO's HEAD before this run's pull
"""

from __future__ import annotations

import argparse
import ctypes
import errno
import os
import plistlib
import re
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import cast

AGENTS = Path.home() / "Library" / "LaunchAgents"
SNAPSHOT_SOURCES = {
    Path.home() / ".local" / "share" / name: Path.home() / "Code" / name
    for name in ("agents", "dotfiles")
}
DOMAIN = f"gui/{os.getuid()}"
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
LIBPROC = ctypes.CDLL("/usr/lib/libproc.dylib", use_errno=True)
PROC_PIDREGIONPATHINFO = 8
PATH_BUFFER_SIZE = 4096
REGION_INFO_SIZE = 1272
REGION_PATH_OFFSET = 248
UNLOAD_TRIES = 50
UNLOAD_POLL_SECONDS = 0.1


class Options(argparse.Namespace):
    pulled: list[str] | None = None
    leave: str | None = None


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


def source_of(path: Path) -> Path:
    """A program repo-snapshot extracted is its file in the repo it came from, as committed."""
    for snapshots, repository in SNAPSHOT_SOURCES.items():
        if path.is_relative_to(snapshots):
            _commit, *rest = path.relative_to(snapshots).parts
            return repository.joinpath(*rest)
    return path


def program_files(job: dict[str, object]) -> set[Path]:
    arguments = job.get("ProgramArguments")
    words = (
        [str(argument) for argument in cast("list[object]", arguments)]
        if isinstance(arguments, list)
        else []
    )
    program = job.get("Program")
    if isinstance(program, str):
        words.append(program)
    named: set[Path] = set()
    for argument in words:
        for word in WORD_BREAK.split(expanded(argument)):
            if word.startswith("/") and Path(word).is_file():
                named.add(source_of(Path(word)).resolve())
    return named


def repo_of(path: Path) -> Path | None:
    top = run("git", "-C", str(path.parent), "rev-parse", "--show-toplevel")
    return Path(top.stdout.strip()) if top.returncode == 0 else None


def written_since(path: Path, started: datetime) -> bool:
    repo = repo_of(path)
    if repo is None or path.stat().st_mtime <= started.timestamp():
        return False
    committed = run("git", "-C", str(repo), "status", "--porcelain", "--", str(path))
    return committed.returncode == 0 and committed.stdout == ""


def pulled_files(repo: Path, before: str) -> set[Path]:
    listed = run("git", "-C", str(repo), "diff", "--name-only", "-z", before, "HEAD")
    if listed.returncode != 0:
        sys.exit(
            f"restart-changed-agents: git could not list what the pull changed in {repo}: {listed.stderr.strip()}"
        )
    top = repo.resolve()
    return {(top / name).resolve() for name in listed.stdout.split("\0") if name != ""}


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


def reload(label: str, plist: Path) -> str | None:
    unloaded = run("launchctl", "bootout", f"{DOMAIN}/{label}")
    if unloaded.returncode != 0:
        return f"launchctl bootout {DOMAIN}/{label}: {unloaded.stderr.strip()}"
    for _ in range(UNLOAD_TRIES):
        if run("launchctl", "print", f"{DOMAIN}/{label}").returncode != 0:
            break
        time.sleep(UNLOAD_POLL_SECONDS)
    loaded = run("launchctl", "bootstrap", DOMAIN, str(plist))
    return (
        None
        if loaded.returncode == 0
        else f"launchctl bootstrap {DOMAIN} {plist}: {loaded.stderr.strip()}"
    )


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


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--pulled", nargs=2, metavar=("REPO", "BEFORE"))
    parser.add_argument("--leave")
    options = parser.parse_args(namespace=Options())
    pulled = (
        set()
        if options.pulled is None
        else pulled_files(Path(options.pulled[0]), options.pulled[1])
    )
    failures: list[str] = []
    for plist in sorted(AGENTS.glob("*.plist")):
        if not plist.exists() or repo_of(plist.resolve()) is None:
            continue
        job = cast("dict[str, object]", plistlib.loads(plist.read_bytes()))
        label = str(job["Label"])
        status = run("launchctl", "print", f"{DOMAIN}/{label}")
        if status.returncode != 0 or label == options.leave:
            continue
        running = PROCESS_ID.search(status.stdout)
        started = None if running is None else started_at(int(running[1]))
        removed: set[Path] = set()
        if started is None:
            changed = {plist.resolve()} & pulled
        else:
            removed = (
                removed_programs(int(running[1])) if running is not None else set()
            )
            changed = {
                path
                for path in {plist.resolve(), *program_files(job)}
                if written_since(path, started)
            }
        noticed = never_restarted(label)
        if len(changed) + len(removed) > 0 and noticed is not None:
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
            print(f"{label}, {noticed}, runs {runs}; once Tyler agrees: {command}")
            continue
        if plist.resolve() in changed:
            failure = reload(label, plist)
            verb = "loaded again"
        elif len(changed) + len(removed) > 0:
            failure = restart(label)
            verb = "restarted"
        else:
            continue
        if failure is None:
            print(
                f"{label} {verb}: {reasons(changed, removed)}",
                file=sys.stderr,
            )
        else:
            failures.append(failure)
    if len(failures) > 0:
        sys.exit("restart-changed-agents: " + "; ".join(failures))


if __name__ == "__main__":
    main()
