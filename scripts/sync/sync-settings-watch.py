#!/opt/homebrew/bin/python3
"""Writes this Mac's copy of the settings-watch launch agent, with WatchPaths built from the carried domains.

install.sh calls this before it loads the launch agents, and the daily sync and its settings-only run call it right
after the macOS settings sync, so a domain that sync starts carrying is watched from that run on. settings_watch.py
holds the rules and loads the agent again once its job is idle, or at once with --holding-turn, which the daily sync
passes while it holds the syncs' turn.
"""

from __future__ import annotations

import sys
from pathlib import Path

import settings_watch

INSTALLED = Path.home() / "Library" / "LaunchAgents" / f"{settings_watch.LABEL}.plist"

INSTALLED.parent.mkdir(parents=True, exist_ok=True)
written = settings_watch.install(INSTALLED, str(Path.home()))
failed = settings_watch.reload_if_stale(
    INSTALLED, written=written, holding_turn="--holding-turn" in sys.argv[1:]
)
if failed is not None:
    sys.exit(f"{settings_watch.LABEL}: {failed}")
