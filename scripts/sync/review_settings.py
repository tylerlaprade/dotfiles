from __future__ import annotations

import json
import plistlib
import re
import time
from typing import TYPE_CHECKING, cast

import private_settings
import threeway

if TYPE_CHECKING:
    from collections.abc import Iterable
    from pathlib import Path

VISIBLE = re.compile(r"[a-zA-Z][a-zA-Z._0-9-]{0,78}")
PRIVATE = re.compile(
    r"token|secret|passw|credential|email|account|bookmark|cookie|license|auth|session|identifier|uuid|url|path|user.?id|username|keychain|Id$|hash|[0-9]{5}|[a-f0-9]{12}",
    re.IGNORECASE,
)
NOISE = re.compile(
    r"^NS(Window|Nav|Split|Open|Table|Document|Outline)|^SU|^PHG|^WebKit|cache|migrat|telemetry|analytic|timestamp|version|^last|^first|onboard|recent|shown|count|frame|updat.*at|previous_run|posthog|rollout|history|heartbeat|^avatar_|launchtask|launchinfo|lastlaunch|firstlaunch|^ideplatforms|metrics|permission|asked|prompt|acknowledg|seen|^has|answered|install|first_run|_dev_|lastsidebar|snapshot|verified|^nsconstraint|^nsscroll|^nspreferences|^lowerauto|^wbs|^skiploading|^background_color|^shortcuts[.]|^NSForce|^NSTreat|trial|^autoModeEnv|^claudeInChrome",
    re.IGNORECASE,
)
OPTION = re.compile(
    r"shortcut|hotkey|enabled|disabled|theme|appearance|auto|font|size|mode|^show|^hide|^use[A-Z]|^allow|^keep|color|sound|keyboard|dictation|language|spell|notification|layout|button|zoom|style|quality|display|gesture|scroll|launch|sidebar",
    re.IGNORECASE,
)
EXCLUDED = {"reviewed-settings", "listed-settings"}


def safe(name: str) -> bool:
    return VISIBLE.fullmatch(name) is not None and PRIVATE.search(name) is None


def stored_value(path: Path, key: str) -> object:
    if not path.exists():
        return threeway.ABSENT
    contents: object = plistlib.loads(path.read_bytes())
    if not isinstance(contents, dict):
        raise TypeError("Expected a preferences dictionary")
    return cast("dict[str,object]", contents).get(key, threeway.ABSENT)


def preference_matches(path: Path, key: str, entry: threeway.JSONValue) -> bool:
    if not isinstance(entry, dict) or "value" not in entry:
        return False
    if path.parent.name != "macos-defaults" or not path.stem.startswith("com.apple."):
        return False
    home = path.parent.parent.parents[2]
    prefs = (
        home
        / "Library/Containers"
        / path.stem
        / "Data/Library/Preferences"
        / f"{path.stem}.plist"
    )
    try:
        live = stored_value(prefs, key)
        if live is threeway.ABSENT:
            live = stored_value(home / "Library/Preferences" / prefs.name, key)
    except READ_ERRORS:
        return False
    return type(live) is type(entry["value"]) and live == entry["value"]


def report_key(store: str, key: str) -> str:
    if store == "codex-settings" and key.startswith("plugins."):
        return "plugins"
    if store == "us.zoom.xos.Hotkey" and "@" in key:
        return "accountShortcut"
    if store == "login-items" and key == "/Applications/Discord.app":
        return "Discord"
    return key if safe(key) else "private field"


def differences(state: Path) -> set[str]:
    result: set[str] = set()
    for path in state.glob("**/*.json"):
        if path.stem in EXCLUDED or not safe(path.stem) or "undo" in path.parts:
            continue
        record = threeway.read_json_object(path)
        if (
            record is None
            or not isinstance(live := record.get("live"), dict)
            or not isinstance(repo := record.get("repo"), dict)
        ):
            continue
        if path.stem in {
            "hex-vocabulary",
            "default-apps",
            "helix-languages",
        }:
            if live != repo:
                result.add(f"{path.stem}  differs from shared copy")
            continue
        for key in live.keys() | repo.keys():
            if key not in live and preference_matches(path, key, repo.get(key)):
                continue
            if not threeway.same(live, repo, key) and NOISE.search(key) is None:
                name = report_key(path.stem, key)
                result.add(f"{path.stem}  {name}  differs from shared copy")
    return result


def candidates(path: Path, store: str, tracked: set[str]) -> set[str]:
    if path.is_symlink() or not path.is_file() or path.stat().st_size > MAX_BYTES:
        return set()
    try:
        obj: object = (
            plistlib.loads(path.read_bytes())
            if path.suffix == ".plist"
            else json.loads(path.read_bytes())
        )
    except READ_ERRORS:
        return {f"{store}  unreadable preferences"}
    if not isinstance(obj, dict):
        return set()
    known = private_settings.names(store)
    result: set[str] = set()
    for key, value in cast("dict[str,object]", obj).items():
        if key in known:
            if not private_settings.valid(store, key, value):
                result.add(f"{store}  {key}  unrecognized format")
        elif (
            key not in tracked
            and safe(key)
            and NOISE.search(key) is None
            and OPTION.search(key) is not None
        ):
            result.add(f"{store}  {key}  untracked {type(value).__name__}")
    return result


MAX_BYTES = 10_000_000
READ_ERRORS = (OSError, ValueError, TypeError, plistlib.InvalidFileException)
SUPPORT_FILES = (
    "settings.json",
    "config.json",
    "device-prefs.json",
    "Preferences",
    "User/settings.json",
)


def inventory(home: Path, setup: Path, apps: Iterable[tuple[str, str]]) -> set[str]:
    library = home / "Library"
    results = differences(home / ".local/state/dotfiles-sync")
    for store, (file, _) in private_settings.FILES.items():
        results.update(candidates(home / file, store, set()))
    linked = {f.casefold() for f, _ in private_settings.FILES.values()}
    local = private_settings.local_stores(setup / "app-settings.conf")
    for domain, name in filter(lambda app: safe(app[0]) and app[0] not in local, apps):
        shared = threeway.read_json_object(setup / "macos-defaults" / f"{domain}.json")
        tracked = set() if shared is None else set(shared)
        for directory in (
            library,
            library / "Containers" / domain / "Data/Library",
            library / "Group Containers" / domain / "Library",
        ):
            results.update(
                candidates(
                    directory / "Preferences" / f"{domain}.plist", domain, tracked
                )
            )
        if domain == "anomaly.hex":
            continue
        for item in (name, domain):
            for suffix in SUPPORT_FILES:
                path = library / "Application Support" / item / suffix
                if path.relative_to(home).as_posix().casefold() not in linked:
                    results.update(candidates(path, domain, set()))
    return unresolved(
        results | config_candidates(home, setup) | pending(home),
        setup / "app-settings.conf",
    )


WEEK = 7 * 24 * 60 * 60


def pending(home: Path) -> set[str]:
    rows: set[str] = set()
    for store in private_settings.FILES:
        waiting = home / ".local/state/dotfiles-sync/waiting" / store
        if waiting.exists() and time.time() - waiting.stat().st_mtime >= WEEK:
            rows.add(f"{store}  waiting at least seven days for app to close")
        path = home / "Code/dotfiles-private/settings" / f"{store}.json"
        if not path.is_file():
            continue
        try:
            shared = private_settings.read_shared(path)
            raw = private_settings.snapshot(store, lambda _: None)
        except READ_ERRORS:
            rows.add(f"{store}  unreadable settings")
            continue
        if raw is None:
            rows.add(f"{store}  no local file")
            continue
        active = private_settings.selected(store, raw)
        for key in private_settings.names(store):
            if not threeway.same(active, shared, key):
                rows.add(f"{store}  {key}  differs from shared copy")
    return rows


def config_candidates(home: Path, setup: Path) -> set[str]:
    results: set[str] = set()
    for folder in (home / ".config").glob("*"):
        if (
            safe(folder.name)
            and not (setup.parents[1] / ".config" / folder.name).exists()
        ):
            for file in ("settings.json", "config.json", "prefs.json"):
                results.update(candidates(folder / file, folder.name, set()))
    return results


def unresolved(rows: set[str], manifest: Path) -> set[str]:
    if not manifest.is_file():
        return rows
    intended: set[tuple[str, str]] = set()
    for line in manifest.read_text().splitlines():
        if line.startswith("local "):
            _, store, key, reason = line.split(maxsplit=3)
            if reason.strip() == "":
                raise ValueError("Missing reason for local setting")
            intended.update((store, item) for item in key.split(","))
    return {row for row in rows if tuple(row.split("  ", 2)[:2]) not in intended}


def report(rows: set[str], *, reviewed: bool) -> None:
    path = threeway.base_path("reviewed-settings")
    prior = threeway.read_json_object(path)
    previous = set() if prior is None else set(prior)
    for row in sorted(
        row
        for row in rows
        if row not in previous
        or "differs from shared copy" in row
        or "waiting at least" in row
    ):
        print(row)
    if reviewed:
        path.parent.mkdir(parents=True, exist_ok=True)
        threeway.write_json(path, dict.fromkeys(sorted(rows), True))
