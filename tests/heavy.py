from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr
from importlib.machinery import SourceFileLoader
from importlib.util import module_from_spec, spec_from_loader
from pathlib import Path
from typing import TYPE_CHECKING, cast, override
from unittest import mock

if TYPE_CHECKING:
    from collections.abc import Callable
    from types import ModuleType

REPOSITORY = Path(__file__).resolve().parents[1]
GATE = REPOSITORY / "scripts" / "heavy.py"
GIB = 1 << 30
HOLD_SLOT = """
import fcntl, os, sys, time
slot = os.open(sys.argv[1], os.O_RDWR | os.O_CREAT, 0o600)
fcntl.lockf(slot, fcntl.LOCK_EX)
print("held", flush=True)
time.sleep(60)
"""
REPORT_GROUP = """
import os, sys
open(sys.argv[1], "w").write(f"{os.getpgrp()} {os.getpid()}")
"""


def load_gate() -> ModuleType:
    loader = SourceFileLoader("heavy", str(GATE))
    spec = spec_from_loader("heavy", loader)
    if spec is None:
        raise ImportError(GATE)
    module = module_from_spec(spec)
    loader.exec_module(module)
    return module


gate = load_gate()
slot_count = cast("Callable[[], int]", gate.slot_count)
take_slot = cast("Callable[[], int | None]", gate.take_slot)
wait_for_turn = cast("Callable[[], int]", gate.wait_for_turn)
run = cast("Callable[[list[str], int], int]", gate.run)


class Gate(unittest.TestCase):
    slots: Path

    @override
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.slots = Path(folder.name)
        for name, value in (
            ("SLOTS", self.slots),
            ("slot_count", lambda: 1),
            ("free_memory_percent", lambda: 50),
        ):
            patcher = mock.patch.object(gate, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_slots_scale_with_memory(self) -> None:
        for memory, slots in ((4 * GIB, 1), (8 * GIB, 1), (16 * GIB, 2), (24 * GIB, 3)):
            with mock.patch.object(gate, "kernel_number", return_value=memory):
                self.assertEqual(slot_count(), slots)

    def test_slot_held_by_another_process_is_not_taken(self) -> None:
        slot = self.slots / "slot-0"
        holder = subprocess.Popen(
            [sys.executable, "-I", "-c", HOLD_SLOT, str(slot)],
            stdout=subprocess.PIPE,
            text=True,
        )
        self.addCleanup(holder.wait)
        self.addCleanup(holder.kill)
        self.assertEqual(holder.stdout.readline() if holder.stdout else "", "held\n")
        self.assertIsNone(take_slot())
        holder.kill()
        holder.wait()
        taken = take_slot()
        self.assertIsNotNone(taken)
        os.close(cast("int", taken))

    def test_waits_for_memory_and_says_so_once(self) -> None:
        said = io.StringIO()
        with (
            mock.patch.object(
                gate, "free_memory_percent", side_effect=[10, 12, 14, 30]
            ),
            mock.patch("time.sleep", return_value=None),
            redirect_stderr(said),
        ):
            slot = wait_for_turn()
        os.close(slot)
        self.assertEqual(
            said.getvalue(),
            "heavy: waiting for memory: 10% is free, and a heavy job starts at 15%\n",
        )

    def test_job_is_recorded_while_it_runs_and_its_status_returned(self) -> None:
        slot = cast("int", take_slot())
        self.addCleanup(os.close, slot)
        seen = self.slots / "seen.json"
        status = run(
            [
                "sh",
                "-c",
                'cat "$0" > "$1"; exit 3',
                str(self.slots / "slot-0"),
                str(seen),
            ],
            slot,
        )
        self.assertEqual(status, 3)
        record = cast("dict[str, object]", json.loads(seen.read_text()))
        self.assertEqual(record["gate"], os.getpid())
        self.assertEqual(
            record["command"],
            f'sh -c \'cat "$0" > "$1"; exit 3\' {self.slots / "slot-0"} {seen}',
        )
        self.assertEqual((self.slots / "slot-0").read_text(), "")

    def test_job_runs_in_its_own_process_group(self) -> None:
        slot = cast("int", take_slot())
        self.addCleanup(os.close, slot)
        seen = self.slots / "group"
        run([sys.executable, "-I", "-c", REPORT_GROUP, str(seen)], slot)
        group, pid = seen.read_text().split()
        self.assertEqual(group, pid)


if __name__ == "__main__":
    unittest.main()
