#!/opt/homebrew/bin/python3
"""Usage: probe-purge [FOLDER | --codex THREAD_ID | --grok SESSION_ID]...
       probe-purge --expire-codex-worker-profiles

After the trial ends, --expire-codex-worker-profiles removes only the trial's
profile links. It leaves sessions and their history alone.

--codex and --grok clean up a Codex or Grok probe: they delete its session the
native way (codex delete --force, grok sessions delete), then close every Rex
tab on this host whose own program runs that session and wait for it to end.
Session-guard's record says which session a process runs, a fork or one started
without an id included; a process it does not know runs the session its command
resumes, or, when its command names none, the probe whose folder it alone works
in. The session must have started in a temporary folder. A probe whose
session is already gone still gets its tabs closed, when its program works in a
temporary folder. A process running the session anywhere else, such as one a
tab's own program started, is reported, never killed.

A FOLDER purges a throwaway Claude probe's Claude Code data: the transcripts of the sessions
started in FOLDER, their task lists, debug logs and file history, FOLDER's
project entry in ~/.claude.json and the prompts typed there. It runs claude
purge for that, which on its own also deletes the project entry of the git repo
around a folder and the transcripts of every project under it. So FOLDER must
sit in a temporary folder, outside every git repo but its own, and claude
purge's own plan must name nothing but FOLDER's data; otherwise probe-purge
deletes nothing and says why.

Before it touches a session, probe-purge has session-guard forget it, so ending
its process never brings the probe back. Afterward it has recall forget it, so
no line made up for a probe stays searchable.
"""

from __future__ import annotations

import ctypes
import ctypes.util
import json
import os
import re
import sqlite3
import stat
import struct
import subprocess
import sys
import tempfile
import time
from compression import zstd
from functools import cache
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
WORKER_PROFILE = re.compile(
    r"worker-([0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12})\.config\.toml"
)
WORKER_SETUP = Path.home() / ".local/share/dotfiles/current/scripts/setup"
MAX_SAFE_INTEGER = 9_007_199_254_740_991
CTL_KERN = 1
KERN_PROCARGS2 = 49
PROCESS_END_SECONDS = 5.0
PROCESS_POLL_SECONDS = 0.1
LIBC = ctypes.CDLL(ctypes.util.find_library("c"), use_errno=True)
sysctl = cast("Callable[..., int]", LIBC.sysctl)
proc_listallpids = cast("Callable[..., int]", LIBC.proc_listallpids)
PID_HEADROOM = 64
GUARD_RECORDS = Path(".config") / "session-guard" / "active-sessions.json"
RECALL = (
    Path(__file__).resolve().parents[1]
    / ".agents"
    / "skills"
    / "recall"
    / "scripts"
    / "recall.py"
)
RESUMES = {
    "codex": {"resume"},
    "grok": {"-r", "--resume", "-s", "--session-id"},
}
FORKS = {"fork", "--fork", "--fork-session"}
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
    found = NOTHING_FOUND not in plan
    if found:
        check_plan(folder, plan)
    unguard(
        [
            row
            for row in guard_rows("claude")
            if Path(cast("str", row["directory"])).resolve() == folder
        ]
    )
    if found:
        output = run_purge("--yes", str(folder))
        purged = PURGED.search(output)
        if purged is None:
            raise PurgeError(f"claude purge reported no purge for {folder}:\n{output}")
        print(f"probe-purge: {purged.group(0)}")
    else:
        print(f"probe-purge: nothing to purge for {folder}")
    forget_in_recall(str(folder), "claude")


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


def object_at(value: object, key: str) -> object:
    return (
        cast("dict[str, object]", value).get(key) if isinstance(value, dict) else None
    )


def first_line(rollout: Path) -> str:
    if rollout.suffix == ".zst":
        with zstd.open(rollout, "rt") as lines:
            return lines.readline()
    with rollout.open() as lines:
        return lines.readline()


def codex_folder(session: str) -> str | None:
    sessions = Path.home() / ".codex"
    rollouts = [
        *sessions.glob(f"sessions/**/rollout-*-{session}.jsonl*"),
        *sessions.glob(f"archived_sessions/rollout-*-{session}.jsonl*"),
    ]
    if len(rollouts) == 0:
        return None
    try:
        meta = parse_json(first_line(rollouts[0]))
    except json.JSONDecodeError, UnicodeDecodeError, zstd.ZstdError:
        meta = None
    folder = object_at(object_at(meta, "payload"), "cwd")
    if not isinstance(folder, str):
        raise PurgeError(
            f"{rollouts[0]} names no folder, so nothing shows that codex session {session} is a probe."
        )
    return folder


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
    path = Path(folder).resolve()
    if not any(path.is_relative_to(root) and path != root for root in TEMPORARY_ROOTS):
        raise PurgeError(
            f"{harness} session {session} started in {folder}, not in a temporary folder, so it is working history, not a probe."
        )


def runs_harness(harness: str, words: list[str]) -> bool:
    return any(Path(word).name == harness for word in words[:2])


def resumes(harness: str, session: str, words: list[str]) -> bool:
    if session not in words:
        return False
    before = set(words[: words.index(session)])
    return len(before & RESUMES[harness]) > 0 and len(before & FORKS) == 0


def guard_rows(harness: str) -> list[dict[str, object]]:
    records = Path.home() / GUARD_RECORDS
    if not records.exists():
        return []
    rows = cast("list[dict[str, object]]", parse_json(records.read_text()))
    return [row for row in rows if row["tool"] == harness]


def guarded_sessions(harness: str) -> dict[int, str]:
    return {
        cast("int", row["pid"]): cast("str", row["session_id"])
        for row in guard_rows(harness)
    }


def unguard(rows: list[dict[str, object]]) -> None:
    for row in rows:
        result = subprocess.run(
            ["session-guard", "forget", str(row["pid"])],
            capture_output=True,
            text=True,
            check=False,
        )
        if result.returncode != 0:
            raise PurgeError(
                f"session-guard would bring {row['session_id']} back, so nothing was deleted: {result.stderr.strip()}"
            )


def forget_in_recall(target: str, harness: str, *narrowing: str) -> None:
    result = subprocess.run(
        [str(RECALL), "--forget", target, "--source", harness, *narrowing],
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        raise PurgeError(f"recall still holds {target}: {result.stderr.strip()}")
    for line in result.stdout.splitlines():
        print(f"probe-purge: recall: {line}")


def works_in(pid: int, folder: str) -> bool:
    listed = subprocess.run(
        ["/usr/sbin/lsof", "-a", "-p", str(pid), "-d", "cwd", "-Fn"],
        capture_output=True,
        text=True,
        check=False,
    )
    return f"n{Path(folder).resolve()}" in listed.stdout.splitlines()


def session_processes(
    harness: str, session: str, folder: str | None
) -> dict[int, str | None]:
    guarded = guarded_sessions(harness)
    running: dict[int, str | None] = {}
    unnamed: dict[int, str | None] = {}
    for pid in all_pids():
        words, environment = read_arguments(pid)
        if not runs_harness(harness, words):
            continue
        if (
            guarded[pid] == session
            if pid in guarded
            else resumes(harness, session, words)
        ):
            running[pid] = environment.get("REX_BLOCK")
        elif pid not in guarded and not any(map(SESSION_ID.match, words)):
            unnamed[pid] = environment.get("REX_BLOCK")
    if len(running) > 0 or folder is None:
        return running
    alone = {pid: block for pid, block in unnamed.items() if works_in(pid, folder)}
    if len(alone) > 1:
        raise PurgeError(
            f"{harness} runs in pids {', '.join(map(str, sorted(alone)))} in {folder}, and nothing tells which runs {session}, so nothing was deleted or closed."
        )
    return alone


@cache
def rex() -> str:
    found = subprocess.run(["rex-path"], capture_output=True, text=True, check=False)
    if found.returncode != 0:
        raise PurgeError("rex-path found no Rex on this Mac, so no tab can be closed.")
    return found.stdout.strip()


def folder_in_front(pid: int, block: str) -> str | None:
    """The working folder of PID when it is the Rex tab's own foreground program, or None when it is not."""
    asked = subprocess.run(
        [rex(), "block", "call", "-s", block, "-b", block, "process"],
        capture_output=True,
        text=True,
        check=False,
    )
    if asked.returncode != 0:
        return None
    foreground = object_at(parse_json(asked.stdout), "foreground")
    folder = object_at(foreground, "cwd")
    in_front = object_at(foreground, "pid") == pid
    return folder if in_front and isinstance(folder, str) else None


def wait_for_end(harness: str, pids: list[int]) -> list[int]:
    deadline = time.monotonic() + PROCESS_END_SECONDS
    while True:
        alive = [pid for pid in pids if runs_harness(harness, read_arguments(pid)[0])]
        if len(alive) == 0 or time.monotonic() >= deadline:
            return alive
        time.sleep(PROCESS_POLL_SECONDS)


def close_tab(harness: str, session: str, block: str) -> None:
    result = subprocess.run(
        [rex(), "block", "close", "-s", block, block],
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        raise PurgeError(
            f"could not close Rex tab {block} running {harness} {session}: {result.stderr.strip()}"
        )
    print(f"probe-purge: closed Rex tab {block}")


def delete_session(harness: str, session: str) -> None:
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


def remove_worker_profiles(session: str | None) -> None:
    target = WORKER_SETUP / "codex-worker.config.toml"
    home = Path.home() / ".codex"
    if not home.exists():
        return
    for link in home.iterdir():
        match = WORKER_PROFILE.fullmatch(link.name)
        if match is None or (session is not None and match[1] != session):
            continue
        metadata = link.lstat()
        if (
            stat.S_ISLNK(metadata.st_mode)
            and metadata.st_size == len(os.fsencode(target))
            and link.readlink() == target
        ):
            link.unlink()
            print(f"probe-purge: removed {link}")


def expire_worker_profiles() -> None:
    deadline = WORKER_SETUP / "codex-worker-until"
    value = deadline.read_text().strip()
    if (
        re.fullmatch(r"[0-9]{1,16}", value) is None
        or not 0 < int(value) <= MAX_SAFE_INTEGER
    ):
        raise PurgeError(f"Expected positive epoch seconds in {deadline}")
    if time.time() < int(value):
        raise PurgeError(f"The trial has not reached the cutoff in {deadline}")
    remove_worker_profiles(None)


def purge_session(harness: str, session: str) -> None:
    if SESSION_ID.match(session) is None:
        raise PurgeError(f"{session} is not a {harness} session id")
    folder = SESSION_FOLDER[harness](session)
    running = session_processes(harness, session, folder)
    tabs: dict[int, str] = {}
    for pid, block in running.items():
        in_front = None if block is None else folder_in_front(pid, block)
        if block is not None and in_front is not None:
            tabs[pid] = block
            if folder is None:
                check_probe(harness, session, in_front)
    tracked = [row for row in guard_rows(harness) if row["session_id"] == session]
    if folder is None:
        print(f"probe-purge: {harness} session {session} is already gone")
        unguard(tracked)
        for root in TEMPORARY_ROOTS:
            forget_in_recall(session, harness, "--project", str(root))
    else:
        check_probe(harness, session, folder)
        unguard(tracked)
        delete_session(harness, session)
        forget_in_recall(session, harness)
    finish_processes(harness, session, running, tabs)
    if harness == "codex" and folder is not None:
        remove_worker_profiles(session)


def finish_processes(
    harness: str, session: str, running: dict[int, str | None], tabs: dict[int, str]
) -> None:
    if len(running) == 0:
        print("probe-purge: found no process running it")
        return
    for block in sorted(set(tabs.values())):
        close_tab(harness, session, block)
    elsewhere = sorted(running.keys() - tabs.keys())
    if len(elsewhere) > 0:
        raise PurgeError(
            f"{harness} {session} still runs in pid {elsewhere[0]}, which is not a Rex tab's own program, so probe-purge left it running."
        )
    alive = wait_for_end(harness, list(running))
    if len(alive) > 0:
        raise PurgeError(f"{harness} {session} still runs in pid {alive[0]}.")
    print(f"probe-purge: {harness} {session} has ended")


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
    if sys.argv[1:] == ["--expire-codex-worker-profiles"]:
        try:
            expire_worker_profiles()
        except (PurgeError, OSError, UnicodeError) as error:
            sys.exit(f"probe-purge: {error}")
        return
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
        except (PurgeError, OSError) as error:
            print(f"probe-purge: {error}", file=sys.stderr)
            failed = True
    sys.exit(FAILED if failed else 0)


if __name__ == "__main__":
    main()
