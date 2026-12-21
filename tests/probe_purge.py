# Copyright (C) 2026 Tyler Laprade. SPDX-License-Identifier: GPL-3.0-only
from __future__ import annotations

import json
import os
import re
import signal
import subprocess
import sys
import tempfile
import time
import unittest
import uuid
from pathlib import Path
from typing import cast, final, override

REPOSITORY = Path(__file__).resolve().parents[1]
PROBE_PURGE = REPOSITORY / "scripts" / "probe-purge.py"
REFUSED = 1
USAGE_ERROR = 2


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
        self.fake_bin = self.root / "bin"
        self.fake_bin.mkdir()
        self.calls = self.root / "calls.log"
        self.calls.touch()
        self.tabs: list[subprocess.Popen[bytes]] = []
        self.addCleanup(self.stop_tabs)
        self.fake("codex", 'echo "codex $*" >>"$CALLS"')
        self.fake("grok", 'echo "grok $*" >>"$CALLS"')
        self.fake(
            "rex",
            'echo "rex $*" >>"$CALLS"; block=${3#block:}; '
            '[ -f "$TABS/$block" ] && kill "$(cat "$TABS/$block")"; exit 0',
        )
        (self.root / "tabs").mkdir()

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

    def fake(self, name: str, body: str) -> None:
        path = self.fake_bin / name
        path.write_text(f"#!/bin/sh\n{body}\n")
        path.chmod(0o755)

    def stop_tabs(self) -> None:
        for tab in self.tabs:
            tab.kill()
            _ = tab.wait()

    def environment(self) -> dict[str, str]:
        return {
            **os.environ,
            "HOME": str(self.home),
            "PATH": f"{self.fake_bin}:{os.environ['PATH']}",
            "CALLS": str(self.calls),
            "TABS": str(self.root / "tabs"),
        }

    def probe_purge(self, *arguments: Path | str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [str(PROBE_PURGE), *map(str, arguments)],
            capture_output=True,
            text=True,
            env=self.environment(),
            check=False,
        )

    def call_log(self) -> list[str]:
        return self.calls.read_text().splitlines()

    def add_codex(self, session: str, folder: str) -> None:
        directory = self.home / ".codex" / "sessions" / "2026" / "12" / "18"
        directory.mkdir(parents=True, exist_ok=True)
        meta = {"type": "session_meta", "payload": {"cwd": folder}}
        (directory / f"rollout-2026-12-18T00-00-00-{session}.jsonl").write_text(
            json.dumps(meta) + "\n"
        )

    def add_grok(self, session: str, folder: str) -> None:
        encoded = folder.replace("/", "%2F")
        (self.home / ".grok" / "sessions" / encoded / session).mkdir(parents=True)

    def open_tab(self, harness: str, arguments: list[str], block: str | None) -> None:
        program = self.root / "tab-programs" / harness / harness
        program.parent.mkdir(parents=True, exist_ok=True)
        program.write_text("import time\ntime.sleep(300)\n")
        environment = {
            name: value for name, value in os.environ.items() if name != "REX_BLOCK"
        }
        if block is not None:
            environment["REX_BLOCK"] = f"block:{block}"
        tab = subprocess.Popen(
            [sys.executable, str(program), *arguments],
            env=environment,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        self.tabs.append(tab)
        if block is not None:
            (self.root / "tabs" / block).write_text(str(tab.pid))
        time.sleep(0.3)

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

    def test_deletes_a_codex_probe_and_closes_its_tab(self) -> None:
        session = str(uuid.uuid4())
        self.add_codex(session, str(self.root / "probe"))
        self.open_tab("codex", ["resume", session], "tab-one")
        tab = self.tabs[0]
        result = self.probe_purge("--codex", session)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            self.call_log(),
            [f"codex delete --force {session}", "rex block close block:tab-one"],
        )
        self.assertIn("has ended", result.stdout)
        self.assertEqual(tab.wait(timeout=5), -signal.SIGTERM)

    def test_deletes_a_grok_probe_and_closes_its_tab(self) -> None:
        session = str(uuid.uuid4())
        self.add_grok(session, str(self.root / "probe"))
        self.open_tab("grok", ["resume", session], "tab-two")
        tab = self.tabs[0]
        result = self.probe_purge("--grok", session)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            self.call_log(),
            [f"grok sessions delete {session}", "rex block close block:tab-two"],
        )
        self.assertEqual(tab.wait(timeout=5), -signal.SIGTERM)

    def test_closes_the_tab_of_a_session_already_deleted(self) -> None:
        session = str(uuid.uuid4())
        self.open_tab("codex", ["resume", session], "tab-three")
        result = self.probe_purge("--codex", session)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("already gone", result.stdout)
        self.assertEqual(self.call_log(), ["rex block close block:tab-three"])

    def test_leaves_a_tab_running_another_session(self) -> None:
        session = str(uuid.uuid4())
        other = str(uuid.uuid4())
        self.add_codex(session, str(self.root / "probe"))
        self.open_tab("codex", ["resume", other], "tab-four")
        result = self.probe_purge("--codex", session)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.call_log(), [f"codex delete --force {session}"])
        self.assertIsNone(self.tabs[0].poll())

    def test_refuses_a_session_that_started_outside_a_temporary_folder(self) -> None:
        session = str(uuid.uuid4())
        self.add_codex(session, "/Users/tyler/Code/agents")
        self.open_tab("codex", ["resume", session], "tab-five")
        result = self.probe_purge("--codex", session)
        self.assertEqual(result.returncode, REFUSED)
        self.assertIn("working history, not a probe", result.stderr)
        self.assertEqual(self.call_log(), [])
        self.assertIsNone(self.tabs[0].poll())

    def test_reports_a_process_that_runs_in_no_rex_tab(self) -> None:
        session = str(uuid.uuid4())
        self.add_codex(session, str(self.root / "probe"))
        self.open_tab("codex", ["resume", session], None)
        result = self.probe_purge("--codex", session)
        self.assertEqual(result.returncode, REFUSED)
        self.assertIn("is in no Rex tab", result.stderr)
        self.assertIsNone(self.tabs[0].poll())

    def test_reports_a_tab_that_survives_its_close(self) -> None:
        session = str(uuid.uuid4())
        self.open_tab("codex", ["resume", session], "tab-six")
        self.fake("rex", 'echo "rex $*" >>"$CALLS"; exit 0')
        result = self.probe_purge("--codex", session)
        self.assertEqual(result.returncode, REFUSED)
        self.assertIn("still runs in pid", result.stderr)

    def test_refuses_a_malformed_session_id(self) -> None:
        result = self.probe_purge("--codex", "not-an-id")
        self.assertEqual(result.returncode, REFUSED)
        self.assertIn("is not a codex session id", result.stderr)

    def test_prints_usage_for_a_harness_without_an_id(self) -> None:
        result = self.probe_purge("--grok")
        self.assertEqual(result.returncode, USAGE_ERROR)
        self.assertIn("Usage: probe-purge", result.stderr)


if __name__ == "__main__":
    unittest.main()
