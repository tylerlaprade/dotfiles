# Copyright (C) 2026 Tyler Laprade. SPDX-License-Identifier: GPL-3.0-only
from __future__ import annotations

import json
import os
import re
import subprocess
import tempfile
import unittest
import uuid
from pathlib import Path
from typing import cast, final, override

REPOSITORY = Path(__file__).resolve().parents[1]
PROBE_PURGE = REPOSITORY / "scripts" / "probe-purge.py"
REFUSED = 1


@final
class ProbePurgeTest(unittest.TestCase):
    @override
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        self.home = self.root / "home"
        (self.home / ".claude" / "projects").mkdir(parents=True)
        (self.home / ".claude" / "history.jsonl").write_text("")
        (self.home / ".claude.json").write_text(json.dumps({"projects": {}}))

    def add_project(self, folder: Path) -> None:
        folder.mkdir(parents=True, exist_ok=True)
        transcripts = self.transcripts(folder)
        transcripts.mkdir()
        session = uuid.uuid4()
        line = {
            "type": "user",
            "cwd": str(folder),
            "sessionId": str(session),
            "message": {"role": "user", "content": "ok"},
        }
        (transcripts / f"{session}.jsonl").write_text(json.dumps(line) + "\n")
        config_file = self.home / ".claude.json"
        config = cast(
            "dict[str, dict[str, object]]", json.loads(config_file.read_text())
        )
        config["projects"][str(folder)] = {"hasTrustDialogAccepted": True}
        config_file.write_text(json.dumps(config))
        with (self.home / ".claude" / "history.jsonl").open("a") as history:
            history.write(json.dumps({"display": "ok", "project": str(folder)}) + "\n")

    def transcripts(self, folder: Path) -> Path:
        return (
            self.home
            / ".claude"
            / "projects"
            / re.sub(r"[^A-Za-z0-9]", "-", str(folder))
        )

    def project_keys(self) -> list[str]:
        return list(
            cast(
                "dict[str, dict[str, object]]",
                json.loads((self.home / ".claude.json").read_text()),
            )["projects"]
        )

    def history_projects(self) -> list[str]:
        lines = (self.home / ".claude" / "history.jsonl").read_text().splitlines()
        return [cast("dict[str, str]", json.loads(line))["project"] for line in lines]

    def probe_purge(self, *folders: Path) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [str(PROBE_PURGE), *map(str, folders)],
            capture_output=True,
            text=True,
            env={**os.environ, "HOME": str(self.home)},
            check=False,
        )

    def git_init(self, folder: Path) -> None:
        folder.mkdir(parents=True, exist_ok=True)
        subprocess.run(["git", "init", "-q", str(folder)], check=True)

    def test_purges_a_probe_outside_every_repo(self) -> None:
        probe = self.root / "probe"
        sibling = self.root / "probe-two"
        self.add_project(probe)
        self.add_project(sibling)
        result = self.probe_purge(probe)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(f"Purged 3 items for {probe}", result.stdout)
        self.assertFalse(self.transcripts(probe).exists())
        self.assertTrue(self.transcripts(sibling).exists())
        self.assertEqual(self.project_keys(), [str(sibling)])
        self.assertEqual(self.history_projects(), [str(sibling)])

    def test_purges_a_probe_that_is_its_own_repo(self) -> None:
        probe = self.root / "probe-repo"
        self.git_init(probe)
        self.add_project(probe)
        result = self.probe_purge(probe)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(self.transcripts(probe).exists())
        self.assertEqual(self.project_keys(), [])

    def test_refuses_a_probe_inside_a_repo(self) -> None:
        repo = self.root / "repo"
        probe = repo / "scratch" / "probe"
        self.git_init(repo)
        self.add_project(repo)
        self.add_project(probe)
        result = self.probe_purge(probe)
        self.assertEqual(result.returncode, REFUSED)
        self.assertIn(f"inside the git repo {repo}", result.stderr)
        self.assertTrue(self.transcripts(probe).exists())
        self.assertEqual(self.project_keys(), [str(repo), str(probe)])

    def test_refuses_a_folder_with_a_project_under_it(self) -> None:
        parent = self.root / "parent"
        child = parent / "child"
        self.add_project(child)
        result = self.probe_purge(parent)
        self.assertEqual(result.returncode, REFUSED)
        self.assertIn(f"would also delete {self.transcripts(child)}", result.stderr)
        self.assertTrue(self.transcripts(child).exists())
        self.assertEqual(self.project_keys(), [str(child)])

    def test_refuses_a_folder_outside_the_temporary_folders(self) -> None:
        result = self.probe_purge(Path("/opt/probe-purge-test"))
        self.assertEqual(result.returncode, REFUSED)
        self.assertIn("/opt/probe-purge-test is not inside", result.stderr)

    def test_refuses_a_temporary_folder_itself(self) -> None:
        result = self.probe_purge(Path(tempfile.gettempdir()))
        self.assertEqual(result.returncode, REFUSED)
        self.assertIn("is not inside", result.stderr)

    def test_reports_a_folder_with_nothing_to_purge(self) -> None:
        result = self.probe_purge(self.root / "empty")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("nothing to purge", result.stdout)


if __name__ == "__main__":
    unittest.main()
