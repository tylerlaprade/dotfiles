from __future__ import annotations

import io
import sys
import unittest
from contextlib import redirect_stderr
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from typing import Protocol, cast, override
from unittest import mock

sys.path.insert(
    0, str(Path(__file__).resolve().parents[1] / ".agents/skills/recall/scripts")
)

import hosts

REPOSITORY = Path(__file__).resolve().parents[1]
SCRIPT = REPOSITORY / "scripts" / "tell-tyler.py"
PRO = "Tylers-MacBook-Pro"
AIR = "Tylers-MacBook-Air"
ONE_SECOND = 1_000_000_000


class Probe(Protocol):
    host_name: str
    idle_nanoseconds: int


class TellTylerScript(Protocol):
    PROBE: list[str]

    def main(self) -> int: ...

    def read_probe(self, shown: str) -> Probe: ...


def load_script() -> TellTylerScript:
    spec = spec_from_file_location("tell_tyler", SCRIPT)
    if spec is None or spec.loader is None:
        raise ImportError(SCRIPT)
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return cast("TellTylerScript", module)


def ioreg_output(idle_nanoseconds: int) -> str:
    return (
        "+-o IOHIDSystem  <class IOHIDSystem, id 0x100000a1f, registered>\n"
        "  | {\n"
        '  |   "HIDIdleTime" = ' + str(idle_nanoseconds) + "\n"
        '  |   "HIDParameters" = {"HIDClickTime"=500000000}\n'
        "  | }\n"
    )


def probe_output(host_name: str, idle_seconds: int) -> str:
    return f"{host_name}\n{ioreg_output(idle_seconds * ONE_SECOND)}"


class TellTylerTest(unittest.TestCase):
    @override
    def setUp(self) -> None:
        self.script = load_script()
        self.posted: list[tuple[str | None, list[str]]] = []
        self.idle: dict[str | None, tuple[str, int]] = {}
        self.remote_hosts: list[str] = ["air"]
        self.failing: set[str | None] = set()
        for name, replacement in (
            ("run_here", self.run_here),
            ("run_there", self.run_there),
            ("other_hosts", lambda: self.remote_hosts),
        ):
            self.enterContext(mock.patch.object(self.script, name, replacement))

    def answer(self, host: str | None, command: list[str]) -> str:
        if host in self.failing:
            raise hosts.HostError(f"{host} did not answer")
        if command == self.script.PROBE:
            host_name, seconds = self.idle[host]
            return probe_output(host_name, seconds)
        self.posted.append((host, command))
        return ""

    def run_here(self, command: list[str]) -> str:
        return self.answer(None, command)

    def run_there(self, host: str, command: list[str]) -> str:
        return self.answer(host, command)

    def tell(self) -> int:
        with mock.patch.object(
            sys, "argv", ["tell-tyler", "Credits", "Spending began"]
        ):
            return self.script.main()

    def test_the_mac_with_the_shorter_idle_time_gets_the_alert(self) -> None:
        self.idle = {None: (PRO, 600), "air": (AIR, 4)}
        self.assertEqual(self.tell(), 0)
        self.assertEqual([host for host, _ in self.posted], ["air"])

    def test_this_mac_gets_it_when_it_is_the_one_in_use(self) -> None:
        self.idle = {None: (PRO, 2), "air": (AIR, 900)}
        self.assertEqual(self.tell(), 0)
        self.assertEqual([host for host, _ in self.posted], [None])

    def test_the_agent_mac_is_silent_and_the_other_plays_the_default_sound(
        self,
    ) -> None:
        self.idle = {None: (PRO, 1), "air": (AIR, 900)}
        _ = self.tell()
        self.idle = {None: (PRO, 900), "air": (AIR, 1)}
        _ = self.tell()
        silent, sounding = (command for _, command in self.posted)
        self.assertNotIn("-sound", silent)
        self.assertEqual(sounding[sounding.index("-sound") + 1], "default")
        for command in (silent, sounding):
            self.assertEqual(command[command.index("-title") + 1], "Credits")
            self.assertEqual(command[command.index("-message") + 1], "Spending began")

    def test_an_unreachable_other_mac_leaves_the_alert_here(self) -> None:
        self.idle = {None: (PRO, 900)}
        self.failing = {"air"}
        self.assertEqual(self.tell(), 0)
        self.assertEqual([host for host, _ in self.posted], [None])

    def test_a_failed_post_exits_with_the_reason(self) -> None:
        self.idle = {None: (PRO, 1)}
        self.remote_hosts = []
        with mock.patch.object(
            self.script,
            "post",
            side_effect=hosts.HostError("notifier failed"),
        ):
            captured = io.StringIO()
            with redirect_stderr(captured), self.assertRaises(SystemExit) as raised:
                _ = self.tell()
        self.assertIn("notifier failed", str(raised.exception))


class IoregParsingTest(unittest.TestCase):
    def test_the_idle_time_is_read_from_ioreg_output(self) -> None:
        script = load_script()
        probe = script.read_probe(probe_output(AIR, 37))
        self.assertEqual(
            (probe.host_name, probe.idle_nanoseconds), (AIR, 37 * ONE_SECOND)
        )

    def test_output_without_an_idle_time_is_refused(self) -> None:
        script = load_script()
        with self.assertRaises(hosts.HostError):
            _ = script.read_probe("Host\nnothing here\n")


if __name__ == "__main__":
    unittest.main()
