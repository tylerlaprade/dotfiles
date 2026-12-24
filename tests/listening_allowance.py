from __future__ import annotations

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import override

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "bin" / "listening-allowance"
REFILLS = "2026-12-27T23:32:30Z"


def limit(name: str, remaining: float) -> dict[str, object]:
    return {"id": name, "remaining_fraction": remaining, "reset_time": REFILLS}


def usage(*limits: dict[str, object]) -> str:
    another: dict[str, object] = {"name": "Another", "buckets": ()}
    groups = [another, {"name": "Any", "buckets": limits}]
    return json.dumps({"command": {"data": {"groups": groups}}})


class ListeningAllowanceTest(unittest.TestCase):
    @override
    def setUp(self) -> None:
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def answer(
        self, output: str, *arguments: str, status: int = 0
    ) -> subprocess.CompletedProcess[str]:
        _ = (self.folder / "usage.json").write_text(output)
        agy = self.folder / "agy"
        _ = agy.write_text(
            f"""#!/bin/sh
[ "$*" = 'usage --json' ] || {{ echo "this would spend: $*" >&2; exit 9; }}
cat '{self.folder}/usage.json'
echo 'not signed in' >&2
exit {status}
"""
        )
        agy.chmod(0o755)
        return subprocess.run(
            [SCRIPT, *arguments],
            env={
                **os.environ,
                "PATH": f"{self.folder}:{os.environ['PATH']}",
                "TZ": "America/New_York",
            },
            capture_output=True,
            text=True,
            check=False,
        )

    def test_enough_left_lets_a_batch_start(self) -> None:
        answer = self.answer(
            usage(limit("gemini-5h", 0.1), limit("gemini-weekly", 0.8503))
        )
        self.assertEqual((answer.returncode, answer.stderr), (0, ""))
        self.assertEqual(
            answer.stdout,
            "85.0% of Antigravity's weekly allowance is left; it refills Dec 27 at 18:32 EST.\n",
        )

    def test_less_than_the_floor_refuses_unless_the_caller_overrides_it(self) -> None:
        reading = usage(limit("gemini-weekly", 0.42))
        for arguments, status in (
            ((), 1),
            (("--floor", "43"), 1),
            (("--floor", "42"), 0),
            (("--floor", "0"), 0),
        ):
            with self.subTest(arguments=arguments):
                answer = self.answer(reading, *arguments)
                self.assertEqual(answer.returncode, status)
                self.assertIn("42.0%", answer.stdout)

    def test_none_left_refuses_at_any_floor(self) -> None:
        answer = self.answer(usage(limit("gemini-weekly", 0)), "--floor", "0")
        self.assertEqual(answer.returncode, 1)
        self.assertIn("none is left", answer.stderr)

    def test_an_allowance_it_cannot_read_refuses(self) -> None:
        for output, status, reason in (
            (usage(limit("gemini-5h", 1)), 0, "no single gemini-weekly"),
            ("", 0, "no single gemini-weekly"),
            ("", 1, "not signed in"),
        ):
            with self.subTest(output=output, status=status):
                answer = self.answer(output, "--floor", "0", status=status)
                self.assertEqual((answer.returncode, answer.stdout), (2, ""))
                self.assertIn(reason, answer.stderr)

    def test_a_floor_outside_a_percentage_is_refused(self) -> None:
        self.assertEqual(self.answer("", "--floor", "150").returncode, 2)


if __name__ == "__main__":
    _ = unittest.main()
