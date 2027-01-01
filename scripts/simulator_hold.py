from __future__ import annotations

import fcntl
import json
import os
import select
import signal
import subprocess
import sys
import time
from contextlib import suppress
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable

POLL_SECONDS = 2
END_SECONDS = 10
HELD = "held"
WAITING = "waiting"
STARTING = "starting"
READY = "ready"
RUNNING_STATES = {"Booted", "Booting"}

type Device = dict[str, object]

parse_json: Callable[[str], dict[str, dict[str, list[Device]]]] = json.loads


def is_running(udid: str) -> bool:
    listed = subprocess.run(
        ["xcrun", "simctl", "list", "devices", "--json"],
        stdout=subprocess.PIPE,
        text=True,
        check=True,
    )
    return any(
        device["udid"] == udid and device["state"] in RUNNING_STATES
        for devices in parse_json(listed.stdout)["devices"].values()
        for device in devices
    )


def leave_heavy() -> None:
    """Moves this to launchd, so whatever ends heavy and all its children leaves it to shut the simulator down."""
    for signum in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
        signal.signal(signum, signal.SIG_IGN)
    if os.fork() > 0:
        os._exit(0)


def heavy_ended(seconds: float) -> bool:
    poll = select.poll()
    poll.register(sys.stdin, select.POLLIN | select.POLLHUP)
    return len(poll.poll(seconds * 1000)) > 0


def has_processes(group: int) -> bool:
    try:
        os.killpg(group, 0)
    except ProcessLookupError, PermissionError:
        return False
    return True


def end_job(group: int) -> None:
    """Ends what is left of the job, which can outlive a killed heavy and boot its simulator later."""
    with suppress(ProcessLookupError, PermissionError):
        os.killpg(group, signal.SIGTERM)
        os.killpg(group, signal.SIGCONT)
    until = time.monotonic() + END_SECONDS
    while has_processes(group):
        if time.monotonic() > until:
            with suppress(ProcessLookupError, PermissionError):
                os.killpg(group, signal.SIGKILL)
            return
        time.sleep(0.05)


def main() -> None:
    path, udid = sys.argv[1:]
    leave_heavy()
    lock = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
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
    print(HELD, flush=True)
    was_running = True
    for line in sys.stdin:
        if line.strip() == STARTING:
            was_running = is_running(udid)
            print(READY, flush=True)
        else:
            end_after = int(line)
            _ = sys.stdin.read()
            end_job(end_after)
    if not was_running and is_running(udid):
        _ = subprocess.run(["xcrun", "simctl", "shutdown", udid], check=False)


if __name__ == "__main__":
    main()
