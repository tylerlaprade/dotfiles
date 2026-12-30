#!/opt/homebrew/bin/python3
"""Format settings.json to match Claude Code's native JSON serializer.

Claude Code uses Node.js JSON.stringify(obj, null, 2) — standard 2-space
indented JSON with insertion-order keys. Running this after any edit normalizes
formatting so TUI setting toggles don't create spurious diffs.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import threeway

path = Path(sys.argv[1])
before = path.read_bytes()
data = threeway.parse_json(before.decode())
threeway.replace_file(path, before, (json.dumps(data, indent=2) + "\n").encode())
