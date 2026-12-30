from __future__ import annotations

import hashlib
import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import final, override

SCRIPT = Path(__file__).resolve().parents[1] / "scripts/sync/verify_history.py"


@unittest.skipUnless(shutil.which("restic"), "restic is required")
@final
class VerifyHistoryTest(unittest.TestCase):
    @classmethod
    @override
    def setUpClass(cls) -> None:
        root = Path(cls.enterClassContext(tempfile.TemporaryDirectory())).resolve()
        cls.legacy = root / "Backups" / "air"
        cls.scratch = root / "scratch"
        cls.scratch.mkdir()
        cls.baseline = root / "baseline.jsonl"
        cls.repo = root / "repo"
        cls.transcript = cls.legacy / "nested" / ("session " + "界" * 45 + ".jsonl")
        cls.transcript.parent.mkdir(parents=True)
        (cls.legacy / "empty-directory").mkdir()
        cls.contents = b"line\n" * 300_000
        cls.transcript.write_bytes(cls.contents)
        (cls.legacy / "empty-file").touch()
        rows: list[dict[str, str | int]] = [
            {"type": "dir", "path": path} for path in (".", "nested", "empty-directory")
        ]
        for file in (cls.transcript, cls.legacy / "empty-file"):
            contents = file.read_bytes()
            rows.append(
                {
                    "type": "file",
                    "path": file.relative_to(cls.legacy).as_posix(),
                    "size": len(contents),
                    "sha256": hashlib.sha256(contents).hexdigest(),
                }
            )
        cls.baseline.write_text("".join(f"{json.dumps(row)}\n" for row in rows))

        password = root / "password"
        password.write_text("synthetic-restic-test\n")
        cls.env = {
            key: value
            for key, value in os.environ.items()
            if not key.startswith("RESTIC_")
        }
        cls.env["RESTIC_PASSWORD_COMMAND"] = f"cat {shlex.quote(str(password))}"
        cls.restic("init")
        cls.restic("backup", "--tag", "legacy-air", str(cls.legacy))
        cls.transcript.write_bytes(cls.contents.replace(b"line", b"edit"))
        cls.restic("backup", "--tag", "legacy-pro", str(cls.legacy))
        live = root / "live.jsonl"
        live.write_text("a newer transcript\n")
        cls.restic("backup", "--tag", "live", str(live))
        live.write_text("a newer transcript\na later line\n")
        cls.transcript.write_bytes(cls.contents)

    @classmethod
    def restic(cls, *args: str) -> None:
        result = subprocess.run(
            ["restic", "--no-cache", "--repo", str(cls.repo), *args],
            env=cls.env,
            capture_output=True,
            text=True,
            check=False,
        )
        if result.returncode != 0:
            raise AssertionError(result.stderr)

    def verify(self, tag: str, *options: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [
                sys.executable,
                str(SCRIPT),
                str(self.repo),
                tag,
                str(self.legacy),
                str(self.baseline),
                str(self.scratch),
                *options,
            ],
            env=self.env,
            capture_output=True,
            text=True,
            check=False,
        )

    def test_full_restore_and_check_other_snapshot_data(self) -> None:
        result = self.verify("legacy-air", "--verify-others")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("restic check --read-data", result.stdout)
        self.assertEqual(list(self.scratch.iterdir()), [])
        self.assertEqual(self.transcript.read_bytes(), self.contents)

    def test_snapshot_with_same_size_changed_contents_fails(self) -> None:
        result = self.verify("legacy-pro")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("restored backup file differs", result.stderr)
        self.assertEqual(list(self.scratch.iterdir()), [])

    def test_raw_backup_extra_and_missing_paths_fail(self) -> None:
        extra = self.legacy / "extra"
        extra.mkdir()
        try:
            result = self.verify("legacy-air")
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("raw backup has unexpected", result.stderr)
            self.assertTrue(extra.is_dir())
        finally:
            extra.rmdir()
        empty = self.legacy / "empty-file"
        empty.unlink()
        try:
            result = self.verify("legacy-air")
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("raw backup is missing", result.stderr)
        finally:
            empty.touch()
