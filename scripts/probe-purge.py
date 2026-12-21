#!/opt/homebrew/bin/python3
"""Usage: probe-purge [FOLDER | --codex THREAD_ID | --grok SESSION_ID]...

--codex and --grok clean up a Codex or Grok probe: they delete its session the
native way (codex delete --force, grok sessions delete), then close every Rex
tab on this host whose process runs that session and wait for the process to
end. The session must have started in a temporary folder; a probe whose
session is already gone still gets its tabs closed. A process running the
session outside a Rex tab is reported, never killed.

A FOLDER purges a throwaway Claude probe's Claude Code data: the transcripts of the sessions
started in FOLDER, their task lists, debug logs and file history, FOLDER's
project entry in ~/.claude.json and the prompts typed there. It runs claude
purge for that, which on its own also deletes the project entry of the git repo
around a folder and the transcripts of every project under it. So FOLDER must
sit in a temporary folder, outside every git repo but its own, and claude
purge's own plan must name nothing but FOLDER's data; otherwise probe-purge
deletes nothing and says why.
"""

from __future__ import annotations

import ctypes
import ctypes.util
import json
import os
import re
import sqlite3
import struct
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import TYPE_CHECKING, cast
from urllib.parse import unquote

if TYPE_CHECKING:
    from collections.abc import Callable

USAGE_ERROR = 2
FAILED = 1
TEMPORARY_ROOTS = (Path(tempfile.gettempdir()).resolve(), Path("/private/tmp"))
NOTHING_FOUND = "No Claude Code project data found"
PLAN_ITEM = re.compile(r"^  (\w+):\s+(.+)\n\s+(.+)$", re.MULTILINE)
PLAN_COUNT = re.compile(r"^Dry run: (\d+) item\(s\) would be deleted\.$", re.MULTILINE)
PURGED = re.compile(r"^Purged .*$", re.MULTILINE)
SESSION_DATA = re.compile(
    r"^(tasks|file edit history|debug log) for session [0-9a-f-]+$"
)
TRANSCRIPTS = re.compile(r"^project transcripts \(\.jsonl\)")
CONNECTOR_FILES = "files saved from connectors"
PROJECT_ENTRY = re.compile(r'^projects\["(.*)"\]$')
parse_json: Callable[[str], object] = json.loads


class PurgeError(Exception):
    pass


SESSION_ID = re.compile(r"^[0-9a-fA-F-]{36}$")
CTL_KERN = 1
KERN_PROCARGS2 = 49
PROCESS_END_SECONDS = 5.0
PROCESS_POLL_SECONDS = 0.1
LIBC = ctypes.CDLL(ctypes.util.find_library("c"), use_errno=True)
sysctl = cast("Callable[..., int]", LIBC.sysctl)
proc_listallpids = cast("Callable[..., int]", LIBC.proc_listallpids)
PID_HEADROOM = 64
HARNESS_DELETE = {
    "codex": ["codex", "delete", "--force"],
    "grok": ["grok", "sessions", "delete"],
}


def project_slug(folder: Path) -> str:
    return re.sub(r"[^A-Za-z0-9]", "-", str(folder))


def enclosing_repo(folder: Path) -> Path | None:
    return next(
        (parent for parent in folder.parents if (parent / ".git").exists()), None
    )


def projects_under(folder: Path) -> list[Path]:
    try:
        config = parse_json((Path.home() / ".claude.json").read_text())
    except (OSError, json.JSONDecodeError) as error:
        raise PurgeError(
            f"could not read ~/.claude.json to find projects under {folder}: {error}"
        ) from error
    projects = (
        cast("dict[str, object]", config).get("projects")
        if isinstance(config, dict)
        else None
    )
    keys = cast("dict[str, object]", projects) if isinstance(projects, dict) else {}
    return [
        Path(key)
        for key in keys
        if Path(key).is_relative_to(folder) and Path(key) != folder
    ]


def run_purge(*arguments: str) -> str:
    result = subprocess.run(
        ["claude", "purge", *arguments],
        capture_output=True,
        text=True,
        stdin=subprocess.DEVNULL,
        check=False,
    )
    output = result.stdout + result.stderr
    if result.returncode != 0 and NOTHING_FOUND not in output:
        raise PurgeError(
            f"claude purge {' '.join(arguments)} failed with status {result.returncode}:\n{output}"
        )
    return output


def check_place(folder: Path) -> None:
    if not any(
        folder.is_relative_to(root) and folder != root for root in TEMPORARY_ROOTS
    ):
        roots = " or ".join(str(root) for root in TEMPORARY_ROOTS)
        raise PurgeError(
            f"{folder} is not inside {roots}. A probe starts in an empty scratch folder there, and any other folder may hold real sessions."
        )
    repo = enclosing_repo(folder)
    if repo is not None:
        transcripts = Path.home() / ".claude" / "projects" / project_slug(folder)
        raise PurgeError(
            f"{folder} is inside the git repo {repo}, and claude purge would delete that repo's project entry (trust, allowed tools, MCP servers) with it. Delete only the probe's transcripts instead: {transcripts}"
        )


def is_own_data(folder: Path, kind: str, target: str, reason: str) -> bool:
    claude_home = Path.home() / ".claude"
    entry = PROJECT_ENTRY.match(target)
    match kind:
        case "dir" if TRANSCRIPTS.match(reason) is not None:
            return Path(target) == claude_home / "projects" / project_slug(folder)
        case "dir" if reason == CONNECTOR_FILES:
            return len(projects_under(folder)) == 0
        case "dir" | "file":
            return SESSION_DATA.match(reason) is not None
        case "config":
            return entry is not None and Path(entry.group(1)) == folder
        case "filter":
            return Path(target) == claude_home / "history.jsonl"
        case _:
            return False


def check_plan(folder: Path, plan: str) -> None:
    items = list(PLAN_ITEM.finditer(plan))
    count = PLAN_COUNT.search(plan)
    if count is None or int(count.group(1)) != len(items):
        raise PurgeError(f"could not read claude purge's plan for {folder}:\n{plan}")
    for item in items:
        kind: str = item.group(1)
        target: str = item.group(2)
        reason: str = item.group(3)
        if not is_own_data(folder, kind, target, reason):
            raise PurgeError(
                f"claude purge would also delete {target} ({reason}), which is not {folder}'s own data."
            )


def purge(folder: Path) -> None:
    check_place(folder)
    plan = run_purge("--dry-run", str(folder))
    if NOTHING_FOUND in plan:
        print(f"probe-purge: nothing to purge for {folder}")
        return
    check_plan(folder, plan)
    output = run_purge("--yes", str(folder))
    purged = PURGED.search(output)
    if purged is None:
        raise PurgeError(f"claude purge reported no purge for {folder}:\n{output}")
    print(f"probe-purge: {purged.group(0)}")


def all_pids() -> list[int]:
    capacity = proc_listallpids(None, 0) + PID_HEADROOM
    pids = (ctypes.c_int * capacity)()
    listed = proc_listallpids(pids, ctypes.sizeof(pids))
    found = cast("list[int]", pids[:listed])
    return [pid for pid in found if pid > 0]


def read_arguments(pid: int) -> tuple[list[str], dict[str, str]]:
    request = (ctypes.c_int * 3)(CTL_KERN, KERN_PROCARGS2, pid)
    size = ctypes.c_size_t(os.sysconf("SC_ARG_MAX"))
    buffer = ctypes.create_string_buffer(size.value)
    if sysctl(request, len(request), buffer, ctypes.byref(size), None, 0) != 0:
        return [], {}
    raw = buffer.raw[: size.value]
    count = cast("int", struct.unpack_from("i", raw)[0])
    _path, _, rest = raw[4:].partition(b"\0")
    words = [word.decode(errors="replace") for word in rest.lstrip(b"\0").split(b"\0")]
    environment = dict(entry.split("=", 1) for entry in words[count:] if "=" in entry)
    return words[:count], environment


def codex_folder(session: str) -> str | None:
    sessions = Path.home() / ".codex"
    rollouts = [
        *sessions.glob(f"sessions/*/*/*/rollout-*-{session}.jsonl"),
        *sessions.glob(f"archived_sessions/rollout-*-{session}.jsonl"),
    ]
    for rollout in rollouts:
        with rollout.open() as lines:
            meta = parse_json(lines.readline())
        payload = cast("dict[str, object]", meta).get("payload")
        folder = cast("dict[str, object]", payload).get("cwd")
        return folder if isinstance(folder, str) else None
    return None


def grok_folder(session: str) -> str | None:
    sessions = Path.home() / ".grok" / "sessions"
    for found in sessions.glob(f"*/{session}"):
        return unquote(found.parent.name)
    database = sessions / "session_search.sqlite"
    if not database.exists():
        return None
    with sqlite3.connect(f"file:{database}?mode=ro", uri=True) as connection:
        rows = connection.execute(
            "select cwd from session_docs where session_id = ?", (session,)
        ).fetchall()
    return cast("str", rows[0][0]) if len(rows) > 0 else None


SESSION_FOLDER: dict[str, Callable[[str], str | None]] = {
    "codex": codex_folder,
    "grok": grok_folder,
}


def check_probe(harness: str, session: str, folder: str) -> None:
    path = Path(folder)
    if not any(path.is_relative_to(root) and path != root for root in TEMPORARY_ROOTS):
        raise PurgeError(
            f"{harness} session {session} started in {folder}, not in a temporary folder, so it is working history, not a probe."
        )


def session_processes(harness: str, session: str) -> list[tuple[int, str | None]]:
    running: list[tuple[int, str | None]] = []
    for pid in all_pids():
        words, environment = read_arguments(pid)
        runs_harness = any(Path(word).name == harness for word in words[:2])
        if pid != os.getpid() and runs_harness and session in words:
            running.append((pid, environment.get("REX_BLOCK")))
    return running


def wait_for_end(harness: str, session: str) -> list[int]:
    deadline = time.monotonic() + PROCESS_END_SECONDS
    while True:
        alive = [pid for pid, _ in session_processes(harness, session)]
        if len(alive) == 0 or time.monotonic() >= deadline:
            return alive
        time.sleep(PROCESS_POLL_SECONDS)


def close_tabs(harness: str, session: str) -> None:
    running = session_processes(harness, session)
    unreachable = [pid for pid, block in running if block is None]
    blocks = sorted({block for _, block in running if block is not None})
    for block in blocks:
        result = subprocess.run(
            ["rex", "block", "close", block],
            capture_output=True,
            text=True,
            check=False,
        )
        if result.returncode != 0:
            raise PurgeError(
                f"could not close Rex tab {block} running {harness} {session}: {result.stderr.strip()}"
            )
        print(f"probe-purge: closed Rex tab {block}")
    if len(unreachable) > 0:
        raise PurgeError(
            f"{harness} {session} still runs in pid {unreachable[0]}, which is in no Rex tab; close it yourself."
        )
    alive = wait_for_end(harness, session)
    if len(alive) > 0:
        raise PurgeError(f"{harness} {session} still runs in pid {alive[0]}.")
    if len(running) > 0:
        print(f"probe-purge: {harness} {session} has ended")


def purge_session(harness: str, session: str) -> None:
    if SESSION_ID.match(session) is None:
        raise PurgeError(f"{session} is not a {harness} session id")
    folder = SESSION_FOLDER[harness](session)
    if folder is None:
        print(f"probe-purge: {harness} session {session} is already gone")
    else:
        check_probe(harness, session, folder)
        result = subprocess.run(
            [*HARNESS_DELETE[harness], session],
            capture_output=True,
            text=True,
            stdin=subprocess.DEVNULL,
            check=False,
        )
        if result.returncode != 0:
            raise PurgeError(
                f"{' '.join(HARNESS_DELETE[harness])} {session} failed: {result.stderr.strip()}"
            )
        print(f"probe-purge: deleted {harness} session {session}")
    close_tabs(harness, session)


def parse_targets(arguments: list[str]) -> list[tuple[str, str]] | None:
    targets: list[tuple[str, str]] = []
    index = 0
    while index < len(arguments):
        argument = arguments[index]
        harness = argument.removeprefix("--")
        if harness in HARNESS_DELETE:
            if index + 1 == len(arguments):
                return None
            targets.append((harness, arguments[index + 1]))
            index += 2
        elif argument.startswith("-"):
            return None
        else:
            targets.append(("claude", argument))
            index += 1
    return targets if len(targets) > 0 else None


def main() -> None:
    targets = parse_targets(sys.argv[1:])
    if targets is None:
        print(__doc__, file=sys.stderr)
        sys.exit(USAGE_ERROR)
    failed = False
    for harness, target in targets:
        try:
            if harness == "claude":
                purge(Path(target).expanduser().resolve())
            else:
                purge_session(harness, target)
        except PurgeError as error:
            print(f"probe-purge: {error}", file=sys.stderr)
            failed = True
    sys.exit(FAILED if failed else 0)


if __name__ == "__main__":
    main()
