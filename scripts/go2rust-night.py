#!/opt/homebrew/bin/python3
"""Usage: go2rust-night.py

Runs go2rust's Apple silicon checks on a fresh copy of its master until 2:30 AM, with tools/mac_night.py there, and
tells the session that looks after go2rust's checks only when something failed or the night didn't finish. A night that
finds the Mac busy, its swap nearly full or 2:30 already past is skipped, with one line saying why. Logs and the record
of what passed are in ~/.local/state/go2rust-night.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
import uuid
from contextlib import contextmanager
from datetime import datetime, time
from pathlib import Path
from typing import cast
lazy from collections.abc import Generator

REPOSITORY = Path.home() / "Code/go2rust"
STATE = Path.home() / ".local/state/go2rust-night"
STATE_FILE = STATE / "rounds.json"
END = time(2, 30)
OWNERS = ("go2rust flakes", "Hermit · go2rust")
BUSY_LOAD = 20
FULL_SWAP = 0.9
KEPT_LOGS = 30


@contextmanager
def workspace() -> Generator[Path]:
    key = uuid.uuid4().hex[:12]
    made = subprocess.run(
        ["cw", "new", f"night-{key}", "--session", key, "--json"],
        cwd=REPOSITORY,
        check=True,
        stdout=subprocess.PIPE,
        text=True,
    )
    info = cast("dict[str, str]", json.loads(made.stdout))
    try:
        yield Path(info["path"])
    finally:
        subprocess.run(["cw", "remove", info["name"]], cwd=REPOSITORY, check=True)


def night(log: Path, end: datetime) -> int:
    with workspace() as folder, log.open("w") as output:
        command = ["heavy", "python3", "tools/mac_night.py"]
        return subprocess.run(
            [*command, str(STATE_FILE), end.isoformat()],
            cwd=folder,
            check=False,
            stdout=output,
            stderr=subprocess.STDOUT,
        ).returncode


def measured(name: str) -> list[float]:
    shown = subprocess.run(
        ["sysctl", "-n", name], check=True, stdout=subprocess.PIPE, text=True
    ).stdout
    return [float(number[0]) for number in re.finditer(r"\d+\.\d+", shown)]


def reason_to_skip(now: datetime, end: datetime) -> str | None:
    if now >= end:
        return f"it is past {end:%H:%M}"
    _, five_minutes, fifteen_minutes = measured("vm.loadavg")
    if min(five_minutes, fifteen_minutes) > BUSY_LOAD:
        return f"the load is {five_minutes:.0f} over 5 minutes and {fifteen_minutes:.0f} over 15"
    total, used, _ = measured("vm.swapusage")
    if used > FULL_SWAP * total:
        return f"{used:.0f} of {total:.0f} MB of swap is in use"
    return None


def tell(message: str) -> None:
    for owner in OWNERS:
        if subprocess.run(["agent-send", owner, message], check=False).returncode == 0:
            return
    sys.exit(f"No session took this: {message}")


def main() -> int:
    began = datetime.now().astimezone()
    end = datetime.combine(began.date(), END).astimezone()
    if (reason := reason_to_skip(began, end)) is not None:
        print(f"{began:%Y-%m-%d %H:%M} skipped: {reason}")
        return 0
    STATE.mkdir(parents=True, exist_ok=True)
    log = STATE / f"{began:%Y-%m-%d-%H%M}.log"
    why = ""
    try:
        code = night(log, end)
    except (subprocess.CalledProcessError, OSError) as error:
        code, why = 1, f" {error}."
    for old in sorted(STATE.glob("20*.log"))[:-KEPT_LOGS]:
        old.unlink()
    if code != 0:
        lines = log.read_text().splitlines() if log.exists() else []
        last = lines[-1] if len(lines) > 0 else "It printed nothing."
        tell(
            f"go2rust's night run on the Pro failed or didn't finish.{why} "
            f"Its last line: {last} Log: {log}"
        )
    return code


if __name__ == "__main__":
    sys.exit(main())
