from __future__ import annotations

import fcntl
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import final, override

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "bin" / "repo-snapshot.sh"


@final
class RepoSnapshotTest(unittest.TestCase):
    @override
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.home = Path(directory.name).resolve()
        self.repository = self.home / "Code" / "agents"
        self.repository.mkdir(parents=True)
        self.snapshots = self.home / ".local" / "share" / "agents"
        self.git("init", "--quiet", "-b", "master")
        self.git("config", "user.name", "Test")
        self.git("config", "user.email", "test@example.com")

    def git(self, *arguments: str) -> str:
        return subprocess.run(
            ["git", "-C", str(self.repository), *arguments], capture_output=True, text=True, check=True
        ).stdout.strip()

    def committed(self, text: str) -> str:
        (self.repository / "lib").mkdir(exist_ok=True)
        (self.repository / "lib" / "memory.py").write_text(text)
        self.git("add", ".")
        self.git("commit", "--quiet", "-m", text)
        return self.git("rev-parse", "HEAD")

    def refreshed(self) -> None:
        ran = self.snapshot()
        self.assertEqual(ran.returncode, 0, ran.stderr)

    def snapshot(self) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [str(SCRIPT), "agents"], capture_output=True, text=True, check=False, env={"HOME": str(self.home), "PATH": "/usr/bin:/bin"}
        )

    def kept(self) -> set[str]:
        return {path.name for path in self.snapshots.iterdir() if path.is_dir() and not path.is_symlink()}

    def test_a_commit_is_extracted_compiled_and_made_current(self) -> None:
        commit = self.committed("ONE = 1\n")
        self.refreshed()
        self.assertEqual((self.snapshots / "current").readlink().name, commit)
        self.assertEqual((self.snapshots / commit / "lib" / "memory.py").read_text(), "ONE = 1\n")
        self.assertTrue(any((self.snapshots / commit / "lib" / "__pycache__").glob("memory.*.pyc")))
        self.assertTrue((self.snapshots / commit / ".in-use").exists())

    def test_an_uncommitted_edit_never_reaches_the_snapshot(self) -> None:
        commit = self.committed("ONE = 1\n")
        (self.repository / "lib" / "memory.py").write_text("half an edit\n")
        self.refreshed()
        self.assertEqual((self.snapshots / commit / "lib" / "memory.py").read_text(), "ONE = 1\n")

    def test_a_commit_whose_python_does_not_compile_never_goes_live(self) -> None:
        good = self.committed("ONE = 1\n")
        self.refreshed()
        broken = self.committed("def broken(:\n")
        ran = self.snapshot()
        self.assertNotEqual(ran.returncode, 0)
        self.assertIn("SyntaxError", ran.stderr)
        self.assertEqual((self.snapshots / "current").readlink().name, good)
        self.assertEqual(self.kept(), {good})
        failure = self.home / ".local" / "state" / "repo-snapshot" / "agents.failed"
        commit, *error = failure.read_text().splitlines()
        self.assertEqual(commit, broken)
        self.assertEqual(error[0], "*** Error compiling 'lib/memory.py'...")
        self.assertEqual(error[1], '  File "lib/memory.py", line 1')
        self.assertEqual(error[-1], "SyntaxError: invalid syntax")
        fixed = self.committed("ONE = 1\n")
        self.refreshed()
        self.assertEqual((self.snapshots / "current").readlink().name, fixed)
        self.assertFalse(failure.exists())

    def test_it_keeps_the_commit_before_and_removes_older_ones_nothing_holds(self) -> None:
        first = self.committed("ONE = 1\n")
        self.refreshed()
        second = self.committed("TWO = 2\n")
        self.refreshed()
        self.assertEqual((self.snapshots / "previous").readlink().name, first)
        held = os.open(self.snapshots / first / ".in-use", os.O_RDONLY)
        fcntl.lockf(held, fcntl.LOCK_SH)
        third = self.committed("THREE = 3\n")
        self.refreshed()
        self.assertEqual(self.kept(), {first, second, third})
        os.close(held)
        self.refreshed()
        self.assertEqual(self.kept(), {second, third})
        self.assertEqual((self.snapshots / "current").readlink().name, third)
        self.assertEqual((self.snapshots / "previous").readlink().name, second)


if __name__ == "__main__":
    unittest.main()
