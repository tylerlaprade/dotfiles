#!/opt/homebrew/bin/python3
"""Usage: heavy [--alone [--pending]] [--for-tyler] [--pre-push] COMMAND [ARGUMENT...]
       heavy --timed COMMAND [ARGUMENT...]
       heavy [OPTION...] --simulator DEVICE COMMAND [ARGUMENT...]
       heavy --promote PID
       heavy --waits SINCE [UNTIL]

Runs a memory-heavy command, such as a build, a test suite or a model, once
enough memory is free, and waits until then, saying once what it waits on. It
exits as the command does. A command run from inside a heavy job starts at
once.

Any number of heavy jobs run at once, and each tool uses its own default for
how many cores it takes. Jobs start one at a time: the next waits until the
newest has run for SETTLE_SECONDS, about when a build reaches most of its peak
memory. New jobs wait while the short Mach load is at least three times the
core count. If that lasts ten seconds, memory-watch pauses the busiest eligible
job using at least half a core until load falls or thirty seconds pass. Critical memory pressure and jobs
stopped for memory, or by something other than memory-watch, also delay starts. On the agent Mac, which is meant to
stay plugged in, no job starts while it runs on battery at LOW_BATTERY_PERCENT or less, not even one Tyler waits on. Warn pressure does not hold jobs back, since a Mac with many agent
sessions open sits at warn with memory to spare.

Jobs start in the order they arrived. Each takes the next numbered place in
line, a file in the per-user cache folder that it keeps locked until it
starts, and starts only when no earlier place is still held, so jobs waiting
for memory, or for a job that runs alone, start in turn. A job that dies
waiting, whether it is killed or its terminal closes, leaves its place
unlocked, and the next job in line clears it.

A job that waited over a minute to start leaves one line in
~/Library/Logs/heavy.log: how long it waited, and how many seconds of that on
each cause, naming the job and folder when one ran alone or was stopped.

With --alone, a job waits for a moment when no heavy job runs and none that
Tyler waits on is in line. For ALONE_PATIENCE_SECONDS new jobs start as usual.
Then it takes a place in line ahead of every job but the ones Tyler waits on,
so no new job starts, and the ones running get ALONE_DRAIN_SECONDS to end.
After that it keeps a file named quiet-<pid> locked until it ends, and
memory-watch pauses every job still running, except a pre-push check or light timed job, while
such a file is held. Other jobs waiting to run alone join it in line until
then, and run one after another in the same quiet stretch. A series of
benchmarks waits once when one script runs them all under one --alone. A job
that holds the line for ALONE_HOLD_SECONDS and still can't start, or that finds
Tyler waiting on another, lets every job go on and tries again. One that Tyler
waits on asks for quiet at once.

Once it runs, only a job Tyler waits on starts beside it, and memory-watch
pauses the job that runs alone until that one ends. A job paused that way hears
so when it ends, since its timings are wrong. Running jobs hold a shared lock on
the gate file, except while they stand stopped, and a job that runs alone holds
it exclusively.

The Homebrew upgrade runs alone too, since it replaces libraries under the
programs using them, and is never paused, since a pause would leave them half
replaced. It runs with --pending, and does not wait: when a heavy job runs, it leaves
a pending mark, says so and exits 75, and the next heavy job to end with no
other running and none waiting starts it in the background, logging to
~/Library/Logs/heavy.log. After a day (22 hours overnight), new jobs wait
for it while running jobs finish, except pre-push checks and jobs Tyler waits on.
Each run alone records when it ran and how it ended.

When HEAVY_PENDING_LAUNCHER holds a command, the pending mark keeps it and the
later start runs behind it, as `LAUNCHER VAR=value... heavy --alone --pending
COMMAND`, so a launcher such as `env` that hands the job to another program
still hands over the one that starts later.

Wrap the build or test inside an agent session. A priority wrapper around
codex exec, codex app-server or claude -p can hold up its own work.

With --for-tyler, for a job Tyler waits on, the job waits only for critical
memory pressure, a nearly empty battery and for earlier jobs Tyler waits on, of which
FOR_TYLER_AT_ONCE run at a time. A job paused because memory is strained makes
room for it, so it doesn't wait for that one. Its record says Tyler waits on it, so memory-watch never
pauses it, and while it runs moves every other job, except a pre-push check or light timed job, to
macOS's background state, which keeps them to the efficiency cores. They go back
the moment it ends. One that fails after that hears it was slowed.

Run heavy --waits SINCE [UNTIL], two ISO times, to sum up the waits in LOG that began between them, as a line of JSON for
each day and one for all. clock_hours is how long at least one job waited, so a stall counts once. job_hours and its
causes count it once for each job in line. Only a wait of over LOGGED_WAIT_SECONDS counts as one. Jobs that started
sooner have been logged since January 1, 2027, so before then starts_within_a_minute says nothing.

Run heavy --promote PID with the heavy process ID from the wait message to
mark a job already in line for Tyler. It keeps its original place among marked
jobs. The session asking for promotion must also be one Tyler waits on.

--for-tyler counts only while Tyler waits: his newest message in the session
that runs the job, or in one that started it, is newer than that session's last
final reply. A message another session passed on for him counts as his. Agents'
lib/awaited.py works that out. Otherwise the job runs as an ordinary one, and
heavy says so. When it can't be worked out, the mark counts,
since slowing Tyler down is the worse mistake.

Use --timed on the outer test command, including a test that starts a server.
For a standalone server, wrap only its build. A timed test waits its ordinary
turn. Memory-watch spares it from processor pauses, quiet requests and
slowdowns until it and its children reach half a core or a sixteenth of RAM.
Strained memory can still pause it. A paused timed run exits 75 and reports
how long it stood still.

With --pre-push, which push-tests.py gives the checks it runs before a push,
the job's record says so, and memory-watch never pauses it for processor
overload, since its tests are timed. Strained memory can still pause it.
HEAVY_STARTED gives each job the start time its record holds, so a job can find
itself in memory-watch's record of what it paused.

One job at a time may use a simulator. An `xcodebuild test` with a Simulator
destination counts by itself, and runs one simulator with no parallel clones.
A script that boots one goes under --simulator, the last option, with the name
or UDID of the one device it boots. A name two devices share needs the UDID. A
simulator test inside a heavy job that doesn't hold its device is refused. The job waits for the simulator before
it takes a place in line, so jobs that need none pass it.
scripts/simulator_hold.py keeps the lock until the job ends or heavy is killed.
It then ends whatever is left of the job and shuts that device down, unless the
device already ran when the job started. No other device is touched. A pause
for anything but processor overload, or a stop of LONGEST_BRIEF_PAUSE_SECONDS,
ends the job, since its simulator would go on using memory, and heavy exits
75: run it again. HEAVY_SIMULATOR gives the job its device's UDID.

Every other job runs at a lower CPU priority (nice 10), so a pile of builds
yields the CPU to the apps Tyler is using, such as Hex, instead of holding a
limit on how many run.

A `cargo run` or `swift run` goes through the gate only while it builds, then
becomes the program outside it, so a server started that way never holds up a
job that runs alone.

Each running job keeps a record, a file named slot-<pid> beside the line,
locked while the job runs and naming its command, folder, start time and
process group, so the stuck scan can name what runs and memory-watch can pause
a job and resume it. When the job stops or continues, heavy says so on stderr,
naming memory-watch when its record of paused jobs lists the job, so the session
running it knows a paused job resumes by itself and needn't kill it. A job
stopped by anything else keeps its slot, since its memory comes back into use
when it resumes, and heavy names it to every waiting job with the time it
stopped, which is the modification time of its record, 0 until then. When a job
that was stopped fails, heavy ends by saying how long it stood still, since a
live server or browser it talks to keeps its own clock and times out meanwhile.

While a job runs, heavy keeps the Mac from sleeping when it sits idle, on battery too (`caffeinate -i`, tied to
heavy's own process), so a job nobody is watching, such as a review Tyler waits on, is not cut off when the Mac goes
quiet. Closing the lid still sleeps it. The hold ends the moment the job ends or is paused, and a paused job gets
it back when it resumes. When heavy is killed, the hold ends with it.
"""

from __future__ import annotations

import ctypes
import fcntl
import importlib
import json
import os
import re
import select
import shlex
import shutil
import signal
import subprocess
import sys
import time
from contextlib import closing, contextmanager, nullcontext, suppress
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from functools import cache
from itertools import islice, pairwise
from pathlib import Path
from typing import TYPE_CHECKING, NoReturn, Protocol, TypedDict, Unpack, cast

if TYPE_CHECKING:
    from collections.abc import Callable, Generator, Iterable, Iterator
    from types import FrameType

type JSON = dict[str, object]

parse_json: Callable[[bytes], object] = json.loads

# Python has no name for _CS_DARWIN_USER_CACHE_DIR. Unlike $TMPDIR, it is the same folder in every environment.
DARWIN_USER_CACHE_DIR = 65538
USER_CACHE = os.confstr(DARWIN_USER_CACHE_DIR)
if USER_CACHE is None or USER_CACHE == "":
    sys.exit("heavy: confstr has no user cache folder")
SLOTS = Path(USER_CACHE) / "heavy"
CRITICAL_PRESSURE = 4
LOW_BATTERY_PERCENT = 20
# Measured on the Pro on Dec 4: of 31 heavy jobs, half reached 80% of their peak memory within 6 s, and the middle
# one of those over 0.6 GiB within about 20 s. Builds that peak at link time, 50 to 120 s in, are left to the pressure
# check, since waiting that long between starts would stall every queue.
SETTLE_SECONDS = 20
SHOWN_CHARACTERS = 160
BACKGROUND_NICENESS = 10
POLL_SECONDS = 2
LOGGED_WAIT_SECONDS = 60
INSIDE_JOB = "HEAVY_JOB"
JOB_STARTED = "HEAVY_STARTED"
HOLDS_SIMULATOR = "HEAVY_SIMULATOR"
SIMULATOR_LOCK = "simulator"
SIMULATOR_HOLD = Path(__file__).resolve().parent / "simulator_hold.py"
SIMULATOR_TESTS = {"test", "test-without-building"}
LONGEST_BRIEF_PAUSE_SECONDS = 60
ONE_SIMULATOR = {
    "-parallel-testing-enabled": "NO",
    "-maximum-concurrent-test-simulator-destinations": "1",
}
ALONE_PATIENCE_SECONDS = 300
ALONE_DRAIN_SECONDS = 60
ALONE_HOLD_SECONDS = 120
MARKED = b'{"forTyler": true'
WAITING_PREFIX = "waiting-"
JOINING_PREFIX = "joining-"
LINE = "line"
GATE = "gate"
# The stuck scan finds each running job's record by this name.
RECORD_PREFIX = "slot-"
WRITING_PREFIX = "writing-"
NEVER_STOPPED = 0
QUIET_PREFIX = "quiet-"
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
FORWARDED = (signal.SIGHUP, signal.SIGINT, signal.SIGQUIT, signal.SIGTERM)
UNCATCHABLE = (signal.SIGKILL, signal.SIGSTOP)
CRASH_SIGNALS = (
    signal.SIGABRT,
    signal.SIGBUS,
    signal.SIGFPE,
    signal.SIGILL,
    signal.SIGSEGV,
    signal.SIGSYS,
    signal.SIGTRAP,
)
COMMAND_NOT_FOUND = 127
COMMAND_NOT_EXECUTABLE = 126
SIGNAL_EXIT_BASE = 128
# Python's select names no NOTE_SIGNAL; this is its value in macOS's sys/event.h.
NOTE_SIGNAL = 0x08000000
OVERLOADED = "processor overload"
STRAINED = "memory is strained"
FOR_TYLER = "a job Tyler waits on is running"
FOR_ALONE = "a job that runs alone has its turn"
FOR_TYLER_AT_ONCE = 3
MEMORY_EPISODE = Path.home() / ".local" / "state" / "agents" / "memory-episode.json"
AGENTS_LIB = Path.home() / ".local" / "share" / "agents" / "current" / "lib"
DOTFILES_SNAPSHOTS = Path.home() / ".local" / "share" / "dotfiles"
USAGE_ERROR = 2
MORNING = 6
PENDING = 75
PENDING_MARK = "alone-pending.json"
LAST_ALONE = "alone-last.json"
PENDING_SINCE = "HEAVY_PENDING_SINCE"
PENDING_LAUNCHER = "HEAVY_PENDING_LAUNCHER"
LOG = Path("~/Library/Logs/heavy.log").expanduser()

LIBC = ctypes.CDLL(None, use_errno=True)
LIBPROC = ctypes.CDLL("/usr/lib/libproc.dylib", use_errno=True)
proc_pidinfo = cast("Callable[[int, int, int, object, int], int]", LIBPROC.proc_pidinfo)
PROC_PIDTBSDINFO = 3
PROC_BSDINFO_SIZE = 136
STOPPED = 4
CAFFEINATE = "/usr/bin/caffeinate"
PMSET = "/usr/bin/pmset"
MACHINE_ROLE = Path(__file__).resolve().parent / "bin" / "machine-role.sh"
BATTERY_PERCENT = re.compile(r"InternalBattery.*?(\d+)%")
ON_WALL_POWER = -2.0
IOKIT = ctypes.CDLL("/System/Library/Frameworks/IOKit.framework/IOKit")
IOKIT.IOPSGetTimeRemainingEstimate.restype = ctypes.c_double
battery_seconds_left = cast("Callable[[], float]", IOKIT.IOPSGetTimeRemainingEstimate)
sysctlbyname = cast(
    "Callable[[bytes, object, object, object, int], int]", LIBC.sysctlbyname
)


HOST_LOAD_INFO = 1
LOAD_SCALE = 1000
OVERLOAD = 3 * os.sysconf("SC_NPROCESSORS_ONLN") * LOAD_SCALE
HOST = cast("int", LIBC.mach_host_self())
host_statistics = cast(
    "Callable[[int, int, object, object], int]", LIBC.host_statistics
)


def overloaded() -> bool:
    load = (ctypes.c_int * 6)()
    count = ctypes.c_uint(len(load))
    if host_statistics(HOST, HOST_LOAD_INFO, load, ctypes.byref(count)) != 0:
        raise OSError("host_statistics failed")
    return cast("int", load[0]) >= OVERLOAD


def kernel_number(name: str) -> int:
    value = ctypes.c_uint64()
    size = ctypes.c_size_t(ctypes.sizeof(value))
    if (
        sysctlbyname(name.encode(), ctypes.byref(value), ctypes.byref(size), None, 0)
        != 0
    ):
        raise OSError(ctypes.get_errno(), f"sysctl {name} failed")
    return value.value


def memory_pressure() -> int:
    return kernel_number("kern.memorystatus_vm_pressure_level")


@cache
def stays_plugged_in() -> bool:
    role = subprocess.run(
        [str(MACHINE_ROLE)], capture_output=True, text=True, check=False
    )
    return role.stdout.strip() == "agent"


def battery_percent() -> int | None:
    shown = subprocess.run(
        [PMSET, "-g", "batt"], capture_output=True, text=True, check=False
    )
    percent = BATTERY_PERCENT.search(shown.stdout)
    return None if percent is None else int(percent[1])


def battery_hold() -> Hold | None:
    if battery_seconds_left() == ON_WALL_POWER or not stays_plugged_in():
        return None
    percent = battery_percent()
    if percent is None or percent > LOW_BATTERY_PERCENT:
        return None
    return Hold(
        "battery",
        f"waiting for wall power, since this Mac is on battery at {percent}%; only a person can plug it in",
        "a nearly empty battery",
    )


def is_stopped(pid: int) -> bool:
    """Whether the kernel has the process stopped, as memory-watch's SIGSTOP leaves it."""
    info = ctypes.create_string_buffer(PROC_BSDINFO_SIZE)
    filled = proc_pidinfo(pid, PROC_PIDTBSDINFO, 0, info, PROC_BSDINFO_SIZE)
    return (
        filled == PROC_BSDINFO_SIZE
        and int.from_bytes(info.raw[4:8], "little") == STOPPED
    )


def try_lock(descriptor: int, kind: int) -> bool:
    try:
        fcntl.lockf(descriptor, kind | fcntl.LOCK_NB)
    except OSError:
        return False
    return True


def is_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def job_record(command: list[str]) -> JSON:
    return {
        "started": datetime.now(UTC).isoformat(),
        "command": shlex.join(command),
        "folder": str(Path.cwd()).replace(str(Path.home()), "~", 1),
    }


def shown(command: str) -> str:
    """COMMAND as a message names it. A whole inline script would cost each waiting agent thousands of tokens."""
    return (
        command
        if len(command) <= SHOWN_CHARACTERS
        else f"{command[:SHOWN_CHARACTERS]}…"
    )


def clock_and_age(moment: datetime) -> str:
    minutes = (datetime.now(UTC) - moment).total_seconds() / 60
    return f"{moment.astimezone():%H:%M}, {minutes:.0f} min ago"


def described(record: JSON) -> str:
    started = record.get("started")
    since = (
        clock_and_age(datetime.fromisoformat(started))
        if isinstance(started, str)
        else "?"
    )
    return (
        f"`{shown(str(record.get('command')))}` in {record.get('folder')} since {since}"
    )


def running_records() -> list[JSON]:
    """The records of the jobs running now. One whose gate process is gone was left by a gate that was killed."""
    records: list[JSON] = []
    for path in sorted(SLOTS.glob(f"{RECORD_PREFIX}*")):
        try:
            record = parse_json(path.read_bytes())
        except OSError, ValueError:
            continue
        holder = cast("JSON", record).get("gate") if isinstance(record, dict) else None
        if not isinstance(holder, int):
            continue
        if not is_alive(holder):
            path.unlink(missing_ok=True)
            continue
        records.append(cast("JSON", record))
    return records


def running_jobs(*, alone_only: bool = False) -> str:
    return "; ".join(
        described(record)
        for record in running_records()
        if not alone_only or record.get("alone") is True
    )


def named(record: JSON) -> str:
    return f"`{shown(str(record.get('command')))}` in {record.get('folder')}"


def stop_holds(record: JSON) -> bool:
    """Whether the record's job is stopped for a reason that keeps the next job from starting."""
    group = record.get("group")
    if not isinstance(group, int) or not is_stopped(group):
        return False
    return pause_reason(group) in {STRAINED, None}


def tell_stops(told: set[str]) -> None:
    for record in running_records():
        group = record.get("group")
        if (
            not isinstance(group, int)
            or not is_stopped(group)
            or pause_reason(group) is not None
        ):
            continue
        try:
            stopped = (SLOTS / f"{RECORD_PREFIX}{record.get('gate')}").stat().st_mtime
        except FileNotFoundError:
            continue
        stop = f"{record.get('gate')} {stopped}"
        if stop in told:
            continue
        told.add(stop)
        when = (
            ""
            if stopped == NEVER_STOPPED
            else f" at {clock_and_age(datetime.fromtimestamp(stopped, UTC))},"
        )
        print(
            f"heavy: {named(record)} was stopped{when} by something other than memory-watch; it keeps its slot until that resumes it",
            file=sys.stderr,
            flush=True,
        )


def settling_job() -> str:
    """The newest running job, while it has run less than SETTLE_SECONDS, or nothing."""
    newest = max(
        (
            record
            for record in running_records()
            if isinstance(record.get("started"), str)
        ),
        key=lambda record: str(record.get("started")),
        default=None,
    )
    if newest is None:
        return ""
    age = (
        datetime.now(UTC) - datetime.fromisoformat(str(newest.get("started")))
    ).total_seconds()
    return described(newest) if age < SETTLE_SECONDS else ""


@dataclass(frozen=True)
class Hold:
    """What keeps a job waiting: its kind, said once, the words for the session, and the cause the log names."""

    kind: str
    said: str
    cause: str


def append_to_log(message: str) -> None:
    line = (
        f"{datetime.now().astimezone().isoformat(timespec='seconds')} heavy: {message}"
    )
    LOG.parent.mkdir(parents=True, exist_ok=True)
    with LOG.open("a") as log:
        _ = log.write(" ".join(line.split()) + "\n")


class Waited:
    """How long a job has waited, and on what."""

    def __init__(self) -> None:
        self.since: float = time.monotonic()
        self.seconds: dict[str, float] = {}

    def on(self, cause: str) -> None:
        now = time.monotonic()
        self.seconds[cause] = self.seconds.get(cause, 0) + now - self.since
        self.since = now

    def log(self, command: list[str]) -> None:
        total = sum(self.seconds.values())
        if total <= LOGGED_WAIT_SECONDS:
            append_to_log(f"a job started after {total:.0f}s")
            return
        record = job_record(command)
        causes = "; ".join(
            f"{seconds:.0f}s on {cause}"
            for cause, seconds in sorted(
                self.seconds.items(), key=lambda each: -each[1]
            )
        )
        append_to_log(
            f"`{record['command']}` in {record['folder']} waited {total:.0f}s to start: {causes}"
        )


LOGGED_WAIT = re.compile(r"(\S+) heavy: `.*` in .*? waited (\d+)s to start: (.*)")
LOGGED_START = re.compile(r"(\S+) heavy: a job started after (\d+)s")
LOGGED_CAUSE = re.compile(r"(?:^|; )(\d+)s on (`.*?`[^;]*|[^;`]*)")
LONG_WAITS = (60, 300, 900)


@dataclass(frozen=True)
class LoggedStart:
    began: datetime
    seconds: int
    causes: str = ""


def starts_logged() -> Iterator[LoggedStart]:
    with LOG.open(errors="replace") as log:
        for line in log:
            logged = LOGGED_WAIT.match(line)
            if logged is None:
                logged = LOGGED_START.match(line)
            if logged is not None:
                time, waited, *causes = cast("tuple[str, ...]", logged.groups())
                seconds = int(waited)
                began = datetime.fromisoformat(time) - timedelta(seconds=seconds)
                yield LoggedStart(began, seconds, *causes)


def seconds_with_a_wait(waits: list[LoggedStart]) -> float:
    covered = 0.0
    reached = float("-inf")
    for wait in sorted(waits, key=lambda each: each.began):
        began = wait.began.timestamp()
        ended = began + wait.seconds
        covered += max(0.0, ended - max(began, reached))
        reached = max(reached, ended)
    return covered


def summed(starts: list[LoggedStart]) -> JSON:
    waits = [start for start in starts if start.causes != ""]
    lengths = sorted(wait.seconds for wait in waits)
    causes: dict[str, int] = {}
    for wait in waits:
        for found in LOGGED_CAUSE.finditer(wait.causes):
            spent, cause = cast("tuple[str, str]", found.groups())
            kind = "another job" if cause.startswith("`") else cause
            causes[kind] = causes.get(kind, 0) + int(spent)
    return {
        "waits": len(waits),
        "starts_within_a_minute": len(starts) - len(waits),
        "waits_over_seconds": {
            str(limit): sum(length > limit for length in lengths)
            for limit in LONG_WAITS
        },
        "median_seconds": lengths[len(lengths) // 2] if len(waits) > 0 else 0,
        "ninetieth_seconds": lengths[len(lengths) * 9 // 10] if len(waits) > 0 else 0,
        "clock_hours": round(seconds_with_a_wait(waits) / 3600, 2),
        "job_hours": round(sum(lengths) / 3600, 2),
        "job_hours_by_cause": {
            cause: round(spent / 3600, 2)
            for cause, spent in sorted(causes.items(), key=lambda each: -each[1])
        },
    }


def print_waits(times: list[str]) -> None:
    match [datetime.fromisoformat(time).astimezone() for time in times]:
        case [since]:
            until = datetime.now().astimezone()
        case [since, until]:
            pass
        case _:
            sys.exit("heavy: use heavy --waits SINCE [UNTIL] with ISO times")
    days: dict[str, list[LoggedStart]] = {}
    for start in starts_logged():
        if since <= start.began < until:
            day = start.began.astimezone().date().isoformat()
            days.setdefault(day, []).append(start)
    for day in sorted(days):
        print(json.dumps({"day": day} | summed(days[day])))
    every = [start for starts in days.values() for start in starts]
    print(json.dumps({"day": "all"} | summed(every)))


def place_in_line(ticket: int) -> Path:
    return SLOTS / f"{WAITING_PREFIX}{ticket}"


def tickets_in_line() -> list[int]:
    return [
        int(number)
        for entry in SLOTS.iterdir()
        if entry.name.startswith(WAITING_PREFIX)
        and (number := entry.name.removeprefix(WAITING_PREFIX)).isdigit()
    ]


@contextmanager
def locked_line() -> Generator[None]:
    SLOTS.mkdir(mode=0o700, parents=True, exist_ok=True)
    line = os.open(SLOTS / LINE, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.lockf(line, fcntl.LOCK_EX)
        yield
    finally:
        os.close(line)


def check_command(command: list[str], *, for_tyler: bool) -> None:
    program, *arguments = command
    if Path(program).name == "env":
        while len(arguments) > 0 and (
            arguments[0].startswith("-") or "=" in arguments[0]
        ):
            arguments.pop(0)
        if len(arguments) == 0:
            return
        program, *arguments = arguments
    name = Path(program).name
    if name == "cargo" and "install" in arguments:
        sources = iter(arguments[arguments.index("install") + 1 :])
        for word in sources:
            if word == "--path" or word.startswith("--path="):
                path = (
                    next(sources, "")
                    if word == "--path"
                    else word.removeprefix("--path=")
                )
                source = (Path.cwd() / path).resolve().name
            else:
                source = Path(word.partition("@")[0]).name.removesuffix(".git")
            if source == "session-guard":
                sys.exit(
                    "heavy: use heavy install-session-guard to install the signed daemon from GitHub"
                )
    if not for_tyler:
        return
    if (name == "codex" and not {"exec", "e", "app-server"}.isdisjoint(arguments)) or (
        name == "claude" and not {"-p", "--print"}.isdisjoint(arguments)
    ):
        print(
            "heavy: an agent session can block its own work. Use heavy --for-tyler to wrap the build or test inside it instead.",
            file=sys.stderr,
        )
        sys.exit(USAGE_ERROR)


def promote(arguments: list[str]) -> None:
    if len(arguments) != 1 or not arguments[0].isdecimal():
        sys.exit("heavy: use heavy --promote PID with the waiting heavy process ID")
    pid = arguments[0]
    eligible = tyler_is_waiting()
    with locked_line():
        for ticket, waiter in others_in_line(None):
            if str(waiter.get("gate")) != pid:
                continue
            place = place_in_line(ticket)
            if not still_held(place):
                break
            if not eligible:
                sys.exit(USAGE_ERROR)
            check_command(shlex.split(str(waiter["command"])), for_tyler=True)
            if waiter.get("forTyler") is False:
                with place.open("r+b") as mark:
                    _ = mark.write(MARKED + b" ")
            print(f"heavy: marked {named(waiter)} for Tyler", file=sys.stderr)
            return
    print(f"heavy: process {pid} is not waiting in line", file=sys.stderr)
    sys.exit(USAGE_ERROR)


def join_line(
    command: list[str], *, for_tyler: bool, alone: bool = False, pre_push: bool = False
) -> tuple[int, int]:
    with locked_line():
        ticket = 1 + max(tickets_in_line(), default=0)
        joining = SLOTS / f"{JOINING_PREFIX}{os.getpid()}"
        mark = os.open(joining, os.O_RDWR | os.O_CREAT | os.O_TRUNC, 0o600)
        fcntl.lockf(mark, fcntl.LOCK_EX)
        os.write(
            mark,
            json.dumps(
                {"forTyler": for_tyler, "gate": os.getpid()}
                | job_record(command)
                | ({"alone": True} if alone else {})
                | ({"prePush": True} if pre_push else {})
            ).encode(),
        )
        joining.rename(place_in_line(ticket))
    return mark, ticket


def still_held(place: Path) -> bool:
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


def waiter_at(place: Path) -> JSON:
    try:
        return cast("JSON", parse_json(place.read_bytes()))
    except OSError, ValueError:
        return {}


def others_in_line(ticket: int | None) -> Iterator[tuple[int, JSON]]:
    """Every other waiter's ticket and what it wrote there. A job never reads its own place, since closing any
    descriptor of a file drops this process's lock on it."""
    for other in sorted(tickets_in_line()):
        if other != ticket:
            yield other, waiter_at(place_in_line(other))


def tyler_waits(ticket: int | None = None, *, for_tyler: bool = False) -> bool:
    """Whether a job Tyler waits on, other than the one with that ticket, runs or is in line. When he waits on the one
    that asks too, others in line to run alone don't count, since those take turns by place."""
    return any(
        record.get("waitedOnByTyler") is True for record in running_records()
    ) or any(
        waiter.get("forTyler") is True
        and not (for_tyler and waiter.get("alone") is True)
        and still_held(place_in_line(other))
        for other, waiter in others_in_line(ticket)
    )


def jobs_ahead(
    ticket: int, *, for_tyler: bool = False, priority_push: bool = False
) -> int:
    ahead = 0
    for other, waiter in others_in_line(ticket):
        his, alone = waiter.get("forTyler") is True, waiter.get("alone") is True
        first = (
            his and not alone and other < ticket
            if for_tyler
            else his
            or alone
            or (other < ticket and (not priority_push or waiter.get("prePush") is True))
        )
        if first and still_held(place_in_line(other)):
            ahead += 1
    return ahead


def alone_in_line(ticket: int | None, *, for_tyler: bool = False) -> list[int]:
    """The tickets of the other jobs in line to run alone, or only of those Tyler waits on."""
    return [
        other
        for other, waiter in others_in_line(ticket)
        if waiter.get("alone") is True
        and (not for_tyler or waiter.get("forTyler") is True)
        and still_held(place_in_line(other))
    ]


def wait_for_turn(
    command: list[str], *, for_tyler: bool = False, pre_push: bool = False
) -> tuple[int, bool]:
    turn = Turn(command, for_tyler=for_tyler)
    turn.take(alone=False, pre_push=pre_push)
    try:
        gate = wait_in_line(turn, pre_push=pre_push)
    finally:
        turn.leave_line()
    return gate, turn.for_tyler


def quiet_request() -> Path:
    return SLOTS / f"{QUIET_PREFIX}{os.getpid()}"


def quiet_asked_by_another() -> bool:
    return any(
        asked != quiet_request() and still_held(asked)
        for asked in SLOTS.glob(f"{QUIET_PREFIX}*")
    )


class Turn:
    def __init__(self, command: list[str], *, for_tyler: bool) -> None:
        self.command: list[str] = command
        self.for_tyler: bool = for_tyler
        self.patience: float = 0 if for_tyler else ALONE_PATIENCE_SECONDS
        self.drain: float = 0 if for_tyler else ALONE_DRAIN_SECONDS
        self.due: float = time.monotonic() + self.patience
        self.since: float = 0
        self.ticket: int | None = None
        self.mark: int | None = None
        self.request: int | None = None

    def take(self, *, alone: bool, pre_push: bool = False) -> None:
        self.mark, self.ticket = join_line(
            self.command, for_tyler=self.for_tyler, alone=alone, pre_push=pre_push
        )
        self.since = time.monotonic()

    def ask_quiet(self) -> None:
        written = SLOTS / f"{WRITING_PREFIX}{os.getpid()}"
        self.request = os.open(written, os.O_RDWR | os.O_CREAT | os.O_TRUNC, 0o600)
        fcntl.lockf(self.request, fcntl.LOCK_EX)
        written.rename(quiet_request())

    def refresh(self) -> None:
        if (
            self.mark is not None
            and not self.for_tyler
            and os.pread(self.mark, len(MARKED), 0) == MARKED
        ):
            self.for_tyler = True
            self.patience = self.drain = 0

    def leave_line(self) -> None:
        if self.mark is not None and self.ticket is not None:
            with locked_line():
                self.refresh()
                place_in_line(self.ticket).unlink(missing_ok=True)
            os.close(self.mark)
        self.mark = self.ticket = None

    def give_up(self) -> None:
        self.leave_line()
        if self.request is not None:
            quiet_request().unlink(missing_ok=True)
            os.close(self.request)
            self.request = None

    def yields_to_tyler(self) -> bool:
        return tyler_waits(self.ticket, for_tyler=self.for_tyler)

    def can_start(self) -> bool:
        """Whether nothing else runs. A stopped job counts as running unless this one asked for quiet, since it may
        resume at any moment."""
        first = all(
            self.ticket is not None and other > self.ticket
            for other in alone_in_line(self.ticket, for_tyler=self.for_tyler)
        )
        return first and all(
            self.request is not None and is_stopped(group)
            for record in running_records()
            if isinstance(group := record.get("group"), int) and is_alive(group)
        )

    def step(self) -> None:
        """Takes the next step toward a start, after a look that found none possible."""
        now = time.monotonic()
        if self.yields_to_tyler():
            self.give_up()
            return
        asked = quiet_asked_by_another()
        running = ran_alone() is not None
        if self.ticket is None:
            joins = (
                not running
                and not asked
                and len(alone_in_line(None, for_tyler=self.for_tyler)) > 0
            )
            if now >= self.due or joins:
                self.take(alone=True)
            return
        if running:
            self.since = now
        if now - self.since >= ALONE_HOLD_SECONDS:
            self.give_up()
            self.due = now + self.patience
        elif self.request is None and (
            asked or (now - self.since >= self.drain and not pre_push_runs())
        ):
            self.ask_quiet()

    def waits_on(self) -> str:
        if self.yields_to_tyler():
            return "jobs Tyler waits on"
        alone = ran_alone()
        return "a moment with no heavy job running" if alone is None else alone


def pre_push_runs() -> bool:
    return any(record.get("prePush") is True for record in running_records())


def wait_for_quiet(
    command: list[str], *, pending: bool = False, for_tyler: bool = False
) -> tuple[int, bool] | None:
    """Waits until no other heavy job runs, and returns the descriptor of the gate, whose exclusive lock the job holds
    while it runs. One that is pending waits for nothing, and gets None when it can't start."""
    SLOTS.mkdir(mode=0o700, parents=True, exist_ok=True)
    gate = os.open(SLOTS / GATE, os.O_RDWR | os.O_CREAT, 0o600)
    turn = Turn(command, for_tyler=for_tyler)
    said = False
    told: set[str] = set()
    waited = Waited()
    while (
        (low := battery_hold()) is not None
        or (due := None if pending or turn.for_tyler else overdue_pending()) is not None
        or overloaded()
        or (not pending and memory_pressure() == CRITICAL_PRESSURE)
        or turn.yields_to_tyler()
        or not turn.can_start()
        or not try_lock(gate, fcntl.LOCK_EX)
    ):
        if pending:
            os.close(gate)
            return None
        tell_stops(told)
        if low is not None:
            turn.give_up()
            if low.cause not in waited.seconds:
                print(f"heavy: {low.said}", file=sys.stderr, flush=True)
            time.sleep(POLL_SECONDS)
            waited.on(low.cause)
            continue
        if due is not None:
            turn.give_up()
            start_pending_alone(overdue=True)
            if due.cause not in waited.seconds:
                print(f"heavy: {due.said}", file=sys.stderr, flush=True)
            time.sleep(POLL_SECONDS)
            waited.on(due.cause)
            continue
        if not said:
            said = True
            print(
                f"heavy PID {os.getpid()}: waiting for a moment with no heavy job running. After {turn.patience / 60:.0f} min new jobs "
                f"wait for this one, and {turn.drain / 60:.0f} min later those still running are paused until it ends. "
                f"To wait once for several, run them from one script. Running now: {running_jobs()}",
                file=sys.stderr,
                flush=True,
            )
        turn.step()
        cause = turn.waits_on()
        time.sleep(POLL_SECONDS)
        waited.on(cause)
        turn.refresh()
    turn.leave_line()
    waited.log(command)
    return gate, turn.for_tyler


def holds_every_job(*, for_tyler: bool) -> Hold | None:
    if memory_pressure() == CRITICAL_PRESSURE:
        return Hold(
            "pressure",
            "waiting while the kernel reports critical memory pressure",
            "critical memory pressure",
        )
    if for_tyler:
        his = [
            record
            for record in running_records()
            if record.get("waitedOnByTyler") is True
        ]
        return (
            Hold(
                "his",
                f"waiting for one of the {len(his)} jobs Tyler waits on to finish: {'; '.join(map(described, his))}",
                "other jobs Tyler waits on",
            )
            if len(his) >= FOR_TYLER_AT_ONCE
            else None
        )
    if overloaded():
        return Hold("cpu", "waiting for processor load to fall", OVERLOADED)
    stopped = [record for record in running_records() if stop_holds(record)]
    if len(stopped) > 0:
        return Hold(
            "stopped",
            f"waiting while a heavy job is stopped: {'; '.join(map(described, stopped))}",
            f"{'; '.join(map(named, stopped))}, which was stopped",
        )
    return None


def ran_alone() -> str | None:
    alone = "; ".join(
        named(record) for record in running_records() if record.get("alone") is True
    )
    return None if alone == "" else f"{alone}, which ran alone"


def hold_up(ticket: int, gate: int, *, for_tyler: bool, pre_push: bool) -> Hold | None:
    """What keeps the job from starting now, or nothing, once it holds the gate."""
    due = None if for_tyler else overdue_pending()
    if due is not None and not pre_push:
        start_pending_alone(overdue=True, ticket=ticket)
        return due
    ahead = jobs_ahead(ticket, for_tyler=for_tyler, priority_push=due is not None)
    every = holds_every_job(for_tyler=for_tyler)
    if ahead > 0:
        alone = ran_alone()
        if alone is not None:
            behind = alone
        elif every is not None:
            behind = every.cause
        elif len(alone_in_line(ticket)) > 0:
            behind = "the turn of a job that runs alone"
        else:
            behind = "earlier jobs in line"
        return Hold("line", f"waiting behind {ahead} earlier job(s)", behind)
    if every is not None:
        return every
    settling = "" if for_tyler else settling_job()
    if settling != "":
        return Hold(
            "settling",
            f"waiting {SETTLE_SECONDS}s from the start of {settling}, so it reaches its memory first",
            "the newest job to settle",
        )
    if try_lock(gate, fcntl.LOCK_SH) or for_tyler:
        return None
    holder, alone = running_jobs(alone_only=True), ran_alone()
    return Hold(
        "alone",
        f"waiting for {holder if holder != '' else 'a job'}, which runs alone, to finish",
        "a job that ran alone" if alone is None else alone,
    )


def wait_in_line(turn: Turn, *, pre_push: bool) -> int:
    ticket = cast("int", turn.ticket)
    said: set[str] = set()
    told: set[str] = set()
    waited = Waited()
    SLOTS.mkdir(mode=0o700, parents=True, exist_ok=True)
    gate = os.open(SLOTS / GATE, os.O_RDWR | os.O_CREAT, 0o600)
    while (
        hold := low
        if (low := battery_hold()) is not None
        else hold_up(ticket, gate, for_tyler=turn.for_tyler, pre_push=pre_push)
    ) is not None:
        if hold.kind not in said:
            said.add(hold.kind)
            print(
                f"heavy: {hold.said} (heavy PID {os.getpid()})",
                file=sys.stderr,
                flush=True,
            )
        tell_stops(told)
        time.sleep(POLL_SECONDS)
        waited.on(hold.cause)
        turn.refresh()
    waited.log(turn.command)
    return gate


def forward(group: int, signum: int) -> None:
    # macOS answers EPERM, not ESRCH, for a group whose only process has exited and not been reaped yet.
    with suppress(ProcessLookupError, PermissionError):
        os.killpg(group, signum)
        os.killpg(group, signal.SIGCONT)


def exit_as(status: int) -> NoReturn:
    if status >= 0:
        sys.exit(status)
    signum = signal.Signals(-status)
    if signum in CRASH_SIGNALS:
        sys.exit(SIGNAL_EXIT_BASE + signum)
    if signum not in UNCATCHABLE:
        signal.signal(signum, signal.SIG_DFL)
    os.kill(os.getpid(), signum)
    sys.exit(SIGNAL_EXIT_BASE + signum)


def held_snapshot(script: Path) -> int | None:
    """Run from a snapshot of dotfiles, heavy holds a shared lock on its .in-use file while it lives, so repo-snapshot
    never removes the snapshot it later starts a pending job from."""
    commit = script.resolve().parents[1]
    if commit.parent != DOTFILES_SNAPSHOTS:
        return None
    descriptor = os.open(commit / ".in-use", os.O_RDONLY)
    fcntl.lockf(descriptor, fcntl.LOCK_SH)
    return descriptor


def watch_record() -> JSON:
    try:
        return cast("JSON", parse_json(MEMORY_EPISODE.read_bytes()))
    except OSError, ValueError:
        return {}


def was_slowed(record: JSON) -> bool:
    """Whether memory-watch has slowed this job for one Tyler waits on. It slows every job that isn't spared, so one
    that was running when it last ended a slowdown was in it."""
    watch = watch_record()
    slowed, until = watch.get("slowed"), watch.get("slowedUntil")
    now = cast("list[JSON]", slowed) if isinstance(slowed, list) else []
    spared = any(
        record.get(mark) is True
        for mark in ("alone", "waitedOnByTyler", "prePush", "timed")
    )
    return any(job.get("group") == record["group"] for job in now) or (
        not spared and isinstance(until, str) and until > str(record["started"])
    )


def pause_reason(group: int) -> str | None:
    paused = watch_record().get("paused")
    entries = cast("list[JSON]", paused) if isinstance(paused, list) else []
    for entry in entries:
        if cast("JSON", entry.get("job", {})).get("group") == group:
            if entry.get("cpu") is True:
                return OVERLOADED
            if entry.get("forAlone") is True:
                return FOR_ALONE
            return FOR_TYLER if entry.get("forTyler") is True else STRAINED
    return None


class IdleSleepHold:
    """Holds an idle-sleep assertion, through a caffeinate that exits by itself when heavy does."""

    holder: subprocess.Popen[bytes] | None = None

    def acquire(self) -> None:
        if self.holder is None:
            self.holder = subprocess.Popen(
                [CAFFEINATE, "-i", "-w", str(os.getpid())],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )

    def release(self) -> None:
        if self.holder is not None:
            self.holder.terminate()
            _ = self.holder.wait()
            self.holder = None


class Standstill:
    """How long the job has stood stopped in all, and since when, while it is stopped now."""

    since: float | None = None
    total: float = 0
    brief: bool = False
    cut_short: bool = False

    def begin(self, *, brief: bool = False) -> None:
        self.since = time.monotonic()
        self.brief = brief

    def end(self) -> None:
        if self.since is not None:
            self.total += time.monotonic() - self.since
            self.since = None


class SimulatorHold:
    """This Mac's one place for a simulator, kept by scripts/simulator_hold.py, which outlives a killed heavy."""

    def __init__(self, device: str) -> None:
        self.device: str = device
        self.keeper: subprocess.Popen[str] = subprocess.Popen(
            [
                sys.executable,
                "-I",
                str(SIMULATOR_HOLD),
                str(SLOTS / SIMULATOR_LOCK),
                device,
            ],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
            start_new_session=True,
        )

    def heard(self) -> str:
        return (
            "" if self.keeper.stdout is None else self.keeper.stdout.readline().strip()
        )

    def tell(self, word: str) -> None:
        if self.keeper.stdin is not None:
            with suppress(BrokenPipeError):
                _ = self.keeper.stdin.write(f"{word}\n")
                self.keeper.stdin.flush()

    def take(self) -> None:
        said = self.heard()
        if said == "waiting":
            print(
                "heavy: waiting for another heavy job to finish with its simulator, since one runs at a time",
                file=sys.stderr,
                flush=True,
            )
            said = self.heard()
        if said != "held":
            sys.exit("heavy: couldn't take the simulator, so the job didn't start")

    def starting(self) -> None:
        self.tell("starting")
        if self.heard() != "ready":
            sys.exit("heavy: couldn't list the simulators, so the job didn't start")

    def end_job(self) -> None:
        if self.keeper.stdin is not None:
            self.keeper.stdin.close()

    def finish(self) -> None:
        """Ends the hold and waits for the simulator to be down, when the keeper's last copy of the pipe closes."""
        self.end_job()
        if self.keeper.stdout is not None:
            _ = self.keeper.stdout.read()


class Presence:
    """What a job holds while it runs and drops while it stands stopped: the Mac awake, and the gate's shared lock, so
    a job that runs alone can start while it is paused."""

    def __init__(
        self, shared_gate: int | None, simulator: SimulatorHold | None = None
    ) -> None:
        self.simulator: SimulatorHold | None = simulator
        self.awake: IdleSleepHold = IdleSleepHold()
        self.gate: int | None = shared_gate

    def begin(self) -> None:
        self.awake.acquire()
        if self.gate is not None:
            _ = try_lock(self.gate, fcntl.LOCK_SH)

    def end(self) -> None:
        self.awake.release()
        if self.gate is not None:
            fcntl.lockf(self.gate, fcntl.LOCK_UN)

    def brief_pause_left(self, still: Standstill) -> float | None:
        if self.simulator is None or still.since is None or not still.brief:
            return None
        return max(0, still.since + LONGEST_BRIEF_PAUSE_SECONDS - time.monotonic())

    def end_instead_of_pausing(self, still: Standstill) -> None:
        if self.simulator is not None:
            still.cut_short = True
            still.brief = False
            self.simulator.end_job()


def told_changes(pid: int, still: Standstill, presence: Presence) -> None:
    """Says on stderr each time the job stops or continues, and keeps how long it stood still."""
    while (
        seen := os.waitid(os.P_PID, pid, os.WSTOPPED | os.WCONTINUED | os.WNOHANG)
    ) is not None:
        at = datetime.now().astimezone().strftime("%H:%M")
        match seen.si_code:
            case os.CLD_STOPPED if still.since is None:
                with suppress(FileNotFoundError):
                    os.utime(SLOTS / f"{RECORD_PREFIX}{os.getpid()}")
                if (reason := pause_reason(pid)) is not None:
                    said = f"paused by memory-watch at {at} because {reason}; it resumes on its own"
                elif presence.simulator is None:
                    said = f"stopped at {at} with {signal.Signals(seen.si_status).name} by something other than memory-watch; it waits until that resumes it"
                else:
                    said = (
                        f"stopped at {at} with {signal.Signals(seen.si_status).name} by something other than memory-watch; unless that resumes it within "
                        f"{LONGEST_BRIEF_PAUSE_SECONDS}s, it ends, so its simulator can shut down"
                    )
                print(f"heavy: {said}", file=sys.stderr, flush=True)
                presence.end()
                still.begin(brief=reason in {None, OVERLOADED})
                if not still.brief:
                    presence.end_instead_of_pausing(still)
            case os.CLD_CONTINUED if still.since is not None:
                print(f"heavy: resumed at {at}", file=sys.stderr, flush=True)
                presence.begin()
                still.end()
            case os.CLD_STOPPED | os.CLD_CONTINUED:
                continue
            case other:
                raise ValueError(
                    f"waitid reported si_code {other} for a stop or continue"
                )


def wait_for_exit(pid: int, still: Standstill, presence: Presence) -> None:
    """Waits until the job exits, without reaping it, so its record never names a pid the system reused. The kernel
    sends heavy SIGCHLD once the job has stopped, and posts NOTE_SIGNAL when it is sent SIGCONT."""
    watched = [
        select.kevent(
            pid,
            select.KQ_FILTER_PROC,
            select.KQ_EV_ADD,
            select.KQ_NOTE_EXIT | NOTE_SIGNAL,
        ),
        select.kevent(signal.SIGCHLD, select.KQ_FILTER_SIGNAL, select.KQ_EV_ADD),
    ]
    with closing(select.kqueue()) as queue, suppress(ProcessLookupError):
        _ = queue.control(watched, 0)
        told_changes(pid, still, presence)
        while True:
            events = queue.control(None, len(watched), presence.brief_pause_left(still))
            if any(
                event.filter == select.KQ_FILTER_PROC
                and event.fflags & select.KQ_NOTE_EXIT
                for event in events
            ):
                return
            told_changes(pid, still, presence)
            if presence.brief_pause_left(still) == 0:
                presence.end_instead_of_pausing(still)


def leave_pending(command: list[str]) -> str:
    """Marks the command to run alone at the next moment no heavy job runs, keeping the time it first waited, and
    returns that time."""
    mark = SLOTS / PENDING_MARK
    since = os.environ.get(PENDING_SINCE, datetime.now(UTC).isoformat())
    with suppress(OSError, ValueError):
        earlier = cast("JSON", parse_json(mark.read_bytes())).get("since")
        since = min(since, earlier) if isinstance(earlier, str) else since
    pending = {
        "command": command,
        "folder": str(Path.cwd()),
        "environment": {
            name: value
            for name, value in os.environ.items()
            if name not in {PENDING_SINCE, PENDING_LAUNCHER}
        },
        "launcher": shlex.split(os.environ.get(PENDING_LAUNCHER, "")),
        "since": since,
    }
    mark.write_text(json.dumps(pending))
    return since


def overdue_pending() -> Hold | None:
    mark = SLOTS / PENDING_MARK
    if not mark.exists():
        return None
    pending = waiter_at(mark)
    command, since = pending.get("command"), pending.get("since")
    if not isinstance(command, list) or not isinstance(since, str):
        return None
    now = datetime.now().astimezone()
    try:
        started = datetime.fromisoformat(since).astimezone()
    except ValueError:
        return None
    earliest = started + timedelta(hours=22)
    if now < earliest or (
        earliest.astimezone().hour >= MORNING and now - started < timedelta(days=1)
    ):
        return None
    name = shown(shlex.join(str(word) for word in cast("list[object]", command)))
    cause = f"`{name}`, pending since {started:%b %d %H:%M}"
    return Hold(
        "pending",
        f"waiting for running jobs to finish before {cause}",
        cause,
    )


def start_pending_alone(*, overdue: bool = False, ticket: int | None = None) -> None:
    mark = SLOTS / PENDING_MARK
    if not mark.exists() or len(running_records()) > 0 or (overdue and overloaded()):
        return
    for other, waiter in others_in_line(ticket):
        if (
            overdue
            and waiter.get("forTyler") is not True
            and waiter.get("prePush") is not True
        ):
            continue
        if still_held(place_in_line(other)):
            return
    claimed = SLOTS / f"alone-claimed-{os.getpid()}.json"
    try:
        mark.rename(claimed)
    except FileNotFoundError:
        return
    try:
        pending = cast("JSON", parse_json(claimed.read_bytes()))
    except OSError, ValueError:
        claimed.unlink(missing_ok=True)
        return
    command = pending.get("command")
    environment = pending.get("environment")
    since = pending.get("since")
    if (
        isinstance(command, list)
        and isinstance(environment, dict)
        and isinstance(since, str)
    ):
        words = [str(word) for word in cast("list[object]", command)]
        carried = {
            name: str(value)
            for name, value in cast("dict[str, object]", environment).items()
        }
        launcher = pending.get("launcher")
        prefix = (
            [
                *(str(word) for word in cast("list[object]", launcher)),
                f"{PENDING_LAUNCHER}={shlex.join(str(word) for word in cast('list[object]', launcher))}",
                f"{PENDING_SINCE}={since}",
            ]
            if isinstance(launcher, list) and len(cast("list[object]", launcher)) > 0
            else []
        )
        LOG.parent.mkdir(parents=True, exist_ok=True)
        try:
            with LOG.open("a") as log:
                subprocess.Popen(
                    [
                        *prefix,
                        sys.executable,
                        str(Path(__file__).resolve()),
                        "--alone",
                        "--pending",
                        *words,
                    ],
                    cwd=str(pending.get("folder", Path.home())),
                    env={**carried, PENDING_SINCE: since},
                    stdin=subprocess.DEVNULL,
                    stdout=log,
                    stderr=log,
                    start_new_session=True,
                )
        except OSError as error:
            print(f"heavy: could not start pending job: {error}", file=sys.stderr)
    claimed.unlink(missing_ok=True)


def record_alone(command: list[str], status: int) -> None:
    (SLOTS / LAST_ALONE).write_text(
        json.dumps(
            {
                "command": shlex.join(command),
                "ran": datetime.now(UTC).isoformat(),
                "status": status,
            }
        )
    )


def last_alone() -> str:
    try:
        record = cast("JSON", parse_json((SLOTS / LAST_ALONE).read_bytes()))
    except OSError, ValueError:
        return "it has not run alone before"
    ran = record.get("ran")
    if not isinstance(ran, str):
        return "it has not run alone before"
    return f"`{shown(str(record.get('command')))}` last ran alone at {datetime.fromisoformat(ran).astimezone():%b %d %H:%M} and exited {record.get('status')}"


def say_what_held_it(record: JSON, status: int, stood_still: float) -> None:
    if status != 0 and stood_still > 0:
        print(
            f"heavy: this job failed after standing stopped for {stood_still:.0f}s, which can time out anything live "
            "it was talking to; run it again before taking the failure as real",
            file=sys.stderr,
            flush=True,
        )
    if status != 0 and was_slowed(record):
        print(
            "heavy: this job failed after memory-watch slowed it for a job Tyler waited on, which can time out its "
            "tests; run it again before taking the failure as real",
            file=sys.stderr,
            flush=True,
        )
    if record["alone"] is True and stood_still > 0:
        print(
            f"heavy: this job ran alone but stood stopped for {stood_still:.0f}s, so its timings are wrong; run it again "
            "before using any of them",
            file=sys.stderr,
            flush=True,
        )


def spoiled_by_pause(still: Standstill, status: int, *, timed: bool) -> str | None:
    if still.cut_short:
        return "ended this job instead of leaving it paused, since its simulator would go on using memory; run it again"
    if timed and still.total > 0:
        return f"timed job paused for {still.total:.3f}s, result invalid (command status {status})"
    return None


class Marks(TypedDict, total=False):
    alone: bool
    pending: bool
    for_tyler: bool
    pre_push: bool
    simulator: SimulatorHold | None
    timed: bool


def run(
    command: list[str], *, shared_gate: int | None = None, **marks: Unpack[Marks]
) -> int:
    if not marks.get("for_tyler", False):
        _ = os.nice(BACKGROUND_NICENESS)
    simulator = marks.get("simulator")
    if simulator is not None:
        simulator.starting()
    recorded = job_record(command)
    try:
        job = subprocess.Popen(
            command,
            env=os.environ | {INSIDE_JOB: "1", JOB_STARTED: str(recorded["started"])},
            start_new_session=True,
        )
    except FileNotFoundError:
        print(f"heavy: command not found: {command[0]}", file=sys.stderr)
        return COMMAND_NOT_FOUND
    except PermissionError:
        print(f"heavy: permission denied: {command[0]}", file=sys.stderr)
        return COMMAND_NOT_EXECUTABLE
    if simulator is not None:
        simulator.tell(str(job.pid))
        recorded["simulator"] = simulator.device

    def forward_to_job(signum: int, _frame: FrameType | None) -> None:
        forward(job.pid, signum)

    for signum in FORWARDED:
        signal.signal(signum, forward_to_job)
    record = {
        "gate": os.getpid(),
        "group": job.pid,
        "alone": marks.get("alone", False),
        **recorded,
        **{
            name: True
            for name, holds in (
                ("timed", marks.get("timed", False)),
                ("pending", marks.get("pending", False)),
                ("waitedOnByTyler", marks.get("for_tyler", False)),
                ("prePush", marks.get("pre_push", False)),
            )
            if holds
        },
    }

    path = SLOTS / f"{RECORD_PREFIX}{os.getpid()}"
    written = SLOTS / f"{WRITING_PREFIX}{os.getpid()}"
    kept = os.open(written, os.O_RDWR | os.O_CREAT | os.O_TRUNC, 0o600)
    fcntl.lockf(kept, fcntl.LOCK_EX)
    os.write(kept, json.dumps(record).encode())
    os.utime(kept, (NEVER_STOPPED, NEVER_STOPPED))
    written.rename(path)
    presence = Presence(shared_gate, simulator)
    presence.begin()
    still = Standstill()
    try:
        wait_for_exit(job.pid, still, presence)
    finally:
        presence.awake.release()
    path.unlink(missing_ok=True)
    os.close(kept)
    status = job.wait()
    still.end()
    spoiled = spoiled_by_pause(still, status, timed=marks.get("timed", False))
    if spoiled is not None:
        print(f"heavy: {spoiled}", file=sys.stderr, flush=True)
        return PENDING
    say_what_held_it(record, status, still.total)
    return status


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


def replace_with(command: list[str]) -> NoReturn:
    try:
        os.execvp(command[0], command)
    except FileNotFoundError:
        print(f"heavy: command not found: {command[0]}", file=sys.stderr)
        sys.exit(COMMAND_NOT_FOUND)


class Caller(Protocol):
    id: str
    started_by: Caller | None


class Identity(Protocol):
    SessionError: type[Exception]

    def current_session(self) -> Caller | None: ...


class Awaited(Protocol):
    def why_not_awaited(self, callers: Iterable[str], /) -> str | None: ...


def why_not_awaited(identity: Identity) -> str | None:
    """Why Tyler isn't waiting on the session that runs this, or None when he is or when no session runs it."""
    caller = identity.current_session()
    if caller is None:
        return None
    callers = [caller.id]
    if caller.started_by is not None and caller.started_by.id != "":
        callers.append(caller.started_by.id)
    sys.path.insert(0, str(AGENTS_LIB))
    awaited = cast("Awaited", cast("object", importlib.import_module("awaited")))
    return awaited.why_not_awaited(callers)


def tyler_is_waiting() -> bool:
    identity = cast(
        "Identity", cast("object", importlib.import_module("agent_session"))
    )
    try:
        reason = why_not_awaited(identity)
    except (
        identity.SessionError,
        AttributeError,
        ImportError,
        LookupError,
        OSError,
        TypeError,
        ValueError,
    ) as error:
        print(
            f"heavy: couldn't tell whether Tyler is waiting, so --for-tyler counts: {error}",
            file=sys.stderr,
            flush=True,
        )
        return True
    if reason is not None:
        print(
            f"heavy: running this as an ordinary job, not --for-tyler: {reason}",
            file=sys.stderr,
            flush=True,
        )
    return reason is None


def tested_simulator(command: list[str]) -> str | None:
    """The UDID of the simulator an xcodebuild test in this command runs on."""
    if "xcodebuild" not in {
        Path(word).name for word in command
    } or SIMULATOR_TESTS.isdisjoint(command):
        return None
    tested: set[str] = set()
    for option, value in pairwise(command):
        if option != "-destination":
            continue
        where = dict(part.split("=", 1) for part in value.split(",") if "=" in part)
        device = where.get("id", where.get("name"))
        platform = where.get("platform")
        if platform is None:
            if device is not None and len(simulators_called(device)) > 0:
                tested.add(the_simulator(device, where.get("OS")))
        elif "Simulator" in platform:
            if device is None:
                sys.exit(f"heavy: name the simulator to test on in {value}")
            tested.add(the_simulator(device, where.get("OS")))
    if len(tested) > 1:
        sys.exit("heavy: test on one simulator at a time")
    return next(iter(tested), None)


class Simulators(TypedDict):
    devices: dict[str, list[dict[str, object]]]
    runtimes: list[dict[str, str]]


def simulators_called(wanted: str, version: str | None = None) -> dict[str, str]:
    """The iOS, or other system, of each simulator with that name or UDID, by UDID."""
    listed = subprocess.run(
        ["xcrun", "simctl", "list", "--json"],
        stdout=subprocess.PIPE,
        check=True,
    )
    known = cast("Simulators", parse_json(listed.stdout))
    systems = {system["identifier"]: system for system in known["runtimes"]}
    return {
        str(device["udid"]): systems[system]["name"]
        for system, devices in known["devices"].items()
        for device in devices
        if device["isAvailable"] is True
        and wanted in {device["udid"], device["name"]}
        and version in {None, "latest", systems[system]["version"]}
    }


def the_simulator(wanted: str, version: str | None = None) -> str:
    """The UDID of the one simulator with that name or UDID. Two systems can each have one of the same name."""
    found = simulators_called(wanted, version)
    if len(found) == 1:
        return next(iter(found))
    if len(found) == 0:
        sys.exit(
            f"heavy: no simulator is called {wanted}; `xcrun simctl list devices` names them"
        )
    choices = ", ".join(f"{udid} ({system})" for udid, system in found.items())
    sys.exit(
        f"heavy: several simulators are called {wanted}; use one's UDID: {choices}"
    )


def on_one_simulator(command: list[str]) -> list[str]:
    kept = [
        word
        for before, word in pairwise(["", *command])
        if word not in ONE_SIMULATOR and before not in ONE_SIMULATOR
    ]
    return [*kept, *(word for option in ONE_SIMULATOR.items() for word in option)]


@contextmanager
def simulator_held(device: str) -> Generator[SimulatorHold]:
    SLOTS.mkdir(mode=0o700, parents=True, exist_ok=True)
    hold = SimulatorHold(device)
    with hold.keeper:
        try:
            hold.take()
            os.environ[HOLDS_SIMULATOR] = device
            yield hold
        finally:
            hold.finish()


def check_nested(command: list[str], *, timed: bool, simulator: str | None) -> None:
    if INSIDE_JOB in os.environ:
        if timed:
            sys.exit("heavy: use --timed on the outer job")
        if simulator not in {None, os.environ.get(HOLDS_SIMULATOR)}:
            sys.exit(
                f"heavy: this needs the simulator {simulator}, and the heavy job around it doesn't hold it. Run the "
                f"outer job as heavy --simulator {shlex.quote(str(simulator))}"
            )
        replace_with(command)


def main() -> None:
    signal.signal(signal.SIGINT, signal.SIG_DFL)
    _ = held_snapshot(Path(__file__))
    arguments = sys.argv[1:]
    if arguments[:1] == ["--promote"]:
        promote(arguments[1:])
        sys.exit(0)
    if arguments[:1] == ["--waits"]:
        print_waits(arguments[1:])
        sys.exit(0)
    alone = arguments[:1] == ["--alone"]
    arguments = arguments[1:] if alone else arguments
    pending = alone and arguments[:1] == ["--pending"]
    arguments = arguments[1:] if pending else arguments
    for_tyler = arguments[:1] == ["--for-tyler"]
    arguments = arguments[1:] if for_tyler else arguments
    pre_push = arguments[:1] == ["--pre-push"]
    timed = sys.argv[1:2] == ["--timed"]
    arguments = arguments[1:] if pre_push or timed else arguments
    marked = arguments[:1] == ["--simulator"]
    command = arguments[2:] if marked else arguments
    if len(command) == 0:
        print(__doc__, file=sys.stderr)
        sys.exit(USAGE_ERROR)
    if command[0] in {"-h", "--help"}:
        print(__doc__)
        sys.exit(0)
    check_command(command, for_tyler=for_tyler)
    if shutil.which(command[0]) is None:
        print(f"heavy: command not found: {command[0]}", file=sys.stderr)
        sys.exit(COMMAND_NOT_FOUND)
    tested = tested_simulator(command)
    simulator = the_simulator(arguments[1]) if marked else tested
    if tested not in {None, simulator}:
        sys.exit(f"heavy: --simulator names {simulator}, but the test runs on {tested}")
    if tested is not None:
        command = on_one_simulator(command)
    if pending and simulator is not None:
        sys.exit("heavy: a job that uses a simulator can't be left pending")
    check_nested(command, timed=timed, simulator=simulator)
    for_tyler = for_tyler and tyler_is_waiting()
    with nullcontext() if simulator is None else simulator_held(simulator) as hold:
        status = admitted(
            command,
            alone=alone,
            pending=pending,
            for_tyler=for_tyler,
            pre_push=pre_push,
            timed=timed,
            simulator=hold,
        )
    exit_as(status)


def admitted(command: list[str], **marks: Unpack[Marks]) -> int:
    alone, pending = marks.get("alone", False), marks.get("pending", False)
    for_tyler, pre_push = marks.get("for_tyler", False), marks.get("pre_push", False)
    timed, simulator = marks.get("timed", False), marks.get("simulator")
    if alone:
        quiet = wait_for_quiet(command, pending=pending, for_tyler=for_tyler)
        if quiet is None:
            since = leave_pending(command)
            print(
                f"heavy: {shown(shlex.join(command))} waits for a moment with no heavy job running, pending since "
                f"{datetime.fromisoformat(since).astimezone():%b %d %H:%M}, and the next heavy job to end with none "
                f"other running starts it; {last_alone()}",
                file=sys.stderr,
            )
            return PENDING
        gate, for_tyler = quiet
        status = run(
            command,
            alone=True,
            pending=pending,
            for_tyler=for_tyler,
            pre_push=pre_push,
            simulator=simulator,
        )
        os.close(gate)
        quiet_request().unlink(missing_ok=True)
        record_alone(command, status)
        return status
    build = None if timed or simulator is not None else build_for_run(command)
    gate, for_tyler = wait_for_turn(
        command if build is None else build, for_tyler=for_tyler, pre_push=pre_push
    )
    status = run(
        command if build is None else build,
        for_tyler=for_tyler,
        pre_push=pre_push,
        timed=timed,
        simulator=simulator,
        shared_gate=gate,
    )
    os.close(gate)
    start_pending_alone()
    if build is None or status != 0:
        return status
    replace_with(command)


if __name__ == "__main__":
    main()
