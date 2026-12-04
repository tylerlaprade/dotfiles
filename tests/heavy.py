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
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from typing import IO, NoReturn, Protocol, cast, override
from unittest import mock

REPOSITORY = Path(__file__).resolve().parents[1]
GATE = REPOSITORY / "scripts" / "heavy.py"
GIB = 1 << 30
HOLD_SLOT = """
import fcntl, os, sys, time
slot = os.open(sys.argv[1], os.O_RDWR | os.O_CREAT, 0o600)
fcntl.lockf(slot, fcntl.LOCK_EX)
print("held", flush=True)
time.sleep(60)
"""
PROBE_LOCK = """
import fcntl, os, sys
descriptor = os.open(sys.argv[1], os.O_RDWR)
try:
    fcntl.lockf(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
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
gate.slot_count = lambda: 1
gate.free_memory_percent = lambda: 50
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


def lock_held_by_another_process(path: Path) -> bool:
    probe = subprocess.run(
        [sys.executable, "-I", "-c", PROBE_LOCK, str(path)], check=False
    )
    return probe.returncode == 1


class Heavy(Protocol):
    def slot_count(self) -> int: ...

    def take_slot(self) -> int | None: ...

    def wait_for_turn(self, command: list[str], /) -> int: ...

    def build_for_run(self, command: list[str], /) -> list[str] | None: ...

    def job_share(self) -> int | None: ...

    def with_job_flags(self, command: list[str], share: int, /) -> list[str]: ...

    def job_environment(self, command: list[str], share: int, /) -> dict[str, str]: ...

    def within_share(
        self, command: list[str], /
    ) -> tuple[list[str], dict[str, str]]: ...

    def run(self, command: list[str], slot: int, /) -> int: ...

    def main(self) -> None: ...


def load_gate() -> Heavy:
    spec = spec_from_file_location("heavy", GATE)
    if spec is None or spec.loader is None:
        raise ImportError(GATE)
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return cast("Heavy", module)


gate = load_gate()
slot_count = gate.slot_count
take_slot = gate.take_slot
wait_for_turn = gate.wait_for_turn
run = gate.run
build_for_run = gate.build_for_run
job_share = gate.job_share
with_job_flags = gate.with_job_flags
job_environment = gate.job_environment
REPORT_JOB_COUNTS = """
import json, os, sys
names = ("CARGO_BUILD_JOBS", "RUST_TEST_THREADS", "VITEST_MAX_WORKERS", "GOFLAGS")
open(sys.argv[1], "w").write(json.dumps({name: os.environ.get(name) for name in names}))
"""


class Gate(unittest.TestCase):
    slots: Path

    @override
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.slots = Path(folder.name)
        for name, value in (
            ("SLOTS", self.slots),
            ("slot_count", lambda: 1),
            ("free_memory_percent", lambda: 50),
        ):
            patcher = mock.patch.object(gate, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def hold_lock(self, path: Path) -> subprocess.Popen[str]:
        holder = subprocess.Popen(
            [sys.executable, "-I", "-c", HOLD_SLOT, str(path)],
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

    def test_waiters_take_the_slot_in_the_order_they_arrived(self) -> None:
        holder = self.hold_lock(self.slots / "slot-0")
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
                    "waiting for a free slot behind 1 earlier job(s)", said.getvalue()
                )
                self.assertFalse(place.exists())

    def test_a_job_inside_a_heavy_job_starts_without_waiting(self) -> None:
        def no_turn(_command: list[str]) -> int:
            raise AssertionError("waited in line")

        started: list[list[str]] = []

        def start(command: list[str], _environment: dict[str, str]) -> NoReturn:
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

    def test_slots_scale_with_memory(self) -> None:
        for memory, slots in ((4 * GIB, 1), (8 * GIB, 1), (16 * GIB, 2), (24 * GIB, 3)):
            with mock.patch.object(gate, "kernel_number", return_value=memory):
                self.assertEqual(slot_count(), slots)

    def test_slot_held_by_another_process_is_not_taken(self) -> None:
        holder = self.hold_lock(self.slots / "slot-0")
        self.assertIsNone(take_slot())
        holder.kill()
        holder.wait()
        taken = take_slot()
        self.assertIsNotNone(taken)
        os.close(cast("int", taken))

    def test_waits_for_memory_and_says_so_once(self) -> None:
        said = io.StringIO()
        with (
            mock.patch.object(
                gate, "free_memory_percent", side_effect=[10, 12, 14, 30]
            ),
            mock.patch("time.sleep", return_value=None),
            redirect_stderr(said),
        ):
            slot = wait_for_turn(["cargo", "build"])
        os.close(slot)
        self.assertEqual(
            said.getvalue(),
            "heavy: waiting for memory: 10% is free, and a heavy job starts at 15%\n",
        )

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
        slot = cast("int", take_slot())
        self.addCleanup(os.close, slot)
        seen = self.slots / "seen.json"
        status = run(
            [
                "sh",
                "-c",
                'cat "$0" > "$1"; exit 3',
                str(self.slots / "slot-0"),
                str(seen),
            ],
            slot,
        )
        self.assertEqual(status, 3)
        record = cast("dict[str, object]", json.loads(seen.read_text()))
        self.assertEqual(record["gate"], os.getpid())
        self.assertEqual(
            record["command"],
            f'sh -c \'cat "$0" > "$1"; exit 3\' {self.slots / "slot-0"} {seen}',
        )
        self.assertEqual((self.slots / "slot-0").read_text(), "")

    def test_job_runs_in_its_own_process_group(self) -> None:
        slot = cast("int", take_slot())
        self.addCleanup(os.close, slot)
        seen = self.slots / "group"
        run([sys.executable, "-I", "-c", REPORT_GROUP, str(seen)], slot)
        group, pid = seen.read_text().split()
        self.assertEqual(group, pid)

    def test_waiter_is_recorded_until_it_gets_its_turn(self) -> None:
        seen: list[dict[str, object]] = []
        held_elsewhere: list[bool] = []

        calls: list[int] = []

        def free_memory() -> int:
            calls.append(len(calls))
            if len(calls) == 1:
                return 10
            # Reading closes a descriptor, which drops this process's own POSIX lock, so probe first.
            held_elsewhere.extend(
                lock_held_by_another_process(waiting)
                for waiting in self.slots.glob("waiting-*")
            )
            seen.extend(
                cast("dict[str, object]", json.loads(waiting.read_text()))
                for waiting in self.slots.glob("waiting-*")
            )
            return 50

        with (
            mock.patch.object(gate, "free_memory_percent", side_effect=free_memory),
            mock.patch("time.sleep", return_value=None),
            redirect_stderr(io.StringIO()),
        ):
            os.close(wait_for_turn(["cargo", "build"]))
        self.assertEqual(seen[0]["command"], "cargo build")
        self.assertEqual(held_elsewhere, [True])
        self.assertEqual(list(self.slots.glob("waiting-*")), [])

    def test_waiting_for_a_slot_names_the_holder_and_its_age(self) -> None:
        slot = cast("int", take_slot())
        self.addCleanup(os.close, slot)
        os.pwrite(
            slot,
            json.dumps(
                {
                    "started": "2026-12-01T10:00:00+00:00",
                    "command": "ollama serve",
                    "folder": "~",
                }
            ).encode(),
            0,
        )
        said = io.StringIO()
        with (
            mock.patch.object(gate, "take_slot", side_effect=[None, slot]),
            mock.patch("time.sleep", return_value=None),
            redirect_stderr(said),
        ):
            wait_for_turn(["cargo", "build"])
        self.assertRegex(
            said.getvalue(), r"`ollama serve` in ~ since \d\d:\d\d, \d+ min ago"
        )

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

    def share_of(self, cores: int, slots: int) -> int | None:
        with (
            mock.patch.object(gate, "core_count", return_value=cores),
            mock.patch.object(gate, "slot_count", return_value=slots),
        ):
            return job_share()

    def test_each_job_gets_the_cores_divided_by_the_slots(self) -> None:
        self.assertEqual(self.share_of(10, 2), 5)
        self.assertEqual(self.share_of(12, 3), 4)
        self.assertEqual(self.share_of(2, 3), 1)

    def test_a_one_slot_mac_leaves_every_tool_its_own_default(self) -> None:
        self.assertIsNone(self.share_of(8, 1))
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertEqual(
                gate.within_share(["xcodebuild", "build"]),
                (["xcodebuild", "build"], {}),
            )

    def test_tools_that_read_no_job_variable_get_a_flag(self) -> None:
        for command, capped in (
            (
                ["xcodebuild", "-scheme", "App", "test"],
                [
                    "xcodebuild",
                    "-jobs",
                    "5",
                    "-maximum-parallel-testing-workers",
                    "5",
                    "-scheme",
                    "App",
                    "test",
                ],
            ),
            (
                ["swift", "build", "-c", "release"],
                ["swift", "build", "--jobs", "5", "-c", "release"],
            ),
            (
                ["swift", "test", "--parallel"],
                ["swift", "test", "--jobs", "5", "--num-workers", "5", "--parallel"],
            ),
            (
                ["node", "--test", "tests/"],
                ["node", "--test-concurrency=5", "--test", "tests/"],
            ),
            (["npx", "jest", "--ci"], ["npx", "jest", "--maxWorkers=5", "--ci"]),
            (
                ["pnpm", "exec", "playwright", "test"],
                ["pnpm", "exec", "playwright", "test", "--workers=5"],
            ),
        ):
            self.assertEqual(with_job_flags(command, 5), capped)

    def test_a_job_count_the_command_names_is_kept(self) -> None:
        for command in (
            ["xcodebuild", "-jobs", "2", "-parallel-testing-worker-count", "1"],
            ["swift", "build", "-j", "2"],
            ["swift", "build", "-j2"],
            ["swift", "test", "--jobs=2"],
            ["node", "--test-concurrency=1", "--test"],
            ["jest", "-w", "2"],
            ["playwright", "test", "--workers", "2"],
            ["node", "server.js", "--test"],
            ["swift", "--version"],
            ["cargo", "build"],
        ):
            self.assertEqual(with_job_flags(command, 5), command)

    def test_job_variables_fill_only_what_the_environment_leaves_unset(self) -> None:
        with mock.patch.dict(
            os.environ, {"CARGO_BUILD_JOBS": "3", "GOFLAGS": "-mod=mod"}, clear=True
        ):
            self.assertEqual(
                job_environment(["cargo", "test"], 5),
                {
                    "RUST_TEST_THREADS": "5",
                    "NEXTEST_TEST_THREADS": "5",
                    "PYTEST_XDIST_AUTO_NUM_WORKERS": "5",
                    "VITEST_MAX_WORKERS": "5",
                    "GOFLAGS": "-mod=mod -p=5",
                },
            )
        with mock.patch.dict(
            os.environ, {"GOFLAGS": "-p=2", "VITEST_MAX_WORKERS": "1"}, clear=True
        ):
            environment = job_environment(["vitest"], 5)
        self.assertNotIn("GOFLAGS", environment)
        self.assertNotIn("VITEST_MAX_WORKERS", environment)
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertNotIn(
                "VITEST_MAX_WORKERS",
                job_environment(["npx", "vitest", "--maxWorkers=2"], 5),
            )

    def test_the_job_runs_with_its_share(self) -> None:
        slot = cast("int", take_slot())
        self.addCleanup(os.close, slot)
        seen = self.slots / "counts.json"
        with (
            mock.patch.object(gate, "core_count", return_value=10),
            mock.patch.object(gate, "slot_count", return_value=2),
            mock.patch.dict(os.environ, {"PATH": os.environ["PATH"]}, clear=True),
        ):
            run([sys.executable, "-I", "-c", REPORT_JOB_COUNTS, str(seen)], slot)
        self.assertEqual(
            cast("dict[str, str | None]", json.loads(seen.read_text())),
            {
                "CARGO_BUILD_JOBS": "5",
                "RUST_TEST_THREADS": "5",
                "VITEST_MAX_WORKERS": "5",
                "GOFLAGS": "-p=5",
            },
        )


if __name__ == "__main__":
    unittest.main()
