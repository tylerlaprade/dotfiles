"""A scratch repository whose pushes run scripts/push-tests.py, for the hook's tests."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import override

REPOSITORY = Path(__file__).resolve().parents[2]
HOOK = REPOSITORY / "scripts" / "push-tests.py"
HEAVY_STARTED = "2026-12-04T22:00:00+00:00"
FAKE_HEAVY = f"""#!/bin/sh
echo "$*" >> "$HEAVY_LOG"
[ "$1" = --pre-push ] || exit 2
shift
if [ -n "$PUSH_TEST_QUEUE" ]; then
    exec 3<>"$PUSH_TEST_QUEUE"
    echo "queued in heavy $PPID" >&2
    read -r answer <&3 || exit 1
    exec 3>&-
    [ "$answer" = run ] || exit 1
elif [ -n "$GATE" ]; then
    echo "queued in heavy" >&2
fi
HEAVY_STARTED={HEAVY_STARTED} exec "$@"
"""
PAUSED_CHECK = """#!/opt/homebrew/bin/python3
import json
import os
import sys
from datetime import UTC, datetime
from pathlib import Path

home = Path.home()
with (home / "runs").open("a") as runs:
    _ = runs.write("run\\n")
count = len((home / "runs").read_text().splitlines())
paused = json.loads((home / "pause.json").read_text())
if count == 1 and paused["paused"]:
    job = {"group": os.getpgrp(), "started": paused["started"]}
    at = paused["at"] or datetime.now(UTC).isoformat()
    record = home / ".local/state/agents/memory-episode.json"
    record.parent.mkdir(parents=True)
    actions = [{"at": at, "verb": "paused", "job": job}]
    _ = record.write_text(json.dumps({"episode": {"actions": actions}}))
print("run", count)
sys.exit(count < paused["passesOnRun"])
"""
WIDGET = "#!/bin/sh\necho ok\n"
BROKEN_WIDGET = "#!/bin/sh\necho broken\n"
WIDGET_TEST = """import subprocess
import unittest
from pathlib import Path

FIXTURE = "settings.json"


class WidgetTest(unittest.TestCase):
    def test_widget_says_ok(self) -> None:
        widget = Path(__file__).resolve().parents[1] / "scripts/bin/widget"
        self.assertEqual(subprocess.run([widget], capture_output=True, text=True, check=False).stdout, "ok\\n")
"""
PASSING_TEST = """import unittest

NAMES = '''{names}'''


class NamesTest(unittest.TestCase):
    def test_passes(self) -> None:
        pass
"""
GATED_TEST = """import os
import time
import unittest
from pathlib import Path

GATE = Path(os.environ["GATE"])


class GatedTest(unittest.TestCase):
    def test_waits_for_the_gate(self) -> None:
        widget = Path(__file__).resolve().parents[1] / "scripts/widget.sh"
        with (GATE / "runs").open("a") as runs:
            _ = runs.write(f"{{os.getppid()}}\\n")
        deadline = time.monotonic() + 30
        while not (GATE / "open").exists():
            self.assertLess(time.monotonic(), deadline, "the gate never opened")
            time.sleep(0.02)
        self.assertIn("{expected}", widget.read_text())
"""
CONFIG = """[user]
\tname = Tyler
\temail = tyler@example.com
[commit]
\tgpgsign = false
[init]
\tdefaultBranch = master
[maintenance]
\tauto = false
"""


class ScratchPush(unittest.TestCase):
    repository_name = "work"
    snapshot_name = "dotfiles"
    hook: Path
    home: Path
    config: Path
    heavy_log: Path
    origin: Path
    work: Path
    env: dict[str, str]

    @override
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        tools = root / "tools" / "scripts"
        (tools / "bin").mkdir(parents=True)
        _ = shutil.copy(HOOK, tools / "push-tests.py")
        _ = shutil.copy(HOOK.with_name("markdown-links.py"), tools)
        _ = (tools / "bin" / "heavy").write_text(FAKE_HEAVY)
        (tools / "bin" / "heavy").chmod(0o755)
        self.hook = tools / "push-tests.py"
        self.home = root / "home"
        self.home.mkdir()
        self.config = root / "gitconfig"
        _ = self.config.write_text(CONFIG)
        self.heavy_log = root / "heavy.log"
        self.origin = root / "origin.git"
        self.work = root / self.repository_name
        outside_git = {
            name: value
            for name, value in os.environ.items()
            if not name.startswith("GIT_")
        }
        self.env = {
            **outside_git,
            "HOME": str(self.home),
            "GIT_CONFIG_GLOBAL": str(self.config),
            "GIT_CONFIG_NOSYSTEM": "1",
            "HEAVY_LOG": str(self.heavy_log),
        }
        _ = subprocess.run(
            ["git", "init", "--quiet", "--bare", self.origin], env=self.env, check=True
        )
        _ = subprocess.run(
            ["git", "init", "--quiet", self.work], env=self.env, check=True
        )
        _ = self.git("remote", "add", "origin", str(self.origin))

    def git(self, *arguments: str) -> str:
        return subprocess.run(
            ["git", *arguments],
            cwd=self.work,
            env=self.env,
            check=True,
            capture_output=True,
            text=True,
        ).stdout

    def write(self, files: dict[str, str]) -> None:
        for name, text in files.items():
            path = self.work / name
            path.parent.mkdir(parents=True, exist_ok=True)
            _ = path.write_text(text)
            path.chmod(0o755 if text.startswith("#!") else 0o644)

    def commit(self, files: dict[str, str]) -> str:
        self.write(files)
        _ = self.git("add", "--all")
        _ = self.git("commit", "--quiet", "--message", "change")
        return self.git("rev-parse", "HEAD").strip()

    def start(self, files: dict[str, str]) -> None:
        _ = self.commit(files)
        _ = self.git("push", "--quiet", "origin", "master")
        with self.config.open("a") as config:
            _ = config.write(
                f'[hook "push-tests"]\n\tevent = pre-push\n\tcommand = {self.hook}\n'
            )

    def push(self) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["git", "push", "origin", "master"],
            cwd=self.work,
            env=self.env,
            check=False,
            capture_output=True,
            text=True,
        )

    def snapshot(self, commit: str) -> None:
        snapshot = self.home / ".local" / "share" / self.snapshot_name / commit
        snapshot.mkdir(parents=True)
        archive = subprocess.run(
            ["git", "archive", commit],
            cwd=self.work,
            env=self.env,
            check=True,
            capture_output=True,
        )
        _ = subprocess.run(
            ["tar", "-x", "-C", snapshot], input=archive.stdout, check=True
        )
        (snapshot / ".in-use").touch()

    def pause_during_the_first_run(
        self,
        *,
        paused: bool = True,
        started: str = HEAVY_STARTED,
        at: str | None = None,
        passes_on_run: int = 2,
    ) -> None:
        _ = (self.home / "pause.json").write_text(
            json.dumps(
                {
                    "paused": paused,
                    "started": started,
                    "at": at,
                    "passesOnRun": passes_on_run,
                }
            )
        )

    def paused_check_runs(self) -> int:
        return len((self.home / "runs").read_text().splitlines())

    def lose_the_next_push(self) -> None:
        lost = self.origin / "hooks" / "pre-receive"
        _ = lost.write_text('#!/bin/sh\nrm "$0"\necho connection lost >&2\nexit 1\n')
        lost.chmod(0o755)

    def heavy_runs(self) -> list[str]:
        return (
            self.heavy_log.read_text().splitlines() if self.heavy_log.exists() else []
        )

    def results(self) -> Path:
        return self.home / ".local/state/push-tests"

    def flakes(self) -> list[Path]:
        return sorted((self.results() / "flakes").glob("*/*/*"))

    def remote_has(self, commit: str) -> bool:
        heads = subprocess.run(
            ["git", "--git-dir", self.origin, "rev-parse", "master"],
            env=self.env,
            check=True,
            capture_output=True,
            text=True,
        )
        return heads.stdout.strip() == commit
