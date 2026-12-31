"""Checks the settings-watch agent's rules and how each Mac's copy of it is written and loaded again, on fixtures."""

from __future__ import annotations

import os
import plistlib
import tempfile
import unittest
from pathlib import Path
from typing import cast, final, override
from unittest import mock

from scripts.sync import settings_watch

HOME = "/Users/someone"
OTHER_FILES = [f"{HOME}/{file}" for file in settings_watch.OTHER_FILES]
TEMPLATE = {
    "Label": settings_watch.LABEL,
    "ProgramArguments": ["/bin/bash", "-lc", "true"],
    "ThrottleInterval": 60,
}
LAUNCHCTL = """#!/bin/bash
printf '%s\\n' "$*" >> "$CALLS"
case $1 in
  print) [ -f "$UNLOADED" ] && exit 113; cat "$PRINTED" ;;
  bootout) touch "$UNLOADED" ;;
  bootstrap) rm -f "$UNLOADED" ;;
esac
"""


def loaded(paths: list[str], *, running: bool) -> str:
    listed = "".join(
        f'\t\t\t\t\t{index} = "{path}"\n' for index, path in enumerate(paths)
    )
    pid = "\tpid = 4242\n" if running else ""
    held = "\targuments = {\n\t\t/bin/bash\n\t\t-lc\n\t\ttrue\n\t}\n\tminimum runtime = 60\n\tspawn type = daemon (3)\n"
    return f"gui/502/{settings_watch.LABEL} = {{\n\tstate = running\n{pid}{held}\tevent triggers = {{\n{listed}\t}}\n}}\n"


@final
class SettingsWatchTest(unittest.TestCase):
    @override
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.domains = self.root / "macos-defaults"
        self.domains.mkdir()
        for name in (
            "com.apple.dock",
            "NSGlobalDomain",
            "com.apple.Photos",
            "org.example.Notes",
        ):
            _ = (self.domains / f"{name}.json").write_text("{}\n")
        self.template = self.root / "template.plist"
        _ = self.template.write_bytes(plistlib.dumps(TEMPLATE))
        self.installed = self.root / "LaunchAgents" / f"{settings_watch.LABEL}.plist"
        self.installed.parent.mkdir()

    def install(self) -> bool:
        return settings_watch.install(self.installed, HOME, self.template, self.domains)

    def installed_job(self) -> dict[str, object]:
        return cast("dict[str, object]", plistlib.loads(self.installed.read_bytes()))

    def test_each_domain_gets_its_preferences_file_then_the_other_settings_files(
        self,
    ) -> None:
        self.assertEqual(
            settings_watch.watch_paths(self.domains, HOME),
            [
                f"{HOME}/Library/Preferences/com.apple.dock.plist",
                f"{HOME}/Library/Containers/com.apple.Photos/Data/Library/Preferences/com.apple.Photos.plist",
                f"{HOME}/Library/Preferences/.GlobalPreferences.plist",
                f"{HOME}/Library/Preferences/org.example.Notes.plist",
                *OTHER_FILES,
            ],
        )

    def test_byhost_and_left_out_domains_are_never_watched(self) -> None:
        for name in ("ByHost.com.apple.screensaver", "com.superlogical.rex"):
            _ = (self.domains / f"{name}.json").write_text("{}\n")
        watched = settings_watch.watch_paths(self.domains, HOME)
        self.assertFalse(
            any(
                "screensaver" in path or "com.superlogical.rex" in path
                for path in watched
            )
        )

    def test_this_macs_copy_gets_the_watch_paths_and_replaces_a_link(self) -> None:
        self.installed.symlink_to(self.template)
        self.assertTrue(self.install())
        self.assertFalse(self.installed.is_symlink())
        self.assertEqual(
            self.installed_job(),
            {**TEMPLATE, "WatchPaths": settings_watch.watch_paths(self.domains, HOME)},
        )
        self.assertEqual(
            cast("dict[str, object]", plistlib.loads(self.template.read_bytes())),
            TEMPLATE,
        )
        self.assertFalse(self.install())

    def test_a_newly_carried_domain_is_watched_and_a_dropped_one_is_not(self) -> None:
        self.assertTrue(self.install())
        _ = (self.domains / "org.example.New.json").write_text("{}\n")
        (self.domains / "com.apple.dock.json").unlink()
        self.assertTrue(self.install())
        watched = cast("list[str]", self.installed_job()["WatchPaths"])
        self.assertIn(f"{HOME}/Library/Preferences/org.example.New.plist", watched)
        self.assertNotIn(f"{HOME}/Library/Preferences/com.apple.dock.plist", watched)

    def test_the_repos_plist_keeps_no_watch_paths(self) -> None:
        job = cast(
            "dict[str, object]", plistlib.loads(settings_watch.TEMPLATE.read_bytes())
        )
        self.assertNotIn("WatchPaths", job)
        self.assertTrue(
            cast("list[str]", job["ProgramArguments"])[-1].endswith(
                'sync-dotfiles.sh" --settings-only'
            )
        )
        self.assertGreater(cast("int", job["ThrottleInterval"]), 0)

    def run_reload(
        self, printed: str, *, written: bool, holding_turn: bool = False
    ) -> list[str]:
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
            "CALLS": str(calls),
            "PRINTED": str(self.root / "printed"),
            "UNLOADED": str(self.root / "unloaded"),
        }
        with mock.patch.dict(os.environ, environment):
            self.assertIsNone(
                settings_watch.reload_if_stale(
                    self.installed, written=written, holding_turn=holding_turn
                )
            )
        return calls.read_text().splitlines()

    def test_an_idle_agent_is_loaded_again_when_its_copy_changed(self) -> None:
        _ = self.install()
        current = cast("list[str]", self.installed_job()["WatchPaths"])
        target = f"gui/{os.getuid()}/{settings_watch.LABEL}"
        reloaded = [
            f"print {target}",
            f"bootout {target}",
            f"print {target}",
            f"bootstrap gui/{os.getuid()} {self.installed}",
        ]
        for printed, written in (
            (loaded(current[1:], running=False), False),
            (loaded(current, running=False), True),
        ):
            with self.subTest(written=written):
                self.assertEqual(self.run_reload(printed, written=written), reloaded)

    def test_a_schedule_an_earlier_run_wrote_is_loaded(self) -> None:
        evening = {"StartCalendarInterval": {"Hour": 20, "Minute": 0}}
        _ = self.template.write_bytes(plistlib.dumps({**TEMPLATE, **evening}))
        _ = self.install()
        current = cast("list[str]", self.installed_job()["WatchPaths"])
        calls = self.run_reload(loaded(current, running=False), written=False)
        self.assertIn(
            f"bootstrap gui/{os.getuid()} {self.installed}",
            calls,
        )

    def test_a_job_waiting_for_the_daily_sync_is_loaded_again_and_started_again(
        self,
    ) -> None:
        _ = self.install()
        current = cast("list[str]", self.installed_job()["WatchPaths"])
        target = f"gui/{os.getuid()}/{settings_watch.LABEL}"
        self.assertEqual(
            self.run_reload(
                loaded(current[1:], running=True), written=False, holding_turn=True
            ),
            [
                f"print {target}",
                f"bootout {target}",
                f"print {target}",
                f"bootstrap gui/{os.getuid()} {self.installed}",
                f"kickstart {target}",
            ],
        )

    def test_a_running_or_current_agent_is_left_alone(self) -> None:
        _ = self.install()
        current = cast("list[str]", self.installed_job()["WatchPaths"])
        target = f"gui/{os.getuid()}/{settings_watch.LABEL}"
        for printed, written in (
            (loaded(current[1:], running=True), True),
            (loaded(current, running=False), False),
        ):
            with self.subTest(written=written):
                self.assertEqual(
                    self.run_reload(printed, written=written), [f"print {target}"]
                )


if __name__ == "__main__":
    unittest.main()
