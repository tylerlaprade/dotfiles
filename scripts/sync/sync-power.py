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
    live["-a disablesleep"] = "0"
    for line in current.stdout.splitlines():
        setting, _, value = line.strip().partition("\t")
        if setting == "SleepDisabled":
            live["-a disablesleep"] = value.strip()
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


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--adopt", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    options = parser.parse_args(namespace=Options())
    before = read_power()
    if before is None:
        sys.exit("power settings: pmset could not read them")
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
        for key, value in updates.items():
            print(f"would run pmset {key} {value}")
        return

    left_for_later = False
    if len(updates) > 0:
        writes = "; ".join(
            shlex.join(["pmset", *key.split(" "), value])
            for key, value in updates.items()
        )
        written = subprocess.run(
            as_root(["/bin/sh", "-c", writes]),
            capture_output=True,
            text=True,
            check=False,
        )
        left_for_later = written.returncode == LATER
    after = read_power() if len(updates) > 0 else before
    after = before if after is None else after
    missed = [key for key, value in updates.items() if after.get(key) != value]
    threeway.log_applied(
        "power",
        "pmset",
        {key: value for key, value in updates.items() if key not in missed},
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
                f"  power setting {key}: wrote {updates[key]}, reads back {after.get(key, 'nothing')}",
                file=sys.stderr,
            )
        sys.exit(1)


if __name__ == "__main__":
    main()
