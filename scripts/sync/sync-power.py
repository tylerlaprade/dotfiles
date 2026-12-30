#!/opt/homebrew/bin/python3
"""Applies this Mac's role's power settings, from scripts/setup/power-settings.conf, with pmset, merged three ways like
the settings syncs (see threeway.py), so a setting changed here stays. They need sudo, which can ask the person at the
Mac, so install.sh runs this apart from the steps that take turns with the daily sync, and the daily sync never runs
it. Every change runs under one sudo, which, while sudo needs Tyler, waits on him through needs-you.

  --adopt    put back every power setting for this Mac's role
  --dry-run  print what would be run and change nothing
"""

from __future__ import annotations

import argparse
import plistlib
import shlex
import subprocess
import sys
from pathlib import Path

import threeway

POWER_SETTINGS_FILE = (
    Path(__file__).absolute().parent.parent / "setup" / "power-settings.conf"
)
EVERY_MAC = "*"
POWER_SECTIONS = {"Battery Power:": "-b", "AC Power:": "-c"}
POWER_BASE = "power-settings"
NEEDS_YOU = Path(__file__).absolute().parent.parent / "bin" / "needs-you.sh"
# needs-you's status for a step Tyler left for later, such as by closing its tab.
LATER = 75


class Options(argparse.Namespace):
    undo: Path | None = None
    adopt: bool = False
    dry_run: bool = False


def read_power() -> dict[str, str] | None:
    custom = subprocess.run(
        ["pmset", "-g", "custom"], capture_output=True, text=True, check=False
    )
    current = subprocess.run(
        ["pmset", "-g"], capture_output=True, text=True, check=False
    )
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
    if len(live) == 0 or "System-wide power settings:" not in current.stdout:
        return None
    live["-a disablesleep"] = "0"
    for line in current.stdout.splitlines():
        fields = line.split()
        if fields[:1] == ["SleepDisabled"]:
            if fields[1:] not in (["0"], ["1"]):
                return None
            live["-a disablesleep"] = fields[1]
    return live


def read_role_settings(role: str) -> dict[str, str]:
    """The settings of the role and of every Mac, keyed "<pmset scope> <setting>", the role's own taking precedence."""
    table: dict[str, dict[str, str]] = {}
    for line in POWER_SETTINGS_FILE.read_text().splitlines():
        if line.strip() != "" and not line.startswith("#"):
            line_role, scope, setting, value = line.split()
            table.setdefault(line_role, {})[f"{scope} {setting}"] = value
    return {**table.get(EVERY_MAC, {}), **table.get(role, {})}


def as_root(command: list[str]) -> list[str]:
    with_sudo = ["sudo", *command]
    if (
        subprocess.run(
            ["sudo", "-n", "true"], capture_output=True, check=False
        ).returncode
        == 0
    ):
        return with_sudo
    where = subprocess.run(
        [str(NEEDS_YOU), "--where"], capture_output=True, text=True, check=True
    ).stdout.strip()
    return (
        with_sudo
        if where == "nowhere"
        else [str(NEEDS_YOU), "Approve sudo: power settings", *with_sudo]
    )


def apply(before: dict[str, str], updates: dict[str, str]) -> tuple[list[str], bool]:
    if len(updates) == 0:
        return [], False
    for key, value in updates.items():
        if key not in before or not before[key].isdecimal() or not value.isdecimal():
            sys.exit("power settings: missing or unsupported value")
        threeway.backup_setting("power", "pmset", key, before[key], value)
    writes = "; ".join(
        shlex.join(["pmset", *key.split(" "), value]) for key, value in updates.items()
    )
    written = subprocess.run(
        as_root(["/bin/sh", "-c", writes]),
        capture_output=True,
        text=True,
        check=False,
    )
    after = read_power()
    missed = [
        key
        for key, value in updates.items()
        if after is None or after.get(key) != value
    ]
    return missed, written.returncode == LATER


def undo(path: Path, current: dict[str, str]) -> None:
    record: dict[str, object] = plistlib.loads(
        path.read_bytes(), fmt=plistlib.FMT_BINARY
    )
    key = record["key"]
    before = record.get("before")
    if (
        not isinstance(key, str)
        or not isinstance(before, str)
        or record["kind"] != "power"
        or record["target"] != "pmset"
        or record["present"] is not True
        or key not in current
        or current[key] != record["after"]
    ):
        sys.exit("power settings: invalid undo record or setting changed")
    missed, later = apply(current, {key: before})
    if len(missed) > 0:
        if later:
            sys.exit(LATER)
        sys.exit("power settings: undo readback failed")


def main() -> None:
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--undo", type=Path)
    mode.add_argument("--adopt", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    options = parser.parse_args(namespace=Options())
    if options.undo is not None and options.dry_run:
        parser.error("--undo cannot be combined with --dry-run")
    before = read_power()
    if before is None:
        sys.exit("power settings: pmset could not read them")
    if options.undo is not None:
        undo(options.undo, before)
        return
    # A setting for a power source this Mac lacks, such as a battery, does not apply here.
    scopes = {"-a"} | {key.split(" ")[0] for key in before}
    role_settings = read_role_settings(threeway.machine_role())
    wanted = {
        key: value
        for key, value in role_settings.items()
        if key.split(" ")[0] in scopes
    }
    local = {key: before[key] for key in wanted if key in before}
    recorded = None if options.adopt else threeway.load_base(POWER_BASE)
    base = (
        None
        if recorded is None
        else threeway.Sides(
            threeway.strings(recorded.live), threeway.strings(recorded.repo)
        )
    )
    targets = threeway.merge(base, local, wanted)
    updates, _ = threeway.changes(local, targets.live)

    if options.dry_run:
        for key in updates:
            print(f"would run pmset {key}")
        return

    missed, left_for_later = apply(before, updates)
    threeway.log_applied(
        "power",
        "pmset",
        dict.fromkeys((key for key in updates if key not in missed), "updated"),
    )
    threeway.save_base(POWER_BASE, targets.landed(local, missed))
    if len(missed) > 0 and left_for_later:
        print(
            f"{len(missed)} power settings wait: you closed the tab that asked for sudo; the next run asks again",
            file=sys.stderr,
        )
        sys.exit(LATER)
    if len(missed) > 0:
        print(
            f"{len(missed)} power settings did not land; the next run tries each again:",
            file=sys.stderr,
        )
        for key in missed:
            print(
                f"  power setting {key}: readback failed",
                file=sys.stderr,
            )
        sys.exit(1)


if __name__ == "__main__":
    main()
