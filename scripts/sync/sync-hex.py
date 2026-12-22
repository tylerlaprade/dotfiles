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
        key = setting.get("key")
        value = setting.get("value")
        if (
            isinstance(key, str)
            and key not in MACHINE_KEYS
            and SECRET_RE.search(json.dumps({key: value})) is None
        ):
            live[key] = value
    return live


def apply(hex_command: str, updates: threeway.JSONObject) -> bool:
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as staged:
        json.dump(updates, staged)
    result = subprocess.run(
        [hex_command, "settings", "apply", staged.name],
        capture_output=True,
        text=True,
        check=False,
    )
    Path(staged.name).unlink()
    if result.returncode != 0:
        print(f"hex settings: {result.stderr.strip()}", file=sys.stderr)
    return result.returncode == 0


def run_hex(hex_command: str, *arguments: str) -> str | None:
    """Run a hex command, returning why it failed, or None."""
    result = subprocess.run(
        [hex_command, *arguments], capture_output=True, text=True, check=False
    )
    if result.returncode == 0:
        return None
    said = result.stderr.strip()
    return said if len(said) > 0 else f"exit status {result.returncode}"


def vocabulary_from(value: threeway.JSONValue) -> Vocabulary:
    if not isinstance(value, dict):
        return {}
    return {
        term: sorted(spelling for spelling in spellings if isinstance(spelling, str))
        for term, spellings in value.items()
        if isinstance(spellings, list)
    }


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
    return vocabulary_from(
        {
            entry["term"]: entry.get("sounds_like", [])
            for entry in entries
            if isinstance(entry, dict) and isinstance(entry.get("term"), str)
        }
    )


def write_term(
    hex_command: str, term: str, spellings: list[str], live_spellings: list[str] | None
) -> str | None:
    """Make Hex hold the term with exactly these spellings. `add` only ever adds spellings, so dropping one means
    removing the term and adding it again."""
    if live_spellings is not None and not set(live_spellings) <= set(spellings):
        refusal = run_hex(hex_command, "vocabulary", "remove", term)
        if refusal is not None:
            return refusal
        live_spellings = None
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
    repo = vocabulary_from(threeway.read_json_object(VOCABULARY_PATH))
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
    targets = threeway.merge(base, local, repo)
    updates, removals = threeway.changes(local, targets.live)
    not_landed: list[str] = []
    for term in removals:
        refusal = run_hex(hex_command, "vocabulary", "remove", term)
        if refusal is not None:
            not_landed.append(f"vocabulary term {term}: not removed: {refusal}")
    for term, spellings in updates.items():
        refusal = write_term(hex_command, term, spellings, local.get(term))
        if refusal is not None:
            not_landed.append(f"vocabulary term {term}: not written: {refusal}")
    landed = local
    missed: list[str] = []
    if len(updates) > 0 or len(removals) > 0:
        reread = read_vocabulary(hex_command)
        landed = local if reread is None else reread
        missed = [
            term for term, spellings in updates.items() if landed.get(term) != spellings
        ]
        missed += [term for term in removals if term in landed]
        not_landed += [
            f"vocabulary term {term}: Hex reads back {landed.get(term, 'nothing')}"
            for term in missed
        ]
        threeway.log_applied(
            "hex-vocabulary",
            "Hex",
            {
                term: spellings
                for term, spellings in updates.items()
                if term not in missed
            },
            [term for term in removals if term not in missed],
        )
    if targets.repo != repo:
        VOCABULARY_PATH.parent.mkdir(parents=True, exist_ok=True)
        threeway.write_json(VOCABULARY_PATH, targets.repo, sort_keys=True)
    threeway.save_base(
        VOCABULARY_BASE_NAME,
        threeway.Sides(landed, threeway.settled(local, targets.repo, missed)),
    )
    return not_landed


class Options(argparse.Namespace):
    seed: bool = False


def sync_settings(hex_command: str, *, seed: bool) -> None:
    local = read_live(hex_command)
    if local is None:
        return
    repo_raw = threeway.read_json_object(SETTINGS_PATH)
    repo: threeway.JSONObject = {} if repo_raw is None else repo_raw
    supported_repo = {key: value for key, value in repo.items() if key in local}
    if seed:
        threeway.save_base(BASE_NAME, threeway.Sides(local, supported_repo))
        return
    targets = threeway.merge(threeway.load_base(BASE_NAME), local, supported_repo)
    updates, _ = threeway.changes(local, targets.live)
    landed = targets.live
    if len(updates) > 0:
        applied = apply(hex_command, updates)
        reread = read_live(hex_command) if applied else None
        landed = local if reread is None else reread
        threeway.log_applied(
            "hex-settings",
            "Hex",
            {key: value for key, value in updates.items() if landed.get(key) == value},
        )
    shared = targets.repo | {
        key: value for key, value in repo.items() if key not in local
    }
    if shared != repo:
        threeway.write_json(SETTINGS_PATH, shared, sort_keys=True)
    missed = [key for key, value in updates.items() if landed.get(key) != value]
    threeway.save_base(
        BASE_NAME, threeway.Sides(landed, threeway.settled(local, targets.repo, missed))
    )


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--seed", action="store_true")
    options = parser.parse_args(namespace=Options())
    hex_command = shutil.which("hex")
    if hex_command is None:
        return
    sync_settings(hex_command, seed=options.seed)
    try:
        not_landed = sync_vocabulary(hex_command, seed=options.seed)
    except HexNotRunningError:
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
