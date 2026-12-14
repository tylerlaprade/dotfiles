#!/opt/homebrew/bin/python3
"""Usage: tell-tyler "<title>" "<message>"

Posts a macOS notification on the Mac Tyler is using and returns once it is posted. The Mac is the one with the
shorter keyboard and mouse idle time, HIDIdleTime in ioreg's IOHIDSystem, among this Mac and each other Rex host. A
Mac that cannot be asked is passed over. The agent Mac sits closed in a room, so its alert is silent; the others
play the default sound.

terminal-notifier gives the alerts one app identity in System Settings > Notifications. Set that app's alert style
to Alerts once and every alert stays until dismissed. Clicking an alert does nothing. Exits 1 when no Mac posts it.
"""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path
from typing import NamedTuple

sys.path.insert(
    0, str(Path(__file__).resolve().parents[1] / ".agents/skills/recall/scripts")
)

import hosts

REPOSITORY = Path(__file__).resolve().parents[1]
NOTIFIER = "/opt/homebrew/bin/terminal-notifier"
MACHINES = REPOSITORY / "scripts/setup/machines.conf"
QUIET_ROLE = "agent"
MACHINE_FIELDS = 2
PROBE = [
    "/bin/sh",
    "-c",
    "/usr/sbin/scutil --get HostName; /usr/sbin/ioreg -c IOHIDSystem",
]
IDLE_TIME = re.compile(r'"HIDIdleTime" = (\d+)')


class Probe(NamedTuple):
    host_name: str
    idle_nanoseconds: int


class Mac(NamedTuple):
    probe: Probe
    remote_host: str | None


def run_here(command: list[str]) -> str:
    done = subprocess.run(command, capture_output=True, text=True, check=False)
    if done.returncode != 0:
        raise hosts.HostError(f"{command[0]} failed: {done.stderr.strip()}")
    return done.stdout


def run_there(host: str, command: list[str]) -> str:
    ran = hosts.run_on(host, command)
    if ran.exit_code != 0:
        raise hosts.HostError(f"{command[0]} failed on {host}: {ran.shown.strip()}")
    return ran.shown


def read_probe(shown: str) -> Probe:
    name, _, listing = shown.strip().partition("\n")
    idle = IDLE_TIME.search(listing)
    if name == "" or idle is None:
        raise hosts.HostError("the probe showed no host name or idle time")
    return Probe(name, int(idle.group(1)))


def child(parent: hosts.JSONObject, key: str) -> hosts.JSONObject:
    found = hosts.objects([parent.get(key)])
    return found[0] if found != [] else {}


def other_hosts() -> list[str]:
    status = hosts.parse_object(hosts.rex(None, "whoami", "--json"), "rex whoami")
    this_address = child(child(status, "tailscale"), "https").get("url")
    others: list[str] = []
    reached: set[str] = set()
    listing = hosts.parse_object(
        hosts.rex(None, "hosts", "list", "--json"), "rex hosts list"
    )
    for entry in hosts.objects(listing.get("hosts")):
        host = child(entry, "host")
        label = host.get("label")
        endpoints = set(hosts.strings(host.get("endpoints")))
        if (
            isinstance(label, str)
            and label != ""
            and this_address not in endpoints
            and endpoints.isdisjoint(reached)
        ):
            others.append(label)
            reached |= endpoints
    return others


def reachable_macs() -> list[Mac]:
    macs = [Mac(read_probe(run_here(PROBE)), None)]
    try:
        remote_hosts = other_hosts()
    except hosts.HostError:
        return macs
    for host in remote_hosts:
        try:
            macs.append(Mac(read_probe(run_there(host, PROBE)), host))
        except hosts.HostError:
            continue
    return macs


def role_of(host_name: str) -> str | None:
    for line in MACHINES.read_text().splitlines():
        fields = line.split()
        if len(fields) >= MACHINE_FIELDS and fields[0] == host_name:
            return fields[1]
    return None


def post_command(mac: Mac, title: str, message: str) -> list[str]:
    command = [NOTIFIER, "-title", title, "-message", message]
    if role_of(mac.probe.host_name) != QUIET_ROLE:
        command += ["-sound", "default"]
    return command


def post(mac: Mac, title: str, message: str) -> None:
    command = post_command(mac, title, message)
    _ = (
        run_here(command)
        if mac.remote_host is None
        else run_there(mac.remote_host, command)
    )


def main() -> int:
    match sys.argv[1:]:
        case [title, message]:
            pass
        case _:
            sys.exit(__doc__)
    try:
        macs = reachable_macs()
        in_use = min(macs, key=lambda mac: mac.probe.idle_nanoseconds)
        post(in_use, title, message)
    except hosts.HostError as error:
        sys.exit(f"tell-tyler: {error}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
