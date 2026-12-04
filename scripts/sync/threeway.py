"""Three-way merge for the bidirectional syncs.

The base is the state both sides agreed on at the last run. A side that moved
away from the base carries a real change; when both moved, the live machine
wins, because a change made here was made on purpose. Modification times play
no part, so a git checkout, stash, or rebase cannot make the repo look newer
than it is.

merge() with no base returns the live side. That is not a fresh machine:
callers use reconcile(), which picks the merge for this Mac's role.

The personal Mac owns the shared settings: its changes go to the repo. With no
base it adopts a repo that already has content and does not export the live
machine over it; an empty repo still takes the live side, so the first export
from the original machine works.

The agent Mac follows: it takes the repo's changes and never writes the repo,
so two working copies cannot drift or conflict. Its base is the repo as it last
saw it, so a setting changed on the agent Mac stays as changed there. A key the
repo carries and its base lacks takes the repo's value, even where the agent
Mac has its own: that value was there before the repo carried the key, so it
was never a change made on the agent Mac. With no base it takes every repo
value and keeps the keys only it has.
"""

# Python 3.9 syntax on purpose: the syncs that need macOS Automation and App Data grants
# import this module under Apple's /usr/bin/python3.
from __future__ import annotations

import json
import os
import subprocess
from datetime import datetime
from functools import cache
from pathlib import Path
from typing import TYPE_CHECKING, TypeVar, Union

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping
    from typing import TextIO

JSONValue = Union[None, bool, int, float, str, list["JSONValue"], dict[str, "JSONValue"]]
JSONObject = dict[str, JSONValue]
Value = TypeVar("Value")

load_json: Callable[[TextIO], JSONValue] = json.load
parse_json: Callable[[str], JSONValue] = json.loads

BASE_DIR = Path("~/.local/state/dotfiles-sync").expanduser()
LOG_PATH = Path("~/Library/Logs/dotfiles-sync.log").expanduser()
MACHINE_ROLE = Path(__file__).resolve().parents[1] / "bin" / "machine-role.sh"


def read_json_object(path: Path) -> JSONObject | None:
    if not path.exists():
        return None
    with path.open() as f:
        loaded = load_json(f)
    return loaded if isinstance(loaded, dict) else None


def record_written(path: Path) -> None:
    """Note a file this sync wrote in the list the daily sync names, which commits the ones that are repo files."""
    written = os.environ.get("DOTFILES_SYNC_WRITTEN")
    if written is None:
        return
    with Path(written).open("a") as f:
        f.write(f"{path.absolute()}\n")


def write_json(path: Path, value: object, *, sort_keys: bool = False) -> None:
    with path.open("w") as f:
        json.dump(value, f, indent=2, sort_keys=sort_keys)
        f.write("\n")
    record_written(path)


def strings(values: Mapping[str, JSONValue]) -> dict[str, str]:
    return {key: value for key, value in values.items() if isinstance(value, str)}


def base_path(name: str) -> Path:
    return BASE_DIR / f"{name}.json"


def load_base(name: str) -> JSONObject | None:
    try:
        return read_json_object(base_path(name))
    except ValueError:
        return None


def save_base(name: str, value: Mapping[str, object]) -> None:
    path = base_path(name)
    path.parent.mkdir(parents=True, exist_ok=True)
    write_json(path, value, sort_keys=True)


@cache
def machine_role() -> str:
    return subprocess.run([str(MACHINE_ROLE)], stdout=subprocess.PIPE, text=True, check=True).stdout.strip()


def owns_settings() -> bool:
    role = machine_role()
    if role == "personal":
        return True
    if role == "agent":
        return False
    raise ValueError(f"unexpected role: {role!r}")


def same(first: Mapping[str, Value], second: Mapping[str, Value], key: str) -> bool:
    if key not in first or key not in second:
        return (key in first) == (key in second)
    return first[key] == second[key]


def merge_unbased(local: Mapping[str, Value], repo: Mapping[str, Value]) -> dict[str, Value]:
    """No recorded base. Adopt the shared repo when it has content."""
    if len(repo) > 0:
        return dict(repo)
    return dict(local)


def merge(
    base: Mapping[str, Value] | None,
    local: Mapping[str, Value],
    repo: Mapping[str, Value],
    *,
    repo_can_delete: bool = True,
    follows: bool = False,
) -> dict[str, Value]:
    if base is None:
        return dict(local)
    merged: dict[str, Value] = {}
    for key in sorted(set(base) | set(local) | set(repo)):
        newly_carried = follows and key in repo and key not in base
        repo_moved = not same(local, repo, key) and (same(local, base, key) or newly_carried)
        source = repo if repo_moved and (key in repo or repo_can_delete) else local
        if key in source:
            merged[key] = source[key]
    return merged


def reconcile(
    base: Mapping[str, Value] | None,
    local: Mapping[str, Value],
    repo: Mapping[str, Value],
    *,
    repo_can_delete: bool = True,
) -> dict[str, Value]:
    """The merge for this Mac's role, as the module docstring describes it."""
    if owns_settings():
        return merge_unbased(local, repo) if base is None else merge(base, local, repo, repo_can_delete=repo_can_delete)
    return merge({} if base is None else base, local, repo, repo_can_delete=repo_can_delete, follows=True)


def changes(local: Mapping[str, Value], merged: Mapping[str, Value]) -> tuple[dict[str, Value], list[str]]:
    """What the live side must take from the merge: (updates, removals)."""
    updates = {key: value for key, value in merged.items() if key not in local or local[key] != value}
    removals = [key for key in local if key not in merged]
    return updates, removals


def log_applied(sync: str, target: str, updates: Mapping[str, object], removals: Iterable[str] = ()) -> None:
    removed = list(removals)
    if len(updates) == 0 and len(removed) == 0:
        return
    LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().astimezone().isoformat(timespec="seconds")
    with LOG_PATH.open("a") as f:
        for key, value in updates.items():
            f.write(f"{stamp} {sync} {target} {key} = {json.dumps(value, sort_keys=True)}\n")
        for key in removed:
            f.write(f"{stamp} {sync} {target} {key} removed\n")
