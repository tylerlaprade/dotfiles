#!/usr/bin/python3
# Apple's stable python3 on purpose: macOS Automation/AppData permissions are
# keyed to the interpreter's binary path, and Homebrew uv/python move to a new
# Cellar path on every release, re-triggering the permission prompt each time.
"""Bidirectional sync of macOS defaults using per-domain files.

Each tracked domain gets its own JSON file under scripts/setup/macos-defaults/.
Direction is decided per key by a three-way merge against the state recorded
at the last run (see threeway.py). Only the Mac that owns the settings writes
the repo files; any other follows them. A domain written as host:<name> in the
config is per-host (defaults -currentHost).

Every change written to this Mac is read back. A change that did not land is
listed, stays out of the recorded state so the next run tries it again, and
makes the script exit 1.

Called by sync-dotfiles.sh (LaunchAgent: at login and daily).
  --adopt    fresh machine: write every repo value to the system, record that
             as the base, and export nothing
  --power    also apply POWER_SETTINGS, which needs sudo (install.sh)
  --dry-run  print what would be written to the system and change nothing
  --confirm-default-apps
             also make the default app changes that wait for the person at the
             Mac, who answers a macOS dialog for each one
"""

from __future__ import annotations

import argparse
import fnmatch
import hashlib
import json
import os
import plistlib
import re
import socket
import subprocess
import sys
import tempfile
from datetime import datetime
from math import isclose
from pathlib import Path
from typing import TYPE_CHECKING, Literal, NoReturn, TypedDict, TypeVar, Union
from urllib.parse import quote, unquote, urlparse
from xml.parsers.expat import ExpatError

import threeway

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping

UUID_RE = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")
SUFFIXED_UUID_RE = re.compile(r"^[A-Z]+-[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}(-\d+)?$")
ISO_DATETIME_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}")
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
HEX32PLUS_RE = re.compile(r"^[0-9a-fA-F]{32,}$")
EPOCH_SECONDS_MIN = 1_000_000_000
EPOCH_SECONDS_MAX = 4_000_000_000
EPOCH_STRING_RE = re.compile(r"^[1-3]\d{9}(\.\d+)?$")  # epoch range 2001-2096, like the numeric check
SIZE_STRING_RE = re.compile(r"^\{-?\d+(\.\d+)?, -?\d+(\.\d+)?\}$")
RECT_STRING_RE = re.compile(r"^\{\{-?\d+(\.\d+)?, -?\d+(\.\d+)?\}, \{-?\d+(\.\d+)?, -?\d+(\.\d+)?\}\}$")
# Unanchored: catches embedded tokens too ("Bearer eyJ…", JSON-serialized auth blobs)
JWT_RE = re.compile(r"eyJ[A-Za-z0-9_-]{8,}\.eyJ")
SECRET_KEY_RE = re.compile(r"token|secret|passw|credential|api[_-]?key", re.IGNORECASE)
ACCOUNT_RECORD_KEYS = {"AccountID", "AccountAlternateDSID", "AccountDescription", "AccountAuthenticationType"}

PlistValue = Union[bool, int, float, str, bytes, datetime, plistlib.UID, list["PlistValue"], dict[str, "PlistValue"]]
Value = TypeVar("Value")
parse_plist: Callable[[bytes], PlistValue] = plistlib.loads


class BoolEntry(TypedDict):
    type: Literal["bool"]
    value: bool


class IntEntry(TypedDict):
    type: Literal["int"]
    value: int


class FloatEntry(TypedDict):
    type: Literal["float"]
    value: float


class StringEntry(TypedDict):
    type: Literal["string"]
    value: str


class PlistEntry(TypedDict):
    type: Literal["plist"]
    value: list[threeway.JSONValue] | dict[str, threeway.JSONValue]


class PlistFileEntry(TypedDict):
    type: Literal["plist-file"]
    file: str


class DatetimeEntry(TypedDict):
    type: Literal["datetime"]
    value: str


Entry = Union[BoolEntry, IntEntry, FloatEntry, StringEntry, PlistEntry, PlistFileEntry, DatetimeEntry]
Entries = dict[str, Entry]
NumberKind = Literal["int", "float"]


def unexpected(value: NoReturn) -> NoReturn:
    raise ValueError(f"unexpected value: {value!r}")


class Options(argparse.Namespace):
    adopt: bool = False
    power: bool = False
    dry_run: bool = False
    confirm_default_apps: bool = False


SCRIPT_DIR = Path(__file__).absolute().parent

parser = argparse.ArgumentParser()
parser.add_argument("--adopt", action="store_true")
parser.add_argument("--power", action="store_true")
parser.add_argument("--dry-run", action="store_true")
parser.add_argument("--confirm-default-apps", action="store_true")
options = parser.parse_args(namespace=Options())

REPO_ROOT = SCRIPT_DIR.parent.parent
SETUP_DIR = REPO_ROOT / "scripts" / "setup"
CONF_PATH = SETUP_DIR / "macos-defaults.conf"
DOMAIN_DIR = SETUP_DIR / "macos-defaults"

if not CONF_PATH.exists():
    sys.exit(0)

DOMAIN_DIR.mkdir(parents=True, exist_ok=True)

OWNS_SETTINGS = threeway.owns_settings()
WRITES_REPO = OWNS_SETTINGS and not options.dry_run


# ---------------------------------------------------------------------------
# Config parsing (unchanged from before)
# ---------------------------------------------------------------------------

apple_whitelist: dict[str, list[str]] = {}
domain_blacklist: set[str] = set()
key_blacklists: dict[str, list[str]] = {}
global_key_blacklist: list[str] = []

with CONF_PATH.open() as f:
    for raw_line in f:
        line = raw_line.strip()
        if line == "" or line.startswith("#"):
            continue

        if " !" in line:
            domain_part = line[: line.index(" !")]
            pattern_part = line[line.index(" !"):]
            patterns = [p.strip().lstrip("!") for p in pattern_part.split(" !") if p.strip() != ""]
        else:
            domain_part = line
            patterns: list[str] = []

        if domain_part == "*":
            global_key_blacklist.extend(patterns)
        elif domain_part.startswith("+"):
            apple_whitelist[domain_part[1:]] = patterns
        elif domain_part.startswith("!"):
            domain_blacklist.add(domain_part[1:])
        elif domain_part in apple_whitelist:
            apple_whitelist[domain_part].extend(patterns)
        else:
            key_blacklists.setdefault(domain_part, []).extend(patterns)

# Build domain list
raw = subprocess.run(["defaults", "domains"], capture_output=True, text=True, check=False)
all_domains = [d.strip() for d in raw.stdout.split(",")]

domains_to_export: dict[str, list[str]] = {}
for domain in all_domains:
    if domain.startswith("com.apple."):
        if domain in apple_whitelist:
            domains_to_export[domain] = apple_whitelist[domain]
    elif not any(fnmatch.fnmatchcase(domain, pattern) for pattern in domain_blacklist):
        domains_to_export[domain] = key_blacklists.get(domain, [])

for domain, patterns in apple_whitelist.items():
    if domain not in domains_to_export:
        domains_to_export[domain] = patterns

if "NSGlobalDomain" in apple_whitelist:
    domains_to_export["NSGlobalDomain"] = apple_whitelist["NSGlobalDomain"]

APP_FOLDERS = (
    Path("/Applications"),
    Path("/Applications/Utilities"),
    Path("/System/Applications"),
    Path("/System/Applications/Utilities"),
    Path("~/Applications").expanduser(),
)


def installed_bundle_ids() -> set[str]:
    found: set[str] = set()
    for folder in APP_FOLDERS:
        for app in folder.glob("*.app"):
            try:
                info = parse_plist((app / "Contents" / "Info.plist").read_bytes())
            except (OSError, ValueError, ExpatError):
                continue
            bundle_id = info.get("CFBundleIdentifier") if isinstance(info, dict) else None
            if isinstance(bundle_id, str):
                found.add(bundle_id)
    return found


def domain_from_file(file: Path) -> str:
    name = file.stem.replace("--", "/")
    if name.startswith("ByHost."):
        return "host:" + name[len("ByHost.") :]
    return name


INSTALLED_BUNDLE_IDS = installed_bundle_ids()

# An installed app that has never run has no domain yet; its settings still land, before its first launch.
# Apple's apps keep theirs in sandbox containers, which the sync reaches only when macOS lets it.
installed_app_domains = {
    domain
    for domain in (domain_from_file(file) for file in DOMAIN_DIR.glob("*.json"))
    if domain in INSTALLED_BUNDLE_IDS
    and not domain.startswith("com.apple.")
    and not any(fnmatch.fnmatchcase(domain, pattern) for pattern in domain_blacklist)
}
for domain in installed_app_domains:
    domains_to_export.setdefault(domain, key_blacklists.get(domain, []))


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def has_bytes(obj: PlistValue) -> bool:
    if isinstance(obj, bytes):
        return True
    if isinstance(obj, dict):
        return any(has_bytes(v) for v in obj.values())
    if isinstance(obj, list):
        return any(has_bytes(v) for v in obj)
    return False


def is_churn_scalar(val: PlistValue) -> bool:
    """Top-level scalar that's clearly state: timestamps (numeric or string), UUIDs,
    ISO datetimes, prefixed UUIDs, window-geometry strings (NSRect/NSSize forms)."""
    if isinstance(val, bool):
        return False
    if isinstance(val, (int, float)) and EPOCH_SECONDS_MIN < val < EPOCH_SECONDS_MAX:
        return True
    if isinstance(val, str):
        return any(
            pattern.match(val) is not None
            for pattern in (UUID_RE, SUFFIXED_UUID_RE, ISO_DATETIME_RE, EPOCH_STRING_RE, SIZE_STRING_RE, RECT_STRING_RE)
        )
    return False


def contains_email(val: PlistValue) -> bool:
    """Recursively scan for email-shaped strings (secret / account leak)."""
    if isinstance(val, str):
        return bool(EMAIL_RE.search(val))
    if isinstance(val, dict):
        return any(contains_email(v) for v in val.values())
    if isinstance(val, list):
        return any(contains_email(v) for v in val)
    return False


def contains_secret_string(val: PlistValue) -> bool:
    """Recursively scan for JWT-shaped strings (auth/session tokens)."""
    if isinstance(val, str):
        return bool(JWT_RE.search(val))
    if isinstance(val, dict):
        return any(contains_secret_string(v) for v in val.values())
    if isinstance(val, list):
        return any(contains_secret_string(v) for v in val)
    return False


def is_hex_keyed_dict(val: PlistValue) -> bool:
    """Dict whose keys are all 32+ hex chars — SHA-style digest keys (CloudKit caches)."""
    if not isinstance(val, dict) or len(val) == 0:
        return False
    return all(HEX32PLUS_RE.match(k) for k in val)


def is_apple_account_record(val: PlistValue) -> bool:
    """Apple account dict (or list of them) — AccountID/DSID/etc. (MobileMeAccounts)."""
    if isinstance(val, list):
        return bool(val) and all(is_apple_account_record(x) for x in val)
    if isinstance(val, dict):
        return bool(set(val.keys()) & ACCOUNT_RECORD_KEYS)
    return False


def contains_file_bookmark(val: PlistValue, depth: int = 4) -> bool:
    """Recursively scan for {'book': bytes, ...} — NSURL file bookmarks (machine-specific paths)."""
    if depth < 0:
        return False
    if isinstance(val, dict):
        if any(k == "book" and isinstance(v, bytes) for k, v in val.items()):
            return True
        return any(contains_file_bookmark(v, depth - 1) for v in val.values())
    if isinstance(val, list):
        return any(contains_file_bookmark(v, depth - 1) for v in val)
    return False


def normalize_plist_value(obj: PlistValue) -> threeway.JSONValue:
    if isinstance(obj, datetime):
        return obj.isoformat()
    if isinstance(obj, dict):
        return {k: normalize_plist_value(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [normalize_plist_value(v) for v in obj]
    if isinstance(obj, (bytes, plistlib.UID)):
        raise TypeError(f"{obj!r} has no JSON form")
    return obj


def parse_scalar_entry(kind: threeway.JSONValue, value: threeway.JSONValue) -> Entry | None:
    if kind == "bool" and isinstance(value, bool):
        return {"type": "bool", "value": value}
    if kind == "int" and isinstance(value, int) and not isinstance(value, bool):
        return {"type": "int", "value": value}
    if kind == "float" and isinstance(value, (int, float)) and not isinstance(value, bool):
        return {"type": "float", "value": value}
    if kind == "string" and isinstance(value, str):
        return {"type": "string", "value": value}
    if kind == "datetime" and isinstance(value, str):
        return {"type": "datetime", "value": value}
    return None


def parse_entry(raw_entry: threeway.JSONValue) -> Entry:
    if not isinstance(raw_entry, dict):
        raise TypeError(f"defaults entry is not an object: {raw_entry!r}")
    kind = raw_entry.get("type")
    value = raw_entry.get("value")
    file = raw_entry.get("file")
    if kind == "plist" and isinstance(value, (list, dict)):
        return {"type": "plist", "value": value}
    if kind == "plist-file" and isinstance(file, str):
        return {"type": "plist-file", "file": file}
    entry = parse_scalar_entry(kind, value)
    if entry is None:
        raise ValueError(f"unrecognized defaults entry: {raw_entry!r}")
    return entry


def parse_entries(raw_entries: threeway.JSONObject) -> Entries:
    return {key: parse_entry(raw_entry) for key, raw_entry in raw_entries.items()}


def number_entry(kind: NumberKind, value: float) -> Entry:
    if kind == "int" and isinstance(value, int):
        return {"type": "int", "value": value}
    if kind == "float":
        return {"type": "float", "value": value}
    raise ValueError(f"int entry holds {value!r}")


def stabilize_number(key: str, kind: NumberKind, value: float, existing: Entries) -> Entry:
    """Preserve prior numeric typing/value when effectively identical."""
    entry = existing.get(key)
    if entry is None or (entry["type"] != "int" and entry["type"] != "float"):
        return number_entry(kind, value)

    old_value = round(entry["value"], 9) if entry["type"] == "float" and isinstance(entry["value"], float) else entry["value"]

    if entry["type"] == kind and old_value == value:
        return number_entry(entry["type"], old_value)

    if isclose(float(old_value), float(value), rel_tol=1e-9, abs_tol=1e-8):
        return number_entry(entry["type"], old_value)

    return number_entry(kind, value)


def stabilize_string(key: str, value: str, existing: Entries) -> str:
    """Preserve the prior serialization of JSON-in-string values when semantically
    identical — apps re-serialize embedded JSON with nondeterministic key order
    (e.g. AltTab's "exceptions"), which would otherwise churn the repo file."""
    entry = existing.get(key)
    if entry is None or entry["type"] != "string":
        return value
    old_value = entry["value"]
    if old_value == value:
        return value
    try:
        old_parsed = threeway.parse_json(old_value)
        new_parsed = threeway.parse_json(value)
    except ValueError:
        return value
    if isinstance(old_parsed, (dict, list)) and old_parsed == new_parsed:
        return old_value
    return value


def defaults_command(domain: str) -> tuple[list[str], str]:
    if domain.startswith("host:"):
        return ["defaults", "-currentHost"], domain[len("host:"):]
    return ["defaults"], domain


def read_system_domain(domain: str) -> dict[str, PlistValue] | None:
    command, name = defaults_command(domain)
    raw = subprocess.run([*command, "export", name, "-"], capture_output=True, check=False)
    if raw.returncode != 0:
        return None
    try:
        exported = parse_plist(raw.stdout)
    except (ValueError, ExpatError):
        return None
    return exported if isinstance(exported, dict) else None


def is_excluded(key: str, val: PlistValue, blacklist: list[str]) -> bool:
    if any(fnmatch.fnmatch(key, pat) for pat in blacklist):
        return True
    if SECRET_KEY_RE.search(key) is not None:
        return True
    return (
        is_churn_scalar(val)
        or contains_email(val)
        or contains_secret_string(val)
        or is_hex_keyed_dict(val)
        or is_apple_account_record(val)
        or contains_file_bookmark(val)
    )


def export_scalar(key: str, val: float | str, existing: Entries) -> Entry:
    if isinstance(val, bool):
        return {"type": "bool", "value": val}
    if isinstance(val, int):
        return stabilize_number(key, "int", val, existing)
    if isinstance(val, float):
        return stabilize_number(key, "float", round(val, 9), existing)
    return {"type": "string", "value": stabilize_string(key, val, existing)}


def export_container(domain: str, key: str, val: list[PlistValue] | dict[str, PlistValue]) -> Entry:
    if has_bytes(val):
        plist_dir = SETUP_DIR / "macos-plists"
        plist_name = f"{domain_file_name(domain)}.{key}.plist"
        if WRITES_REPO:
            plist_dir.mkdir(parents=True, exist_ok=True)
            with (plist_dir / plist_name).open("wb") as pf:
                plistlib.dump({key: val}, pf, fmt=plistlib.FMT_XML)
            threeway.record_written(plist_dir / plist_name)
        return {"type": "plist-file", "file": f"macos-plists/{plist_name}"}
    normalized = normalize_plist_value(val)
    if not isinstance(normalized, (list, dict)):
        raise TypeError(f"{key} normalized to {normalized!r}")
    return {"type": "plist", "value": normalized}


def export_entry(domain: str, key: str, val: PlistValue, existing: Entries) -> Entry | None:
    if isinstance(val, (bool, int, float, str)):
        return export_scalar(key, val, existing)
    if isinstance(val, (list, dict)):
        return export_container(domain, key, val)
    if isinstance(val, (bytes, plistlib.UID)):
        return None
    return {"type": "datetime", "value": val.isoformat()}


def no_entries() -> Entries:
    return {}


def export_domain(domain: str, blacklist: list[str], existing: Entries) -> Entries | None:
    """The domain's tracked entries, which may be none, or None when this Mac has no such domain.
    `defaults export` prints an empty domain for a missing or unreadable one."""
    exported = read_system_domain(domain)
    if exported is None or len(exported) == 0:
        return None

    entries: Entries = {}
    for key in sorted(exported):
        val = exported[key]
        if is_excluded(key, val, blacklist):
            continue
        entry = export_entry(domain, key, val, existing)
        if entry is not None:
            entries[key] = entry

    return entries


not_landed: list[str] = []


def settled(live: Mapping[str, Value], merged: Mapping[str, Value], failed: Iterable[str]) -> dict[str, Value]:
    """The merge, less each change that did not land, so the next run tries it again."""
    result = dict(merged)
    for key in failed:
        if key in live:
            result[key] = live[key]
        else:
            result.pop(key, None)
    return result


def run_defaults(args: list[str]) -> str | None:
    """Run a defaults command, returning why it failed, or None. No sudo retry:
    defaults run as root writes to root's preference domain, not the user's."""
    result = subprocess.run(args, capture_output=True, text=True, check=False)
    if result.returncode == 0:
        return None
    reason = result.stderr.strip()
    return reason if reason != "" else f"exit status {result.returncode}"


def import_plist_value(command: list[str], name: str, key: str, value: threeway.JSONValue) -> str | None:
    with tempfile.NamedTemporaryFile(suffix=".plist", delete=False) as tmp:
        plistlib.dump({key: value}, tmp, fmt=plistlib.FMT_XML)
        tmp_path = Path(tmp.name)
    refusal = run_defaults([*command, "import", name, str(tmp_path)])
    tmp_path.unlink()
    return refusal


DEFAULTS_FLAGS = {"bool": "-bool", "int": "-int", "float": "-float", "string": "-string"}
SHOWN_LENGTH = 80


def apply_entry(command: list[str], name: str, key: str, entry: Entry) -> str | None:
    if entry["type"] == "plist-file":
        return run_defaults([*command, "import", name, str(SETUP_DIR / entry["file"])])
    if entry["type"] == "plist":
        return import_plist_value(command, name, key, entry["value"])
    if entry["type"] == "datetime":
        return None
    if entry["type"] == "bool" or entry["type"] == "int" or entry["type"] == "float" or entry["type"] == "string":
        value = str(entry["value"]).lower() if entry["type"] == "bool" else str(entry["value"])
        return run_defaults([*command, "write", name, key, DEFAULTS_FLAGS[entry["type"]], value])
    unexpected(entry)


def same_number(entry: BoolEntry | IntEntry | FloatEntry, live: PlistValue) -> bool:
    if isinstance(live, bool) or entry["type"] == "bool":
        return isinstance(live, bool) and entry["type"] == "bool" and live == entry["value"]
    if not isinstance(live, (int, float)):
        return False
    if entry["type"] == "int":
        return isinstance(live, int) and live == entry["value"]
    return isclose(float(live), entry["value"], rel_tol=1e-9, abs_tol=1e-8)


def reads_back(entry: Entry, key: str, live: PlistValue | None) -> bool:
    if live is None:
        return False
    if entry["type"] == "plist-file":
        written = parse_plist((SETUP_DIR / entry["file"]).read_bytes())
        return isinstance(written, dict) and written.get(key) == live
    if entry["type"] == "bool" or entry["type"] == "int" or entry["type"] == "float":
        return same_number(entry, live)
    try:
        return normalize_plist_value(live) == entry["value"]
    except TypeError:
        return False


def shown(value: object) -> str:
    try:
        text = json.dumps(value, sort_keys=True)
    except TypeError:
        text = repr(value)
    return text if len(text) <= SHOWN_LENGTH else text[: SHOWN_LENGTH - 3] + "..."


def apply_domain(domain: str, entries: Entries) -> set[str]:
    """Write entries with `defaults`, then read each back. Returns the keys that did not land."""
    command, name = defaults_command(domain)
    refusals = {key: apply_entry(command, name, key, entry) for key, entry in entries.items() if entry["type"] != "datetime"}
    exported = read_system_domain(domain)
    live: dict[str, PlistValue] = {} if exported is None else exported
    missed: set[str] = set()
    for key, refusal in refusals.items():
        entry = entries[key]
        if refusal is not None:
            not_landed.append(f"{domain} {key}: defaults refused it: {refusal}")
        elif not reads_back(entry, key, live.get(key)):
            read = "nothing" if key not in live else shown(live[key])
            not_landed.append(f"{domain} {key}: wrote {shown(displayed_value(entry))}, reads back {read}")
        else:
            continue
        missed.add(key)
    return missed


def domain_file_name(domain: str) -> str:
    # Slash-containing domains (com.apple.LaunchServices/...) must not create subdirs
    return domain.replace("/", "--").replace("host:", "ByHost.")


def domain_path(domain: str) -> Path:
    return DOMAIN_DIR / f"{domain_file_name(domain)}.json"


def read_domain_file(domain: str) -> Entries | None:
    path = domain_path(domain)
    raw_entries = threeway.read_json_object(path)
    if raw_entries is None:
        if path.exists():
            raise ValueError(f"{path}: expected a JSON object")
        return None
    return parse_entries(raw_entries)


def write_domain_file(domain: str, entries: Entries) -> None:
    threeway.write_json(domain_path(domain), entries)


# ---------------------------------------------------------------------------
# Bidirectional sync — per key, three-way against the last reconciled state
# ---------------------------------------------------------------------------

applied_domains: set[str] = set()


def base_name(domain: str) -> str:
    return f"macos-defaults/{domain_file_name(domain)}"


def load_domain_base(domain: str) -> Entries | None:
    base = threeway.load_base(base_name(domain))
    if base is None:
        return None
    try:
        return parse_entries(base)
    except (TypeError, ValueError):
        return None


def displayed_value(entry: Entry) -> object:
    if entry["type"] == "plist-file":
        return entry
    return entry["value"]


def write_to_system(domain: str, updates: Entries) -> set[str]:
    """Returns the keys that did not land."""
    if len(updates) == 0:
        return set()
    if options.dry_run:
        for key, entry in updates.items():
            print(f"would write {domain} {key} = {json.dumps(displayed_value(entry), sort_keys=True)}")
        return set()
    missed = apply_domain(domain, updates)
    landed = {key: entry for key, entry in updates.items() if key not in missed and entry["type"] != "datetime"}
    if len(landed) > 0:
        applied_domains.add(domain)
    threeway.log_applied("macos-defaults", domain, landed)
    return missed


for domain in sorted(domains_to_export):
    blacklist = global_key_blacklist + domains_to_export[domain]
    repo_entries = read_domain_file(domain)

    if options.adopt:
        if repo_entries is not None:
            missed = write_to_system(domain, repo_entries)
            if not options.dry_run:
                after = export_domain(domain, blacklist, repo_entries) if len(missed) > 0 else None
                threeway.save_base(base_name(domain), settled({} if after is None else after, repo_entries, missed))
        continue

    base = load_domain_base(domain)
    local_entries = export_domain(domain, blacklist, {} if repo_entries is None else repo_entries)
    if local_entries is None and base is None and domain in installed_app_domains:
        local_entries = no_entries()
    if local_entries is None and repo_entries is None:
        continue

    if repo_entries is None:
        # New domain, no repo file yet
        if WRITES_REPO and local_entries is not None and len(local_entries) > 0:
            write_domain_file(domain, local_entries)
            threeway.save_base(base_name(domain), local_entries)
        continue
    if local_entries is None:
        # Domain in repo but app not installed (or export failed) — keep the
        # file and the base, so a repo change still lands once the domain appears.
        continue

    merged = threeway.reconcile(base, local_entries, repo_entries, repo_can_delete=False, report_as=f"macOS setting {domain}")
    updates, _ = threeway.changes(local_entries, merged)
    missed = write_to_system(domain, updates)
    if options.dry_run:
        continue
    if not OWNS_SETTINGS:
        threeway.save_base(base_name(domain), settled(local_entries, repo_entries, missed))
        continue
    if len(updates) > len(missed):
        # Re-export to capture how the system stored what it accepted; a change that did not land stays in the repo.
        accepted = export_domain(domain, blacklist, merged)
        if accepted is not None and len(accepted) > 0:
            kept = {key: merged[key] for key in missed if key in merged}
            merged = dict(sorted({**accepted, **kept}.items()))
    if merged != repo_entries:
        write_domain_file(domain, merged)
    threeway.save_base(base_name(domain), settled(local_entries, merged, missed))

# Restart affected services if we applied anything
if len(applied_domains) > 0 and not options.dry_run:
    needs_restart: set[str] = set()
    for domain in applied_domains:
        if "dock" in domain.lower():
            needs_restart.add("Dock")
        if "finder" in domain.lower():
            needs_restart.add("Finder")
        if "systemuiserver" in domain.lower():
            needs_restart.add("SystemUIServer")
    for proc in needs_restart:
        subprocess.run(["killall", proc], stderr=subprocess.DEVNULL, check=False)

# ---------------------------------------------------------------------------
# ---------------------------------------------------------------------------

# Apps that register their own login item (SMAppService). A SharedFileList
# entry beside that registration opens the app twice, and System Events lists
# the registration itself, so deleting that entry turns launch at login off.
LOGIN_ITEMS_SKIP = {"Monologue"}

LOGIN_ITEMS_READ = """
set output to ""
tell application "System Events"
    repeat with li in login items
        set itemPath to path of li
        if itemPath is missing value then set itemPath to ""
        set output to output & (name of li) & linefeed & itemPath & linefeed
    end repeat
end tell
return output
"""

LOGIN_ITEMS_PATH = SETUP_DIR / "login-items.json"
LOGIN_ITEMS_BASE = "login-items"


def applescript_string(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"')


def run_osascript(script: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["osascript", "-e", script], capture_output=True, text=True, check=False)


def read_login_items_file() -> dict[str, str]:
    if not LOGIN_ITEMS_PATH.exists():
        return {}
    with LOGIN_ITEMS_PATH.open() as f:
        items = threeway.load_json(f)
    if not isinstance(items, list):
        raise TypeError(f"{LOGIN_ITEMS_PATH}: expected a JSON list")
    tracked: dict[str, str] = {}
    for item in items:
        if not isinstance(item, dict):
            raise TypeError(f"{LOGIN_ITEMS_PATH}: expected objects, found {item!r}")
        name = item.get("name")
        path = item.get("path")
        if name in LOGIN_ITEMS_SKIP or path in (None, ""):
            continue
        if not isinstance(name, str) or not isinstance(path, str):
            raise TypeError(f"{LOGIN_ITEMS_PATH}: expected a name and path, found {item!r}")
        tracked[path] = name
    return tracked


def read_live_login_items() -> dict[str, str] | None:
    """Tracked path→name on this Mac. None if unread."""
    raw = run_osascript(LOGIN_ITEMS_READ)
    if raw.returncode != 0:
        return None
    if raw.stdout.strip() == "":
        return {}
    lines = raw.stdout.rstrip("\n").split("\n")
    tracked: dict[str, str] = {}
    for name, path in zip(lines[0::2], lines[1::2]):
        if name == "":
            continue
        if path == "" or not Path(path).exists():
            app = path if path != "" else "(none)"
            print(f"login item {name}: its app {app} is not on this Mac, so the sync leaves it out")
            continue
        if name in LOGIN_ITEMS_SKIP or Path(path).name == "Monologue.app":
            continue
        tracked[path] = name
    return tracked


def is_installed(path: str) -> bool:
    return Path(path).expanduser().exists()


def keep_uninstalled(local_map: dict[str, str], repo_map: dict[str, str], base: dict[str, str] | None) -> dict[str, str]:
    """An app that is not on this Mac is not a local deletion."""
    local = dict(local_map)
    candidates = dict(repo_map)
    if base is not None:
        candidates.update(base)
    for path, name in candidates.items():
        if path not in local and not is_installed(path):
            local[path] = name
    return local


def write_login_items_file(merged: dict[str, str]) -> None:
    items = [
        {"name": name, "path": path}
        for path, name in sorted(merged.items(), key=lambda item: (item[1].lower(), item[0]))
    ]
    threeway.write_json(LOGIN_ITEMS_PATH, items)


def add_login_item(path: str) -> subprocess.CompletedProcess[str]:
    escaped = applescript_string(path)
    script = (
        'tell application "System Events" to make login item at end '
        f'with properties {{path:"{escaped}", hidden:false}}'
    )
    return run_osascript(script)


def delete_login_item(name: str) -> subprocess.CompletedProcess[str]:
    escaped = applescript_string(name)
    script = f'tell application "System Events" to delete (every login item whose name is "{escaped}")'
    return run_osascript(script)


def preview_login_items(local_map: dict[str, str], merged: dict[str, str]) -> None:
    for path in sorted(set(local_map) - set(merged)):
        print(f"would remove login item {local_map[path]}")
    for path in sorted(set(merged) - set(local_map)):
        if is_installed(path):
            print(f"would add login item {merged[path]}")


def apply_login_items(local_map: dict[str, str], merged: dict[str, str]) -> dict[str, str]:
    """Apply the merge to this Mac and return what landed, so a failed change is retried."""
    landed = dict(merged)
    removed: list[str] = []
    for path in sorted(set(local_map) - set(merged)):
        result = delete_login_item(local_map[path])
        if result.returncode != 0:
            not_landed.append(f"login item {local_map[path]}: not removed: {result.stderr.strip()}")
            landed[path] = local_map[path]
            continue
        removed.append(path)
    added: dict[str, str] = {}
    for path, name in sorted(merged.items()):
        if path in local_map:
            continue
        if not is_installed(path):
            del landed[path]
            continue
        result = add_login_item(path)
        if result.returncode != 0:
            not_landed.append(f"login item {name}: not added: {result.stderr.strip()}")
            del landed[path]
            continue
        added[path] = name
    threeway.log_applied("login-items", "System Events", added, removed)
    return landed


def followed_base(repo_map: dict[str, str], merged: dict[str, str], landed: dict[str, str]) -> dict[str, str]:
    """The repo's items, less a failed add and plus a failed removal, so the next run retries both."""
    base = {path: name for path, name in repo_map.items() if path not in merged or path in landed}
    base.update({path: name for path, name in landed.items() if path not in merged})
    return base


def sync_login_items() -> None:
    local_map = read_live_login_items()
    if local_map is None:
        print("login items: could not read the live list; leaving the repo file alone", file=sys.stderr)
        return
    repo_map = read_login_items_file()
    recorded_base = None if options.adopt else threeway.load_base(LOGIN_ITEMS_BASE)
    base = None if recorded_base is None else threeway.strings(recorded_base)
    comparable = keep_uninstalled(local_map, repo_map, base)
    merged = threeway.reconcile(base, comparable, repo_map, report_as="login item")

    if options.dry_run:
        preview_login_items(local_map, merged)
        return

    landed = apply_login_items(local_map, merged)

    if not OWNS_SETTINGS:
        threeway.save_base(LOGIN_ITEMS_BASE, followed_base(repo_map, merged, landed))
        return
    if merged != repo_map:
        write_login_items_file(merged)
    threeway.save_base(LOGIN_ITEMS_BASE, landed)


# ---------------------------------------------------------------------------
# Default apps: the app that opens each URL scheme and file type
# ---------------------------------------------------------------------------

DEFAULT_APPS_PATH = SETUP_DIR / "default-apps.json"
DEFAULT_APPS_BASE = "default-apps"
DEFAULT_APPS_REPORTED = threeway.BASE_DIR / "default-apps-reported.json"
CONFIRM_DEFAULT_APPS = f"{SCRIPT_DIR / 'sync-macos-defaults.py'} --confirm-default-apps"
# The default-apps tool's exit status when macOS reports that the person at the Mac did not confirm a change.
NOT_CONFIRMED = 3


def swift_tool(name: str) -> Path | None:
    """The tool built from scripts/setup/<name>.swift, once per version of it, in this Mac's own temporary folder."""
    source = SETUP_DIR / f"{name}.swift"
    temporary = subprocess.run(["getconf", "DARWIN_USER_TEMP_DIR"], capture_output=True, text=True, check=True)
    digest = hashlib.sha256(source.read_bytes()).hexdigest()[:16]
    tool = Path(temporary.stdout.strip()) / f"dotfiles-{name}-{digest}"
    if tool.exists():
        return tool
    built = subprocess.run(["swiftc", "-O", "-o", str(tool), str(source)], capture_output=True, text=True, check=False)
    if built.returncode != 0:
        print(f"{name}: could not build its tool: {built.stderr.strip()}", file=sys.stderr)
        return None
    return tool


def needs_you(label: str, step: str) -> None:
    """A change that waits on the person at the Mac. install.sh lists it at the end."""
    print(f"needs you: {step}")
    next_steps = os.environ.get("DOTFILES_NEXT_STEPS")
    if next_steps is not None:
        with Path(next_steps).open("a") as f:
            f.write(f"{label + ':':<20}{step}\n")


def in_desktop_session() -> bool:
    """LaunchServices takes a default app only from a process in the logged-in desktop session, which launchctl calls Aqua."""
    result = subprocess.run(["launchctl", "managername"], capture_output=True, text=True, check=False)
    return result.stdout.strip() == "Aqua"


# macOS records these itself when the default browser or mail app changes, so the sync never sets them.
DERIVED_TYPES = "type com.apple.default-app."


def read_repo_default_apps() -> dict[str, str]:
    repo_raw = threeway.read_json_object(DEFAULT_APPS_PATH)
    if repo_raw is None:
        return {}
    return {key: app for key, app in threeway.strings(repo_raw).items() if not key.startswith(DERIVED_TYPES)}


def ask_launch_services(keys: list[str]) -> dict[str, str] | None:
    """The app that opens each key now, lowercased as LaunchServices' own file keeps it."""
    tool = swift_tool("default-apps")
    if tool is None:
        return None
    result = subprocess.run([str(tool), *keys], capture_output=True, text=True, check=False)
    if result.returncode != 0:
        print(f"default apps: {result.stderr.strip()}", file=sys.stderr)
        return None
    loaded = threeway.parse_json(result.stdout)
    if not isinstance(loaded, dict):
        return None
    return {key: app.lower() for key, app in threeway.strings(loaded).items()}


def change_wording(key: str, app: str, now: str | None) -> str:
    kind, _, target = key.partition(" ")
    what = f"{target} links" if kind == "scheme" else f"{target.rpartition(' ')[0]} files"
    return f"{what} open with {app} instead of {'no app' if now is None else now}"


def file_to_ledger(changes: list[str]) -> bool:
    host = socket.gethostname().split(".")[0]
    evidence = "\n".join(changes) + (
        f"\n\nWhen Tyler is ready, run {CONFIRM_DEFAULT_APPS} in a terminal on {host}. macOS shows him a dialog on"
        " that Mac's screen for each change, and an answer of Don't Change stays as that Mac's choice."
    )
    summary = f"Default apps on {host} wait for Tyler to confirm: {len(changes)} new"
    command = [str(REPO_ROOT / "scripts" / "bin" / "agent-ledger"), "feedback", "--as", "settings sync", "--project", "dotfiles", "--fit-summary", "--evidence", evidence, summary]
    result = subprocess.run(command, capture_output=True, text=True, check=False)
    if result.returncode != 0:
        print(f"default apps: agent-ledger: {result.stderr.strip()}", file=sys.stderr)
    return result.returncode == 0


def reported_changes() -> list[str]:
    if not DEFAULT_APPS_REPORTED.exists():
        return []
    with DEFAULT_APPS_REPORTED.open() as f:
        loaded = threeway.load_json(f)
    return [change for change in loaded if isinstance(change, str)] if isinstance(loaded, list) else []


def report_waiting(waiting: list[str], merged: dict[str, str], live: dict[str, str], dismissed: list[str]) -> None:
    """The changes still waiting reach the person at the Mac as one list, and the ledger once each, so they confirm
    them when they choose instead of in a dialog the sync opens. One they dismissed in macOS's dialog goes to the
    ledger again, since a dismissal is not a decision: a change waits until it lands or its entry leaves
    default-apps.json."""
    changes = [change_wording(key, merged[key], live.get(key)) for key in waiting]
    if len(changes) > 0:
        needs_you("Default apps", f"Default app changes wait for you to confirm them: {'; '.join(changes)}. When you're ready, run {CONFIRM_DEFAULT_APPS}")
    offered_again = {change_wording(key, merged[key], live.get(key)) for key in dismissed}
    before = reported_changes()
    reported = [change for change in before if change in changes and change not in offered_again]
    new = [change for change in changes if change not in reported]
    if len(new) > 0 and file_to_ledger(new):
        reported.extend(new)
    if sorted(reported) != sorted(before):
        DEFAULT_APPS_REPORTED.parent.mkdir(parents=True, exist_ok=True)
        threeway.write_json(DEFAULT_APPS_REPORTED, sorted(reported))


def confirm_default_apps(ready: list[str], merged: dict[str, str]) -> dict[str, bool]:
    """Asks macOS for each change in turn, which shows the person at the Mac a dialog, and returns whether each was
    confirmed. Schemes come first, since confirming a new browser or mail app also changes the types that go with it."""
    if not in_desktop_session():
        not_landed.append(f"default apps: {len(ready)} wait for a terminal in this Mac's desktop session, where macOS can ask about them")
        return {}
    tool = swift_tool("default-apps")
    if tool is None:
        return {}
    answers: dict[str, bool] = {}
    for key in sorted(ready, key=lambda key: (not key.startswith("scheme "), key)):
        now = ask_launch_services([key])
        if now is not None and now.get(key) == merged[key].lower():
            answers[key] = True
            continue
        result = subprocess.run([str(tool), "set", key, merged[key]], capture_output=True, text=True, check=False)
        if result.returncode == 0:
            answers[key] = True
        elif result.returncode == NOT_CONFIRMED:
            print(f"default app for {key}: not confirmed, so it waits to be offered again: {result.stderr.strip()}")
            answers[key] = False
        else:
            not_landed.append(f"default app for {key}: {merged[key]}: {result.stderr.strip()}")
    return answers


def sync_default_apps() -> None:
    """default-apps.json names the URL schemes and file types Tyler chose apps for. Any other default is left alone,
    because an app claims schemes and types for itself when it installs or first runs."""
    repo_map = read_repo_default_apps()
    recorded = None if options.adopt else threeway.load_base(DEFAULT_APPS_BASE)
    base = None if recorded is None else threeway.strings(recorded)
    installed = {bundle_id.lower() for bundle_id in INSTALLED_BUNDLE_IDS}
    local_map = ask_launch_services(sorted(repo_map))
    if local_map is None:
        not_landed.append("default apps: LaunchServices could not be read")
        return
    # An app that is not on this Mac is not a local change.
    absent = {key: app for key, app in repo_map.items() if key not in local_map and app.lower() not in installed}
    comparable = {**local_map, **absent}
    merged = threeway.reconcile(base, comparable, repo_map, repo_can_delete=False)
    pending: list[str] = sorted(key for key, app in merged.items() if comparable.get(key, "").lower() != app.lower())
    ready: list[str] = [key for key in pending if merged[key].lower() in installed]

    if options.dry_run:
        for key in ready:
            print(f"would ask to open {key} with {merged[key]}")
        return

    answers = confirm_default_apps(ready, merged) if options.confirm_default_apps and len(ready) > 0 else {}
    confirmed = [key for key, answer in answers.items() if answer]
    read_back = ask_launch_services(confirmed) if len(confirmed) > 0 else {}
    after = {} if read_back is None else read_back
    landed = {key: merged[key] for key in confirmed if after.get(key) == merged[key].lower()}
    not_landed.extend(f"default app for {key}: {merged[key]} was confirmed, reads back {after.get(key, 'nothing')}" for key in confirmed if key not in landed)
    threeway.log_applied("default-apps", "LaunchServices", landed)
    dismissed = [key for key, answer in answers.items() if not answer]
    report_waiting([key for key in ready if key not in landed], merged, comparable, dismissed)

    if OWNS_SETTINGS and merged != repo_map:
        threeway.write_json(DEFAULT_APPS_PATH, merged, sort_keys=True)
    followed = settled(comparable, merged, [key for key in pending if key not in landed])
    threeway.save_base(DEFAULT_APPS_BASE, followed)


# ---------------------------------------------------------------------------
# Dock: the apps and folders it keeps, in order
# ---------------------------------------------------------------------------

DOCK_PATH = SETUP_DIR / "dock.json"
DOCK_BASE = "dock"
DOCK_APPS = "persistent-apps"
DOCK_FOLDERS = "persistent-others"
FOLDER_VIEW_KEYS = ("arrangement", "displayas", "showas")
HOME = str(Path.home())


def tile_data(tile: PlistValue) -> dict[str, PlistValue]:
    data = tile.get("tile-data") if isinstance(tile, dict) else None
    return data if isinstance(data, dict) else {}


def tile_path(data: dict[str, PlistValue]) -> str | None:
    file_data = data.get("file-data")
    url = file_data.get("_CFURLString") if isinstance(file_data, dict) else None
    if not isinstance(url, str) or not url.startswith("file://"):
        return None
    path = unquote(urlparse(url).path).rstrip("/")
    return "~" + path[len(HOME) :] if path.startswith(HOME + "/") else path


def read_live_dock() -> dict[str, threeway.JSONValue] | None:
    exported = read_system_domain("com.apple.dock")
    if exported is None:
        return None
    apps: list[threeway.JSONValue] = []
    folders: list[threeway.JSONValue] = []
    for key, collected in ((DOCK_APPS, apps), (DOCK_FOLDERS, folders)):
        tiles = exported.get(key)
        for tile in tiles if isinstance(tiles, list) else []:
            data = tile_data(tile)
            path = tile_path(data)
            if path is None:
                continue
            if key == DOCK_APPS:
                collected.append(path)
                continue
            folder: dict[str, threeway.JSONValue] = {"path": path}
            for view_key in FOLDER_VIEW_KEYS:
                value = data.get(view_key)
                if isinstance(value, int):
                    folder[view_key] = value
            collected.append(folder)
    return {DOCK_APPS: apps, DOCK_FOLDERS: folders}


def item_path(item: threeway.JSONValue) -> str | None:
    if isinstance(item, str):
        return item
    path = item.get("path") if isinstance(item, dict) else None
    return path if isinstance(path, str) else None


def on_this_mac(items: threeway.JSONValue) -> list[threeway.JSONValue]:
    if not isinstance(items, list):
        return []
    present: list[threeway.JSONValue] = []
    for item in items:
        path = item_path(item)
        if path is not None and Path(path).expanduser().exists():
            present.append(item)
    return present


def dock_tile(item: threeway.JSONValue) -> dict[str, threeway.JSONValue]:
    path = Path(str(item_path(item))).expanduser()
    data: dict[str, threeway.JSONValue] = {
        "file-data": {"_CFURLString": "file://" + quote(str(path)) + "/", "_CFURLStringType": 15},
        "file-label": path.stem,
    }
    if not isinstance(item, dict):
        return {"tile-data": data, "tile-type": "file-tile"}
    data["file-type"] = 2
    data.update({key: item[key] for key in FOLDER_VIEW_KEYS if key in item})
    return {"tile-data": data, "tile-type": "directory-tile"}


def sync_dock() -> None:
    local = read_live_dock()
    if local is None:
        print("dock: could not read the Dock's settings; leaving them alone", file=sys.stderr)
        return
    repo_raw = threeway.read_json_object(DOCK_PATH)
    repo: threeway.JSONObject = {} if repo_raw is None else repo_raw
    # An app or folder that is not on this Mac is left out here, and lands once it is.
    usable: dict[str, threeway.JSONValue] = {key: on_this_mac(repo[key]) for key in (DOCK_APPS, DOCK_FOLDERS) if key in repo}
    recorded = None if options.adopt else threeway.load_base(DOCK_BASE)
    merged = threeway.reconcile(recorded, local, usable, report_as="the Dock's")
    updates, _ = threeway.changes(local, merged)

    if options.dry_run:
        for key, items in updates.items():
            print(f"would set the Dock's {key} = {json.dumps(items)}")
        return

    missed: list[str] = []
    for key, items in updates.items():
        tiles: list[threeway.JSONValue] = [dock_tile(item) for item in items] if isinstance(items, list) else []
        refusal = import_plist_value(["defaults"], "com.apple.dock", key, tiles)
        if refusal is not None:
            not_landed.append(f"the Dock's {key}: defaults refused it: {refusal}")
            missed.append(key)
    if len(updates) > 0:
        after = read_live_dock()
        for key, items in updates.items():
            if key not in missed and (after is None or after.get(key) != items):
                read = "nothing" if after is None else shown(after.get(key))
                not_landed.append(f"the Dock's {key}: wrote {shown(items)}, reads back {read}")
                missed.append(key)
        subprocess.run(["killall", "Dock"], stderr=subprocess.DEVNULL, check=False)
        threeway.log_applied("dock", "com.apple.dock", {key: items for key, items in updates.items() if key not in missed})

    if OWNS_SETTINGS and merged != repo:
        threeway.write_json(DOCK_PATH, merged)
    threeway.save_base(DOCK_BASE, settled(local, merged, missed))


# ---------------------------------------------------------------------------
# Night Shift: its schedule and warmth, which macOS keeps where `defaults` cannot reach
# ---------------------------------------------------------------------------

NIGHT_SHIFT_PATH = SETUP_DIR / "night-shift.json"
NIGHT_SHIFT_BASE = "night-shift"
# night-shift.swift exits with this when Sunset to Sunrise waits for Location Services.
NIGHT_SHIFT_NEEDS_LOCATION = 3
def read_night_shift(tool: Path) -> threeway.JSONObject | None:
    result = subprocess.run([str(tool), "read"], capture_output=True, text=True, check=False)
    if result.returncode != 0:
        return None
    loaded = threeway.parse_json(result.stdout)
    return loaded if isinstance(loaded, dict) else None


def sync_night_shift() -> None:
    tool = swift_tool("night-shift")
    if tool is None:
        return
    local = read_night_shift(tool)
    if local is None:
        print("night shift: this Mac did not report it; leaving it alone", file=sys.stderr)
        return
    repo_raw = threeway.read_json_object(NIGHT_SHIFT_PATH)
    repo: threeway.JSONObject = {} if repo_raw is None else repo_raw
    recorded = None if options.adopt else threeway.load_base(NIGHT_SHIFT_BASE)
    merged = threeway.reconcile(recorded, local, repo, report_as="Night Shift")
    updates, _ = threeway.changes(local, merged)

    if options.dry_run:
        for key, value in updates.items():
            print(f"would set Night Shift {key} = {json.dumps(value)}")
        return

    landed = merged
    if len(updates) > 0:
        written = subprocess.run([str(tool), "write", json.dumps(merged, sort_keys=True)], capture_output=True, text=True, check=False)
        reread = read_night_shift(tool)
        landed = local if reread is None else reread
        waits_for_location = written.returncode == NIGHT_SHIFT_NEEDS_LOCATION
        if waits_for_location:
            needs_you("Night Shift", f"{written.stderr.strip()}: turn on Location Services, and System Services' Setting Time Zone in it")
        for key, value in updates.items():
            if landed.get(key) == value or (key == "mode" and waits_for_location):
                continue
            reason = written.stderr.strip() if written.returncode != 0 else f"reads back {shown(landed.get(key))}"
            not_landed.append(f"Night Shift {key}: wrote {shown(value)}, {reason}")
        threeway.log_applied("night-shift", "CoreBrightness", {key: value for key, value in updates.items() if landed.get(key) == value})

    if OWNS_SETTINGS and merged != repo:
        threeway.write_json(NIGHT_SHIFT_PATH, merged, sort_keys=True)
    threeway.save_base(NIGHT_SHIFT_BASE, landed)


# ---------------------------------------------------------------------------
# Power: pmset settings, which live outside the defaults domains and need sudo
# ---------------------------------------------------------------------------

# Keyed "<pmset scope> <setting>": -c on the power adapter, -b on battery, -a both.
POWER_SETTINGS: dict[str, dict[str, str]] = {
    "every Mac": {"-c sleep": "0", "-c displaysleep": "10", "-b displaysleep": "5"},
    # The agent Mac keeps working with its lid closed, on battery too.
    "agent": {"-a disablesleep": "1"},
    "personal": {},
}
POWER_SECTIONS = {"Battery Power:": "-b", "AC Power:": "-c"}
POWER_BASE = "power-settings"


def read_power() -> dict[str, str] | None:
    custom = subprocess.run(["pmset", "-g", "custom"], capture_output=True, text=True, check=False)
    current = subprocess.run(["pmset", "-g"], capture_output=True, text=True, check=False)
    if custom.returncode != 0 or current.returncode != 0:
        return None
    live: dict[str, str] = {}
    scope = ""
    for line in custom.stdout.splitlines():
        if line in POWER_SECTIONS:
            scope = POWER_SECTIONS[line]
        elif scope != "" and line.startswith(" "):
            setting, _, value = line.strip().rpartition(" ")
            live[f"{scope} {setting.strip()}"] = value
    live["-a disablesleep"] = "0"
    for line in current.stdout.splitlines():
        setting, _, value = line.strip().partition("\t")
        if setting == "SleepDisabled":
            live["-a disablesleep"] = value.strip()
    return live


def sync_power() -> None:
    before = read_power()
    if before is None:
        not_landed.append("power settings: pmset could not read them")
        return
    # A setting for a power source this Mac lacks, such as a battery, does not apply here.
    scopes = {"-a"} | {key.split(" ")[0] for key in before}
    role_settings = {**POWER_SETTINGS["every Mac"], **POWER_SETTINGS[threeway.machine_role()]}
    wanted = {key: value for key, value in role_settings.items() if key.split(" ")[0] in scopes}
    local = {key: before[key] for key in wanted if key in before}
    recorded = None if options.adopt else threeway.load_base(POWER_BASE)
    base = None if recorded is None else threeway.strings(recorded)
    merged = threeway.merge_unbased(local, wanted) if base is None else threeway.merge(base, local, wanted)
    updates, _ = threeway.changes(local, merged)

    if options.dry_run:
        for key, value in updates.items():
            print(f"would run pmset {key} {value}")
        return

    for key, value in updates.items():
        scope, setting = key.split(" ")
        subprocess.run(["sudo", "pmset", scope, setting, value], capture_output=True, text=True, check=False)
    after = read_power() if len(updates) > 0 else before
    after = before if after is None else after
    missed = [key for key, value in updates.items() if after.get(key) != value]
    not_landed.extend(f"power setting {key}: wrote {updates[key]}, reads back {after.get(key, 'nothing')}" for key in missed)
    threeway.log_applied("power", "pmset", {key: value for key, value in updates.items() if key not in missed})
    threeway.save_base(POWER_BASE, settled(local, merged, missed))


sync_login_items()
sync_default_apps()
sync_dock()
sync_night_shift()
if options.power:
    sync_power()
if not options.dry_run:
    threeway.report_put_back()

if len(not_landed) > 0:
    print(f"{len(not_landed)} settings did not land; the next run tries each again:", file=sys.stderr)
    for line in not_landed:
        print(f"  {line}", file=sys.stderr)
    sys.exit(1)
