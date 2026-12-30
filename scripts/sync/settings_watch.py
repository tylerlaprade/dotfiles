"""Builds the settings-watch launch agent's WatchPaths on each Mac from the macOS defaults domains the repo carries.

The agent watches each carried domain's preferences file, then the files the other settings syncs carry. The repo's
plist keeps no WatchPaths: a committed list fell behind each time the sync started carrying a domain. Instead
install.sh and the sync write this Mac's copy in ~/Library/LaunchAgents from the repo's plist and its domain files, so
a domain the sync starts carrying is watched from that run on, and one whose file leaves the repo stops being watched.
A ByHost domain's file is named by each Mac's hardware UUID, so no one path watches it. launchd reads a plist only when
it loads it, so the agent is loaded again when its copy changes, but not while its job works: the settings-only run is
that job, and unloading it would end the run before it commits. The daily sync's own writes start that job, which then
waits for the daily sync's turn to end, so the daily sync, which holds the turn, loads it again without waiting.
"""

from __future__ import annotations

import os
import plistlib
import re
import subprocess
import time
from pathlib import Path
from typing import cast

REPOSITORY = Path(__file__).resolve().parents[2]
LABEL = "com.tylerlaprade.settings-watch"
TEMPLATE = REPOSITORY / "LaunchAgents" / f"{LABEL}.plist"
DOMAINS = REPOSITORY / "scripts" / "setup" / "macos-defaults"
CONTAINED = {"com.apple.Photos", "com.apple.notificationcenterui"}
LEFT_OUT = {
    "com.superlogical.rex": "Rex rewrites it about twice a minute, and its carried keys never changed in two hours",
}
OTHER_FILES = (
    "Library/Preferences/com.apple.LaunchServices/com.apple.launchservices.secure.plist",
    "Library/Application Support/hex/settings.json",
    ".config/graphite/user_config",
    ".config/helix/languages.toml",
    ".claude/settings.json",
    ".codex/config.toml",
    ".codex/keybindings.json",
    ".config/zed/settings.json",
    ".config/muse/settings.json",
    ".gemini/antigravity-cli/settings.json",
    ".grok/config.toml",
)
LOADED = re.compile(r'^\s+\d+ = "(.*)"$', re.MULTILINE)
RUNNING = re.compile(r"^\tpid = \d+$", re.MULTILINE)
UNLOAD_TRIES = 50
UNLOAD_POLL_SECONDS = 0.1


def preferences_file(stem: str, home: str) -> str:
    domain = stem.replace("--", "/")
    if domain == "NSGlobalDomain":
        return f"{home}/Library/Preferences/.GlobalPreferences.plist"
    if domain in CONTAINED:
        return f"{home}/Library/Containers/{domain}/Data/Library/Preferences/{domain}.plist"
    return f"{home}/Library/Preferences/{domain}.plist"


def watch_paths(domain_dir: Path, home: str) -> list[str]:
    stems = sorted((file.stem for file in domain_dir.glob("*.json")), key=str.lower)
    domains = [
        preferences_file(stem, home)
        for stem in stems
        if not stem.startswith("ByHost.") and stem not in LEFT_OUT
    ]
    return domains + [f"{home}/{file}" for file in OTHER_FILES]


def agent(template: Path, domain_dir: Path, home: str) -> bytes:
    job = cast("dict[str, object]", plistlib.loads(template.read_bytes()))
    return plistlib.dumps({**job, "WatchPaths": watch_paths(domain_dir, home)})


def install(
    installed: Path, home: str, template: Path = TEMPLATE, domain_dir: Path = DOMAINS
) -> bool:
    """Writes this Mac's copy of the agent when it differs from what the repo's plist and domains make, and says
    whether it wrote. An older sync linked the copy to the repo's plist, so a link is replaced, never written through."""
    wanted = agent(template, domain_dir, home)
    if (
        not installed.is_symlink()
        and installed.is_file()
        and installed.read_bytes() == wanted
    ):
        return False
    installed.unlink(missing_ok=True)
    _ = installed.write_bytes(wanted)
    return True


def run(*command: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(command, capture_output=True, text=True, check=False)


def reload_if_stale(
    installed: Path, *, written: bool, holding_turn: bool
) -> str | None:
    """Loads the agent again from its copy, when this run wrote the copy or launchd holds other WatchPaths than it, and
    the agent's job is idle. A caller that holds the syncs' turn may load it again while its job runs, since that job can
    only be waiting for the turn; it is started again after, so the change that started it is still carried. Returns why
    loading it again failed, or None. An agent not loaded on this Mac is left to the setup that loads it."""
    domain = f"gui/{os.getuid()}"
    printed = run("launchctl", "print", f"{domain}/{LABEL}")
    running = RUNNING.search(printed.stdout) is not None
    if printed.returncode != 0 or (running and not holding_turn):
        return None
    copy = cast("dict[str, object]", plistlib.loads(installed.read_bytes()))
    if not written and cast("list[str]", LOADED.findall(printed.stdout)) == copy.get(
        "WatchPaths"
    ):
        return None
    unloaded = run("launchctl", "bootout", f"{domain}/{LABEL}")
    if unloaded.returncode != 0:
        return f"launchctl bootout {domain}/{LABEL}: {unloaded.stderr.strip()}"
    for _ in range(UNLOAD_TRIES):
        if run("launchctl", "print", f"{domain}/{LABEL}").returncode != 0:
            break
        time.sleep(UNLOAD_POLL_SECONDS)
    loaded = run("launchctl", "bootstrap", domain, str(installed))
    if loaded.returncode != 0:
        return f"launchctl bootstrap {domain} {installed}: {loaded.stderr.strip()}"
    if not running:
        return None
    started = run("launchctl", "kickstart", f"{domain}/{LABEL}")
    return (
        None
        if started.returncode == 0
        else f"launchctl kickstart {domain}/{LABEL}: {started.stderr.strip()}"
    )
