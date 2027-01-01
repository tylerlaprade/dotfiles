# Copyright (C) 2026 Tyler Laprade. SPDX-License-Identifier: GPL-3.0-only
from __future__ import annotations

import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import final, override

REPOSITORY = Path(__file__).resolve().parents[1]
PROBE_PURGE = REPOSITORY / "scripts" / "probe-purge.py"
STUB_CLAUDE = """#!/bin/sh
if [ "$2" = "--dry-run" ]; then
  printf 'Purge plan for %s:\\n\\n  dir:    %s\\n           %s\\n\\nDry run: 1 item(s) would be deleted.\\n' "$3" "$PLAN_TARGET" "$PLAN_REASON"
else
  printf 'Purged 1 items for %s\\n' "$3"
fi
"""
REFUSED = 1


@final
class ProbePurgePlanTest(unittest.TestCase):
    @override
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        self.home = self.root / "home"
        self.home.mkdir()
        (self.home / ".claude.json").write_text("{}")
        self.stub_directory = self.root / "bin"
        self.stub_directory.mkdir()
        stub = self.stub_directory / "claude"
        stub.write_text(STUB_CLAUDE)
        stub.chmod(0o755)
        (self.stub_directory / "recall").symlink_to("/usr/bin/true")

    def purge_with_plan_reason(self, reason: str) -> subprocess.CompletedProcess[str]:
        probe = self.root / "probe"
        probe.mkdir()
        slug = re.sub(r"[^A-Za-z0-9]", "-", str(probe))
        return subprocess.run(
            [str(PROBE_PURGE), str(probe)],
            capture_output=True,
            text=True,
            env={
                **os.environ,
                "HOME": str(self.home),
                "PATH": f"{self.stub_directory}:{os.environ['PATH']}",
                "PLAN_TARGET": str(self.home / ".claude" / "projects" / slug),
                "PLAN_REASON": reason,
            },
            check=False,
        )

    def test_accepts_the_transcripts_wording_of_claude_2_1_347(self) -> None:
        result = self.purge_with_plan_reason("project transcripts (.jsonl)")
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_accepts_the_earlier_transcripts_wording(self) -> None:
        result = self.purge_with_plan_reason("project transcripts (.jsonl) and memory/")
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_refuses_an_unknown_reason_for_a_projects_folder(self) -> None:
        result = self.purge_with_plan_reason("something else")
        self.assertEqual(result.returncode, REFUSED)
        self.assertIn("would also delete", result.stderr)


if __name__ == "__main__":
    unittest.main()
