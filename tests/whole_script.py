# Copyright (C) 2026 Tyler Laprade. SPDX-License-Identifier: GPL-3.0-only
"""Edits a running shell script in place, as a session can while the daily sync runs, and checks what bash then runs."""

from __future__ import annotations

import re
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from typing import final, override

REPOSITORY = Path(__file__).resolve().parents[1]
RUN_BEFORE_PUSHING = (REPOSITORY / "scripts/**/*.sh", REPOSITORY / "scripts/bin/*")
ENTRY_POINTS = (
    "bootstrap.sh",
    "install.sh",
    "scripts/sync/sync-dotfiles.sh",
    "scripts/setup/setup-state.sh",
)
CHECKOUT_REFERENCE = re.compile(
    r'(?P<source>source\s+)?"\$\{?DOTFILES(?:_DIR)?\}?/(?P<path>[^"$]+)"'
)
BASH_SHEBANGS = (b"#!/bin/bash", b"#!/usr/bin/env bash")


def is_bash_script(path: Path) -> bool:
    return path.is_file() and path.read_bytes().split(b"\n", 1)[0] in BASH_SHEBANGS


def bash_scripts_started_by(entry_points: tuple[str, ...]) -> tuple[str, ...]:
    started: set[str] = set()
    sourced: set[str] = set()
    for entry in entry_points:
        references = list(CHECKOUT_REFERENCE.finditer((REPOSITORY / entry).read_text()))
        if len(references) == 0:
            raise ValueError(f"{entry} names no file of the checkout")
        for reference in references:
            is_sourced = reference.group("source") is not None
            (sourced if is_sourced else started).add(reference.group("path"))
    scripts = {*entry_points, *(started - sourced)}
    return tuple(sorted(name for name in scripts if is_bash_script(REPOSITORY / name)))


RUN_SCRIPTS = bash_scripts_started_by(ENTRY_POINTS)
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
        rest, _ = running.communicate(timeout=60)
        return rest

    def test_an_edit_mid_run_makes_a_plain_script_run_other_lines(self) -> None:
        self.assertIn("injected", self.run_edited_mid_run(PLAIN))

    def test_a_script_read_whole_runs_only_its_own_lines(self) -> None:
        self.assertEqual(self.run_edited_mid_run(WHOLE), "second\n")

    def test_an_indented_group_is_still_read_whole_before_the_file_changes(
        self,
    ) -> None:
        indented = "{\n" + "\n".join("\t" + line for line in PLAIN.splitlines())
        indented += "\n\texit\n}\n"
        self.assertEqual(self.run_edited_mid_run(indented), "second\n")

    def test_a_change_to_any_script_checked_here_runs_this_test_before_a_push(
        self,
    ) -> None:
        for name in set(RUN_SCRIPTS) - set(ENTRY_POINTS):
            with self.subTest(name):
                self.assertTrue(
                    any(
                        (REPOSITORY / name).full_match(glob)
                        for glob in RUN_BEFORE_PUSHING
                    )
                )

    def test_each_entry_point_and_each_bash_script_it_starts_as_its_own_process_is_read_whole(
        self,
    ) -> None:
        for name in RUN_SCRIPTS:
            with self.subTest(name):
                lines = (REPOSITORY / name).read_text().splitlines()
                body = [
                    line for line in lines if line != "" and not line.startswith("#")
                ]
                self.assertEqual(body[0], "{")
                self.assertEqual(body[-1], "}")
                self.assertRegex(body[-2].lstrip(), r"^exit(?:\s|$)")


if __name__ == "__main__":
    unittest.main()
