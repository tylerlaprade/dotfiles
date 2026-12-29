#!/opt/homebrew/bin/python3
"""Carries the settings files apps write for themselves between each app's own copy and the repo's.

Each app reads and writes a live copy outside the repo, and sessions edit the repo's.
Each run merges the two against the text they last agreed on, key by key: a key changed on one side takes that side's
value, and a key changed on both takes the repo's, since a session's deliberate edit beats an app's toggle. The text
written is one side's own, the two sides merged as text, or the repo's text with each change of the app's made to
that key alone, whichever holds the merged values first, so comments and formatting stay. When none does, the repo's
text wins. Each app value that gives way, there or to a repo change of the same key, is printed and filed once to
the agent ledger with its file, key and both values, so a lead brings it to Tyler.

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
import socket
import subprocess
import sys
import tempfile
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, cast

import threeway
from settings_text import MISSING, KeyPath, parse_jsonc, patch_json, patch_toml

if TYPE_CHECKING:
    from collections.abc import Callable

# The launch agent runs this from the snapshot of dotfiles' last commit, while the settings it carries are the working
# tree's, which a session edits.
DOTFILES = Path.home() / "Code" / "dotfiles"
HOME = Path.home()
LOCK = threeway.BASE_DIR / "app-settings.lock"
GIVEN_UP = threeway.BASE_DIR / "app-settings-given-up.json"


@dataclass(frozen=True)
class Copy:
    name: str
    repo: Path
    live: Path
    parse: Callable[[str], object]
    patch: Callable[[str, dict[KeyPath, object]], str | None]


KEYBINDINGS = Copy(
    "chatgpt-keybindings",
    DOTFILES / ".codex/keybindings.json",
    HOME / ".codex/keybindings.json",
    json.loads,
    patch_json,
)

COPIES = (
    KEYBINDINGS,
    Copy(
        "claude-settings",
        DOTFILES / ".claude/settings.json",
        HOME / ".claude/settings.json",
        json.loads,
        patch_json,
    ),
    Copy(
        "zed-settings",
        DOTFILES / ".config/zed/settings.json",
        HOME / ".config/zed/settings.json",
        parse_jsonc,
        patch_json,
    ),
    Copy(
        "antigravity-settings",
        DOTFILES / ".gemini/antigravity-cli/settings.json",
        HOME / ".gemini/antigravity-cli/settings.json",
        json.loads,
        patch_json,
    ),
    Copy(
        "grok-config",
        DOTFILES / ".grok/config.toml",
        HOME / ".grok/config.toml",
        tomllib.loads,
        patch_toml,
    ),
    Copy(
        "muse-settings",
        DOTFILES / ".config/muse/settings.json",
        HOME / ".config/muse/settings.json",
        json.loads,
        patch_json,
    ),
)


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
    return (
        "missing"
        if value is MISSING
        else json.dumps(value, sort_keys=True, default=str)
    )


def same(first: object, second: object) -> bool:
    return canonical(first) == canonical(second)


def shown(value: object) -> str:
    return "no value" if value is MISSING else canonical(value)


def path_key(path: KeyPath) -> str:
    return json.dumps(list(path))


def key_path(key: str) -> KeyPath:
    return tuple(str(part) for part in cast("list[object]", json.loads(key)))


def recorded(values: dict[KeyPath, object]) -> dict[str, str]:
    return {path_key(path): canonical(value) for path, value in values.items()}


@dataclass(frozen=True)
class Agreed:
    """What the sync last left on each side: the repo's text as it last read it, which the live copy holds too apart
    from the apps' changes, and each side's values. The live side's values leave out an app's change no run has
    carried to the repo yet, so it still counts as the app's."""

    text: str
    live: dict[str, str]
    repo: dict[str, str]


def load_agreed(copy: Copy) -> Agreed | None:
    try:
        loaded = cast(
            "dict[str, object]", json.loads(threeway.base_path(copy.name).read_text())
        )
    except OSError, ValueError:
        return None
    text, live, repo = loaded.get("text"), loaded.get("live"), loaded.get("repo")
    if (
        not isinstance(text, str)
        or not isinstance(live, dict)
        or not isinstance(repo, dict)
    ):
        return None
    return Agreed(text, cast("dict[str, str]", live), cast("dict[str, str]", repo))


def save_agreed(copy: Copy, agreed: Agreed) -> None:
    path = threeway.base_path(copy.name)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(
            {"text": agreed.text, "live": agreed.live, "repo": agreed.repo},
            sort_keys=True,
        )
    )


def moved(value: object, side: dict[str, str], path: KeyPath) -> bool:
    return canonical(value) != side.get(path_key(path), canonical(MISSING))


@dataclass(frozen=True)
class Merged:
    values: dict[KeyPath, object]
    given_up: list[str]
    app_kept: set[KeyPath]


def given_way(path: KeyPath, app: object, session: object) -> str:
    return f"{'.'.join(path)}: the app's {shown(app)} gave way to the repo's {shown(session)}"


def merge(
    agreed: Agreed, live: dict[KeyPath, object], repo: dict[KeyPath, object]
) -> Merged:
    """Each setting takes the app's value when only the app changed it, and the repo's otherwise."""
    values: dict[KeyPath, object] = {}
    given_up: list[str] = []
    app_kept: set[KeyPath] = set()
    agreed_paths = {key_path(key) for key in (*agreed.live, *agreed.repo)}
    for path in sorted(set(live) | set(repo) | agreed_paths):
        app, session = live.get(path, MISSING), repo.get(path, MISSING)
        app_moved, session_moved = (
            moved(app, agreed.live, path),
            moved(session, agreed.repo, path),
        )
        chosen = app if app_moved and not session_moved else session
        if app_moved and session_moved and not same(app, session):
            given_up.append(given_way(path, app, session))
        if app_moved and same(chosen, app):
            app_kept.add(path)
        if chosen is not MISSING:
            values[path] = chosen
    return Merged(values, given_up, app_kept)


def merged_as_text(base_text: str, live_text: str, repo_text: str) -> str | None:
    with tempfile.TemporaryDirectory() as folder:
        files = [Path(folder) / side for side in ("repo", "base", "live")]
        for file, text in zip(files, (repo_text, base_text, live_text), strict=True):
            file.write_text(text)
        result = subprocess.run(
            ["git", "merge-file", "-p", *map(str, files)],
            capture_output=True,
            text=True,
            check=False,
        )
    return result.stdout if result.returncode == 0 else None


def parses_to(copy: Copy, text: str, values: dict[KeyPath, object]) -> bool:
    try:
        found = leaves(copy.parse(text))
    except ValueError, IndexError:
        return False
    return found.keys() == values.keys() and all(
        same(found[path], values[path]) for path in values
    )


@dataclass(frozen=True)
class Settled:
    text: str
    given_up: list[str]
    app_kept: set[KeyPath]


def settled(
    copy: Copy,
    agreed: Agreed,
    texts: tuple[str, str],
    sides: tuple[dict[KeyPath, object], dict[KeyPath, object]],
) -> Settled:
    """The text both files take, each value of the app's it gives up, and each app change it keeps."""
    live_text, repo_text = texts
    if threeway.takes_only():
        return Settled(repo_text, [], set())
    live, repo = sides
    merged = merge(agreed, live, repo)
    app_changes = {path: live.get(path, MISSING) for path in merged.app_kept}
    candidates = (
        lambda: repo_text,
        lambda: live_text,
        lambda: merged_as_text(agreed.text, live_text, repo_text),
        lambda: copy.patch(repo_text, app_changes),
    )
    for candidate in candidates:
        text = candidate()
        if text is not None and parses_to(copy, text, merged.values):
            return Settled(text, merged.given_up, merged.app_kept)
    lost = [
        path
        for path in sorted(merged.app_kept)
        if not same(live.get(path, MISSING), repo.get(path, MISSING))
    ]
    return Settled(
        repo_text,
        merged.given_up
        + [
            given_way(path, live.get(path, MISSING), repo.get(path, MISSING))
            for path in lost
        ],
        set(),
    )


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


def alike(text: str, values: dict[KeyPath, object]) -> Agreed:
    return Agreed(text, recorded(values), recorded(values))


def live_record(
    agreed: Agreed, final: dict[KeyPath, object], app_kept: set[KeyPath]
) -> dict[str, str]:
    """The live copy's values as the sync left them, keeping the record from before each app change it kept, so the
    change still counts as the app's until a run carries it to the repo."""
    record = recorded(
        {path: value for path, value in final.items() if path not in app_kept}
    )
    return record | {
        key: value for key, value in agreed.live.items() if key_path(key) in app_kept
    }


@dataclass(frozen=True)
class Read:
    repo_text: str
    live_text: str | None
    repo: dict[KeyPath, object]
    live: dict[KeyPath, object]


def read_both(copy: Copy) -> Read | None:
    """Both files and their values, or None, saying why, when the repo's is missing or either does not parse."""
    if not copy.repo.exists():
        print(f"{copy.name}: {copy.repo} is missing, so its live copy is left as it is")
        return None
    repo_text = copy.repo.read_text()
    read = live_text(copy)
    try:
        repo = leaves(copy.parse(repo_text))
        live = repo if read is None else leaves(copy.parse(read))
    except (ValueError, IndexError) as error:
        print(
            f"{copy.name}: left both files as they are, since one does not parse ({error}); the next run tries again"
        )
        return None
    return Read(repo_text, read, repo, live)


def file_to_ledger(copy: Copy, given_up: list[str]) -> bool:
    host = socket.gethostname().split(".")[0]
    summary = f"{copy.name} on {host}: {len(given_up)} setting(s) changed in the app gave way to the repo's"
    evidence = "\n".join(given_up) + (
        f"\n\nThe app's copy is {copy.live} and the repo's is {copy.repo}. Ask Tyler which value he wants, then set"
        " it in the repo's copy, which reaches the app within seconds."
    )
    command = [
        str(DOTFILES / "scripts/bin/agent-ledger"),
        "feedback",
        "--as",
        "app settings sync",
        "--project",
        "dotfiles",
    ]
    result = subprocess.run(
        [*command, "--fit-summary", "--evidence", evidence, summary],
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        print(f"{copy.name}: agent-ledger: {result.stderr.strip()}", file=sys.stderr)
    return result.returncode == 0


def report_given_up(copy: Copy, given_up: list[str]) -> None:
    """Prints each app value that gave way, and files the ones not filed before to the agent ledger."""
    for line in given_up:
        print(f"{copy.name}: {line}")
    reported: list[str] = []
    if GIVEN_UP.exists():
        reported = cast("list[str]", json.loads(GIVEN_UP.read_text()))
    new = [line for line in given_up if f"{copy.name}: {line}" not in reported]
    if len(new) > 0 and file_to_ledger(copy, new):
        GIVEN_UP.parent.mkdir(parents=True, exist_ok=True)
        GIVEN_UP.write_text(
            json.dumps([*reported, *(f"{copy.name}: {line}" for line in new)], indent=2)
        )


def publish_first_bindings(copy: Copy, *, live_only: bool) -> None:
    if live_only or threeway.takes_only() or load_agreed(copy) is not None:
        return
    text = live_text(copy)
    if text is None:
        return
    try:
        bindings: object = json.loads(text)
    except ValueError:
        return
    if not isinstance(bindings, list):
        return
    copy.repo.parent.mkdir(parents=True, exist_ok=True)
    with copy.repo.open("x") as output:
        output.write(text)
    threeway.record_written(copy.repo)


def carry(copy: Copy, *, live_only: bool) -> None:
    if copy == KEYBINDINGS and not copy.repo.exists():
        publish_first_bindings(copy, live_only=live_only)
        return
    both = read_both(copy)
    if both is None:
        return
    read, repo_text, repo = both.live_text, both.repo_text, both.repo
    agreed = load_agreed(copy)
    if read is None and not replace_live(copy, repo_text, read):
        print(
            f"{copy.name}: its app wrote {copy.live} during the switch to a copy, so the next run merges it"
        )
        return
    if read is None or read == repo_text:
        if agreed != alike(repo_text, repo):
            save_agreed(copy, alike(repo_text, repo))
        return
    if agreed is None:
        agreed = Agreed(repo_text, recorded(both.live), recorded(repo))
    result = settled(copy, agreed, (read, repo_text), (both.live, repo))
    report_given_up(copy, result.given_up)
    if result.text != read and not replace_live(copy, result.text, read):
        print(
            f"{copy.name}: its app wrote {copy.live} during the merge, so the next run merges it"
        )
        return
    final = leaves(copy.parse(result.text))
    if live_only:
        save_agreed(
            copy,
            Agreed(
                repo_text, live_record(agreed, final, result.app_kept), recorded(repo)
            ),
        )
        return
    if result.text != repo_text:
        copy.repo.write_text(result.text)
        threeway.record_written(copy.repo)
    save_agreed(copy, alike(result.text, final))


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
