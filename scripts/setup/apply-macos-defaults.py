#!/usr/bin/python3
# Apple's stable python3 on purpose — see sync-macos-defaults.py shebang note.
"""Apply macOS defaults and power settings.

Runs the three-way settings sync, taking its turn with the daily sync, then the
power settings, which need sudo and so may wait on the person at the Mac, after
that turn: a machine with no recorded base takes the repo's values, and one
with a base keeps its live changes. Exits 1 when a setting did not land, after
the sync lists it, and 75 when Tyler left the power settings for later by
closing the tab that asked for sudo.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

SYNC = Path(__file__).absolute().parent.parent / "sync"
POWER_OPTIONS = {"--adopt", "--dry-run"}

settings = subprocess.run(
    [
        str(SYNC / "one-run-at-a-time.sh"),
        str(SYNC / "sync-macos-defaults.py"),
        *sys.argv[1:],
    ],
    check=False,
)
power = subprocess.run(
    [
        str(SYNC / "sync-power.py"),
        *(option for option in sys.argv[1:] if option in POWER_OPTIONS),
    ],
    check=False,
)
if settings.returncode != 0:
    sys.exit(1)
if power.returncode != 0:
    sys.exit(power.returncode)
print("macOS settings applied.")
