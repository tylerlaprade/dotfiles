"""Three-way merge for the settings syncs, which carry each setting both ways between the Macs.

At the end of each run a sync records this Mac's settings and the repo's as the run left them: the base. Per key, a
side that moved away from its half of the base carries a change, and the other side takes it. When both sides changed
a key, the newer change wins, and newer means the change a sync saw later. That is this Mac's own: this run is the
first to see it, while the repo's change was seen by the other Mac's sync, which committed and pushed it before this
run pulled. When both Macs' sync commits change one file before either has the other's, the daily sync's pull settles
each key the same way, by the commit whose sync saw its change later (merge-settings.py). Modification times play no
part, so a git checkout, stash, or rebase cannot make the repo look newer than it is.

A key neither side changed stays as each side has it, so a difference that was already there when the base was
recorded, such as a setting only one Mac has, stays as it is until one side changes it. A key the repo has and the
base does not take the repo's value: the other Mac's sync saw that value, while this Mac's was never seen changing,
as when the repo starts carrying a key both Macs already had. With no base at all, a Mac takes every value the repo
has and keeps the settings only it has.

A CI runner, which machines.conf marks with ci after its role, is not one of Tyler's Macs: it takes every value the
repo has and carries none of its own, so the repo never holds a runner's settings.
"""

# Python 3.9 syntax on purpose: the syncs that need macOS Automation and App Data grants
# import this module under Apple's /usr/bin/python3.
from __future__ import annotations

import json
import os
import subprocess
from dataclasses import dataclass
from datetime import datetime
from functools import cache
from pathlib import Path
from typing import TYPE_CHECKING, Generic, TypeVar, Union

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping
    from typing import TextIO

JSONValue = Union[
    None, bool, int, float, str, list["JSONValue"], dict[str, "JSONValue"]
]
JSONObject = dict[str, JSONValue]
Value = TypeVar("Value")

load_json: Callable[[TextIO], JSONValue] = json.load
parse_json: Callable[[str], JSONValue] = json.loads

BASE_DIR = Path("~/.local/state/dotfiles-sync").expanduser()
LOG_PATH = Path("~/Library/Logs/dotfiles-sync.log").expanduser()
MACHINE_ROLE = Path(__file__).resolve().parents[1] / "bin" / "machine-role.sh"


@dataclass(frozen=True)
class Sides(Generic[Value]):
    """This Mac's settings and the repo's."""

    live: dict[str, Value]
    repo: dict[str, Value]

    def landed(self, live: Mapping[str, Value], failed: Iterable[str]) -> Sides[Value]:
        """Both sides less each change that did not land on this Mac, so the next run tries it again."""
        missed = list(failed)
        return Sides(settled(live, self.live, missed), settled(live, self.repo, missed))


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
    Path(written).parent.mkdir(parents=True, exist_ok=True)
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


def load_base(name: str) -> Sides[JSONValue] | None:
    """A base recorded before it held both sides was what this Mac and the repo agreed on, so it stands for both."""
    try:
        loaded = read_json_object(base_path(name))
    except ValueError:
        return None
    if loaded is None:
        return None
    live = loaded.get("live")
    repo = loaded.get("repo")
    if (
        set(loaded) == {"live", "repo"}
        and isinstance(live, dict)
        and isinstance(repo, dict)
    ):
        return Sides(live, repo)
    return Sides(loaded, loaded)


def save_base(name: str, sides: Sides[Value]) -> None:
    path = base_path(name)
    path.parent.mkdir(parents=True, exist_ok=True)
    write_json(path, {"live": sides.live, "repo": sides.repo}, sort_keys=True)


@cache
def machine_role() -> str:
    return subprocess.run(
        [str(MACHINE_ROLE)], stdout=subprocess.PIPE, text=True, check=True
    ).stdout.strip()


def same(first: Mapping[str, Value], second: Mapping[str, Value], key: str) -> bool:
    if key not in first or key not in second:
        return (key in first) == (key in second)
    return first[key] == second[key]


@cache
def takes_only() -> bool:
    return (
        subprocess.run(
            [str(MACHINE_ROLE), "--ci"], capture_output=True, check=False
        ).returncode
        == 0
    )


def merge(
    base: Sides[Value] | None, local: Mapping[str, Value], repo: Mapping[str, Value]
) -> Sides[Value]:
    """What each side holds after the run, as the module docstring describes."""
    if takes_only():
        return Sides({**local, **repo}, dict(repo))
    agreed: Sides[Value] = Sides({}, {}) if base is None else base
    live: dict[str, Value] = {}
    shared: dict[str, Value] = {}
    for key in sorted(set(agreed.live) | set(agreed.repo) | set(local) | set(repo)):
        live_moved = not same(local, agreed.live, key)
        repo_moved = not same(repo, agreed.repo, key)
        if live_moved and (key in agreed.live or key in agreed.repo or key not in repo):
            winner = local
        elif live_moved or repo_moved:
            winner = repo
        else:
            if key in local:
                live[key] = local[key]
            if key in repo:
                shared[key] = repo[key]
            continue
        if key in winner:
            live[key] = winner[key]
            shared[key] = winner[key]
    return Sides(live, shared)


def settled(
    live: Mapping[str, Value], merged: Mapping[str, Value], failed: Iterable[str]
) -> dict[str, Value]:
    """The merge, less each change that did not land, so the next run tries it again."""
    result = dict(merged)
    for key in failed:
        if key in live:
            result[key] = live[key]
        else:
            result.pop(key, None)
    return result


def changes(
    local: Mapping[str, Value], merged: Mapping[str, Value]
) -> tuple[dict[str, Value], list[str]]:
    """What the live side must take from the merge: (updates, removals)."""
    updates = {
        key: value
        for key, value in merged.items()
        if key not in local or local[key] != value
    }
    removals = [key for key in local if key not in merged]
    return updates, removals


def log_applied(
    sync: str, target: str, updates: Mapping[str, object], removals: Iterable[str] = ()
) -> None:
    removed = list(removals)
    if len(updates) == 0 and len(removed) == 0:
        return
    LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().astimezone().isoformat(timespec="seconds")
    with LOG_PATH.open("a") as f:
        for key, value in updates.items():
            f.write(
                f"{stamp} {sync} {target} {key} = {json.dumps(value, sort_keys=True)}\n"
            )
        for key in removed:
            f.write(f"{stamp} {sync} {target} {key} removed\n")
