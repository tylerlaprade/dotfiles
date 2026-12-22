# Copyright (C) 2026 Tyler Laprade. SPDX-License-Identifier: GPL-3.0-only
"""Runs restart-changed-agents.py on launch agents linked from a scratch repo, with launchctl and ps faked."""

from __future__ import annotations

import os
import plistlib
import re
import runpy
import shutil
import signal
import subprocess
import tempfile
import time
import unittest
from datetime import UTC, datetime
from pathlib import Path
from typing import cast, final, override
from unittest import mock

SCRIPT = Path(__file__).resolve().parents[1] / "scripts/sync/restart-changed-agents.py"
DOMAIN = f"gui/{os.getuid()}"
NEVER_RESTARTED = cast(
    "dict[str, str]", runpy.run_path(str(SCRIPT), run_name="listed")["NEVER_RESTARTED"]
)
HOUR = 3600
FAKE_LAUNCHCTL = """#!/bin/bash
printf '%s\\n' "$*" >> "$STATE/calls"
label=${2##*/}
case $1 in
  print) [[ -f $STATE/loaded/$label ]] || exit 113; cat "$STATE/loaded/$label" ;;
  bootout) rm -f "$STATE/loaded/$label" ;;
esac
"""
FAKE_PS = """#!/bin/bash
cat "$STATE/started/$4"
"""


@final
class RestartChangedAgentsTest(unittest.TestCase):
    @override
    def setUp(self) -> None:
        self.enterContext(
            mock.patch.dict(os.environ, {"GIT_CONFIG_GLOBAL": os.devnull})
        )
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name).resolve()
        self.home = root / "home"
        self.agents = self.home / "Library/LaunchAgents"
        self.agents.mkdir(parents=True)
        self.repo = self.home / "repo"
        self.repo.mkdir()
        self.state = root / "state"
        for folder in ("loaded", "started"):
            (self.state / folder).mkdir(parents=True)
        self.bin = root / "bin"
        self.bin.mkdir()
        for name, body in (("launchctl", FAKE_LAUNCHCTL), ("ps", FAKE_PS)):
            (self.bin / name).write_text(body)
            (self.bin / name).chmod(0o755)
        self.git("init", "--quiet")
        self.git("config", "user.name", "Test")
        self.git("config", "user.email", "test@example.com")
        self.now = time.time()
        self.processes = 100

    def git(self, *arguments: str) -> str:
        return subprocess.run(
            ["git", "-C", str(self.repo), *arguments],
            capture_output=True,
            text=True,
            check=True,
        ).stdout

    def agent(
        self,
        label: str,
        *,
        loaded: bool = True,
        started: float | None = None,
        process: int | None = None,
    ) -> Path:
        program = self.repo / f"{label}.sh"
        program.write_text("#!/bin/bash\nsleep 1000\n")
        plist = self.repo / f"{label}.plist"
        arguments = ["/bin/bash", "-c", f'exec "$HOME/repo/{label}.sh"']
        plist.write_bytes(
            plistlib.dumps({"Label": label, "ProgramArguments": arguments})
        )
        (self.agents / plist.name).symlink_to(plist)
        self.processes += 1
        pid = self.processes if process is None else process
        if loaded:
            running = f"\tpid = {pid}\n" if started is not None else ""
            (self.state / "loaded" / label).write_text(
                f"{DOMAIN}/{label} = {{\n\tstate = running\n{running}}}\n"
            )
        if started is not None:
            start = datetime.fromtimestamp(started, tz=UTC).astimezone()
            (self.state / "started" / str(pid)).write_text(
                start.strftime("%a %b %d %H:%M:%S %Y\n")
            )
        return program

    def deleted_program(self, *, under_wrapper: bool) -> tuple[int, Path]:
        copy = self.state / "removable-sleep"
        shutil.copy("/bin/sleep", copy)
        subprocess.run(
            ["codesign", "--force", "--sign", "-", str(copy)],
            capture_output=True,
            check=True,
        )
        command = (
            ["/bin/bash", "-c", f'"{copy}" 100; true']
            if under_wrapper
            else [str(copy), "100"]
        )
        process = subprocess.Popen(command, start_new_session=True)
        self.addCleanup(process.wait)
        self.addCleanup(os.killpg, process.pid, signal.SIGKILL)
        if under_wrapper:
            while (
                subprocess.run(
                    ["pgrep", "-x", "-P", str(process.pid), copy.name],
                    capture_output=True,
                    check=False,
                ).returncode
                != 0
            ):
                time.sleep(0.02)
        return process.pid, copy

    def commit(self, message: str) -> str:
        self.git("add", ".")
        self.git("commit", "--quiet", "-m", message)
        return self.git("rev-parse", "HEAD").strip()

    def written(self, path: Path, at: float) -> None:
        os.utime(path, (at, at))

    def restart(self, *arguments: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["/opt/homebrew/bin/python3", str(SCRIPT), *arguments],
            capture_output=True,
            text=True,
            check=False,
            env={
                "HOME": str(self.home),
                "PATH": f"{self.bin}:/usr/bin:/bin",
                "STATE": str(self.state),
            },
        )

    def calls(self) -> list[str]:
        listed = self.state / "calls"
        return (
            [
                call
                for call in listed.read_text().splitlines()
                if not call.startswith("print ")
            ]
            if listed.exists()
            else []
        )

    def test_a_running_agent_whose_committed_program_is_newer_than_it_restarts(
        self,
    ) -> None:
        program = self.agent("test.stale", started=self.now - HOUR)
        self.agent("test.current", started=self.now - HOUR)
        self.commit("agents")
        for path in self.repo.iterdir():
            self.written(path, self.now - 2 * HOUR)
        self.written(program, self.now)
        result = self.restart()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.calls(), [f"kickstart -k {DOMAIN}/test.stale"])
        self.assertIn("test.stale restarted", result.stderr)

    def test_an_agent_run_from_the_agents_snapshot_restarts_once_its_committed_file_is_newer(
        self,
    ) -> None:
        agents = self.home / "Code" / "agents"
        agents.mkdir(parents=True)
        for arguments in (
            ("init", "--quiet"),
            ("config", "user.name", "Test"),
            ("config", "user.email", "test@example.com"),
        ):
            subprocess.run(["git", "-C", str(agents), *arguments], check=True)
        program = agents / "watch.sh"
        program.write_text("#!/bin/bash\nsleep 1000\n")
        subprocess.run(["git", "-C", str(agents), "add", "."], check=True)
        subprocess.run(
            ["git", "-C", str(agents), "commit", "--quiet", "-m", "watch"], check=True
        )
        snapshots = self.home / ".local" / "share" / "agents"
        (snapshots / "abc123").mkdir(parents=True)
        (snapshots / "abc123" / "watch.sh").write_text(program.read_text())
        (snapshots / "current").symlink_to("abc123")
        plist = self.repo / "test.snapshot.plist"
        arguments = [
            "/bin/bash",
            "-c",
            'exec "$HOME/.local/share/agents/current/watch.sh"',
        ]
        plist.write_bytes(
            plistlib.dumps({"Label": "test.snapshot", "ProgramArguments": arguments})
        )
        (self.agents / plist.name).symlink_to(plist)
        self.processes += 1
        (self.state / "loaded" / "test.snapshot").write_text(
            f"{DOMAIN}/test.snapshot = {{\n\tstate = running\n\tpid = {self.processes}\n}}\n"
        )
        start = datetime.fromtimestamp(self.now - HOUR, tz=UTC).astimezone()
        (self.state / "started" / str(self.processes)).write_text(
            start.strftime("%a %b %d %H:%M:%S %Y\n")
        )
        self.commit("agent")
        self.written(plist, self.now - 2 * HOUR)
        self.written(program, self.now)
        result = self.restart()
        self.assertEqual(
            self.calls(), [f"kickstart -k {DOMAIN}/test.snapshot"], result.stderr
        )

    def test_an_uncommitted_edit_waits_for_its_commit(self) -> None:
        program = self.agent("test.editing", started=self.now - HOUR)
        self.commit("agent")
        self.written(self.repo / "test.editing.plist", self.now - 2 * HOUR)
        program.write_text("#!/bin/bash\nsleep 2000\n")
        result = self.restart()
        self.assertEqual((result.returncode, self.calls()), (0, []), result.stderr)
        self.commit("edit")
        result = self.restart()
        self.assertEqual(
            self.calls(), [f"kickstart -k {DOMAIN}/test.editing"], result.stderr
        )

    def test_a_running_agent_whose_plist_is_newer_is_loaded_again(self) -> None:
        self.agent("test.replanned", started=self.now - HOUR)
        self.commit("agent")
        self.written(self.repo / "test.replanned.sh", self.now - 2 * HOUR)
        result = self.restart()
        self.assertEqual(
            self.calls(),
            [
                f"bootout {DOMAIN}/test.replanned",
                f"bootstrap {DOMAIN} {self.agents / 'test.replanned.plist'}",
            ],
            result.stderr,
        )

    def test_an_idle_agent_is_loaded_again_only_when_the_pull_changed_its_plist(
        self,
    ) -> None:
        self.agent("test.daily")
        before = self.commit("agent")
        (self.repo / "test.daily.sh").write_text("#!/bin/bash\necho new\n")
        self.commit("program only")
        result = self.restart("--pulled", str(self.repo), before)
        self.assertEqual((result.returncode, self.calls()), (0, []), result.stderr)
        (self.repo / "test.daily.plist").write_bytes(
            plistlib.dumps(
                {
                    "Label": "test.daily",
                    "ProgramArguments": ["/bin/true"],
                    "StartInterval": 60,
                }
            )
        )
        self.commit("plist")
        result = self.restart("--pulled", str(self.repo), before)
        self.assertEqual(
            self.calls(),
            [
                f"bootout {DOMAIN}/test.daily",
                f"bootstrap {DOMAIN} {self.agents / 'test.daily.plist'}",
            ],
            result.stderr,
        )

    def test_an_agent_tyler_would_notice_restarting_is_only_listed_as_waiting(
        self,
    ) -> None:
        labels = [
            name for start in NEVER_RESTARTED for name in (start, f"{start}.instance")
        ]
        for label in labels:
            self.agent(label, started=self.now - HOUR)
        self.commit("agents")
        result = self.restart()
        self.assertEqual((result.returncode, self.calls()), (0, []), result.stderr)
        waiting = result.stdout.splitlines()
        self.assertEqual(len(waiting), len(labels))
        for label in labels:
            self.assertTrue(
                any(line.startswith(f"{label}, ") for line in waiting), label
            )
        self.assertIn(
            f"once Tyler agrees: launchctl bootout {DOMAIN}/com.tylerlaprade.kanata && launchctl bootstrap",
            result.stdout,
        )

    def test_the_job_running_this_and_unloaded_agents_are_left_alone(self) -> None:
        self.agent("test.sync", started=self.now - HOUR)
        self.agent("test.unloaded", loaded=False)
        self.commit("agents")
        result = self.restart("--leave", "test.sync")
        self.assertEqual((result.returncode, self.calls()), (0, []), result.stderr)

    def test_an_agent_the_pull_removed_is_left_for_the_link_sweep(self) -> None:
        self.agent("test.gone", loaded=False)
        self.agent("test.kept")
        before = self.commit("agents")
        (self.repo / "test.gone.plist").unlink()
        (self.repo / "test.kept.plist").write_bytes(
            plistlib.dumps(
                {
                    "Label": "test.kept",
                    "ProgramArguments": ["/bin/true"],
                    "StartInterval": 60,
                }
            )
        )
        self.commit("remove one agent and change another")
        result = self.restart("--pulled", str(self.repo), before)
        self.assertEqual(
            (result.returncode, self.calls()),
            (
                0,
                [
                    f"bootout {DOMAIN}/test.kept",
                    f"bootstrap {DOMAIN} {self.agents / 'test.kept.plist'}",
                ],
            ),
            result.stderr,
        )

    def run_removed_program_agent(
        self, label: str, *, under_wrapper: bool, delete: bool
    ) -> subprocess.CompletedProcess[str]:
        process, copy = self.deleted_program(under_wrapper=under_wrapper)
        self.agent(label, started=self.now - HOUR, process=process)
        self.commit("agent")
        for path in self.repo.iterdir():
            self.written(path, self.now - 2 * HOUR)
        if delete:
            copy.unlink()
        return self.restart()

    def test_an_agent_running_a_deleted_program_restarts_naming_it(self) -> None:
        result = self.run_removed_program_agent(
            "test.upgraded", under_wrapper=False, delete=True
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.calls(), [f"kickstart -k {DOMAIN}/test.upgraded"])
        self.assertIn("removable-sleep removed", result.stderr)

    def test_an_agent_running_a_program_still_on_disk_is_left_alone(self) -> None:
        result = self.run_removed_program_agent(
            "test.current", under_wrapper=False, delete=False
        )
        self.assertEqual((result.returncode, self.calls()), (0, []), result.stderr)

    def test_a_deleted_program_in_a_process_under_the_main_one_restarts_the_agent(
        self,
    ) -> None:
        result = self.run_removed_program_agent(
            "test.wrapped", under_wrapper=True, delete=True
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.calls(), [f"kickstart -k {DOMAIN}/test.wrapped"])
        self.assertIn("removable-sleep removed", result.stderr)

    def test_an_agent_tyler_would_notice_running_a_deleted_program_is_only_listed(
        self,
    ) -> None:
        result = self.run_removed_program_agent(
            "com.tylerlaprade.kanata", under_wrapper=False, delete=True
        )
        self.assertEqual((result.returncode, self.calls()), (0, []), result.stderr)
        self.assertRegex(
            result.stdout,
            rf"^com\.tylerlaprade\.kanata, .*runs .*removable-sleep, removed; once Tyler agrees: launchctl kickstart -k {re.escape(DOMAIN)}/com\.tylerlaprade\.kanata$",
        )


if __name__ == "__main__":
    unittest.main()
