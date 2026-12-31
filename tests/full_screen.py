from __future__ import annotations

import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts.setup import full_screen

REPOSITORY = Path(__file__).resolve().parents[1]
SOURCE = REPOSITORY / "scripts/FullScreen.swift"
MAIN = REPOSITORY / "scripts/FullScreenMain.swift"
CHECKS = REPOSITORY / "tests/FullScreenChecks.swift"


class FullScreenTests(unittest.TestCase):
    def test_signed_bundle_uses_both_sources(self) -> None:
        self.assertEqual(full_screen.SOURCES, (SOURCE, MAIN))
        info = full_screen.bundle_info()
        self.assertEqual(info["CFBundleIdentifier"], full_screen.LABEL)
        self.assertEqual(info["CFBundleExecutable"], full_screen.BINARY.name)
        self.assertIs(info["LSUIElement"], expr2=True)

    def test_no_agent_or_prompt_without_permission(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            app = Path(directory) / "Full Screen.app"
            with (
                patch.object(full_screen, "APP", app),
                patch.object(full_screen, "JOB", Path(directory) / "job.plist"),
            ):
                with self.assertRaisesRegex(SystemExit, "Missing"):
                    _ = full_screen.main("check")
                self.assertEqual(full_screen.main("upgrade"), 0)
                self.assertFalse(app.exists())
                with patch.object(full_screen, "authorized", return_value=False):
                    self.assertEqual(full_screen.main("activate"), os.EX_NOPERM)
                self.assertFalse(full_screen.JOB.exists())

    def test_launch_on_login_only_after_authorization(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            job = Path(directory) / "job.plist"
            with (
                patch.object(full_screen, "JOB", job),
                patch.object(full_screen, "authorized", return_value=True),
                patch.object(full_screen.subprocess, "run") as run,
            ):
                run.return_value = subprocess.CompletedProcess([], 113, stdout="")
                self.assertEqual(full_screen.main("activate"), 0)
                domain = f"gui/{os.getuid()}"
                run.assert_called_with(
                    ["launchctl", "bootstrap", domain, job], check=True
                )
                run.reset_mock()
                run.return_value = subprocess.CompletedProcess(
                    [], 0, stdout="state = running"
                )
                self.assertEqual(full_screen.main("activate"), 0)
                self.assertEqual(run.call_count, 1)
                full_screen.activate(changed=True)
                run.assert_called_with(
                    ["launchctl", "kickstart", "-k", f"{domain}/{full_screen.LABEL}"],
                    check=True,
                )
            self.assertIn(str(full_screen.APP / full_screen.BINARY), job.read_text())
            self.assertNotIn("KeepAlive", job.read_text())
            self.assertNotIn("StartInterval", job.read_text())

    def test_first_foreground_only(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            binary = Path(directory) / "checks"
            subprocess.run(
                [
                    "/usr/bin/swiftc",
                    "-j",
                    "1",
                    "-warnings-as-errors",
                    "-parse-as-library",
                    str(SOURCE),
                    str(CHECKS),
                    "-o",
                    str(binary),
                ],
                check=True,
            )
            subprocess.run([binary], check=True, timeout=10)
