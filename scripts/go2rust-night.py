#!/opt/homebrew/bin/python3
"""Usage: go2rust-night.py

Runs go2rust's Apple silicon checks on a fresh copy of its master until 2:30 AM, with tools/mac_night.py there, and
tells the session that looks after go2rust's checks only when something failed or the night didn't finish. A night that
finds the Mac busy, little disk space left for swap or 2:30 already past is skipped, with one line saying why, and every
third skipped night in a row sends a message. Logs and the record of what passed are in ~/.local/state/go2rust-night.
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
SWAP_VOLUME = "/System/Volumes/VM"
ROOM_FOR_SWAP_GIB = 20
SKIPPED = STATE / "skipped-in-a-row.txt"
SKIPS_BEFORE_A_MESSAGE = 3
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


def printed(*command: str) -> str:
    return subprocess.run(command, check=True, stdout=subprocess.PIPE, text=True).stdout


def loads() -> list[float]:
    shown = printed("sysctl", "-n", "vm.loadavg")
    return [float(number[0]) for number in re.finditer(r"\d+\.\d+", shown)]


def room_for_swap_gib() -> float:
    return int(printed("df", "-k", SWAP_VOLUME).splitlines()[-1].split()[3]) / 2**20


def reason_to_skip(now: datetime, end: datetime) -> str | None:
    if now >= end:
        return f"it is past {end:%H:%M}"
    _, five_minutes, fifteen_minutes = loads()
    if min(five_minutes, fifteen_minutes) > BUSY_LOAD:
        return f"the load is {five_minutes:.0f} over 5 minutes and {fifteen_minutes:.0f} over 15"
    room = room_for_swap_gib()
    if room < ROOM_FOR_SWAP_GIB:
        return f"swap has only {room:.0f} GiB of disk left to grow into"
    return None


def skip(line: str) -> None:
    print(line)
    earlier = SKIPPED.read_text() if SKIPPED.exists() else ""
    _ = SKIPPED.write_text(f"{earlier}{line}\n")
    nights = len(SKIPPED.read_text().splitlines())
    if nights % SKIPS_BEFORE_A_MESSAGE == 0:
        tell(
            f"go2rust's night run on the Pro has been skipped {nights} nights in a row. The last: {line}"
        )


def tell(message: str) -> None:
    for owner in OWNERS:
        if subprocess.run(["agent-send", owner, message], check=False).returncode == 0:
            return
    sys.exit(f"No session took this: {message}")


def main() -> int:
    began = datetime.now().astimezone()
    end = datetime.combine(began.date(), END).astimezone()
    STATE.mkdir(parents=True, exist_ok=True)
    if (reason := reason_to_skip(began, end)) is not None:
        skip(f"{began:%Y-%m-%d %H:%M} skipped: {reason}")
        return 0
    SKIPPED.unlink(missing_ok=True)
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
