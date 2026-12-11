#!/opt/homebrew/bin/python3
"""Trusts the Codex hooks that this repo's .codex/hooks/global.json defines, so one added or changed here runs in
every Codex session on this Mac without waiting for review. It asks Codex's own app server for the hooks and writes
each one's trust the way Codex's /hooks screen does. It trusts only hooks read from ~/.codex/hooks.json, and only while
that is still sync-dotfiles.sh's link to this repo's file. Every other hook waiting for review, such as a plugin's or
a project's, stays untrusted for Tyler to review in Codex's /hooks, and this exits 1 naming each, so the daily sync
reports them. It also exits 1 naming anything else that failed.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import IO, TYPE_CHECKING, cast

if TYPE_CHECKING:
    from collections.abc import Callable

type JSON = dict[str, object]
parse_json: Callable[[str], object] = json.loads

OWN_HOOKS = Path.home() / ".codex" / "hooks.json"
# Hook definitions stay in the working tree while this program runs from its snapshot.
DOTFILES_HOOKS = (
    Path.home() / "Code" / "dotfiles" / ".codex" / "hooks" / "global.json"
).resolve()
NEEDS_REVIEW = {"untrusted", "modified"}
CONTROL_TRANSPORT = r"""import process from "node:process";
import { createInterface } from "node:readline";
import { env } from "bun";

const socket = new WebSocket(`ws+unix://${env.CODEX_HOOK_TRUST_SOCKET}`);
const timeoutMs = __TIMEOUT_MS__;
const deadline = timeoutMs === null ? null : setTimeout(() => {
  throw new Error("Codex live control API timed out");
}, timeoutMs);
socket.onmessage = ({ data }) => process.stdout.write(`${data}\n`);
await new Promise((resolve, reject) => {
  socket.onopen = resolve;
  socket.onerror = () =>
    reject(new Error("Codex live control connection failed"));
});
const input = createInterface({ input: process.stdin });
socket.onclose = () => input.close();
for await (const line of input) {
  socket.send(line);
}
if (deadline !== null) clearTimeout(deadline);
socket.close();
"""


def control_transport(timeout_ms: int | None = 30_000) -> str:
    if timeout_ms is not None and (type(timeout_ms) is not int or timeout_ms <= 0):
        raise ValueError("Codex control timeout must be positive milliseconds or None")
    return CONTROL_TRANSPORT.replace("__TIMEOUT_MS__", json.dumps(timeout_ms))


class AppServerError(Exception):
    pass


class AppServer:
    def __init__(self) -> None:
        home = Path(os.environ.get("CODEX_HOME", str(Path.home() / ".codex")))
        control = home / "app-server-control/app-server-control.sock"
        self.live: bool = (
            control.exists()
            or control.is_symlink()
            or (control.parent.is_symlink() and not control.parent.exists())
        )
        command = ["codex", "app-server"]
        environment = os.environ.copy()
        if self.live:
            bun = shutil.which(
                "bun", path=f"{Path.home()}/.bun/bin:{os.environ.get('PATH', '')}"
            )
            if bun is None:
                raise AppServerError(
                    "Bun is required to refresh the running Codex server"
                )
            command = [bun, "--eval", control_transport()]
            environment["CODEX_HOOK_TRUST_SOCKET"] = str(control.resolve())
        process = subprocess.Popen(
            command,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
            cwd=Path.home(),
            env=environment,
        )
        stdin, stdout = process.stdin, process.stdout
        if stdin is None or stdout is None:
            raise AppServerError("codex app-server started without pipes")
        self.process: subprocess.Popen[str] = process
        self.stdin: IO[str] = stdin
        self.stdout: IO[str] = stdout
        self.next_id: int = 0

    def notify(self, method: str) -> None:
        self.send({"jsonrpc": "2.0", "method": method})

    def send(self, message: JSON) -> None:
        _ = self.stdin.write(json.dumps(message) + "\n")
        self.stdin.flush()

    def request(self, method: str, params: JSON) -> JSON:
        self.next_id += 1
        self.send(
            {"jsonrpc": "2.0", "id": self.next_id, "method": method, "params": params}
        )
        for line in self.stdout:
            message = cast("JSON", parse_json(line))
            if message.get("id") != self.next_id:
                continue
            if "error" in message:
                raise AppServerError(f"codex app-server {method}: {message['error']}")
            return cast("JSON", message["result"])
        raise AppServerError(f"codex app-server ended before answering {method}")

    def close(self) -> None:
        self.process.terminate()
        _ = self.process.wait()


@dataclass(frozen=True)
class Review:
    own: dict[str, str]
    others: list[str]


def own_source() -> str | None:
    return str(OWN_HOOKS) if OWN_HOOKS.resolve() == DOTFILES_HOOKS else None


def awaiting_review(listing: JSON, own: str | None) -> Review:
    review = Review({}, [])
    for inventory in cast("list[JSON]", listing["data"]):
        for hook in cast("list[JSON]", inventory["hooks"]):
            if hook["trustStatus"] not in NEEDS_REVIEW:
                continue
            if own is not None and hook["sourcePath"] == own:
                review.own[str(hook["key"])] = str(hook["currentHash"])
            else:
                review.others.append(f"{hook['key']} ({hook['command']})")
    return review


def apply_review(server: AppServer, untrusted: dict[str, str]) -> None:
    config = server.request("config/read", {"includeLayers": True})
    version = next(
        (
            layer["version"]
            for layer in cast("list[JSON]", config["layers"])
            if cast("JSON", layer["name"])["type"] == "user"
        ),
        None,
    )
    _ = server.request(
        "config/batchWrite",
        {
            "edits": [
                {
                    "keyPath": "hooks.state",
                    "value": {
                        key: {"trusted_hash": digest}
                        for key, digest in untrusted.items()
                    },
                    "mergeStrategy": "upsert",
                }
            ]
            if len(untrusted) > 0
            else [],
            "expectedVersion": version,
            "reloadUserConfig": True,
        },
    )


def main() -> int:
    server = AppServer()
    try:
        _ = server.request(
            "initialize",
            {
                # Codex exempts this name from changing the daemon's global originator.
                "clientInfo": {"name": "codex_app_server_daemon", "version": "1"},
                "capabilities": {"experimentalApi": True},
            },
        )
        server.notify("initialized")
        listing = server.request("hooks/list", {"cwds": [str(Path.home())]})
        own = own_source()
        review = awaiting_review(listing, own)
        untrusted = review.own
        own_loaded = own is not None and any(
            hook["sourcePath"] == own
            for inventory in cast("list[JSON]", listing["data"])
            for hook in cast("list[JSON]", inventory["hooks"])
        )
        if len(untrusted) > 0 or (server.live and own_loaded):
            apply_review(server, untrusted)
        if len(untrusted) > 0:
            print("Trusted Codex hooks:", ", ".join(sorted(untrusted)))
        if len(review.others) > 0:
            print(
                "These Codex hooks wait for Tyler's review in Codex's /hooks:",
                *review.others,
                sep="\n  ",
                file=sys.stderr,
            )
            return 1
    except AppServerError as error:
        print(f"trust-codex-hooks: {error}", file=sys.stderr)
        return 1
    finally:
        server.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
