#!/opt/homebrew/bin/python3
"""Usage: heavy COMMAND [ARGUMENT...]

Runs a memory-heavy command, such as a build, a test suite or a model, once
one of this Mac's heavy-job slots is free and enough memory is free, and
waits until then, saying once what it waits on. It exits as the command
does. A command run from inside a heavy job starts at once.

The Mac has one slot per 8 GB of memory. A job starts while at least 15% of
memory is free, by the kernel's own count (kern.memorystatus_level, the free
percentage memory_pressure prints), which leaves out wired and compressed
memory. A `cargo run` or `swift run` holds its slot only while it builds, then
becomes the program outside the gate, so a server started that way never
holds up other builds. Each slot is a file in the per-user cache folder, locked while its
job runs and naming the job's process group, so a brake can stop the job
and resume it.

Jobs take slots in the order they arrive. Each takes the next numbered place
in line, a file beside the slots that it keeps locked until it starts, and
only the job with the earliest place still held takes a free slot; it keeps
its place while it waits for memory. A job that dies waiting, whether it is
killed or its terminal closes, leaves its place unlocked, and the next job in
line clears it.

On a Mac with more than one slot, each job gets its share of the cores, the
core count divided by the slots, since the tools it runs default to every
core. heavy passes that share to each tool that takes a job count, unless the
command or its environment already names one: CARGO_BUILD_JOBS,
RUST_TEST_THREADS, NEXTEST_TEST_THREADS, VITEST_MAX_WORKERS,
PYTEST_XDIST_AUTO_NUM_WORKERS and GOFLAGS' -p in the job's environment, and
flags for the tools that read none: xcodebuild's -jobs and
-maximum-parallel-testing-workers, swift build, test and run's --jobs (and
--num-workers with --parallel), node --test's --test-concurrency, jest's
--maxWorkers and playwright test's --workers. A one-slot Mac gives its one job
every core, so heavy changes nothing there.
"""

from __future__ import annotations

import ctypes
import fcntl
import json
import os
import select
import shlex
import shutil
import signal
import subprocess
import sys
import time
from contextlib import closing, suppress
from datetime import UTC, datetime
from itertools import islice, takewhile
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
WAITING_PREFIX = "waiting-"
JOINING_PREFIX = "joining-"
LINE = "line"
RUN_SUBCOMMANDS = {"cargo": {"run", "r"}, "swift": {"run"}}
SWIFT_OPTIONS_WITH_VALUE = {
    "-c",
    "--configuration",
    "--package-path",
    "--scratch-path",
    "--build-path",
    "--arch",
    "--sdk",
    "--triple",
}
JOB_COUNT_VARIABLES = (
    "CARGO_BUILD_JOBS",
    "RUST_TEST_THREADS",
    "NEXTEST_TEST_THREADS",
    "PYTEST_XDIST_AUTO_NUM_WORKERS",
)
VITEST_JOBS = "VITEST_MAX_WORKERS"
VITEST_JOB_FLAGS = ("--maxWorkers", "--max-workers")
GO_FLAGS = "GOFLAGS"
GO_JOB_FLAG = "-p"
SWIFT_JOB_SUBCOMMANDS = {"build", "test", "run"}
RUNNERS = {
    "npx",
    "bunx",
    "pnpx",
    "pnpm",
    "npm",
    "yarn",
    "uv",
    "uvx",
    "xcrun",
    "exec",
    "dlx",
    "run",
}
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


def core_count() -> int:
    return kernel_number("hw.logicalcpu")


def job_share() -> int | None:
    slots = slot_count()
    return None if slots == 1 else max(1, core_count() // slots)


def names_option(words: list[str], *options: str) -> bool:
    return any(
        word == option
        or word.startswith(f"{option}=")
        or (word.startswith(option) and word[len(option) :].isdigit())
        for word in words
        for option in options
    )


def xcodebuild_flags(rest: list[str], count: str) -> tuple[int, list[str]] | None:
    flags = [] if names_option(rest, "-jobs") else ["-jobs", count]
    if not names_option(
        rest, "-parallel-testing-worker-count", "-maximum-parallel-testing-workers"
    ):
        flags += ["-maximum-parallel-testing-workers", count]
    return 0, flags


def swift_flags(rest: list[str], count: str) -> tuple[int, list[str]] | None:
    if rest[:1] == [] or rest[0] not in SWIFT_JOB_SUBCOMMANDS:
        return None
    flags = [] if names_option(rest, "-j", "--jobs") else ["--jobs", count]
    if (
        rest[0] == "test"
        and "--parallel" in rest
        and not names_option(rest, "--num-workers")
    ):
        flags += ["--num-workers", count]
    return 1, flags


def node_flags(rest: list[str], count: str) -> tuple[int, list[str]] | None:
    options = list(takewhile(lambda word: word.startswith("-"), rest))
    if "--test" not in options or names_option(options, "--test-concurrency"):
        return None
    return 0, [f"--test-concurrency={count}"]


def jest_flags(rest: list[str], count: str) -> tuple[int, list[str]] | None:
    if names_option(rest, "--maxWorkers", "--max-workers", "-w"):
        return None
    return 0, [f"--maxWorkers={count}"]


def playwright_flags(rest: list[str], count: str) -> tuple[int, list[str]] | None:
    if rest[:1] != ["test"] or names_option(rest, "--workers", "-j"):
        return None
    return 1, [f"--workers={count}"]


JOB_FLAGS: dict[str, Callable[[list[str], str], tuple[int, list[str]] | None]] = {
    "xcodebuild": xcodebuild_flags,
    "swift": swift_flags,
    "node": node_flags,
    "jest": jest_flags,
    "playwright": playwright_flags,
}


def with_job_flags(command: list[str], share: int) -> list[str]:
    tool = next(
        (
            index
            for index, word in enumerate(command)
            if not word.startswith("-") and Path(word).name not in RUNNERS
        ),
        None,
    )
    if tool is None or Path(command[tool]).name not in JOB_FLAGS:
        return command
    rest = command[tool + 1 :]
    placed = JOB_FLAGS[Path(command[tool]).name](rest, str(share))
    if placed is None:
        return command
    skipped, flags = placed
    at = tool + 1 + skipped
    return [*command[:at], *flags, *command[at:]]


def job_environment(command: list[str], share: int) -> dict[str, str]:
    count = str(share)
    environment = {
        name: count for name in JOB_COUNT_VARIABLES if name not in os.environ
    }
    if VITEST_JOBS not in os.environ and not names_option(command, *VITEST_JOB_FLAGS):
        environment[VITEST_JOBS] = count
    go_flags = os.environ.get(GO_FLAGS, "")
    if not names_option(go_flags.split(), GO_JOB_FLAG):
        environment[GO_FLAGS] = f"{go_flags} {GO_JOB_FLAG}={count}".strip()
    return environment


def within_share(command: list[str]) -> tuple[list[str], dict[str, str]]:
    share = job_share()
    if share is None:
        return command, {}
    capped = with_job_flags(command, share)
    return capped, job_environment(capped, share)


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


def job_record(command: list[str]) -> JSON:
    return {
        "started": datetime.now(UTC).isoformat(),
        "command": shlex.join(command),
        "folder": str(Path.cwd()).replace(str(Path.home()), "~", 1),
    }


def described(record: JSON) -> str:
    started = record.get("started")
    since = (
        f"{datetime.fromisoformat(started).astimezone():%H:%M}, "
        f"{(datetime.now(UTC) - datetime.fromisoformat(started)).total_seconds() / 60:.0f} min ago"
        if isinstance(started, str)
        else "?"
    )
    return f"`{record.get('command')}` in {record.get('folder')} since {since}"


def running_jobs() -> str:
    jobs: list[str] = []
    for slot in sorted(SLOTS.glob("slot-*")):
        try:
            record = parse_json(slot.read_bytes())
        except OSError, ValueError:
            continue
        if isinstance(record, dict):
            jobs.append(described(cast("JSON", record)))
    return "; ".join(jobs)


def place_in_line(ticket: int) -> Path:
    return SLOTS / f"{WAITING_PREFIX}{ticket}"


def tickets_in_line() -> list[int]:
    return [
        int(number)
        for entry in SLOTS.iterdir()
        if entry.name.startswith(WAITING_PREFIX)
        and (number := entry.name.removeprefix(WAITING_PREFIX)).isdigit()
    ]


def join_line(command: list[str]) -> tuple[int, int]:
    SLOTS.mkdir(mode=0o700, parents=True, exist_ok=True)
    line = os.open(SLOTS / LINE, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.lockf(line, fcntl.LOCK_EX)
        ticket = 1 + max(tickets_in_line(), default=0)
        joining = SLOTS / f"{JOINING_PREFIX}{os.getpid()}"
        mark = os.open(joining, os.O_RDWR | os.O_CREAT | os.O_TRUNC, 0o600)
        fcntl.lockf(mark, fcntl.LOCK_EX)
        os.write(mark, json.dumps(job_record(command)).encode())
        joining.rename(place_in_line(ticket))
    finally:
        os.close(line)
    return mark, ticket


def still_in_line(place: Path) -> bool:
    try:
        mark = os.open(place, os.O_RDWR)
    except FileNotFoundError:
        return False
    try:
        fcntl.lockf(mark, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return True
    else:
        place.unlink(missing_ok=True)
        return False
    finally:
        os.close(mark)


def jobs_ahead(ticket: int) -> int:
    return sum(
        still_in_line(place_in_line(earlier))
        for earlier in tickets_in_line()
        if earlier < ticket
    )


def wait_for_turn(command: list[str]) -> int:
    mark, ticket = join_line(command)
    try:
        return wait_in_line(ticket)
    finally:
        place_in_line(ticket).unlink(missing_ok=True)
        os.close(mark)


def wait_in_line(ticket: int) -> int:
    said: set[str] = set()

    def say_once(reason: str, text: str) -> None:
        if reason not in said:
            said.add(reason)
            print(f"heavy: {text}", file=sys.stderr, flush=True)

    slot = None
    ahead = 0
    while True:
        if slot is None:
            ahead = jobs_ahead(ticket)
            slot = take_slot() if ahead == 0 else None
        if slot is None:
            behind = f" behind {ahead} earlier job(s)" if ahead > 0 else ""
            running = running_jobs()
            say_once(
                "slot",
                f"waiting for a free slot{behind}; this Mac runs {slot_count()} heavy job(s) at a time"
                + (f": {running}" if running != "" else ""),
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
    command, environment = within_share(command)
    try:
        job = subprocess.Popen(
            command,
            env=os.environ | environment | {INSIDE_JOB: "1"},
            process_group=0,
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
    record = {"gate": os.getpid(), "group": job.pid, **job_record(command)}
    os.pwrite(slot, json.dumps(record).encode(), 0)
    wait_for_exit(job.pid)
    os.ftruncate(slot, 0)
    return job.wait()


def build_for_run(command: list[str]) -> list[str] | None:
    run_words = RUN_SUBCOMMANDS.get(Path(command[0]).name)
    if run_words is None:
        return None
    if Path(command[0]).name == "swift":
        if command[1:2] != ["run"]:
            return None
        options: list[str] = []
        rest = iter(command[2:])
        for word in rest:
            if not word.startswith("-"):
                break
            options.append(word)
            if word in SWIFT_OPTIONS_WITH_VALUE:
                options.extend(list(islice(rest, 1)))
        return [command[0], "build", *options]
    for index, word in enumerate(command[1:], 1):
        if word.startswith(("-", "+")):
            continue
        if word not in run_words:
            return None
        arguments = command[index + 1 :]
        build_arguments = (
            arguments[: arguments.index("--")] if "--" in arguments else arguments
        )
        return [*command[:index], "build", *build_arguments]
    return None


def replace_with(command: list[str], environment: dict[str, str]) -> NoReturn:
    try:
        os.execvpe(command[0], command, os.environ | environment)
    except FileNotFoundError:
        print(f"heavy: command not found: {command[0]}", file=sys.stderr)
        sys.exit(COMMAND_NOT_FOUND)


def main() -> None:
    signal.signal(signal.SIGINT, signal.SIG_DFL)
    command = sys.argv[1:]
    if len(command) == 0:
        print(__doc__, file=sys.stderr)
        sys.exit(USAGE_ERROR)
    if command[0] in {"-h", "--help"}:
        print(__doc__)
        sys.exit(0)
    if shutil.which(command[0]) is None:
        print(f"heavy: command not found: {command[0]}", file=sys.stderr)
        sys.exit(COMMAND_NOT_FOUND)
    if INSIDE_JOB in os.environ:
        replace_with(*within_share(command))
    build = build_for_run(command)
    if build is None:
        exit_as(run(command, wait_for_turn(command)))
    slot = wait_for_turn(build)
    status = run(build, slot)
    os.close(slot)
    if status != 0:
        exit_as(status)
    replace_with(command, {})


if __name__ == "__main__":
    main()
