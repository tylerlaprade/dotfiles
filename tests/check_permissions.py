# Copyright (C) 2026 Tyler Laprade. SPDX-License-Identifier: GPL-3.0-only
"""Runs check-permissions.sh beside a fake needs-you whose tab Tyler closes or finishes."""

from __future__ import annotations

import os
import plistlib
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import final, override

REPOSITORY = Path(__file__).resolve().parents[1]
SYSTEM_PERMISSIONS = Path("/Library/Application Support/com.apple.TCC/TCC.db")
FAKE_NEEDS_YOU = """#!/bin/bash
[[ $1 == --where ]] && { echo tab; exit 0; }
printf '%s\\n' "$1" >> "$CALLS"
exit "$TAB_STATUS"
"""


def full_disk_access() -> bool:
    try:
        with SYSTEM_PERMISSIONS.open("rb") as database:
            return database.read(1) != b""
    except OSError:
        return False


@final
@unittest.skipUnless(
    full_disk_access(),
    "check-permissions reads a program's grants only with Full Disk Access",
)
class ClosedTabTest(unittest.TestCase):
    @override
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        (root / "scripts/setup").mkdir(parents=True)
        (root / "scripts/bin").mkdir()
        self.script = root / "scripts/setup/check-permissions.sh"
        shutil.copy(REPOSITORY / "scripts/setup/check-permissions.sh", self.script)
        fake = root / "scripts/bin/needs-you.sh"
        fake.write_text(FAKE_NEEDS_YOU)
        fake.chmod(0o755)
        self.calls = root / "calls"
        self.next_steps = root / "next-steps"
        self.next_steps.touch()

    def check(self, tab_status: int) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [
                "/bin/bash",
                str(self.script),
                "--for",
                "/usr/bin/true",
                "a test",
                "accessibility",
                "input-monitoring",
            ],
            capture_output=True,
            text=True,
            check=False,
            stdin=subprocess.DEVNULL,
            env={
                "HOME": os.environ["HOME"],
                "PATH": "/usr/bin:/bin:/usr/sbin:/sbin",
                "CALLS": str(self.calls),
                "TAB_STATUS": str(tab_status),
                "DOTFILES_NEXT_STEPS": str(self.next_steps),
            },
        )

    def test_a_closed_tab_lists_each_missing_permission_for_a_later_run(self) -> None:
        result = self.check(75)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.calls.read_text(), "Turn on Accessibility for true\n")
        self.assertIn(
            'Skipped: you closed the tab for "Turn on Accessibility for true"',
            result.stdout,
        )
        listed = self.next_steps.read_text().splitlines()
        self.assertEqual(len(listed), 2, listed)
        self.assertTrue(all(line.startswith("Permissions:") for line in listed), listed)
        self.assertIn("Accessibility: turn on true", listed[0])
        self.assertIn("Input Monitoring: turn on true", listed[1])

    def test_a_signed_app_is_checked_by_bundle_identifier(self) -> None:
        root = self.calls.parent
        app = root / "Example.app"
        (app / "Contents").mkdir(parents=True)
        _ = (app / "Contents/Info.plist").write_bytes(
            plistlib.dumps({"CFBundleIdentifier": "org.example.app"})
        )
        sqlite = root / "sqlite3"
        _ = sqlite.write_text(
            """#!/bin/bash
[[ $3 == *"client = 'org.example.app' and client_type = 0"* ]] || exit 1
echo 1
"""
        )
        sqlite.chmod(0o755)
        subprocess.run(
            [self.script, "--for", app, "test", "accessibility"],
            env={"PATH": f"{root}:/usr/bin:/bin", "HOME": os.environ["HOME"]},
            check=True,
        )
        self.assertFalse(self.calls.exists())

    def test_a_tab_that_finished_lists_nothing(self) -> None:
        result = self.check(0)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.next_steps.read_text(), "")


if __name__ == "__main__":
    unittest.main()
