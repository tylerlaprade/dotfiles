# Copyright (C) 2026 Tyler Laprade. SPDX-License-Identifier: GPL-3.0-only
"""Runs run-on-host.sh against a stand-in rex that keeps its Lua, then runs that Lua in Rex's runtime with a stand-in
for the other host's terminal."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import final

SCRIPT = Path(__file__).resolve().parents[1] / "scripts/bin/run-on-host.sh"
STAND_IN_REX = """#!/bin/bash
shift 2
if [[ $1 == ls ]]; then echo '{"sessions": [{"session_id": "session:one"}]}'; exit; fi
[[ "$1 $2 $3 $4" == "do -s session:one --args" && $6 == -e ]] || exit 99
exec "$PRIVATE_REX" --args "$5" - <<<"rex.exec.session = function(argv, opts) $TERMINAL end
$7"
"""
RUNS_THERE = "local r = rex.exec(argv, { cwd = opts.cwd }) return { code = r.code, output = r.stdout .. r.stderr }"


@final
@unittest.skipUnless(shutil.which("rex"), "needs Rex's Lua runtime")
class RunOnHostTest(unittest.TestCase):
    def run_there(
        self, *arguments: str, terminal: str = RUNS_THERE
    ) -> tuple[int, str, str]:
        with tempfile.TemporaryDirectory() as folder:
            rex = Path(folder) / "rex"
            _ = rex.write_text(STAND_IN_REX)
            rex.chmod(0o755)
            rex_path = Path(folder) / "rex-path"
            _ = rex_path.write_text(f"#!/bin/bash\necho {json.dumps(str(rex))}\n")
            rex_path.chmod(0o755)
            environment = os.environ | {
                "PATH": f"{folder}:{os.environ['PATH']}",
                "PRIVATE_REX": str(Path(__file__).with_name("private-rex.sh")),
                "REAL_REX": str(shutil.which("rex")),
                "TERMINAL": terminal,
            }
            done = subprocess.run(
                [SCRIPT, "air", *arguments],
                env=environment,
                capture_output=True,
                text=True,
                check=False,
                timeout=30,
            )
        return done.returncode, done.stdout, done.stderr

    def test_output_status_folder_and_arguments_come_through(self) -> None:
        self.assertEqual(
            self.run_there(
                "-c", "/usr", "sh", "-c", 'pwd; echo "$1"; exit 7', "sh", 'a  "b" $c'
            ),
            (7, '/usr\na  "b" $c\n', ""),
        )

    def test_a_silent_command_prints_nothing(self) -> None:
        self.assertEqual(self.run_there("true"), (0, "", ""))

    def test_output_that_lost_its_start_is_a_failure(self) -> None:
        code, output, error = self.run_there(
            "seq", "9", terminal='return { code = 0, output = "8\\n9\\n" }'
        )
        self.assertEqual((code, output), (125, "8\n9\n"))
        self.assertIn("the start of the output was lost", error)
