from __future__ import annotations

import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import override

REPOSITORY = Path(__file__).resolve().parents[1]
SCRIPT = REPOSITORY / "scripts/sync/latest-grok-model.py"
SIGNED_IN = (
    "You are logged in with grok.com.\n\nDefault model: grok-4.7\n\nAvailable models:\n"
)
CONFIG = """[models]
default = "grok-4.7-build-fast"
default_reasoning_effort = "high"

[storage]
cleanup_ttl_days = 0
"""


class LatestGrokModelTest(unittest.TestCase):
    @override
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = Path(folder.name)
        self.config = self.home / ".grok/config.toml"
        self.config.parent.mkdir()
        self.config.write_text(CONFIG)
        self.calls = self.home / "calls"
        self.grok = self.home / "bin/grok"
        self.grok.parent.mkdir()

    def check(self, listing: str, status: int = 0) -> subprocess.CompletedProcess[str]:
        (self.home / "listing").write_text(listing)
        self.calls.unlink(missing_ok=True)
        self.grok.write_text(
            '#!/bin/bash\necho "$*" >> "$HOME/calls"\n'
            f'cat "$HOME/listing"\nexit {status}\n'
        )
        self.grok.chmod(0o755)
        return subprocess.run(
            [str(SCRIPT)],
            env={"HOME": str(self.home), "PATH": f"{self.grok.parent}:/usr/bin:/bin"},
            capture_output=True,
            text=True,
            check=False,
            timeout=60,
        )

    def test_a_newer_fast_build_becomes_the_default_and_nothing_else_changes(
        self,
    ) -> None:
        run = self.check(
            SIGNED_IN
            + "  * grok-4.10 (default)\n  - grok-4.9-build-fast\n"
            + "  - grok-4.10-build-fast\n  - grok-4.7-build-fast\n"
        )
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertEqual(
            self.config.read_text(),
            CONFIG.replace("grok-4.7-build-fast", "grok-4.10-build-fast"),
        )
        self.assertIn("grok-4.7-build-fast to grok-4.10-build-fast", run.stdout)
        self.assertEqual(self.calls.read_text(), "models\n")

    def test_the_default_stays_without_a_newer_fast_build(self) -> None:
        for models in (
            "  * grok-4.7 (default)\n  - grok-4.7-build-fast\n  - grok-4.6\n",
            "  * grok-5 (default)\n  - grok-4.7-build-fast\n",
            "  - grok-4.6-build-fast\n",
            "  - grok-5-build-fast-preview\n",
        ):
            with self.subTest(models=models):
                run = self.check(SIGNED_IN + models)
                self.assertEqual(run.returncode, 0, run.stderr)
                self.assertEqual(run.stdout, "")
                self.assertEqual(self.config.read_text(), CONFIG)

    def test_a_signed_out_grok_is_only_asked_for_its_models(self) -> None:
        for status in (0, 1):
            with self.subTest(status=status):
                run = self.check(
                    "You are not authenticated.\n  - grok-5-build-fast\n", status
                )
                self.assertEqual(run.returncode, 0, run.stderr)
                self.assertIn("signed out", run.stdout)
                self.assertEqual(self.config.read_text(), CONFIG)
                self.assertEqual(self.calls.read_text(), "models\n")

    def test_a_failed_check_reports_what_grok_said(self) -> None:
        run = self.check("network unreachable\n", 3)
        self.assertEqual(run.returncode, 1)
        self.assertIn("grok models exited 3:\nnetwork unreachable", run.stderr)
        self.assertEqual(self.config.read_text(), CONFIG)

    def test_another_chosen_model_or_a_missing_config_is_left_alone(self) -> None:
        chosen = CONFIG.replace("grok-4.7-build-fast", "grok-4.6")
        self.config.write_text(chosen)
        run = self.check(SIGNED_IN + "  - grok-5-build-fast\n")
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertEqual(self.config.read_text(), chosen)
        self.config.unlink()
        run = self.check(SIGNED_IN + "  - grok-5-build-fast\n")
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertFalse(self.config.exists())


if __name__ == "__main__":
    unittest.main()
