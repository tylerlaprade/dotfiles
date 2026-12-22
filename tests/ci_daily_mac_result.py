"""Runs scripts/ci/daily-mac-result.py against a stand-in gh, through the daily sync's own report helper."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import override

REPOSITORY = Path(__file__).resolve().parents[1]
SCRIPT = REPOSITORY / "scripts/ci/daily-mac-result.py"
REPORT_ONCE = REPOSITORY / "scripts/sync/report-once.sh"
NOT_ACQUIRED = (
    "The job was not acquired by Runner of type hosted even after multiple attempts"
)
GH = """
import json, sys
from pathlib import Path
state = Path(sys.argv[1])
if sys.argv[2:4] == ["issue", "view"]:
    print("OPEN")
    sys.exit(0)
answers = json.loads((state / "answers.json").read_text())
print(json.dumps(answers[sys.argv[3].removeprefix("repos/tylerlaprade/dotfiles/")]))
"""


class DailyMacResultTest(unittest.TestCase):
    state: Path

    @override
    def setUp(self) -> None:
        self.state = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.program("gh", f'exec "{sys.executable}" -I -c \'{GH}\' "$STATE" "$@"')
        self.program("scutil", "echo Test-Mac")
        self.program(
            "scripts/bin/agent-ledger",
            'printf "%s\\n" "$*" >>"$STATE/filed"\necho https://github.com/issues/1',
        )

    def program(self, name: str, body: str) -> None:
        path = self.state / name
        path.parent.mkdir(parents=True, exist_ok=True)
        _ = path.write_text(f"#!/bin/bash\n{body}\n")
        path.chmod(0o755)

    def newest_run(
        self, conclusion: str, *, hours_ago: float, says: str = "", run: int = 7
    ) -> None:
        started = datetime.now(UTC) - timedelta(hours=hours_ago)
        self.answer(
            [
                {
                    "id": run,
                    "conclusion": conclusion,
                    "created_at": started.strftime("%Y-%m-%dT%H:%M:%SZ"),
                }
            ],
            {
                f"actions/runs/{run}/jobs?per_page=100": {
                    "jobs": [
                        {
                            "id": 1,
                            "name": "mac / offline-mac (agent)",
                            "conclusion": "success",
                        },
                        {"id": 2, "name": "mac / scripts", "conclusion": conclusion},
                    ]
                },
                "check-runs/2/annotations": [
                    {"annotation_level": "notice", "message": "Longer queues today"},
                    {"annotation_level": "failure", "message": says},
                ],
            },
        )

    def answer(self, runs: list[object], others: dict[str, object]) -> None:
        listing = (
            "actions/workflows/daily-mac.yml/runs?branch=master"
            "&status=completed&per_page=1"
        )
        _ = (self.state / "answers.json").write_text(
            json.dumps({listing: {"workflow_runs": runs}, **others})
        )

    def filed_by_the_sync(self) -> list[str]:
        done = subprocess.run(
            [
                "/bin/bash",
                "-uc",
                f'source "{REPORT_ONCE}"; reported_step "daily Mac checks" "{SCRIPT}" tylerlaprade/dotfiles daily-mac.yml',
            ],
            env={
                "HOME": str(self.state),
                "DOTFILES": str(self.state),
                "STATE": str(self.state),
                "PATH": f"{self.state}:{os.environ['PATH']}",
            },
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(done.returncode, 0, done.stderr)
        filed = self.state / "filed"
        return filed.read_text().split("feedback ")[1:] if filed.exists() else []

    def test_a_passed_run_files_nothing(self) -> None:
        self.newest_run("success", hours_ago=2)
        self.assertEqual(self.filed_by_the_sync(), [])

    def test_a_failed_test_is_filed_once_though_it_fails_every_day(self) -> None:
        for run in (7, 8):
            self.newest_run(
                "failure", hours_ago=2, says="Failed: tests/heavy.py", run=run
            )
            [filed] = self.filed_by_the_sync()
            self.assertIn("mac / scripts ended failure: Failed: tests/heavy.py", filed)
            self.assertNotIn("offline-mac (agent)", filed)

    def test_a_run_github_gave_no_mac_is_filed_with_githubs_words(self) -> None:
        self.newest_run("cancelled", hours_ago=2, says=NOT_ACQUIRED)
        [filed] = self.filed_by_the_sync()
        self.assertIn(NOT_ACQUIRED, filed)

    def test_a_day_with_no_finished_run_is_filed_once(self) -> None:
        self.newest_run("success", hours_ago=50)
        self.assertEqual(len(self.filed_by_the_sync()), 1)
        [filed] = self.filed_by_the_sync()
        self.assertIn(
            "No run of dotfiles's daily Mac checks has finished since the one of", filed
        )

    def test_no_finished_run_at_all_is_filed(self) -> None:
        self.answer([], {})
        [filed] = self.filed_by_the_sync()
        self.assertIn("No run of dotfiles's daily Mac checks has finished yet", filed)

    def test_the_agent_macs_daily_sync_runs_it(self) -> None:
        sync = (REPOSITORY / "scripts/sync/sync-dotfiles.sh").read_text()
        for repository, workflow in (
            ("dotfiles", "daily-mac.yml"),
            ("session-guard", "mac.yml"),
            ("claude-title", "mac.yml"),
        ):
            self.assertIn(
                f'"$SNAPSHOT/scripts/ci/daily-mac-result.py" tylerlaprade/{repository} {workflow}\n',
                sync,
            )


if __name__ == "__main__":
    _ = unittest.main()
