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

The agent Mac follows: it takes every value the repo carries and never writes
the repo, so two working copies cannot drift or conflict, and keeps the keys
only it has. A change made on the agent Mac, whether by Tyler, an app, an agent
or a macOS update, cannot be told from the others, so the next run puts it back
and report_put_back() files it to the agent ledger once: one Tyler made on
purpose is then made on the personal Mac, which carries it to both.
"""

# Python 3.9 syntax on purpose: the syncs that need macOS Automation and App Data grants
# import this module under Apple's /usr/bin/python3.
from __future__ import annotations

import json
import os
import subprocess
import sys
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
AGENT_LEDGER = Path(__file__).resolve().parents[1] / "bin" / "agent-ledger"
PUT_BACK_REPORTED = BASE_DIR / "put-back-reported.json"
SHOWN_LENGTH = 80
put_back_lines: list[str] = []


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
) -> dict[str, Value]:
    if base is None:
        return dict(local)
    merged: dict[str, Value] = {}
    for key in sorted(set(base) | set(local) | set(repo)):
        repo_moved = not same(local, repo, key) and same(local, base, key)
        source = repo if repo_moved and (key in repo or repo_can_delete) else local
        if key in source:
            merged[key] = source[key]
    return merged


def follow(
    base: Mapping[str, Value],
    local: Mapping[str, Value],
    repo: Mapping[str, Value],
    *,
    repo_can_delete: bool = True,
) -> dict[str, Value]:
    """The agent Mac's merge: the repo's value for every key it carries, and the keys only this Mac has, less any the
    repo dropped since this Mac last took it when the repo may delete."""
    kept = {key: value for key, value in local.items() if key not in repo and not (repo_can_delete and key in base)}
    return dict(sorted({**kept, **repo}.items()))


def put_back(base: Mapping[str, Value], local: Mapping[str, Value], repo: Mapping[str, Value]) -> list[str]:
    """The keys this Mac changed since it last took the repo's values, which follow() puts back."""
    return [key for key in sorted(repo) if key in base and not same(local, base, key) and not same(local, repo, key)]


def shown(value: object) -> str:
    text = json.dumps(value, sort_keys=True)
    return text if len(text) <= SHOWN_LENGTH else text[: SHOWN_LENGTH - 3] + "..."


def reconcile(
    base: Mapping[str, Value] | None,
    local: Mapping[str, Value],
    repo: Mapping[str, Value],
    *,
    repo_can_delete: bool = True,
    report_as: str | None = None,
) -> dict[str, Value]:
    """The merge for this Mac's role, as the module docstring describes it. On the agent Mac, each of its own changes
    this puts back is noted under report_as for report_put_back()."""
    if owns_settings():
        return merge_unbased(local, repo) if base is None else merge(base, local, repo, repo_can_delete=repo_can_delete)
    agreed: Mapping[str, Value] = {} if base is None else base
    if report_as is not None:
        put_back_lines.extend(
            f"{report_as} {key}: this Mac had {shown(local[key]) if key in local else 'nothing'}, put back to {shown(repo[key])}"
            for key in put_back(agreed, local, repo)
        )
    return follow(agreed, local, repo, repo_can_delete=repo_can_delete)


def report_put_back() -> None:
    """Files the agent Mac's own changes this run put back to the agent ledger, once each."""
    if len(put_back_lines) == 0:
        return
    reported: set[str] = set()
    if PUT_BACK_REPORTED.exists():
        with PUT_BACK_REPORTED.open() as f:
            loaded = load_json(f)
        reported = {line for line in loaded if isinstance(line, str)} if isinstance(loaded, list) else set()
    new = [line for line in put_back_lines if line not in reported]
    if len(new) == 0:
        return
    host = subprocess.run(["scutil", "--get", "LocalHostName"], capture_output=True, text=True, check=False).stdout.strip()
    evidence = "\n".join(new) + (
        "\n\nEach was changed on this Mac since it last took the personal Mac's settings, by Tyler, an app, an agent or a"
        " macOS update. If Tyler made one on purpose, make the same change on the personal Mac, and its sync carries it"
        " to both."
    )
    summary = f"The settings sync on {host} put back {len(new)} changes made there"
    command = [str(AGENT_LEDGER), "feedback", "--as", "settings sync", "--project", "dotfiles", "--fit-summary", "--evidence", evidence, summary]
    result = subprocess.run(command, capture_output=True, text=True, check=False)
    if result.returncode != 0:
        print(f"settings sync: agent-ledger: {result.stderr.strip()}", file=sys.stderr)
        return
    PUT_BACK_REPORTED.parent.mkdir(parents=True, exist_ok=True)
    write_json(PUT_BACK_REPORTED, sorted(reported | set(new)))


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
