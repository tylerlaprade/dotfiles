#!/opt/homebrew/bin/python3
"""Reports installed apps and ~/.config folders whose settings nothing carries to another Mac.

An app counts as carried when the macOS defaults sync tracks its domain (a file in
scripts/setup/macos-defaults/, or a domain blacklisted in macos-defaults.conf) and
it keeps nothing in Application Support, or when scripts/setup/app-settings.conf
says how its settings travel or why they stay. A ~/.config folder counts when
dotfiles links it or app-settings.conf names it. Each new finding goes to the
agent ledger once, as feedback for Bossman; --dry-run only prints the findings.
Called by sync-dotfiles.sh.
"""

from __future__ import annotations

import argparse
import fnmatch
import json
import plistlib
import socket
import subprocess
import sys
from pathlib import Path
from typing import cast

import private_settings
import review_settings

REPO = Path(__file__).absolute().parents[2]
SETUP = REPO / "scripts" / "setup"
HOME = Path.home()
REPORTED = HOME / ".local" / "state" / "dotfiles-sync" / "app-settings-reported.json"
APP_FOLDERS = (Path("/Applications"), HOME / "Applications")


def manifest() -> dict[str, str]:
    named: dict[str, str] = {}
    for line in (SETUP / "app-settings.conf").read_text().splitlines():
        if line.strip() != "" and not line.startswith(("#", "local ")):
            named[line.split()[0]] = line
    return named


def blacklisted_domains() -> list[str]:
    lines = (SETUP / "macos-defaults.conf").read_text().splitlines()
    return [line[1:].strip() for line in lines if line.startswith("!")]


def bundle_identifier(app: Path) -> str | None:
    try:
        info: object = plistlib.loads((app / "Contents" / "Info.plist").read_bytes())
    except OSError, ValueError:
        return None
    if not isinstance(info, dict):
        return None
    bundle_id = cast("dict[str, object]", info).get("CFBundleIdentifier")
    return bundle_id if isinstance(bundle_id, str) else None


def installed_apps(*, include_system: bool = False) -> list[tuple[str, str]]:
    apps: list[tuple[str, str]] = []
    folders = APP_FOLDERS + (
        (
            Path("/System/Applications"),
            Path("/System/Applications/Utilities"),
            Path("/Applications/Utilities"),
        )
        if include_system
        else ()
    )
    for folder in folders:
        for app in sorted(folder.glob("*.app")):
            bundle_id = bundle_identifier(app)
            if bundle_id is not None and (
                include_system or not bundle_id.startswith("com.apple.")
            ):
                apps.append((bundle_id, app.stem))
    return apps


def shortcut_keys(prefs: Path) -> list[str]:
    try:
        values: object = plistlib.loads(prefs.read_bytes())
    except OSError, ValueError:
        return []
    if not isinstance(values, dict):
        return []
    return sorted(
        key
        for key in cast("dict[str, object]", values)
        if "shortcut" in key.lower() or "hotkey" in key.lower()
    )


def app_findings(named: dict[str, str]) -> list[str]:
    tracked = {path.stem for path in (SETUP / "macos-defaults").glob("*.json")}
    blacklist = blacklisted_domains()
    support = HOME / "Library" / "Application Support"
    findings: list[str] = []
    for bundle_id, name in installed_apps():
        prefs = HOME / "Library" / "Preferences" / f"{bundle_id}.plist"
        if bundle_id in named:
            if "account keeps its settings" in named[bundle_id]:
                keys = [
                    key
                    for key in shortcut_keys(prefs)
                    if review_settings.safe(key)
                    and key not in private_settings.names(bundle_id)
                ]
                if len(keys) > 0:
                    findings.append(f"{name} ({bundle_id}): {', '.join(keys)}")
            continue
        places: list[str] = []
        handled = bundle_id in tracked or any(
            fnmatch.fnmatchcase(bundle_id, pattern) for pattern in blacklist
        )
        if prefs.exists() and not handled:
            places.append(f"~/Library/Preferences/{prefs.name}")
        places.extend(
            f"~/Library/Application Support/{folder}"
            for folder in {bundle_id, name}
            if (support / folder).is_dir()
        )
        if len(places) > 0:
            findings.append(f"{name} ({bundle_id}): {', '.join(sorted(places))}")
    return findings


def config_findings(named: set[str]) -> list[str]:
    folder = HOME / ".config"
    if not folder.is_dir():
        return []
    findings: list[str] = []
    for item in sorted(folder.iterdir()):
        label = f"~/.config/{item.name}"
        if (
            item.name.startswith(".")
            or (REPO / ".config" / item.name).exists()
            or label in named
        ):
            continue
        findings.append(label)
    return findings


def report(new: list[str]) -> bool:
    host = socket.gethostname().split(".")[0]
    summary = f"Settings no sync carries on {host}: {len(new)} new"
    evidence = (
        "\n".join(new)
        + "\n\nCarry each one, or name it with the reason it stays in scripts/setup/app-settings.conf."
    )
    command = [
        str(REPO / "scripts" / "bin" / "agent-ledger"),
        "feedback",
        "--as",
        "settings check",
        "--project",
        "dotfiles",
        "--fit-summary",
        "--evidence",
        evidence,
        summary,
    ]
    result = subprocess.run(command, capture_output=True, text=True, check=False)
    if result.returncode != 0:
        print(f"settings check: agent-ledger: {result.stderr.strip()}", file=sys.stderr)
    return result.returncode == 0


class Options(argparse.Namespace):
    dry_run: bool = False
    monthly: bool = False
    reviewed: bool = False


def main() -> None:
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true")
    mode.add_argument("--monthly", action="store_true")
    mode.add_argument("--reviewed", action="store_true")
    options = parser.parse_args(namespace=Options())
    if options.monthly or options.reviewed:
        review_settings.report(
            review_settings.inventory(HOME, SETUP, installed_apps(include_system=True)),
            reviewed=options.reviewed,
        )
        return
    dry_run = options.dry_run
    named = manifest()
    findings = app_findings(named) + config_findings(set(named))
    for finding in findings:
        print(f"settings not carried: {finding}")
    if dry_run:
        return
    loaded: object = json.loads(REPORTED.read_text()) if REPORTED.exists() else []
    reported = (
        {item for item in cast("list[object]", loaded) if isinstance(item, str)}
        if isinstance(loaded, list)
        else set[str]()
    )
    new = [finding for finding in findings if finding not in reported]
    if len(new) > 0 and report(new):
        REPORTED.parent.mkdir(parents=True, exist_ok=True)
        REPORTED.write_text(json.dumps(sorted(reported | set(new)), indent=2) + "\n")


if __name__ == "__main__":
    main()
