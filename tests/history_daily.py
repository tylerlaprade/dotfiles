from __future__ import annotations

import json
import subprocess
import tempfile
import unittest
from datetime import UTC, datetime
from pathlib import Path
from typing import final, override
from unittest.mock import patch

from scripts.sync import history_backup as history


@final
class DailyTest(unittest.TestCase):
    @override
    def setUp(self) -> None:
        state = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        for key, value in {
            "STATE": state,
            "CLOUD": state / "cloud",
            "REPOSITORY": state / "repo",
            "RECEIPTS": state / "receipts",
        }.items():
            self.enterContext(patch.object(history, key, value))

    def test_no_stale_success_when_offline(self) -> None:
        with patch.object(
            subprocess, "run", return_value=subprocess.CompletedProcess([], 255)
        ):
            with self.assertRaisesRegex(SystemExit, "overdue"):
                history.personal("host")
            (history.STATE / "last-success").touch()
            history.personal("host")

    def test_one_retry_then_success(self) -> None:
        with (
            patch.object(
                subprocess, "run", return_value=subprocess.CompletedProcess([], 0)
            ),
            patch.object(
                history,
                "backup",
                side_effect=[subprocess.CalledProcessError(1, "restic"), None],
            ) as backup,
        ):
            history.personal("host")
            self.assertEqual(backup.call_count, 2)
            self.assertTrue((history.STATE / "last-success").exists())

    def test_repeated_failure_is_visible(self) -> None:
        with (
            patch.object(
                subprocess, "run", return_value=subprocess.CompletedProcess([], 0)
            ),
            patch.object(
                history,
                "backup",
                side_effect=subprocess.CalledProcessError(1, "restic"),
            ) as backup,
        ):
            with self.assertRaises(subprocess.CalledProcessError):
                history.personal("host")
            self.assertEqual(backup.call_count, 2)
            self.assertFalse((history.STATE / "last-success").exists())

    def test_check_each_month_only_after_publish(self) -> None:
        with (
            patch.object(history, "run") as run,
            patch.object(history, "confirm_delivery"),
            patch.object(history, "cloud_paths"),
        ):
            history.publish()
            self.assertEqual(
                [call.args[3] for call in run.call_args_list], ["publish", "verify"]
            )
            month = datetime.now(UTC).strftime("%Y-%m")
            (history.RECEIPTS / "monthly-size.json").write_text(
                json.dumps({month: {"bytes": 500}})
            )
            run.reset_mock()
            history.publish()
            self.assertEqual([call.args[3] for call in run.call_args_list], ["publish"])

    def test_quota_failure_stops_before_restore(self) -> None:
        with patch.object(
            history, "run", side_effect=subprocess.CalledProcessError(1, "publish")
        ) as run:
            with self.assertRaises(subprocess.CalledProcessError):
                history.publish()
            self.assertEqual(run.call_count, 1)

    def staged(self) -> None:
        history.RECEIPTS.mkdir()
        objects = ["config", "snapshots/previous"]
        for name in objects:
            path = history.CLOUD / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.touch()
        (history.RECEIPTS / "published.json").write_text(
            json.dumps({"objects": objects})
        )

    def test_missing_object_blocks_delivery(self) -> None:
        self.staged()
        (history.CLOUD / "config").unlink()
        with self.assertRaisesRegex(ValueError, "Missing iCloud"):
            history.confirm_delivery()
        self.assertFalse((history.RECEIPTS / "uploaded.json").exists())

    def test_delivery_of_old_snapshot_does_not_clear_local_failure(self) -> None:
        self.staged()
        (history.STATE / "pro-attempt").write_text("failed")
        history.write_receipt(
            history.STATE / "pro-completed.json",
            {"attempt": "previous", "id": "previous"},
        )
        with (
            patch.object(history, "newest_snapshots", return_value={}),
            self.assertRaisesRegex(ValueError, "latest Pro"),
        ):
            history.confirm_delivery()
        self.assertTrue((history.RECEIPTS / "uploaded.json").exists())

    def test_stale_air_snapshot_is_reported_after_confirmed_upload(self) -> None:
        self.staged()
        (history.STATE / "pro-attempt").write_text("current")
        history.write_receipt(
            history.STATE / "pro-completed.json",
            {"attempt": "current", "id": "previous"},
        )
        with (
            patch.object(
                history,
                "newest_snapshots",
                return_value={
                    "pro": datetime.now(UTC).isoformat(),
                    "air": "2020-01-01T00:00:00Z",
                },
            ),
            self.assertRaisesRegex(ValueError, "recent air"),
        ):
            history.confirm_delivery()
