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
import plistlib
import stat
import subprocess
import tempfile
import time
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


ABSENT = object()


def backup_setting(
    kind: str, target: str, key: str, before: object, after: object
) -> None:
    record: dict[str, object] = {
        "kind": kind,
        "target": target,
        "key": key,
        "present": before is not ABSENT,
        "after": after,
    }
    if before is not ABSENT:
        record["before"] = before
    directory = BASE_DIR / "undo"
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    if directory.is_symlink() or directory.stat().st_mode & 0o077 != 0:
        raise PermissionError("Settings undo folder must be private")
    data = plistlib.dumps(record, fmt=plistlib.FMT_BINARY)
    with tempfile.NamedTemporaryFile(
        dir=directory, prefix=f"{time.time_ns()}-", suffix=".plist", delete=False
    ) as output:
        output.write(data)
        output.flush()
        os.fsync(output.fileno())


def contents(path: Path) -> bytes | None:
    try:
        return path.read_bytes()
    except FileNotFoundError:
        return None


def backup_file(path: Path, after: bytes | None) -> None:
    if path.is_symlink():
        raise ValueError(f"Refusing to replace a settings link: {path}")
    code = Path.home() / "Code"
    if any(
        folder in path.absolute().parents
        for folder in (BASE_DIR, code / "dotfiles", code / "dotfiles-private")
    ):
        return
    before = contents(path)
    if before != after:
        mode = stat.S_IMODE(path.stat().st_mode) if before is not None else 0o600
        backup_setting(
            "file",
            str(path.absolute()),
            str(mode),
            before if before is not None else ABSENT,
            after,
        )


def replace_file(
    path: Path, before: bytes | None, after: bytes | None, mode: int = 0o600
) -> None:
    if before == after:
        return
    if contents(path) != before:
        raise ValueError(f"Settings changed before write: {path}")
    backup_file(path, after)
    if after is None:
        if contents(path) != before:
            raise ValueError(f"Settings changed before undo: {path}")
        path.unlink()
        return
    with tempfile.TemporaryDirectory(dir=path.parent) as folder:
        stage = Path(folder) / "settings"
        with stage.open("wb") as output:
            output.write(after)
            os.fchmod(
                output.fileno(),
                stat.S_IMODE(path.stat().st_mode) if before is not None else mode,
            )
            output.flush()
            os.fsync(output.fileno())
        if contents(path) != before or path.is_symlink():
            raise ValueError(f"Settings changed during write: {path}")
        stage.replace(path)


def write_json(path: Path, value: object, *, sort_keys: bool = False) -> None:
    data = (json.dumps(value, indent=2, sort_keys=sort_keys) + "\n").encode()
    replace_file(path, contents(path), data)
    record_written(path)


def strings(values: Mapping[str, JSONValue]) -> dict[str, str]:
    return {key: value for key, value in values.items() if isinstance(value, str)}


def base_path(name: str) -> Path:
    return BASE_DIR / f"{name}.json"


def load_base(name: str) -> Sides[JSONValue] | None:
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
    return None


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


def removals(
    previous: Mapping[str, Value],
    current: Mapping[str, Value],
    peer: Mapping[str, Value],
) -> set[str]:
    gone = previous.keys() - current.keys()
    if len(gone) * 2 > len(previous):
        return set()
    return {key for key in gone if same(previous, peer, key)}


def merge(
    base: Sides[Value] | None,
    local: Mapping[str, Value],
    repo: Mapping[str, Value],
    *,
    can_remove: bool = True,
    repo_wins: bool = False,
) -> Sides[Value]:
    if takes_only():
        return Sides({**local, **repo}, dict(repo))
    return reconcile(base, local, repo, can_remove=can_remove, repo_wins=repo_wins)


def reconcile(
    base: Sides[Value] | None,
    local: Mapping[str, Value],
    repo: Mapping[str, Value],
    *,
    can_remove: bool = True,
    repo_wins: bool = False,
) -> Sides[Value]:
    agreed: Sides[Value] = Sides({}, {}) if base is None else base
    live, shared = dict(local), dict(repo)
    deleted_here = removals(agreed.live, local, agreed.repo) if can_remove else set()
    deleted_there = removals(agreed.repo, repo, agreed.live) if can_remove else set()
    for key in sorted(local.keys() | repo.keys()):
        here = key in local and not same(local, agreed.live, key)
        there = key in repo and not same(repo, agreed.repo, key)
        if here and not (
            there and (repo_wins or (key not in agreed.live and key not in agreed.repo))
        ):
            shared[key] = local[key]
        elif there:
            live[key] = repo[key]
        elif key in deleted_here:
            shared.pop(key, None)
        elif key in deleted_there:
            live.pop(key, None)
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
