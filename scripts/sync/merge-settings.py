#!/opt/homebrew/bin/python3
"""Settles a merge whose conflicts are all in the settings files the syncs write, the way the syncs settle a change.

Both Macs commit what their settings syncs write, so when one Mac's sync commit has not been pushed before the other's
arrives, the two can change the same lines. Per key, a change made on one side since the merge base wins; when both
sides changed a key, the side whose newest commit to that file is the later one wins, since the daily sync dates its
commit to when its syncs read the live settings, and so to when it first saw the change (see threeway.py). A file that
is not a JSON object, such as a binary value's plist, is taken whole from that side.

  merge-settings.py REPO   settles and stages every conflicted file, or exits 1, naming a conflicted file that is
                           not a settings file and settling nothing
"""

from __future__ import annotations

import fnmatch
import json
import subprocess
import sys
import tomllib
from pathlib import Path
from typing import TYPE_CHECKING, cast

import threeway
from settings_text import parse_jsonc

if TYPE_CHECKING:
    from collections.abc import Mapping

SETTINGS_FILES = (
    "scripts/setup/macos-defaults/*.json",
    "scripts/setup/macos-plists/*.plist",
    "scripts/setup/browser-local-state/*.json",
    "scripts/setup/codex-settings.json",
    "scripts/setup/default-apps.json",
    "scripts/setup/dock.json",
    "scripts/setup/hex-settings.json",
    "scripts/setup/login-items.json",
    "scripts/setup/night-shift.json",
    ".codex/keybindings.json",
    ".config/graphite/preferences.json",
    ".config/helix/languages.toml",
    "hex/vocabulary.json",
)
LOGIN_ITEMS = "scripts/setup/login-items.json"


def git(repo: Path, *arguments: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *arguments], capture_output=True, text=True, check=True
    ).stdout


def version(repo: Path, stage: int, path: str) -> str | None:
    """The file as the merge base (1), this checkout (2) or the incoming commits (3) have it, or None without it."""
    shown = subprocess.run(
        ["git", "-C", str(repo), "show", f":{stage}:{path}"],
        capture_output=True,
        text=True,
        check=False,
    )
    return shown.stdout if shown.returncode == 0 else None


def newest_commit_time(repo: Path, merge_base: str, side: str, path: str) -> int:
    stamp = git(
        repo, "log", "-1", "--format=%at", f"{merge_base}..{side}", "--", path
    ).strip()
    return int(stamp) if stamp != "" else 0


def keyed(text: str | None, path: str) -> dict[str, threeway.JSONValue] | None:
    """The file's settings by key, or None when it is not one this merges per key."""
    if text is None:
        return {}
    try:
        loaded = threeway.parse_json(text)
    except ValueError:
        return None
    if isinstance(loaded, dict):
        return loaded
    if path == LOGIN_ITEMS and isinstance(loaded, list):
        return {
            path: item
            for item in loaded
            if isinstance(item, dict) and isinstance(path := item.get("path"), str)
        }
    return None


def merge_keys(
    base: Mapping[str, threeway.JSONValue],
    ours: Mapping[str, threeway.JSONValue],
    theirs: Mapping[str, threeway.JSONValue],
    *,
    theirs_newer: bool,
) -> dict[str, threeway.JSONValue]:
    left, right = (ours, theirs) if theirs_newer else (theirs, ours)
    agreed = threeway.Sides(dict(base), dict(base))
    result = threeway.reconcile(agreed, left, right, repo_wins=True)
    return result.live | result.repo


def item_order(item: threeway.JSONValue) -> tuple[str, str]:
    fields = item if isinstance(item, dict) else {}
    name = fields.get("name")
    path = fields.get("path")
    return (
        name.lower() if isinstance(name, str) else "",
        path if isinstance(path, str) else "",
    )


def settled_text(
    path: str,
    base: str | None,
    ours: str | None,
    theirs: str | None,
    *,
    theirs_newer: bool,
) -> str | None:
    """The settled file, or None when the file goes."""
    sides = [keyed(text, path) for text in (base, ours, theirs)]
    if ours is None or theirs is None:
        return theirs if ours is None else ours
    if any(side is None for side in sides):
        return theirs if theirs_newer else ours
    base_keys, our_keys, their_keys = (
        side if side is not None else {} for side in sides
    )
    merged = merge_keys(base_keys, our_keys, their_keys, theirs_newer=theirs_newer)
    value: object = (
        sorted(merged.values(), key=item_order) if path == LOGIN_ITEMS else merged
    )
    return json.dumps(value, indent=2) + "\n"


def linked_setting(repo: Path, path: str) -> bool:
    sources = [Path.home() / path]
    if path.startswith(".config/KeyBindings/"):
        sources.append(Path.home() / "Library/KeyBindings" / Path(path).name)
    return any(
        source.is_symlink() and source.resolve() == (repo / path).resolve()
        for source in sources
    )


def protect_links(repo: Path) -> None:
    incoming = git(
        repo, "diff", "--no-renames", "--name-only", "HEAD...@{upstream}"
    ).splitlines()
    for path in incoming:
        if not path.startswith(".") or not linked_setting(repo, path):
            continue
        target = repo / path
        if target.is_dir():
            continue
        before = threeway.contents(target)
        if before is None:
            continue
        if not git(repo, "ls-tree", "@{upstream}", "--", path).startswith("100"):
            sys.exit(f"Pull would remove linked settings in {path}")
        if git(repo, "diff", "--name-only", "@{upstream}...HEAD", "--", path) != "":
            sys.exit(f"Both Macs edited linked settings in {path}")
        after = subprocess.run(
            ["git", "-C", str(repo), "show", f"@{{upstream}}:{path}"],
            capture_output=True,
            check=True,
        ).stdout
        if after.strip() == b"" and before.strip() != b"":
            sys.exit(f"Pull would empty linked settings in {path}")
        parse = {
            ".json": parse_jsonc,
            ".jsonc": parse_jsonc,
            ".toml": tomllib.loads,
        }.get(target.suffix)
        if parse is not None:
            old = cast("threeway.JSONValue", parse(before.decode()))
            new = cast("threeway.JSONValue", parse(after.decode()))
            if (
                isinstance(old, dict)
                and isinstance(new, dict)
                and old.keys() - new.keys() != threeway.removals(old, new, old)
            ):
                sys.exit(f"Pull would discard linked settings in {path}")


def main() -> None:
    repo = Path(sys.argv[1])
    if sys.argv[2:] == ["--protect-links"]:
        protect_links(repo)
        return
    conflicted = git(repo, "diff", "--name-only", "--diff-filter=U").splitlines()
    others = [
        path
        for path in conflicted
        if not any(fnmatch.fnmatchcase(path, pattern) for pattern in SETTINGS_FILES)
    ]
    if len(others) > 0:
        print(
            f"merge-settings: these conflicted files are not settings files: {', '.join(others)}",
            file=sys.stderr,
        )
        sys.exit(1)
    merge_base = git(repo, "merge-base", "HEAD", "MERGE_HEAD").strip()
    for path in conflicted:
        theirs_newer = newest_commit_time(
            repo, merge_base, "MERGE_HEAD", path
        ) > newest_commit_time(repo, merge_base, "HEAD", path)
        text = settled_text(
            path,
            version(repo, 1, path),
            version(repo, 2, path),
            version(repo, 3, path),
            theirs_newer=theirs_newer,
        )
        if text is None:
            git(repo, "rm", "--quiet", "--", path)
            continue
        threeway.replace_file(
            repo / path, threeway.contents(repo / path), text.encode()
        )
        git(repo, "add", "--", path)


if __name__ == "__main__":
    main()
