"""Checks that the settings-watch launch agent watches every settings file the sync carries, as domains come and go."""

from __future__ import annotations

import os
import plistlib
import shutil
import tempfile
import unittest
from pathlib import Path
from typing import cast, final, override
from unittest import mock

from scripts.sync import settings_watch

REPOSITORY = Path(__file__).resolve().parents[1]
DOMAINS = REPOSITORY / "scripts" / "setup" / "macos-defaults"
HOME = "/Users/tyler"
LAUNCHCTL = """#!/bin/bash
printf '%s\\n' "$*" >> "$CALLS"
case $1 in
  print) [ -f "$UNLOADED" ] && exit 113; cat "$PRINTED" ;;
  bootout) touch "$UNLOADED" ;;
  bootstrap) rm -f "$UNLOADED" ;;
esac
"""


def loaded(paths: list[str], *, running: bool) -> str:
    listed = "".join(f'\t\t\t\t\t{index} = "{path}"\n' for index, path in enumerate(paths))
    pid = "\tpid = 4242\n" if running else ""
    return f"gui/502/{settings_watch.LABEL} = {{\n\tstate = running\n{pid}\tevent triggers = {{\n{listed}\t}}\n}}\n"


@final
class SettingsWatchTest(unittest.TestCase):
    @override
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.domains = self.root / "macos-defaults"
        _ = shutil.copytree(DOMAINS, self.domains)
        self.agent = self.root / f"{settings_watch.LABEL}.plist"
        _ = shutil.copy(settings_watch.AGENT, self.agent)

    def agent_settings(self, agent: Path) -> dict[str, object]:
        with agent.open("rb") as file:
            return cast("dict[str, object]", plistlib.load(file))

    def test_it_watches_each_carried_domain_and_settings_file(self) -> None:
        self.assertEqual(settings_watch.listed(settings_watch.AGENT.read_text()), settings_watch.watch_paths(DOMAINS, HOME))
        self.assertEqual(self.agent_settings(settings_watch.AGENT)["WatchPaths"], settings_watch.watch_paths(DOMAINS, HOME))

    def test_a_newly_carried_domain_is_watched_and_a_dropped_one_is_not(self) -> None:
        _ = (self.domains / "org.example.Notes.json").write_text("{}\n")
        (self.domains / "us.zoom.xos.json").unlink()
        original = self.agent.read_text()
        original_settings = self.agent_settings(self.agent)
        self.assertTrue(settings_watch.update(self.domains, HOME, self.agent))
        watched = settings_watch.listed(self.agent.read_text())
        self.assertEqual(watched, settings_watch.watch_paths(self.domains, HOME))
        self.assertIn(f"{HOME}/Library/Preferences/org.example.Notes.plist", watched)
        self.assertNotIn(f"{HOME}/Library/Preferences/us.zoom.xos.plist", watched)
        self.assertEqual(self.agent_settings(self.agent)["WatchPaths"], watched)
        unchanged = {key: value for key, value in self.agent_settings(self.agent).items() if key != "WatchPaths"}
        self.assertEqual(unchanged, {key: value for key, value in original_settings.items() if key != "WatchPaths"})
        self.assertEqual(original.split("<array>")[0], self.agent.read_text().split("<array>")[0])
        self.assertFalse(settings_watch.update(self.domains, HOME, self.agent))

    def test_byhost_and_left_out_domains_are_never_watched(self) -> None:
        for name in ("ByHost.com.apple.dock.json", "com.superlogical.rex.json"):
            _ = (self.domains / name).write_text("{}\n")
        watched = settings_watch.watch_paths(self.domains, HOME)
        self.assertFalse(any("ByHost" in path or "com.superlogical.rex" in path for path in watched))

    def run_reload(self, printed: str) -> list[str]:
        bin_folder = self.root / "bin"
        bin_folder.mkdir(exist_ok=True)
        launchctl = bin_folder / "launchctl"
        _ = launchctl.write_text(LAUNCHCTL)
        launchctl.chmod(0o755)
        calls = self.root / "calls"
        calls.unlink(missing_ok=True)
        _ = (self.root / "printed").write_text(printed)
        environment = {
            "PATH": f"{bin_folder}:/usr/bin:/bin",
            "HOME": str(self.root),
            "CALLS": str(calls),
            "PRINTED": str(self.root / "printed"),
            "UNLOADED": str(self.root / "unloaded"),
        }
        with mock.patch.dict(os.environ, environment):
            self.assertIsNone(settings_watch.reload_if_stale(self.agent))
        return calls.read_text().splitlines()

    def test_an_idle_agent_loaded_with_other_paths_is_loaded_again(self) -> None:
        stale = settings_watch.listed(self.agent.read_text())[1:]
        target = f"gui/{os.getuid()}/{settings_watch.LABEL}"
        installed = self.root / "Library" / "LaunchAgents" / f"{settings_watch.LABEL}.plist"
        self.assertEqual(
            self.run_reload(loaded(stale, running=False)),
            [f"print {target}", f"bootout {target}", f"print {target}", f"bootstrap gui/{os.getuid()} {installed}"],
        )

    def test_a_running_or_current_agent_is_left_alone(self) -> None:
        current = settings_watch.listed(self.agent.read_text())
        target = f"gui/{os.getuid()}/{settings_watch.LABEL}"
        for printed in (loaded(current[1:], running=True), loaded(current, running=False)):
            with self.subTest(printed=printed[:80]):
                self.assertEqual(self.run_reload(printed), [f"print {target}"])

    def test_it_runs_only_the_settings_part_of_the_daily_sync_at_most_once_a_minute(self) -> None:
        agent = self.agent_settings(settings_watch.AGENT)
        self.assertTrue(cast("list[str]", agent["ProgramArguments"])[-1].endswith('sync-dotfiles.sh" --settings-only'))
        self.assertEqual(agent["ThrottleInterval"], 60)


if __name__ == "__main__":
    unittest.main()
