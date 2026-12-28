#!/opt/homebrew/bin/python3
"""Usage: machine-facts

Prints facts about this Mac, each read live from its source, so an agent cites
them instead of recalling or guessing them: its names, macOS version, chip,
memory and cores, whether it runs on battery or power, the Wi-Fi network it
joined when macOS shows that without a prompt, Tailscale as Rex's own node sees
it, Rex's app, version, installed release and update channels, running server
and host labels, the installed Xcode, the newest Xcode this macOS can
run by xcodereleases.com's list, and each app's windows: title, size, and
whether each is full screen or minimized. A window full screen in a Space not
on screen is listed too, but one on a desktop Space not on screen isn't, since
System Events reads only the Spaces on screen. A fact no source answers prints
as unknown, with the reason. It asks for nothing and opens no window; System
Events starts in the background when it isn't running.
"""

from __future__ import annotations

import json
import plistlib
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from enum import IntEnum
from pathlib import Path
from typing import TYPE_CHECKING, cast

if TYPE_CHECKING:
    from collections.abc import Callable

type JSON = dict[str, object]

parse_json: Callable[[str], object] = json.loads
parse_plist: Callable[[bytes], object] = plistlib.loads

COMMAND_SECONDS = 5
FETCH_SECONDS = 5
GIB = 1 << 30
SYSTEM_VERSION = Path("/System/Library/CoreServices/SystemVersion.plist")
APPLICATIONS = Path("/Applications")
REX_BUNDLE = "com.superlogical.rex"
XCODE_RELEASES = "https://xcodereleases.com/data.json"
HIDDEN_NETWORK = "<redacted>"
FIND_APP = """use framework "AppKit"
on run {bundleId}
  set appUrl to current application's NSWorkspace's sharedWorkspace()'s URLForApplicationWithBundleIdentifier:bundleId
  if appUrl is missing value then return ""
  return (appUrl's |path|()) as text
end run"""
# System Events reads windows only on the Spaces on screen, so a window full screen in another Space comes from the window server's private list of Spaces.
# The Automation check can't answer for an app that isn't running, so System Events is launched before it, which sends no Apple Event.
WINDOWS = """ObjC.import("Foundation");
ObjC.import("ApplicationServices");
ObjC.import("CoreGraphics");
ObjC.bindFunction("AEDeterminePermissionToAutomateTarget", ["int", ["pointer", "unsigned int", "unsigned int", "bool"]]);
ObjC.bindFunction("CGSMainConnectionID", ["int", []]);
ObjC.bindFunction("CGSCopyManagedDisplaySpaces", ["id", ["int"]]);
const ANY_EVENT = 0x2a2a2a2a;
function run() {
  if (!$.AXIsProcessTrusted()) {
    throw new Error("the app this runs in has no Accessibility grant, and asking would show a prompt");
  }
  const events = Application("System Events");
  events.launch();
  const target = $.NSAppleEventDescriptor.descriptorWithBundleIdentifier("com.apple.systemevents");
  const consent = $.AEDeterminePermissionToAutomateTarget(target.aeDesc, ANY_EVENT, ANY_EVENT, false);
  if (consent !== 0) {
    throw new Error(`the app this runs in has no Automation grant for System Events (${consent}), and asking would show a prompt`);
  }
  const apps = events.processes.whose({ backgroundOnly: false });
  return JSON.stringify({
    names: apps.name(),
    pids: apps.unixId(),
    visible: apps.visible(),
    titles: apps.windows.name(),
    subroles: apps.windows.subrole(),
    sizes: apps.windows.size(),
    fullScreen: apps.windows.attributes.byName("AXFullScreen").value(),
    minimized: apps.windows.attributes.byName("AXMinimized").value(),
    displays: ObjC.deepUnwrap($.CGSCopyManagedDisplaySpaces($.CGSMainConnectionID())),
    bounds: ObjC.deepUnwrap(ObjC.castRefToObject($.CGWindowListCopyWindowInfo($.kCGWindowListOptionAll, 0)))
      .map((window) => [window.kCGWindowNumber, window.kCGWindowBounds]),
  });
}"""
WINDOW_SUBROLES = {"AXStandardWindow", "AXDialog", "AXFloatingWindow"}
HELP = {"-h", "--help"}
USAGE_ERROR = 2


class CommandFailedError(Exception):
    pass


class SpaceType(IntEnum):
    DESKTOP = 0
    FULL_SCREEN = 4


FAILURES = (
    CommandFailedError,
    OSError,
    subprocess.SubprocessError,
    ValueError,
    KeyError,
    TypeError,
)


def output(*command: str) -> str:
    done = subprocess.run(
        command, capture_output=True, text=True, check=False, timeout=COMMAND_SECONDS
    )
    if done.returncode != 0:
        said = f"{done.stderr}\n{done.stdout}".strip().splitlines()
        raise CommandFailedError(
            said[0] if len(said) > 0 else f"{command[0]} exited {done.returncode}"
        )
    return done.stdout.strip()


def as_json(value: object) -> JSON:
    if not isinstance(value, dict):
        raise TypeError(f"expected an object, got {value!r}")
    return cast("JSON", value)


def as_list(value: object) -> list[object]:
    if not isinstance(value, list):
        raise TypeError(f"expected a list, got {value!r}")
    return cast("list[object]", value)


def fetch(url: str) -> str:
    return output("curl", "-fsS", "--max-time", str(FETCH_SECONDS), url)


def plist(path: Path) -> JSON:
    return as_json(parse_plist(path.read_bytes()))


def version_key(version: str) -> tuple[int, ...]:
    return tuple(int(part) for part in version.split("."))


def scutil_name(kind: str) -> str:
    try:
        return output("scutil", "--get", kind)
    except CommandFailedError:
        return "not set"


def names() -> list[str]:
    return [
        (
            f"Names: ComputerName “{scutil_name('ComputerName')}”, "
            f"LocalHostName {scutil_name('LocalHostName')}, HostName {scutil_name('HostName')}"
        )
    ]


def macos() -> list[str]:
    system = plist(SYSTEM_VERSION)
    return [f"macOS: {system['ProductVersion']} ({system['ProductBuildVersion']})"]


def sysctl(name: str) -> str:
    return output("sysctl", "-n", name)


def hardware() -> list[str]:
    performance = sysctl("hw.perflevel0.logicalcpu")
    efficiency = sysctl("hw.perflevel1.logicalcpu")
    return [
        f"Chip: {sysctl('machdep.cpu.brand_string')}",
        f"Memory: {int(sysctl('hw.memsize')) // GIB} GB",
        f"Cores: {sysctl('hw.logicalcpu')} ({performance} performance, {efficiency} efficiency)",
    ]


def power() -> list[str]:
    lines = output("pmset", "-g", "batt").splitlines()
    source = lines[0].split("'")[1] if "'" in lines[0] else lines[0]
    battery = [line for line in lines[1:] if "InternalBattery" in line]
    if len(battery) == 0:
        return [f"Power: {source}, no battery"]
    state = battery[0].split("\t", 1)[-1].split(" present:")[0]
    return [f"Power: {source}, {state}"]


def wifi_device() -> str | None:
    for port in output("networksetup", "-listallhardwareports").split("\n\n"):
        fields = dict(line.split(": ", 1) for line in port.splitlines() if ": " in line)
        if fields.get("Hardware Port") == "Wi-Fi":
            return fields.get("Device")
    return None


def wifi() -> list[str]:
    device = wifi_device()
    if device is None:
        return ["Wi-Fi: no Wi-Fi hardware"]
    networks = [
        line.split(" : ", 1)[1].strip()
        for line in output("ipconfig", "getsummary", device).splitlines()
        if line.strip().startswith("SSID :")
    ]
    if len(networks) == 0:
        return [f"Wi-Fi: {device} has joined no network"]
    if networks[0] == HIDDEN_NETWORK:
        return [
            f"Wi-Fi: {device} has joined a network, whose name is unknown: macOS shows it only to an app with a Location Services grant"
        ]
    return [f"Wi-Fi: {device} has joined {networks[0]}"]


def rex_command() -> str:
    found = shutil.which("rex")
    return found if found is not None else output("rex-path")


def rex_preference(key: str) -> str:
    try:
        return output("defaults", "read", REX_BUNDLE, key)
    except CommandFailedError, OSError, subprocess.SubprocessError:
        return ""


def rex_server() -> list[str]:
    status = as_json(parse_json(output(rex_command(), "server", "status", "--json")))
    tailscale = as_json(status.get("tailscale", {}))
    node = (
        f"{tailscale.get('state')} as {tailscale.get('dns_name')} on tailnet {tailscale.get('tailnet_name')}"
        if len(tailscale) > 0
        else "not set up in Rex"
    )
    outbound = tailscale.get("outbound")
    if outbound is True:
        reported = "on"
    elif outbound is False:
        reported = "off"
    else:
        reported = "unreported"
    requested = {"1": "on", "0": "off"}.get(
        rex_preference("rex.server.tailnet-outbound"), "unknown"
    )
    return [
        f"Rex server: {status['rex_version']} running",
        f"Tailscale, Rex's inbound node: {node}",
        f"Tailscale, Rex outbound: {reported} (requested {requested})",
    ]


def rex_app() -> list[str]:
    path = output("osascript", "-e", FIND_APP, REX_BUNDLE)
    if path == "":
        return ["Rex app: not installed"]
    info = plist(Path(path) / "Contents/Info.plist")
    update_channel = rex_preference("RexAppUpdateChannel")
    if update_channel == "":
        update_channel = "unknown"
    return [
        (
            f"Rex app: {path}, {info.get('RexVersion')} (build {info.get('CFBundleVersion')}), "
            f"installed release channel {info.get('RexReleaseChannel', 'unknown')}, "
            f"configured update channel {update_channel}"
        )
    ]


def rex_hosts() -> list[str]:
    listing = as_json(parse_json(output(rex_command(), "hosts", "--json")))
    hosts = [
        as_json(as_json(entry)["host"]) for entry in as_list(listing.get("hosts", []))
    ]
    described = [
        f"{host['label']} ({', '.join(map(str, as_list(host.get('endpoints', []))))})"
        for host in hosts
    ]
    return [f"Rex hosts: {'; '.join(described) if len(described) > 0 else 'none'}"]


def installed_xcodes() -> list[str]:
    described: list[str] = []
    for app in sorted(APPLICATIONS.glob("Xcode*.app")):
        version = plist(app / "Contents/version.plist")
        info = plist(app / "Contents/Info.plist")
        described.append(
            f"{version['CFBundleShortVersionString']} ({version['ProductBuildVersion']}) at {app}, "
            f"needs macOS {info['LSMinimumSystemVersion']}"
        )
    return described


def xcode() -> list[str]:
    described = installed_xcodes()
    selected = output("xcode-select", "-p")
    return [
        (
            f"Xcode: {'; '.join(described) if len(described) > 0 else 'none installed'}; "
            f"xcode-select points at {selected}"
        )
    ]


def released_number(release: JSON) -> str | None:
    version = as_json(release["version"])
    is_release = as_json(version["release"]).get("release") is True
    return (
        str(version["number"])
        if release.get("name") == "Xcode" and is_release
        else None
    )


def newest_xcode() -> list[str]:
    this_macos = version_key(str(plist(SYSTEM_VERSION)["ProductVersion"]))
    runnable = [
        (version_key(number), number, str(release["requires"]))
        for release in map(as_json, as_list(parse_json(fetch(XCODE_RELEASES))))
        if (number := released_number(release)) is not None
        and version_key(str(release["requires"])) <= this_macos
    ]
    if len(runnable) == 0:
        return ["Newest Xcode this macOS runs: none, by xcodereleases.com"]
    _, number, requires = max(runnable)
    return [
        f"Newest Xcode this macOS runs: {number}, which needs macOS {requires}, by xcodereleases.com"
    ]


def whole(value: object) -> int:
    if not isinstance(value, int | float):
        raise TypeError(f"expected a number, got {value!r}")
    return int(value)


def window_name(title: object) -> str:
    return f"“{title}”" if isinstance(title, str) and title != "" else "untitled"


def on_screen_windows(
    titles: object,
    subroles: object,
    sizes: object,
    full_screen: object,
    minimized: object,
) -> list[str]:
    described: list[str] = []
    for title, subrole, size, full, small in zip(
        as_list(titles),
        as_list(subroles),
        as_list(sizes),
        as_list(full_screen),
        as_list(minimized),
        strict=True,
    ):
        if subrole not in WINDOW_SUBROLES:
            continue
        width, height = map(whole, as_list(size))
        states = [
            state
            for state, holds in (("full screen", full), ("minimized", small))
            if holds is True
        ]
        described.append(", ".join([f"{window_name(title)} {width}x{height}", *states]))
    return described


def off_screen_spaces(displays: list[object]) -> tuple[list[JSON], int]:
    tiles: list[JSON] = []
    desktops = 0
    for display in map(as_json, displays):
        current = as_json(display["Current Space"])["ManagedSpaceID"]
        for space in map(as_json, as_list(display["Spaces"])):
            if space["ManagedSpaceID"] == current:
                continue
            match SpaceType(whole(space["type"])):
                case SpaceType.DESKTOP:
                    desktops += 1
                case SpaceType.FULL_SCREEN:
                    layout = as_json(space["TileLayoutManager"])
                    tiles += map(as_json, as_list(layout["TileSpaces"]))
    return tiles, desktops


def windows() -> list[str]:
    seen = as_json(parse_json(output("osascript", "-l", "JavaScript", "-e", WINDOWS)))
    apps: dict[int, tuple[str, list[str]]] = {}
    processes = zip(
        as_list(seen["names"]),
        as_list(seen["pids"]),
        as_list(seen["visible"]),
        strict=True,
    )
    their_windows = zip(
        as_list(seen["titles"]),
        as_list(seen["subroles"]),
        as_list(seen["sizes"]),
        as_list(seen["fullScreen"]),
        as_list(seen["minimized"]),
        strict=True,
    )
    for (name, pid, visible), described in zip(
        processes, (on_screen_windows(*each) for each in their_windows), strict=True
    ):
        apps[whole(pid)] = (
            f"{name}" if visible is True else f"{name} (hidden)",
            described,
        )
    tiles, desktops = off_screen_spaces(as_list(seen["displays"]))
    bounds = {
        whole(number): as_json(rect)
        for number, rect in map(as_list, as_list(seen["bounds"]))
    }
    for tile in tiles:
        rect = bounds[whole(tile["TileWindowID"])]
        _, shown = apps.setdefault(whole(tile["pid"]), (str(tile["appName"]), []))
        shown.append(
            f"{window_name(tile.get('name'))} {whole(rect['Width'])}x{whole(rect['Height'])}, full screen in a Space not on screen"
        )
    lines = [
        f"Windows of {app}: {'; '.join(shown)}"
        for app, shown in apps.values()
        if len(shown) > 0
    ]
    if desktops > 0:
        lines.append(
            f"Windows on {desktops} desktop Space{'s' if desktops > 1 else ''} not on screen: unknown (System Events reads only the Spaces on screen)"
        )
    return lines if len(lines) > 0 else ["Windows: none"]


FACTS: dict[str, Callable[[], list[str]]] = {
    "Names": names,
    "macOS": macos,
    "Hardware": hardware,
    "Power": power,
    "Wi-Fi": wifi,
    "Rex server and its Tailscale node": rex_server,
    "Rex app": rex_app,
    "Rex hosts": rex_hosts,
    "Xcode": xcode,
    "Newest Xcode this macOS runs": newest_xcode,
    "Windows": windows,
}


def answered(label: str, fact: Callable[[], list[str]]) -> list[str]:
    try:
        return fact()
    except FAILURES as error:
        reason = str(error).strip()
        return [
            f"{label}: unknown ({reason if reason != '' else type(error).__name__})"
        ]


def main() -> None:
    if len(sys.argv) > 1:
        asked = sys.argv[1] in HELP
        print(__doc__, file=sys.stdout if asked else sys.stderr)
        sys.exit(0 if asked else USAGE_ERROR)
    with ThreadPoolExecutor(max_workers=len(FACTS)) as pool:
        for lines in pool.map(answered, FACTS.keys(), FACTS.values()):
            print("\n".join(lines))


if __name__ == "__main__":
    main()
