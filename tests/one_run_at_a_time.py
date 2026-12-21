# Copyright (C) 2026 Tyler Laprade. SPDX-License-Identifier: GPL-3.0-only
"""Runs scripts that source one-run-at-a-time.sh, as install.sh, the daily sync and setup-state.sh do, in a scratch home."""

from __future__ import annotations

import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from typing import final, override

HELPER = Path(__file__).resolve().parents[1] / "scripts/sync/one-run-at-a-time.sh"
TIMEOUT = 10


@final
class OneRunAtATimeTest(unittest.TestCase):
    @override
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.folder = Path(directory.name)
        self.log = self.folder / "log"
        self.environment = {"HOME": str(self.folder), "PATH": "/usr/bin:/bin"}

    def script(self, name: str, body: str) -> Path:
        path = self.folder / name
        path.write_text(f'#!/bin/bash\nsource "{HELPER}"\n{body}')
        path.chmod(0o755)
        return path

    def start(self, script: Path, name: str) -> subprocess.Popen[str]:
        errors = (self.folder / f"{name}.err").open("w")
        self.addCleanup(errors.close)
        running = subprocess.Popen(
            [str(script), name], env=self.environment, stderr=errors, text=True
        )
        self.addCleanup(running.wait, TIMEOUT)
        self.addCleanup(running.kill)
        return running

    def logged(self) -> list[str]:
        return self.log.read_text().splitlines() if self.log.exists() else []

    def wait_for(self, line: str, path: Path | None = None) -> None:
        def lines() -> list[str]:
            if path is None:
                return self.logged()
            return path.read_text().splitlines() if path.exists() else []

        deadline = time.monotonic() + TIMEOUT
        while line not in lines():
            self.assertLess(time.monotonic(), deadline, f"never printed {line!r}")
            time.sleep(0.02)

    def test_a_second_run_waits_until_the_first_ends(self) -> None:
        gate = self.folder / "gate"
        script = self.script(
            "run.sh",
            f'echo "start $1" >>{self.log}\n[[ $1 == second ]] || until [[ -e {gate} ]]; do sleep 0.02; done\necho "end $1" >>{self.log}\n',
        )
        first = self.start(script, "first")
        self.wait_for("start first")
        second = self.start(script, "second")
        self.wait_for(
            "Waiting for install.sh or the daily sync, which is running, to finish...",
            self.folder / "second.err",
        )
        self.assertEqual(self.logged(), ["start first"])
        gate.touch()
        self.assertEqual((first.wait(TIMEOUT), second.wait(TIMEOUT)), (0, 0))
        self.assertEqual(
            self.logged(), ["start first", "end first", "start second", "end second"]
        )

    def test_what_a_run_starts_does_not_wait_for_that_run(self) -> None:
        inner = self.script("inner.sh", f'echo "inner" >>{self.log}\n')
        outer = self.script("outer.sh", f'"{inner}"\necho "outer" >>{self.log}\n')
        self.assertEqual(self.start(outer, "outer").wait(TIMEOUT), 0)
        self.assertEqual(self.logged(), ["inner", "outer"])

    def test_a_command_run_through_it_takes_its_turn(self) -> None:
        gate = self.folder / "gate"
        sync = self.script(
            "sync.sh",
            f'echo "sync start" >>{self.log}\nuntil [[ -e {gate} ]]; do sleep 0.02; done\necho "sync end" >>{self.log}\n',
        )
        running = self.start(sync, "sync")
        self.wait_for("sync start")
        step_errors = self.folder / "step.err"
        with step_errors.open("w") as errors:
            step = subprocess.Popen(
                [str(HELPER), "/bin/bash", "-c", f'echo "step" >>{self.log}'],
                env=self.environment,
                stderr=errors,
                text=True,
            )
        self.addCleanup(step.wait, TIMEOUT)
        self.addCleanup(step.kill)
        self.wait_for(
            "Waiting for install.sh or the daily sync, which is running, to finish...",
            step_errors,
        )
        self.assertEqual(self.logged(), ["sync start"])
        gate.touch()
        self.assertEqual((running.wait(TIMEOUT), step.wait(TIMEOUT)), (0, 0))
        self.assertEqual(self.logged(), ["sync start", "sync end", "step"])

    def test_a_wait_between_steps_run_through_it_holds_up_no_sync(self) -> None:
        answered = self.folder / "answered"
        install = self.folder / "install.sh"
        install.write_text(
            f'#!/bin/bash\n"{HELPER}" /bin/bash -c \'echo "first step" >>{self.log}\'\n'
            f"until [[ -e {answered} ]]; do sleep 0.02; done\n"
            f'"{HELPER}" /bin/bash -c \'echo "second step" >>{self.log}\'\n'
        )
        install.chmod(0o755)
        sync = self.script("sync.sh", f'echo "sync" >>{self.log}\n')
        installing = self.start(install, "install")
        self.wait_for("first step")
        self.assertEqual(self.start(sync, "sync").wait(TIMEOUT), 0)
        answered.touch()
        self.assertEqual(installing.wait(TIMEOUT), 0)
        self.assertEqual(self.logged(), ["first step", "sync", "second step"])

    def test_the_lock_leaves_the_sign_of_a_first_setup_alone(self) -> None:
        script = self.script("run.sh", f'echo "ran" >>{self.log}\n')
        self.assertEqual(self.start(script, "run").wait(TIMEOUT), 0)
        self.assertEqual(self.logged(), ["ran"])
        self.assertFalse((self.folder / ".local/state/dotfiles-sync").exists())


if __name__ == "__main__":
    unittest.main()
