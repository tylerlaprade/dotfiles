#!/opt/homebrew/bin/python3
"""Usage: claude-offers-seen

Marks three of Claude Code's unasked offers as already answered in its global
config, ~/.claude.json, so a new session never shows them: the offer to make
auto mode the default permission mode, the offer to lower the autocompact size
(asked once per account), and the fullscreen renderer offer (shown until seen
three times). Each one's default answer changes a setting, and it shows under a
prompt that still takes typing, so an agent's Enter meant for the prompt
accepts it. The keys are Claude Code 2.1.335's own: hasSeenAutoDefaultNudge,
lowerAutoWindowAskedOf and fullscreenUpsellSeenCount.

It writes only when a mark is missing, under the lock Claude Code itself takes
on that file, ~/.claude.json.lock, and replaces the file whole so a running
session never reads it half written. Before Claude Code's first start there is
no file and nothing to mark. A lock held past a few seconds leaves the file as
it is, and it says so.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import time
from pathlib import Path
from typing import TYPE_CHECKING, cast

if TYPE_CHECKING:
    from collections.abc import Callable

type JSON = dict[str, object]

parse_json: Callable[[str], object] = json.loads

FULLSCREEN_OFFERS = 3
LOCK_WAIT_SECONDS = 5
LOCK_POLL_SECONDS = 0.1
FAILED = 1


def config_path() -> Path:
    return Path(os.environ.get("CLAUDE_CONFIG_DIR", str(Path.home()))) / ".claude.json"


def read_config(path: Path) -> JSON:
    config = parse_json(path.read_text())
    if not isinstance(config, dict):
        raise TypeError(f"{path} holds no JSON object")
    return cast("JSON", config)


def account_of(config: JSON) -> str | None:
    account = config.get("oauthAccount")
    uuid = (
        cast("JSON", account).get("accountUuid") if isinstance(account, dict) else None
    )
    device = config.get("userID")
    if isinstance(uuid, str):
        return uuid
    return device if isinstance(device, str) else None


def missing_marks(config: JSON) -> JSON:
    marks: JSON = {}
    if config.get("hasSeenAutoDefaultNudge") is not True:
        marks["hasSeenAutoDefaultNudge"] = True
    seen = config.get("fullscreenUpsellSeenCount")
    if not isinstance(seen, int) or seen < FULLSCREEN_OFFERS:
        marks["fullscreenUpsellSeenCount"] = FULLSCREEN_OFFERS
    account = account_of(config)
    asked = config.get("lowerAutoWindowAskedOf")
    asked_of = cast("list[object]", asked) if isinstance(asked, list) else []
    if account is not None and account not in asked_of:
        marks["lowerAutoWindowAskedOf"] = [*asked_of, account]
    return marks


def take_lock(lock: Path) -> bool:
    deadline = time.monotonic() + LOCK_WAIT_SECONDS
    while True:
        try:
            lock.mkdir()
        except FileExistsError:
            if time.monotonic() > deadline:
                return False
            time.sleep(LOCK_POLL_SECONDS)
        else:
            return True


def write_whole(path: Path, config: JSON) -> None:
    target = path.resolve()
    with tempfile.NamedTemporaryFile(
        "w", dir=target.parent, prefix=f"{target.name}.", delete=False
    ) as staged:
        staged.write(json.dumps(config, indent=2, ensure_ascii=False))
    written = Path(staged.name)
    written.chmod(target.stat().st_mode & 0o777)
    written.replace(target)


def main() -> None:
    if len(sys.argv) > 1:
        print(
            __doc__, file=sys.stdout if sys.argv[1] in {"-h", "--help"} else sys.stderr
        )
        sys.exit(0 if sys.argv[1] in {"-h", "--help"} else FAILED)
    path = config_path()
    if not path.exists() or len(missing_marks(read_config(path))) == 0:
        return
    lock = path.with_name(f"{path.name}.lock")
    if not take_lock(lock):
        sys.exit(
            f"claude-offers-seen: {lock} stayed held for {LOCK_WAIT_SECONDS} seconds, so nothing was marked"
        )
    try:
        config = read_config(path)
        marks = missing_marks(config)
        if len(marks) > 0:
            write_whole(path, config | marks)
    finally:
        lock.rmdir()


if __name__ == "__main__":
    main()
