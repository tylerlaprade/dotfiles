from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(
    0, str(Path(__file__).resolve().parents[1] / ".agents/skills/recall/scripts")
)
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import hosts
import mac_in_use

PRO = "Tylers-MacBook-Pro"
AIR = "Tylers-MacBook-Air"
ONE_SECOND = 1_000_000_000


def probe_output(host_name: str, idle_seconds: int) -> str:
    return (
        f"{host_name}\n"
        "+-o IOHIDSystem  <class IOHIDSystem, id 0x100000a1f, registered>\n"
        '  |   "HIDIdleTime" = ' + str(idle_seconds * ONE_SECOND) + "\n"
    )


class RunThereTest(unittest.TestCase):
    def test_the_command_itself_runs_in_a_block_on_the_host(self) -> None:
        command = ["/bin/sh", "-c", "echo shown"]
        with (
            mock.patch.object(hosts, "first_session", return_value="session:1"),
            mock.patch.object(
                hosts, "run_in_block", return_value=hosts.Ran(0, "shown\n")
            ) as ran,
        ):
            shown = mac_in_use.run_there("air", command)
        self.assertEqual(shown, "shown\n")
        ran.assert_called_once_with("air", "session:1", command, windows=False)

    def test_a_failing_command_names_the_host_and_what_it_showed(self) -> None:
        with (
            mock.patch.object(hosts, "first_session", return_value="session:1"),
            mock.patch.object(
                hosts, "run_in_block", return_value=hosts.Ran(3, "no such file\n")
            ),
            self.assertRaises(hosts.HostError) as raised,
        ):
            _ = mac_in_use.run_there("air", ["/bin/false"])
        self.assertIn("air", str(raised.exception))
        self.assertIn("no such file", str(raised.exception))

    def test_a_command_with_no_exit_status_is_a_failure(self) -> None:
        with (
            mock.patch.object(hosts, "first_session", return_value="session:1"),
            mock.patch.object(hosts, "run_in_block", return_value=hosts.Ran(None, "")),
            self.assertRaises(hosts.HostError),
        ):
            _ = mac_in_use.run_there("air", ["/bin/true"])


class SurveyTest(unittest.TestCase):
    def survey(
        self,
        answers: dict[str | None, str],
        listed: list[str] | None = None,
    ) -> mac_in_use.Survey:
        def run_here(_command: list[str]) -> str:
            return answers[None]

        def run_there(host: str, _command: list[str]) -> str:
            if host not in answers:
                raise hosts.HostError(f"{host} did not answer")
            return answers[host]

        def other_hosts() -> list[str]:
            if listed is None:
                raise hosts.HostError("no host list")
            return listed

        def reachable(host: str) -> bool:
            return host in answers

        with (
            mock.patch.object(mac_in_use, "run_here", run_here),
            mock.patch.object(mac_in_use, "run_there", run_there),
            mock.patch.object(mac_in_use, "other_hosts", other_hosts),
            mock.patch.object(mac_in_use, "reachable", reachable),
        ):
            return mac_in_use.survey()

    def test_this_mac_comes_first_and_every_answering_host_follows(self) -> None:
        survey = self.survey(
            {None: probe_output(PRO, 600), "air": probe_output(AIR, 4)}, ["air"]
        )
        self.assertEqual(
            [(mac.probe.host_name, mac.remote_host) for mac in survey.macs],
            [(PRO, None), (AIR, "air")],
        )
        self.assertEqual(survey.silent, [])

    def test_a_host_that_does_not_answer_is_named_as_silent(self) -> None:
        survey = self.survey({None: probe_output(PRO, 600)}, ["air"])
        self.assertEqual([mac.remote_host for mac in survey.macs], [None])
        self.assertEqual(survey.silent, ["air"])

    def test_a_host_that_answers_the_reach_check_but_not_the_probe_is_silent(
        self,
    ) -> None:
        def broken_probe(_host: str, _command: list[str]) -> str:
            raise hosts.HostError("probe failed")

        with mock.patch.object(mac_in_use, "run_there", broken_probe):
            survey = self.survey({None: probe_output(PRO, 600), "air": ""}, ["air"])
        self.assertEqual(survey.silent, ["air"])

    def test_a_host_list_that_cannot_be_read_counts_as_a_silent_mac(self) -> None:
        survey = self.survey({None: probe_output(PRO, 600)}, None)
        self.assertEqual([mac.remote_host for mac in survey.macs], [None])
        self.assertEqual(survey.silent, [mac_in_use.UNLISTED])

    def test_the_mac_in_use_has_the_shortest_idle_time(self) -> None:
        survey = self.survey(
            {None: probe_output(PRO, 600), "air": probe_output(AIR, 4)}, ["air"]
        )
        self.assertEqual(mac_in_use.in_use(survey.macs).remote_host, "air")


HOSTS_LISTING = {
    "hosts": [
        {
            "host": {
                "label": "air",
                "endpoints": [
                    "https://macbook-air-rex.example.ts.net",
                    "ssh://tyler@Tylers-MacBook-Air.local",
                ],
            }
        },
        {
            "host": {
                "label": "MacBook Air",
                "endpoints": ["https://macbook-air-rex.example.ts.net"],
            }
        },
        {
            "host": {
                "label": "MacBook Pro",
                "endpoints": ["https://macbook-pro-rex.example.ts.net"],
            }
        },
        {
            "host": {
                "label": "Windows",
                "endpoints": ["https://desktop-g72g8np-rex.example.ts.net"],
            }
        },
    ]
}
WHOAMI = {"tailscale": {"https": {"url": "https://macbook-pro-rex.example.ts.net"}}}


class OtherHostsTest(unittest.TestCase):
    def listed(self) -> list[str]:
        machines = Path(self.enterContext(tempfile.TemporaryDirectory())) / "machines"
        _ = machines.write_text(
            "# HostName   role\nTylers-MacBook-Air   personal\n"
            "Tylers-MacBook-Pro   agent\n"
        )

        def rex(_host: str | None, *arguments: str, check: bool = True) -> str:
            _ = check
            return json.dumps(WHOAMI if arguments[0] == "whoami" else HOSTS_LISTING)

        with (
            mock.patch.object(mac_in_use, "MACHINES", machines),
            mock.patch.object(hosts, "rex", rex),
        ):
            return mac_in_use.other_hosts()

    def test_only_the_other_macs_are_listed_once_each(self) -> None:
        self.assertEqual(self.listed(), ["air"])

    def test_a_host_that_is_no_mac_in_the_machine_table_is_left_out(self) -> None:
        self.assertNotIn("Windows", self.listed())


class ReachableTest(unittest.TestCase):
    def test_a_host_answering_a_short_status_request_is_reachable(self) -> None:
        with mock.patch.object(hosts, "rex", return_value="{}") as asked:
            self.assertTrue(mac_in_use.reachable("air"))
        asked.assert_called_once_with(
            "air", "--timeout", mac_in_use.REACH_TIMEOUT, "server", "status", "--json"
        )

    def test_a_host_that_times_out_is_not_reachable(self) -> None:
        with mock.patch.object(hosts, "rex", side_effect=hosts.HostError("timed out")):
            self.assertFalse(mac_in_use.reachable("air"))


class RoleTest(unittest.TestCase):
    def test_a_mac_has_the_role_the_machine_table_gives_it(self) -> None:
        self.assertEqual(mac_in_use.role_of("Tylers-MacBook-Pro"), "agent")
        self.assertEqual(mac_in_use.role_of("Tylers-MacBook-Air"), "personal")
        self.assertIsNone(mac_in_use.role_of("Some-Other-Mac"))


class ProbeParsingTest(unittest.TestCase):
    def test_the_idle_time_is_read_from_ioreg_output(self) -> None:
        probe = mac_in_use.read_probe(probe_output(AIR, 37))
        self.assertEqual(
            (probe.host_name, probe.idle_nanoseconds), (AIR, 37 * ONE_SECOND)
        )

    def test_output_without_an_idle_time_is_refused(self) -> None:
        with self.assertRaises(hosts.HostError):
            _ = mac_in_use.read_probe("Host\nnothing here\n")


if __name__ == "__main__":
    unittest.main()
