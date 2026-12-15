#!/usr/bin/python3
# Apple's stable python3 on purpose — see sync-macos-defaults.py shebang note.
"""Bidirectional sync of browser-wide Chromium settings that no other sync carries.

Memory Saver, its savings level, Energy Saver, and hardware acceleration are
browser-wide, so Brave and Chrome keep them in `Local State` instead of the
profile. Brave Sync only moves profile data and sync-macos-defaults.py only
moves `defaults` domains, so a change made in the settings UI stayed on one
machine. This script tracks the whitelist of `Local State` paths in
scripts/setup/browser-local-state.conf in one JSON file per browser under
scripts/setup/browser-local-state/, merged per key both ways the same way as
sync-macos-defaults.py (see threeway.py).

A running browser holds `Local State` in memory and rewrites the whole file
from memory, so an edit made while it runs is lost. Repo values are applied
only while the browser is closed; while it runs, the base is left untouched
so the next run tries again. To apply a pulled change now, quit the
browser, run `sync-dotfiles`, and reopen it.

Called by sync-dotfiles.sh (LaunchAgent: at login and daily).
  --seed  record this Mac's settings and the repo's as they stand as the base,
          changing neither, so only changes made after it carry
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

import threeway

SCRIPT_DIR = Path(__file__).absolute().parent

REPO_ROOT = SCRIPT_DIR.parent.parent
SETUP_DIR = REPO_ROOT / "scripts" / "setup"
STATE_DIR = SETUP_DIR / "browser-local-state"
TRACKED_PATHS_FILE = SETUP_DIR / "browser-local-state.conf"

APP_SUPPORT = Path("~/Library/Application Support").expanduser()


@dataclass(frozen=True)
class Browser:
    local_state: Path
    process: str


BROWSERS = {
    "brave": Browser(
        local_state=APP_SUPPORT / "BraveSoftware" / "Brave-Browser" / "Local State",
        process="Brave Browser",
    ),
    "chrome": Browser(
        local_state=APP_SUPPORT / "Google" / "Chrome" / "Local State",
        process="Google Chrome",
    ),
}


def read_tracked_paths() -> list[str]:
    stripped = (line.strip() for line in TRACKED_PATHS_FILE.read_text().splitlines())
    return [line for line in stripped if line != "" and not line.startswith("#")]


def get_path(tree: threeway.JSONObject, dotted: str) -> threeway.JSONValue:
    node: threeway.JSONValue = tree
    for part in dotted.split("."):
        if not isinstance(node, dict) or part not in node:
            return None
        node = node[part]
    return node


def set_path(tree: threeway.JSONObject, dotted: str, value: threeway.JSONValue) -> None:
    *parents, leaf = dotted.split(".")
    node = tree
    for part in parents:
        child = node.get(part)
        if not isinstance(child, dict):
            child = {}
            node[part] = child
        node = child
    node[leaf] = value


def delete_path(tree: threeway.JSONObject, dotted: str) -> None:
    *parents, leaf = dotted.split(".")
    node = tree
    for part in parents:
        child = node.get(part)
        if not isinstance(child, dict):
            return
        node = child
    node.pop(leaf, None)


def write_local_state(path: Path, tree: threeway.JSONObject) -> None:
    with tempfile.NamedTemporaryFile("w", dir=path.parent, delete=False) as tmp:
        json.dump(tree, tmp, separators=(",", ":"))
        tmp_path = Path(tmp.name)
    tmp_path.replace(path)


def export_entries(tree: threeway.JSONObject) -> threeway.JSONObject:
    entries: threeway.JSONObject = {}
    for dotted in read_tracked_paths():
        value = get_path(tree, dotted)
        if value is not None:
            entries[dotted] = value
    return entries


def repo_path(browser: str) -> Path:
    return STATE_DIR / f"{browser}.json"


def write_repo(browser: str, entries: threeway.JSONObject) -> None:
    threeway.write_json(repo_path(browser), entries, sort_keys=True)


def browser_running(process_name: str) -> bool:
    return subprocess.run(["pgrep", "-xq", process_name], check=False).returncode == 0


def apply_entries(
    browser: str, config: Browser, updates: threeway.JSONObject, removals: list[str]
) -> bool:
    if browser_running(config.process):
        print(
            f"\N{INFORMATION SOURCE}\N{VARIATION SELECTOR-16}  {browser}: repo settings differ but {config.process} is running; "
            "quit it and run sync-dotfiles to apply"
        )
        return False
    tree = threeway.read_json_object(config.local_state)
    if tree is None:
        print(f"{browser}: {config.local_state} is not a JSON object; leaving it alone")
        return False
    for dotted, value in updates.items():
        set_path(tree, dotted, value)
    for dotted in removals:
        delete_path(tree, dotted)
    write_local_state(config.local_state, tree)
    threeway.log_applied("browser-local-state", browser, updates, removals)
    print(f"✅ {browser}: applied {', '.join(sorted([*updates, *removals]))}")
    return True


class Options(argparse.Namespace):
    seed: bool = False


parser = argparse.ArgumentParser()
parser.add_argument("--seed", action="store_true")
options = parser.parse_args(namespace=Options())
refused: list[str] = []

for browser, config in BROWSERS.items():
    try:
        tree = threeway.read_json_object(config.local_state)
    except PermissionError as error:
        refused.append(
            f"{browser}: macOS refused to let this process read {config.local_state} ({error.strerror})"
        )
        continue
    if tree is None:
        continue
    repo_entries = threeway.read_json_object(repo_path(browser))
    repo: threeway.JSONObject = {} if repo_entries is None else repo_entries
    local_entries = export_entries(tree)
    base_name = f"browser-local-state/{browser}"
    if options.seed:
        threeway.save_base(base_name, threeway.Sides(local_entries, repo))
        continue

    targets = threeway.merge(threeway.load_base(base_name), local_entries, repo)
    updates, removals = threeway.changes(local_entries, targets.live)
    if (len(updates) > 0 or len(removals) > 0) and not apply_entries(
        browser, config, updates, removals
    ):
        continue
    if targets.repo != repo and (repo_entries is not None or len(targets.repo) > 0):
        write_repo(browser, targets.repo)
    threeway.save_base(base_name, targets)

if len(refused) > 0:
    print(
        "Browser settings this run could not read; the next run tries again:",
        file=sys.stderr,
    )
    for line in refused:
        print(f"  {line}", file=sys.stderr)
    sys.exit(1)
