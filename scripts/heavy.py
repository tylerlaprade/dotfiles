#!/opt/homebrew/bin/python3
"""Usage: heavy [--alone [--pending]] [--for-tyler] [--pre-push] COMMAND [ARGUMENT...]

Runs a memory-heavy command, such as a build, a test suite or a model, once
enough memory is free, and waits until then, saying once what it waits on. It
exits as the command does. A command run from inside a heavy job starts at
once.

Any number of heavy jobs run at once, and each tool uses its own default for
how many cores it takes. Jobs start one at a time: the next waits until the
newest has run for SETTLE_SECONDS, about when a build reaches most of its peak
memory. New jobs wait while the short Mach load is at least three times the
core count. If that lasts ten seconds, memory-watch pauses the newest eligible
job until load falls or thirty seconds pass. Critical memory pressure and jobs
stopped for memory, or by something other than memory-watch, also delay starts. Warn pressure does not hold jobs back, since a Mac with many agent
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
Tyler waits on is in line, letting new jobs start as usual until then, however
long that takes. Once it runs, only a job Tyler waits on starts beside it, and
memory-watch pauses the job that runs alone until that one ends. A job paused
that way hears so when it ends, since its timings are wrong. The Homebrew
upgrade runs alone too, since it replaces libraries under the programs using
them, and is never paused, since a pause would leave them half replaced. Running
jobs hold a shared lock on the gate file, and a job that runs alone holds it
exclusively. With --pending, it does not wait: when a heavy job runs, it leaves
a pending mark, says so and exits 75, and the next heavy job to end with no
other running and none waiting starts it in the background, logging to
~/Library/Logs/heavy.log. Each run alone records when it ran and how it ended.

When HEAVY_PENDING_LAUNCHER holds a command, the pending mark keeps it and the
later start runs behind it, as `LAUNCHER VAR=value... heavy --alone --pending
COMMAND`, so a launcher such as `env` that hands the job to another program
still hands over the one that starts later.

With --for-tyler, for a job Tyler waits on, the job waits only for critical
memory pressure and for earlier jobs Tyler waits on, of which
FOR_TYLER_AT_ONCE run at a time. A job paused because memory is strained makes
room for it, so it doesn't wait for that one. Its record says Tyler waits on it, so memory-watch never
pauses it, and while it runs moves every other job, except a pre-push check, to
macOS's background state, which keeps them to the efficiency cores. They go back
the moment it ends. One that fails after that hears it was slowed.

--for-tyler counts only while Tyler waits: his newest message in the session
that runs the job, or in one that started it, is newer than that session's last
final reply. Agents' lib/awaited.py works that out. Otherwise the job runs as an
ordinary one, and heavy says so. When it can't be worked out, the mark counts,
since slowing Tyler down is the worse mistake.

With --pre-push, which push-tests.py gives the checks it runs before a push,
the job's record says so, and memory-watch never pauses it for processor
overload, since its tests are timed. Strained memory can still pause it.
HEAVY_STARTED gives each job the start time its record holds, so a job can find
itself in memory-watch's record of what it paused.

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
running it knows a paused job resumes by itself and needn't kill it. When a job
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
import select
import shlex
import shutil
import signal
import subprocess
import sys
import time
from contextlib import closing, suppress
from dataclasses import dataclass
from datetime import UTC, datetime
from itertools import islice
from pathlib import Path
from typing import TYPE_CHECKING, NoReturn, Protocol, cast

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable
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
WAITING_PREFIX = "waiting-"
JOINING_PREFIX = "joining-"
LINE = "line"
GATE = "gate"
# The stuck scan finds each running job's record by this name.
RECORD_PREFIX = "slot-"
WRITING_PREFIX = "writing-"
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
FOR_TYLER_AT_ONCE = 3
MEMORY_EPISODE = Path.home() / ".local" / "state" / "agents" / "memory-episode.json"
AGENTS_LIB = Path.home() / ".local" / "share" / "agents" / "current" / "lib"
DOTFILES_SNAPSHOTS = Path.home() / ".local" / "share" / "dotfiles"
USAGE_ERROR = 2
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


def described(record: JSON) -> str:
    started = record.get("started")
    since = (
        f"{datetime.fromisoformat(started).astimezone():%H:%M}, "
        f"{(datetime.now(UTC) - datetime.fromisoformat(started)).total_seconds() / 60:.0f} min ago"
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
            return
        record = job_record(command)
        causes = "; ".join(
            f"{seconds:.0f}s on {cause}"
            for cause, seconds in sorted(
                self.seconds.items(), key=lambda each: -each[1]
            )
        )
        line = f"{datetime.now().astimezone().isoformat(timespec='seconds')} heavy: `{record['command']}` in {record['folder']} waited {total:.0f}s to start: {causes}"
        LOG.parent.mkdir(parents=True, exist_ok=True)
        with LOG.open("a") as log:
            _ = log.write(" ".join(line.split()) + "\n")


def place_in_line(ticket: int) -> Path:
    return SLOTS / f"{WAITING_PREFIX}{ticket}"


def tickets_in_line() -> list[int]:
    return [
        int(number)
        for entry in SLOTS.iterdir()
        if entry.name.startswith(WAITING_PREFIX)
        and (number := entry.name.removeprefix(WAITING_PREFIX)).isdigit()
    ]


def join_line(command: list[str], *, for_tyler: bool) -> tuple[int, int]:
    SLOTS.mkdir(mode=0o700, parents=True, exist_ok=True)
    line = os.open(SLOTS / LINE, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.lockf(line, fcntl.LOCK_EX)
        ticket = 1 + max(tickets_in_line(), default=0)
        joining = SLOTS / f"{JOINING_PREFIX}{os.getpid()}"
        mark = os.open(joining, os.O_RDWR | os.O_CREAT | os.O_TRUNC, 0o600)
        fcntl.lockf(mark, fcntl.LOCK_EX)
        os.write(
            mark,
            json.dumps(
                job_record(command) | ({"forTyler": True} if for_tyler else {})
            ).encode(),
        )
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


def tyler_waits_at(place: Path) -> bool:
    try:
        record = cast("JSON", parse_json(place.read_bytes()))
    except OSError, ValueError:
        return False
    return record.get("forTyler") is True


def tyler_waits() -> bool:
    """Whether a job Tyler waits on runs or is in line."""
    return any(
        record.get("waitedOnByTyler") is True for record in running_records()
    ) or any(
        tyler_waits_at(place) and still_in_line(place)
        for place in map(place_in_line, tickets_in_line())
    )


def jobs_ahead(ticket: int, *, for_tyler: bool = False) -> int:
    ahead = 0
    for other in sorted(tickets_in_line()):
        if other == ticket:
            continue
        place = place_in_line(other)
        priority = tyler_waits_at(place)
        if (other < ticket if priority == for_tyler else priority) and still_in_line(
            place
        ):
            ahead += 1
    return ahead


def wait_for_turn(command: list[str], *, for_tyler: bool = False) -> int:
    """Waits for the job's turn, and returns the descriptor of the gate, whose shared lock the job holds while it
    runs."""
    mark, ticket = join_line(command, for_tyler=for_tyler)
    try:
        return wait_in_line(command, ticket, for_tyler=for_tyler)
    finally:
        place_in_line(ticket).unlink(missing_ok=True)
        os.close(mark)


def wait_for_quiet(command: list[str], within: float | None) -> int | None:
    """Waits for a moment when no heavy job runs, and returns the descriptor of the gate, whose exclusive lock the job
    holds while it runs, or None when no such moment came within that many seconds."""
    SLOTS.mkdir(mode=0o700, parents=True, exist_ok=True)
    gate = os.open(SLOTS / GATE, os.O_RDWR | os.O_CREAT, 0o600)
    deadline = None if within is None else time.monotonic() + within
    said = False
    waited = Waited()
    while overloaded() or tyler_waits() or not try_lock(gate, fcntl.LOCK_EX):
        if deadline is not None and time.monotonic() >= deadline:
            os.close(gate)
            return None
        if not said:
            said = True
            print(
                f"heavy: waiting for a moment with no heavy job running, while jobs that arrive start as usual: {running_jobs()}",
                file=sys.stderr,
                flush=True,
            )
        time.sleep(POLL_SECONDS)
        waited.on("a moment with no heavy job running")
    waited.log(command)
    return gate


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


def hold_up(ahead: int, gate: int, *, for_tyler: bool) -> Hold | None:
    """What keeps the job from starting now, or nothing, once it holds the gate."""
    every = holds_every_job(for_tyler=for_tyler)
    if ahead > 0:
        alone = ran_alone()
        if alone is not None:
            behind = alone
        elif every is not None:
            behind = every.cause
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


def wait_in_line(command: list[str], ticket: int, *, for_tyler: bool) -> int:
    said: set[str] = set()
    waited = Waited()
    SLOTS.mkdir(mode=0o700, parents=True, exist_ok=True)
    gate = os.open(SLOTS / GATE, os.O_RDWR | os.O_CREAT, 0o600)
    while (
        hold := hold_up(
            jobs_ahead(ticket, for_tyler=for_tyler), gate, for_tyler=for_tyler
        )
    ) is not None:
        if hold.kind not in said:
            said.add(hold.kind)
            print(f"heavy: {hold.said}", file=sys.stderr, flush=True)
        time.sleep(POLL_SECONDS)
        waited.on(hold.cause)
    waited.log(command)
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
        record.get(mark) is True for mark in ("alone", "waitedOnByTyler", "prePush")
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

    def begin(self) -> None:
        self.since = time.monotonic()

    def end(self) -> None:
        if self.since is not None:
            self.total += time.monotonic() - self.since
            self.since = None


def told_changes(pid: int, still: Standstill, hold: IdleSleepHold) -> None:
    """Says on stderr each time the job stops or continues, and keeps how long it stood still."""
    while (
        seen := os.waitid(os.P_PID, pid, os.WSTOPPED | os.WCONTINUED | os.WNOHANG)
    ) is not None:
        at = datetime.now().astimezone().strftime("%H:%M")
        match seen.si_code:
            case os.CLD_STOPPED if still.since is None:
                if (reason := pause_reason(pid)) is not None:
                    said = f"paused by memory-watch at {at} because {reason}; it resumes on its own"
                else:
                    said = f"stopped at {at} by something other than memory-watch; it waits until that resumes it"
                print(f"heavy: {said}", file=sys.stderr, flush=True)
                hold.release()
                still.begin()
            case os.CLD_CONTINUED if still.since is not None:
                print(f"heavy: resumed at {at}", file=sys.stderr, flush=True)
                hold.acquire()
                still.end()
            case os.CLD_STOPPED | os.CLD_CONTINUED:
                continue
            case other:
                raise ValueError(
                    f"waitid reported si_code {other} for a stop or continue"
                )


def wait_for_exit(pid: int, still: Standstill, hold: IdleSleepHold) -> None:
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
        told_changes(pid, still, hold)
        while True:
            events = queue.control(None, len(watched))
            if any(
                event.filter == select.KQ_FILTER_PROC
                and event.fflags & select.KQ_NOTE_EXIT
                for event in events
            ):
                return
            told_changes(pid, still, hold)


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


def start_pending_alone() -> None:
    """Starts the job that waits to run alone, when no heavy job runs and none waits. The mark is claimed by renaming
    it, so two jobs that end together start it once."""
    mark = SLOTS / PENDING_MARK
    if (
        not mark.exists()
        or len(running_records()) > 0
        or any(still_in_line(place_in_line(ticket)) for ticket in tickets_in_line())
    ):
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


def run(
    command: list[str],
    *,
    alone: bool = False,
    pending: bool = False,
    for_tyler: bool = False,
    pre_push: bool = False,
) -> int:
    recorded = job_record(command)
    try:
        job = subprocess.Popen(
            command,
            env=os.environ | {INSIDE_JOB: "1", JOB_STARTED: str(recorded["started"])},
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
    record = {
        "gate": os.getpid(),
        "group": job.pid,
        "alone": alone,
        **recorded,
    }
    if pending:
        record["pending"] = True
    if for_tyler:
        record["waitedOnByTyler"] = True
    if pre_push:
        record["prePush"] = True
    path = SLOTS / f"{RECORD_PREFIX}{os.getpid()}"
    written = SLOTS / f"{WRITING_PREFIX}{os.getpid()}"
    kept = os.open(written, os.O_RDWR | os.O_CREAT | os.O_TRUNC, 0o600)
    fcntl.lockf(kept, fcntl.LOCK_EX)
    os.write(kept, json.dumps(record).encode())
    written.rename(path)
    hold = IdleSleepHold()
    hold.acquire()
    still = Standstill()
    try:
        wait_for_exit(job.pid, still, hold)
    finally:
        hold.release()
    path.unlink(missing_ok=True)
    os.close(kept)
    status = job.wait()
    still.end()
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


def main() -> None:
    signal.signal(signal.SIGINT, signal.SIG_DFL)
    _ = held_snapshot(Path(__file__))
    arguments = sys.argv[1:]
    alone = arguments[:1] == ["--alone"]
    arguments = arguments[1:] if alone else arguments
    pending = alone and arguments[:1] == ["--pending"]
    arguments = arguments[1:] if pending else arguments
    for_tyler = arguments[:1] == ["--for-tyler"]
    arguments = arguments[1:] if for_tyler else arguments
    pre_push = arguments[:1] == ["--pre-push"]
    command = arguments[1:] if pre_push else arguments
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
        replace_with(command)
    for_tyler = for_tyler and tyler_is_waiting()
    if not for_tyler:
        _ = os.nice(BACKGROUND_NICENESS)
    if alone:
        gate = wait_for_quiet(command, 0 if pending else None)
        if gate is None:
            since = leave_pending(command)
            print(
                f"heavy: {shown(shlex.join(command))} waits for a moment with no heavy job running, pending since "
                f"{datetime.fromisoformat(since).astimezone():%b %d %H:%M}, and the next heavy job to end with none "
                f"other running starts it; {last_alone()}",
                file=sys.stderr,
            )
            sys.exit(PENDING)
        status = run(
            command,
            alone=True,
            pending=pending,
            for_tyler=for_tyler,
            pre_push=pre_push,
        )
        record_alone(command, status)
        exit_as(status)
    build = build_for_run(command)
    gate = wait_for_turn(command if build is None else build, for_tyler=for_tyler)
    status = run(
        command if build is None else build, for_tyler=for_tyler, pre_push=pre_push
    )
    os.close(gate)
    start_pending_alone()
    if build is None or status != 0:
        exit_as(status)
    replace_with(command)


if __name__ == "__main__":
    main()
