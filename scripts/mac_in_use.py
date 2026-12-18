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
MACHINES = REPOSITORY / "scripts/setup/machines.conf"
MACHINE_FIELDS = 2
REACH_TIMEOUT = "3s"
UNLISTED = "the other Mac (Rex could not list its hosts)"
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


class Survey(NamedTuple):
    macs: list[Mac]
    silent: list[str]


def run_here(command: list[str]) -> str:
    done = subprocess.run(command, capture_output=True, text=True, check=False)
    if done.returncode != 0:
        raise hosts.HostError(f"{command[0]} failed: {done.stderr.strip()}")
    return done.stdout


def run_there(host: str, command: list[str]) -> str:
    ran = hosts.run_in_block(host, hosts.first_session(host), command, windows=False)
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


def machine_table() -> list[tuple[str, str]]:
    rows: list[tuple[str, str]] = []
    for line in MACHINES.read_text().splitlines():
        fields = line.split()
        if len(fields) >= MACHINE_FIELDS and not fields[0].startswith("#"):
            rows.append((fields[0], fields[1]))
    return rows


def role_of(host_name: str) -> str | None:
    for name, role in machine_table():
        if name == host_name:
            return role
    return None


def reachable(host: str) -> bool:
    try:
        _ = hosts.rex(host, "--timeout", REACH_TIMEOUT, "server", "status", "--json")
    except hosts.HostError:
        return False
    return True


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
    macs = {label for name, _ in machine_table() for label in hosts.hosts_called(name)}
    return [label for label in others if label in macs]


def survey() -> Survey:
    macs = [Mac(read_probe(run_here(PROBE)), None)]
    try:
        remote_hosts = other_hosts()
    except hosts.HostError:
        return Survey(macs, [UNLISTED])
    silent: list[str] = []
    for host in remote_hosts:
        if not reachable(host):
            silent.append(host)
            continue
        try:
            macs.append(Mac(read_probe(run_there(host, PROBE)), host))
        except hosts.HostError:
            silent.append(host)
    return Survey(macs, silent)


def in_use(macs: list[Mac]) -> Mac:
    return min(macs, key=lambda mac: mac.probe.idle_nanoseconds)
