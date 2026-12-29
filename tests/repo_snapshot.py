from __future__ import annotations

import fcntl
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import final, override
from unittest import mock

from tests.lib.git_config import TEST_GIT_CONFIG

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "bin" / "repo-snapshot.sh"

PAUSED_WITH_ITS_PARENT = """\
(while kill -CONT $$ $PPID; do sleep 0.05; done) >/dev/null 2>&1 &
kill -STOP $PPID $$
"""


@final
class RepoSnapshotTest(unittest.TestCase):
    @override
    def setUp(self) -> None:
        self.enterContext(
            mock.patch.dict(os.environ, {"GIT_CONFIG_GLOBAL": TEST_GIT_CONFIG})
        )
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
            ["git", "-C", str(self.repository), *arguments],
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()

    def committed(self, text: str, path: str = "lib/memory.py") -> str:
        (self.repository / path).parent.mkdir(parents=True, exist_ok=True)
        (self.repository / path).write_text(text)
        self.git("add", ".")
        self.git("commit", "--quiet", "-m", text)
        return self.git("rev-parse", "HEAD")

    def codex_that_reports_each_trust(self) -> None:
        codex = self.home / "bin" / "codex"
        codex.parent.mkdir()
        codex.write_text("#!/bin/sh\n")
        codex.chmod(0o755)
        trust = self.repository / "scripts" / "sync" / "trust-codex-hooks.py"
        trust.parent.mkdir(parents=True)
        trust.write_text(
            '#!/bin/sh\n""":"\nreadlink "$HOME/.local/share/agents/current"\nexit 1\n":"""\n'
        )
        trust.chmod(0o755)

    def failure(self) -> Path:
        return self.home / ".local" / "state" / "repo-snapshot" / "agents.failed"

    def refreshed(self) -> None:
        ran = self.snapshot()
        self.assertEqual(ran.returncode, 0, ran.stderr)

    def snapshot(self) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [str(SCRIPT), "agents"],
            capture_output=True,
            text=True,
            check=False,
            env={"HOME": str(self.home), "PATH": f"{self.home}/bin:/usr/bin:/bin"},
        )

    def kept(self) -> set[str]:
        return {
            path.name
            for path in self.snapshots.iterdir()
            if path.is_dir() and not path.is_symlink()
        }

    def test_a_commit_is_extracted_compiled_and_made_current(self) -> None:
        commit = self.committed("ONE = 1\n")
        self.refreshed()
        self.assertEqual((self.snapshots / "current").readlink().name, commit)
        self.assertEqual(
            (self.snapshots / commit / "lib" / "memory.py").read_text(), "ONE = 1\n"
        )
        self.assertTrue(
            any((self.snapshots / commit / "lib" / "__pycache__").glob("memory.*.pyc"))
        )
        self.assertTrue((self.snapshots / commit / ".in-use").exists())

    def test_a_snapshot_is_built_though_it_is_paused_while_it_reads_from_a_program(
        self,
    ) -> None:
        self.codex_that_reports_each_trust()
        _ = self.committed("{}\n", ".codex/hooks/global.json")
        self.refreshed()
        commit = self.committed("second = 2\n")
        programs = self.home / "bin"
        for name in ("git", "mktemp"):
            program = programs / name
            program.write_text(
                f'#!/bin/sh\n{PAUSED_WITH_ITS_PARENT}exec /usr/bin/{name} "$@"\n'
            )
            program.chmod(0o755)
        ran = self.snapshot()
        self.assertEqual((ran.returncode, ran.stdout), (0, ""), ran.stderr)
        self.assertEqual((self.snapshots / "current").readlink(), Path(commit))

    def test_an_uncommitted_edit_never_reaches_the_snapshot(self) -> None:
        commit = self.committed("ONE = 1\n")
        (self.repository / "lib" / "memory.py").write_text("half an edit\n")
        self.refreshed()
        self.assertEqual(
            (self.snapshots / commit / "lib" / "memory.py").read_text(), "ONE = 1\n"
        )

    def test_a_commit_whose_python_does_not_compile_never_goes_live(self) -> None:
        good = self.committed("ONE = 1\n")
        self.refreshed()
        broken = self.committed("def broken(:\n")
        ran = self.snapshot()
        self.assertNotEqual(ran.returncode, 0)
        self.assertIn("SyntaxError", ran.stderr)
        self.assertEqual((self.snapshots / "current").readlink().name, good)
        self.assertEqual(self.kept(), {good})
        failure = self.failure()
        commit, *error = failure.read_text().splitlines()
        self.assertEqual(commit, broken)
        self.assertEqual(error[0], "*** Error compiling 'lib/memory.py'...")
        self.assertEqual(error[1], '  File "lib/memory.py", line 1')
        self.assertEqual(error[-1], "SyntaxError: invalid syntax")
        fixed = self.committed("ONE = 1\n")
        self.refreshed()
        self.assertEqual((self.snapshots / "current").readlink().name, fixed)
        self.assertFalse(failure.exists())

    def test_a_commit_with_a_broken_bash_hook_never_goes_live(self) -> None:
        good = self.committed("#!/bin/bash\necho ok\n", ".claude/hooks/heavy-guard.sh")
        self.refreshed()
        broken = self.committed(
            "#!/bin/bash\nif true; then\n  echo ok\n", ".claude/hooks/heavy-guard.sh"
        )
        ran = self.snapshot()
        self.assertNotEqual(ran.returncode, 0)
        self.assertEqual((self.snapshots / "current").readlink().name, good)
        commit, *error = self.failure().read_text().splitlines()
        self.assertEqual(commit, broken)
        self.assertIn(
            ".claude/hooks/heavy-guard.sh: line 4: syntax error: unexpected end of file",
            error,
        )
        later = self.committed("ONE = 1\n")
        self.assertNotEqual(self.snapshot().returncode, 0)
        self.assertEqual(self.failure().read_text().splitlines()[0], later)
        fixed = self.committed(
            "#!/bin/bash\necho fixed\n", ".claude/hooks/heavy-guard.sh"
        )
        self.refreshed()
        self.assertEqual((self.snapshots / "current").readlink().name, fixed)
        self.assertFalse(self.failure().exists())

    def test_a_zsh_script_is_checked_with_zsh_through_env(self) -> None:
        self.committed("ONE = 1\n")
        self.refreshed()
        self.committed(
            '#!/usr/bin/env zsh\nprint ${(f)"$(true)"}\nfor x in a; do\n',
            "scripts/bin/tool",
        )
        self.assertNotEqual(self.snapshot().returncode, 0)
        self.assertIn("scripts/bin/tool:4: parse error", self.failure().read_text())

    def test_only_scripts_changed_since_the_live_commit_are_checked(self) -> None:
        live = self.committed("#!/bin/bash\nif true; then\n", "scripts/old.sh")
        (self.snapshots / live).mkdir(parents=True)
        (self.snapshots / live / ".in-use").touch()
        (self.snapshots / "current").symlink_to(live)
        later = self.committed("ONE = 1\n")
        self.refreshed()
        self.assertEqual((self.snapshots / "current").readlink().name, later)

    def test_with_current_on_the_working_tree_every_script_is_checked(self) -> None:
        self.committed("#!/bin/sh\nif true; then\n", "scripts/old.sh")
        self.snapshots.mkdir(parents=True)
        (self.snapshots / "current").symlink_to(self.repository)
        self.committed("ONE = 1\n")
        self.assertNotEqual(self.snapshot().returncode, 0)
        self.assertIn("scripts/old.sh:", self.failure().read_text())
        self.assertEqual((self.snapshots / "current").readlink(), self.repository)

    def test_changed_codex_hooks_are_trusted_once_they_are_live_and_a_failed_trust_fails_nothing(
        self,
    ) -> None:
        self.codex_that_reports_each_trust()
        self.committed("ONE = 1\n")
        self.assertEqual(self.snapshot().stdout, "")
        hooks = self.committed("{}\n", ".codex/hooks/global.json")
        ran = self.snapshot()
        self.assertEqual((ran.returncode, ran.stdout.strip()), (0, hooks), ran.stderr)
        self.assertEqual(self.snapshot().stdout, "")
        self.committed("TWO = 2\n")
        self.assertEqual(self.snapshot().stdout, "")

    def test_it_keeps_the_commit_before_and_removes_older_ones_nothing_holds(
        self,
    ) -> None:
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
