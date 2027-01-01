from __future__ import annotations

import json
import os
import subprocess
import tempfile
import unittest
from datetime import UTC, datetime
from pathlib import Path
from typing import final, override

REPOSITORY = Path(__file__).resolve().parents[1]
SCRIPT = REPOSITORY / "scripts/go2rust-night.py"
STANDINS = {
    "cw": """echo "$1 $2" >> "$HOME/calls"
[[ "$1" == new ]] || exit 0
[[ -z "${CW_FAILS:-}" ]] || exit 1
mkdir -p "$HOME/copy"
printf '{"path": "%s/copy", "name": "%s"}' "$HOME" "$2"
""",
    "heavy": """echo "heavy $PWD ${*:1:2} $4" >> "$HOME/calls"
echo "abc: failure: Failed in the night run: hello_world"
exit "${NIGHT_EXIT:-0}"
""",
    "agent-send": """[[ "$1" != "${AWAY:-}" ]] || exit 1
printf '%s\\n' "$1" "$2" >> "$HOME/sent"
""",
    "sysctl": """case "$2" in
  vm.loadavg) echo "{ ${LOAD:-90.00 5.00 30.00} }" ;;
  *) exit 1 ;;
esac
""",
    "df": """echo "Filesystem 1024-blocks Used Available Capacity iused ifree %iused Mounted on"
echo "/dev/disk3s6 971350180 6291456 ${ROOM:-348127232} 2% 6 3481272320 0% $2"
""",
}


@final
class Go2rustNight(unittest.TestCase):
    home: Path

    @override
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = Path(folder.name).resolve()
        (self.home / "Code/go2rust").mkdir(parents=True)
        programs = self.home / "bin"
        programs.mkdir()
        for name, body in STANDINS.items():
            program = programs / name
            _ = program.write_text(f"#!/bin/bash\n{body}")
            program.chmod(0o755)

    def night(self, hour: int = 1, **settings: str) -> int:
        return self.run_at(hour, **settings).returncode

    def run_at(self, hour: int, **settings: str) -> subprocess.CompletedProcess[str]:
        path = f"{self.home}/bin:{os.environ['PATH']}"
        zone = f"HERE{datetime.now(UTC).hour - hour:+d}"
        return subprocess.run(
            [SCRIPT],
            env=os.environ
            | {"HOME": str(self.home), "PATH": path, "TZ": zone}
            | settings,
            check=False,
            capture_output=True,
            text=True,
        )

    def assert_skipped(self, night: subprocess.CompletedProcess[str], why: str) -> None:
        self.assertEqual(night.returncode, 0)
        self.assertRegex(night.stdout, rf"\A\S+ \S+ skipped: {why}\n\Z")
        self.assertEqual(self.lines("calls") + self.lines("sent"), [])

    def lines(self, name: str) -> list[str]:
        file = self.home / name
        return file.read_text().splitlines() if file.exists() else []

    def test_a_quiet_night_tells_nobody_and_removes_its_copy(self) -> None:
        self.assertEqual(self.night(), 0)
        self.assertEqual(self.lines("sent"), [])
        made, ran, removed = self.lines("calls")
        self.assertEqual(made.replace("new", "remove"), removed)
        self.assertTrue(
            ran.startswith(f"heavy {self.home}/copy python3 tools/mac_night.py ")
        )
        self.assertRegex(ran, r"T02:30:00[+-]\d\d:\d\d$")

    def test_a_failure_reaches_its_owner_and_the_copy_still_goes(self) -> None:
        self.assertEqual(self.night(NIGHT_EXIT="1"), 1)
        owner, message = self.lines("sent")
        self.assertEqual(owner, "go2rust flakes")
        self.assertIn("Failed in the night run: hello_world", message)
        self.assertTrue(self.lines("calls")[-1].startswith("remove night-"))

    def test_a_night_without_its_copy_reaches_its_owner(self) -> None:
        self.assertEqual(self.night(CW_FAILS="yes"), 1)
        self.assertEqual(len(self.lines("sent")), 2)

    def test_the_lead_hears_when_the_owner_is_gone(self) -> None:
        self.assertEqual(self.night(NIGHT_EXIT="1", AWAY="go2rust flakes"), 1)
        self.assertEqual(self.lines("sent")[0], "Hermit · go2rust")

    def test_a_busy_mac_skips_the_night(self) -> None:
        busy = self.run_at(1, LOAD="3.00 27.00 90.00")
        self.assert_skipped(busy, "the load is 27 over 5 minutes and 90 over 15")

    def test_little_room_for_swap_skips_the_night(self) -> None:
        full = self.run_at(1, ROOM="12582912")
        self.assert_skipped(full, "swap has only 12 GiB of disk left to grow into")

    def test_every_third_skipped_night_in_a_row_reaches_its_owner(self) -> None:
        for messages in (0, 0, 1, 1, 1, 2):
            self.assertEqual(self.night(9), 0)
            self.assertEqual(len(self.lines("sent")), 2 * messages)
        owner, message, *_ = self.lines("sent")
        self.assertEqual(owner, "go2rust flakes")
        self.assertIn("skipped 3 nights in a row", message)

    def test_a_night_that_runs_ends_the_row(self) -> None:
        for hour in (9, 9, 1, 9, 9):
            self.assertEqual(self.night(hour), 0)
        self.assertEqual(self.lines("sent"), [])

    def test_a_mac_that_wakes_too_late_skips_the_night(self) -> None:
        self.assert_skipped(self.run_at(9), "it is past 02:30")

    def test_only_the_newest_logs_stay(self) -> None:
        state = self.home / ".local/state/go2rust-night"
        state.mkdir(parents=True)
        for day in range(1, 32):
            _ = (state / f"2020-01-{day:02}-0115.log").write_text("old")
        record = state / "rounds.json"
        _ = record.write_text(json.dumps({}))
        self.assertEqual(self.night(), 0)
        self.assertEqual(len(list(state.glob("20*.log"))), 30)
        self.assertTrue(record.exists())


if __name__ == "__main__":
    _ = unittest.main()
