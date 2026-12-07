"""Keeps the settings-watch launch agent's WatchPaths whole as the macOS settings sync starts and stops carrying domains.

The agent watches each carried domain's preferences file, then the files the other settings syncs carry. The macOS
settings sync rebuilds that list from the domain files in the repo on every run, so a domain it starts carrying is
watched from that run on, and one whose file leaves the repo stops being watched. A ByHost domain's file is named by
each Mac's hardware UUID, so no one path watches it. launchd reads WatchPaths only when it loads the plist, so an agent
loaded with another list is loaded again, but only while its job is idle: the settings-only run is that job, and
unloading it would end the run before it commits.
"""

from __future__ import annotations

import os
import re
import subprocess
import time
from pathlib import Path
from typing import cast
from xml.sax.saxutils import escape, unescape

LABEL = "com.tylerlaprade.settings-watch"
AGENT = Path(__file__).resolve().parents[2] / "LaunchAgents" / f"{LABEL}.plist"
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
    ".config/zed/settings.json",
    ".gemini/antigravity-cli/settings.json",
    ".grok/config.toml",
)
WATCH_PATHS = re.compile(r"<key>WatchPaths</key>\s*<array>\n(.*?)[ \t]*</array>", re.DOTALL)
LISTED = re.compile(r"<string>(.*?)</string>")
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
    domains = [preferences_file(stem, home) for stem in stems if not stem.startswith("ByHost.") and stem not in LEFT_OUT]
    return domains + [f"{home}/{file}" for file in OTHER_FILES]


def listed(agent_text: str) -> list[str]:
    found = WATCH_PATHS.search(agent_text)
    if found is None:
        raise ValueError(f"{LABEL}: its plist has no WatchPaths array")
    return [unescape(path) for path in cast("list[str]", LISTED.findall(found.group(1)))]


def update(domain_dir: Path, home: str, agent: Path = AGENT) -> bool:
    """Writes the agent's WatchPaths when they differ from what the carried domains need, and says whether it wrote."""
    text = agent.read_text()
    wanted = watch_paths(domain_dir, home)
    if listed(text) == wanted:
        return False
    found = WATCH_PATHS.search(text)
    if found is None:
        raise ValueError(f"{LABEL}: its plist has no WatchPaths array")
    lines = "".join(f"\t\t<string>{escape(path)}</string>\n" for path in wanted)
    _ = agent.write_text(text[: found.start(1)] + lines + text[found.end(1) :])
    return True


def run(*command: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(command, capture_output=True, text=True, check=False)


def reload_if_stale(agent: Path = AGENT) -> str | None:
    """Loads the agent again when launchd holds other WatchPaths than its plist and its job is idle.

    Returns why loading it again failed, or None. An agent not loaded on this Mac is left to the setup that loads it.
    """
    domain = f"gui/{os.getuid()}"
    printed = run("launchctl", "print", f"{domain}/{LABEL}")
    if printed.returncode != 0 or RUNNING.search(printed.stdout) is not None:
        return None
    if cast("list[str]", LOADED.findall(printed.stdout)) == listed(agent.read_text()):
        return None
    unloaded = run("launchctl", "bootout", f"{domain}/{LABEL}")
    if unloaded.returncode != 0:
        return f"launchctl bootout {domain}/{LABEL}: {unloaded.stderr.strip()}"
    for _ in range(UNLOAD_TRIES):
        if run("launchctl", "print", f"{domain}/{LABEL}").returncode != 0:
            break
        time.sleep(UNLOAD_POLL_SECONDS)
    installed = Path.home() / "Library" / "LaunchAgents" / f"{LABEL}.plist"
    loaded = run("launchctl", "bootstrap", domain, str(installed))
    return None if loaded.returncode == 0 else f"launchctl bootstrap {domain} {installed}: {loaded.stderr.strip()}"
