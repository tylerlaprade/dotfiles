from __future__ import annotations

import io
import json
import plistlib
import tempfile
import unittest
from contextlib import redirect_stdout
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from typing import Protocol, cast, override
from unittest import mock

REPOSITORY = Path(__file__).resolve().parents[1]
SCRIPT = REPOSITORY / "scripts" / "machine-facts.py"
COMPUTER_NAME = "Tyler\N{RIGHT SINGLE QUOTATION MARK}s MacBook Pro"
WIFI_PORTS = (
    "\nHardware Port: Ethernet Adapter (en4)\nDevice: en4\nEthernet Address: 0\n\n"
    "Hardware Port: Wi-Fi\nDevice: en0\nEthernet Address: 1\n"
)
JOINED = "<dictionary> {\n  BSSID : <redacted>\n  SSID : {network}\n  State : BOUND\n}"
ON_BATTERY = "Now drawing from 'Battery Power'\n -InternalBattery-0 (id=23068771)\t57%; discharging; 3:26 remaining present: true"
ON_POWER = "Now drawing from 'AC Power'"
REX_NODE = {
    "state": "running",
    "dns_name": "pro-rex.example.ts.net",
    "tailnet_name": "example.github",
}
REX_STATUS = {"rex_version": "1.0.1", "tailscale": REX_NODE}
REX_HOSTS = {
    "hosts": [
        {"host": {"label": "pro", "endpoints": ["https://pro.example", "ssh://pro"]}}
    ]
}
REX_UPDATE_CHANNEL = ("defaults", "read", "com.superlogical.rex", "RexAppUpdateChannel")
REX_OUTBOUND = (
    "defaults",
    "read",
    "com.superlogical.rex",
    "rex.server.tailnet-outbound",
)
NO_AUTOMATION = "execution error: Error: the app this runs in has no Automation grant for System Events (-1744), and asking would show a prompt (-2700)"
type Window = tuple[str, str, int, int, bool, bool]
type App = tuple[str, int, bool, list[Window]]
FULL_SCREEN_REX = 4604
DESKTOP: dict[str, object] = {"ManagedSpaceID": 1, "type": 0}
OTHER_DESKTOP: dict[str, object] = {"ManagedSpaceID": 3, "type": 0}
REX_FULL_SCREEN: dict[str, object] = {
    "ManagedSpaceID": 172,
    "type": 4,
    "TileLayoutManager": {
        "TileSpaces": [
            {
                "TileWindowID": FULL_SCREEN_REX,
                "appName": "Rex",
                "name": "Big Boss - Bosses",
                "pid": 202,
                "TileRect": {"X": 0, "Y": 0, "Width": 1512, "Height": 982},
            }
        ]
    },
}
TERMINAL: App = (
    "Terminal",
    101,
    True,
    [("zsh", "AXStandardWindow", 877, 499, False, False)],
)
FINDER: App = (
    "Finder",
    303,
    False,
    [("Downloads", "AXStandardWindow", 800, 600, False, True)],
)
REX_ON_DESKTOP: App = (
    "Rex",
    202,
    True,
    [
        ("", "AXUnknown", 1512, 33, False, False),
        ("Settings - Server", "AXDialog", 740, 572, False, False),
    ],
)
REX_ON_SCREEN_FULL: App = (
    "Rex",
    202,
    True,
    [("Big Boss - Bosses", "AXStandardWindow", 1512, 949, True, False)],
)


def screen(
    apps: list[App], spaces: list[dict[str, object]], current: int = 1
) -> dict[str, object]:
    def each(index: int) -> list[list[object]]:
        return [[window[index] for window in app[3]] for app in apps]

    return {
        "names": [app[0] for app in apps],
        "pids": [app[1] for app in apps],
        "visible": [app[2] for app in apps],
        "titles": each(0),
        "subroles": each(1),
        "sizes": [[[window[2], window[3]] for window in app[3]] for app in apps],
        "fullScreen": each(4),
        "minimized": each(5),
        "displays": [{"Current Space": {"ManagedSpaceID": current}, "Spaces": spaces}],
        "bounds": [
            [5571, {"X": 1481, "Y": 3, "Width": 28, "Height": 28}],
            [FULL_SCREEN_REX, {"X": 0, "Y": 33, "Width": 1512, "Height": 949}],
        ],
    }


ON_DESKTOP = screen(
    [TERMINAL, REX_ON_DESKTOP, FINDER], [DESKTOP, REX_FULL_SCREEN, OTHER_DESKTOP]
)


def release(number: str, requires: str, kind: str = "release") -> dict[str, object]:
    value: object = True if kind == "release" else 1
    return {
        "name": "Xcode",
        "requires": requires,
        "version": {"number": number, "release": {kind: value}},
    }


XCODE_RELEASES = [
    release("27.3", "26.6", "beta"),
    release("27.2", "26.6"),
    release("26.4", "26.2"),
    release("26.3", "15.6"),
    release("26.3.1", "15.6", "rc"),
    release("16.4", "15.3"),
]


class Facts(Protocol):
    APPLICATIONS: Path
    XCODE_RELEASES: str
    CommandFailedError: type[Exception]

    def main(self) -> None: ...


def load_facts() -> Facts:
    spec = spec_from_file_location("machine_facts", SCRIPT)
    if spec is None or spec.loader is None:
        raise ImportError(SCRIPT)
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return cast("Facts", module)


facts = load_facts()
XCODE_RELEASES_REQUEST = ("curl", facts.XCODE_RELEASES)


def answer_key(command: tuple[str, ...]) -> tuple[str, ...]:
    program = command[0]
    if program == "curl":
        return (program, next(word for word in command if word.startswith("https://")))
    return command


class MachineFacts(unittest.TestCase):
    answers: dict[tuple[str, ...], str | Exception]

    @override
    def setUp(self) -> None:
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        system = root / "SystemVersion.plist"
        system.write_bytes(
            plistlib.dumps(
                {"ProductVersion": "15.8.3", "ProductBuildVersion": "24H241"}
            )
        )
        applications = root / "Applications"
        xcode = applications / "Xcode.app" / "Contents"
        xcode.mkdir(parents=True)
        (xcode / "version.plist").write_bytes(
            plistlib.dumps(
                {
                    "CFBundleShortVersionString": "26.0.1",
                    "ProductBuildVersion": "17A400",
                }
            )
        )
        (xcode / "Info.plist").write_bytes(
            plistlib.dumps({"LSMinimumSystemVersion": "15.6"})
        )
        rex = applications / "Rex.app" / "Contents"
        rex.mkdir(parents=True)
        (rex / "Info.plist").write_bytes(
            plistlib.dumps(
                {
                    "RexVersion": "1.0.0",
                    "CFBundleVersion": "2275",
                    "RexReleaseChannel": "stable",
                }
            )
        )
        self.answers = {
            ("scutil", "--get", "ComputerName"): COMPUTER_NAME,
            ("scutil", "--get", "LocalHostName"): "Tylers-MacBook-Pro",
            ("scutil", "--get", "HostName"): facts_error("HostName: not set"),
            ("sysctl", "-n", "machdep.cpu.brand_string"): "Apple M1 Pro",
            ("sysctl", "-n", "hw.memsize"): str(16 << 30),
            ("sysctl", "-n", "hw.logicalcpu"): "10",
            ("sysctl", "-n", "hw.perflevel0.logicalcpu"): "8",
            ("sysctl", "-n", "hw.perflevel1.logicalcpu"): "2",
            ("pmset", "-g", "batt"): ON_BATTERY,
            ("networksetup", "-listallhardwareports"): WIFI_PORTS,
            ("ipconfig", "getsummary", "en0"): JOINED.replace(
                "{network}", "<redacted>"
            ),
            ("rex", "server", "status", "--json"): json.dumps(REX_STATUS),
            ("rex", "hosts", "--json"): json.dumps(REX_HOSTS),
            REX_UPDATE_CHANNEL: "preview",
            REX_OUTBOUND: "1",
            ("osascript", "-l", "JavaScript", "-e", "WINDOWS"): json.dumps(ON_DESKTOP),
            ("osascript", "-e", "FIND_APP", "com.superlogical.rex"): str(
                applications / "Rex.app"
            ),
            ("xcode-select", "-p"): "/Applications/Xcode.app/Contents/Developer",
            XCODE_RELEASES_REQUEST: json.dumps(XCODE_RELEASES),
        }
        installed = {"rex": "rex"}
        for name, value in (
            ("SYSTEM_VERSION", system),
            ("APPLICATIONS", applications),
            ("FIND_APP", "FIND_APP"),
            ("WINDOWS", "WINDOWS"),
            ("output", self.output),
        ):
            self.enterContext(mock.patch.object(facts, name, value))
        self.enterContext(mock.patch("shutil.which", side_effect=installed.get))

    def output(self, *command: str) -> str:
        answer = self.answers[answer_key(command)]
        if isinstance(answer, Exception):
            raise answer
        return answer

    def printed(self) -> list[str]:
        shown = io.StringIO()
        with redirect_stdout(shown), mock.patch("sys.argv", ["machine-facts"]):
            facts.main()
        return shown.getvalue().splitlines()

    def test_prints_every_fact_in_order(self) -> None:
        self.assertEqual(
            self.printed(),
            [
                f"Names: ComputerName “{COMPUTER_NAME}”, LocalHostName Tylers-MacBook-Pro, HostName not set",
                "macOS: 15.8.3 (24H241)",
                "Chip: Apple M1 Pro",
                "Memory: 16 GB",
                "Cores: 10 (8 performance, 2 efficiency)",
                "Power: Battery Power, 57%; discharging; 3:26 remaining",
                "Wi-Fi: en0 has joined a network, whose name is unknown: macOS shows it only to an app with a Location Services grant",
                "Rex server: 1.0.1 running",
                "Tailscale, Rex's inbound node: running as pro-rex.example.ts.net on tailnet example.github",
                "Tailscale, Rex outbound: unreported (requested on)",
                f"Rex app: {facts_path('Rex.app')}, 1.0.0 (build 2275), installed release channel stable, configured update channel preview",
                "Rex hosts: pro (https://pro.example, ssh://pro)",
                f"Xcode: 26.0.1 (17A400) at {facts_path('Xcode.app')}, needs macOS 15.6; xcode-select points at /Applications/Xcode.app/Contents/Developer",
                "Newest Xcode this macOS runs: 26.3, which needs macOS 15.6, by xcodereleases.com",
                "Windows of Terminal: “zsh” 877x499",
                "Windows of Rex: “Settings - Server” 740x572; “Big Boss - Bosses” 1512x949, full screen in a Space not on screen",
                "Windows of Finder (hidden): “Downloads” 800x600, minimized",
                "Windows on 1 desktop Space not on screen: unknown (System Events reads only the Spaces on screen)",
            ],
        )

    def test_rex_reports_explicit_outbound_states(self) -> None:
        for outbound, preference, label in ((True, "1", "on"), (False, "0", "off")):
            with self.subTest(outbound=outbound):
                status = {
                    **REX_STATUS,
                    "tailscale": {**REX_NODE, "outbound": outbound},
                }
                self.answers["rex", "server", "status", "--json"] = json.dumps(status)
                self.answers[REX_OUTBOUND] = preference
                self.assertIn(
                    f"Tailscale, Rex outbound: {label} (requested {label})",
                    self.printed(),
                )

    def test_rex_with_matching_channels_reports_both(self) -> None:
        self.answers[REX_UPDATE_CHANNEL] = "stable"
        self.assertIn(
            f"Rex app: {facts_path('Rex.app')}, 1.0.0 (build 2275), installed release channel stable, configured update channel stable",
            self.printed(),
        )

    def test_missing_rex_settings_and_node_have_no_inferred_defaults(self) -> None:
        self.answers[REX_UPDATE_CHANNEL] = facts_error("preference does not exist")
        self.answers[REX_OUTBOUND] = facts_error("preference does not exist")
        self.answers["rex", "server", "status", "--json"] = json.dumps(
            {"rex_version": "1.0.1"}
        )
        printed = self.printed()
        self.assertIn(
            f"Rex app: {facts_path('Rex.app')}, 1.0.0 (build 2275), installed release channel stable, configured update channel unknown",
            printed,
        )
        self.assertIn("Tailscale, Rex's inbound node: not set up in Rex", printed)
        self.assertIn(
            "Tailscale, Rex outbound: unreported (requested unknown)", printed
        )

    def test_a_full_screen_window_on_screen_is_listed_once(self) -> None:
        self.answers["osascript", "-l", "JavaScript", "-e", "WINDOWS"] = json.dumps(
            screen([REX_ON_SCREEN_FULL], [DESKTOP, REX_FULL_SCREEN], current=172)
        )
        self.assertEqual(
            [line for line in self.printed() if line.startswith("Windows")],
            [
                "Windows of Rex: “Big Boss - Bosses” 1512x949, full screen",
                "Windows on 1 desktop Space not on screen: unknown (System Events reads only the Spaces on screen)",
            ],
        )

    def test_no_window_on_any_space_says_none(self) -> None:
        self.answers["osascript", "-l", "JavaScript", "-e", "WINDOWS"] = json.dumps(
            screen([("Finder", 303, True, [])], [DESKTOP])
        )
        self.assertIn("Windows: none", self.printed())

    def test_a_space_of_a_kind_it_does_not_know_makes_windows_unknown(self) -> None:
        self.answers["osascript", "-l", "JavaScript", "-e", "WINDOWS"] = json.dumps(
            screen([TERMINAL], [DESKTOP, {"ManagedSpaceID": 9, "type": 7}])
        )
        self.assertIn("Windows: unknown (7 is not a valid SpaceType)", self.printed())

    def test_a_named_network_and_mains_power_show_as_they_are(self) -> None:
        self.answers["ipconfig", "getsummary", "en0"] = JOINED.replace(
            "{network}", "Home"
        )
        self.answers["pmset", "-g", "batt"] = ON_POWER
        printed = self.printed()
        self.assertIn("Wi-Fi: en0 has joined Home", printed)
        self.assertIn("Power: AC Power, no battery", printed)

    def test_wifi_that_joined_nothing_says_so(self) -> None:
        self.answers["ipconfig", "getsummary", "en0"] = "<dictionary> {\n}"
        self.assertIn("Wi-Fi: en0 has joined no network", self.printed())

    def test_an_unanswered_source_prints_unknown_with_its_reason(self) -> None:
        self.answers[XCODE_RELEASES_REQUEST] = facts_error(
            "curl: (6) Could not resolve host: xcodereleases.com"
        )
        self.answers["rex", "server", "status", "--json"] = facts_error(
            "Error: no Rex server is running"
        )
        self.answers["osascript", "-l", "JavaScript", "-e", "WINDOWS"] = facts_error(
            NO_AUTOMATION
        )
        printed = self.printed()
        self.assertIn(f"Windows: unknown ({NO_AUTOMATION})", printed)
        self.assertIn(
            "Newest Xcode this macOS runs: unknown (curl: (6) Could not resolve host: xcodereleases.com)",
            printed,
        )
        self.assertIn(
            "Rex server and its Tailscale node: unknown (Error: no Rex server is running)",
            printed,
        )
        self.assertIn("Chip: Apple M1 Pro", printed)

    def test_newest_xcode_is_none_when_every_release_needs_a_newer_macos(self) -> None:
        self.answers[XCODE_RELEASES_REQUEST] = json.dumps([release("27.2", "26.6")])
        self.assertIn(
            "Newest Xcode this macOS runs: none, by xcodereleases.com", self.printed()
        )


def facts_error(said: str) -> Exception:
    return facts.CommandFailedError(said)


def facts_path(name: str) -> Path:
    return facts.APPLICATIONS / name


if __name__ == "__main__":
    unittest.main()
