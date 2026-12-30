#!/usr/bin/python3
# Apple's stable python3 on purpose: macOS Automation/AppData permissions are
# keyed to the interpreter's binary path, and Homebrew uv/python move to a new
# Cellar path on every release, re-triggering the permission prompt each time.
"""Two-way sync of macOS defaults using per-domain files.

Each tracked domain gets its own JSON file under scripts/setup/macos-defaults/.
Direction is decided per key by a three-way merge against the state recorded
at the last run (see threeway.py): a change made on either Mac reaches the repo
and then the other Mac, a verified removal can reach the other side, and when
both changed a key the newer change wins. A domain written as host:<name> in
the config is per-host (defaults -currentHost).

Every change written to this Mac is read back. A change that did not land is
listed, stays pending for retry, and makes the script exit 1.

Called by sync-dotfiles.sh (LaunchAgent: at login and daily).
  --adopt    fresh machine: write every repo value to the system, record that
             as the base, and export nothing
  --seed     record this Mac's settings and the repo's as they stand as the
             base, changing neither, so only changes made after it carry: for
             a Mac whose own settings were kept apart from the repo until now
  --dry-run  print what would be written to the system and to the repo, and
             change nothing
  --confirm-default-apps
             also make the default app changes that wait for the person at the
             Mac, who answers a macOS dialog for each one
"""

from __future__ import annotations

import argparse
import fnmatch
import functools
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
from typing import TYPE_CHECKING, Literal, TypedDict, Union, cast
from urllib.parse import quote, unquote, urlparse
from xml.parsers.expat import ExpatError

import private_settings
import threeway

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

UUID_RE = re.compile(
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
)
SUFFIXED_UUID_RE = re.compile(
    r"^[A-Z]+-[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}(-\d+)?$"
)
ISO_DATETIME_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}")
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
HEX32PLUS_RE = re.compile(r"^[0-9a-fA-F]{32,}$")
EPOCH_SECONDS_MAX = 4_000_000_000
# Apple's own clock (CFAbsoluteTime, NSDate's reference date) counts from 2001, so its times since 2015 start here,
# below where Unix times since 2001 start.
APPLE_CLOCK_2015 = 441_763_200
EPOCH_STRING_RE = re.compile(r"^[1-3]\d{9}(\.\d+)?$")
SIZE_STRING_RE = re.compile(r"^\{-?\d+(\.\d+)?, -?\d+(\.\d+)?\}$")
RECT_STRING_RE = re.compile(
    r"^\{\{-?\d+(\.\d+)?, -?\d+(\.\d+)?\}, \{-?\d+(\.\d+)?, -?\d+(\.\d+)?\}\}$"
)
# Unanchored: catches embedded tokens too ("Bearer eyJ…", JSON-serialized auth blobs)
JWT_RE = re.compile(r"eyJ[A-Za-z0-9_-]{8,}\.eyJ")
SECRET_KEY_RE = re.compile(r"token|secret|passw|credential|api[_-]?key", re.IGNORECASE)
ACCOUNT_RECORD_KEYS = {
    "AccountID",
    "AccountAlternateDSID",
    "AccountDescription",
    "AccountAuthenticationType",
}

PlistValue = Union[
    bool,
    int,
    float,
    str,
    bytes,
    datetime,
    plistlib.UID,
    list["PlistValue"],
    dict[str, "PlistValue"],
]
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
    """A value holding binary data, kept in its own plist file. The digest of its value tells two values apart, and
    stays out of the repo's JSON, which names only the file."""

    type: Literal["plist-file"]
    file: str
    sha256: str


class DatetimeEntry(TypedDict):
    type: Literal["datetime"]
    value: str


Entry = Union[
    BoolEntry,
    IntEntry,
    FloatEntry,
    StringEntry,
    PlistEntry,
    PlistFileEntry,
    DatetimeEntry,
]
Entries = dict[str, Entry]
NumberKind = Literal["int", "float"]


class Options(argparse.Namespace):
    monthly: bool = False
    undo: Path | None = None
    adopt: bool = False
    seed: bool = False
    dry_run: bool = False
    confirm_default_apps: bool = False
    watch_run: bool = False


SCRIPT_DIR = Path(__file__).absolute().parent

parser = argparse.ArgumentParser()
parser.add_argument("--undo", type=Path)
parser.add_argument("--monthly", action="store_true")
parser.add_argument("--adopt", action="store_true")
parser.add_argument("--seed", action="store_true")
parser.add_argument("--dry-run", action="store_true")
parser.add_argument("--confirm-default-apps", action="store_true")
parser.add_argument("--watch-run", action="store_true")
options = parser.parse_args(namespace=Options())

REPO_ROOT = SCRIPT_DIR.parent.parent
SETUP_DIR = REPO_ROOT / "scripts" / "setup"
CONF_PATH = SETUP_DIR / "macos-defaults.conf"
DOMAIN_DIR = SETUP_DIR / "macos-defaults"

if options.monthly and sys.argv[1:] != ["--monthly"]:
    parser.error("--monthly cannot be combined with another mode")

if options.undo is not None and (
    options.adopt
    or options.seed
    or options.dry_run
    or options.confirm_default_apps
    or options.watch_run
):
    parser.error("--undo requires only a record path")

if not CONF_PATH.exists():
    sys.exit(0)

DOMAIN_DIR.mkdir(parents=True, exist_ok=True)


# ---------------------------------------------------------------------------
# Config parsing (unchanged from before)
# ---------------------------------------------------------------------------

apple_whitelist: dict[str, list[str]] = {}
key_whitelists: dict[str, set[str]] = {}
domain_blacklist: set[str] = set()
key_blacklists: dict[str, list[str]] = {}
global_key_blacklist: list[str] = []

with CONF_PATH.open() as f:
    for raw_line in f:
        line = raw_line.strip()
        if line == "" or line.startswith("#"):
            continue

        if line.startswith("only "):
            _, whitelisted_domain, *keys = line.split()
            key_whitelists[whitelisted_domain] = set(keys)
            continue

        if " !" in line:
            domain_part = line[: line.index(" !")]
            pattern_part = line[line.index(" !") :]
            patterns = [
                p.strip().lstrip("!")
                for p in pattern_part.split(" !")
                if p.strip() != ""
            ]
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
raw = subprocess.run(
    ["defaults", "domains"], capture_output=True, text=True, check=False
)
all_domains = [d.strip() for d in raw.stdout.split(",")]

domains_to_export: dict[str, list[str]] = {}
for domain in all_domains:
    if domain.startswith("com.apple."):
        if domain in apple_whitelist:
            domains_to_export[domain] = apple_whitelist[domain]
    elif (
        domain in key_whitelists or (DOMAIN_DIR / f"{domain}.json").is_file()
    ) and not any(fnmatch.fnmatchcase(domain, pattern) for pattern in domain_blacklist):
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


@functools.cache
def installed_bundle_ids() -> frozenset[str]:
    found: set[str] = set()
    for folder in APP_FOLDERS:
        for app in folder.glob("*.app"):
            try:
                info = parse_plist((app / "Contents" / "Info.plist").read_bytes())
            except (OSError, ValueError, ExpatError):
                continue
            bundle_id = (
                info.get("CFBundleIdentifier") if isinstance(info, dict) else None
            )
            if isinstance(bundle_id, str):
                found.add(bundle_id)
    return frozenset(found)


def domain_from_file(file: Path) -> str:
    name = file.stem.replace("--", "/")
    if name.startswith("ByHost."):
        return "host:" + name[len("ByHost.") :]
    return name


# An installed app that has never run has no domain yet; its settings still land, before its first launch.
# Apple's apps keep theirs in sandbox containers, which the sync reaches only when macOS lets it.
carried_app_domains = {
    domain
    for domain in (domain_from_file(file) for file in DOMAIN_DIR.glob("*.json"))
    if not domain.startswith("com.apple.")
    and not any(fnmatch.fnmatchcase(domain, pattern) for pattern in domain_blacklist)
}
for domain in carried_app_domains - domains_to_export.keys():
    if domain in installed_bundle_ids():
        domains_to_export[domain] = key_blacklists.get(domain, [])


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
    """Top-level scalar that's clearly state: timestamps (numeric on Unix's or Apple's clock, or string), UUIDs,
    ISO datetimes, prefixed UUIDs, window-geometry strings (NSRect/NSSize forms)."""
    if isinstance(val, bool):
        return False
    if isinstance(val, (int, float)) and APPLE_CLOCK_2015 < val < EPOCH_SECONDS_MAX:
        return True
    if isinstance(val, str):
        return any(
            pattern.match(val) is not None
            for pattern in (
                UUID_RE,
                SUFFIXED_UUID_RE,
                ISO_DATETIME_RE,
                EPOCH_STRING_RE,
                SIZE_STRING_RE,
                RECT_STRING_RE,
            )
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


def parse_scalar_entry(
    kind: threeway.JSONValue, value: threeway.JSONValue
) -> Entry | None:
    if kind == "bool" and isinstance(value, bool):
        return {"type": "bool", "value": value}
    if kind == "int" and isinstance(value, int) and not isinstance(value, bool):
        return {"type": "int", "value": value}
    if (
        kind == "float"
        and isinstance(value, (int, float))
        and not isinstance(value, bool)
    ):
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
    digest = raw_entry.get("sha256")
    if kind == "plist" and isinstance(value, (list, dict)):
        return {"type": "plist", "value": value}
    if kind == "plist-file" and isinstance(file, str):
        return {
            "type": "plist-file",
            "file": file,
            "sha256": digest if isinstance(digest, str) else "",
        }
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


def stabilize_number(
    key: str, kind: NumberKind, value: float, existing: Entries
) -> Entry:
    """Preserve prior numeric typing/value when effectively identical."""
    entry = existing.get(key)
    if entry is None or (entry["type"] != "int" and entry["type"] != "float"):
        return number_entry(kind, value)

    old_value = (
        round(entry["value"], 9)
        if entry["type"] == "float" and isinstance(entry["value"], float)
        else entry["value"]
    )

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
        return ["defaults", "-currentHost"], domain[len("host:") :]
    return ["defaults"], domain


def read_system_domain(domain: str) -> dict[str, PlistValue] | None:
    command, name = defaults_command(domain)
    raw = subprocess.run(
        [*command, "export", name, "-"], capture_output=True, check=False
    )
    if raw.returncode != 0:
        return None
    try:
        exported = parse_plist(raw.stdout)
    except (ValueError, ExpatError):
        return None
    return exported if isinstance(exported, dict) else None


def is_untracked(key: str, blacklist: list[str]) -> bool:
    return (
        any(fnmatch.fnmatch(key, pat) for pat in blacklist)
        or SECRET_KEY_RE.search(key) is not None
    )


def is_uncarried_value(val: PlistValue) -> bool:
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


def binary_digest(contents: dict[str, PlistValue]) -> str:
    return hashlib.sha256(plistlib.dumps(contents, fmt=plistlib.FMT_XML)).hexdigest()


# This Mac's binary values from the last export, by their plist file, which is written into the repo only when the
# merge carries this Mac's value there.
exported_binaries: dict[str, dict[str, PlistValue]] = {}


def export_container(
    domain: str, key: str, val: list[PlistValue] | dict[str, PlistValue]
) -> Entry:
    if has_bytes(val):
        file = f"macos-plists/{domain_file_name(domain)}.{key}.plist"
        exported_binaries[file] = {key: val}
        return {"type": "plist-file", "file": file, "sha256": binary_digest({key: val})}
    normalized = normalize_plist_value(val)
    if not isinstance(normalized, (list, dict)):
        raise TypeError(f"{key} normalized to {normalized!r}")
    return {"type": "plist", "value": normalized}


def export_entry(
    domain: str,
    key: str,
    val: float | str | datetime | list[PlistValue] | dict[str, PlistValue],
    existing: Entries,
) -> Entry:
    if isinstance(val, (bool, int, float, str)):
        return export_scalar(key, val, existing)
    if isinstance(val, (list, dict)):
        return export_container(domain, key, val)
    return {"type": "datetime", "value": val.isoformat()}


def no_entries() -> Entries:
    return {}


def export_domain(
    domain: str, blacklist: list[str], existing: Entries, recorded: Entries
) -> Entries | None:
    """The domain's tracked entries, which may be none, or None when this Mac has no such domain.
    `defaults export` prints an empty domain for a missing or unreadable one.
    A key whose value the sync never carries, such as a timestamp or an email address, keeps its entry in recorded,
    so such a value does not read as the key's removal."""
    exported = read_system_domain(domain)
    if exported is None or len(exported) == 0:
        return None

    entries: Entries = {}
    whitelist = key_whitelists.get(domain)
    private = private_settings.names(domain)
    for key in sorted(exported):
        if key in private:
            continue
        if whitelist is not None and key not in whitelist:
            continue
        val = exported[key]
        if is_untracked(key, blacklist):
            continue
        if isinstance(val, (bytes, plistlib.UID)) or is_uncarried_value(val):
            if key in recorded:
                entries[key] = recorded[key]
            continue
        entries[key] = export_entry(domain, key, val, existing)

    return entries


not_landed: list[str] = []
DEFAULTS_DIAGNOSTIC_PREFIX = re.compile(
    r"(?m)^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}\.\d+ defaults\[\d+:\d+\][ \t]*"
)
REFUSED_WRITES = threeway.base_path("refused-defaults-writes")


def previous_refusals() -> dict[str, str]:
    if not options.watch_run or options.adopt or options.seed or options.dry_run:
        return {}
    try:
        recorded = threeway.read_json_object(REFUSED_WRITES)
        return {} if recorded is None else threeway.strings(recorded)
    except ValueError:
        return {}


prior_refusals = previous_refusals()
current_refusals: dict[str, str] = {}


def run_defaults(args: list[str]) -> str | None:
    """Run a defaults command, returning why it failed, or None. No sudo retry:
    defaults run as root writes to root's preference domain, not the user's."""
    result = subprocess.run(args, capture_output=True, text=True, check=False)
    if result.returncode == 0:
        return None
    reason = DEFAULTS_DIAGNOSTIC_PREFIX.sub("", result.stderr).strip()
    return reason if reason != "" else f"exit status {result.returncode}"


def import_plist_value(
    command: list[str], name: str, key: str, value: object
) -> str | None:
    with tempfile.NamedTemporaryFile(suffix=".plist", delete=False) as tmp:
        plistlib.dump({key: value}, tmp, fmt=plistlib.FMT_XML)
        tmp_path = Path(tmp.name)
    refusal = run_defaults([*command, "import", name, str(tmp_path)])
    tmp_path.unlink()
    return refusal


DEFAULTS_FLAGS: dict[type[object], str] = {
    bool: "-bool",
    int: "-int",
    float: "-float",
    str: "-string",
}
SHOWN_LENGTH = 80


def entry_value(key: str, entry: Entry) -> PlistValue:
    if entry["type"] == "plist-file":
        contents = parse_plist((SETUP_DIR / entry["file"]).read_bytes())
        if (
            not isinstance(contents, dict)
            or set(contents) != {key}
            or binary_digest(contents) != entry["sha256"]
        ):
            raise ValueError("Missing or changed binary preference")
        return contents[key]
    return cast("PlistValue", entry["value"])


def set_preference(
    domain: str, key: str, value: object, expected: object = threeway.ABSENT
) -> str | None:
    current = read_system_domain(domain)
    if current is None or (
        len(current) == 0 and domain in all_domains and options.undo is None
    ):
        return "could not read preferences"
    if expected is not threeway.ABSENT:
        verify_undo(current.get(key), expected)
    elif (
        value is None
        and key in current
        and (
            isinstance(current[key], (bytes, plistlib.UID))
            or is_uncarried_value(current[key])
        )
    ):
        return "excluded preference"
    threeway.backup_setting(
        "macos-defaults", domain, key, current.get(key, threeway.ABSENT), value
    )
    command, name = defaults_command(domain)
    if value is None:
        return run_defaults([*command, "delete", name, key])
    flag = DEFAULTS_FLAGS.get(type(value))
    if flag is None:
        return import_plist_value(command, name, key, value)
    text = str(value).lower() if isinstance(value, bool) else str(value)
    return run_defaults([*command, "write", name, key, flag, text])


def same_number(entry: BoolEntry | IntEntry | FloatEntry, live: PlistValue) -> bool:
    if isinstance(live, bool) or entry["type"] == "bool":
        return (
            isinstance(live, bool)
            and entry["type"] == "bool"
            and live == entry["value"]
        )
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


def write_default(
    domain: str, key: str, entry: Entry, before: Entry | None
) -> str | None:
    operation = json.dumps([domain, key, before, entry], sort_keys=True)
    fingerprint = hashlib.sha256(operation.encode()).hexdigest()
    refusal = prior_refusals.get(fingerprint)
    if refusal is None:
        refusal = set_preference(domain, key, entry_value(key, entry))
    if refusal is not None:
        current_refusals[fingerprint] = refusal
    return refusal


def apply_domain(
    domain: str, entries: Entries, removals: list[str], before: Entries
) -> set[str]:
    """Write entries and remove keys with `defaults`, then read each back. Returns the keys that did not land."""
    refusals = {
        key: write_default(domain, key, entry, before.get(key))
        for key, entry in entries.items()
        if entry["type"] != "datetime"
    }
    removal_refusals = {key: set_preference(domain, key, None) for key in removals}
    exported = read_system_domain(domain)
    live: dict[str, PlistValue] = {} if exported is None else exported
    missed: set[str] = set()
    for key, refusal in refusals.items():
        entry = entries[key]
        if refusal is not None:
            not_landed.append(f"{domain} {key}: defaults refused it: {refusal}")
        elif not reads_back(entry, key, live.get(key)):
            read = "nothing" if key not in live else shown(live[key])
            not_landed.append(
                f"{domain} {key}: wrote {shown(displayed_value(entry))}, reads back {read}"
            )
        else:
            continue
        missed.add(key)
    for key, refusal in removal_refusals.items():
        if refusal is not None:
            not_landed.append(
                f"{domain} {key}: defaults refused to remove it: {refusal}"
            )
        elif exported is None or key in live:
            not_landed.append(f"{domain} {key}: removal could not be verified")
        else:
            continue
        missed.add(key)
    return missed


def domain_file_name(domain: str) -> str:
    # Slash-containing domains (com.apple.LaunchServices/...) must not create subdirs
    return domain.replace("/", "--").replace("host:", "ByHost.")


def domain_path(domain: str) -> Path:
    return DOMAIN_DIR / f"{domain_file_name(domain)}.json"


def repo_binary_digest(file: str) -> str:
    try:
        contents = parse_plist((SETUP_DIR / file).read_bytes())
    except (OSError, ValueError, ExpatError):
        return ""
    return binary_digest(contents) if isinstance(contents, dict) else ""


def read_domain_file(domain: str) -> Entries | None:
    path = domain_path(domain)
    raw_entries = threeway.read_json_object(path)
    if raw_entries is None:
        if path.exists():
            raise ValueError(f"{path}: expected a JSON object")
        return None
    entries = tracked(domain, parse_entries(raw_entries))
    for entry in entries.values():
        if entry["type"] == "plist-file":
            entry["sha256"] = repo_binary_digest(entry["file"])
    return entries


def stored(entry: Entry) -> Entry | dict[str, str]:
    if entry["type"] == "plist-file":
        return {"type": "plist-file", "file": entry["file"]}
    return entry


def write_domain_file(domain: str, entries: Entries, repo_entries: Entries) -> None:
    """Writes the domain's file, and the plist file of each binary value this Mac carries to the repo."""
    for key, entry in entries.items():
        if entry["type"] != "plist-file" or entry == repo_entries.get(key):
            continue
        path = SETUP_DIR / entry["file"]
        path.parent.mkdir(parents=True, exist_ok=True)
        data = plistlib.dumps(exported_binaries[entry["file"]], fmt=plistlib.FMT_XML)
        threeway.replace_file(path, threeway.contents(path), data)
        threeway.record_written(path)
    threeway.write_json(
        domain_path(domain), {key: stored(entry) for key, entry in entries.items()}
    )


# ---------------------------------------------------------------------------
# Two-way sync — per key, three-way against the last reconciled state
# ---------------------------------------------------------------------------


applied_domains: set[str] = set()


def base_name(domain: str) -> str:
    return f"macos-defaults/{domain_file_name(domain)}"


def load_domain_base(domain: str) -> threeway.Sides[Entry] | None:
    base = threeway.load_base(base_name(domain))
    if base is None:
        return None
    try:
        return threeway.Sides(
            tracked(domain, parse_entries(base.live)),
            tracked(domain, parse_entries(base.repo)),
        )
    except (TypeError, ValueError):
        return None


def tracked(domain: str, entries: Entries) -> Entries:
    whitelist = key_whitelists.get(domain)
    blacklist = global_key_blacklist + domains_to_export[domain]
    private = private_settings.names(domain)
    return {
        k: v
        for k, v in entries.items()
        if k not in private
        and (whitelist is None or k in whitelist)
        and not is_untracked(k, blacklist)
    }


def displayed_value(entry: Entry) -> object:
    if entry["type"] == "plist-file":
        return entry
    return entry["value"]


def displayed(entries: Entries) -> dict[str, object]:
    return {key: displayed_value(entry) for key, entry in entries.items()}


def write_to_system(
    domain: str, updates: Entries, removals: list[str], before: Entries
) -> set[str]:
    """Returns the keys that did not land."""
    if len(updates) == 0 and len(removals) == 0:
        return set()
    if options.dry_run:
        for key, entry in updates.items():
            print(
                f"would write {domain} {key} = {json.dumps(displayed_value(entry), sort_keys=True)}"
            )
        for key in removals:
            print(f"would remove {domain} {key}")
        return set()
    missed = apply_domain(domain, updates, removals, before)
    landed = {
        key: entry
        for key, entry in updates.items()
        if key not in missed and entry["type"] != "datetime"
    }
    removed = [key for key in removals if key not in missed]
    if len(landed) > 0 or len(removed) > 0:
        applied_domains.add(domain)
    threeway.log_applied("macos-defaults", domain, landed, removed)
    return missed


def preview_repo(
    what: str, repo: Mapping[str, object], carried: Mapping[str, object]
) -> None:
    """Prints what a dry run would carry to the repo."""
    updates, removals = threeway.changes(repo, carried)
    for key, value in updates.items():
        print(
            f"would carry {what} {key} = {json.dumps(value, sort_keys=True)} to the repo"
        )
    for key in removals:
        print(f"would remove {what} {key} from the repo")


for domain in (
    sorted(domains_to_export) if options.undo is None and not options.monthly else ()
):
    blacklist = global_key_blacklist + domains_to_export[domain]
    repo_entries = read_domain_file(domain)

    if options.adopt:
        if repo_entries is not None:
            current = read_system_domain(domain)
            updates = {
                key: entry
                for key, entry in repo_entries.items()
                if current is None or not reads_back(entry, key, current.get(key))
            }
            missed = write_to_system(domain, updates, [], {})
            if not options.dry_run:
                after = (
                    export_domain(domain, blacklist, repo_entries, repo_entries)
                    if len(missed) > 0
                    else None
                )
                agreed = threeway.Sides(repo_entries, repo_entries)
                threeway.save_base(
                    base_name(domain),
                    agreed.landed({} if after is None else after, missed),
                )
        continue

    repo = no_entries() if repo_entries is None else repo_entries
    base = load_domain_base(domain)
    recorded = no_entries() if base is None else base.live
    local_entries = export_domain(domain, blacklist, {**repo, **recorded}, recorded)
    if (
        local_entries is None
        and base is None
        and domain in carried_app_domains
        and domain in installed_bundle_ids()
    ):
        local_entries = no_entries()
    if local_entries is None:
        # The domain is not on this Mac, as for an app it lacks, or its export failed. The file and the base stay, so
        # a repo change still lands once the domain appears.
        continue
    if options.seed:
        threeway.save_base(base_name(domain), threeway.Sides(local_entries, repo))
        continue

    targets = threeway.merge(
        base,
        local_entries,
        repo,
        can_remove=repo_entries is not None and len(local_entries) > 0,
    )
    updates, removals = threeway.changes(local_entries, targets.live)
    missed = write_to_system(domain, updates, removals, local_entries)
    if options.dry_run:
        preview_repo(domain, displayed(repo), displayed(targets.repo))
        continue
    landed = targets.landed(local_entries, missed)
    if len(updates) + len(removals) > len(missed):
        # Read back how the system stored what it accepted, so the next run does not take that for a change made here.
        accepted = export_domain(domain, blacklist, landed.live, landed.live)
        if accepted is not None:
            landed = threeway.Sides(accepted, landed.repo)
    if targets.repo != repo and (repo_entries is not None or len(targets.repo) > 0):
        write_domain_file(domain, targets.repo, repo)
    threeway.save_base(base_name(domain), landed)

if (
    options.undo is None
    and not options.monthly
    and not options.dry_run
    and not options.seed
    and not options.adopt
):
    if len(current_refusals) == 0:
        REFUSED_WRITES.unlink(missing_ok=True)
    elif current_refusals != prior_refusals:
        REFUSED_WRITES.parent.mkdir(parents=True, exist_ok=True)
        pending = REFUSED_WRITES.with_suffix(".tmp")
        pending.write_text(json.dumps(current_refusals) + "\n")
        pending.replace(REFUSED_WRITES)

# Apps that register their own login item (SMAppService). A SharedFileList
# entry beside that registration opens the app twice, and System Events lists
# the registration itself, so deleting that entry turns launch at login off.
LOGIN_ITEMS_SKIP = {"Hex", "Monologue"}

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
    return subprocess.run(
        ["osascript", "-e", script], capture_output=True, text=True, check=False
    )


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
            raise TypeError(
                f"{LOGIN_ITEMS_PATH}: expected a name and path, found {item!r}"
            )
        tracked[path] = name
    return tracked


def read_live_login_items() -> dict[str, str] | None:
    """Tracked path→name on this Mac. None if unread."""
    raw = run_osascript(LOGIN_ITEMS_READ)
    if raw.returncode != 0:
        return None
    if raw.stdout.strip() == "":
        return {}
    lines = raw.stdout.removesuffix("\n").split("\n")
    if len(lines) % 2 != 0 and lines[-1] == "":
        lines.pop()
    if len(lines) % 2 != 0:
        return None
    tracked: dict[str, str] = {}
    for name, path in zip(lines[0::2], lines[1::2]):
        if name == "":
            continue
        if path == "" or not Path(path).exists():
            app = path if path != "" else "(none)"
            print(
                f"login item {name}: its app {app} is not on this Mac, so the sync leaves it out"
            )
            continue
        if (
            name in LOGIN_ITEMS_SKIP
            or Path(path).name.removesuffix(".app") in LOGIN_ITEMS_SKIP
        ):
            continue
        tracked[path] = name
    return tracked


def is_installed(path: str) -> bool:
    return Path(path).expanduser().exists()


def keep_uninstalled(
    local_map: dict[str, str],
    repo_map: dict[str, str],
    base: threeway.Sides[str] | None,
) -> dict[str, str]:
    """An app that is not on this Mac is not a local deletion."""
    local = dict(local_map)
    candidates = dict(repo_map)
    if base is not None:
        candidates.update(base.repo)
        candidates.update(base.live)
    for path, name in candidates.items():
        if path not in local and not is_installed(path):
            local[path] = name
    return local


def write_login_items_file(merged: dict[str, str]) -> None:
    items = [
        {"name": name, "path": path}
        for path, name in sorted(
            merged.items(), key=lambda item: (item[1].lower(), item[0])
        )
    ]
    threeway.write_json(LOGIN_ITEMS_PATH, items)


def add_login_item(path: str) -> subprocess.CompletedProcess[str]:
    escaped = applescript_string(path)
    script = (
        'tell application "System Events" to make login item at end '
        f'with properties {{path:"{escaped}", hidden:false}}'
    )
    return run_osascript(script)


def delete_login_item(path: str) -> subprocess.CompletedProcess[str]:
    escaped = applescript_string(path)
    script = f'tell application "System Events" to delete (first login item whose path is "{escaped}")'
    return run_osascript(script)


def preview_login_items(local_map: dict[str, str], merged: dict[str, str]) -> None:
    for path in sorted(set(local_map) - set(merged)):
        print(f"would remove login item {local_map[path]}")
    for path in sorted(set(merged) - set(local_map)):
        if is_installed(path):
            print(f"would add login item {merged[path]}")


def apply_login_items(local_map: dict[str, str], merged: dict[str, str]) -> list[str]:
    """Apply the merge to this Mac and return the items whose change did not land, so it is tried again. An item whose
    app is not on this Mac waits among them, and is added once the app is installed."""
    missed: list[str] = []
    removed: list[str] = []
    for path in sorted(set(local_map) - set(merged)):
        threeway.backup_setting(
            "login-items", "System Events", path, local_map[path], None
        )
        result = delete_login_item(path)
        if result.returncode != 0:
            not_landed.append(
                f"login item {local_map[path]}: not removed: {result.stderr.strip()}"
            )
            missed.append(path)
            continue
        removed.append(path)
    added: dict[str, str] = {}
    for path, name in sorted(merged.items()):
        if path in local_map:
            continue
        if not is_installed(path):
            missed.append(path)
            continue
        threeway.backup_setting(
            "login-items", "System Events", path, threeway.ABSENT, name
        )
        result = add_login_item(path)
        if result.returncode != 0:
            not_landed.append(f"login item {name}: not added: {result.stderr.strip()}")
            missed.append(path)
            continue
        added[path] = name
    if len(added) + len(removed) > 0:
        after = read_live_login_items()
        for path in [*added, *removed]:
            if after is None or after.get(path) != added.get(path):
                missed.append(path)
                not_landed.append("Login item readback differed")
    threeway.log_applied("login-items", "System Events", added, removed)
    return missed


def sync_login_items() -> None:
    local_map = read_live_login_items()
    if local_map is None:
        print(
            "login items: could not read the live list; leaving the repo file alone",
            file=sys.stderr,
        )
        return
    repo_map = read_login_items_file()
    recorded = None if options.adopt else threeway.load_base(LOGIN_ITEMS_BASE)
    base = (
        None
        if recorded is None
        else threeway.Sides(
            threeway.strings(recorded.live), threeway.strings(recorded.repo)
        )
    )
    if options.seed:
        threeway.save_base(LOGIN_ITEMS_BASE, threeway.Sides(local_map, repo_map))
        return
    comparable = keep_uninstalled(local_map, repo_map, base)
    targets = threeway.merge(
        base, comparable, repo_map, can_remove=LOGIN_ITEMS_PATH.is_file()
    )
    if threeway.machine_role() == "agent":
        for path in targets.live.keys() | targets.repo.keys() | repo_map.keys():
            if Path(path).name == "Discord.app":
                targets.live.pop(path, None)
                if path in repo_map:
                    targets.repo[path] = repo_map[path]
                else:
                    targets.repo.pop(path, None)

    if options.dry_run:
        preview_login_items(local_map, targets.live)
        preview_repo("login item", repo_map, targets.repo)
        return

    missed = apply_login_items(local_map, targets.live)
    if targets.repo != repo_map:
        write_login_items_file(targets.repo)
    threeway.save_base(LOGIN_ITEMS_BASE, targets.landed(local_map, missed))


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
    temporary = subprocess.run(
        ["getconf", "DARWIN_USER_TEMP_DIR"], capture_output=True, text=True, check=True
    )
    digest = hashlib.sha256(source.read_bytes()).hexdigest()[:16]
    tool = Path(temporary.stdout.strip()) / f"dotfiles-{name}-{digest}"
    if tool.exists():
        return tool
    built = subprocess.run(
        ["swiftc", "-O", "-o", str(tool), str(source)],
        capture_output=True,
        text=True,
        check=False,
    )
    if built.returncode != 0:
        print(
            f"{name}: could not build its tool: {built.stderr.strip()}", file=sys.stderr
        )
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
    result = subprocess.run(
        ["launchctl", "managername"], capture_output=True, text=True, check=False
    )
    return result.stdout.strip() == "Aqua"


# macOS records these itself when the default browser or mail app changes, so the sync never sets them.
DERIVED_TYPES = "type com.apple.default-app."


def read_repo_default_apps() -> dict[str, str]:
    repo_raw = threeway.read_json_object(DEFAULT_APPS_PATH)
    if repo_raw is None:
        return {}
    return {
        key: app
        for key, app in threeway.strings(repo_raw).items()
        if not key.startswith(DERIVED_TYPES)
    }


def ask_launch_services(keys: list[str]) -> dict[str, str] | None:
    """The app that opens each key now, lowercased as LaunchServices' own file keeps it."""
    tool = swift_tool("default-apps")
    if tool is None:
        return None
    result = subprocess.run(
        [str(tool), *keys], capture_output=True, text=True, check=False
    )
    if result.returncode != 0:
        print(f"default apps: {result.stderr.strip()}", file=sys.stderr)
        return None
    loaded = threeway.parse_json(result.stdout)
    if not isinstance(loaded, dict):
        return None
    return {key: app.lower() for key, app in threeway.strings(loaded).items()}


def change_wording(key: str, app: str, now: str | None) -> str:
    kind, _, target = key.partition(" ")
    what = (
        f"{target} links" if kind == "scheme" else f"{target.rpartition(' ')[0]} files"
    )
    return f"{what} open with {app} instead of {'no app' if now is None else now}"


def file_to_ledger(changes: list[str]) -> bool:
    host = socket.gethostname().split(".")[0]
    evidence = "\n".join(changes) + (
        f"\n\nWhen Tyler is ready, run {CONFIRM_DEFAULT_APPS} in a terminal on {host}. macOS shows him a dialog on"
        " that Mac's screen for each change, and an answer of Don't Change stays as that Mac's choice."
    )
    summary = f"Default apps on {host} wait for Tyler to confirm: {len(changes)} new"
    command = [
        str(REPO_ROOT / "scripts" / "bin" / "agent-ledger"),
        "feedback",
        "--as",
        "settings sync",
        "--project",
        "dotfiles",
        "--fit-summary",
        "--evidence",
        evidence,
        summary,
    ]
    result = subprocess.run(command, capture_output=True, text=True, check=False)
    if result.returncode != 0:
        print(f"default apps: agent-ledger: {result.stderr.strip()}", file=sys.stderr)
    return result.returncode == 0


def reported_changes() -> list[str]:
    if not DEFAULT_APPS_REPORTED.exists():
        return []
    with DEFAULT_APPS_REPORTED.open() as f:
        loaded = threeway.load_json(f)
    return (
        [change for change in loaded if isinstance(change, str)]
        if isinstance(loaded, list)
        else []
    )


def report_waiting(
    waiting: list[str],
    merged: dict[str, str],
    live: dict[str, str],
    dismissed: list[str],
) -> None:
    """The changes still waiting reach the person at the Mac as one list, and the ledger once each, so they confirm
    them when they choose instead of in a dialog the sync opens. One they dismissed in macOS's dialog goes to the
    ledger again, since a dismissal is not a decision: a change waits until it lands or its entry leaves
    default-apps.json."""
    changes = [change_wording(key, merged[key], live.get(key)) for key in waiting]
    if len(changes) > 0:
        needs_you(
            "Default apps",
            f"Default app changes wait for you to confirm them: {'; '.join(changes)}. When you're ready, run {CONFIRM_DEFAULT_APPS}",
        )
    offered_again = {
        change_wording(key, merged[key], live.get(key)) for key in dismissed
    }
    before = reported_changes()
    reported = [
        change for change in before if change in changes and change not in offered_again
    ]
    new = [change for change in changes if change not in reported]
    if len(new) > 0 and file_to_ledger(new):
        reported.extend(new)
    if sorted(reported) != sorted(before):
        DEFAULT_APPS_REPORTED.parent.mkdir(parents=True, exist_ok=True)
        threeway.write_json(DEFAULT_APPS_REPORTED, sorted(reported))


def save_handlers(key: str, app: str, now: dict[str, str]) -> None:
    threeway.backup_setting(
        "default-apps", "LaunchServices", key, now.get(key, threeway.ABSENT), app
    )
    if key.startswith("scheme "):
        for affected, previous in now.items():
            if affected != key and previous != app:
                threeway.backup_setting(
                    "default-apps", "LaunchServices", affected, previous, app
                )


def confirm_default_apps(
    ready: list[str], merged: dict[str, str], expected: str | None = None
) -> dict[str, bool]:
    """Asks macOS for each change in turn, which shows the person at the Mac a dialog, and returns whether each was
    confirmed. Schemes come first, since confirming a new browser or mail app also changes the types that go with it."""
    if not in_desktop_session():
        not_landed.append(
            f"default apps: {len(ready)} wait for a terminal in this Mac's desktop session, where macOS can ask about them"
        )
        return {}
    tool = swift_tool("default-apps")
    if tool is None:
        return {}
    answers: dict[str, bool] = {}
    for key in sorted(ready, key=lambda key: (not key.startswith("scheme "), key)):
        now = ask_launch_services(
            sorted(merged.keys() | read_repo_default_apps().keys())
        )
        if now is None:
            not_landed.append(f"default app for {key}: could not read handlers")
            continue
        if expected is not None:
            verify_undo(now.get(key), expected)
        if now.get(key) == merged[key].lower():
            answers[key] = True
            continue
        save_handlers(key, merged[key].lower(), now)
        result = subprocess.run(
            [str(tool), "set", key, merged[key]],
            capture_output=True,
            text=True,
            check=False,
        )
        if result.returncode == 0:
            answers[key] = True
        elif result.returncode == NOT_CONFIRMED:
            print(
                f"default app for {key}: not confirmed, so it waits to be offered again: {result.stderr.strip()}"
            )
            answers[key] = False
        else:
            not_landed.append(
                f"default app for {key}: {merged[key]}: {result.stderr.strip()}"
            )
    return answers


@functools.cache
def is_app_installed(bundle_id: str) -> bool:
    return bundle_id.lower() in {found.lower() for found in installed_bundle_ids()}


def sync_default_apps() -> None:
    """default-apps.json names the URL schemes and file types Tyler chose apps for. Any other default is left alone,
    because an app claims schemes and types for itself when it installs or first runs."""
    repo_map = read_repo_default_apps()
    recorded = None if options.adopt else threeway.load_base(DEFAULT_APPS_BASE)
    base = (
        None
        if recorded is None
        else threeway.Sides(
            threeway.strings(recorded.live), threeway.strings(recorded.repo)
        )
    )
    local_map = ask_launch_services(sorted(repo_map))
    if local_map is None:
        not_landed.append("default apps: LaunchServices could not be read")
        return
    # An app that is not on this Mac is not a local change.
    absent = {
        key: app
        for key, app in repo_map.items()
        if key not in local_map and not is_app_installed(app)
    }
    comparable = {**local_map, **absent}
    if options.seed:
        threeway.save_base(DEFAULT_APPS_BASE, threeway.Sides(comparable, repo_map))
        return
    targets = threeway.merge(base, comparable, repo_map, can_remove=False)
    # Where macOS falls back from an app this Mac lacks, as it does to Mail for mailto, the fallback is no choice of
    # Tyler's, so the repo keeps the app for the Macs that have it.
    targets.repo.update(
        {key: app for key, app in repo_map.items() if not is_app_installed(app)}
    )
    merged = targets.live
    pending: list[str] = sorted(
        key
        for key, app in merged.items()
        if comparable.get(key, "").lower() != app.lower()
    )
    ready: list[str] = [key for key in pending if is_app_installed(merged[key])]

    if options.dry_run:
        for key in ready:
            print(f"would ask to open {key} with {merged[key]}")
        preview_repo("default app for", repo_map, targets.repo)
        return

    answers = (
        confirm_default_apps(ready, merged)
        if options.confirm_default_apps and len(ready) > 0
        else {}
    )
    confirmed = [key for key, answer in answers.items() if answer]
    read_back = ask_launch_services(confirmed) if len(confirmed) > 0 else {}
    after = {} if read_back is None else read_back
    landed = {
        key: merged[key] for key in confirmed if after.get(key) == merged[key].lower()
    }
    not_landed.extend(
        f"default app for {key}: {merged[key]} was confirmed, reads back {after.get(key, 'nothing')}"
        for key in confirmed
        if key not in landed
    )
    threeway.log_applied("default-apps", "LaunchServices", landed)
    dismissed = [key for key, answer in answers.items() if not answer]
    report_waiting(
        [key for key in ready if key not in landed], merged, comparable, dismissed
    )

    if targets.repo != repo_map:
        threeway.write_json(DEFAULT_APPS_PATH, targets.repo, sort_keys=True)
    threeway.save_base(
        DEFAULT_APPS_BASE,
        targets.landed(comparable, [key for key in pending if key not in landed]),
    )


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
    if exported is None or (DOCK_APPS not in exported and DOCK_FOLDERS not in exported):
        return None
    apps: list[threeway.JSONValue] = []
    folders: list[threeway.JSONValue] = []
    for key, collected in ((DOCK_APPS, apps), (DOCK_FOLDERS, folders)):
        tiles = exported.get(key)
        if key in exported and not isinstance(tiles, list):
            return None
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
    return {
        key: items
        for key, items in ((DOCK_APPS, apps), (DOCK_FOLDERS, folders))
        if key in exported
    }


def item_path(item: threeway.JSONValue) -> str | None:
    if isinstance(item, str):
        return item
    path = item.get("path") if isinstance(item, dict) else None
    return path if isinstance(path, str) else None


def is_on_this_mac(item: threeway.JSONValue) -> bool:
    path = item_path(item)
    return path is not None and Path(path).expanduser().exists()


def on_this_mac(items: threeway.JSONValue) -> list[threeway.JSONValue]:
    return (
        [item for item in items if is_on_this_mac(item)]
        if isinstance(items, list)
        else []
    )


def with_absent(
    live_items: threeway.JSONValue, repo_items: threeway.JSONValue
) -> list[threeway.JSONValue]:
    """The list with each repo item that is not on this Mac in its place among them, so a change made here keeps the
    other Mac's items in the repo."""
    result = list(live_items) if isinstance(live_items, list) else []
    position = 0
    for item in repo_items if isinstance(repo_items, list) else []:
        path = item_path(item)
        index = next(
            (index for index, kept in enumerate(result) if item_path(kept) == path),
            None,
        )
        if index is not None:
            position = index + 1
        elif not is_on_this_mac(item):
            result.insert(position, item)
            position += 1
    return result


def dock_tile(item: threeway.JSONValue) -> dict[str, threeway.JSONValue]:
    path = Path(str(item_path(item))).expanduser()
    data: dict[str, threeway.JSONValue] = {
        "file-data": {
            "_CFURLString": "file://" + quote(str(path)) + "/",
            "_CFURLStringType": 15,
        },
        "file-label": path.stem,
    }
    if not isinstance(item, dict):
        return {"tile-data": data, "tile-type": "file-tile"}
    data["file-type"] = 2
    data.update({key: item[key] for key in FOLDER_VIEW_KEYS if key in item})
    return {"tile-data": data, "tile-type": "directory-tile"}


def apply_dock(updates: threeway.JSONObject) -> list[str]:
    """Write the Dock's lists, then read each back. Returns the lists that did not land."""
    missed: list[str] = []
    for key, items in updates.items():
        tiles: list[threeway.JSONValue] = (
            [dock_tile(item) for item in items] if isinstance(items, list) else []
        )
        refusal = set_preference("com.apple.dock", key, tiles)
        if refusal is not None:
            not_landed.append(f"the Dock's {key}: defaults refused it: {refusal}")
            missed.append(key)
    after = read_live_dock()
    for key, items in updates.items():
        if key not in missed and (after is None or after.get(key) != items):
            read = "nothing" if after is None else shown(after.get(key))
            not_landed.append(
                f"the Dock's {key}: wrote {shown(items)}, reads back {read}"
            )
            missed.append(key)
    if len(updates) > len(missed):
        applied_domains.add("com.apple.dock")
    threeway.log_applied(
        "dock",
        "com.apple.dock",
        {key: items for key, items in updates.items() if key not in missed},
    )
    return missed


def sync_dock() -> None:
    live = read_live_dock()
    if live is None:
        print(
            "dock: could not read the Dock's settings; leaving them alone",
            file=sys.stderr,
        )
        return
    repo_raw = threeway.read_json_object(DOCK_PATH)
    repo: threeway.JSONObject = {} if repo_raw is None else repo_raw
    if any(not isinstance(items, list) for items in repo.values()):
        raise ValueError("Malformed Dock settings")
    # An app or folder that is not on this Mac is left out here, lands once it is, and keeps its place in the repo.
    usable: dict[str, threeway.JSONValue] = {
        key: on_this_mac(repo[key]) for key in (DOCK_APPS, DOCK_FOLDERS) if key in repo
    }
    recorded = None if options.adopt else threeway.load_base(DOCK_BASE)
    if options.seed:
        threeway.save_base(DOCK_BASE, threeway.Sides(live, usable))
        return
    targets = threeway.merge(recorded, live, usable, can_remove=False)
    carried: threeway.JSONObject = {
        key: with_absent(items, repo.get(key)) for key, items in targets.repo.items()
    }
    updates, _ = threeway.changes(live, targets.live)

    if options.dry_run:
        for key, items in updates.items():
            print(f"would set the Dock's {key} = {json.dumps(items)}")
        preview_repo("the Dock's", repo, carried)
        return

    missed = apply_dock(updates) if len(updates) > 0 else []
    if carried != repo:
        threeway.write_json(DOCK_PATH, carried)
    threeway.save_base(DOCK_BASE, targets.landed(live, missed))


# ---------------------------------------------------------------------------
# Night Shift: its schedule and warmth, which macOS keeps where `defaults` cannot reach
# ---------------------------------------------------------------------------

NIGHT_SHIFT_PATH = SETUP_DIR / "night-shift.json"
NIGHT_SHIFT_BASE = "night-shift"
# night-shift.swift exits with this when Sunset to Sunrise waits for Location Services.
NIGHT_SHIFT_NEEDS_LOCATION = 3


def read_night_shift(tool: Path) -> threeway.JSONObject | None:
    result = subprocess.run(
        [str(tool), "read"], capture_output=True, text=True, check=False
    )
    if result.returncode != 0:
        return None
    loaded = threeway.parse_json(result.stdout)
    if (
        not isinstance(loaded, dict)
        or not {"mode", "from", "to", "strength"} <= loaded.keys()
    ):
        return None
    return loaded


def write_night_shift(
    tool: Path,
    local: threeway.JSONObject,
    wanted: threeway.JSONObject,
    updates: threeway.JSONObject,
) -> threeway.JSONObject:
    """Write Night Shift's settings, then read them back. Returns what this Mac holds after."""
    if read_night_shift(tool) != local or not updates.keys() <= local.keys():
        not_landed.append("Night Shift: could not verify previous settings")
        return local
    for key, value in updates.items():
        threeway.backup_setting("night-shift", "CoreBrightness", key, local[key], value)
    written = subprocess.run(
        [str(tool), "write", json.dumps(wanted, sort_keys=True)],
        capture_output=True,
        text=True,
        check=False,
    )
    reread = read_night_shift(tool)
    landed = local if reread is None else reread
    waits_for_location = written.returncode == NIGHT_SHIFT_NEEDS_LOCATION
    if waits_for_location:
        needs_you(
            "Night Shift",
            f"{written.stderr.strip()}: turn on Location Services, and System Services' Setting Time Zone in it",
        )
    for key, value in updates.items():
        if landed.get(key) == value or (key == "mode" and waits_for_location):
            continue
        reason = (
            written.stderr.strip()
            if written.returncode != 0
            else f"reads back {shown(landed.get(key))}"
        )
        not_landed.append(f"Night Shift {key}: wrote {shown(value)}, {reason}")
    threeway.log_applied(
        "night-shift",
        "CoreBrightness",
        {key: value for key, value in updates.items() if landed.get(key) == value},
    )
    return landed


def sync_night_shift() -> None:
    tool = swift_tool("night-shift")
    if tool is None:
        return
    local = read_night_shift(tool)
    if local is None:
        print(
            "night shift: this Mac did not report it; leaving it alone", file=sys.stderr
        )
        return
    repo_raw = threeway.read_json_object(NIGHT_SHIFT_PATH)
    repo: threeway.JSONObject = {} if repo_raw is None else repo_raw
    recorded = None if options.adopt else threeway.load_base(NIGHT_SHIFT_BASE)
    if options.seed:
        threeway.save_base(NIGHT_SHIFT_BASE, threeway.Sides(local, repo))
        return
    targets = threeway.merge(recorded, local, repo, can_remove=False)
    updates, _ = threeway.changes(local, targets.live)

    if options.dry_run:
        for key, value in updates.items():
            print(f"would set Night Shift {key} = {json.dumps(value)}")
        preview_repo("Night Shift", repo, targets.repo)
        return

    landed = (
        write_night_shift(tool, local, targets.live, updates)
        if len(updates) > 0
        else targets.live
    )
    if targets.repo != repo:
        threeway.write_json(NIGHT_SHIFT_PATH, targets.repo, sort_keys=True)
    missed = [key for key, value in updates.items() if landed.get(key) != value]
    threeway.save_base(
        NIGHT_SHIFT_BASE,
        threeway.Sides(landed, threeway.settled(local, targets.repo, missed)),
    )


def verify_undo(current: object, expected: object) -> None:
    if plistlib.dumps([current], fmt=plistlib.FMT_BINARY) != plistlib.dumps(
        [expected], fmt=plistlib.FMT_BINARY
    ):
        raise ValueError("Setting differs from undo record")


def undo_login(key: str, expected: object, before: object) -> None:
    items = read_live_login_items()
    if items is None or not is_installed(key):
        raise ValueError("Login items unavailable")
    verify_undo(items.get(key), expected)
    wanted = dict(items)
    if before is None:
        wanted.pop(key)
    else:
        wanted[key] = str(before)
    if len(apply_login_items(items, wanted)) > 0:
        raise ValueError("Login item write failed")


def undo(path: Path) -> None:
    record = cast(
        "dict[str, PlistValue]",
        plistlib.loads(path.read_bytes(), fmt=plistlib.FMT_BINARY),
    )
    kind, target, key = (str(record[name]) for name in ("kind", "target", "key"))
    before = record["before"] if record["present"] is True else None
    expected = record["after"]
    if kind == "macos-defaults":
        if set_preference(target, key, before, expected) is not None:
            raise ValueError("Preference write failed")
        current = read_system_domain(target)
        if current is None:
            raise ValueError("Preference read failed")
        verify_undo(current.get(key), before)
        applied_domains.add(target)
    elif kind == "login-items":
        undo_login(key, expected, before)
    elif (
        kind == "default-apps" and isinstance(before, str) and isinstance(expected, str)
    ):
        if confirm_default_apps([key], {key: before}, expected).get(key) is not True:
            raise ValueError("Default app write failed")
        verify_undo(ask_launch_services([key]), {key: before})
    elif kind == "night-shift" and isinstance(before, (str, int, float)):
        tool = swift_tool("night-shift")
        if tool is None:
            raise ValueError("Night Shift unavailable")
        local = read_night_shift(tool)
        if local is None:
            raise ValueError("Night Shift read failed")
        verify_undo(local.get(key), expected)
        settings = {**local, key: before}
        verify_undo(write_night_shift(tool, local, settings, {key: before}), settings)
    else:
        sys.exit(
            "No setter available. Restore this setting manually from the saved copy."
        )


if options.monthly:
    not_landed.extend(
        private_settings.sync(
            read_system_domain, set_preference, installed_bundle_ids(), monthly=True
        )
    )
elif options.undo is not None:
    try:
        undo(options.undo)
    except (KeyError, OSError, ValueError, TypeError):
        sys.exit("Undo refused. Check whether the setting changed or is unavailable.")
else:
    sync_login_items()
    sync_default_apps()
    sync_dock()
    sync_night_shift()
    if (
        not (
            options.seed
            or options.dry_run
            or options.adopt
            or options.confirm_default_apps
        )
        and (Path.home() / "Code/dotfiles-private/.git").is_dir()
    ):
        not_landed.extend(
            private_settings.sync(
                read_system_domain, set_preference, installed_bundle_ids()
            )
        )

services = {
    "com.apple.dock": "Dock",
    "com.apple.finder": "Finder",
    "com.apple.systemuiserver": "SystemUIServer",
}
for domain in applied_domains & services.keys():
    subprocess.run(
        ["killall", services[domain]], stderr=subprocess.DEVNULL, check=False
    )

if len(not_landed) > 0:
    print(
        f"{len(not_landed)} settings did not land and remain pending:",
        file=sys.stderr,
    )
    for line in not_landed:
        print(f"  {line}", file=sys.stderr)
    sys.exit(1)
