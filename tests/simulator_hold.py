from __future__ import annotations

import fcntl
import json
import os
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import suppress
from pathlib import Path
from typing import TYPE_CHECKING, override

if TYPE_CHECKING:
    from collections.abc import Callable

HEAVY = Path(__file__).resolve().parents[1] / "scripts" / "heavy.py"
PATIENCE_SECONDS = 20

parse_json: Callable[[str], dict[str, object]] = json.loads
RUN_HEAVY = """
import os
import sys
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
spec = spec_from_file_location("heavy", sys.argv[1])
gate = module_from_spec(spec)
spec.loader.exec_module(gate)
gate.SLOTS = Path(sys.argv[2])
gate.MEMORY_EPISODE = Path(sys.argv[2]) / "memory-episode.json"
gate.overloaded = lambda: False
gate.memory_pressure = lambda: 1
gate.battery_hold = lambda: None
if "HOLD_EVERYTHING" in os.environ:
    gate.battery_hold = lambda: gate.Hold("test", "held by the test", "the test")
gate.SETTLE_SECONDS = 0
gate.LONGEST_BRIEF_PAUSE_SECONDS = 1
gate.POLL_SECONDS = 0.05
sys.argv = ["heavy", *sys.argv[3:]]
gate.main()
"""
SIMCTL = """#!/opt/homebrew/bin/bash
case "$2" in
  boot) touch "$DEVICES/$3" ;;
  shutdown) rm "$DEVICES/$3"; echo "$3" >> "$DEVICES.log" ;;
  list)
    declare -A state
    for device in by-job other by-hand first second inner by-xcodebuild twin-26 twin-27; do
      state[$device]=Shutdown
      [[ -e $DEVICES/$device ]] && state[$device]=Booted
    done
    device() { printf '{"udid": "%s", "name": "%s", "state": "%s", "isAvailable": true}' "$1" "$2" "${state[$1]}"; }
    printf '{"devices": {"SimRuntime.iOS-26-5": ['
    device twin-26 Twin
    printf '], "SimRuntime.iOS-27-2-Duo": ['
    device twin-27 Twin
    printf ,
    device by-xcodebuild "iPhone 17"
    for device in by-job other by-hand first second inner; do
      printf ,
      device "$device" "The $device"
    done
    printf ']}, "runtimes": ['
    printf '{"identifier": "SimRuntime.iOS-26-5", "name": "iOS 26.5", "version": "26.5"},'
    printf '{"identifier": "SimRuntime.iOS-27-2-Duo", "name": "iOS 27.2", "version": "27.2"}]}'
    ;;
  *) exit 9 ;;
esac
"""
XCODEBUILD = """#!/bin/bash
printf '%s\\n' "$@" > "$DEVICES.arguments"
xcrun simctl boot "${BOOTS:-by-xcodebuild}"
"""


class SimulatorTest(unittest.TestCase):
    @override
    def setUp(self) -> None:
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.slots = root / "slots"
        self.slots.mkdir()
        self.devices = root / "devices"
        self.devices.mkdir()
        self.tools = root / "tools"
        self.tools.mkdir()
        self.tool("xcrun", SIMCTL)
        self.tool("xcodebuild", XCODEBUILD)
        self.environment = {
            name: value
            for name, value in os.environ.items()
            if not name.startswith("HEAVY_")
        } | {
            "PATH": f"{self.tools}:{os.environ['PATH']}",
            "DEVICES": str(self.devices),
        }

    def tool(self, name: str, body: str) -> None:
        path = self.tools / name
        _ = path.write_text(body)
        path.chmod(0o755)

    def start(self, *arguments: str, **environment: str) -> subprocess.Popen[str]:
        job = subprocess.Popen(
            [sys.executable, "-c", RUN_HEAVY, str(HEAVY), str(self.slots), *arguments],
            env=self.environment | environment,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        self.addCleanup(job.communicate)
        self.addCleanup(job.kill)
        return job

    def finish(self, job: subprocess.Popen[str]) -> str:
        _, said = job.communicate(timeout=PATIENCE_SECONDS)
        return said

    def running(self) -> set[str]:
        return {device.name for device in self.devices.iterdir()}

    def until(self, devices: set[str]) -> None:
        deadline = time.monotonic() + PATIENCE_SECONDS
        while self.running() != devices:
            self.assertLess(time.monotonic(), deadline, self.running())
            time.sleep(0.02)

    def record(self) -> dict[str, object]:
        return parse_json(next(self.slots.glob("slot-*")).read_text())

    def group(self) -> int:
        return int(str(self.record()["group"]))

    def test_a_job_takes_down_its_device(self) -> None:
        for command, status in (
            ("xcrun simctl boot by-job", 0),
            ("xcrun simctl boot by-job; exit 3", 3),
        ):
            job = self.start("--simulator", "by-job", "bash", "-c", command)
            _ = self.finish(job)
            self.assertEqual(job.returncode, status)
            self.assertEqual(self.running(), set())

    def test_a_device_someone_else_booted_stays(self) -> None:
        by_hand = "touch $DEVICES/other"
        job = self.start(
            "--simulator",
            "by-job",
            "bash",
            "-c",
            f"{by_hand}; xcrun simctl boot by-job",
        )
        _ = self.finish(job)
        self.assertEqual(self.running(), {"other"})
        job = self.start("--simulator", "The other", "true")
        _ = self.finish(job)
        self.assertEqual(self.running(), {"other"})

    def test_a_device_booted_while_its_job_waits_in_line_stays(self) -> None:
        waiting = self.start("--simulator", "by-hand", "true", HOLD_EVERYTHING="1")
        deadline = time.monotonic() + PATIENCE_SECONDS
        while not any(self.slots.glob("waiting-*")):
            self.assertLess(time.monotonic(), deadline)
            time.sleep(0.02)
        (self.devices / "by-hand").touch()
        waiting.terminate()
        _ = self.finish(waiting)
        with (self.slots / "simulator").open("r+") as lock:
            fcntl.lockf(lock, fcntl.LOCK_EX)
        self.assertEqual(self.running(), {"by-hand"})

    def test_killing_heavy_ends_its_job_and_simulator(self) -> None:
        job = self.start(
            "--simulator",
            "by-job",
            "bash",
            "-c",
            "trap '' TERM; xcrun simctl boot by-job; while :; do sleep 0.1; done",
        )
        self.until({"by-job"})
        group = self.group()
        self.assertEqual(self.record().get("simulator"), "by-job")
        job.kill()
        self.until(set())
        with self.assertRaises((ProcessLookupError, PermissionError)):
            os.killpg(group, 0)

    def test_a_job_that_boots_after_heavy_was_killed_is_ended_first(self) -> None:
        job = self.start(
            "--simulator", "by-job", "bash", "-c", "sleep 1; xcrun simctl boot by-job"
        )
        deadline = time.monotonic() + PATIENCE_SECONDS
        while not any(self.slots.glob("slot-*")):
            self.assertLess(time.monotonic(), deadline)
            time.sleep(0.02)
        job.kill()
        time.sleep(1.5)
        self.assertEqual(self.running(), set())

    def test_a_second_simulator_job_waits_while_others_pass(self) -> None:
        first = self.start(
            "--simulator",
            "first",
            "bash",
            "-c",
            "xcrun simctl boot first; exec sleep 20",
        )
        self.until({"first"})
        second = self.start(
            "--simulator", "second", "xcrun", "simctl", "boot", "second"
        )
        said = second.stderr
        if said is None:
            self.fail("no stderr")
        self.assertIn("waiting for another heavy job", said.readline())
        other = self.start("true")
        _ = self.finish(other)
        self.assertEqual(other.returncode, 0)
        self.assertEqual(self.running(), {"first"})
        first.terminate()
        _ = self.finish(first)
        _ = self.finish(second)
        self.assertEqual(second.returncode, 0)
        log = self.devices.with_name("devices.log").read_text()
        self.assertEqual(log.split(), ["first", "second"])

    def pause(self, *, overload: bool, seconds: float = 0.3) -> subprocess.Popen[str]:
        job = self.start(
            "--simulator",
            "by-job",
            "bash",
            "-c",
            "xcrun simctl boot by-job; sleep 1; exit 0",
        )
        self.until({"by-job"})
        group = self.group()
        _ = (self.slots / "memory-episode.json").write_text(
            json.dumps({"paused": [{"job": {"group": group}, "cpu": overload}]})
        )
        os.killpg(group, signal.SIGSTOP)
        if overload:
            time.sleep(seconds)
            with suppress(ProcessLookupError, PermissionError):
                os.killpg(group, signal.SIGCONT)
        return job

    def test_a_memory_pause_ends_the_job_and_its_simulator(self) -> None:
        job = self.pause(overload=False)
        self.assertIn("run it again", self.finish(job))
        self.assertEqual(job.returncode, 75)
        self.assertEqual(self.running(), set())

    def test_an_overload_pause_keeps_the_job(self) -> None:
        job = self.pause(overload=True)
        _ = self.finish(job)
        self.assertEqual(job.returncode, 0)

    def test_a_long_overload_pause_ends_the_job(self) -> None:
        job = self.pause(overload=True, seconds=2.5)
        self.assertIn("run it again", self.finish(job))
        self.assertEqual(job.returncode, 75)
        self.assertEqual(self.running(), set())

    def test_every_way_to_name_a_tested_simulator_is_seen(self) -> None:
        for words in (
            ["xcodebuild", "test", "-destination", "id=by-xcodebuild"],
            ["env", "A=1", "xcodebuild", "test", "-destination", "name=iPhone 17"],
        ):
            with self.subTest(words=words):
                job = self.start(*words)
                _ = self.finish(job)
                self.assertEqual(job.returncode, 0)
                self.assertEqual(self.running(), set())

    def test_a_name_two_devices_share_is_refused(self) -> None:
        for words in (
            ["--simulator", "Twin", "true"],
            ["xcodebuild", "test", "-destination", "name=Twin"],
            ["xcodebuild", "test", "-destination", "platform=iOS Simulator,name=Twin"],
        ):
            with self.subTest(words=words):
                job = self.start(*words)
                said = self.finish(job)
                self.assertEqual(job.returncode, 1)
                self.assertIn("twin-26 (iOS 26.5), twin-27 (iOS 27.2)", said)
                self.assertFalse((self.slots / "simulator").exists())

    def test_a_twin_someone_else_booted_stays(self) -> None:
        (self.devices / "twin-26").touch()
        job = self.start(
            "xcodebuild",
            "test",
            "-destination",
            "platform=iOS Simulator,name=Twin,OS=27.2",
            BOOTS="twin-27",
        )
        _ = self.finish(job)
        self.assertEqual(job.returncode, 0)
        self.assertEqual(self.running(), {"twin-26"})

    def test_a_job_that_names_no_one_device_is_refused(self) -> None:
        on = ("-destination", "id=by-xcodebuild")
        for words, why in (
            (["--simulator", "bash", "true"], "no simulator is called bash"),
            (
                ["--simulator", "other", "xcodebuild", "test", *on],
                "the test runs on by-xcodebuild",
            ),
            (
                ["xcodebuild", "test", "-destination", "platform=iOS Simulator"],
                "name the simulator",
            ),
            (
                ["xcodebuild", "test", *on, "-destination", "id=other"],
                "one simulator at a time",
            ),
        ):
            with self.subTest(words=words):
                job = self.start(*words)
                self.assertIn(why, self.finish(job))
                self.assertEqual(job.returncode, 1)
                self.assertEqual(self.running(), set())

    def test_ending_heavy_and_all_its_children_shuts_the_device_down(self) -> None:
        job = self.start(
            "--simulator",
            "by-job",
            "bash",
            "-c",
            "xcrun simctl boot by-job; exec sleep 20",
        )
        self.until({"by-job"})
        listed = subprocess.run(
            ["pgrep", "-P", str(job.pid)], stdout=subprocess.PIPE, text=True, check=True
        )
        for pid in [job.pid, *map(int, listed.stdout.split())]:
            os.kill(pid, signal.SIGKILL)
        self.until(set())

    def test_a_stop_by_something_else_ends_the_job_in_time(self) -> None:
        job = self.start(
            "--simulator",
            "by-job",
            "bash",
            "-c",
            "xcrun simctl boot by-job; exec sleep 20",
        )
        self.until({"by-job"})
        os.killpg(self.group(), signal.SIGSTOP)
        self.assertIn("unless that resumes it", self.finish(job))
        self.assertEqual(job.returncode, 75)
        self.assertEqual(self.running(), set())

    def test_a_test_on_the_mac_takes_no_hold(self) -> None:
        for where in ("platform=macOS,id=0000-MAC", "id=0000-MAC"):
            job = self.start("xcodebuild", "test", "-destination", where)
            _ = self.finish(job)
            self.assertFalse((self.slots / "simulator").exists())

    def test_xcodebuild_on_a_simulator_needs_no_option(self) -> None:
        job = self.start(
            "xcodebuild",
            "test",
            "-parallel-testing-enabled",
            "YES",
            "-destination",
            "platform=iOS Simulator,name=iPhone 17",
        )
        _ = self.finish(job)
        self.assertEqual(job.returncode, 0)
        self.assertEqual(self.running(), set())
        arguments = self.devices.with_name("devices.arguments").read_text().splitlines()
        self.assertEqual(
            arguments,
            [
                "test",
                "-destination",
                "platform=iOS Simulator,name=iPhone 17",
                "-parallel-testing-enabled",
                "NO",
                "-maximum-concurrent-test-simulator-destinations",
                "1",
            ],
        )

    def test_a_build_for_a_simulator_takes_no_hold(self) -> None:
        job = self.start(
            "xcodebuild", "build", "-destination", "generic/platform=iOS Simulator"
        )
        _ = self.finish(job)
        self.assertFalse((self.slots / "simulator").exists())

    def test_inside_a_job_only_one_that_holds_the_simulator_may_use_it(self) -> None:
        boot = ("--simulator", "inner", "xcrun", "simctl", "boot", "inner")
        refused = self.start(*boot, HEAVY_JOB="1")
        self.assertIn("heavy --simulator inner", self.finish(refused))
        self.assertEqual(refused.returncode, 1)
        other = self.start(*boot, HEAVY_JOB="1", HEAVY_SIMULATOR="outer")
        self.assertIn("heavy --simulator inner", self.finish(other))
        self.assertEqual(self.running(), set())
        allowed = self.start(*boot, HEAVY_JOB="1", HEAVY_SIMULATOR="inner")
        _ = self.finish(allowed)
        by_name = self.start(
            "--simulator", "The inner", "true", HEAVY_JOB="1", HEAVY_SIMULATOR="inner"
        )
        _ = self.finish(by_name)
        self.assertEqual(by_name.returncode, 0)
        self.assertEqual(allowed.returncode, 0)


if __name__ == "__main__":
    _ = unittest.main()
