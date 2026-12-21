from __future__ import annotations

import io
import os
import unittest
from typing import override
from unittest import mock

from scripts.setup import rex_peers as peers

type Row = dict[str, object]


def url(name: str) -> str:
    return f"https://{name}.example.ts.net"


def record(name: str) -> Row:
    return {
        "label": name,
        "id": f"host:{name}",
        "host_id": name,
        "endpoints": [url(name)],
    }


def status(name: str) -> Row:
    return {
        "host_id": name,
        "you": {"kind": "tailscale", "transport": "tailscale", "user_id": "one"},
        "tailscale": {
            "tailnet_name": "example",
            "allow_tailnet_members": False,
            "outbound": True,
            "state": "running",
            "https": {"url": url(name), "state": "available"},
        },
    }


class RexPeersTest(unittest.TestCase):
    @override
    def setUp(self) -> None:
        self.enterContext(mock.patch.dict(os.environ, clear=True))
        self.enterContext(mock.patch("sys.stdout", new=io.StringIO()))
        self.enterContext(mock.patch.object(peers, "read", side_effect=self.read))
        self.records: dict[str | None, list[Row]] = {
            None: [record(n) for n in ("new", "desk", "lab", "unused", "home")],
            url("new"): [],
            url("desk"): [],
            url("lab"): [],
        }
        self.servers = {url(n): status(n) for n in ("home", "new", "desk", "lab")}
        self.writes: list[tuple[str | None, Row]] = []
        self.store = True
        self.home: Row = {"this_machine": True, "endpoint": "unix:///tmp/local"}
        self.local = status("home") | {"you": {"kind": "peer", "transport": "unix"}}

    def read(self, server: str | None, *args: str) -> Row:
        match args:
            case ("home", "--json"):
                return {"home": self.home}
            case ("server", "status", "--json"):
                if server is None:
                    return self.local
                if server == self.home["endpoint"]:
                    return status("home")
                if server not in self.servers:
                    raise peers.HostError("offline")
                return self.servers[server]
            case ("api", "call", "hosts.list"):
                return {"hosts": self.records[server]}
            case ("api", "call", "hosts.put", data):
                row = peers.child(peers.parse_object(data, "host"), "host")
                self.writes.append((server, row))
                if self.store:
                    self.records[server].append(row)
                return {"host": row}
            case _:
                raise AssertionError(args)

    def test_preview_then_add_only_missing_directions_once(self) -> None:
        self.records[url("desk")].append(record("new"))
        labels = ["new", "DESK", "home", "lab", "desk"]
        peers.connect(labels, dry_run=True)
        self.assertEqual(self.writes, [])
        peers.connect(labels, dry_run=False)
        peers.connect(labels, dry_run=False)
        self.assertCountEqual(
            self.writes,
            [
                (url("new"), record("desk")),
                (url("lab"), record("new")),
                (url("new"), record("lab")),
            ],
        )

    def test_alias_stays_local(self) -> None:
        self.records[url("desk")].append(
            record("new") | {"label": "alias", "id": "custom"}
        )
        peers.connect(["new", "desk"], dry_run=False)
        self.assertEqual(self.writes, [(url("new"), record("desk"))])

    def test_reject_invalid_peer(self) -> None:
        server = self.servers[url("lab")]
        for field, key, value in [
            ("you", "user_id", "different"),
            ("you", "user_id", ""),
            ("you", "kind", "anonymous"),
            ("you", "transport", "tcp"),
            ("you", "tags", ["machine"]),
            ("tailscale", "tags", ["machine"]),
            ("tailscale", "tailnet_name", "different"),
            ("tailscale", "allow_tailnet_members", True),
            ("tailscale", "outbound", 1),
            ("tailscale", "state", "starting"),
            ("tailscale", "https", {"url": url("lab"), "state": "pending"}),
            ("tailscale", "https", {"url": url("old"), "state": "available"}),
        ]:
            with (
                self.subTest(key=key),
                mock.patch.dict(peers.child(server, field), {key: value}),
                self.assertRaises(peers.HostError),
            ):
                peers.connect(["new", "lab"], dry_run=False)
        self.assertEqual(self.writes, [])

    def test_no_overwrite_of_conflicting_local_or_stale_entries(self) -> None:
        for key, value in [
            ("label", "custom"),
            ("id", "custom"),
            ("endpoints", [url("old")]),
            ("host_id", "other"),
        ]:
            self.records[url("lab")] = [record("new") | {key: value}]
            with self.subTest(key=key), self.assertRaises(peers.HostError):
                peers.connect(["new", "lab"], dry_run=False)
        self.assertEqual(self.writes, [])

    def test_refuse_ambiguous_missing_or_offline_members(self) -> None:
        for name in ("unused", "unknown"):
            with self.assertRaises(peers.HostError):
                peers.connect(["new", name], dry_run=False)
        self.records[None].append(record("DESK"))
        with self.assertRaises(peers.HostError):
            peers.connect(["new", "desk"], dry_run=False)
        self.assertEqual(self.writes, [])

    def test_reject_home_as_new_and_untrusted_endpoints(self) -> None:
        with self.assertRaises(peers.HostError):
            peers.connect(["home", "desk", "lab"], dry_run=False)
        for field, value in [
            ("endpoints", ["https://lab.other.ts.net"]),
            ("endpoints", [url("lab"), "unix:///tmp/socket"]),
            ("host_id", "old"),
        ]:
            with (
                self.subTest(field=field),
                mock.patch.dict(self.records[None][2], {field: value}),
                self.assertRaises(peers.HostError),
            ):
                peers.connect(["new", "lab"], dry_run=False)
        self.assertEqual(self.writes, [])

    def test_sleeping_or_conflicting_peers_do_not_block_others(self) -> None:
        self.records[url("new")].append(record("lab") | {"host_id": "stale"})
        with self.assertRaisesRegex(peers.HostError, "unused: offline.*lab:"):
            peers.connect(["new", "unused", "lab", "desk"], dry_run=False)
        self.assertCountEqual(
            self.writes, [(url("new"), record("desk")), (url("desk"), record("new"))]
        )

    def test_local_socket_must_lead_to_home(self) -> None:
        os.environ["REX_SERVER"] = "unix:///tmp/local"
        peers.connect(["new", "desk"], dry_run=True)
        for data, key, value in [
            (self.home, "this_machine", False),
            (self.home, "endpoint", url("home")),
            (self.local, "host_id", "different"),
            (self.local, "you", {"kind": "tailscale", "transport": "tailscale"}),
            (self.servers[url("home")], "host_id", "wrong"),
            (os.environ, "REX_HOME", "redirect"),
        ]:
            with (
                self.subTest(key=key),
                mock.patch.dict(data, {key: value}),
                self.assertRaises(peers.HostError),
            ):
                peers.connect(["new", "desk"], dry_run=False)
        self.assertEqual(self.writes, [])

    def test_requires_readback(self) -> None:
        self.store = False
        with self.assertRaisesRegex(peers.HostError, "verify"):
            peers.connect(["new", "desk"], dry_run=False)
