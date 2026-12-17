from __future__ import annotations

import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import final, override

REPOSITORY = Path(__file__).resolve().parents[1]
CHECK = REPOSITORY / "scripts/sync/check-xcode-components.sh"


@final
class CheckXcodeComponentsTest(unittest.TestCase):
    @override
    def setUp(self) -> None:
        self.xcode = Path(self.enterContext(tempfile.TemporaryDirectory())) / "X.app"

    def check(self) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [CHECK, self.xcode], capture_output=True, text=True, check=False
        )

    def install_xcode(self, status: int) -> None:
        program = self.xcode / "Contents/Developer/usr/bin/xcodebuild"
        program.parent.mkdir(parents=True)
        program.write_text(
            f'#!/bin/sh\n[ "$*" = -checkFirstLaunchStatus ] || exit 64\nexit {status}\n'
        )
        program.chmod(0o755)

    def test_a_mac_without_xcode_has_nothing_to_report(self) -> None:
        result = self.check()
        self.assertEqual((result.returncode, result.stderr), (0, ""))

    def test_installed_components_are_silent(self) -> None:
        self.install_xcode(0)
        result = self.check()
        self.assertEqual((result.returncode, result.stderr), (0, ""))

    def test_pending_components_name_the_step_that_needs_tyler(self) -> None:
        self.install_xcode(69)
        result = self.check()
        self.assertEqual(result.returncode, 1)
        self.assertIn("sudo xcodebuild -runFirstLaunch", result.stderr)

    def test_the_daily_sync_reports_it(self) -> None:
        self.assertIn(
            'reported_step "Xcode components" "$DOTFILES/scripts/sync/check-xcode-components.sh"',
            (REPOSITORY / "scripts/sync/sync-dotfiles.sh").read_text(),
        )


if __name__ == "__main__":
    unittest.main()
