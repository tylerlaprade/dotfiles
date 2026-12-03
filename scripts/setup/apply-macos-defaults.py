#!/usr/bin/python3
# Apple's stable python3 on purpose — see sync-macos-defaults.py shebang note.
"""Apply macOS defaults and power settings.

Runs the three-way sync with its power settings: a machine with no recorded
base adopts the repo, and one with a base keeps its live changes. Exits 1 when
a setting did not land, after the sync lists it.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

SYNC_SCRIPT = Path(__file__).absolute().parent.parent / "sync" / "sync-macos-defaults.py"

result = subprocess.run([str(SYNC_SCRIPT), "--power", *sys.argv[1:]], check=False)
if result.returncode != 0:
    sys.exit(result.returncode)
print("macOS settings applied.")
