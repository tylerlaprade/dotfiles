#!/opt/homebrew/bin/python3
"""Usage: heavy COMMAND [ARGUMENT...]

Runs a memory-heavy command, such as a build, a test suite or a model, once
one of this Mac's heavy-job slots is free and enough memory is free, and
waits until then, saying once what it waits on. It exits as the command
does. A command run from inside a heavy job starts at once.

The Mac has one slot per 8 GB of memory. A job starts while at least 15% of
memory is free, by the kernel's own count (kern.memorystatus_level, the free
percentage memory_pressure prints), which leaves out wired and compressed
memory. Each slot is a file in the per-user cache folder, locked while its
job runs and naming the job's process group, so a brake can stop the job
and resume it.
"""

from __future__ import annotations

import ctypes
import fcntl
import json
import os
import select
import shlex
import signal
import subprocess
import sys
import time
from contextlib import closing, suppress
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, NoReturn, cast

if TYPE_CHECKING:
    from collections.abc import Callable
    from types import FrameType

type JSON = dict[str, object]

parse_json: Callable[[bytes], object] = json.loads

# Python has no name for _CS_DARWIN_USER_CACHE_DIR. Unlike $TMPDIR, it is the same folder in every environment.
DARWIN_USER_CACHE_DIR = 65538
USER_CACHE = os.confstr(DARWIN_USER_CACHE_DIR)
if USER_CACHE is None or USER_CACHE == "":
    sys.exit("heavy: confstr has no user cache folder")
SLOTS = Path(USER_CACHE) / "heavy"
MEMORY_PER_SLOT = 8 << 30
START_FREE_PERCENT = 15
POLL_SECONDS = 2
INSIDE_JOB = "HEAVY_JOB"
FORWARDED = (signal.SIGHUP, signal.SIGINT, signal.SIGQUIT, signal.SIGTERM)
UNCATCHABLE = (signal.SIGKILL, signal.SIGSTOP)
COMMAND_NOT_FOUND = 127
COMMAND_NOT_EXECUTABLE = 126
SIGNAL_EXIT_BASE = 128
USAGE_ERROR = 2

LIBC = ctypes.CDLL(None, use_errno=True)
sysctlbyname = cast(
    "Callable[[bytes, object, object, object, int], int]", LIBC.sysctlbyname
)


def kernel_number(name: str) -> int:
    value = ctypes.c_uint64()
    size = ctypes.c_size_t(ctypes.sizeof(value))
    if (
        sysctlbyname(name.encode(), ctypes.byref(value), ctypes.byref(size), None, 0)
        != 0
    ):
        raise OSError(ctypes.get_errno(), f"sysctl {name} failed")
    return value.value


def free_memory_percent() -> int:
    return kernel_number("kern.memorystatus_level")


def slot_count() -> int:
    return max(1, kernel_number("hw.memsize") // MEMORY_PER_SLOT)


def take_slot() -> int | None:
    SLOTS.mkdir(mode=0o700, parents=True, exist_ok=True)
    for number in range(slot_count()):
        slot = os.open(SLOTS / f"slot-{number}", os.O_RDWR | os.O_CREAT, 0o600)
        try:
            fcntl.lockf(slot, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            os.close(slot)
            continue
        os.ftruncate(slot, 0)
        return slot
    return None


def described(record: JSON) -> str:
    started = record.get("started")
    since = (
        datetime.fromisoformat(started).astimezone().strftime("%H:%M")
        if isinstance(started, str)
        else "?"
    )
    return f"`{record.get('command')}` in {record.get('folder')} since {since}"


def busy_slots() -> str:
    jobs: list[str] = []
    for slot in sorted(SLOTS.glob("slot-*")):
        try:
            record = parse_json(slot.read_bytes())
        except OSError, ValueError:
            jobs.append("a job waiting for memory")
            continue
        if isinstance(record, dict):
            jobs.append(described(cast("JSON", record)))
    return "; ".join(jobs)


def wait_for_turn() -> int:
    said: set[str] = set()

    def say_once(reason: str, text: str) -> None:
        if reason not in said:
            said.add(reason)
            print(f"heavy: {text}", file=sys.stderr, flush=True)

    slot = None
    while True:
        slot = take_slot() if slot is None else slot
        if slot is None:
            say_once(
                "slot",
                f"waiting for a free slot; this Mac runs {slot_count()} heavy job(s) at a time: {busy_slots()}",
            )
        else:
            free = free_memory_percent()
            if free >= START_FREE_PERCENT:
                return slot
            say_once(
                "memory",
                f"waiting for memory: {free}% is free, and a heavy job starts at {START_FREE_PERCENT}%",
            )
        time.sleep(POLL_SECONDS)


def forward(group: int, signum: int) -> None:
    with suppress(ProcessLookupError):
        os.killpg(group, signum)
        os.killpg(group, signal.SIGCONT)


def exit_as(status: int) -> NoReturn:
    if status >= 0:
        sys.exit(status)
    signum = signal.Signals(-status)
    if signum not in UNCATCHABLE:
        signal.signal(signum, signal.SIG_DFL)
    os.kill(os.getpid(), signum)
    sys.exit(SIGNAL_EXIT_BASE + signum)


def wait_for_exit(pid: int) -> None:
    exits = select.kevent(
        pid, select.KQ_FILTER_PROC, select.KQ_EV_ADD, select.KQ_NOTE_EXIT
    )
    with closing(select.kqueue()) as queue, suppress(ProcessLookupError):
        queue.control([exits], 1)


def run(command: list[str], slot: int) -> int:
    try:
        job = subprocess.Popen(
            command, env=os.environ | {INSIDE_JOB: "1"}, process_group=0
        )
    except FileNotFoundError:
        print(f"heavy: command not found: {command[0]}", file=sys.stderr)
        return COMMAND_NOT_FOUND
    except PermissionError:
        print(f"heavy: permission denied: {command[0]}", file=sys.stderr)
        return COMMAND_NOT_EXECUTABLE

    def forward_to_job(signum: int, _frame: FrameType | None) -> None:
        forward(job.pid, signum)

    for signum in FORWARDED:
        signal.signal(signum, forward_to_job)
    record = {
        "gate": os.getpid(),
        "group": job.pid,
        "started": datetime.now(UTC).isoformat(),
        "command": shlex.join(command),
        "folder": str(Path.cwd()).replace(str(Path.home()), "~", 1),
    }
    os.pwrite(slot, json.dumps(record).encode(), 0)
    wait_for_exit(job.pid)
    os.ftruncate(slot, 0)
    return job.wait()


def main() -> None:
    signal.signal(signal.SIGINT, signal.SIG_DFL)
    command = sys.argv[1:]
    if len(command) == 0:
        print(__doc__, file=sys.stderr)
        sys.exit(USAGE_ERROR)
    if INSIDE_JOB in os.environ:
        try:
            os.execvp(command[0], command)
        except FileNotFoundError:
            print(f"heavy: command not found: {command[0]}", file=sys.stderr)
            sys.exit(COMMAND_NOT_FOUND)
    exit_as(run(command, wait_for_turn()))


if __name__ == "__main__":
    main()
