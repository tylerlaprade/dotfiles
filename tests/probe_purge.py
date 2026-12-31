# Copyright (C) 2026 Tyler Laprade. SPDX-License-Identifier: GPL-3.0-only
from __future__ import annotations

import json
import os
import re
import signal
import subprocess
import sys
import tempfile
import unittest
import uuid
from compression import zstd
from pathlib import Path
from typing import IO, cast, final, override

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
        self.tabs: list[subprocess.Popen[str]] = []
        self.addCleanup(self.stop_tabs, self.tabs)
        self.fake("codex", 'echo "codex $*" >>"$CALLS"')
        self.fake("grok", 'echo "grok $*" >>"$CALLS"')
        self.fake(
            "rex",
            '[ "$3" = -s ] || { echo "block target not found" >&2; exit 3; }; '
            'if [ "$2" = call ]; then cat "$TABS/${4#block:}.json"; exit; fi; '
            'echo "rex $*" >>"$CALLS"; block=${5#block:}; '
            '[ -f "$TABS/$block" ] && kill "$(cat "$TABS/$block")"; exit 0',
        )
        self.fake("session-guard", 'echo "session-guard $*" >>"$CALLS"')
        self.fake("recall", 'echo "$*" >>"$CALLS.recall"; echo "Forgot $2"')
        self.fake("rex-path", 'echo "$REX"')
        self.rex = self.fake_bin / "rex"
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

    def stop_tabs(self, tabs: list[subprocess.Popen[str]]) -> None:
        for tab in tabs:
            tab.kill()
            _ = tab.wait()
            cast("IO[str]", tab.stdout).close()

    def environment(self) -> dict[str, str]:
        return {
            **os.environ,
            "HOME": str(self.home),
            "CODEX_HOME": str(self.home / ".codex"),
            "PATH": f"{self.fake_bin}:{os.environ['PATH']}",
            "CALLS": str(self.calls),
            "TABS": str(self.root / "tabs"),
            "REX": str(self.rex),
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
        meta = {"type": "session_meta", "payload": {"id": session, "cwd": folder}}
        (directory / f"rollout-2026-12-18T00-00-00-{session}.jsonl").write_text(
            json.dumps(meta) + "\n"
        )

    def add_grok(self, session: str, folder: str) -> None:
        encoded = folder.replace("/", "%2F")
        (self.home / ".grok" / "sessions" / encoded / session).mkdir(parents=True)

    def open_tab(
        self,
        harness: str,
        arguments: list[str],
        block: str | None,
        *,
        folder: Path | None = None,
        in_front: bool = True,
    ) -> None:
        program = self.root / "tab-programs" / harness / harness
        program.parent.mkdir(parents=True, exist_ok=True)
        program.write_text('import time\nprint("open", flush=True)\ntime.sleep(300)\n')
        environment = {
            name: value for name, value in os.environ.items() if name != "REX_BLOCK"
        }
        if block is not None:
            environment["REX_BLOCK"] = f"block:{block}"
        started_in = self.root / "probe" if folder is None else folder
        started_in.mkdir(exist_ok=True)
        tab = subprocess.Popen(
            [sys.executable, str(program), *arguments],
            cwd=started_in,
            env=environment,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
        )
        self.tabs.append(tab)
        self.assertEqual(cast("IO[str]", tab.stdout).readline(), "open\n")
        if block is not None:
            (self.root / "tabs" / block).write_text(str(tab.pid))
            foreground = {
                "pid": tab.pid if in_front else os.getpid(),
                "cwd": str(started_in),
            }
            (self.root / "tabs" / f"{block}.json").write_text(
                json.dumps({"foreground": foreground})
            )

    def guard(self, harness: str, session: str) -> None:
        records = self.home / ".config/session-guard/active-sessions.json"
        records.parent.mkdir(parents=True)
        row = {
            "tool": harness,
            "session_id": session,
            "pid": self.tabs[-1].pid,
            "directory": str(self.root / "probe"),
        }
        records.write_text(json.dumps([row]))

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

    def forgotten(self) -> list[str]:
        return Path(f"{self.calls}.recall").read_text().splitlines()

    def test_recall_forgets_a_claude_probe_once_it_is_purged(self) -> None:
        probe = self.root / "probe"
        self.add_project(probe)
        self.fake(
            "recall",
            f'[ -e "{self.transcripts(probe)}" ] && exit 1; echo "$*" >>"$CALLS.recall"; echo "Forgot $2"',
        )
        result = self.probe_purge(probe)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.forgotten(), [f"--forget {probe} --source claude"])
        self.assertIn(f"probe-purge: recall: Forgot {probe}", result.stdout)

    def test_recall_forgets_a_purged_codex_probe(self) -> None:
        session = str(uuid.uuid4())
        self.add_codex(session, str(self.root / "probe"))
        result = self.probe_purge("--codex", session)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.forgotten(), [f"--forget {session} --source codex"])

    def test_a_probe_already_gone_is_forgotten_only_in_temporary_folders(self) -> None:
        session = str(uuid.uuid4())
        result = self.probe_purge("--codex", session)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotEqual(self.forgotten(), [])
        for call in self.forgotten():
            self.assertIn(f"--forget {session} --source codex --project /", call)

    def test_a_probe_that_recall_still_holds_is_a_failure(self) -> None:
        probe = self.root / "probe"
        self.add_project(probe)
        self.fake("recall", 'echo "the index is busy" >&2; exit 4')
        result = self.probe_purge(probe)
        self.assertEqual(result.returncode, REFUSED)
        self.assertIn(f"recall still holds {probe}: the index is busy", result.stderr)

    def test_session_guard_forgets_a_claude_probe_before_the_purge(self) -> None:
        probe = self.root / "probe"
        self.add_project(probe)
        self.open_tab("claude", [], None)
        self.guard("claude", str(uuid.uuid4()))
        self.fake("session-guard", f'ls "{self.transcripts(probe)}" >>"$CALLS"')
        result = self.probe_purge(probe)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len(self.call_log()), 1)
        self.assertIn(".jsonl", self.call_log()[0])

    def test_keeps_a_probe_that_session_guard_would_bring_back(self) -> None:
        probe = self.root / "probe"
        self.add_project(probe)
        self.open_tab("claude", [], None)
        self.guard("claude", str(uuid.uuid4()))
        self.fake("session-guard", "exit 1")
        self.assertEqual(self.probe_purge(probe).returncode, REFUSED)
        self.assertTrue(self.transcripts(probe).exists())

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

    def worker_link(self, session: str) -> Path:
        setup = self.home / ".local/share/dotfiles/current/scripts/setup"
        setup.mkdir(parents=True, exist_ok=True)
        target = setup / "codex-worker.config.toml"
        target.touch()
        link = self.home / ".codex" / f"worker-{session}.config.toml"
        link.parent.mkdir(exist_ok=True)
        link.symlink_to(target)
        return link

    def test_codex_purge_removes_only_the_deleted_probes_profile(self) -> None:
        session = str(uuid.uuid4())
        self.add_codex(session, str(self.root / "probe"))
        link = self.worker_link(session)
        other = self.worker_link(str(uuid.uuid4()))
        result = self.probe_purge("--codex", session)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(link.is_symlink())
        self.assertTrue(other.is_symlink())
        self.assertTrue(other.is_file())

    def test_failed_or_unverified_purge_keeps_the_profile(self) -> None:
        session = str(uuid.uuid4())
        link = self.worker_link(session)
        self.assertEqual(self.probe_purge("--codex", session).returncode, 0)
        self.assertTrue(link.is_symlink())
        self.add_codex(session, str(self.root / "probe"))
        self.fake("codex", "exit 1")
        self.assertEqual(self.probe_purge("--codex", session).returncode, REFUSED)
        self.assertTrue(link.is_symlink())

    def test_expiry_refuses_early_invalid_or_combined_requests(self) -> None:
        session = str(uuid.uuid4())
        link = self.worker_link(session)
        cutoff = link.readlink().with_name("codex-worker-until")
        for value in (None, "4102444800", "0", "-1", "bad"):
            with self.subTest(value=value):
                if value is not None:
                    cutoff.write_text(value)
                result = self.probe_purge("--expire-codex-worker-profiles")
                self.assertEqual(result.returncode, REFUSED, result.stderr)
                self.assertIn("codex-worker-until", result.stderr)
                self.assertTrue(link.is_symlink())
        cutoff.write_text("1")
        result = self.probe_purge("--expire-codex-worker-profiles", "--codex", session)
        self.assertEqual(result.returncode, USAGE_ERROR)
        self.assertTrue(link.is_symlink())
        self.assertEqual(self.call_log(), [])

    def test_expiry_removes_only_canonical_owned_links_and_no_history(self) -> None:
        session = str(uuid.uuid4())
        self.add_codex(session, "/Users/tyler/Code/agents")
        link = self.worker_link(session)
        second = self.worker_link(str(uuid.uuid4()))
        target = link.readlink()
        target.with_name("codex-worker-until").write_text("1\n")
        kept = [
            link.with_suffix(".toml.bak"),
            link.with_name("worker-" + "a" * 36 + ".config.toml"),
            link.with_name("worker-AAAAAAAA-AAAA-AAAA-AAAA-AAAAAAAAAAAA.config.toml"),
            link.with_name("custom.config.toml"),
        ]
        for path in kept:
            path.symlink_to(target)
        alias = self.root / "alias"
        alias.symlink_to(target)
        foreign = link.with_name(f"worker-{uuid.uuid4()}.config.toml")
        foreign.symlink_to(alias)
        indirect = link.with_name(f"worker-{uuid.uuid4()}.config.toml")
        indirect.symlink_to(f"{target.parent}/./{target.name}")
        ordinary = link.with_name(f"worker-{uuid.uuid4()}.config.toml")
        ordinary.write_text("keep")
        (rollout,) = link.parent.rglob("*.jsonl")
        history = rollout.read_bytes()
        for _ in range(2):
            result = self.probe_purge("--expire-codex-worker-profiles")
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertFalse(link.is_symlink())
            self.assertFalse(second.is_symlink())
            self.assertTrue(target.is_file())
            for path in kept:
                self.assertEqual(path.readlink(), target)
            self.assertEqual(foreign.readlink(), alias)
            self.assertTrue(indirect.is_symlink())
            self.assertEqual(ordinary.read_text(), "keep")
            self.assertEqual(rollout.read_bytes(), history)
            self.assertEqual(self.call_log(), [])

    def test_deletes_a_codex_probe_and_closes_its_tab(self) -> None:
        session = str(uuid.uuid4())
        self.add_codex(session, str(self.root / "probe"))
        self.open_tab("codex", ["resume", session], "tab-one")
        tab = self.tabs[0]
        result = self.probe_purge("--codex", session)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            self.call_log(),
            [
                f"codex delete --force {session}",
                "rex block close -s block:tab-one block:tab-one",
            ],
        )
        self.assertIn("has ended", result.stdout)
        self.assertEqual(tab.wait(timeout=60), -signal.SIGTERM)

    def test_deletes_a_grok_probe_and_closes_its_tab(self) -> None:
        session = str(uuid.uuid4())
        self.add_grok(session, str(self.root / "probe"))
        self.open_tab("grok", ["--resume", session], "tab-two")
        tab = self.tabs[0]
        result = self.probe_purge("--grok", session)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            self.call_log(),
            [
                f"grok sessions delete {session}",
                "rex block close -s block:tab-two block:tab-two",
            ],
        )
        self.assertEqual(tab.wait(timeout=60), -signal.SIGTERM)

    def test_closes_the_tab_of_a_session_already_deleted(self) -> None:
        session = str(uuid.uuid4())
        self.open_tab("codex", ["resume", session], "tab-three")
        result = self.probe_purge("--codex", session)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("already gone", result.stdout)
        self.assertEqual(
            self.call_log(), ["rex block close -s block:tab-three block:tab-three"]
        )

    def test_leaves_the_tab_whose_own_program_only_started_the_probe(self) -> None:
        session = str(uuid.uuid4())
        self.add_codex(session, str(self.root / "probe"))
        self.open_tab("codex", ["exec", "resume", session], "caller", in_front=False)
        result = self.probe_purge("--codex", session)
        self.assertEqual(result.returncode, REFUSED)
        self.assertIn(f"still runs in pid {self.tabs[0].pid}", result.stderr)
        self.assertEqual(self.call_log(), [f"codex delete --force {session}"])
        self.assertIsNone(self.tabs[0].poll())

    def test_closes_the_tab_of_a_probe_started_without_its_id(self) -> None:
        session = str(uuid.uuid4())
        self.add_codex(session, str(self.root / "probe"))
        self.open_tab("codex", ["say ok"], "tab-new")
        self.guard("codex", session)
        result = self.probe_purge("--codex", session)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            self.call_log(),
            [
                f"session-guard forget {self.tabs[0].pid}",
                f"codex delete --force {session}",
                "rex block close -s block:tab-new block:tab-new",
            ],
        )

    def test_closes_the_tab_of_a_probe_that_only_its_folder_identifies(self) -> None:
        session = str(uuid.uuid4())
        self.add_codex(session, str(self.root / "probe"))
        self.open_tab("codex", ["say ok"], "tab-unknown")
        self.open_tab("codex", ["say ok"], "tab-other", folder=self.root / "other")
        result = self.probe_purge("--codex", session)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            self.call_log()[1:],
            ["rex block close -s block:tab-unknown block:tab-unknown"],
        )
        self.assertIsNone(self.tabs[1].poll())

    def test_leaves_two_probes_in_one_folder_that_nothing_tells_apart(self) -> None:
        session = str(uuid.uuid4())
        self.add_codex(session, str(self.root / "probe"))
        for block in ("tab-one", "tab-two"):
            self.open_tab("codex", ["say ok"], block)
        result = self.probe_purge("--codex", session)
        self.assertEqual(result.returncode, REFUSED)
        self.assertIn("nothing tells which runs", result.stderr)
        self.assertEqual(self.call_log(), [])
        for tab in self.tabs:
            self.assertIn(str(tab.pid), result.stderr)
            self.assertIsNone(tab.poll())

    def test_says_when_it_found_no_process_running_the_probe(self) -> None:
        session = str(uuid.uuid4())
        self.add_codex(session, str(self.root / "probe"))
        result = self.probe_purge("--codex", session)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("found no process running it", result.stdout)

    def test_leaves_the_tab_of_a_session_forked_from_the_probe(self) -> None:
        for harness, arguments, guarded in (
            ("codex", ["fork"], False),
            ("codex", ["fork"], True),
            ("grok", ["--fork-session", "--resume"], False),
        ):
            with self.subTest(harness=harness, guarded=guarded):
                self.setUp()
                session = str(uuid.uuid4())
                self.open_tab(harness, [*arguments, session], "forked")
                if guarded:
                    self.guard(harness, str(uuid.uuid4()))
                result = self.probe_purge(f"--{harness}", session)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(self.call_log(), [])
                self.assertIsNone(self.tabs[0].poll())

    def test_leaves_a_session_it_cannot_find_that_works_outside_a_temporary_folder(
        self,
    ) -> None:
        session = str(uuid.uuid4())
        self.open_tab("codex", ["resume", session], "working", folder=REPOSITORY)
        result = self.probe_purge("--codex", session)
        self.assertEqual(result.returncode, REFUSED)
        self.assertIn("working history, not a probe", result.stderr)
        self.assertEqual(self.call_log(), [])
        self.assertIsNone(self.tabs[0].poll())

    def test_reads_a_compressed_rollout(self) -> None:
        session = str(uuid.uuid4())
        self.add_codex(session, "/Users/tyler/Code/agents")
        (rollout,) = self.home.glob(".codex/sessions/*/*/*/*.jsonl")
        rollout.with_suffix(".jsonl.zst").write_bytes(
            zstd.compress(rollout.read_bytes())
        )
        rollout.unlink()
        result = self.probe_purge("--codex", session)
        self.assertEqual(result.returncode, REFUSED)
        self.assertIn("working history, not a probe", result.stderr)

    def test_deletes_nothing_when_the_rollout_names_no_folder(self) -> None:
        for line in ("", "{}\n", "[]\n", '{"payload": {}}\n', "not json\n"):
            with self.subTest(line=line):
                self.setUp()
                session = str(uuid.uuid4())
                self.add_codex(session, str(self.root / "probe"))
                (rollout,) = self.home.glob(".codex/sessions/*/*/*/*.jsonl")
                rollout.write_text(line)
                self.open_tab("codex", ["resume", session], "tab-empty")
                result = self.probe_purge("--codex", session)
                self.assertEqual(result.returncode, REFUSED)
                self.assertIn("names no folder", result.stderr)
                self.assertNotIn("Traceback", result.stderr)
                self.assertEqual(self.call_log(), [])

    def test_leaves_a_tab_running_another_session(self) -> None:
        session = str(uuid.uuid4())
        other = str(uuid.uuid4())
        self.add_codex(session, str(self.root / "probe"))
        self.open_tab("codex", ["resume", other], "tab-four")
        result = self.probe_purge("--codex", session)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.call_log(), [f"codex delete --force {session}"])
        self.assertIsNone(self.tabs[0].poll())

    def test_refuses_a_session_that_started_outside_a_temporary_folder_wherever_its_file_is(
        self,
    ) -> None:
        session = str(uuid.uuid4())
        self.add_codex(session, "/Users/tyler/Code/agents")
        day = self.home / ".codex/sessions/2026/12/18"
        doubled = day / "2026/12/18"
        doubled.mkdir(parents=True)
        (rollout,) = day.glob("*.jsonl")
        rollout.rename(doubled / rollout.name)
        link = self.worker_link(session)
        self.open_tab("codex", ["resume", session], "tab-five")
        result = self.probe_purge("--codex", session)
        self.assertEqual(result.returncode, REFUSED)
        self.assertIn("working history, not a probe", result.stderr)
        self.assertTrue(link.is_symlink())
        self.assertEqual(self.call_log(), [])
        self.assertIsNone(self.tabs[0].poll())

    def test_reports_a_process_that_runs_in_no_rex_tab(self) -> None:
        session = str(uuid.uuid4())
        self.add_codex(session, str(self.root / "probe"))
        link = self.worker_link(session)
        self.open_tab("codex", ["resume", session], None)
        result = self.probe_purge("--codex", session)
        self.assertEqual(result.returncode, REFUSED)
        self.assertIn("is not a Rex tab's own program", result.stderr)
        self.assertTrue(link.is_symlink())
        self.assertIsNone(self.tabs[0].poll())

    def test_closes_a_tab_from_a_session_without_rex_on_its_path(self) -> None:
        session = str(uuid.uuid4())
        self.open_tab("codex", ["resume", session], "tab-seven")
        self.rex = self.root / "Rex.app" / "rex"
        self.rex.parent.mkdir()
        (self.fake_bin / "rex").rename(self.rex)
        result = self.probe_purge("--codex", session)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(
            "rex block close -s block:tab-seven block:tab-seven", self.call_log()
        )

    def test_reports_a_tab_that_survives_its_close(self) -> None:
        session = str(uuid.uuid4())
        self.open_tab("codex", ["resume", session], "tab-six")
        self.fake(
            "rex",
            'if [ "$2" = call ]; then cat "$TABS/${4#block:}.json"; else echo "rex $*" >>"$CALLS"; fi',
        )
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
