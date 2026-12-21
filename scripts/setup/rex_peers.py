#!/opt/homebrew/bin/python3 -I
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path
from typing import NamedTuple

sys.path.insert(
    0, str(Path(__file__).resolve().parents[2] / ".agents/skills/recall/scripts")
)

from hosts import HostError, JSONObject, objects, parse_object, rex, strings


def read(server: str | None, *args: str) -> JSONObject:
    return parse_object(
        rex(server, "--autostart=false", *args), "rex " + " ".join(args[:3])
    )


def child(data: JSONObject, field: str) -> JSONObject:
    found = objects([data.get(field)])
    if len(found) == 0:
        raise HostError(f"Missing Rex {field}")
    return found[0]


def required(data: JSONObject, field: str) -> str:
    value = data.get(field)
    if not isinstance(value, str) or value.strip() == "":
        raise HostError(f"Missing Rex {field}")
    return value


def directory(server: str | None) -> list[JSONObject]:
    listing = read(server, "api", "call", "hosts.list")
    rows = objects(listing.get("hosts"))
    if listing.get("diagnostics") not in (None, []) or rows != listing.get("hosts"):
        raise HostError(
            f"Resolve Rex host directory errors on {server if server is not None else 'Home'}"
        )
    for field in ("id", "label"):
        if len({required(row, field).casefold() for row in rows}) != len(rows):
            raise HostError(f"Ambiguous Rex {field} in host directory")
    return rows


class Peer(NamedTuple):
    label: str
    key: str
    url: str
    identity: str


class Owner(NamedTuple):
    user: str
    network: str


def identify(url: str) -> tuple[str, Owner]:
    status = read(url, "server", "status", "--json")
    tail = child(status, "tailscale")
    caller = child(status, "you")
    if (
        caller.get("kind") != "tailscale"
        or caller.get("transport") != "tailscale"
        or caller.get("tags") not in (None, [])
        or tail.get("tags") not in (None, [])
        or tail.get("allow_tailnet_members") is not False
        or tail.get("outbound") is not True
        or tail.get("state") != "running"
        or child(tail, "https").get("state") != "available"
        or child(tail, "https").get("url") != url
    ):
        raise HostError(
            f"{url} needs its own HTTPS address, owner-only Tailscale and outbound enabled"
        )
    return required(status, "host_id"), Owner(
        required(caller, "user_id"), required(tail, "tailnet_name")
    )


def home() -> tuple[Peer, Owner]:
    if "REX_HOME" in os.environ:
        raise HostError("Run on Home without REX_HOME")
    resolved = child(read(None, "home", "--json"), "home")
    endpoint = required(resolved, "endpoint")
    if resolved.get("this_machine") is not True or not endpoint.startswith("unix:///"):
        raise HostError("Run on the Rex Home itself")
    local = read(None, "server", "status", "--json")
    caller = child(local, "you")
    if caller.get("kind") != "peer" or caller.get("transport") != "unix":
        raise HostError("Home needs a local Unix socket")
    if "REX_SERVER" in os.environ:
        default = read(endpoint, "server", "status", "--json")
        if required(default, "host_id") != required(local, "host_id"):
            raise HostError("REX_SERVER points away from this machine")
    url = required(child(child(local, "tailscale"), "https"), "url")
    identity, owner = identify(url)
    if identity != required(local, "host_id"):
        raise HostError("Home address leads to another server")
    return Peer("Home", "", url, identity), owner


def resolve(rows: list[JSONObject], label: str, base: Peer, owner: Owner) -> Peer:
    found = [
        row for row in rows if required(row, "label").casefold() == label.casefold()
    ]
    if len(found) != 1:
        raise HostError(f"Expected exactly one Home entry for {label}")
    row = found[0]
    key = required(row, "id")
    endpoints = strings(row.get("endpoints"))
    if len(endpoints) != 1 or endpoints != row.get("endpoints"):
        raise HostError(f"{label} needs a single HTTPS endpoint")
    url = endpoints[0]
    suffix = base.url.partition(".")[2]
    if re.fullmatch(
        r"https://[a-z0-9-]+\." + re.escape(suffix), url
    ) is None or not suffix.endswith(".ts.net"):
        raise HostError(f"{label} is outside Home's tailnet")
    identity, verified = identify(url)
    if verified != owner or row.get("host_id", identity) != identity:
        raise HostError(f"Unexpected owner, tailnet or server ID for {label}")
    return Peer(required(row, "label"), key, url, identity)


def missing(destination: Peer, peer: Peer) -> bool:
    found = False
    for row in directory(destination.url):
        same_key = required(row, "id") == peer.key
        same_label = required(row, "label").casefold() == peer.label.casefold()
        endpoints = row.get("endpoints")
        if not (
            same_key
            or same_label
            or peer.url in strings(endpoints)
            or row.get("host_id") == peer.identity
        ):
            continue
        if (
            endpoints != [peer.url]
            or row.get("host_id", peer.identity) != peer.identity
            or same_key != same_label
        ):
            raise HostError(
                f"{destination.label} already has a conflicting record for {peer.label}"
            )
        if not same_key:
            print(f"{destination.label} already has {peer.label} as {row['label']}")
        found = True
    return not found


def connect_pair(new: Peer, member: Peer, owner: Owner, *, dry_run: bool) -> int:
    pairs = ((member, new), (new, member))
    plan = [(dest, peer) for dest, peer in pairs if missing(dest, peer)]
    for dest, peer in plan:
        print(f"{dest.label} ← {peer.label} ({peer.url})")
        if dry_run:
            continue
        if identify(dest.url) != (dest.identity, owner):
            raise HostError(f"Changed identity on {dest.label}")
        if not missing(dest, peer):
            continue
        record = {
            "label": peer.label,
            "id": peer.key,
            "endpoints": [peer.url],
            "host_id": peer.identity,
        }
        stored = read(
            dest.url, "api", "call", "hosts.put", json.dumps({"host": record})
        )
        if child(stored, "host").get("id") != peer.key or missing(dest, peer):
            raise HostError(f"Could not verify {peer.label} on {dest.label}")
    return len(plan)


def connect(labels: list[str], *, dry_run: bool) -> None:
    base, owner = home()
    rows = directory(None)
    new = resolve(rows, labels[0], base, owner)
    if new.identity == base.identity:
        raise HostError("Home cannot be the new follower")
    seen = {base.identity: base.label, new.identity: new.label}
    errors: list[str] = []
    count = 0
    for label in labels[1:]:
        try:
            member = resolve(rows, label, base, owner)
            if member.identity in seen:
                print(f"Skipping {label}, already known as {seen[member.identity]}")
                continue
            seen[member.identity] = member.label
            count += connect_pair(new, member, owner, dry_run=dry_run)
        except HostError as exc:
            errors.append(f"{label}: {exc}")
    if errors != []:
        raise HostError("Unverified peers — " + "; ".join(errors))
    print(
        f"{count} missing records"
        if dry_run
        else "Checked directory entries. Verify connections on each device with rex hosts check."
    )


class Options(argparse.Namespace):
    new: str
    peers: list[str]
    dry_run: bool


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Add local Tailscale routes between one new Rex follower and named existing followers. Run on Home."
    )
    parser.add_argument("new")
    parser.add_argument("peers", nargs="+")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(namespace=Options())
    try:
        connect([args.new, *args.peers], dry_run=args.dry_run)
    except (HostError, ValueError) as exc:
        sys.exit(f"rex_peers: {exc}")
