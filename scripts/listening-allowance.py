#!/opt/homebrew/bin/python3
"""Usage: listening-allowance [--floor PERCENT]

Prints how much of Antigravity's weekly allowance is left and when it refills. Exits 1 when less than the floor is
left, 50 percent unless --floor names another, so `listening-allowance && <batch>` starts no batch that would eat into
it. `--floor 0` runs a batch on whatever is left. Exits 1 at any floor when none is left, and 2 when the allowance can't
be read. Reading it spends none of it.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from dataclasses import dataclass
from datetime import datetime
from typing import cast

AGY = ("agy", "usage", "--json")
WEEKLY = "gemini-weekly"
DEFAULT_FLOOR = 50.0
FULL = 100.0
READ_LIMIT_SECONDS = 60


class UnreadableAllowanceError(Exception):
    pass


class Arguments(argparse.Namespace):
    floor: float = DEFAULT_FLOOR


@dataclass(frozen=True)
class Allowance:
    percent: float
    refills: datetime


def members(value: object, key: str) -> list[object]:
    found = cast("dict[str, object]", value)[key]
    if not isinstance(found, list):
        raise TypeError(key)
    return cast("list[object]", found)


def weekly_allowance(output: str) -> Allowance:
    try:
        command = cast("dict[str, dict[str, object]]", json.loads(output))["command"]
        [weekly] = [
            limit
            for group in members(command["data"], "groups")
            for limit in map(as_limit, members(group, "buckets"))
            if limit["id"] == WEEKLY
        ]
        return Allowance(
            float(str(weekly["remaining_fraction"])) * FULL,
            datetime.fromisoformat(str(weekly["reset_time"])).astimezone(),
        )
    except (KeyError, TypeError, ValueError) as error:
        raise UnreadableAllowanceError(
            f"agy usage named no single {WEEKLY} limit"
        ) from error


def as_limit(value: object) -> dict[str, object]:
    return cast("dict[str, object]", value)


def read_allowance() -> Allowance:
    try:
        ran = subprocess.run(
            AGY,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            check=False,
            timeout=READ_LIMIT_SECONDS,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        raise UnreadableAllowanceError(str(error)) from error
    if ran.returncode != 0:
        raise UnreadableAllowanceError(
            f"agy usage exited {ran.returncode}: {ran.stderr.strip()}"
        )
    return weekly_allowance(ran.stdout)


def percentage(text: str) -> float:
    value = float(text)
    if not 0 <= value <= FULL:
        raise argparse.ArgumentTypeError(f"{text} is not from 0 to 100")
    return value


def main() -> int:
    parser = argparse.ArgumentParser(
        prog="listening-allowance",
        description="Check Antigravity's weekly allowance before a batch of listening.",
    )
    _ = parser.add_argument(
        "--floor",
        type=percentage,
        default=DEFAULT_FLOOR,
        metavar="PERCENT",
        help="refuse below this much left (default: %(default)g; 0 overrides)",
    )
    floor = parser.parse_args(namespace=Arguments()).floor
    try:
        allowance = read_allowance()
    except UnreadableAllowanceError as error:
        print(
            f"listening-allowance: can't tell what's left, so start no batch: {error}",
            file=sys.stderr,
        )
        return 2
    print(
        f"{allowance.percent:.1f}% of Antigravity's weekly allowance is left; it refills {allowance.refills:%b %-d at %H:%M %Z}."
    )
    if allowance.percent <= 0:
        print(
            "listening-allowance: none is left, so start no batch until it refills.",
            file=sys.stderr,
        )
        return 1
    if allowance.percent < floor:
        print(
            f"listening-allowance: that is below the {floor:g}% floor, so start no batch. --floor 0 overrides it.",
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
