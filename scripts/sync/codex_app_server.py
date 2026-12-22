from __future__ import annotations

import json
import os
import shutil
import subprocess
from contextlib import contextmanager, suppress
from pathlib import Path
from typing import IO, TYPE_CHECKING, cast

if TYPE_CHECKING:
    from collections.abc import Callable, Generator

type JSON = dict[str, object]
parse_json: Callable[[str], object] = json.loads

CLIENT_THAT_KEEPS_THE_DAEMONS_ORIGINATOR = "codex_app_server_daemon"
CONTROL_TRANSPORT = r"""import process from "node:process";
import { createInterface } from "node:readline";
import { env } from "bun";

const socket = new WebSocket(`ws+unix://${env.CODEX_CONTROL_SOCKET}`);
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


def codex_home() -> Path:
    return Path(os.environ.get("CODEX_HOME", str(Path.home() / ".codex")))


def control_transport(timeout_ms: int | None = 30_000) -> str:
    if timeout_ms is not None and (type(timeout_ms) is not int or timeout_ms <= 0):
        raise ValueError("Codex control timeout must be positive milliseconds or None")
    return CONTROL_TRANSPORT.replace("__TIMEOUT_MS__", json.dumps(timeout_ms))


class AppServerError(Exception):
    pass


class AppServer:
    def __init__(self) -> None:
        control = codex_home() / "app-server-control/app-server-control.sock"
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
                    "Bun is required to reach the running Codex server"
                )
            command = [bun, "--eval", control_transport()]
            environment["CODEX_CONTROL_SOCKET"] = str(control.resolve())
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
        self.send({"jsonrpc": "2.0", "method": method}, f"accepting {method}")

    def send(self, message: JSON, outcome: str) -> None:
        try:
            _ = self.stdin.write(json.dumps(message) + "\n")
            self.stdin.flush()
        except BrokenPipeError:
            raise AppServerError(f"codex app-server ended before {outcome}") from None

    def request(self, method: str, params: JSON) -> JSON:
        self.next_id += 1
        self.send(
            {"jsonrpc": "2.0", "id": self.next_id, "method": method, "params": params},
            f"answering {method}",
        )
        for line in self.stdout:
            message = cast("JSON", parse_json(line))
            if message.get("id") != self.next_id:
                continue
            if "error" in message:
                raise AppServerError(f"codex app-server {method}: {message['error']}")
            return cast("JSON", message["result"])
        raise AppServerError(f"codex app-server ended before answering {method}")

    def user_config_version(self) -> object:
        config = self.request("config/read", {"includeLayers": True})
        return next(
            (
                layer["version"]
                for layer in cast("list[JSON]", config["layers"])
                if cast("JSON", layer["name"])["type"] == "user"
            ),
            None,
        )

    def write_user_config(self, edits: list[JSON], version: object) -> None:
        _ = self.request(
            "config/batchWrite",
            {"edits": edits, "expectedVersion": version, "reloadUserConfig": True},
        )

    def close(self) -> None:
        with suppress(BrokenPipeError):
            self.stdin.close()
        self.process.terminate()
        _ = self.process.wait()


@contextmanager
def connected() -> Generator[AppServer]:
    server = AppServer()
    try:
        _ = server.request(
            "initialize",
            {
                "clientInfo": {
                    "name": CLIENT_THAT_KEEPS_THE_DAEMONS_ORIGINATOR,
                    "version": "1",
                },
                "capabilities": {"experimentalApi": True},
            },
        )
        server.notify("initialized")
        yield server
    finally:
        server.close()
