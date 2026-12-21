# Copyright (C) 2026 Tyler Laprade. SPDX-License-Identifier: GPL-3.0-only
"""Checks that each bash script with set -eu and an EXIT trap tells a stop from an exit by its finished flag.

macOS's Bash 3.2 exits 0 when set -eu stops a script on an unset variable and an EXIT trap runs, and the trap sees $?
as 0 too. So such a script sets finished=no before its trap, sets finished=yes before each exit that can be 0, and its
trap exits 1 when the status is 0 and finished is still no. tests/needs_you.py shows a stop failing under /bin/bash.
"""

from __future__ import annotations

import re
import unittest
from pathlib import Path
from typing import final

REPOSITORY = Path(__file__).resolve().parents[1]
RUN_BEFORE_PUSHING = (REPOSITORY / "**/*.sh", REPOSITORY / "scripts/bin/*")
BASH_SHEBANGS = ("#!/bin/bash", "#!/usr/bin/env bash")
SET_FLAGS = re.compile(r"^\s*set\s+-([a-zA-Z]+)")
EXIT_TRAP = re.compile(r"^\s*trap\s+(?!-\s).*\bEXIT\b")
FLAG_CHECK = re.compile(r"\$status\b.*\$finished\b")
EXIT_COMMAND = re.compile(
    r"(?:^|[;&|{]|\bthen\b|\belse\b|\bdo\b)\s*exit\b(?:[ \t]+([^\s;}]+))?"
)
NONZERO = re.compile(r"[1-9]\d*")


def bash_scripts() -> list[str]:
    scripts: list[str] = []
    for folder, folders, files in REPOSITORY.walk():
        folders[:] = [name for name in folders if name != ".git"]
        for name in files:
            path = folder / name
            if path.is_symlink():
                continue
            with path.open("rb") as script:
                first_line = script.readline(64).decode(errors="replace").rstrip("\n")
            if first_line in BASH_SHEBANGS:
                scripts.append(str(path.relative_to(REPOSITORY)))
    return scripts


def stops_on_unset_variables(lines: list[str]) -> bool:
    flags = "".join(
        match.group(1) for line in lines if (match := SET_FLAGS.match(line)) is not None
    )
    return "e" in flags and "u" in flags


def exits_without_the_flag(lines: list[str], after: int) -> list[str]:
    missing: list[str] = []
    previous = ""
    last = ""
    for number, line in enumerate(lines[after:], start=after + 1):
        if line.strip().startswith("#"):
            continue
        for command in EXIT_COMMAND.finditer(line):
            status = command.group(1)
            if status is not None and NONZERO.fullmatch(status) is not None:
                continue
            if (
                "finished=yes" not in line[: command.start()]
                and previous != "finished=yes"
            ):
                missing.append(f"line {number}: {line.strip()}")
        if line.strip() != "":
            previous = line.strip()
        if line.strip() not in {"", "}"}:
            last = line.strip()
    if EXIT_COMMAND.search(last) is None and last != "finished=yes":
        missing.append(f"the end: {last}")
    return missing


@final
class BashExitTrapTest(unittest.TestCase):
    def test_each_script_stopped_by_set_eu_with_an_exit_trap_keeps_the_finished_flag(
        self,
    ) -> None:
        guarded: list[str] = []
        for name in bash_scripts():
            lines = (REPOSITORY / name).read_text().splitlines()
            trap = next(
                (
                    index
                    for index, line in enumerate(lines)
                    if EXIT_TRAP.match(line) is not None
                ),
                None,
            )
            if trap is None or not stops_on_unset_variables(lines):
                continue
            guarded.append(name)
            with self.subTest(name):
                starts = any(line.strip() == "finished=no" for line in lines[:trap])
                self.assertTrue(starts, "finished=no before the trap")
                self.assertTrue(
                    any(FLAG_CHECK.search(line) is not None for line in lines),
                    "a trap that checks finished",
                )
                self.assertEqual(
                    exits_without_the_flag(lines, trap),
                    [],
                    "exits that can be 0 set finished=yes",
                )
        self.assertIn("install.sh", guarded)

    def test_an_exit_that_can_be_0_needs_the_flag_and_one_that_cannot_does_not(
        self,
    ) -> None:
        lines = [
            "trap clean_up EXIT",
            "[[ -d $app ]] && exit 0",
            "finished=yes",
            'exit "$code"',
            "  exit 1",
            "trap 'exit 130' INT",
            'echo "failed with exit status $status"',
            "finished=yes; exit",
            "exit",
        ]
        self.assertEqual(
            exits_without_the_flag(lines, 1),
            ["line 2: [[ -d $app ]] && exit 0", "line 9: exit"],
        )

    def test_a_script_that_ends_without_an_exit_sets_the_flag_last(self) -> None:
        self.assertEqual(
            exits_without_the_flag(["trap clean_up EXIT", 'echo "done"'], 1),
            ['the end: echo "done"'],
        )
        self.assertEqual(
            exits_without_the_flag(
                ["trap clean_up EXIT", 'echo "done"', "finished=yes", "}"], 1
            ),
            [],
        )


if __name__ == "__main__":
    unittest.main()
