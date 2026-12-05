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
DOTFILES_HOOKS = (
    Path(__file__).resolve().parents[2] / ".codex" / "hooks" / "global.json"
)
NEEDS_REVIEW = {"untrusted", "modified"}


class AppServerError(Exception):
    pass


class AppServer:
    def __init__(self) -> None:
        process = subprocess.Popen(
            ["codex", "app-server"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
            cwd=Path.home(),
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


def main() -> int:
    server = AppServer()
    try:
        _ = server.request(
            "initialize", {"clientInfo": {"name": "trust-codex-hooks", "version": "1"}}
        )
        server.notify("initialized")
        review = awaiting_review(
            server.request("hooks/list", {"cwds": [str(Path.home())]}), own_source()
        )
        untrusted = review.own
        if len(untrusted) > 0:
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
                    ],
                    "reloadUserConfig": True,
                },
            )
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
