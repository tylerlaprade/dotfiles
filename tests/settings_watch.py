"""Checks that the settings-watch launch agent watches every settings file the sync carries."""

from __future__ import annotations

import plistlib
import unittest
from pathlib import Path
from typing import cast

REPOSITORY = Path(__file__).resolve().parents[1]
AGENT = REPOSITORY / "LaunchAgents" / "com.tylerlaprade.settings-watch.plist"
DOMAINS = REPOSITORY / "scripts" / "setup" / "macos-defaults"
HOME = "/Users/tyler"
CONTAINED = {"com.apple.Photos", "com.apple.notificationcenterui"}
LEFT_OUT = {
    "ByHost.com.apple.screensaver": "its file is named by each Mac's hardware UUID",
    "com.superlogical.rex": "Rex rewrites it about twice a minute, and its carried keys never changed in two hours",
}
OTHER_FILES = {
    f"{HOME}/Library/Preferences/com.apple.LaunchServices/com.apple.launchservices.secure.plist",
    f"{HOME}/Library/Application Support/hex/settings.json",
    f"{HOME}/.config/graphite/user_config",
    f"{HOME}/.config/helix/languages.toml",
    f"{HOME}/.claude/settings.json",
    f"{HOME}/.config/zed/settings.json",
    f"{HOME}/.gemini/antigravity-cli/settings.json",
    f"{HOME}/.grok/config.toml",
}


def preferences_file(domain: str) -> str:
    if domain == "NSGlobalDomain":
        return f"{HOME}/Library/Preferences/.GlobalPreferences.plist"
    if domain in CONTAINED:
        return f"{HOME}/Library/Containers/{domain}/Data/Library/Preferences/{domain}.plist"
    return f"{HOME}/Library/Preferences/{domain}.plist"


class SettingsWatchTest(unittest.TestCase):
    def agent(self) -> dict[str, object]:
        with AGENT.open("rb") as file:
            return cast("dict[str, object]", plistlib.load(file))

    def test_it_watches_each_carried_domain_and_settings_file(self) -> None:
        carried = {path.stem for path in DOMAINS.glob("*.json")}
        expected = {preferences_file(domain) for domain in carried - set(LEFT_OUT)} | OTHER_FILES
        self.assertEqual(set(cast("list[str]", self.agent()["WatchPaths"])), expected)

    def test_it_runs_only_the_settings_part_of_the_daily_sync_at_most_once_a_minute(self) -> None:
        agent = self.agent()
        self.assertTrue(cast("list[str]", agent["ProgramArguments"])[-1].endswith('sync-dotfiles.sh" --settings-only'))
        self.assertEqual(agent["ThrottleInterval"], 60)


if __name__ == "__main__":
    unittest.main()
