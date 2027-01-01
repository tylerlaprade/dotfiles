from __future__ import annotations

import fcntl
import json
import os
import select
import subprocess
import sys
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable

POLL_SECONDS = 2
HELD = "held"
WAITING = "waiting"
RUNNING_STATES = {"Booted", "Booting"}

type Device = dict[str, object]

parse_json: Callable[[str], dict[str, dict[str, list[Device]]]] = json.loads


def running_simulators() -> set[str]:
    listed = subprocess.run(
        ["xcrun", "simctl", "list", "devices", "--json"],
        stdout=subprocess.PIPE,
        text=True,
        check=True,
    )
    return {
        str(device["udid"])
        for devices in parse_json(listed.stdout)["devices"].values()
        for device in devices
        if device["state"] in RUNNING_STATES
    }


def simulator_app_is_open() -> bool:
    found = subprocess.run(
        ["pgrep", "-x", "Simulator"], stdout=subprocess.DEVNULL, check=False
    )
    return found.returncode == 0


def heavy_ended(seconds: float | None) -> bool:
    poll = select.poll()
    poll.register(sys.stdin, select.POLLIN | select.POLLHUP)
    return len(poll.poll(None if seconds is None else seconds * 1000)) > 0


def shut_down_since(before: set[str]) -> None:
    booted = running_simulators() - before
    if booted == set():
        return
    if simulator_app_is_open():
        print(
            f"heavy: left {', '.join(sorted(booted))} running, since the Simulator app is open and someone may be using it",
            file=sys.stderr,
            flush=True,
        )
        return
    for device in sorted(booted):
        _ = subprocess.run(["xcrun", "simctl", "shutdown", device], check=False)


def main() -> None:
    lock = os.open(sys.argv[1], os.O_RDWR | os.O_CREAT, 0o600)
    said = False
    while True:
        try:
            fcntl.lockf(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            break
        except BlockingIOError:
            if not said:
                said = True
                print(WAITING, flush=True)
            if heavy_ended(POLL_SECONDS):
                return
    before = running_simulators()
    print(HELD, flush=True)
    _ = heavy_ended(None)
    shut_down_since(before)


if __name__ == "__main__":
    main()
