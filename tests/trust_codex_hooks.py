# Copyright (C) 2026 Tyler Laprade. SPDX-License-Identifier: GPL-3.0-only
"""Checks which Codex hooks the daily sync trusts on its own and which it leaves for Tyler's review."""

from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import unittest
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from typing import IO, TYPE_CHECKING, Protocol, cast, override
from unittest.mock import patch

from scripts.sync.codex_app_server import AppServer, AppServerError, control_transport

if TYPE_CHECKING:
    from collections.abc import Callable

REPOSITORY = Path(__file__).resolve().parents[1]
SCRIPT = REPOSITORY / "scripts/sync/trust-codex-hooks.py"
APP_SERVER = REPOSITORY / "scripts/sync/codex_app_server.py"
OWN = str(Path.home() / ".codex" / "hooks.json")


class Review(Protocol):
    own: dict[str, str]
    others: list[str]


class TrustCodexHooks(Protocol):
    awaiting_review: Callable[[dict[str, object], str | None], Review]


def loaded() -> TrustCodexHooks:
    spec = spec_from_file_location("trust_codex_hooks", SCRIPT)
    if spec is None or spec.loader is None:
        raise ImportError(SCRIPT)
    module = module_from_spec(spec)
    with patch.object(sys, "path", [str(SCRIPT.parent), *sys.path]):
        spec.loader.exec_module(module)
    return cast("TrustCodexHooks", module)


def hook(key: str, source: str, status: str) -> dict[str, object]:
    return {
        "key": key,
        "sourcePath": source,
        "trustStatus": status,
        "currentHash": f"sha256:{key}",
        "command": f"run {key}",
    }


LISTING: dict[str, object] = {
    "data": [
        {
            "hooks": [
                hook("own-new", OWN, "untrusted"),
                hook("own-edited", OWN, "modified"),
                hook("own-settled", OWN, "trusted"),
                hook(
                    "plugin",
                    "/Users/tyler/.codex/plugins/cache/someone/hooks.json",
                    "untrusted",
                ),
                hook(
                    "project",
                    "/Users/tyler/Code/elsewhere/.codex/hooks.json",
                    "modified",
                ),
            ]
        }
    ]
}


class AwaitingReviewTest(unittest.TestCase):
    def test_transport_default_deadline_and_owned_lifetime_are_distinct(self) -> None:
        self.assertIn("const timeoutMs = 30000;", control_transport(30_000))
        self.assertIn("const timeoutMs = null;", control_transport(None))
        for invalid in (0, -1, True):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                _ = control_transport(invalid)

    def test_only_the_dotfiles_hooks_are_trusted_and_every_other_one_is_named(
        self,
    ) -> None:
        review = loaded().awaiting_review(LISTING, OWN)
        self.assertEqual(
            review.own, {"own-new": "sha256:own-new", "own-edited": "sha256:own-edited"}
        )
        self.assertEqual(
            review.others, ["plugin (run plugin)", "project (run project)"]
        )

    def test_a_second_run_finds_every_hook_it_trusted_already_done(self) -> None:
        settled: dict[str, object] = {
            "data": [
                {
                    "hooks": [
                        hook("own-new", OWN, "trusted"),
                        hook("own-edited", OWN, "trusted"),
                    ]
                }
            ]
        }
        review = loaded().awaiting_review(settled, OWN)
        self.assertEqual((review.own, review.others), ({}, []))

    def test_a_hooks_file_that_is_no_longer_the_dotfiles_link_is_trusted_by_no_one(
        self,
    ) -> None:
        review = loaded().awaiting_review(LISTING, None)
        self.assertEqual(review.own, {})
        self.assertEqual(len(review.others), 4)


CONTROL_SERVER = r"""import { appendFile } from "node:fs/promises";
import { env, serve } from "bun";

let trust = env.INITIAL_TRUST;
const own = env.OWN_SOURCE;
serve({
  unix: env.SOCKET_PATH,
  fetch(request, server) {
    return server.upgrade(request)
      ? undefined
      : new Response("WebSocket required", { status: 400 });
  },
  websocket: {
    async message(socket, data) {
      const request = JSON.parse(String(data));
      await appendFile(env.CALLS, `${JSON.stringify(request)}\n`);
      if (!request.id) {
        return;
      }
      let result;
      switch (request.method) {
        case "initialize":
          result = {};
          break;
        case "hooks/list":
          result = {
            data: [
              {
                hooks: [
                  {
                    key: "own",
                    sourcePath: own,
                    trustStatus: trust,
                    currentHash: "sha256:own",
                    command: "run own",
                  },
                ],
              },
            ],
          };
          break;
        case "config/read":
          result = {
            layers: [{ name: { type: "user" }, version: "native-version" }],
          };
          break;
        case "config/batchWrite":
          trust = "trusted";
          result = { status: "ok", version: "native-version" };
          break;
        default:
          throw new Error(`Unexpected probe method ${request.method}`);
      }
      socket.send(JSON.stringify({ id: request.id, result }));
    },
  },
});
console.log("ready");
"""


class NativeTransportTest(unittest.TestCase):
    @override
    def setUp(self) -> None:
        self.root: Path = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.home: Path = self.root / "home"
        self.control: Path = (
            self.home / ".codex/app-server-control/app-server-control.sock"
        )
        self.control.parent.mkdir(parents=True)
        self.calls: Path = self.root / "calls.jsonl"
        self.started: Path = self.root / "standalone-started"
        self.binary: Path = self.root / "bin"
        self.binary.mkdir()
        self.definition: Path = self.home / "Code/dotfiles/.codex/hooks/global.json"
        self.definition.parent.mkdir(parents=True)
        _ = self.definition.write_text("{}\n")
        _ = (self.home / ".codex/hooks.json").symlink_to(self.definition)
        self.env: dict[str, str] = {
            **os.environ,
            "HOME": str(self.home),
            "CODEX_HOME": str(self.home / ".codex"),
            "PATH": f"{self.binary}:{os.environ['PATH']}",
            "CALLS": str(self.calls),
            "STANDALONE_STARTED": str(self.started),
        }
        bun = shutil.which("bun")
        if bun is None:
            self.fail("Bun is a required setup and native transport test dependency")
        self.bun: str = bun

    def stub_codex(self, body: str) -> None:
        path = self.binary / "codex"
        _ = path.write_text(f"#!{sys.executable}\n{body}")
        path.chmod(0o755)

    def start_live(self, trust: str) -> None:
        self.stub_codex(
            "import os,pathlib\npathlib.Path(os.environ['STANDALONE_STARTED']).touch()\nraise SystemExit(77)\n"
        )
        endpoint = self.root / "control.sock"
        self.control.symlink_to(endpoint)
        process = subprocess.Popen(
            [self.bun, "--eval", CONTROL_SERVER],
            env={
                **self.env,
                "SOCKET_PATH": str(endpoint),
                "OWN_SOURCE": str(self.home / ".codex/hooks.json"),
                "INITIAL_TRUST": trust,
            },
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        self.addCleanup(self.stop_server, process)
        self.assertEqual(cast("IO[str]", process.stdout).readline().strip(), "ready")

    @staticmethod
    def stop_server(process: subprocess.Popen[str]) -> None:
        process.terminate()
        _ = process.communicate(timeout=60)

    def run_helper(self, script: Path = SCRIPT) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, str(script)],
            env=self.env,
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )

    def requests(self) -> list[dict[str, object]]:
        return [
            cast("dict[str, object]", json.loads(line))
            for line in self.calls.read_text().splitlines()
        ]

    def test_live_trust_uses_the_running_websocket_server_and_exact_user_version(
        self,
    ) -> None:
        self.start_live("modified")
        result = self.run_helper()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(self.started.exists())

        requests = self.requests()
        initialization = cast("dict[str, object]", requests[0]["params"])
        self.assertEqual(
            cast("dict[str, object]", initialization["clientInfo"])["name"],
            "codex_app_server_daemon",
        )
        writes = [
            request
            for request in requests
            if request.get("method") == "config/batchWrite"
        ]
        self.assertEqual(len(writes), 1)
        self.assertEqual(
            writes[0]["params"],
            {
                "edits": [
                    {
                        "keyPath": "hooks.state",
                        "value": {"own": {"trusted_hash": "sha256:own"}},
                        "mergeStrategy": "upsert",
                    }
                ],
                "expectedVersion": "native-version",
                "reloadUserConfig": True,
            },
        )

    def test_snapshot_execution_owns_the_same_working_tree_hook_definition(
        self,
    ) -> None:
        self.start_live("untrusted")
        snapshot = self.root / "snapshot/scripts/sync/trust-codex-hooks.py"
        snapshot.parent.mkdir(parents=True)
        _ = shutil.copyfile(SCRIPT, snapshot)
        _ = shutil.copyfile(APP_SERVER, snapshot.parent / APP_SERVER.name)
        result = self.run_helper(snapshot)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            len(
                [
                    request
                    for request in self.requests()
                    if request.get("method") == "config/batchWrite"
                ]
            ),
            1,
        )
        self.assertFalse(self.started.exists())

    def test_foreign_link_or_copied_definition_does_not_gain_automatic_trust(
        self,
    ) -> None:
        self.start_live("untrusted")
        own = self.home / ".codex/hooks.json"
        foreign = self.root / "foreign-hooks.json"
        _ = foreign.write_text(self.definition.read_text())
        for kind in ("foreign-link", "regular-copy"):
            with self.subTest(kind=kind):
                own.unlink()
                if kind == "foreign-link":
                    own.symlink_to(foreign)
                else:
                    _ = own.write_text(self.definition.read_text())
                result = self.run_helper()
                self.assertEqual(result.returncode, 1)
                self.assertIn("wait for Tyler's review", result.stderr)
        self.assertEqual(
            [
                request
                for request in self.requests()
                if request.get("method") == "config/batchWrite"
            ],
            [],
        )
        self.assertFalse(self.started.exists())

    def test_already_trusted_live_hooks_still_refresh_cached_loaded_profiles(
        self,
    ) -> None:
        self.start_live("trusted")
        result = self.run_helper()
        self.assertEqual(result.returncode, 0, result.stderr)
        writes = [
            request
            for request in self.requests()
            if request.get("method") == "config/batchWrite"
        ]
        self.assertEqual(len(writes), 1)
        self.assertEqual(cast("dict[str, object]", writes[0]["params"])["edits"], [])
        self.assertFalse(self.started.exists())

    def test_no_daemon_keeps_the_fresh_setup_stdio_path(self) -> None:
        self.stub_codex("""import json,os,pathlib,sys
pathlib.Path(os.environ['STANDALONE_STARTED']).touch()
for line in sys.stdin:
 request=json.loads(line)
 if 'id' not in request:continue
 result={'data':[{'hooks':[]}]} if request['method']=='hooks/list' else {}
 print(json.dumps({'id':request['id'],'result':result}),flush=True)
""")
        result = self.run_helper()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(self.started.exists())

    def test_a_dead_live_socket_never_silently_opens_a_standalone_runtime(self) -> None:
        self.stub_codex(
            "import os,pathlib\npathlib.Path(os.environ['STANDALONE_STARTED']).touch()\nraise SystemExit(77)\n"
        )
        endpoint = self.root / "dead.sock"
        with socket.socket(socket.AF_UNIX) as closed:
            closed.bind(str(endpoint))
        self.control.symlink_to(endpoint)
        result = self.run_helper()
        self.assertEqual(result.returncode, 1)
        self.assertIn("ended before answering initialize", result.stderr)
        self.assertFalse(self.started.exists())

    def test_dangling_endpoint_or_directory_link_is_not_a_fresh_setup(self) -> None:
        self.stub_codex(
            "import os,pathlib\npathlib.Path(os.environ['STANDALONE_STARTED']).touch()\nraise SystemExit(77)\n"
        )
        for linked in ("endpoint", "directory"):
            with self.subTest(linked=linked):
                if linked == "endpoint":
                    self.control.symlink_to(self.root / "missing.sock")
                else:
                    self.control.parent.rmdir()
                    self.control.parent.symlink_to(self.root / "missing-directory")
                result = self.run_helper()
                self.assertEqual(result.returncode, 1)
                self.assertIn("ended before answering initialize", result.stderr)
                self.assertFalse(self.started.exists())
                if linked == "endpoint":
                    self.control.unlink()


class EndpointEndsBeforeRequestTest(unittest.TestCase):
    def test_a_server_gone_before_the_request_is_written_gives_the_same_message(
        self,
    ) -> None:
        with (
            tempfile.TemporaryDirectory() as home,
            patch.dict(
                os.environ,
                {"CODEX_HOME": home, "PATH": f"{home}:{os.environ['PATH']}"},
            ),
        ):
            stub = Path(home) / "codex"
            _ = stub.write_text("#!/bin/sh\nexit 0\n")
            stub.chmod(0o755)
            server = AppServer()
            _ = server.process.wait()
            with self.assertRaisesRegex(
                AppServerError, "ended before answering initialize"
            ):
                _ = server.request("initialize", {})
            server.close()

    def test_a_server_gone_before_a_notification_is_written_is_handled_too(
        self,
    ) -> None:
        with (
            tempfile.TemporaryDirectory() as home,
            patch.dict(
                os.environ,
                {"CODEX_HOME": home, "PATH": f"{home}:{os.environ['PATH']}"},
            ),
        ):
            stub = Path(home) / "codex"
            _ = stub.write_text("#!/bin/sh\nexit 0\n")
            stub.chmod(0o755)
            server = AppServer()
            _ = server.process.wait()
            with self.assertRaisesRegex(
                AppServerError, "ended before accepting initialized"
            ):
                server.notify("initialized")
            server.close()


if __name__ == "__main__":
    unittest.main()
