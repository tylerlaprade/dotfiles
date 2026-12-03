#!/opt/homebrew/bin/python3 -I
"""Usage: rex-reach-back

Keeps, on every other Rex host this Mac can reach, a socket that leads back to
this Mac's Rex server: ~/Library/Application Support/rex/via-<LocalHostName>.sock
on that host, held open by `rex forward new -R`. A Mac that can't reach this one
directly, such as one without the Tailscale app away from home, reaches it
through that socket, which is one of the endpoints of this Mac's entry in
`rex hosts`. Hosts that share a host id are one Mac, served once, and this Mac's
own entries are skipped. A forward that ends is started again, and the hosts
are checked again every five minutes. The com.tylerlaprade.rex-reach-back
LaunchAgent keeps this running.
"""

import json
import os
import select
import subprocess
import sys
from typing import cast
from urllib.parse import unquote

type JSON = dict[str, object]

RECHECK_SECONDS = 300
SOCKETS = "~/Library/Application Support/rex"
REX_LOCATION = ("REX_SESSION", "REX_BLOCK")


def rex_path() -> str:
    found = subprocess.run(["rex-path"], capture_output=True, text=True, check=False)
    if found.returncode != 0:
        sys.exit("rex-reach-back: Rex is not installed")
    return found.stdout.strip()


REX = rex_path()
ENVIRONMENT = {
    name: value for name, value in os.environ.items() if name not in REX_LOCATION
}


def as_json(value: object) -> JSON:
    return cast("JSON", value) if isinstance(value, dict) else {}


def objects(value: object) -> list[JSON]:
    items = cast("list[object]", value) if isinstance(value, list) else []
    return [as_json(item) for item in items]


def text(value: object) -> str:
    return value if isinstance(value, str) else ""


def rex_json(*arguments: str) -> JSON:
    answer = subprocess.run(
        [REX, "--autostart=false", *arguments],
        capture_output=True,
        text=True,
        env=ENVIRONMENT,
        check=False,
    )
    if answer.returncode != 0:
        return {}
    parsed: object = json.loads(answer.stdout)
    return as_json(parsed)


def other_hosts(address: str) -> list[str]:
    labels: list[str] = []
    for entry in objects(rex_json("hosts", "--json").get("hosts")):
        host = as_json(entry.get("host"))
        listed = host.get("endpoints")
        endpoints = cast("list[object]", listed) if isinstance(listed, list) else []
        if text(host.get("label")) != "" and address not in endpoints:
            labels.append(text(host.get("label")))
    return labels


def forward(host: str, socket: str, server: str) -> subprocess.Popen[bytes] | None:
    sessions = objects(rex_json("-S", host, "session", "ls", "--json").get("sessions"))
    if len(sessions) == 0:
        return None
    session = text(sessions[0].get("session_id"))
    return subprocess.Popen(
        [
            REX,
            "--autostart=false",
            "-S",
            host,
            "forward",
            "new",
            "-s",
            session,
            "-R",
            f"{socket}:{server}",
        ],
        env=ENVIRONMENT,
        stdin=subprocess.DEVNULL,
    )


def watched_exit(queue: select.kqueue, pid: int) -> None:
    exit_event = select.kevent(
        pid,
        filter=select.KQ_FILTER_PROC,
        flags=select.KQ_EV_ADD | select.KQ_EV_ONESHOT,
        fflags=select.KQ_NOTE_EXIT,
    )
    _ = queue.control([exit_event], 0)


def main() -> None:
    own = rex_json("whoami", "--json")
    if own == {}:
        sys.exit("rex-reach-back: this Mac's Rex server isn't running")
    address = text(as_json(as_json(own.get("tailscale")).get("https")).get("url"))
    server = unquote(text(own.get("endpoint")).removeprefix("unix://"))
    local_name = subprocess.run(
        ["/usr/sbin/scutil", "--get", "LocalHostName"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    socket = f"{SOCKETS}/via-{local_name}.sock"
    held: dict[str, subprocess.Popen[bytes]] = {}
    queue = select.kqueue()
    while True:
        for host in other_hosts(address):
            machine = text(rex_json("-S", host, "whoami", "--json").get("host_id"))
            if machine in ("", text(own.get("host_id"))) or machine in held:
                continue
            started = forward(host, socket, server)
            if started is not None:
                held[machine] = started
                watched_exit(queue, started.pid)
                print(f"holding {socket} on {host}", flush=True)
        for event in queue.control(None, max(len(held), 1), RECHECK_SECONDS):
            for machine, process in list(held.items()):
                if process.pid == event.ident:
                    print(
                        f"the forward to {machine} ended: {process.wait()}", flush=True
                    )
                    del held[machine]


if __name__ == "__main__":
    main()
