# Copyright (C) 2026 Tyler Laprade. SPDX-License-Identifier: GPL-3.0-only
"""Runs sync-codex-model.py on a scratch HOME with a made-up models cache and Codex config."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import final, override

SCRIPT = Path(__file__).resolve().parents[1] / "scripts/sync/sync-codex-model.py"
CONFIG = """approval_policy = "never"
model = "gpt-a"
model_auto_compact_token_limit = 900000
model_context_window = 1000000
model_reasoning_effort = "high"
plan_mode_reasoning_effort = "xhigh"

[desktop]
model = "keep-me"
model_reasoning_effort = "keep-me-too"
"""


@final
class CodexModelTest(unittest.TestCase):
    @override
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.home = Path(directory.name)
        self.codex = self.home / ".codex"
        self.codex.mkdir()
        self.config = self.codex / "config.toml"
        self.config.write_text(CONFIG)

    def write_cache(self, *models: tuple[str, int, str]) -> None:
        entries = [
            {"slug": slug, "priority": priority, "visibility": visibility}
            for slug, priority, visibility in models
        ]
        (self.codex / "models_cache.json").write_text(json.dumps({"models": entries}))

    def run_step(self) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, str(SCRIPT)],
            env={**os.environ, "HOME": str(self.home)},
            capture_output=True,
            text=True,
            check=False,
        )

    def test_an_unchanged_model_leaves_the_file_byte_identical(self) -> None:
        self.write_cache(("gpt-a", 1, "list"), ("gpt-b", 2, "list"))
        result = self.run_step()
        self.assertEqual((result.returncode, result.stdout), (0, ""), result.stderr)
        self.assertEqual(self.config.read_text(), CONFIG)

    def test_a_new_first_listed_model_rewrites_only_the_model_and_drops_the_effort(
        self,
    ) -> None:
        self.write_cache(("gpt-b", 1, "list"), ("gpt-a", 2, "list"))
        result = self.run_step()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            result.stdout,
            'Codex model changed from gpt-a to gpt-b; removed model_reasoning_effort "high"\n',
        )
        self.assertEqual(
            self.config.read_text(),
            CONFIG.replace('model = "gpt-a"', 'model = "gpt-b"', 1).replace(
                'model_reasoning_effort = "high"\n', "", 1
            ),
        )

    def test_a_hidden_entry_at_a_higher_priority_is_skipped(self) -> None:
        self.write_cache(
            ("gpt-hidden", 1, "hide"), ("gpt-b", 2, "list"), ("gpt-a", 3, "list")
        )
        self.run_step()
        self.assertIn('model = "gpt-b"\n', self.config.read_text())

    def test_the_priority_decides_not_the_order_in_the_cache(self) -> None:
        self.write_cache(("gpt-a", 2, "list"), ("gpt-c", 1, "list"))
        self.run_step()
        self.assertIn('model = "gpt-c"\n', self.config.read_text())

    def test_a_missing_cache_changes_nothing_and_says_so(self) -> None:
        result = self.run_step()
        self.assertEqual((result.returncode, result.stdout), (0, ""), result.stderr)
        self.assertIn("no listed model", result.stderr)
        self.assertEqual(self.config.read_text(), CONFIG)

    def test_a_cache_with_no_listed_model_changes_nothing_and_says_so(self) -> None:
        self.write_cache(("gpt-hidden", 1, "hide"))
        result = self.run_step()
        self.assertEqual((result.returncode, result.stdout), (0, ""), result.stderr)
        self.assertIn("no listed model", result.stderr)
        self.assertEqual(self.config.read_text(), CONFIG)


if __name__ == "__main__":
    unittest.main()
