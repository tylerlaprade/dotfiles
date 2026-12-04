# Copyright (C) 2026 Tyler Laprade. SPDX-License-Identifier: GPL-3.0-only
"""Edits a running shell script in place, as a session can while the daily sync runs, and checks what bash then runs."""

from __future__ import annotations

import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from typing import final, override

REPOSITORY = Path(__file__).resolve().parents[1]
LONG_RUNS = (
    "bootstrap.sh",
    "install.sh",
    "scripts/sync/sync-dotfiles.sh",
    "scripts/sync/upgrade-tools.sh",
    "scripts/sync/pull-repo.sh",
    "scripts/setup/keep-shell-files.sh",
)
PLAIN = 'echo first\nuntil [[ -e "$GATE" ]]; do touch "$WAITING"; sleep 0.05; done\necho second\n'
WHOLE = "{\n" + PLAIN + "exit\n}\n"
EDIT = "echo injected\n" * 40


@final
class WholeScriptTest(unittest.TestCase):
    @override
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.folder: Path = Path(directory.name)

    def run_edited_mid_run(self, body: str) -> str:
        script = self.folder / "script.sh"
        gate = self.folder / "gate"
        waiting = self.folder / "waiting"
        script.write_text("#!/bin/bash\n" + body)
        script.chmod(0o755)
        running = subprocess.Popen(
            ["/bin/bash", str(script)],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            env={"GATE": str(gate), "WAITING": str(waiting), "PATH": "/usr/bin:/bin"},
        )
        self.addCleanup(running.kill)
        output = running.stdout
        if output is None:
            self.fail("The script's output is not piped.")
        self.assertEqual(output.readline(), "first\n")
        while not waiting.exists():
            time.sleep(0.01)
        with script.open("r+") as same_file:
            same_file.write("#!/bin/bash\n" + EDIT + body)
        gate.touch()
        rest, _ = running.communicate(timeout=10)
        return rest

    def test_an_edit_mid_run_makes_a_plain_script_run_other_lines(self) -> None:
        self.assertIn("injected", self.run_edited_mid_run(PLAIN))

    def test_a_script_read_whole_runs_only_its_own_lines(self) -> None:
        self.assertEqual(self.run_edited_mid_run(WHOLE), "second\n")

    def test_each_long_run_of_the_daily_sync_is_read_whole(self) -> None:
        for name in LONG_RUNS:
            with self.subTest(name):
                lines = (REPOSITORY / name).read_text().splitlines()
                body = [line for line in lines if line != "" and not line.startswith("#")]
                self.assertEqual(body[0], "{")
                self.assertEqual(body[-1], "}")
                self.assertTrue(body[-2].startswith("exit"), body[-2])


if __name__ == "__main__":
    unittest.main()
