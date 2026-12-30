#!/opt/homebrew/bin/python3
"""Bidirectional sync of Hex's settings and vocabulary, through its `hex` command.

Merges three ways against the last synced state (see threeway.py), so a
change made on either Mac reaches scripts/setup/hex-settings.json and then the
other Mac. Settings that name this Mac's own hardware stay on it, and so does
any setting that can hold a secret, because the repo is public.

The vocabulary names people, so it lives in the private dotfiles-private repo
as hex/vocabulary.json, and syncs only on a Mac that has that repo cloned.
Every vocabulary change written to Hex is read back; one that did not land is
listed, stays out of the recorded state so the next run tries it again, and
makes the script exit 1. While Hex is closed nothing syncs, and the next run
with Hex open merges what changed.
Called by sync-dotfiles.sh.
  --seed  record this Mac's settings and vocabulary and the repos' as they
          stand as the base, changing neither, so only changes made after it
          carry
"""

from __future__ import annotations

import argparse
import json
import plistlib
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import cast

import private_settings
import threeway

SETTINGS_PATH = Path(__file__).absolute().parents[1] / "setup" / "hex-settings.json"
BASE_NAME = "hex-settings"
MACHINE_KEYS = {"microphone", "screenshots.record_microphone"}
SECRET_RE = re.compile(r"token|secret|passw|credential|api[_-]?key", re.IGNORECASE)
PRIVATE_REPOSITORY = Path.home() / "Code" / "dotfiles-private"
VOCABULARY_PATH = PRIVATE_REPOSITORY / "hex" / "vocabulary.json"
VOCABULARY_BASE_NAME = "hex-vocabulary"
NOT_RUNNING_STATUS = 3

type Vocabulary = dict[str, list[str]]


class HexNotRunningError(Exception):
    pass


def read_live(hex_command: str) -> threeway.JSONObject | None:
    result = subprocess.run(
        [hex_command, "settings", "list", "--json"],
        capture_output=True,
        text=True,
        check=False,
    )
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
        if "value" not in setting:
            return None
        key = setting.get("key")
        value = setting.get("value")
        if (
            isinstance(key, str)
            and key not in MACHINE_KEYS
            and key != "capture.routing"
            and SECRET_RE.search(json.dumps({key: value})) is None
        ):
            live[key] = value
    return live


def apply(
    hex_command: str, live: threeway.JSONObject, updates: threeway.JSONObject
) -> bool:
    for key, value in updates.items():
        threeway.backup_setting("hex", "Hex", key, live[key], value)
    with tempfile.NamedTemporaryFile("w", suffix=".json") as staged:
        json.dump(updates, staged)
        staged.flush()
        return run_hex(hex_command, "settings", "apply", staged.name)


def run_hex(hex_command: str, *arguments: str) -> bool:
    return (
        subprocess.run(
            [hex_command, *arguments], capture_output=True, check=False
        ).returncode
        == 0
    )


def vocabulary_from(value: threeway.JSONValue) -> Vocabulary:
    if not isinstance(value, dict):
        sys.exit("Hex: invalid vocabulary")
    for spellings in value.values():
        if not isinstance(spellings, list) or not all(
            isinstance(item, str)
            and item != ""
            and "," not in item
            and "\0" not in item
            for item in spellings
        ):
            sys.exit("Hex: invalid spellings")
    vocabulary = cast("Vocabulary", value)
    if any(len(set(items)) != len(items) for items in vocabulary.values()):
        sys.exit("Hex: duplicate spellings")
    return {term: sorted(items) for term, items in vocabulary.items()}


def read_vocabulary(hex_command: str) -> Vocabulary | None:
    result = subprocess.run(
        [hex_command, "vocabulary", "list", "--json"],
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode == NOT_RUNNING_STATUS:
        raise HexNotRunningError
    if result.returncode != 0:
        return None
    reply = threeway.parse_json(result.stdout)
    entries = reply.get("entries") if isinstance(reply, dict) else None
    if not isinstance(entries, list):
        return None
    vocabulary = vocabulary_from(
        {
            entry["term"]: entry.get("sounds_like", [])
            for entry in entries
            if isinstance(entry, dict) and isinstance(entry.get("term"), str)
        }
    )
    return vocabulary if len(vocabulary) == len(entries) else None


def write_term(
    hex_command: str,
    term: str,
    spellings: list[str] | None,
    live_spellings: list[str] | None,
) -> bool:
    if term == "" or term.startswith("-") or "\0" in term:
        return False
    if (
        live_spellings is not None
        and spellings is not None
        and not set(live_spellings) <= set(spellings)
    ):
        if not write_term(hex_command, term, None, live_spellings):
            return False
        reread = read_vocabulary(hex_command)
        if reread is None or term in reread:
            return False
        live_spellings = None
    threeway.backup_setting(
        "hex-vocabulary",
        "Hex",
        term,
        threeway.ABSENT if live_spellings is None else live_spellings,
        spellings,
    )
    if spellings is None:
        return run_hex(hex_command, "vocabulary", "remove", term)
    missing = [
        spelling
        for spelling in spellings
        if live_spellings is None or spelling not in live_spellings
    ]
    sounds_like = ["--sounds-like", ",".join(missing)] if len(missing) > 0 else []
    return run_hex(hex_command, "vocabulary", "add", term, *sounds_like)


def sync_vocabulary(hex_command: str, *, seed: bool) -> list[str]:
    """Returns each change that did not land."""
    if not PRIVATE_REPOSITORY.is_dir():
        return []
    local = read_vocabulary(hex_command)
    if local is None:
        return ["the vocabulary: `hex vocabulary list --json` gave no list"]
    raw = threeway.read_json_object(VOCABULARY_PATH)
    repo: Vocabulary = (
        {} if raw is None and not VOCABULARY_PATH.exists() else vocabulary_from(raw)
    )
    if seed:
        threeway.save_base(VOCABULARY_BASE_NAME, threeway.Sides(local, repo))
        return []
    recorded = threeway.load_base(VOCABULARY_BASE_NAME)
    base = (
        None
        if recorded is None
        else threeway.Sides(
            vocabulary_from(recorded.live), vocabulary_from(recorded.repo)
        )
    )
    targets = threeway.merge(base, local, repo, can_remove=raw is not None)
    updates, removals = threeway.changes(local, targets.live)
    changes = updates | dict.fromkeys(removals)
    failed = {
        term
        for term, spellings in changes.items()
        if not write_term(hex_command, term, spellings, local.get(term))
    }
    landed = local
    missed: list[str] = []
    if len(changes) > 0:
        reread = read_vocabulary(hex_command)
        if reread is None:
            return ["vocabulary readback failed"]
        landed = reread
        missed = [
            term for term, spellings in changes.items() if landed.get(term) != spellings
        ]
        threeway.log_applied(
            "hex-vocabulary", "Hex", {"terms changed": len(changes) - len(missed)}
        )
    if targets.repo != repo:
        VOCABULARY_PATH.parent.mkdir(parents=True, exist_ok=True)
        threeway.write_json(VOCABULARY_PATH, targets.repo, sort_keys=True)
    threeway.save_base(
        VOCABULARY_BASE_NAME,
        threeway.Sides(landed, threeway.settled(local, targets.repo, missed)),
    )
    return ["vocabulary write failed"] * len(failed.union(missed))


class Options(argparse.Namespace):
    seed: bool = False
    undo: Path | None = None


def matches(live: threeway.JSONObject, key: str, expected: object) -> bool:
    return key in live and json.dumps(live[key], sort_keys=True) == json.dumps(
        expected, sort_keys=True
    )


def private_options(hex_command: str, local: threeway.JSONObject) -> None:
    def write(_store: str, key: str, value: object) -> str | None:
        return (
            None
            if apply(hex_command, local, {key: cast("threeway.JSONValue", value)})
            else "Hex refused a setting"
        )

    private_settings.sync_store(
        "Hex", PRIVATE_REPOSITORY / "settings", lambda _: read_live(hex_command), write
    )


def public_options(values: threeway.JSONObject) -> threeway.JSONObject:
    return {k: v for k, v in values.items() if k not in private_settings.names("Hex")}


def sync_settings(hex_command: str, *, seed: bool) -> None:
    local = read_live(hex_command)
    if local is None:
        return
    if (
        not seed
        and (PRIVATE_REPOSITORY / ".git").is_dir()
        and not threeway.takes_only()
    ):
        private_options(hex_command, local)
    local = public_options(local)
    repo_raw = threeway.read_json_object(SETTINGS_PATH)
    if repo_raw is None and SETTINGS_PATH.exists():
        sys.exit("Hex: invalid settings file")
    repo: threeway.JSONObject = {} if repo_raw is None else repo_raw
    supported_repo = {key: value for key, value in repo.items() if key in local}
    if seed:
        threeway.save_base(BASE_NAME, threeway.Sides(local, supported_repo))
        return
    targets = threeway.merge(
        threeway.load_base(BASE_NAME), local, supported_repo, can_remove=False
    )
    updates, _ = threeway.changes(local, targets.live)
    landed = local
    if len(updates) > 0:
        applied = apply(hex_command, local, updates)
        reread = read_live(hex_command)
        if reread is None:
            sys.exit("Hex: settings readback failed")
        landed = public_options(reread)
        threeway.log_applied(
            "hex-settings",
            "Hex",
            {
                key: "updated"
                for key, value in updates.items()
                if matches(landed, key, value)
            },
        )
    else:
        applied = True
    shared = targets.repo | {
        key: value for key, value in repo.items() if key not in local
    }
    if shared != repo:
        threeway.write_json(SETTINGS_PATH, shared, sort_keys=True)
    missed = [key for key, value in updates.items() if not matches(landed, key, value)]
    threeway.save_base(
        BASE_NAME, threeway.Sides(landed, threeway.settled(local, targets.repo, missed))
    )
    if len(missed) > 0 or not applied:
        sys.exit("Hex: settings write failed")


def undo(hex_command: str, path: Path) -> None:
    record: threeway.JSONObject = plistlib.loads(
        path.read_bytes(), fmt=plistlib.FMT_BINARY
    )
    key = record["key"]
    if (
        not isinstance(key, str)
        or record["target"] != "Hex"
        or not isinstance(record["present"], bool)
    ):
        sys.exit("Hex: wrong undo target")
    if record["kind"] == "hex-vocabulary":
        before = (
            vocabulary_from({key: record["before"]})[key]
            if record["present"] is True
            else None
        )
        current = read_vocabulary(hex_command)
        if current is None or current.get(key) != record["after"]:
            sys.exit("Hex: vocabulary changed or unavailable")
        written = write_term(hex_command, key, before, current.get(key))
        reread = read_vocabulary(hex_command)
        if not written or reread is None or reread.get(key) != before:
            sys.exit("Hex: vocabulary undo failed")
        return
    if record["kind"] != "hex" or record["present"] is not True:
        sys.exit("Hex: invalid undo record")
    live = read_live(hex_command)
    if live is None or not matches(live, key, record["after"]):
        sys.exit("Hex: setting changed or unavailable")
    applied = apply(hex_command, live, {key: record["before"]})
    landed = read_live(hex_command)
    if not applied or landed is None or not matches(landed, key, record["before"]):
        sys.exit("Hex: undo readback failed")


def main() -> None:
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--seed", action="store_true")
    mode.add_argument("--undo", type=Path)
    options = parser.parse_args(namespace=Options())
    hex_command = shutil.which("hex")
    if hex_command is None:
        if options.undo is not None:
            sys.exit("Hex: command unavailable")
        return
    try:
        if options.undo is not None:
            undo(hex_command, options.undo)
            return
        sync_settings(hex_command, seed=options.seed)
        not_landed = sync_vocabulary(hex_command, seed=options.seed)
    except HexNotRunningError:
        if options.undo is not None:
            sys.exit("Hex: unavailable for undo")
        if options.seed:
            sys.exit("Hex is not running, so nothing was seeded; run `hex start`")
        return
    if len(not_landed) > 0:
        print(
            f"{len(not_landed)} Hex changes did not land; the next run tries each again:",
            file=sys.stderr,
        )
        for line in not_landed:
            print(f"  {line}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
