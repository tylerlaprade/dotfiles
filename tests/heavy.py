from __future__ import annotations

import io
import json
import os
import pty
import select
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from contextlib import (
    AbstractContextManager,
    redirect_stderr,
    redirect_stdout,
    suppress,
)
from datetime import UTC, datetime, timedelta
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from types import SimpleNamespace
from typing import (
    IO,
    TYPE_CHECKING,
    NoReturn,
    Protocol,
    TypedDict,
    Unpack,
    cast,
    override,
)
from unittest import mock

if TYPE_CHECKING:
    from collections.abc import Callable

REPOSITORY = Path(__file__).resolve().parents[1]
GATE = REPOSITORY / "scripts" / "heavy.py"
sys.path.insert(0, str(GATE.parent))
GIB = 1 << 30
HOLD_LOCK = """
import fcntl, os, sys, time
held = os.open(sys.argv[1], os.O_RDWR | os.O_CREAT, 0o600)
fcntl.lockf(held, fcntl.LOCK_SH if sys.argv[2:] == ["shared"] else fcntl.LOCK_EX)
print("held", flush=True)
time.sleep(300)
"""
PROBE_LOCK = """
import fcntl, os, sys
descriptor = os.open(sys.argv[1], os.O_RDWR)
try:
    fcntl.lockf(descriptor, (fcntl.LOCK_SH if sys.argv[2:] == ["shared"] else fcntl.LOCK_EX) | fcntl.LOCK_NB)
except OSError:
    sys.exit(1)
"""
RUN_ONE_JOB = """
import sys
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
spec = spec_from_file_location("heavy", sys.argv[1])
gate = module_from_spec(spec)
spec.loader.exec_module(gate)
gate.SLOTS = Path(sys.argv[2])
gate.LOG = gate.SLOTS / "heavy.log"
sys.exit(gate.run(["/bin/sh", "-c", sys.argv[3]]))
"""
REPORT_GROUP = """
import os, sys
open(sys.argv[1], "w").write(f"{os.getpgrp()} {os.getpid()}")
"""
WAIT_IN_LINE = """
import sys
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
spec = spec_from_file_location("heavy", sys.argv[1])
gate = module_from_spec(spec)
spec.loader.exec_module(gate)
gate.SLOTS = Path(sys.argv[2])
gate.LOG = gate.SLOTS / "heavy.log"
gate.overloaded = lambda: False
gate.memory_pressure = lambda: 1
gate.battery_hold = lambda: None
gate.POLL_SECONDS = float(sys.argv[4])
join_line = gate.join_line
def joined(*args, **kwargs):
    place = join_line(*args, **kwargs)
    print("joined", flush=True)
    sys.stdin.readline()
    return place
gate.join_line = joined
gate.wait_for_turn([sys.argv[3]])
print("turn", flush=True)
sys.stdin.readline()
"""
REPLY_SECONDS = 60


def reply(process: subprocess.Popen[str]) -> str:
    output = cast("IO[str]", process.stdout)
    nothing: list[IO[str]] = []
    ready, _, _ = select.select([output], nothing, nothing, REPLY_SECONDS)
    return output.readline() if len(ready) > 0 else ""


def lock_held_by_another_process(path: Path, *, against_shared: bool = False) -> bool:
    """Whether another process holds a lock on path that keeps out an exclusive lock, or a shared one if asked."""
    probe = subprocess.run(
        [
            sys.executable,
            "-I",
            "-c",
            PROBE_LOCK,
            str(path),
            *(["shared"] if against_shared else []),
        ],
        check=False,
    )
    return probe.returncode == 1


class Marks(TypedDict, total=False):
    alone: bool
    pending: bool
    for_tyler: bool
    pre_push: bool
    timed: bool


class CachedRole(Protocol):
    def __call__(self) -> bool: ...

    def cache_clear(self) -> None: ...


class Heavy(Protocol):
    tell_stops: Callable[[set[str]], None]
    SETTLE_SECONDS: int
    FOR_TYLER_AT_ONCE: int
    BACKGROUND_NICENESS: int
    ON_WALL_POWER: float
    PMSET: str
    stays_plugged_in: CachedRole

    def battery_hold(self) -> object: ...

    def print_waits(self, times: list[str], /) -> None: ...

    def wait_for_turn(
        self, command: list[str], /, *, for_tyler: bool = False
    ) -> tuple[int, bool]: ...

    def jobs_ahead(self, ticket: int, /, *, for_tyler: bool = False) -> int: ...

    def wait_for_quiet(
        self, command: list[str], /, *, pending: bool = False, for_tyler: bool = False
    ) -> tuple[int, bool] | None: ...

    def build_for_run(self, command: list[str], /) -> list[str] | None: ...

    def run(
        self,
        command: list[str],
        /,
        *,
        shared_gate: int | None = None,
        **marks: Unpack[Marks],
    ) -> int: ...

    def running_jobs(self, *, alone_only: bool = False) -> str: ...

    def main(self) -> None: ...

    def start_pending_alone(self) -> None: ...

    def record_alone(self, command: list[str], status: int, /) -> None: ...

    def forward(self, group: int, signum: int, /) -> None: ...

    def held_snapshot(self, script: Path, /) -> int | None: ...

    def exit_as(self, status: int, /) -> NoReturn: ...

    def tyler_is_waiting(self) -> bool: ...


def load_gate() -> Heavy:
    spec = spec_from_file_location("heavy", GATE)
    if spec is None or spec.loader is None:
        raise ImportError(GATE)
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return cast("Heavy", module)


gate = load_gate()


def wait_for_turn(command: list[str], *, for_tyler: bool = False) -> int:
    return gate.wait_for_turn(command, for_tyler=for_tyler)[0]


run = gate.run
build_for_run = gate.build_for_run


class Gate(unittest.TestCase):
    slots: Path

    @override
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.slots = Path(folder.name)
        for name, value in (
            ("SLOTS", self.slots),
            ("LOG", self.slots / "heavy.log"),
            ("memory_pressure", lambda: 1),
            ("battery_seconds_left", lambda: gate.ON_WALL_POWER),
            ("overloaded", lambda: False),
        ):
            patcher = mock.patch.object(gate, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def hold_lock(self, path: Path, *, shared: bool = False) -> subprocess.Popen[str]:
        holder = subprocess.Popen(
            [
                sys.executable,
                "-I",
                "-c",
                HOLD_LOCK,
                str(path),
                *(["shared"] if shared else []),
            ],
            stdout=subprocess.PIPE,
            text=True,
        )
        self.addCleanup(holder.communicate)
        self.addCleanup(holder.kill)
        self.assertEqual(reply(holder), "held\n")
        return holder

    def join_as_waiter(self, name: str, poll_seconds: float) -> subprocess.Popen[str]:
        places = len(list(self.slots.glob("waiting-*")))
        waiter = subprocess.Popen(
            [
                sys.executable,
                "-I",
                "-c",
                WAIT_IN_LINE,
                str(GATE),
                str(self.slots),
                name,
                str(poll_seconds),
            ],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
        )
        self.addCleanup(waiter.communicate)
        self.addCleanup(waiter.kill)
        self.assertEqual(reply(waiter), "joined\n")
        self.assertEqual(len(list(self.slots.glob("waiting-*"))), places + 1)
        release = cast("IO[str]", waiter.stdin)
        _ = release.write("continue\n")
        release.flush()
        return waiter

    def test_promoting_a_waiter_keeps_its_ticket_until_earlier_marked_jobs_leave(
        self,
    ) -> None:
        self.hold_lock(self.slots / "gate")
        first = self.hold_place(1, for_tyler=True)
        self.hold_place(2)
        waiter = self.join_as_waiter("build", 0.02)
        with mock.patch.object(gate, "tyler_is_waiting", return_value=True):
            status, said = self.run_main("--promote", str(waiter.pid))
            self.assertEqual(status, 0, said)
            self.assertEqual(gate.jobs_ahead(4, for_tyler=True), 2)
            self.assertTrue(lock_held_by_another_process(self.slots / "waiting-3"))
            first.kill()
            first.wait()
            self.assertEqual(reply(waiter), "turn\n")
            status, said = self.run_main("--promote", str(waiter.pid))
            self.assertNotEqual(status, 0)
            self.assertIn("not waiting", said)

    def test_waiters_start_in_the_order_they_arrived(self) -> None:
        holder = self.hold_lock(self.slots / "gate")
        waiters = [
            self.join_as_waiter(name, poll_seconds)
            for name, poll_seconds in (("first", 0.3), ("second", 0.1), ("third", 0.02))
        ]
        holder.kill()
        holder.wait()
        for waiter in waiters:
            self.assertEqual(reply(waiter), "turn\n")
            cast("IO[str]", waiter.stdin).close()
            waiter.wait()

    def test_a_newcomer_waits_behind_a_live_waiter_until_it_dies(self) -> None:
        for death in (signal.SIGKILL, signal.SIGTERM, signal.SIGHUP):
            with self.subTest(death=death.name):
                place = self.slots / "waiting-1"
                waiter = self.hold_lock(place)

                def dies(
                    _seconds: float,
                    waiter: subprocess.Popen[str] = waiter,
                    death: signal.Signals = death,
                ) -> None:
                    waiter.send_signal(death)
                    waiter.wait()

                said = io.StringIO()
                with (
                    mock.patch("time.sleep", side_effect=dies),
                    redirect_stderr(said),
                ):
                    os.close(wait_for_turn(["cargo", "build"]))
                self.assertIn("waiting behind 1 earlier job(s)", said.getvalue())
                self.assertFalse(place.exists())

    def test_a_job_inside_a_heavy_job_starts_without_waiting(self) -> None:
        def no_turn(_command: list[str]) -> int:
            raise AssertionError("waited in line")

        started: list[list[str]] = []

        def start(command: list[str]) -> NoReturn:
            started.append(command)
            raise SystemExit(0)

        with (
            mock.patch.object(gate, "wait_for_turn", no_turn),
            mock.patch.object(gate, "replace_with", start),
            mock.patch.dict(os.environ, {"HEAVY_JOB": "1"}),
            mock.patch.object(sys, "argv", ["heavy", "true"]),
            self.assertRaises(SystemExit),
        ):
            gate.main()
        self.assertEqual(started, [["true"]])

    def test_priority_belongs_to_the_build_inside_an_agent_session(self) -> None:
        for command in (
            ["codex", "exec", "test"],
            ["/bin/codex", "--model", "test", "app-server"],
            ["claude", "-p", "test"],
            ["env", "NAME=value", "claude", "--print", "test"],
        ):
            with (
                self.subTest(command=command),
                mock.patch("shutil.which", return_value="/bin/true"),
                mock.patch.object(gate, "tyler_is_waiting", return_value=True),
                mock.patch.object(
                    gate, "wait_for_turn", side_effect=AssertionError("queued")
                ),
            ):
                status, said = self.run_main("--for-tyler", *command)
                self.assertEqual(status, 2)
                self.assertIn("wrap the build or test", said)

    def test_a_job_yields_the_cpu_unless_tyler_waits_on_it(self) -> None:
        cases: list[tuple[list[str], list[int]]] = [
            (["true"], [gate.BACKGROUND_NICENESS]),
            (["--for-tyler", "true"], []),
        ]
        for arguments, niceness in cases:
            raised: list[int] = []
            with (
                mock.patch.object(subprocess, "Popen", side_effect=SystemExit(0)),
                mock.patch.object(gate, "tyler_is_waiting", return_value=True),
                mock.patch.object(os, "nice", raised.append),
                mock.patch.dict(os.environ),
                mock.patch.object(sys, "argv", ["heavy", *arguments]),
                self.assertRaises(SystemExit),
            ):
                _ = os.environ.pop("HEAVY_JOB", None)
                gate.main()
            self.assertEqual(raised, niceness)

    def test_a_job_tyler_is_not_waiting_on_runs_as_an_ordinary_one(self) -> None:
        waited: list[bool] = []
        raised: list[int] = []

        def stop_before_waiting(
            _command: list[str], *, for_tyler: bool = False, pre_push: bool = False
        ) -> int:
            self.assertFalse(pre_push)
            waited.append(for_tyler)
            raise SystemExit(0)

        with (
            mock.patch.object(gate, "wait_for_turn", stop_before_waiting),
            mock.patch.object(gate, "tyler_is_waiting", return_value=False),
            mock.patch.object(os, "nice", raised.append),
            mock.patch.dict(os.environ),
            mock.patch.object(sys, "argv", ["heavy", "--for-tyler", "true"]),
            self.assertRaises(SystemExit),
        ):
            _ = os.environ.pop("HEAVY_JOB", None)
            gate.main()
        self.assertEqual(waited, [False])
        self.assertEqual(raised, [])

    def asked_whether_tyler_waits(
        self, answer: Callable[[list[str]], str | None] | None, caller: object
    ) -> tuple[bool, str]:
        said = io.StringIO()
        awaited = None if answer is None else SimpleNamespace(why_not_awaited=answer)
        with (
            mock.patch.dict(sys.modules, {"awaited": awaited}),
            mock.patch("agent_session.current_session", return_value=caller),
            mock.patch.object(sys, "path", [*sys.path]),
            redirect_stderr(said),
        ):
            return gate.tyler_is_waiting(), said.getvalue()

    def test_the_mark_counts_while_tyler_waits_on_the_session_or_its_starter(
        self,
    ) -> None:
        asked: list[list[str]] = []
        starter = SimpleNamespace(id="starter", started_by=None)
        caller = SimpleNamespace(id="caller", started_by=starter)
        self.assertEqual(
            self.asked_whether_tyler_waits(asked.append, caller), (True, "")
        )
        self.assertEqual(asked, [["caller", "starter"]])

    def test_a_mark_that_does_not_count_says_why_in_one_line(self) -> None:
        caller = SimpleNamespace(id="caller", started_by=None)
        self.assertEqual(
            self.asked_whether_tyler_waits(
                lambda _callers: "he had his answer", caller
            ),
            (
                False,
                "heavy: running this as an ordinary job, not --for-tyler: he had his answer\n",
            ),
        )

    def test_the_mark_counts_when_nothing_can_say_whether_tyler_waits(self) -> None:
        def unreadable(_callers: list[str]) -> str | None:
            raise LookupError("no transcript")

        caller = SimpleNamespace(id="caller", started_by=None)
        for answer in (unreadable, None):
            waits, said = self.asked_whether_tyler_waits(answer, caller)
            self.assertTrue(waits)
            self.assertIn("couldn't tell whether Tyler is waiting", said)
            self.assertEqual(said.count("\n"), 1)

    def test_the_mark_counts_in_a_terminal_no_agent_runs(self) -> None:
        self.assertEqual(self.asked_whether_tyler_waits(None, None), (True, ""))

    def test_jobs_start_together_with_no_limit_on_their_number(self) -> None:
        running = [self.hold_lock(self.slots / "gate", shared=True) for _ in range(3)]
        said = io.StringIO()
        with redirect_stderr(said):
            held = wait_for_turn(["cargo", "build"])
        os.close(held)
        self.assertEqual(said.getvalue(), "")
        self.assertEqual(len(running), 3)

    def test_a_job_waits_while_one_runs_alone_and_names_it(self) -> None:
        holder = self.hold_lock(self.slots / "gate")
        (self.slots / "slot-1").write_text(
            json.dumps(
                {
                    "gate": os.getpid(),
                    "alone": True,
                    "started": "2026-12-01T10:00:00+00:00",
                    "command": "brew upgrade",
                    "folder": "~",
                }
            )
        )

        def upgrade_ends(_seconds: float) -> None:
            if holder.poll() is None:
                holder.kill()
                holder.wait()

        said = io.StringIO()
        with mock.patch("time.sleep", side_effect=upgrade_ends), redirect_stderr(said):
            os.close(wait_for_turn(["cargo", "build"]))
        self.assertRegex(
            said.getvalue(),
            r"waiting for `brew upgrade` in ~ since \d\d:\d\d, \d+ min ago, which runs alone, to finish",
        )

    def test_a_message_cuts_a_long_command_and_the_records_keep_it_whole(self) -> None:
        script = "print('step')\n" * 500
        self.hold_lock(self.slots / "gate", shared=True)
        gate.record_alone(["python3", "-c", script], 0)
        status, said = self.run_main("--alone", "--pending", "true", script)
        self.assertEqual(status, 75)
        self.assertEqual(said.count("…"), 2)
        self.assertLess(len(said), 1000)
        self.assertEqual(self.pending()["command"], ["true", script])
        record = self.slots / "slot-1"
        _ = record.write_text(
            json.dumps({"command": script, "folder": "~", "gate": os.getpid()})
        )
        self.assertLess(len(gate.running_jobs()), 300)

    def log_after_waiting(self, seconds: float, *, behind: int = 0) -> str:
        """What heavy logs for a job that a job running alone held back that long, behind that many others in line."""
        holder = self.hold_lock(self.slots / "gate")
        record = self.slots / "slot-1"
        _ = record.write_text(
            json.dumps(
                {
                    "gate": os.getpid(),
                    "alone": True,
                    "started": "2026-12-01T10:00:00+00:00",
                    "command": "bash window.sh",
                    "folder": "~/Code/go2rust",
                }
            )
        )
        ahead = [
            self.hold_place(number, for_tyler=False) for number in range(1, behind + 1)
        ]
        clock = 1000.0

        def benchmark_ends(_seconds: float) -> None:
            nonlocal clock
            clock += seconds
            for process in (holder, *ahead):
                process.kill()
                _ = process.wait()
            record.unlink(missing_ok=True)

        log = self.slots / "logs" / "heavy.log"
        with (
            mock.patch.object(gate, "LOG", log),
            mock.patch("time.monotonic", side_effect=lambda: clock),
            mock.patch("time.sleep", side_effect=benchmark_ends),
            redirect_stderr(io.StringIO()),
        ):
            os.close(wait_for_turn(["cargo", "test"]))
        return log.read_text() if log.exists() else ""

    def test_a_wait_over_a_minute_is_logged_with_the_job_that_ran_alone(self) -> None:
        for behind in (0, 1):
            with self.subTest(behind=behind):
                self.assertRegex(
                    self.log_after_waiting(540, behind=behind),
                    r"^\S+ heavy: `cargo test` in \S+ waited 540s to start: 540s on `bash window.sh` in ~/Code/go2rust, which ran alone\n$",
                )
                (self.slots / "logs" / "heavy.log").unlink()

    def waits_printed(self, log: str, *times: str) -> list[dict[str, object]]:
        path = self.slots / "counted.log"
        _ = path.write_text(log)
        said = io.StringIO()
        with mock.patch.object(gate, "LOG", path), redirect_stdout(said):
            gate.print_waits(list(times))
        return [
            cast("dict[str, object]", json.loads(line))
            for line in said.getvalue().splitlines()
        ]

    def test_waits_are_summed_by_the_day_and_cause_from_when_each_began(self) -> None:
        job = "heavy: `sh -c 'a; 5s on b'` in ~/Code/x waited"
        first, *days, every = self.waits_printed(
            f"2026-12-31T10:00:00-05:00 {job} 7200s to start: 7200s on processor overload\n"
            f"2026-12-31T12:20:00-05:00 {job} 1200s to start: 480s on `npm test; 9s on x` in ~/a; 720s on processor overload\n"
            f"2026-12-31T12:25:00-05:00 {job} 1200s to start: 1200s on processor overload\n"
            "==> Upgrading something\n"
            "2026-12-31T12:26:00-05:00 heavy: a job started after 7s\n"
            f"2027-01-01T12:10:00-05:00 {job} 360s to start: 360s on earlier jobs in line\n"
            f"2027-01-01T14:10:00-05:00 {job} 600s to start: 600s on earlier jobs in line\n",
            "2026-12-31T09:00:00-05:00",
            "2027-01-01T14:00:00-05:00",
        )
        self.assertEqual(
            first,
            {
                "day": "2026-12-31",
                "waits": 2,
                "starts_within_a_minute": 1,
                "waits_over_seconds": {"60": 2, "300": 2, "900": 2},
                "median_seconds": 1200,
                "ninetieth_seconds": 1200,
                "clock_hours": 0.42,
                "job_hours": 0.67,
                "job_hours_by_cause": {"processor overload": 0.53, "another job": 0.13},
            },
        )
        self.assertEqual([day["day"] for day in days], ["2027-01-01"])
        self.assertEqual((every["day"], every["waits"]), ("all", 3))
        self.assertEqual(every["clock_hours"], 0.52)

    def test_every_real_start_is_counted_by_whether_it_waited_a_minute(self) -> None:
        for waited, counted in ((540, (1, 0)), (60, (0, 1))):
            with self.subTest(waited=waited):
                line = self.log_after_waiting(waited)
                (self.slots / "logs" / "heavy.log").unlink()
                since = datetime.now(UTC) - timedelta(hours=1)
                every = self.waits_printed(line, since.isoformat())[-1]
                self.assertEqual(
                    (every["waits"], every["starts_within_a_minute"]), counted
                )

    def test_a_job_that_runs_alone_waits_for_a_quiet_moment_and_holds_back_no_one_meanwhile(
        self,
    ) -> None:
        running = self.hold_lock(self.slots / "gate", shared=True)
        arrivals: list[subprocess.Popen[str]] = []

        def an_arrival_starts_then_all_end(_seconds: float) -> None:
            if len(arrivals) == 0:
                arrivals.append(subprocess.Popen(["true"]))
                arrivals[0].wait()
                arrivals[0] = self.join_as_waiter("arrival", 0.02)
                self.assertEqual(reply(arrivals[0]), "turn\n")
                cast("IO[str]", arrivals[0].stdin).close()
                arrivals[0].wait()
                running.kill()
                running.wait()

        said = io.StringIO()
        with (
            mock.patch("time.sleep", side_effect=an_arrival_starts_then_all_end),
            redirect_stderr(said),
        ):
            held = gate.wait_for_quiet(["brew", "upgrade"])
        self.assertIsNotNone(held)
        self.addCleanup(os.close, cast("tuple[int, bool]", held)[0])
        self.assertIn(
            "waiting for a moment with no heavy job running. After 5 min new jobs wait",
            said.getvalue(),
        )
        self.assertTrue(
            lock_held_by_another_process(self.slots / "gate", against_shared=True)
        )
        self.assertEqual(run(["true"], alone=True), 0)

    def quiet_after(
        self, polls: list[Callable[[], None]], *, for_tyler: bool = False
    ) -> str:
        """What a job that runs alone says while it waits, with each of the polls run in turn as it sleeps, a minute
        apart."""
        clock = 0.0
        left = iter(polls)

        def a_minute_passes(_seconds: float) -> None:
            nonlocal clock
            clock += 60
            next(left)()

        said = io.StringIO()
        with (
            mock.patch.object(gate, "LOG", self.slots / "log"),
            mock.patch.object(time, "monotonic", side_effect=lambda: clock),
            mock.patch.object(time, "sleep", side_effect=a_minute_passes),
            redirect_stderr(said),
        ):
            held = gate.wait_for_quiet(["true"], for_tyler=for_tyler)
        self.assertEqual(list(left), [])
        self.assertEqual(self.places(), [])
        os.close(cast("tuple[int, bool]", held)[0])
        self.quiet_request().unlink(missing_ok=True)
        return said.getvalue()

    def places(self) -> list[str]:
        return sorted(place.name for place in self.slots.glob("waiting-*"))

    def quiet_request(self) -> Path:
        return self.slots / f"quiet-{os.getpid()}"

    def running_job(self, **marks: bool) -> tuple[subprocess.Popen[bytes], Path]:
        job = subprocess.Popen(["/bin/sleep", "60"], process_group=0)
        self.addCleanup(job.wait)
        self.addCleanup(job.kill)
        record = self.record_job(job.pid, datetime.now(UTC) - timedelta(hours=1))
        kept = cast("dict[str, object]", json.loads(record.read_text()))
        _ = record.write_text(json.dumps(kept | marks))
        return job, record

    def stop(self, job: subprocess.Popen[bytes]) -> None:
        os.killpg(job.pid, signal.SIGSTOP)
        _ = os.waitid(os.P_PID, job.pid, os.WSTOPPED | os.WNOWAIT)

    def test_a_job_that_runs_alone_waits_then_holds_the_line_then_asks_for_quiet(
        self,
    ) -> None:
        job, _ = self.running_job()
        seen: list[tuple[int, bool]] = []

        def look() -> None:
            seen.append((len(self.places()), self.quiet_request().exists()))

        def paused() -> None:
            look()
            self.assertTrue(lock_held_by_another_process(self.quiet_request()))
            self.stop(job)

        said = self.quiet_after([look] * 6 + [paused])
        self.assertEqual(seen, [(0, False)] * 5 + [(1, False), (1, True)])
        self.assertIn("After 5 min new jobs wait for this one", said)

    def test_a_stopped_job_counts_as_running_until_quiet_is_asked_for(self) -> None:
        job, record = self.running_job()
        self.stop(job)

        def ends() -> None:
            self.assertFalse(self.quiet_request().exists())
            record.unlink()

        _ = self.quiet_after([ends])

    def test_a_job_that_runs_alone_goes_ahead_of_every_waiter_but_those_tyler_waits_on(
        self,
    ) -> None:
        _ = self.hold_place(3, alone=True)
        self.assertEqual(gate.jobs_ahead(2), 1)
        self.assertEqual(gate.jobs_ahead(4, for_tyler=True), 0)
        _ = self.hold_place(5, for_tyler=True, alone=True)
        self.assertEqual(gate.jobs_ahead(6, for_tyler=True), 0)

    def test_a_waiter_keeps_its_place_locked_however_often_it_looks_at_the_line(
        self,
    ) -> None:
        _, record = self.running_job()
        ordinary = self.hold_place(1)

        def look() -> None:
            mine = [name for name in self.places() if name != "waiting-1"]
            self.assertEqual(len(mine), 1)
            self.assertTrue(lock_held_by_another_process(self.slots / mine[0]))

        def ends() -> None:
            look()
            record.unlink()
            ordinary.kill()
            _ = ordinary.wait()
            (self.slots / "waiting-1").unlink()

        _ = self.quiet_after([look, ends], for_tyler=True)

    def test_a_killed_job_that_held_the_line_and_asked_for_quiet_leaves_neither_held(
        self,
    ) -> None:
        waiter = self.hold_place(1, alone=True)
        asked = self.slots / "quiet-1"
        asker = self.hold_lock(asked)
        self.assertEqual(gate.jobs_ahead(2), 1)
        for process in (waiter, asker):
            process.kill()
            _ = process.wait()
        self.assertEqual(gate.jobs_ahead(2), 0)
        self.assertEqual(self.places(), [])
        _, record = self.running_job()

        def ends() -> None:
            self.assertFalse(asked.exists())
            record.unlink()

        _ = self.quiet_after([ends])

    def test_a_job_that_cannot_start_in_time_lets_the_others_go_on_and_tries_again(
        self,
    ) -> None:
        _, record = self.running_job()
        held: list[bool] = []

        def look() -> None:
            held.append(len(self.places()) == 1)
            if not held[-1]:
                self.assertFalse(self.quiet_request().exists())

        def ends() -> None:
            look()
            record.unlink()

        _ = self.quiet_after([look] * 12 + [ends])
        self.assertEqual(held, [False] * 5 + [True] * 2 + [False] * 5 + [True])

    def test_a_job_that_runs_alone_lets_go_the_moment_tyler_waits_on_another(
        self,
    ) -> None:
        _, record = self.running_job()
        his: list[subprocess.Popen[str]] = []

        def he_waits() -> None:
            self.assertTrue(self.quiet_request().exists())
            his.append(self.hold_place(9, for_tyler=True))

        def he_is_done() -> None:
            self.assertEqual(self.places(), ["waiting-9"])
            self.assertFalse(self.quiet_request().exists())
            his[0].kill()
            _ = his[0].wait()

        def ends() -> None:
            self.assertEqual(len(self.places()), 1)
            record.unlink()

        _ = self.quiet_after([lambda: None] * 6 + [he_waits, he_is_done, ends])

    def test_a_pre_push_check_ends_before_quiet_is_asked_for(self) -> None:
        _, record = self.running_job(prePush=True)

        def ends() -> None:
            self.assertEqual(len(self.places()), 1)
            self.assertFalse(self.quiet_request().exists())
            record.unlink()

        _ = self.quiet_after([lambda: None] * 6 + [ends])

    def test_jobs_that_wait_to_run_alone_join_one_quiet_stretch(self) -> None:
        job, _ = self.running_job()
        first = self.hold_place(1, alone=True)
        asked: list[subprocess.Popen[str]] = []

        def joined() -> None:
            self.assertEqual(self.places(), ["waiting-1", "waiting-2"])
            self.assertFalse(self.quiet_request().exists())
            asked.append(self.hold_lock(self.slots / "quiet-1"))
            self.stop(job)

        def the_first_ends() -> None:
            self.assertTrue(self.quiet_request().exists())
            for process in (first, *asked):
                process.kill()
                _ = process.wait()

        _ = self.quiet_after([joined, the_first_ends])

    def test_a_job_that_arrives_once_quiet_is_asked_for_waits_its_own_time(
        self,
    ) -> None:
        _, record = self.running_job()
        first = self.hold_place(1, alone=True)
        _ = self.hold_lock(self.slots / "quiet-1")

        def ends() -> None:
            self.assertEqual(self.places(), ["waiting-1"])
            first.kill()
            _ = first.wait()
            record.unlink()

        _ = self.quiet_after([ends])

    def test_a_job_that_runs_alone_for_tyler_asks_for_quiet_at_once(self) -> None:
        job, _ = self.running_job()

        def paused() -> None:
            self.assertTrue(self.quiet_request().exists())
            self.stop(job)

        _ = self.quiet_after([lambda: None, paused], for_tyler=True)

    def test_a_job_that_runs_alone_waits_out_critical_memory_pressure(self) -> None:
        with mock.patch.object(gate, "memory_pressure", side_effect=[4, 1]):
            _ = self.quiet_after([lambda: None])

    def test_a_job_held_back_for_one_that_runs_alone_logs_that_as_the_cause(
        self,
    ) -> None:
        alone = self.hold_place(1, alone=True)
        clock = 0.0

        def it_ends(_seconds: float) -> None:
            nonlocal clock
            clock += 90
            alone.kill()
            _ = alone.wait()

        log = self.slots / "log"
        with (
            mock.patch.object(gate, "LOG", log),
            mock.patch.object(time, "monotonic", side_effect=lambda: clock),
            mock.patch.object(time, "sleep", side_effect=it_ends),
            redirect_stderr(io.StringIO()),
        ):
            os.close(wait_for_turn(["true"]))
        self.assertIn("90s on the turn of a job that runs alone", log.read_text())

    def test_a_job_holds_the_gate_only_while_it_is_not_stopped(self) -> None:
        record = self.slots / f"slot-{os.getpid()}"
        done = self.slots / "done"
        path = self.slots / "gate"
        seen: list[bool] = []

        def comes_to_be_held(*, expected: bool) -> bool:
            deadline = time.monotonic() + REPLY_SECONDS
            while lock_held_by_another_process(path) != expected:
                if time.monotonic() > deadline:
                    return not expected
            return expected

        def pause_and_resume() -> None:
            group: int | None = None
            while group is None:
                with suppress(OSError, ValueError, KeyError):
                    group = cast("int", json.loads(record.read_text())["group"])
                time.sleep(0.01)
            seen.append(comes_to_be_held(expected=True))
            os.killpg(group, signal.SIGSTOP)
            seen.append(comes_to_be_held(expected=False))
            os.killpg(group, signal.SIGCONT)
            seen.append(comes_to_be_held(expected=True))
            done.touch()

        threading.Thread(target=pause_and_resume, daemon=True).start()
        with redirect_stderr(io.StringIO()):
            held = wait_for_turn(["true"])
            script = 'until [ -e "$0" ]; do sleep 0.01; done'
            self.assertEqual(run(["sh", "-c", script, str(done)], shared_gate=held), 0)
        os.close(held)
        self.assertEqual(seen, [True, False, True])

    def test_no_job_runs_alone_while_one_tyler_waits_on_runs_or_is_in_line(
        self,
    ) -> None:
        waiter = self.hold_place(1, for_tyler=True)
        self.assertIsNone(gate.wait_for_quiet(["true"], pending=True))
        waiter.kill()
        waiter.wait()
        record = self.record_job(os.getpid(), datetime.now(UTC))
        kept = cast("dict[str, object]", json.loads(record.read_text()))
        _ = record.write_text(json.dumps(kept | {"waitedOnByTyler": True}))
        self.assertIsNone(gate.wait_for_quiet(["true"], pending=True))
        record.unlink()
        held = gate.wait_for_quiet(["true"], pending=True)
        self.assertIsNotNone(held)
        os.close(cast("tuple[int, bool]", held)[0])

    def test_a_job_tyler_waits_on_starts_beside_one_that_runs_alone(self) -> None:
        self.hold_lock(self.slots / "gate")
        said = io.StringIO()
        with (
            mock.patch("time.sleep", side_effect=AssertionError("waited")),
            redirect_stderr(said),
        ):
            os.close(wait_for_turn(["npm", "test"], for_tyler=True))
        self.assertEqual(said.getvalue(), "")

    def run_main(self, *arguments: str) -> tuple[int | str | None, str]:
        outside_a_job = {
            name: value for name, value in os.environ.items() if name != "HEAVY_JOB"
        }
        said = io.StringIO()
        with (
            mock.patch.dict(os.environ, outside_a_job, clear=True),
            mock.patch.object(sys, "argv", ["heavy", *arguments]),
            redirect_stderr(said),
            self.assertRaises(SystemExit) as exit_raised,
        ):
            gate.main()
        return exit_raised.exception.code, said.getvalue()

    def pending(self) -> dict[str, object]:
        return cast(
            "dict[str, object]",
            json.loads((self.slots / "alone-pending.json").read_text()),
        )

    def test_a_pending_job_that_runs_alone_is_marked_while_a_job_runs_and_keeps_when_it_first_waited(
        self,
    ) -> None:
        self.hold_lock(self.slots / "gate", shared=True)
        gate.record_alone(["brew", "upgrade"], 0)
        status, said = self.run_main("--alone", "--pending", "true", "first")
        self.assertEqual(status, 75)
        self.assertIn(
            "heavy: true first waits for a moment with no heavy job running, pending since",
            said,
        )
        self.assertIn("`brew upgrade` last ran alone at", said)
        first = self.pending()
        self.assertEqual(
            (first["command"], first["folder"]), (["true", "first"], str(Path.cwd()))
        )
        self.assertEqual(self.run_main("--alone", "--pending", "true", "second")[0], 75)
        self.assertEqual(
            (self.pending()["command"], self.pending()["since"]),
            (["true", "second"], first["since"]),
        )

    def test_a_pending_job_that_runs_alone_runs_at_once_when_no_job_runs(self) -> None:
        status, _ = self.run_main("--alone", "--pending", "true")
        self.assertEqual(status, 0)
        self.assertFalse((self.slots / "alone-pending.json").exists())
        ran = cast(
            "dict[str, object]",
            json.loads((self.slots / "alone-last.json").read_text()),
        )
        self.assertEqual((ran["command"], ran["status"]), ("true", 0))

    def mark_pending(self, command: list[str]) -> None:
        (self.slots / "alone-pending.json").write_text(
            json.dumps(
                {
                    "command": command,
                    "folder": str(self.slots),
                    "environment": {"PATH": "/usr/bin:/bin"},
                    "since": "2026-12-04T09:00:00+00:00",
                }
            )
        )

    def test_an_overdue_upgrade_gets_a_turn_even_with_jobs_in_line(self) -> None:
        self.mark_pending(["brew", "upgrade"])
        record = self.record_job(os.getpid(), datetime.now(UTC) - timedelta(hours=1))
        check = self.hold_place(1, pre_push=True)
        said = io.StringIO()

        def drain(_seconds: float) -> None:
            if record.exists():
                started.assert_not_called()
                self.assertFalse(any(self.slots.glob("quiet-*")))
                record.unlink()
            elif check.poll() is None:
                started.assert_not_called()
                check.kill()
                _ = check.wait()
            else:
                started.assert_called_once()
                self.assertFalse((self.slots / "alone-pending.json").exists())

        with (
            mock.patch("subprocess.Popen") as started,
            mock.patch.object(gate, "LOG", self.slots / "heavy.log"),
            mock.patch("time.sleep", drain),
            redirect_stderr(said),
        ):
            os.close(wait_for_turn(["true"]))
        started.assert_called_once()
        self.assertIn("brew upgrade", said.getvalue())
        self.assertIn("pending since", said.getvalue())

    def test_a_pre_push_check_passes_jobs_waiting_for_an_overdue_upgrade(self) -> None:
        self.mark_pending(["brew", "upgrade"])
        _ = self.hold_place(1)
        with mock.patch("time.sleep", side_effect=AssertionError("queued")):
            self.assertEqual(self.run_main("--pre-push", "true")[0], 0)
        self.assertEqual(self.pending()["command"], ["brew", "upgrade"])

    def test_a_fresh_pending_job_does_not_hold_the_line(self) -> None:
        _ = self.record_job(os.getpid(), datetime.now(UTC) - timedelta(hours=1))
        self.assertEqual(self.run_main("--alone", "--pending", "true")[0], 75)
        with mock.patch("time.sleep", side_effect=AssertionError("queued")):
            os.close(wait_for_turn(["true"]))

    def test_a_failed_launcher_releases_the_line(self) -> None:
        self.mark_pending(["brew", "upgrade"])
        said = io.StringIO()
        with (
            mock.patch("subprocess.Popen", side_effect=FileNotFoundError("launcher")),
            mock.patch.object(gate, "LOG", self.slots / "heavy.log"),
            mock.patch("time.sleep", side_effect=[None]),
            redirect_stderr(said),
        ):
            os.close(wait_for_turn(["true"]))
        self.assertIn("could not start pending job: launcher", said.getvalue())
        self.assertFalse(any(self.slots.glob("alone-*.json")))

    def test_the_last_job_to_end_starts_the_pending_job_that_runs_alone(self) -> None:
        self.mark_pending(["brew", "upgrade", "--yes"])
        with (
            mock.patch("subprocess.Popen") as started,
            mock.patch.object(gate, "LOG", self.slots / "heavy.log"),
        ):
            gate.start_pending_alone()
        started.assert_called_once()
        arguments = cast("list[str]", started.call_args.args[0])
        options = cast("dict[str, object]", started.call_args.kwargs)
        self.assertEqual(
            arguments[-5:], ["--alone", "--pending", "brew", "upgrade", "--yes"]
        )
        self.assertEqual(options["cwd"], str(self.slots))
        self.assertEqual(
            options["env"],
            {
                "PATH": "/usr/bin:/bin",
                "HEAVY_PENDING_SINCE": "2026-12-04T09:00:00+00:00",
            },
        )
        self.assertFalse((self.slots / "alone-pending.json").exists())

    def test_a_pending_job_keeps_the_launcher_it_was_asked_to_start_behind(
        self,
    ) -> None:
        self.hold_lock(self.slots / "gate", shared=True)
        with mock.patch.dict(
            os.environ, {"HEAVY_PENDING_LAUNCHER": "/usr/bin/env A=1 'B=two words'"}
        ):
            self.assertEqual(self.run_main("--alone", "--pending", "true")[0], 75)
        pending = self.pending()
        self.assertEqual(pending["launcher"], ["/usr/bin/env", "A=1", "B=two words"])
        self.assertNotIn(
            "HEAVY_PENDING_LAUNCHER", cast("dict[str, str]", pending["environment"])
        )

    def test_the_pending_job_starts_behind_its_launcher_and_hands_it_on(self) -> None:
        self.mark_pending(["brew", "upgrade"])
        marked = cast(
            "dict[str, object]",
            json.loads((self.slots / "alone-pending.json").read_text()),
        )
        marked["launcher"] = ["/usr/bin/env", "A=1"]
        (self.slots / "alone-pending.json").write_text(json.dumps(marked))
        with (
            mock.patch("subprocess.Popen") as started,
            mock.patch.object(gate, "LOG", self.slots / "heavy.log"),
        ):
            gate.start_pending_alone()
        arguments = cast("list[str]", started.call_args.args[0])
        self.assertEqual(
            [arguments[0], arguments[1], arguments[2], arguments[3]],
            [
                "/usr/bin/env",
                "A=1",
                "HEAVY_PENDING_LAUNCHER=/usr/bin/env A=1",
                "HEAVY_PENDING_SINCE=2026-12-04T09:00:00+00:00",
            ],
        )
        self.assertEqual(arguments[-4:], ["--alone", "--pending", "brew", "upgrade"])

    def test_a_job_that_ends_beside_another_or_with_one_waiting_leaves_the_pending_job(
        self,
    ) -> None:
        self.mark_pending(["brew", "upgrade", "--yes"])
        record = self.record_job(os.getpid(), datetime.now(UTC))
        waiter = self.hold_place(5, for_tyler=False)
        with (
            mock.patch.object(gate, "LOG", self.slots / "heavy.log"),
            mock.patch("subprocess.Popen") as started,
        ):
            gate.start_pending_alone()
            record.unlink()
            gate.start_pending_alone()
            started.assert_not_called()
        waiter.kill()
        waiter.wait()
        with (
            mock.patch.object(gate, "LOG", self.slots / "heavy.log"),
            mock.patch("subprocess.Popen") as started,
        ):
            gate.start_pending_alone()
        started.assert_called_once()

    def hold_place(
        self,
        ticket: int,
        *,
        for_tyler: bool = False,
        alone: bool = False,
        pre_push: bool = False,
    ) -> subprocess.Popen[str]:
        place = self.slots / f"waiting-{ticket}"
        place.write_text(
            json.dumps(
                {
                    "command": "cargo build",
                    "folder": "~",
                    "started": "2026-12-04T09:00:00+00:00",
                }
                | ({"forTyler": True} if for_tyler else {})
                | ({"alone": True} if alone else {})
                | ({"prePush": True} if pre_push else {})
            )
        )
        return self.hold_lock(place)

    def test_a_job_tyler_waits_on_goes_ahead_of_every_other_waiter(self) -> None:
        self.hold_place(1, for_tyler=False)
        self.hold_place(3, for_tyler=True)
        self.assertEqual(gate.jobs_ahead(2, for_tyler=False), 2)
        self.assertEqual(gate.jobs_ahead(4, for_tyler=True), 1)
        self.assertEqual(gate.jobs_ahead(2, for_tyler=True), 0)

    def test_a_job_tyler_waits_on_skips_the_line_and_the_settling_wait_but_not_critical_pressure(
        self,
    ) -> None:
        self.hold_place(1, for_tyler=False)
        self.record_job(os.getpid(), datetime.now(UTC))
        said = io.StringIO()
        with (
            mock.patch.object(gate, "memory_pressure", side_effect=[4, 1]),
            mock.patch("time.sleep", return_value=None),
            redirect_stderr(said),
        ):
            os.close(wait_for_turn(["cargo", "build"], for_tyler=True))
        self.assertEqual(
            said.getvalue(),
            f"heavy: waiting while the kernel reports critical memory pressure (heavy PID {os.getpid()})\n",
        )

    def test_only_so_many_jobs_tyler_waits_on_run_at_once(self) -> None:
        running = [
            subprocess.Popen(["/bin/sleep", "30"], process_group=0)
            for _ in range(gate.FOR_TYLER_AT_ONCE)
        ]
        records: list[Path] = []
        for job in running:
            self.addCleanup(job.wait)
            self.addCleanup(job.kill)
            record = self.record_job(job.pid, datetime.now(UTC))
            kept = cast("dict[str, object]", json.loads(record.read_text()))
            _ = record.write_text(json.dumps(kept | {"waitedOnByTyler": True}))
            records.append(record)

        def one_ends(_seconds: float) -> None:
            records[0].unlink()

        said = io.StringIO()
        with mock.patch("time.sleep", side_effect=one_ends), redirect_stderr(said):
            os.close(wait_for_turn(["npm", "test"], for_tyler=True))
        self.assertIn("waiting for one of the 3 jobs Tyler waits on", said.getvalue())

    def test_a_job_tyler_waits_on_says_so_in_its_record(self) -> None:
        record = self.slots / f"slot-{os.getpid()}"
        seen = self.slots / "seen.json"
        run(["sh", "-c", 'cat "$0" > "$1"', str(record), str(seen)], for_tyler=True)
        kept = cast("dict[str, object]", json.loads(seen.read_text()))
        self.assertEqual(kept["waitedOnByTyler"], second=True)

    def test_a_record_is_whole_the_moment_it_appears(self) -> None:
        names: list[str] = []
        rename = Path.rename

        def renamed(source: Path, target: Path) -> Path:
            if target.name.startswith("slot-"):
                kept = cast("dict[str, object]", json.loads(source.read_text()))
                self.assertEqual(kept["pending"], second=True)
                names.append(target.name)
            return rename(source, target)

        with mock.patch.object(Path, "rename", renamed):
            self.assertEqual(run(["true"], alone=True, pending=True), 0)
        self.assertEqual(names, [f"slot-{os.getpid()}"])

    def test_timed_is_an_ordinary_waiter_with_a_distinct_record(self) -> None:
        record = self.slots / f"slot-{os.getpid()}"
        seen = self.slots / "seen.json"
        with (
            mock.patch("os.nice"),
            mock.patch.object(gate, "wait_for_turn", wraps=gate.wait_for_turn) as wait,
        ):
            status, _ = self.run_main(
                "--timed", "sh", "-c", 'cat "$0" > "$1"', str(record), str(seen)
            )
        self.assertEqual(status, 0)
        self.assertEqual(wait.call_args.kwargs, {"for_tyler": False, "pre_push": False})
        kept = cast("dict[str,object]", json.loads(seen.read_text()))
        self.assertEqual(kept["timed"], second=True)
        self.assertNotIn("prePush", kept)

    def test_a_pre_push_check_says_so_in_its_record_and_knows_when_it_started(
        self,
    ) -> None:
        record = self.slots / f"slot-{os.getpid()}"
        seen = self.slots / "seen.json"
        started = self.slots / "started"
        script = 'cat "$0" > "$1"; printf %s "$HEAVY_STARTED" > "$2"'
        job = ["sh", "-c", script, str(record), str(seen), str(started)]
        outside = {
            name: value for name, value in os.environ.items() if name != "HEAVY_JOB"
        }
        with (
            mock.patch.dict(os.environ, outside, clear=True),
            mock.patch.object(sys, "argv", ["heavy", "--pre-push", *job]),
            mock.patch("os.nice"),
            self.assertRaises(SystemExit) as exit_raised,
        ):
            gate.main()
        self.assertEqual(exit_raised.exception.code, 0)
        kept = cast("dict[str, object]", json.loads(seen.read_text()))
        self.assertEqual(kept["prePush"], second=True)
        self.assertNotIn("waitedOnByTyler", kept)
        self.assertEqual(kept["started"], started.read_text())

    def test_a_record_left_by_a_killed_gate_is_cleared(self) -> None:
        dead = subprocess.Popen(["true"])
        dead.wait()
        left = self.slots / f"slot-{dead.pid}"
        left.write_text(
            json.dumps(
                {
                    "gate": dead.pid,
                    "started": "2026-12-01T10:00:00+00:00",
                    "command": "make",
                    "folder": "~",
                }
            )
        )
        self.assertEqual(gate.running_jobs(), "")
        self.assertFalse(left.exists())

    def test_waits_out_critical_memory_pressure_and_says_so_once(self) -> None:
        said = io.StringIO()
        with (
            mock.patch.object(gate, "memory_pressure", side_effect=[4, 4, 2]),
            mock.patch("time.sleep", return_value=None),
            redirect_stderr(said),
        ):
            os.close(wait_for_turn(["cargo", "build"]))
        self.assertEqual(
            said.getvalue(),
            f"heavy: waiting while the kernel reports critical memory pressure (heavy PID {os.getpid()})\n",
        )

    def on_battery(
        self, *percents: int | None, role: str = "agent"
    ) -> AbstractContextManager[mock.Mock]:
        gate.stays_plugged_in.cache_clear()
        self.addCleanup(gate.stays_plugged_in.cache_clear)
        seconds = [gate.ON_WALL_POWER if each is None else 900.0 for each in percents]
        readings = iter([each for each in percents if each is not None])

        def shown(command: list[str], **_options: object) -> mock.Mock:
            if command[0] == gate.PMSET:
                percent = next(readings)
                return mock.Mock(
                    stdout="Now drawing from 'Battery Power'\n"
                    f" -InternalBattery-0 (id=1)\t{percent}%; discharging; 0:15 remaining present: true\n"
                )
            return mock.Mock(stdout=f"{role}\n")

        self.enterContext(
            mock.patch.object(gate, "battery_seconds_left", side_effect=seconds)
        )
        return mock.patch.object(subprocess, "run", side_effect=shown)

    def test_a_nearly_empty_battery_holds_every_job_until_wall_power(self) -> None:
        for for_tyler in (False, True):
            said = io.StringIO()
            with (
                self.subTest(for_tyler=for_tyler),
                self.on_battery(20, 19, None),
                mock.patch.object(time, "sleep") as sleep,
                redirect_stderr(said),
            ):
                os.close(wait_for_turn(["true"], for_tyler=for_tyler))
            self.assertEqual(sleep.call_count, 2)
            self.assertEqual(said.getvalue().count("on battery at 20%"), 1)
            self.assertNotIn("19%", said.getvalue())

    def test_a_nearly_empty_battery_holds_a_job_that_runs_alone(self) -> None:
        said = io.StringIO()
        with (
            self.on_battery(12, None),
            mock.patch.object(time, "sleep") as sleep,
            redirect_stderr(said),
        ):
            started = gate.wait_for_quiet(["true"])
        os.close(cast("tuple[int, bool]", started)[0])
        sleep.assert_called_once()
        self.assertIn("on battery at 12%", said.getvalue())
        with self.on_battery(12):
            self.assertIsNone(gate.wait_for_quiet(["true"], pending=True))

    def test_a_nearly_empty_battery_starts_no_overdue_upgrade(self) -> None:
        with (
            self.on_battery(9, None),
            mock.patch.object(gate, "overdue_pending", side_effect=[None]) as overdue,
            mock.patch.object(gate, "start_pending_alone") as upgrade,
            mock.patch.object(time, "sleep"),
            redirect_stderr(io.StringIO()),
        ):
            os.close(wait_for_turn(["true"]))
        overdue.assert_called_once()
        upgrade.assert_not_called()

    def test_battery_above_the_limit_or_on_the_personal_mac_holds_nothing(
        self,
    ) -> None:
        for percent, role in ((21, "agent"), (5, "personal"), (5, "")):
            with (
                self.subTest(percent=percent, role=role),
                self.on_battery(percent, role=role),
            ):
                self.assertIsNone(gate.battery_hold())

    def test_wall_power_starts_no_process_to_read_the_battery(self) -> None:
        with mock.patch.object(subprocess, "run") as ran:
            self.assertIsNone(gate.battery_hold())
        ran.assert_not_called()

    def test_overload_delays_every_job_but_one_tyler_waits_on(self) -> None:
        with (
            mock.patch.object(gate, "overloaded", side_effect=[True, False, True]),
            mock.patch.object(time, "sleep") as sleep,
            redirect_stderr(io.StringIO()),
        ):
            os.close(wait_for_turn(["true"]))
            sleep.assert_called_once()
            os.close(wait_for_turn(["true"], for_tyler=True))
            sleep.assert_called_once()
            self.assertIsNone(gate.wait_for_quiet(["true"], pending=True))

    def test_warn_pressure_holds_no_job_back(self) -> None:
        said = io.StringIO()
        with (
            mock.patch.object(gate, "memory_pressure", return_value=2),
            redirect_stderr(said),
        ):
            os.close(wait_for_turn(["cargo", "build"]))
        self.assertEqual(said.getvalue(), "")

    def record_job(self, group: int, started: datetime) -> Path:
        record = self.slots / f"slot-{group}"
        record.write_text(
            json.dumps(
                {
                    "gate": os.getpid(),
                    "group": group,
                    "started": started.isoformat(),
                    "command": "cargo build",
                    "folder": "~",
                }
            )
        )
        return record

    def test_the_next_job_waits_for_the_newest_to_settle(self) -> None:
        record = self.record_job(os.getpid(), datetime.now(UTC))

        def settled(_seconds: float) -> None:
            self.record_job(
                os.getpid(), datetime.now(UTC) - timedelta(seconds=gate.SETTLE_SECONDS)
            )

        said = io.StringIO()
        with mock.patch("time.sleep", side_effect=settled), redirect_stderr(said):
            os.close(wait_for_turn(["cargo", "test"]))
        self.assertIn(
            f"waiting {gate.SETTLE_SECONDS}s from the start of `cargo build`",
            said.getvalue(),
        )
        record.unlink()

    def test_no_job_starts_while_a_heavy_job_is_stopped(self) -> None:
        braked = subprocess.Popen(["/bin/sleep", "30"], process_group=0)
        self.addCleanup(braked.wait)
        self.addCleanup(braked.kill)
        os.killpg(braked.pid, signal.SIGSTOP)
        self.record_job(braked.pid, datetime.now(UTC) - timedelta(hours=1))

        def resumed(_seconds: float) -> None:
            os.killpg(braked.pid, signal.SIGCONT)

        said = io.StringIO()
        with mock.patch("time.sleep", side_effect=resumed), redirect_stderr(said):
            os.close(wait_for_turn(["cargo", "test"]))
        self.assertIn(
            "waiting while a heavy job is stopped: `cargo build`", said.getvalue()
        )

    def stopped_job(self) -> tuple[subprocess.Popen[bytes], Path]:
        stopped = subprocess.Popen(["/bin/sleep", "30"], process_group=0)
        self.addCleanup(stopped.wait)
        self.addCleanup(stopped.kill)
        os.killpg(stopped.pid, signal.SIGSTOP)
        record = self.record_job(stopped.pid, datetime.now(UTC) - timedelta(hours=1))
        return stopped, record.rename(self.slots / f"slot-{os.getpid()}")

    def test_every_waiting_job_hears_which_job_something_else_stopped_and_when(
        self,
    ) -> None:
        stopped, record = self.stopped_job()
        at = datetime.now(UTC) - timedelta(minutes=7)
        os.utime(record, (at.timestamp(), at.timestamp()))
        episode = self.slots / "memory-episode.json"
        told = (
            f"`cargo build` in ~ was stopped at {at.astimezone():%H:%M}, 7 min ago, "
            "by something other than memory-watch; it keeps its slot until that resumes it"
        )
        waits: list[Callable[[], object]] = [
            lambda: wait_for_turn(["cargo", "test"]),
            lambda: gate.wait_for_quiet(["cargo", "bench"]),
        ]
        by_watch: list[dict[str, object]] = [{"job": {"group": stopped.pid}}]
        nobody: list[dict[str, object]] = []
        for paused in (nobody, by_watch):
            _ = episode.write_text(json.dumps({"paused": paused}))
            for ahead in (0, 3):
                for wait in waits:
                    said = io.StringIO()
                    with (
                        self.subTest(ahead=ahead, paused=paused),
                        mock.patch.object(gate, "MEMORY_EPISODE", episode),
                        mock.patch.object(gate, "jobs_ahead", return_value=ahead),
                        mock.patch.object(gate, "overloaded", return_value=True),
                        mock.patch("time.sleep", side_effect=InterruptedError),
                        redirect_stderr(said),
                        self.assertRaises(InterruptedError),
                    ):
                        _ = wait()
                    self.assertEqual(told in said.getvalue(), len(paused) == 0)

    def test_a_waiting_job_hears_of_each_stop_once(self) -> None:
        _, record = self.stopped_job()
        told: set[str] = set()
        said = io.StringIO()
        with redirect_stderr(said):
            for stop in (0, 1000, 1000, 2000):
                os.utime(record, (stop, stop))
                gate.tell_stops(told)
        lines = said.getvalue().splitlines()
        self.assertEqual(len(lines), 3)
        self.assertIn("was stopped by something other", lines[0])

    def test_a_jobs_record_keeps_when_it_last_stopped(self) -> None:
        record = self.slots / f"slot-{os.getpid()}"
        seen: list[float] = []

        def stop_and_resume() -> None:
            group: int | None = None
            while group is None:
                with suppress(OSError, ValueError, KeyError):
                    group = cast("int", json.loads(record.read_text())["group"])
                time.sleep(0.01)
            seen.append(record.stat().st_mtime)
            os.killpg(group, signal.SIGSTOP)
            deadline = time.monotonic() + REPLY_SECONDS
            while record.stat().st_mtime == 0 and time.monotonic() < deadline:
                time.sleep(0.01)
            seen.append(record.stat().st_mtime)
            os.killpg(group, signal.SIGKILL)

        stopper = threading.Thread(target=stop_and_resume, daemon=True)
        before = time.time()
        stopper.start()
        with redirect_stderr(io.StringIO()):
            _ = run(["/bin/sleep", "30"])
        stopper.join()
        self.assertEqual(seen[0], 0)
        self.assertGreaterEqual(seen[1], before)

    def test_no_stopped_job_holds_up_one_tyler_waits_on(
        self,
    ) -> None:
        braked = subprocess.Popen(["/bin/sleep", "30"], process_group=0)
        self.addCleanup(braked.wait)
        self.addCleanup(braked.kill)
        os.killpg(braked.pid, signal.SIGSTOP)
        self.record_job(braked.pid, datetime.now(UTC) - timedelta(hours=1))
        episode = self.slots / "memory-episode.json"
        job = {"group": braked.pid}
        cases: list[tuple[list[dict[str, object]], tuple[bool, bool]]] = [
            ([], (True, False)),
            ([{"job": job, "cpu": True}], (False, False)),
            ([{"job": job, "forTyler": True}], (False, False)),
            ([{"job": job}], (True, False)),
        ]
        for paused, waits in cases:
            _ = episode.write_text(json.dumps({"paused": paused}))
            for for_tyler, waited in zip((False, True), waits, strict=True):
                with (
                    self.subTest(paused=paused, for_tyler=for_tyler),
                    mock.patch.object(gate, "MEMORY_EPISODE", episode),
                    mock.patch("time.sleep", side_effect=InterruptedError),
                    redirect_stderr(io.StringIO()),
                ):
                    if waited:
                        with self.assertRaises(InterruptedError):
                            _ = wait_for_turn(["true"], for_tyler=for_tyler)
                    else:
                        os.close(wait_for_turn(["true"], for_tyler=for_tyler))

    def test_unknown_command_fails_before_waiting_for_a_slot(self) -> None:
        def no_turn(_command: list[str]) -> int:
            raise AssertionError("waited for a slot")

        with (
            mock.patch.object(gate, "wait_for_turn", no_turn),
            mock.patch.object(sys, "argv", ["heavy", "--no-such-command-here"]),
            self.assertRaises(SystemExit) as exit_raised,
        ):
            gate.main()
        self.assertEqual(exit_raised.exception.code, 127)

    def test_a_crashed_job_is_an_exit_status_not_a_crash_of_heavy(self) -> None:
        for crash in (signal.SIGTRAP, signal.SIGABRT, signal.SIGSEGV):
            with (
                self.subTest(crash=crash),
                mock.patch("os.kill") as killed,
                self.assertRaises(SystemExit) as exit_raised,
            ):
                gate.exit_as(-crash)
            killed.assert_not_called()
            self.assertEqual(exit_raised.exception.code, 128 + crash)

    def test_job_is_recorded_while_it_runs_and_its_status_returned(self) -> None:
        record = self.slots / f"slot-{os.getpid()}"
        seen = self.slots / "seen.json"
        script = 'until [ -e "$0" ]; do sleep 0.01; done; cat "$0" > "$1"; exit 3'
        status = run(["sh", "-c", script, str(record), str(seen)])
        self.assertEqual(status, 3)
        kept = cast("dict[str, object]", json.loads(seen.read_text()))
        self.assertEqual(kept["gate"], os.getpid())
        self.assertEqual(kept["alone"], False)
        self.assertEqual(kept["command"], f"sh -c '{script}' {record} {seen}")
        self.assertFalse(record.exists())

    def paused_and_resumed(
        self,
        *,
        listed: bool,
        timed: bool = False,
        exits: int = 0,
        alone: bool = False,
        cause: dict[str, bool] | None = None,
    ) -> list[str]:
        record = self.slots / f"slot-{os.getpid()}"
        episode = self.slots / "memory-episode.json"
        done = self.slots / "done"
        said = io.StringIO()

        def heard(lines: int) -> None:
            while len(said.getvalue().splitlines()) < lines:
                time.sleep(0.01)

        def pause_and_resume() -> None:
            group: int | None = None
            while group is None:
                with suppress(OSError, ValueError, KeyError):
                    group = cast("int", json.loads(record.read_text())["group"])
                time.sleep(0.01)
            if listed:
                _ = episode.write_text(
                    json.dumps(
                        {
                            "paused": [
                                {"at": "now", "job": {"group": group}}
                                | ({} if cause is None else cause)
                            ]
                        }
                    )
                )
            os.killpg(group, signal.SIGSTOP)
            heard(1)
            os.killpg(group, signal.SIGCONT)
            heard(2)
            done.touch()

        threading.Thread(target=pause_and_resume, daemon=True).start()
        with mock.patch.object(gate, "MEMORY_EPISODE", episode), redirect_stderr(said):
            status = run(
                [
                    "sh",
                    "-c",
                    f'until [ -e "$0" ]; do sleep 0.01; done; exit {exits}',
                    str(done),
                ],
                alone=alone,
                timed=timed,
            )
        done.unlink()
        self.assertEqual(status, 75 if timed else exits)
        return said.getvalue().splitlines()

    def test_a_paused_timed_success_is_invalid(self) -> None:
        *_, last = self.paused_and_resumed(listed=True, timed=True)
        self.assertRegex(last, r"paused for [0-9.]+s.*invalid")

    def test_a_job_memory_watch_pauses_says_so_and_says_when_it_resumes(self) -> None:
        paused, resumed = self.paused_and_resumed(listed=True)
        self.assertRegex(
            paused,
            r"^heavy: paused by memory-watch at \d\d:\d\d because memory is strained; it resumes on its own$",
        )
        self.assertRegex(resumed, r"^heavy: resumed at \d\d:\d\d$")

    def test_a_benchmark_paused_for_tyler_hears_that_its_timings_are_wrong(
        self,
    ) -> None:
        paused, _, last = self.paused_and_resumed(
            listed=True, alone=True, cause={"forTyler": True}
        )
        self.assertRegex(
            paused,
            r"^heavy: paused by memory-watch at \d\d:\d\d because a job Tyler waits on is running; it resumes on its own$",
        )
        self.assertRegex(
            last,
            r"^heavy: this job ran alone but stood stopped for \d+s, so its timings are wrong; run it again before using any of them$",
        )

    def test_a_job_that_fails_after_a_pause_says_the_pause_may_be_why(self) -> None:
        *_, last = self.paused_and_resumed(listed=True, exits=1)
        self.assertRegex(
            last,
            r"^heavy: this job failed after standing stopped for \d+s, .*run it again before taking the failure as real$",
        )

    def test_a_job_that_fails_after_it_was_slowed_says_the_slowdown_may_be_why(
        self,
    ) -> None:
        episode = self.slots / "memory-episode.json"
        later = (datetime.now(UTC) + timedelta(hours=1)).isoformat()
        earlier = (datetime.now(UTC) - timedelta(hours=1)).isoformat()
        cases = [
            (1, later, False, True),
            (1, earlier, False, False),
            (1, later, True, False),
            (0, later, False, False),
        ]
        for exits, until, pre_push, told in cases:
            _ = episode.write_text(json.dumps({"slowed": [], "slowedUntil": until}))
            said = io.StringIO()
            with (
                self.subTest(exits=exits, until=until, pre_push=pre_push),
                mock.patch.object(gate, "MEMORY_EPISODE", episode),
                redirect_stderr(said),
            ):
                self.assertEqual(
                    run(["sh", "-c", f"exit {exits}"], pre_push=pre_push), exits
                )
                self.assertEqual("slowed it for a job Tyler" in said.getvalue(), told)

    def test_a_job_stopped_by_anything_else_says_nothing_resumes_it_by_itself(
        self,
    ) -> None:
        stopped, resumed = self.paused_and_resumed(listed=False)
        self.assertRegex(
            stopped,
            r"^heavy: stopped at \d\d:\d\d with SIGSTOP by something other than memory-watch; it waits until that resumes it$",
        )
        self.assertRegex(resumed, r"^heavy: resumed at \d\d:\d\d$")

    def assertions(self) -> str:
        return subprocess.run(
            ["/usr/bin/pmset", "-g", "assertions"],
            capture_output=True,
            text=True,
            check=True,
        ).stdout

    def holds_idle_sleep_assertion(self) -> bool:
        return f"asserting on behalf of Process ID {os.getpid()}" in self.assertions()

    def test_idle_sleep_is_held_only_while_the_job_runs_and_is_not_paused(self) -> None:
        record = self.slots / f"slot-{os.getpid()}"
        finish = self.slots / "finish"
        seen: dict[str, bool] = {}

        def comes_to_hold(*, expected: bool) -> bool:
            deadline = time.monotonic() + REPLY_SECONDS
            while self.holds_idle_sleep_assertion() != expected:
                if time.monotonic() > deadline:
                    return not expected
                time.sleep(0.05)
            return expected

        def sample() -> None:
            group: int | None = None
            while group is None:
                with suppress(OSError, ValueError, KeyError):
                    group = cast("int", json.loads(record.read_text())["group"])
                time.sleep(0.01)
            seen["running"] = comes_to_hold(expected=True)
            os.killpg(group, signal.SIGSTOP)
            seen["paused"] = comes_to_hold(expected=False)
            os.killpg(group, signal.SIGCONT)
            seen["resumed"] = comes_to_hold(expected=True)
            finish.touch()

        sampler = threading.Thread(target=sample, daemon=True)
        sampler.start()
        with redirect_stderr(io.StringIO()):
            status = run(
                ["/bin/sh", "-c", 'until [ -e "$0" ]; do sleep 0.1; done', str(finish)]
            )
        sampler.join()
        self.assertEqual(status, 0)
        self.assertEqual(seen, {"running": True, "paused": False, "resumed": True})
        self.assertFalse(self.holds_idle_sleep_assertion())

    def test_idle_sleep_is_released_when_heavy_is_killed(self) -> None:
        script = (
            "import sys, time\n"
            "from importlib.util import module_from_spec, spec_from_file_location\n"
            "from pathlib import Path\n"
            'spec = spec_from_file_location("heavy", sys.argv[1])\n'
            "gate = module_from_spec(spec)\n"
            "spec.loader.exec_module(gate)\n"
            "gate.SLOTS = Path(sys.argv[2])\n"
            """gate.run(["/bin/sh", "-c", 'while [ -e "$0" ]; do sleep 0.1; done', sys.argv[2]])\n"""
        )
        heavy = subprocess.Popen(
            [sys.executable, "-I", "-c", script, str(GATE), str(self.slots)],
            stderr=subprocess.DEVNULL,
        )
        self.addCleanup(heavy.wait)
        self.addCleanup(heavy.kill)
        shown = ""
        deadline = time.monotonic() + REPLY_SECONDS
        while f"Process ID {heavy.pid}" not in shown and time.monotonic() < deadline:
            time.sleep(0.05)
            shown = self.assertions()
        self.assertIn(f"asserting on behalf of Process ID {heavy.pid}", shown)
        heavy.kill()
        heavy.wait()
        deadline = time.monotonic() + REPLY_SECONDS
        while f"Process ID {heavy.pid}" in shown and time.monotonic() < deadline:
            time.sleep(0.05)
            shown = self.assertions()
        self.assertNotIn(f"Process ID {heavy.pid}", shown)

    def test_a_signal_for_a_job_whose_group_is_gone_is_dropped_quietly(self) -> None:
        job = subprocess.Popen(["/usr/bin/true"], start_new_session=True)
        _ = os.waitid(os.P_PID, job.pid, os.WEXITED | os.WNOWAIT)
        said = io.StringIO()
        with redirect_stderr(said):
            gate.forward(job.pid, signal.SIGTERM)
        self.assertEqual(job.wait(), 0)
        with redirect_stderr(said):
            gate.forward(job.pid, signal.SIGTERM)
        self.assertEqual(said.getvalue(), "")

    def test_run_from_a_dotfiles_snapshot_it_holds_that_snapshot(self) -> None:
        snapshots = self.slots.resolve() / "snapshots"
        script = snapshots / "abc123" / "scripts" / "heavy.py"
        script.parent.mkdir(parents=True)
        script.touch()
        in_use = snapshots / "abc123" / ".in-use"
        in_use.touch()
        probe = [sys.executable, "-I", "-c", PROBE_LOCK, str(in_use)]
        with mock.patch.object(gate, "DOTFILES_SNAPSHOTS", snapshots):
            held = gate.held_snapshot(script)
            if held is None:
                self.fail("heavy took no lock from a snapshot")
            self.assertEqual(subprocess.run(probe, check=False).returncode, 1)
            os.close(held)
            self.assertEqual(subprocess.run(probe, check=False).returncode, 0)
            self.assertIsNone(gate.held_snapshot(GATE))

    def test_a_job_that_asks_for_the_terminal_fails_instead_of_stopping(self) -> None:
        pid, terminal = pty.fork()
        if pid == 0:
            os.execv(
                sys.executable,
                [
                    sys.executable,
                    "-I",
                    "-c",
                    RUN_ONE_JOB,
                    str(GATE),
                    str(self.slots),
                    "read line </dev/tty; echo went on",
                ],
            )
        said = b""
        try:
            while (
                b"went on" not in said
                and len(select.select([terminal], [], [], REPLY_SECONDS)[0]) > 0
            ):
                said += os.read(terminal, 4096)
        except OSError:
            pass
        finally:
            with suppress(ProcessLookupError):
                os.kill(pid, signal.SIGTERM)
            os.close(terminal)
            _ = os.waitpid(pid, 0)
        self.assertIn(b"went on", said)

    def test_job_runs_in_its_own_process_group(self) -> None:
        seen = self.slots / "group"
        run([sys.executable, "-I", "-c", REPORT_GROUP, str(seen)])
        group, pid = seen.read_text().split()
        self.assertEqual(group, pid)

    def test_waiter_is_recorded_until_it_gets_its_turn(self) -> None:
        seen: list[dict[str, object]] = []
        held_elsewhere: list[bool] = []

        calls: list[int] = []

        def free_memory() -> int:
            calls.append(len(calls))
            if len(calls) == 1:
                return 4
            # Reading closes a descriptor, which drops this process's own POSIX lock, so probe first.
            held_elsewhere.extend(
                lock_held_by_another_process(waiting)
                for waiting in self.slots.glob("waiting-*")
            )
            seen.extend(
                cast("dict[str, object]", json.loads(waiting.read_text()))
                for waiting in self.slots.glob("waiting-*")
            )
            return 1

        with (
            mock.patch.object(gate, "memory_pressure", side_effect=free_memory),
            mock.patch("time.sleep", return_value=None),
            redirect_stderr(io.StringIO()),
        ):
            os.close(wait_for_turn(["cargo", "build"]))
        self.assertEqual(seen[0]["command"], "cargo build")
        self.assertEqual(held_elsewhere, [True])
        self.assertEqual(list(self.slots.glob("waiting-*")), [])

    def test_direct_session_guard_installs_must_use_the_signer(self) -> None:
        folder = self.slots / "session-guard"
        folder.mkdir()
        for source in (
            ["--path", str(folder)],
            ["--path=."],
            ["--git", "https://github.com/tylerlaprade/session-guard"],
            ["session-guard"],
        ):
            with (
                mock.patch.object(Path, "cwd", return_value=folder),
                mock.patch.object(sys, "argv", ["heavy", "cargo", "install", *source]),
                mock.patch.object(
                    gate, "check_nested", side_effect=SystemExit("ran cargo")
                ),
                self.assertRaisesRegex(SystemExit, "heavy install-session-guard"),
            ):
                gate.main()

    def test_run_is_built_under_the_gate_and_the_program_runs_outside(self) -> None:
        for command, build in (
            (
                ["cargo", "run", "-p", "app", "--", "--port", "1"],
                ["cargo", "build", "-p", "app"],
            ),
            (
                ["cargo", "+nightly", "-q", "r", "--release"],
                ["cargo", "+nightly", "-q", "build", "--release"],
            ),
            (
                ["swift", "run", "-c", "release", "server", "--port", "1"],
                ["swift", "build", "-c", "release"],
            ),
            (["swift", "run"], ["swift", "build"]),
        ):
            self.assertEqual(build_for_run(command), build)
        for command in (
            ["cargo", "build"],
            ["cargo", "test"],
            ["swift", "build"],
            ["ollama", "serve"],
            ["llama-server"],
        ):
            self.assertIsNone(build_for_run(command))


if __name__ == "__main__":
    unittest.main()
