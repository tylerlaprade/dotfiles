from __future__ import annotations

import io
import json
import os
import select
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import redirect_stderr
from datetime import UTC, datetime, timedelta
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from typing import IO, NoReturn, Protocol, cast, override
from unittest import mock

REPOSITORY = Path(__file__).resolve().parents[1]
GATE = REPOSITORY / "scripts" / "heavy.py"
GIB = 1 << 30
HOLD_LOCK = """
import fcntl, os, sys, time
held = os.open(sys.argv[1], os.O_RDWR | os.O_CREAT, 0o600)
fcntl.lockf(held, fcntl.LOCK_SH if sys.argv[2:] == ["shared"] else fcntl.LOCK_EX)
print("held", flush=True)
time.sleep(60)
"""
PROBE_LOCK = """
import fcntl, os, sys
descriptor = os.open(sys.argv[1], os.O_RDWR)
try:
    fcntl.lockf(descriptor, (fcntl.LOCK_SH if sys.argv[2:] == ["shared"] else fcntl.LOCK_EX) | fcntl.LOCK_NB)
except OSError:
    sys.exit(1)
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
gate.memory_pressure = lambda: 1
gate.POLL_SECONDS = float(sys.argv[4])
gate.wait_for_turn([sys.argv[3]])
print("turn", flush=True)
sys.stdin.readline()
"""
REPLY_SECONDS = 5


def reply(process: subprocess.Popen[str]) -> str:
    output = cast("IO[str]", process.stdout)
    nothing: list[IO[str]] = []
    ready, _, _ = select.select([output], nothing, nothing, REPLY_SECONDS)
    return output.readline() if len(ready) > 0 else ""


def lock_held_by_another_process(path: Path, *, against_shared: bool = False) -> bool:
    """Whether another process holds a lock on path that keeps out an exclusive lock, or a shared one if asked."""
    probe = subprocess.run(
        [sys.executable, "-I", "-c", PROBE_LOCK, str(path), *(["shared"] if against_shared else [])], check=False
    )
    return probe.returncode == 1


class Heavy(Protocol):
    SETTLE_SECONDS: int

    def wait_for_turn(self, command: list[str], /) -> int: ...

    def wait_for_quiet(self, within: float | None, /) -> int | None: ...

    def build_for_run(self, command: list[str], /) -> list[str] | None: ...

    def run(self, command: list[str], /, *, alone: bool = False, for_tyler: bool = False) -> int: ...

    def running_jobs(self, *, alone_only: bool = False) -> str: ...

    def main(self) -> None: ...


def load_gate() -> Heavy:
    spec = spec_from_file_location("heavy", GATE)
    if spec is None or spec.loader is None:
        raise ImportError(GATE)
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return cast("Heavy", module)


gate = load_gate()
wait_for_turn = gate.wait_for_turn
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
            ("memory_pressure", lambda: 1),
        ):
            patcher = mock.patch.object(gate, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def hold_lock(self, path: Path, *, shared: bool = False) -> subprocess.Popen[str]:
        holder = subprocess.Popen(
            [sys.executable, "-I", "-c", HOLD_LOCK, str(path), *(["shared"] if shared else [])],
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
        deadline = time.monotonic() + REPLY_SECONDS
        while len(list(self.slots.glob("waiting-*"))) == places:
            if time.monotonic() > deadline:
                self.fail(f"{name} never took a place in line")
            time.sleep(0.01)
        return waiter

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
                self.assertIn(
                    "waiting behind 1 earlier job(s)", said.getvalue()
                )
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
            json.dumps({"gate": os.getpid(), "alone": True, "started": "2026-12-01T10:00:00+00:00", "command": "brew upgrade", "folder": "~"})
        )

        def upgrade_ends(_seconds: float) -> None:
            if holder.poll() is None:
                holder.kill()
                holder.wait()

        said = io.StringIO()
        with mock.patch("time.sleep", side_effect=upgrade_ends), redirect_stderr(said):
            os.close(wait_for_turn(["cargo", "build"]))
        self.assertRegex(said.getvalue(), r"waiting for `brew upgrade` in ~ since \d\d:\d\d, \d+ min ago, which runs alone, to finish")

    def test_a_job_that_runs_alone_waits_for_a_quiet_moment_and_holds_back_no_one_meanwhile(self) -> None:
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
        with mock.patch("time.sleep", side_effect=an_arrival_starts_then_all_end), redirect_stderr(said):
            held = gate.wait_for_quiet(None)
        self.assertIsNotNone(held)
        self.addCleanup(os.close, cast("int", held))
        self.assertIn("waiting for a moment with no heavy job running, while jobs that arrive start as usual", said.getvalue())
        self.assertTrue(lock_held_by_another_process(self.slots / "gate", against_shared=True))
        self.assertEqual(run(["true"], alone=True), 0)

    def test_a_job_that_runs_alone_gives_up_when_no_quiet_moment_comes(self) -> None:
        self.hold_lock(self.slots / "gate", shared=True)
        with mock.patch("time.sleep", return_value=None), redirect_stderr(io.StringIO()):
            self.assertIsNone(gate.wait_for_quiet(0.2))
        with (
            mock.patch.dict(os.environ, {name: value for name, value in os.environ.items() if name != "HEAVY_JOB"}, clear=True),
            mock.patch.object(gate, "wait_for_quiet", return_value=None),
            mock.patch.object(sys, "argv", ["heavy", "--alone", "--within", "60", "true"]),
            redirect_stderr(io.StringIO()) as said,
            self.assertRaises(SystemExit) as exit_raised,
        ):
            gate.main()
        self.assertEqual(exit_raised.exception.code, 75)
        self.assertIn("no moment without a heavy job running came within 60.0s, so true did not run", said.getvalue())

    def test_a_job_tyler_waits_on_says_so_in_its_record(self) -> None:
        record = self.slots / f"slot-{os.getpid()}"
        seen = self.slots / "seen.json"
        run(["sh", "-c", 'cat "$0" > "$1"', str(record), str(seen)], for_tyler=True)
        kept = cast("dict[str, object]", json.loads(seen.read_text()))
        self.assertEqual(kept["waitedOnByTyler"], second=True)

    def test_a_record_left_by_a_killed_gate_is_cleared(self) -> None:
        dead = subprocess.Popen(["true"])
        dead.wait()
        left = self.slots / f"slot-{dead.pid}"
        left.write_text(json.dumps({"gate": dead.pid, "started": "2026-12-01T10:00:00+00:00", "command": "make", "folder": "~"}))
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
        self.assertEqual(said.getvalue(), "heavy: waiting while the kernel reports critical memory pressure\n")

    def test_warn_pressure_holds_no_job_back(self) -> None:
        said = io.StringIO()
        with mock.patch.object(gate, "memory_pressure", return_value=2), redirect_stderr(said):
            os.close(wait_for_turn(["cargo", "build"]))
        self.assertEqual(said.getvalue(), "")

    def record_job(self, group: int, started: datetime) -> Path:
        record = self.slots / f"slot-{group}"
        record.write_text(json.dumps({"gate": os.getpid(), "group": group, "started": started.isoformat(), "command": "cargo build", "folder": "~"}))
        return record

    def test_the_next_job_waits_for_the_newest_to_settle(self) -> None:
        record = self.record_job(os.getpid(), datetime.now(UTC))

        def settled(_seconds: float) -> None:
            self.record_job(os.getpid(), datetime.now(UTC) - timedelta(seconds=gate.SETTLE_SECONDS))

        said = io.StringIO()
        with mock.patch("time.sleep", side_effect=settled), redirect_stderr(said):
            os.close(wait_for_turn(["cargo", "test"]))
        self.assertIn(f"waiting {gate.SETTLE_SECONDS}s from the start of `cargo build`", said.getvalue())
        record.unlink()

    def test_no_job_starts_while_the_brake_holds_one_stopped(self) -> None:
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
        self.assertIn("waiting while the memory brake holds `cargo build`", said.getvalue())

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

    def test_job_is_recorded_while_it_runs_and_its_status_returned(self) -> None:
        record = self.slots / f"slot-{os.getpid()}"
        seen = self.slots / "seen.json"
        status = run(["sh", "-c", 'cat "$0" > "$1"; exit 3', str(record), str(seen)])
        self.assertEqual(status, 3)
        kept = cast("dict[str, object]", json.loads(seen.read_text()))
        self.assertEqual(kept["gate"], os.getpid())
        self.assertEqual(kept["alone"], False)
        self.assertEqual(kept["command"], f'sh -c \'cat "$0" > "$1"; exit 3\' {record} {seen}')
        self.assertFalse(record.exists())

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
