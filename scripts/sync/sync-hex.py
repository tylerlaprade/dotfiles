#!/opt/homebrew/bin/python3
"""Bidirectional sync of Hex's settings, through its `hex settings` command.

Merges three ways against the last synced state (see threeway.py): the Mac
that owns the settings writes scripts/setup/hex-settings.json, and the other
Mac follows it. Settings that name this Mac's own hardware stay on it, and so
does any setting that can hold a secret, because the repo is public.
Called by sync-dotfiles.sh.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import threeway

SETTINGS_PATH = Path(__file__).absolute().parents[1] / "setup" / "hex-settings.json"
BASE_NAME = "hex-settings"
MACHINE_KEYS = {"microphone", "screenshots.record_microphone"}
SECRET_RE = re.compile(r"token|secret|passw|credential|api[_-]?key", re.IGNORECASE)


def read_live(hex_command: str) -> threeway.JSONObject | None:
    result = subprocess.run([hex_command, "settings", "list", "--json"], capture_output=True, text=True, check=False)
    if result.returncode != 0:
        return None
    reply = threeway.parse_json(result.stdout)
    settings = reply.get("settings") if isinstance(reply, dict) else None
    if not isinstance(settings, list):
        return None
    live: threeway.JSONObject = {}
    for setting in settings:
        if not isinstance(setting, dict) or setting.get("writable") is not True:
            continue
        key = setting.get("key")
        value = setting.get("value")
        if isinstance(key, str) and key not in MACHINE_KEYS and SECRET_RE.search(json.dumps({key: value})) is None:
            live[key] = value
    return live


def apply(hex_command: str, updates: threeway.JSONObject) -> bool:
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as staged:
        json.dump(updates, staged)
    result = subprocess.run([hex_command, "settings", "apply", staged.name], capture_output=True, text=True, check=False)
    Path(staged.name).unlink()
    if result.returncode != 0:
        print(f"hex settings: {result.stderr.strip()}", file=sys.stderr)
    return result.returncode == 0


def main() -> None:
    hex_command = shutil.which("hex")
    if hex_command is None:
        return
    local = read_live(hex_command)
    if local is None:
        return
    repo_raw = threeway.read_json_object(SETTINGS_PATH)
    repo: threeway.JSONObject = {} if repo_raw is None else repo_raw
    base = threeway.load_base(BASE_NAME)
    merged = threeway.merge_unbased(local, repo) if base is None else threeway.merge(base, local, repo)
    updates, _ = threeway.changes(local, merged)
    landed = merged
    if len(updates) > 0:
        applied = apply(hex_command, updates)
        reread = read_live(hex_command) if applied else None
        landed = local if reread is None else reread
        threeway.log_applied("hex-settings", "Hex", {key: value for key, value in updates.items() if landed.get(key) == value})
    if threeway.owns_settings() and merged != repo:
        threeway.write_json(SETTINGS_PATH, merged, sort_keys=True)
    threeway.save_base(BASE_NAME, landed)


if __name__ == "__main__":
    main()
