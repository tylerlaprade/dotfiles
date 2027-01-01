# Copyright (C) 2026 Tyler Laprade. SPDX-License-Identifier: GPL-3.0-only
from __future__ import annotations

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import final, override

HOOK = Path(__file__).resolve().parents[1] / ".claude" / "hooks" / "cw-workspace.sh"
SESSION = "test-session"


@final
class CwWorkspaceTest(unittest.TestCase):
    @override
    def setUp(self) -> None:
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        cw = self.home / "bin" / "cw"
        cw.parent.mkdir(parents=True)
        _ = cw.write_text('#!/bin/bash\ncat "$CW_TEST_STATUS"\n')
        cw.chmod(0o755)
        self.status = self.home / "status.json"
        self.records = self.home / ".local" / "state" / "agents" / "cw-unlanded"

    def stop(self, hold: str | None = None, *, legacy: bool = False) -> str:
        status: dict[str, object] = {
            "unlanded": [{"sha": "abcdef123456", "subject": "first pass"}],
        }
        if not legacy:
            status["land_hold"] = hold
        _ = self.status.write_text(json.dumps(status))
        result = subprocess.run(
            ["/bin/bash", str(HOOK), "stop", str(self.home)],
            input=json.dumps({"session_id": SESSION}),
            env=os.environ
            | {
                "HOME": str(self.home),
                "PATH": f"{self.home / 'bin'}:/usr/bin:/bin",
                "CW_TEST_STATUS": str(self.status),
            },
            capture_output=True,
            text=True,
            check=True,
        )
        return result.stdout

    def test_a_hold_stops_blocking_and_releasing_it_restores_the_gate(self) -> None:
        self.assertIn('"decision": "block"', self.stop(legacy=True))
        self.assertEqual(self.stop(), "")
        self.assertTrue((self.records / f"{SESSION}.json").exists())
        self.assertEqual(self.stop("waiting for review"), "")
        self.assertFalse((self.records / f"{SESSION}.blocked").exists())
        self.assertFalse((self.records / f"{SESSION}.json").exists())
        self.assertIn('"decision": "block"', self.stop())
