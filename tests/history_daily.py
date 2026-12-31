from __future__ import annotations

import re
import subprocess
import tempfile
import unittest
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
            "REPO": state / "repo",
        }.items():
            self.enterContext(patch.object(history, key, value))

    def test_sync_starts_our_own_commands_by_full_path(self) -> None:
        scripts = Path(__file__).resolve().parents[1] / "scripts"
        started: list[str] = re.findall(
            r'reported_step "[^"]+" (\S+)',
            (scripts / "sync/sync-dotfiles.sh").read_text(),
        )
        self.assertGreater(len(started), 0)
        ours = {path.name for path in (scripts / "bin").iterdir()}
        self.assertEqual(ours.intersection(started), set())

    def test_personal_backup_reports_each_missed_night(self) -> None:
        (history.STATE / "air").touch()
        with (
            patch.object(subprocess, "call", return_value=255),
            self.assertRaises(SystemExit),
        ):
            history.personal("host")

    def test_air_success_updates_pro_only_after_backup(self) -> None:
        with (
            patch.object(subprocess, "call", return_value=0),
            patch.object(history, "backup", return_value="b" * 64) as backup,
            patch.object(subprocess, "check_call") as remote,
        ):
            history.personal("host")
            backup.assert_called_once_with("air", "host")
            remote.assert_called_once_with(
                [
                    "ssh",
                    *history.SSH.split(),
                    "host",
                    ".local/share/dotfiles/current/scripts/sync/history_backup.py",
                    "receive",
                    "b" * 64,
                ]
            )

    def test_overdue_offline_backup_fails(self) -> None:
        with (
            patch.object(subprocess, "call", return_value=255),
            self.assertRaisesRegex(SystemExit, "overdue"),
        ):
            history.personal("host")

    def test_retry_then_fail(self) -> None:
        with (
            patch.object(subprocess, "call", return_value=0),
            patch.object(
                history,
                "backup",
                side_effect=subprocess.CalledProcessError(1, "restic"),
            ) as backup,
            self.assertRaises(subprocess.CalledProcessError),
        ):
            history.personal("host")
        self.assertEqual(backup.call_count, 2)
        self.assertFalse((history.STATE / "air").exists())

    def test_no_upload_below_reserve(self) -> None:
        self.fixture()
        with (
            patch.object(history, "quota", return_value=history.RESERVE),
            patch.object(subprocess, "check_call"),
            self.assertRaisesRegex(SystemExit, "200 GB"),
        ):
            history.publish()
        self.assertFalse(history.CLOUD.exists())

    def fixture(self) -> None:
        for name in ("config", "keys/", "data/aa/", "index/", "snapshots/"):
            path = history.REPO / (name + "a" * 64 if name.endswith("/") else name)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"sample")

    def test_existing_objects_are_not_replaced(self) -> None:
        self.fixture()
        history.CLOUD.mkdir()
        config = history.CLOUD / "config"
        config.write_bytes(b"old")
        seen: list[str] = []

        def observe(files: list[Path]) -> None:
            seen.append(files[0].parts[0])

        with (
            patch.object(history, "quota", return_value=10**12),
            patch.object(subprocess, "check_call") as check,
            patch.object(history, "enable_downloads") as enable,
            patch.object(history, "evict") as evict,
            patch.object(
                history,
                "confirm",
                side_effect=observe,
            ),
        ):
            history.publish()
            self.assertEqual(seen, ["config", "keys", "data", "index", "snapshots"])
            self.assertEqual(config.read_bytes(), b"old")
            self.assertTrue((history.CLOUD / "snapshots" / ("a" * 64)).exists())
            history.publish()
            self.assertEqual(check.call_count, 3)
            enable.assert_called_once()
            self.assertEqual(evict.call_count, 2)

    def test_stale_quota_cannot_spend_reserve(self) -> None:
        self.fixture()
        with (
            patch.object(history, "quota", return_value=history.RESERVE + 12),
            patch.object(subprocess, "check_call"),
            patch.object(history, "confirm"),
            self.assertRaises(SystemExit),
        ):
            history.publish()
        self.assertFalse((history.CLOUD / "snapshots").exists())
        self.assertFalse((history.STATE / "published").exists())

    def test_unconfirmed_files_never_advance_publication(self) -> None:
        self.fixture()
        with (
            patch.object(history, "quota", return_value=10**12),
            patch.object(subprocess, "check_call"),
            patch.object(history, "confirm", side_effect=TimeoutError),
            patch.object(history, "evict") as evict,
            self.assertRaises(TimeoutError),
        ):
            history.publish()
        self.assertFalse((history.STATE / "published").exists())
        evict.assert_not_called()

    def test_air_after_inventory_gets_one_extra_publish(self) -> None:
        self.fixture()
        late = "b" * 64
        first = "a" * 64
        history.stamp("pro", first)

        def arrival(files: list[Path]) -> None:
            if files[0].parts[0] == "data":
                (history.REPO / "snapshots" / late).write_bytes(b"new")
                history.stamp("air", late)

        with (
            patch.object(history, "quota", return_value=10**12),
            patch.object(subprocess, "check_call"),
            patch.object(history, "confirm", side_effect=arrival),
            patch.object(history, "enable_downloads"),
            patch.object(history, "evict") as evict,
        ):
            history.publish()
            receipt = history.STATE / "published"
            self.assertEqual(receipt.read_text(), first)
            self.assertFalse((history.CLOUD / "snapshots" / late).exists())
            history.publish(late)
            history.publish(late)
            self.assertEqual(set(receipt.read_text().split()), {first, late})
            self.assertEqual(evict.call_count, 2)
            self.assertEqual((history.CLOUD / "snapshots" / late).read_bytes(), b"new")
