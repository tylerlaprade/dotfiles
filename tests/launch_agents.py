# Copyright (C) 2026 Tyler Laprade. SPDX-License-Identifier: GPL-3.0-only
"""macOS announces a background item as newly added whenever its program's file changes, as an upgrade or a commit to one
of our scripts does. Each launch agent here starts from a program that comes with macOS."""

from __future__ import annotations

import plistlib
import unittest
from pathlib import Path
from typing import cast, final

REPOSITORY = Path(__file__).resolve().parents[1]
MACOS_PROGRAMS = ("/bin/", "/usr/bin/")


@final
class LaunchAgentTest(unittest.TestCase):
    def test_daily_sync_catches_up_after_sleep(self) -> None:
        path = REPOSITORY / "LaunchAgents/com.tylerlaprade.sync-dotfiles.plist"
        job = cast("dict[str, object]", plistlib.loads(path.read_bytes()))
        schedule = cast("dict[str, int]", job["StartCalendarInterval"])
        self.assertEqual(set(schedule), {"Hour", "Minute"})
        self.assertNotIn("StartInterval", job)

    def test_codex_reconnect_runs_unthrottled_on_an_overloaded_mac(self) -> None:
        path = REPOSITORY / "LaunchAgents/com.tylerlaprade.codex-reconnect.plist"
        job = cast("dict[str, object]", plistlib.loads(path.read_bytes()))
        self.assertEqual(job.get("ProcessType"), "Interactive")

    def test_each_property_list_parses(self) -> None:
        for path in sorted(REPOSITORY.glob("Launch*/**/*.plist")):
            with self.subTest(path.relative_to(REPOSITORY).as_posix()):
                job = cast("dict[str, object]", plistlib.loads(path.read_bytes()))
                self.assertIn("Label", job)

    def test_each_job_starts_from_a_program_that_comes_with_macos(self) -> None:
        for path in sorted((REPOSITORY / "LaunchAgents").rglob("*.plist")):
            with self.subTest(path.relative_to(REPOSITORY).as_posix()):
                job = cast("dict[str, object]", plistlib.loads(path.read_bytes()))
                arguments = cast("list[str]", job.get("ProgramArguments", []))
                program = cast("str", job.get("Program", arguments[0]))
                self.assertTrue(program.startswith(MACOS_PROGRAMS), program)

    def test_the_nightly_check_runs_at_full_speed_for_its_timed_tests(self) -> None:
        path = REPOSITORY / "LaunchAgents/agent/games.queenspawn.nightly-check.plist"
        job = cast("dict[str, object]", plistlib.loads(path.read_bytes()))
        self.assertEqual(job.get("ProcessType"), "Interactive")

    def test_the_nightly_check_may_open_the_files_its_server_tests_need(self) -> None:
        path = REPOSITORY / "LaunchAgents/agent/games.queenspawn.nightly-check.plist"
        job = cast("dict[str, object]", plistlib.loads(path.read_bytes()))
        limits = cast("dict[str, int]", job.get("SoftResourceLimits", {}))
        self.assertGreaterEqual(limits.get("NumberOfFiles", 256), 10240)


if __name__ == "__main__":
    _ = unittest.main()
