from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from typing import TYPE_CHECKING, override

if TYPE_CHECKING:
    from collections.abc import Callable

HEAVY = Path(__file__).resolve().parents[1] / "scripts" / "heavy.py"
PATIENCE_SECONDS = 20

parse_json: Callable[[str], dict[str, object]] = json.loads
RUN_HEAVY = """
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
gate.SETTLE_SECONDS = 0
gate.POLL_SECONDS = 0.05
sys.argv = ["heavy", *sys.argv[3:]]
gate.main()
"""
SIMCTL = """#!/bin/bash
case "$2" in
  boot) touch "$DEVICES/$3" ;;
  shutdown) rm "$DEVICES/$3"; echo "$3" >> "$DEVICES.log" ;;
  list)
    printf '{"devices": {"iOS": [{"udid": "never-booted", "state": "Shutdown"}'
    for device in "$DEVICES"/*; do
      [[ -e $device ]] && printf ', {"udid": "%s", "state": "Booted"}' "${device##*/}"
    done
    printf ']}}'
    ;;
  *) exit 9 ;;
esac
"""
XCODEBUILD = """#!/bin/bash
printf '%s\\n' "$@" > "$DEVICES.arguments"
xcrun simctl boot by-xcodebuild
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
        self.tool("pgrep", "#!/bin/bash\nexit 1\n")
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

    def test_a_job_takes_down_what_it_booted_and_nothing_else(self) -> None:
        (self.devices / "by-hand").touch()
        for command, status in (
            ("xcrun simctl boot by-job", 0),
            ("xcrun simctl boot by-job; exit 3", 3),
        ):
            job = self.start("--simulator", "bash", "-c", command)
            _ = self.finish(job)
            self.assertEqual(job.returncode, status)
            self.assertEqual(self.running(), {"by-hand"})

    def test_killing_heavy_takes_the_simulator_down(self) -> None:
        job = self.start(
            "--simulator", "bash", "-c", "xcrun simctl boot by-job; exec sleep 20"
        )
        self.until({"by-job"})
        self.addCleanup(os.killpg, self.group(), signal.SIGKILL)
        self.assertEqual(self.record().get("simulator"), second=True)
        job.kill()
        self.until(set())

    def test_an_open_simulator_app_keeps_every_simulator(self) -> None:
        self.tool("pgrep", "#!/bin/bash\nexit 0\n")
        job = self.start("--simulator", "xcrun", "simctl", "boot", "by-job")
        self.assertIn("left by-job running", self.finish(job))
        self.assertEqual(self.running(), {"by-job"})

    def test_a_second_simulator_job_waits_while_others_pass(self) -> None:
        first = self.start(
            "--simulator", "bash", "-c", "xcrun simctl boot first; exec sleep 20"
        )
        self.until({"first"})
        second = self.start("--simulator", "xcrun", "simctl", "boot", "second")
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

    def pause(self, *, overload: bool) -> subprocess.Popen[str]:
        job = self.start(
            "--simulator", "bash", "-c", "xcrun simctl boot by-job; sleep 1; exit 0"
        )
        self.until({"by-job"})
        group = self.group()
        _ = (self.slots / "memory-episode.json").write_text(
            json.dumps({"paused": [{"job": {"group": group}, "cpu": overload}]})
        )
        os.killpg(group, signal.SIGSTOP)
        if overload:
            time.sleep(0.3)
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
        boot = ("--simulator", "xcrun", "simctl", "boot", "inner")
        refused = self.start(*boot, HEAVY_JOB="1")
        self.assertIn("heavy --simulator", self.finish(refused))
        self.assertEqual(refused.returncode, 1)
        self.assertEqual(self.running(), set())
        allowed = self.start(*boot, HEAVY_JOB="1", HEAVY_SIMULATOR="1")
        _ = self.finish(allowed)
        self.assertEqual(allowed.returncode, 0)


if __name__ == "__main__":
    _ = unittest.main()
