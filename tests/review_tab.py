# Copyright (C) 2026 Tyler Laprade. SPDX-License-Identifier: GPL-3.0-only
"""Runs review-tab.sh against a fake Rex that records its calls and answers from files."""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import final, override

REPOSITORY = Path(__file__).resolve().parents[1]
REVIEW_TAB = REPOSITORY / "scripts/bin/review-tab.sh"
NEEDS_YOU = {"session_id": "session:needs", "label": "Needs you"}
REVIEW = {"session_id": "session:review", "label": "Review"}
WORKERS = {"session_id": "session:workers", "label": "Workers"}
FAKE_REX = """#!/bin/bash
printf '%s\\n' "$*" >> "$STATE/calls"
[[ $1 == -S ]] && shift 2
case "$1 ${2:-}" in
  "ls --json") cat "$STATE/sessions" ;;
  "new Review") echo '{"session_id":"session:made","initial_windows":[{"window_id":"window:empty"}]}' ;;
  "window move"|"window close"|"session move") ;;
  *) echo "fake rex: no answer for $*" >&2; exit 9 ;;
esac
"""


@final
class ReviewTabTest(unittest.TestCase):
    @override
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        self.state = root / "state"
        self.state.mkdir()
        self.bin = root / "bin"
        self.bin.mkdir()
        rex = self.bin / "rex"
        rex.write_text(FAKE_REX)
        rex.chmod(0o755)
        rex_path = self.bin / "rex-path"
        rex_path.write_text(f"#!/bin/bash\necho {rex}\n")
        rex_path.chmod(0o755)

    def review_tab(self, sessions: list[dict[str, str]], *arguments: str) -> list[str]:
        (self.state / "sessions").write_text(json.dumps({"sessions": sessions}))
        result = subprocess.run(
            ["/bin/bash", str(REVIEW_TAB), *arguments],
            capture_output=True,
            text=True,
            check=False,
            stdin=subprocess.DEVNULL,
            env={
                "HOME": os.environ["HOME"],
                "PATH": f"{self.bin}:/usr/bin:/bin",
                "STATE": str(self.state),
            },
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        return (self.state / "calls").read_text().splitlines()

    def test_a_tab_moves_into_the_existing_review_session_which_goes_right_after_needs_you(
        self,
    ) -> None:
        calls = self.review_tab([WORKERS, REVIEW, NEEDS_YOU], "window:tab")
        self.assertEqual(
            calls[1:],
            [
                "window move window:tab --to session:review",
                "session move session:review --after session:needs",
            ],
        )

    def test_review_goes_first_when_there_is_no_needs_you_session(self) -> None:
        calls = self.review_tab([WORKERS, REVIEW], "window:tab")
        self.assertEqual(calls[-1], "session move session:review --index 1")

    def test_a_missing_review_session_is_made_and_its_empty_first_window_closed(
        self,
    ) -> None:
        calls = self.review_tab([WORKERS, NEEDS_YOU], "window:tab")
        self.assertEqual(
            calls[1:],
            [
                "new Review --json",
                "window move window:tab --to session:made",
                "window close window:empty",
                "session move session:made --after session:needs",
            ],
        )

    def test_without_a_window_rex_uses_the_caller_s_own(self) -> None:
        calls = self.review_tab([WORKERS, REVIEW])
        self.assertEqual(calls[1], "window move --to session:review")

    def test_a_host_goes_to_every_rex_call(self) -> None:
        calls = self.review_tab([WORKERS, REVIEW], "-S", "studio", "window:tab")
        self.assertTrue(all(call.startswith("-S studio ") for call in calls), calls)


if __name__ == "__main__":
    unittest.main()
