#!/opt/homebrew/bin/python3
"""Carries the settings files apps write for themselves between each app's own copy and the repo's.

Claude Code, Zed, Antigravity and Grok each read and write a live copy outside the repo, and sessions edit the repo's.
Each run merges the two against the text they last agreed on, key by key: a key changed on one side takes that side's
value, and a key changed on both takes the repo's, since a session's deliberate edit beats an app's toggle, and the
run prints the app's value it gave up. The text written is one side's own, or the two sides merged as text when that
gives the same keys and values, so comments and formatting stay. Otherwise a JSON file is written out in its app's
own format, while Zed's commented JSON and Grok's TOML, which this script cannot write, take the repo's text, and the
run prints each change of the app's it gave up.

Run by the daily sync, it writes both files and records the text they agree on, and the sync commits the repo file
with its other settings files. With --live-only, as the com.tylerlaprade.app-settings launch agent runs it when a
session edits a repo file, it writes only the live copy, so the edit applies within seconds. A file that does not
parse, such as one a session is halfway through editing, leaves both files as they are until the next run. A file is
written only when its text changes, and a live copy is replaced whole, never written in place, so its app never reads
half a file.
"""

from __future__ import annotations

import fcntl
import json
import os
import re
import subprocess
import sys
import tempfile
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, cast

import threeway

if TYPE_CHECKING:
    from collections.abc import Callable

DOTFILES = Path(__file__).resolve().parents[2]
HOME = Path.home()
LOCK = threeway.BASE_DIR / "app-settings.lock"
TRAILING_COMMA = re.compile(r",(\s*[}\]])")


def parse_jsonc(text: str) -> object:
    """Parses JSON with comments and trailing commas, as Zed writes it."""
    pieces: list[str] = []
    index = 0
    while index < len(text):
        if text[index] == '"':
            end = index + 1
            while text[end] != '"':
                end += 2 if text[end] == "\\" else 1
            pieces.append(text[index : end + 1])
            index = end + 1
        elif text.startswith("//", index):
            end = text.find("\n", index)
            index = len(text) if end == -1 else end
        elif text.startswith("/*", index):
            index = text.index("*/", index) + 2
        else:
            end = min((found for found in (text.find(mark, index) for mark in ('"', "//", "/*")) if found != -1), default=len(text))
            pieces.append(text[index:end])
            index = end
    return json.loads("".join(piece if piece.startswith('"') else TRAILING_COMMA.sub(r"\1", piece) for piece in pieces))


def write_json(value: object) -> str:
    """JSON as format-claude-settings.py writes it, matching Claude Code's JSON.stringify(value, null, 2)."""
    return json.dumps(value, indent=2) + "\n"


@dataclass(frozen=True)
class Copy:
    name: str
    repo: Path
    live: Path
    parse: Callable[[str], object]
    write: Callable[[object], str] | None


COPIES = (
    Copy("claude-settings", DOTFILES / ".claude/settings.json", HOME / ".claude/settings.json", json.loads, write_json),
    Copy("zed-settings", DOTFILES / ".config/zed/settings.json", HOME / ".config/zed/settings.json", parse_jsonc, None),
    Copy(
        "antigravity-settings",
        DOTFILES / ".gemini/antigravity-cli/settings.json",
        HOME / ".gemini/antigravity-cli/settings.json",
        json.loads,
        write_json,
    ),
    Copy("grok-config", DOTFILES / ".grok/config.toml", HOME / ".grok/config.toml", tomllib.loads, None),
)

KeyPath = tuple[str, ...]
MISSING = object()


def leaves(value: object, path: KeyPath = ()) -> dict[KeyPath, object]:
    """Each setting as its path of keys and its value; a list, like any value that is not a table, is one setting."""
    table = cast("dict[object, object]", value) if isinstance(value, dict) else {}
    if len(table) == 0:
        return {path: value}
    found: dict[KeyPath, object] = {}
    for key, child in table.items():
        found |= leaves(child, (*path, str(key)))
    return found


def canonical(value: object) -> str:
    return "missing" if value is MISSING else json.dumps(value, sort_keys=True, default=str)


def same(first: object, second: object) -> bool:
    return canonical(first) == canonical(second)


def shown(value: object) -> str:
    return "no value" if value is MISSING else canonical(value)


@dataclass(frozen=True)
class Merged:
    values: dict[KeyPath, object]
    given_up: list[str]


def merge(base: dict[KeyPath, object], live: dict[KeyPath, object], repo: dict[KeyPath, object]) -> Merged:
    values: dict[KeyPath, object] = {}
    given_up: list[str] = []
    for path in sorted(set(base) | set(live) | set(repo)):
        was, app, session = (side.get(path, MISSING) for side in (base, live, repo))
        chosen = app if same(session, was) else session
        if not same(app, was) and not same(app, session) and not same(session, was):
            given_up.append(f"{'.'.join(path)}: the app's {shown(app)} gave way to the repo's {shown(session)}")
        if chosen is not MISSING:
            values[path] = chosen
    return Merged(values, given_up)


def rebuilt(values: dict[KeyPath, object], order: list[KeyPath]) -> object:
    """The document holding values, its keys in the order given."""
    if () in values:
        return values[()]
    document: dict[str, object] = {}
    for path in order:
        table = document
        for key in path[:-1]:
            table = cast("dict[str, object]", table.setdefault(key, {}))
        table[path[-1]] = values[path]
    return document


def merged_as_text(base_text: str, live_text: str, repo_text: str) -> str | None:
    with tempfile.TemporaryDirectory() as folder:
        files = [Path(folder) / side for side in ("repo", "base", "live")]
        for file, text in zip(files, (repo_text, base_text, live_text), strict=True):
            file.write_text(text)
        result = subprocess.run(["git", "merge-file", "-p", *map(str, files)], capture_output=True, text=True, check=False)
    return result.stdout if result.returncode == 0 else None


def parses_to(copy: Copy, text: str, values: dict[KeyPath, object]) -> bool:
    try:
        found = leaves(copy.parse(text))
    except (ValueError, IndexError):
        return False
    return found.keys() == values.keys() and all(same(found[path], values[path]) for path in values)


Sides = tuple[dict[KeyPath, object], dict[KeyPath, object], dict[KeyPath, object]]


def settled_text(copy: Copy, texts: tuple[str, str, str], sides: Sides) -> tuple[str, list[str]]:
    """The text both files take, and each value of the app's it gives up."""
    base_text, live_text, repo_text = texts
    base, live, repo = sides
    merged = merge(base, live, repo)
    candidates = [repo_text, live_text, merged_as_text(base_text, live_text, repo_text)]
    if copy.write is not None:
        order = [path for path in (*repo, *live) if path in merged.values]
        candidates.append(copy.write(rebuilt(merged.values, list(dict.fromkeys(order)))))
    for text in candidates:
        if text is not None and parses_to(copy, text, merged.values):
            return text, merged.given_up
    given_up = [
        f"{'.'.join(path)}: the app's {shown(live.get(path, MISSING))} gave way to the repo's {shown(repo.get(path, MISSING))}"
        for path in sorted(set(base) | set(live) | set(repo))
        if not same(live.get(path, MISSING), base.get(path, MISSING))
        and not same(live.get(path, MISSING), repo.get(path, MISSING))
    ]
    return repo_text, given_up


def live_text(copy: Copy) -> str | None:
    """The live copy's text, or None when there is no copy of its own yet, as before the switch from a link."""
    if copy.live.is_symlink() or not copy.live.exists():
        return None
    return copy.live.read_text()


def replace_live(copy: Copy, text: str, read: str | None) -> bool:
    """Replaces the live copy whole, unless its app wrote it since it was read."""
    if live_text(copy) != read:
        return False
    copy.live.parent.mkdir(parents=True, exist_ok=True)
    temporary = copy.live.with_name(f".{copy.live.name}.{os.getpid()}")
    temporary.write_text(text)
    temporary.replace(copy.live)
    threeway.log_applied(copy.name, str(copy.live), {"text": "merged with the repo's"})
    return True


def save_agreed(copy: Copy, text: str) -> None:
    threeway.save_base(copy.name, threeway.Sides({"text": text}, {"text": text}))


def agreed_text(copy: Copy) -> str | None:
    recorded = threeway.load_base(copy.name)
    return None if recorded is None else threeway.strings(recorded.live).get("text")


def carry(copy: Copy, *, live_only: bool) -> None:
    if not copy.repo.exists():
        print(f"{copy.name}: {copy.repo} is missing, so its live copy is left as it is")
        return
    repo_text = copy.repo.read_text()
    read = live_text(copy)
    agreed = agreed_text(copy)
    if read == repo_text:
        if not live_only and agreed != repo_text:
            save_agreed(copy, repo_text)
        return
    base_text = agreed if agreed is not None else read if read is not None else repo_text
    texts = (base_text, read if read is not None else base_text, repo_text)
    try:
        sides = (leaves(copy.parse(texts[0])), leaves(copy.parse(texts[1])), leaves(copy.parse(texts[2])))
    except (ValueError, IndexError) as error:
        print(f"{copy.name}: left both files as they are, since one does not parse ({error}); the next run tries again")
        return
    text, given_up = settled_text(copy, texts, sides)
    for line in given_up:
        print(f"{copy.name}: {line}")
    if text != read and not replace_live(copy, text, read):
        print(f"{copy.name}: its app wrote {copy.live} during the merge, so the next run merges it")
        return
    if live_only:
        return
    if text != repo_text:
        copy.repo.write_text(text)
        threeway.record_written(copy.repo)
    save_agreed(copy, text)


def main() -> None:
    live_only = sys.argv[1:] == ["--live-only"]
    if not live_only and len(sys.argv) > 1:
        sys.exit(f"Usage: {Path(sys.argv[0]).name} [--live-only]")
    LOCK.parent.mkdir(parents=True, exist_ok=True)
    with LOCK.open("w") as lock:
        fcntl.lockf(lock, fcntl.LOCK_EX)
        for copy in COPIES:
            carry(copy, live_only=live_only)


if __name__ == "__main__":
    main()
