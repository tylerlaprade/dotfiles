"""Run recall through Rex, so each host searches its own index.

The command runs in a terminal block on the host that no window shows, in the host's first Rex session, as
~/Code/agents/bossman/bin/on-host does, and the block closes once its output has been read. Transcripts stay where
they are; only the results come back.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from typing import NamedTuple, cast

SHELL_BLOCK = "com.superlogical.terminal.shell"
REX_LOCATION = ("REX_SESSION", "REX_BLOCK")
ALL_HOSTS = "all"
REMOTE_RECALL = ".claude/skills/recall/scripts/recall.py"
WINDOWS_RECALL = ".agents/skills/recall/scripts/recall.py"

type JSONObject = dict[str, object]


class HostError(Exception):
    pass


class Ran(NamedTuple):
    exit_code: int | None
    shown: str


def rex_binary() -> str:
    binary = shutil.which("rex")
    if binary is not None:
        return binary
    locator = shutil.which("rex-path")
    if locator is not None:
        found = subprocess.run([locator], capture_output=True, text=True, check=False)
        if found.returncode == 0 and found.stdout.strip() != "":
            return found.stdout.strip()
    raise HostError("Rex is not installed")


def rex(
    host: str | None, *arguments: str, check: bool = True, local: bool = False
) -> str:
    command = [rex_binary(), *(() if host is None else ("-S", host)), *arguments]
    environment = {
        name: value for name, value in os.environ.items() if name not in REX_LOCATION
    }
    if local:
        environment.pop("REX_SERVER", None)
    done = subprocess.run(
        command, env=environment, capture_output=True, encoding="utf-8", check=False
    )
    if check and done.returncode != 0:
        where = "" if host is None else f" on {host}"
        said = done.stderr.strip() if done.stderr.strip() != "" else done.stdout.strip()
        raise HostError(f"rex {' '.join(arguments[:2])}{where} failed: {said}")
    return done.stdout


def parse_object(text: str, what: str) -> JSONObject:
    try:
        value = cast("object", json.loads(text))
    except ValueError as error:
        raise HostError(f"{what} is not JSON: {error}") from error
    if not isinstance(value, dict):
        raise HostError(f"{what} is not a JSON object")
    return cast("JSONObject", value)


def objects(value: object) -> list[JSONObject]:
    items = cast("list[object]", value) if isinstance(value, list) else []
    return [cast("JSONObject", item) for item in items if isinstance(item, dict)]


def strings(value: object) -> list[str]:
    items = cast("list[object]", value) if isinstance(value, list) else []
    return [item for item in items if isinstance(item, str)]


def listed_hosts(*, local: bool = False) -> list[tuple[str, set[str]]]:
    """Each Rex host once, with its endpoints: a host whose endpoints another listed host already reaches is the same Mac again."""
    if local:
        listing = parse_object(
            rex(None, "api", "call", "hosts.list", local=True), "rex hosts.list"
        )
        entries = objects(listing.get("hosts"))
    else:
        listing = parse_object(rex(None, "hosts", "list", "--json"), "rex hosts list")
        entries = objects(
            [entry.get("host") for entry in objects(listing.get("hosts"))]
        )
    chosen: list[tuple[str, set[str]]] = []
    reached: set[str] = set()
    for host in entries:
        label = host.get("label")
        endpoints = set(strings(host.get("endpoints")))
        if (
            not isinstance(label, str)
            or label == ""
            or not endpoints.isdisjoint(reached)
        ):
            continue
        chosen.append((label, endpoints))
        reached |= endpoints
    return chosen


def every_host() -> list[str]:
    return [label for label, _ in listed_hosts()]


def squashed(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", name.lower()).removeprefix("tylers")


def hosts_called(machine: str, *, local: bool = False) -> list[str]:
    """The Rex hosts whose label or endpoint names `machine`, a HostName such as Tylers-MacBook-Pro."""
    key = squashed(machine)
    return [
        label
        for label, endpoints in listed_hosts(local=local)
        if key in squashed(label)
        or any(key in squashed(endpoint) for endpoint in endpoints)
    ]


def hosts_named(names: list[str]) -> list[str]:
    hosts: list[str] = []
    for name in names:
        for host in every_host() if name == ALL_HOSTS else [name]:
            if host not in hosts:
                hosts.append(host)
    return hosts


def first_session(host: str) -> str:
    listing = parse_object(
        rex(host, "session", "ls", "--json"), f"rex session ls on {host}"
    )
    sessions = objects(listing.get("sessions"))
    if sessions == []:
        raise HostError(f"{host} has no Rex session to run recall in")
    return str(sessions[0].get("session_id"))


def is_windows(host: str) -> bool:
    server = parse_object(
        rex(host, "server", "status", "--json"), f"rex server status on {host}"
    )
    return any(
        listener.get("transport") == "named_pipe"
        for listener in objects(server.get("listeners"))
    )


def run_in_block(host: str, session: str, command: list[str], *, windows: bool) -> Ran:
    block = {
        "flavor": SHELL_BLOCK,
        "label": "recall",
        "options": {
            "command": command,
            "env": {"PYTHON_MANAGER_AUTOMATIC_INSTALL": "false"} if windows else {},
            "shell": "none" if windows else "",
            "exit": {"on_completion": False},
        },
    }
    created = rex(
        host, "api", "call", "-s", session, "session.new_block", json.dumps(block)
    )
    block_id = str(parse_object(created, f"the new block on {host}").get("block_id"))
    try:
        waited = rex(host, "wait", "-s", session, block_id, "--json", check=False)
        status = (
            parse_object(waited, f"rex wait on {host}").get("exit_code")
            if waited.strip() != ""
            else None
        )
        shown = rex(
            host, "capture", "-s", session, "-b", block_id, "--trim", "--unwrap"
        )
    finally:
        rex(
            host,
            "api",
            "call",
            "-s",
            session,
            "block.close",
            json.dumps({"block_id": block_id}),
            check=False,
        )
    return Ran(status if isinstance(status, int) else None, shown)


def run_on(host: str, arguments: list[str]) -> Ran:
    session = first_session(host)
    windows = is_windows(host)
    command = (
        ["pymanager.exe", "exec", "-V:>=3.14", "-X", "utf8", WINDOWS_RECALL]
        if windows
        else [REMOTE_RECALL]
    )
    return run_in_block(host, session, [*command, *arguments], windows=windows)
