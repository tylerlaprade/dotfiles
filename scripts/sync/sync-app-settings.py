#!/opt/homebrew/bin/python3
from __future__ import annotations

import fcntl
import json
import socket
import subprocess
import sys
import tempfile
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, cast

import antigravity_rules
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
    if not isinstance(value, dict):
        return {path: value}
    found: dict[KeyPath, object] = {}
    for key, child in cast("dict[str, object]", value).items():
        found |= leaves(child, (*path, key))
    return found


def canonical(value: object) -> str:
    return (
        "missing"
        if value is MISSING
        else json.dumps(value, sort_keys=True, default=str)
    )


def path_key(path: KeyPath) -> str:
    return json.dumps(list(path))


def key_path(key: str) -> KeyPath:
    return tuple(str(part) for part in cast("list[object]", json.loads(key)))


def recorded(values: dict[KeyPath, object]) -> dict[str, str]:
    return {path_key(path): canonical(value) for path, value in values.items()}


@dataclass(frozen=True)
class Agreed:
    text: str
    live: dict[str, str]
    repo: dict[str, str]


def local_notice(copy: Copy, path: KeyPath) -> bool:
    return (
        copy.name == "muse-settings"
        and path[:-1] == ("tui",)
        and path[-1].endswith("_shown")
    )


def settings(copy: Copy, text: str) -> dict[KeyPath, object]:
    value = copy.parse(text)
    if copy != KEYBINDINGS:
        if not isinstance(value, dict):
            raise TypeError
        return {
            k: v
            for k, v in leaves(cast("dict[str, object]", value)).items()
            if not local_notice(copy, k)
        }
    if not isinstance(value, list):
        raise TypeError
    bindings: dict[KeyPath, object] = {}
    for item in cast("list[object]", value):
        if not isinstance(item, dict):
            raise TypeError
        command = cast("dict[str, object]", item).get("command")
        if not isinstance(command, str) or command == "" or (command,) in bindings:
            raise TypeError
        bindings[command,] = cast("dict[str, object]", item)
    return bindings


def base_record(copy: Copy, side: dict[str, str]) -> dict[str, str]:
    root = side.get(path_key(()))
    if copy == KEYBINDINGS and root is not None:
        return recorded(settings(copy, root))
    return {
        key: value
        for key, value in side.items()
        if value != "{}" and not local_notice(copy, key_path(key))
    }


def load_agreed(copy: Copy) -> Agreed | None:
    try:
        loaded = cast(
            "dict[str, object]", json.loads(threeway.base_path(copy.name).read_text())
        )
    except FileNotFoundError:
        return None
    if not isinstance(loaded, dict):
        raise TypeError
    text, live, repo = loaded.get("text"), loaded.get("live"), loaded.get("repo")
    if (
        not isinstance(text, str)
        or not isinstance(live, dict)
        or not isinstance(repo, dict)
    ):
        raise TypeError
    return Agreed(
        text,
        base_record(copy, cast("dict[str, str]", live)),
        base_record(copy, cast("dict[str, str]", repo)),
    )


def save_agreed(copy: Copy, agreed: Agreed) -> None:
    path = threeway.base_path(copy.name)
    path.parent.mkdir(parents=True, exist_ok=True)
    threeway.write_json(
        path,
        {"text": agreed.text, "live": agreed.live, "repo": agreed.repo},
        sort_keys=True,
    )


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


def live_text(copy: Copy) -> str | None:
    data = threeway.contents(copy.live)
    return None if data is None else data.decode()


def replace_live(copy: Copy, text: str, read: str | None) -> bool:
    """Replaces the live copy whole, unless its app wrote it since it was read."""
    if live_text(copy) != read:
        return False
    copy.live.parent.mkdir(parents=True, exist_ok=True)
    threeway.replace_file(
        copy.live, None if read is None else read.encode(), text.encode()
    )
    threeway.log_applied(copy.name, str(copy.live), {"text": "merged with the repo's"})
    return True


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
    try:
        repo_text = copy.repo.read_bytes().decode()
        read = live_text(copy)
        repo = settings(copy, repo_text)
        live = repo if read is None else settings(copy, read)
    except TypeError, ValueError, IndexError:
        print(f"{copy.name}: left both files as they are, since one does not parse")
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
        print(f"{copy.name}: agent-ledger failed", file=sys.stderr)
    return result.returncode == 0


def report_given_up(copy: Copy, given_up: list[str]) -> None:
    for line in given_up:
        print(f"{copy.name}: {line}")
    reported: list[str] = []
    if GIVEN_UP.exists():
        reported = cast("list[str]", json.loads(GIVEN_UP.read_text()))
    new = [line for line in given_up if f"{copy.name}: {line}" not in reported]
    if len(new) > 0 and file_to_ledger(copy, new):
        GIVEN_UP.parent.mkdir(parents=True, exist_ok=True)
        threeway.write_json(
            GIVEN_UP, [*reported, *(f"{copy.name}: {line}" for line in new)]
        )


def publish_first_bindings(copy: Copy, *, live_only: bool) -> None:
    if live_only or threeway.takes_only() or load_agreed(copy) is not None:
        return
    text = live_text(copy)
    if text is None:
        return
    try:
        bindings = settings(copy, text)
    except TypeError, ValueError:
        return
    copy.repo.parent.mkdir(parents=True, exist_ok=True)
    if live_text(copy) != text:
        return
    threeway.replace_file(copy.repo, None, text.encode())
    threeway.record_written(copy.repo)
    if copy.repo.read_bytes() != text.encode() or live_text(copy) != text:
        raise ValueError
    record = recorded(bindings)
    save_agreed(copy, Agreed(text, record, record))


def rendered(
    copy: Copy, both: Read, agreed: Agreed | None, target: dict[str, str], *, live: bool
) -> str | None:
    read = both.repo_text if both.live_text is None else both.live_text
    if live and both.live_text is None and copy.name == "muse-settings":
        return copy.patch(
            read,
            {
                path: MISSING
                for path in leaves(copy.parse(read))
                if local_notice(copy, path)
            },
        )
    text, current, source = (
        (read, both.live, both.repo) if live else (both.repo_text, both.repo, both.live)
    )
    updates, removals = threeway.changes(recorded(current), target)
    if len(updates) == 0 and len(removals) == 0:
        return text
    if copy == KEYBINDINGS:
        if recorded(source) == target:
            return both.repo_text if live else read
        bindings = [threeway.parse_json(value) for value in target.values()]
        return json.dumps(bindings, indent=2 if "\n" in text.rstrip() else None) + (
            "\n" if text.endswith("\n") else ""
        )
    changes = {key_path(key): source[key_path(key)] for key in updates}
    changes.update(dict.fromkeys(map(key_path, removals), MISSING))
    candidate = copy.patch(text, changes)
    if candidate is None and agreed is not None and copy.name != "muse-settings":
        candidate = merged_as_text(agreed.text, read, both.repo_text)
    if candidate is not None and recorded(settings(copy, candidate)) == target:
        return candidate
    return None


def apply_changes(copy: Copy, both: Read, live: str, repo: str) -> None:
    if (
        copy.repo.read_bytes() != both.repo_text.encode()
        or live_text(copy) != both.live_text
    ):
        raise ValueError
    if live != both.live_text and not replace_live(copy, live, both.live_text):
        raise ValueError
    if repo != both.repo_text:
        threeway.replace_file(copy.repo, both.repo_text.encode(), repo.encode())
        threeway.record_written(copy.repo)
    if live_text(copy) != live or copy.repo.read_bytes() != repo.encode():
        raise ValueError


def carry(copy: Copy, *, live_only: bool) -> None:
    if copy.live.is_symlink() or copy.repo.is_symlink():
        print(f"{copy.name}: leaving linked settings untouched")
        return
    if copy == KEYBINDINGS and not copy.repo.exists():
        publish_first_bindings(copy, live_only=live_only)
        return
    both = read_both(copy)
    if both is None:
        return
    agreed = load_agreed(copy)
    base = None if agreed is None else threeway.Sides(agreed.live, agreed.repo)
    local, shared = recorded(both.live), recorded(both.repo)
    merged = threeway.merge(
        base, local, shared, can_remove=both.live_text is not None, repo_wins=True
    )
    live = rendered(copy, both, agreed, merged.live, live=True)
    repo = (
        both.repo_text
        if live_only
        else rendered(copy, both, agreed, merged.repo, live=False)
    )
    if live is None or repo is None:
        print(
            f"{copy.name}: cannot preserve both files in this format, leaving them unchanged"
        )
        return
    apply_changes(copy, both, live, repo)
    record = merged.live
    if live_only:
        updates, removals = threeway.changes(shared, merged.repo)
        record = threeway.settled(
            {} if agreed is None else agreed.live, record, [*updates, *removals]
        )
    updated = Agreed(repo, record, shared if live_only else merged.repo)
    if updated != agreed:
        save_agreed(copy, updated)
    if agreed is not None and not threeway.takes_only():
        given_up = [
            "A binding changed on both sides"
            if copy == KEYBINDINGS
            else f"{'.'.join(key_path(key))}: the repo's change won"
            for key in sorted(local.keys() & shared.keys())
            if local[key] != agreed.live.get(key) and local[key] != merged.live.get(key)
        ]
        if len(given_up) > 0:
            report_given_up(copy, given_up)


def main() -> None:
    live_only = sys.argv[1:] == ["--live-only"]
    if not live_only and len(sys.argv) > 1:
        sys.exit(f"Usage: {Path(sys.argv[0]).name} [--live-only]")
    LOCK.parent.mkdir(parents=True, exist_ok=True)
    with LOCK.open("w") as lock:
        fcntl.lockf(lock, fcntl.LOCK_EX)
        failed = False
        for copy in COPIES:
            try:
                if copy.name == "antigravity-settings" and copy.repo.is_file():
                    antigravity_rules.sync(copy.repo.parents[2], copy.live.parents[2])
                carry(copy, live_only=live_only)
            except OSError, TypeError, ValueError, IndexError:
                print(
                    f"{copy.name}: could not safely sync settings, retrying next run",
                    file=sys.stderr,
                )
                failed = True
        if failed:
            sys.exit(1)


if __name__ == "__main__":
    main()
