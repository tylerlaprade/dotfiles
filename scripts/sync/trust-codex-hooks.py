#!/opt/homebrew/bin/python3
"""Trusts the Codex hooks that this repo's .codex/hooks/global.json defines, so one added or changed here runs in
every Codex session on this Mac without waiting for review. It asks Codex's own app server for the hooks and writes
each one's trust the way Codex's /hooks screen does. It trusts only hooks read from ~/.codex/hooks.json, and only while
that is still sync-dotfiles.sh's link to this repo's file. Every other hook waiting for review, such as a plugin's or
a project's, stays untrusted for Tyler to review in Codex's /hooks, and this exits 1 naming each, so the daily sync
reports them. It also exits 1 naming anything else that failed.
"""

from __future__ import annotations

import sys
from dataclasses import dataclass
from pathlib import Path
from typing import cast

from codex_app_server import JSON, AppServer, AppServerError, connected

OWN_HOOKS = Path.home() / ".codex" / "hooks.json"
# Hook definitions stay in the working tree while this program runs from its snapshot.
DOTFILES_HOOKS = (
    Path.home() / "Code" / "dotfiles" / ".codex" / "hooks" / "global.json"
).resolve()
NEEDS_REVIEW = {"untrusted", "modified"}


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
    trust: JSON = {
        "keyPath": "hooks.state",
        "value": {key: {"trusted_hash": digest} for key, digest in untrusted.items()},
        "mergeStrategy": "upsert",
    }
    server.write_user_config(
        [trust] if len(untrusted) > 0 else [], server.user_config_version()
    )


def review_hooks(server: AppServer) -> int:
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
    return 0


def main() -> int:
    try:
        with connected() as server:
            return review_hooks(server)
    except AppServerError as error:
        print(f"trust-codex-hooks: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
