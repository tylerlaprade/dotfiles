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
import sys
import tempfile
import time
import unittest
from datetime import UTC, datetime
from pathlib import Path
from typing import cast, final, override
from unittest import mock

from scripts.sync import launch_agents
from tests.lib.git_config import TEST_GIT_CONFIG

REPOSITORY = Path(__file__).resolve().parents[1]
SCRIPT = REPOSITORY / "scripts/sync/restart-changed-agents.py"
sys.path.insert(0, str(SCRIPT.parent))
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
  bootstrap)
    [[ ! -f $STATE/refuse ]] || { echo "Input/output error" >&2; exit 5; }
    label=${3##*/}
    label=${label%.plist}
    cp "$STATE/next/$label" "$STATE/loaded/$label"
    ;;
esac
"""
FAKE_PS = """#!/bin/bash
cat "$STATE/started/$4"
"""


def shown(job: dict[str, object], process: int | None) -> str:
    """What launchctl print shows for a job, cut to the lines launch_agents.py reads, with their real layout."""
    lines = ["gui/502/x = {", "\tstate = running"]
    lines += ["\targuments = {"]
    lines += [f"\t\t{word}" for word in cast("list[str]", job["ProgramArguments"])]
    lines += ["\t}", ""]
    if "StandardOutPath" in job:
        lines += [f"\tstdout path = {job['StandardOutPath']}"]
    lines += ["\tenvironment = {", "\t\tOSLogRateLimit => 64"]
    variables = cast("dict[str, str]", job.get("EnvironmentVariables", {}))
    lines += [f"\t\t{name} => {value}" for name, value in variables.items()]
    lines += [f"\t\tXPC_SERVICE_NAME => {job['Label']}", "\t}", ""]
    lines += [f"\tminimum runtime = {job.get('ThrottleInterval', 10)}"]
    if "SoftResourceLimits" in job:
        limits = cast("dict[str, int]", job["SoftResourceLimits"])
        lines += ["\tresource limits = {"]
        lines += [f"\t\tmaxfiles (soft) => {limits['NumberOfFiles']}", "\t}", ""]
    if process is not None:
        lines += [f"\tpid = {process}"]
    if "StartCalendarInterval" in job:
        fields = cast("dict[str, int]", job["StartCalendarInterval"])
        lines += ["\tevent triggers = {", f"\t\t{job['Label']}.268435479 => {{"]
        lines += ["\t\t\tkeepalive = 0", "\t\t\tdescriptor = {"]
        lines += [f'\t\t\t\t"{name}" => {value}' for name, value in fields.items()]
        lines += ["\t\t\t}", "\t\t}", "\t}"]
    if "WatchPaths" in job:
        paths = cast("list[str]", job["WatchPaths"])
        lines += ['\t\t\t\t"WatchPaths" => [']
        lines += [f'\t\t\t\t\t{at} = "{path}"' for at, path in enumerate(paths)]
        lines += ["\t\t\t\t]"]
    if isinstance(job.get("KeepAlive"), dict):
        kept = cast("dict[str, dict[str, bool]]", job["KeepAlive"])
        lines += ['\t\t\t\t"PathState" => {']
        lines += [
            f'\t\t\t\t\t"{path}" => {"true" if there else "false"}'
            for path, there in kept["PathState"].items()
        ]
        lines += ["\t\t\t\t}"]
    lines += ["\tspawn type = daemon (3)"]
    if "StartInterval" in job:
        lines += [f"\trun interval = {job['StartInterval']} seconds"]
    held = [
        shown_as
        for shown_as, key in (("keepalive", "KeepAlive"), ("runatload", "RunAtLoad"))
        if job.get(key) is True
    ]
    lines += ["", f"\tproperties = {' | '.join([*held, 'inferred program'])}", "}"]
    return "\n".join(lines) + "\n"


@final
class RestartChangedAgentsTest(unittest.TestCase):
    @override
    def setUp(self) -> None:
        self.enterContext(
            mock.patch.dict(os.environ, {"GIT_CONFIG_GLOBAL": TEST_GIT_CONFIG})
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
        for folder in ("loaded", "started", "next"):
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
        settings: dict[str, object] | None = None,
    ) -> Path:
        program = self.repo / f"{label}.sh"
        program.write_text("#!/bin/bash\nsleep 1000\n")
        plist = self.repo / f"{label}.plist"
        arguments = ["/bin/bash", "-c", f'exec "$HOME/repo/{label}.sh"']
        job: dict[str, object] = {
            "Label": label,
            "ProgramArguments": arguments,
            **(settings if settings is not None else {}),
        }
        plist.write_bytes(plistlib.dumps(job))
        (self.agents / plist.name).symlink_to(plist)
        self.processes += 1
        pid = self.processes if process is None else process
        (self.state / "next" / label).write_text(shown(job, None))
        if loaded:
            (self.state / "loaded" / label).write_text(
                shown(job, pid if started is not None else None)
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

    def replan(self, label: str, **settings: object) -> None:
        plist = self.repo / f"{label}.plist"
        job = cast("dict[str, object]", plistlib.loads(plist.read_bytes()))
        job |= settings
        plist.write_bytes(plistlib.dumps(job))
        (self.state / "next" / label).write_text(shown(job, None))

    def loaded_again(self, label: str) -> list[str]:
        return [
            f"bootout {DOMAIN}/{label}",
            f"bootstrap {DOMAIN} {self.agents / f'{label}.plist'}",
        ]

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

    def snapshot_agent(self, committed: float) -> Path:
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
        at = f"{int(committed)} +0000"
        subprocess.run(
            ["git", "-C", str(agents), "commit", "--quiet", "-m", "watch"],
            check=True,
            env={**os.environ, "GIT_COMMITTER_DATE": at},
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
        job: dict[str, object] = {
            "Label": "test.snapshot",
            "ProgramArguments": arguments,
        }
        plist.write_bytes(plistlib.dumps(job))
        (self.agents / plist.name).symlink_to(plist)
        self.processes += 1
        (self.state / "loaded" / "test.snapshot").write_text(shown(job, self.processes))
        start = datetime.fromtimestamp(self.now - HOUR, tz=UTC).astimezone()
        (self.state / "started" / str(self.processes)).write_text(
            start.strftime("%a %b %d %H:%M:%S %Y\n")
        )
        self.commit("agent")
        self.written(plist, self.now - 2 * HOUR)
        return program

    def test_an_agent_run_from_the_agents_snapshot_restarts_once_its_committed_file_is_newer(
        self,
    ) -> None:
        for label, written, committed in (
            ("pulled after it started", self.now, self.now - 2 * HOUR),
            (
                "saved before it started and committed after",
                self.now - 2 * HOUR,
                self.now,
            ),
        ):
            with self.subTest(label):
                self.setUp()
                self.written(self.snapshot_agent(committed), written)
                result = self.restart()
                self.assertEqual(
                    self.calls(),
                    [f"kickstart -k {DOMAIN}/test.snapshot"],
                    result.stderr,
                )

    def test_an_agent_started_from_the_newest_snapshot_is_left_alone(self) -> None:
        earlier = self.now - 2 * HOUR
        self.written(self.snapshot_agent(earlier), earlier)
        result = self.restart()
        self.assertEqual((result.returncode, self.calls()), (0, []), result.stderr)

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

    def test_an_agent_launchd_holds_with_other_settings_is_loaded_again(self) -> None:
        cases: list[tuple[str, dict[str, object], dict[str, object]]] = [
            ("test.hours", {"StartInterval": 60}, {"StartInterval": 90}),
            (
                "test.calendar",
                {"StartCalendarInterval": {"Hour": 4, "Minute": 30}},
                {"StartCalendarInterval": {"Hour": 4, "Minute": 45}},
            ),
            ("test.watch", {"WatchPaths": ["/a", "/b"]}, {"WatchPaths": ["/a"]}),
            ("test.log", {"StandardOutPath": "/a"}, {"StandardOutPath": "/b"}),
            ("test.command", {}, {"ProgramArguments": ["/bin/true"]}),
            ("test.login", {}, {"RunAtLoad": True}),
            (
                "test.kept",
                {"KeepAlive": {"PathState": {"/a": False}}},
                {"KeepAlive": {"PathState": {"/a": True}}},
            ),
            ("test.pause", {}, {"ThrottleInterval": 30}),
            (
                "test.path",
                {"EnvironmentVariables": {"PATH": "/bin"}},
                {"EnvironmentVariables": {"PATH": "/usr/bin"}},
            ),
            (
                "test.files",
                {"SoftResourceLimits": {"NumberOfFiles": 256}},
                {"SoftResourceLimits": {"NumberOfFiles": 10240}},
            ),
        ]
        for label, before, after in cases:
            with self.subTest(label):
                self.setUp()
                self.agent(label, settings=before)
                self.commit("agent")
                result = self.restart()
                self.assertEqual(
                    (result.returncode, self.calls()), (0, []), result.stderr
                )
                self.replan(label, **after)
                result = self.restart()
                self.assertEqual(self.calls(), [], "an uncommitted edit waits")
                self.commit("plist")
                result = self.restart()
                self.assertEqual(self.calls(), self.loaded_again(label), result.stderr)

    def test_a_running_agent_kept_alive_is_loaded_again_when_its_plist_changed(
        self,
    ) -> None:
        self.agent("test.kept", started=self.now - HOUR, settings={"KeepAlive": True})
        self.replan("test.kept", ThrottleInterval=30)
        self.commit("agent")
        self.written(self.repo / "test.kept.sh", self.now - 2 * HOUR)
        result = self.restart()
        self.assertEqual(self.calls(), self.loaded_again("test.kept"), result.stderr)

    def test_a_scheduled_job_is_not_cut_off_while_it_runs(self) -> None:
        self.agent("test.code", started=self.now - HOUR, settings={"StartInterval": 60})
        self.agent(
            "test.plist", started=self.now - HOUR, settings={"StartInterval": 60}
        )
        self.replan("test.plist", StartInterval=90)
        self.commit("agents")
        result = self.restart()
        self.assertEqual((result.returncode, self.calls()), (0, []), result.stderr)

    def test_an_agent_left_unloaded_by_a_failed_load_is_loaded_on_the_next_run(
        self,
    ) -> None:
        self.agent("test.daily", settings={"StartInterval": 60})
        self.replan("test.daily", StartInterval=90)
        self.commit("agent")
        (self.state / "refuse").touch()
        result = self.restart()
        self.assertEqual(result.returncode, 1)
        self.assertIn("Input/output error", result.stderr)
        (self.state / "refuse").unlink()
        (self.state / "calls").unlink()
        result = self.restart()
        self.assertEqual(
            (result.returncode, self.calls()),
            (0, self.loaded_again("test.daily")[1:]),
            result.stderr,
        )
        (self.state / "calls").unlink()
        self.assertEqual((self.restart().returncode, self.calls()), (0, []))

    def test_an_agent_that_still_differs_once_loaded_again_fails_the_run(self) -> None:
        self.agent("test.misread")
        current = (self.state / "next/test.misread").read_text()
        self.replan("test.misread", ThrottleInterval=30)
        (self.state / "next/test.misread").write_text(current)
        self.commit("agent")
        result = self.restart()
        self.assertEqual(result.returncode, 1)
        self.assertIn("still shows another ThrottleInterval", result.stderr)

    def test_an_agent_unloaded_by_hand_stays_unloaded(self) -> None:
        self.agent("test.daily", settings={"StartInterval": 60})
        self.replan("test.daily", StartInterval=90)
        self.commit("agent")
        self.assertEqual(self.restart().returncode, 0)
        (self.state / "loaded/test.daily").unlink()
        (self.state / "calls").unlink()
        self.assertEqual((self.restart().returncode, self.calls()), (0, []))

    def test_only_the_named_agent_is_looked_at(self) -> None:
        for label in ("test.sync", "test.other"):
            self.agent(label, settings={"StartInterval": 60})
            self.replan(label, StartInterval=90)
        self.commit("agents")
        result = self.restart("--only", "test.sync")
        self.assertEqual(self.calls(), self.loaded_again("test.sync"), result.stderr)

    def test_every_agent_in_the_repo_has_only_settings_the_comparison_knows(
        self,
    ) -> None:
        plists = list(REPOSITORY.glob("LaunchAgents/**/*.plist"))
        self.assertGreater(len(plists), 0)
        for plist in plists:
            with self.subTest(plist.name):
                job = cast("dict[str, object]", plistlib.loads(plist.read_bytes()))
                self.assertGreater(len(launch_agents.outdated(job, "")), 0)

    def test_an_agent_tyler_would_notice_restarting_is_only_listed_as_waiting(
        self,
    ) -> None:
        labels = [
            name for start in NEVER_RESTARTED for name in (start, f"{start}.instance")
        ]
        for label in labels:
            self.agent(label, started=self.now - HOUR)
        self.replan("com.tylerlaprade.kanata", ThrottleInterval=30)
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

    def test_the_charm_service_restarts_by_itself_only_while_no_charm_is_paired(
        self,
    ) -> None:
        label = "com.tylerlaprade.bossman-mini"
        self.agent(label, started=self.now - HOUR)
        self.commit("agent")
        opencharm = self.bin / "opencharm"
        cases: list[tuple[str, list[str]]] = [
            ("echo 'desk charm connected'", []),
            ("echo 'No charms paired yet.'; exit 1", []),
            (
                "echo 'No charms paired yet. Start one and run: opencharm pair <code>'",
                [f"kickstart -k {DOMAIN}/{label}"],
            ),
        ]
        for answer, calls in cases:
            with self.subTest(answer=answer):
                opencharm.write_text(f"#!/bin/bash\n{answer}\n")
                opencharm.chmod(0o755)
                result = self.restart()
                self.assertEqual(self.calls(), calls, result.stderr)
                self.assertEqual("once Tyler agrees" in result.stdout, calls == [])

    def test_the_job_running_this_and_unloaded_agents_are_left_alone(self) -> None:
        self.agent("test.sync", started=self.now - HOUR)
        self.agent("test.unloaded", loaded=False)
        self.commit("agents")
        result = self.restart("--leave", "test.sync")
        self.assertEqual((result.returncode, self.calls()), (0, []), result.stderr)

    def test_an_agent_whose_plist_left_the_repo_is_left_for_the_link_sweep(
        self,
    ) -> None:
        self.agent("test.gone")
        self.commit("agent")
        (self.repo / "test.gone.plist").unlink()
        self.commit("remove it")
        result = self.restart()
        self.assertEqual((result.returncode, self.calls()), (0, []), result.stderr)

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
