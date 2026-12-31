"""Runs Git's agent-trailers hook on a message file, with a scratch home holding the session records and leads."""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from typing import TYPE_CHECKING, Protocol, cast, final, override
from unittest import mock

from scripts.agent_session import Harness, Session, current_session

if TYPE_CHECKING:
    from collections.abc import Callable

    from scripts.agent_session import Ancestor


class TrailerModule(Protocol):
    LEADS: Path
    current_session: Callable[[], Session | None]

    def add_trailers(self, message_file: str, *, names: bool = True) -> None: ...


def trailer_module() -> TrailerModule:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
    spec = spec_from_file_location("agent_trailers_test", HOOK.with_suffix(".py"))
    if spec is None or spec.loader is None:
        raise ImportError(HOOK)
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return cast("TrailerModule", module)


REPOSITORY = Path(__file__).resolve().parents[1]
HOOK = REPOSITORY / "scripts" / "agent-trailers.sh"
MARKS = frozenset(harness.mark for harness in Harness)
CLAUDE_PID = "4100"
RECORD = {
    "sessionId": "b627",
    "name": "Commit forensics",
    "cwd": "/Users/tyler/Code/dotfiles",
}
CLAUDE_TRAILERS = """Agent-Session: Commit forensics
Agent-Session-Id: b627
Agent-Lead: Bossman Pro
Agent-Harness: Claude Code
"""


@final
class AgentTrailersTest(unittest.TestCase):
    def test_a_native_id_used_as_the_session_name_keeps_both_exact_keys_once(
        self,
    ) -> None:
        self.write_leads("echo Bossman Pro")
        record = {**RECORD, "name": RECORD["sessionId"]}
        (self.home / ".claude/sessions" / f"{CLAUDE_PID}.json").write_text(
            json.dumps(record)
        )
        self.assertEqual(self.run_hook(("CLAUDE_PID", CLAUDE_PID)).returncode, 0)
        before = self.message.read_text()
        self.assertIn("Agent-Session: b627\n", before)
        self.assertIn("Agent-Session-Id: b627\n", before)
        self.assertEqual(self.run_hook(("CLAUDE_PID", CLAUDE_PID)).returncode, 0)
        self.assertEqual(self.message.read_text(), before)

    @override
    def setUp(self) -> None:
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.message = self.home / "COMMIT_EDITMSG"
        self.message.write_text("Fix the thing\n")
        sessions = self.home / ".claude" / "sessions"
        sessions.mkdir(parents=True)
        (sessions / f"{CLAUDE_PID}.json").write_text(json.dumps(RECORD))
        self.leads = (
            self.home
            / ".local"
            / "share"
            / "agents"
            / "current"
            / "bossman"
            / "bin"
            / "leads"
        )
        self.leads.parent.mkdir(parents=True)

    def write_leads(self, body: str) -> None:
        body = body.replace(
            "echo Bossman Pro",
            'printf \'{"sessionId":"%s","harness":"%s","owner":"Bossman Pro"}\\n\' "$2" "$4"',
        )
        self.leads.write_text(f"#!/bin/sh\n{body}\n")
        self.leads.chmod(0o755)

    def run_hook(
        self, *marks: tuple[str, str], raw: bool = False, names: bool = True
    ) -> subprocess.CompletedProcess[str]:
        environ = {
            name: value for name, value in os.environ.items() if name not in MARKS
        }
        environ.update({"HOME": str(self.home), **dict(marks)})
        if raw:
            return subprocess.run(
                [HOOK, self.message, "message"],
                env=environ,
                capture_output=True,
                text=True,
                check=False,
            )
        native = current_session(
            environ,
            lineage=lambda: iter(cast("tuple[Ancestor,...]", ())),
            claude_sessions=self.home / ".claude/sessions",
            codex_threads=self.home / ".codex/session_index.jsonl",
            opencode_db=self.home / ".local/share/opencode/opencode.db",
        )
        module = trailer_module()
        module.LEADS = self.leads
        output, error = io.StringIO(), io.StringIO()
        with (
            mock.patch.object(module, "current_session", return_value=native),
            redirect_stdout(output),
            redirect_stderr(error),
        ):
            module.add_trailers(str(self.message), names=names)
        return subprocess.CompletedProcess(
            [str(HOOK), str(self.message)], 0, output.getvalue(), error.getvalue()
        )

    def test_a_commit_with_no_agent_mark_is_left_alone(self) -> None:
        self.write_leads("echo Bossman Pro")
        self.assertEqual(self.run_hook().returncode, 0)
        self.assertEqual(self.message.read_text(), "Fix the thing\n")

    def test_an_agent_commit_names_its_session_lead_and_harness(self) -> None:
        self.write_leads(
            '[ "$*" = "resolve b627 --harness claude" ] && echo Bossman Pro'
        )
        self.assertEqual(self.run_hook(("CLAUDE_PID", CLAUDE_PID)).returncode, 0)
        self.assertEqual(
            self.message.read_text(), f"Fix the thing\n\n{CLAUDE_TRAILERS}"
        )

    def test_a_public_repository_gets_the_session_id_and_no_names(self) -> None:
        self.write_leads("echo Bossman Pro")
        self.assertEqual(
            self.run_hook(("CLAUDE_PID", CLAUDE_PID), names=False).returncode, 0
        )
        self.assertEqual(
            self.message.read_text(),
            "Fix the thing\n\nAgent-Session-Id: b627\nAgent-Harness: Claude Code\n",
        )

    def test_session_guard_asks_for_no_names_and_checks_for_leaks_and_its_own_check(
        self,
    ) -> None:
        shared = (REPOSITORY / ".gitconfig").read_text()
        self.assertIn(
            '[includeIf "gitdir:~/Code/session-guard/"]\n'
            "\tpath = ~/Code/dotfiles/.config/git/session-guard.gitconfig\n",
            shared,
        )
        configured = subprocess.run(
            [
                "git",
                "config",
                "--file",
                REPOSITORY / ".config/git/session-guard.gitconfig",
                "--list",
            ],
            capture_output=True,
            text=True,
            check=True,
        ).stdout.splitlines()
        self.assertEqual(
            configured,
            [
                "core.sshcommand=ssh -o ServerAliveInterval=15 -o ServerAliveCountMax=4",
                "hook.agent-trailers.command=~/.local/share/dotfiles/current/scripts/agent-trailers.sh --without-names",
                "hook.leak-check.event=pre-commit",
                "hook.leak-check.event=commit-msg",
                "hook.leak-check.command=~/.local/share/agents/current/bossman/bin/leak-check",
                "hook.push-tests.event=pre-push",
                "hook.push-tests.command=~/.local/share/dotfiles/current/scripts/push-tests.py",
            ],
        )

    def test_every_repository_checked_for_leaks_asks_for_no_names(self) -> None:
        shared = (REPOSITORY / ".gitconfig").read_text()
        checked = []
        for config in sorted((REPOSITORY / ".config/git").glob("*.gitconfig")):
            configured = subprocess.run(
                ["git", "config", "--file", config, "--list"],
                capture_output=True,
                text=True,
                check=True,
            ).stdout.splitlines()
            if not any(line.startswith("hook.leak-check.") for line in configured):
                continue
            checked.append(config.stem)
            with self.subTest(repository=config.stem):
                self.assertIn(
                    f'[includeIf "gitdir:~/Code/{config.stem}/"]\n'
                    f"\tpath = ~/Code/dotfiles/.config/git/{config.name}\n",
                    shared,
                )
                self.assertIn(
                    "hook.agent-trailers.command=~/.local/share/dotfiles/current/scripts/agent-trailers.sh --without-names",
                    configured,
                )
        self.assertEqual(
            checked,
            [
                "claude-title",
                "claude-tool-colors",
                "commit-fix",
                "cw",
                "fableplan",
                "limbic",
                "recall",
                "session-guard",
            ],
        )

    def test_the_playroom_check_runs_in_both_public_repositories(self) -> None:
        shared = (REPOSITORY / ".gitconfig").read_text()
        for name in ("abc-app", "dotfiles"):
            with self.subTest(repository=name):
                config = REPOSITORY / f".config/git/{name}.gitconfig"
                self.assertIn(
                    f'[includeIf "gitdir:~/Code/{name}/"]\n'
                    f"\tpath = ~/Code/dotfiles/.config/git/{config.name}\n",
                    shared,
                )
                configured = subprocess.run(
                    ["git", "config", "--file", config, "--list"],
                    capture_output=True,
                    text=True,
                    check=True,
                ).stdout.splitlines()
                self.assertLessEqual(
                    {
                        "hook.playroom-check.event=pre-commit",
                        "hook.playroom-check.event=commit-msg",
                        "hook.playroom-check.command=~/.local/share/agents/current/bossman/bin/leak-check --playroom",
                    },
                    set(configured),
                )

    def test_every_verified_harness_mark_reaches_the_trailers(self) -> None:
        self.write_leads("echo Bossman Pro")
        for harness in Harness:
            if harness.mark is None:
                continue
            with self.subTest(harness=harness.label):
                self.message.write_text("Fix the thing\n")
                self.run_hook((harness.mark, CLAUDE_PID))
                self.assertIn(
                    f"Agent-Harness: {harness.label}\n", self.message.read_text()
                )

    def test_an_unavailable_native_title_is_reported_instead_of_omitted(self) -> None:
        self.write_leads("echo Bossman Pro")
        self.assertEqual(
            self.run_hook(("GROK_SESSION_ID", "grok-thread")).returncode, 0
        )
        self.assertIn(
            "Agent-Session: unknown (Grok supplied no session name)\n",
            self.message.read_text(),
        )
        self.assertIn("Agent-Session-Id: grok-thread\n", self.message.read_text())

    def test_running_again_adds_no_second_copy(self) -> None:
        self.write_leads("echo Bossman Pro")
        self.run_hook(("CLAUDE_PID", CLAUDE_PID))
        self.run_hook(("CLAUDE_PID", CLAUDE_PID))
        self.assertEqual(
            self.message.read_text(), f"Fix the thing\n\n{CLAUDE_TRAILERS}"
        )

    def test_a_missing_agents_checkout_leaves_the_lead_unknown_and_commits(
        self,
    ) -> None:
        self.assertEqual(self.run_hook(("CLAUDE_PID", CLAUDE_PID)).returncode, 0)
        self.assertIn(
            f"Agent-Lead: unknown ({self.leads} did not run: No such file or directory)\n",
            self.message.read_text(),
        )

    def test_a_broken_leads_registry_leaves_the_lead_unknown_and_commits(self) -> None:
        self.write_leads(
            "echo 'leads.RegistryError: leads.json needs exactly one lead with no parent' >&2; exit 1"
        )
        self.assertEqual(self.run_hook(("CLAUDE_PID", CLAUDE_PID)).returncode, 0)
        self.assertIn(
            "Agent-Lead: unknown (leads resolve exited 1: leads.RegistryError: leads.json needs exactly one lead with no parent)\n",
            self.message.read_text(),
        )

    def test_same_native_id_in_another_harness_cannot_inherit_its_lead(self) -> None:
        self.write_leads(
            'printf \'%s\\n\' \'{"sessionId":"b627","harness":"codex","owner":"Bossman Pro"}\''
        )
        module = trailer_module()
        module.LEADS = self.leads
        with mock.patch.object(
            module,
            "current_session",
            return_value=Session("Grok", "b627", "Grok fixture", str(self.home)),
        ):
            module.add_trailers(str(self.message))
        self.assertIn("Agent-Harness: Grok\n", self.message.read_text())
        self.assertIn(
            "Agent-Lead: unknown (leads resolve did not verify",
            self.message.read_text(),
        )
        self.assertNotIn("Agent-Lead: Bossman Pro", self.message.read_text())

    def test_a_failure_to_write_the_trailers_is_reported_and_never_stops_the_commit(
        self,
    ) -> None:
        self.write_leads("echo Bossman Pro")
        self.message.unlink()
        result = self.run_hook(("CLAUDE_PID", CLAUDE_PID), raw=True)
        self.assertEqual(result.returncode, 0)
        self.assertIn(
            "agent-trailers: could not add the agent trailers; committing without them",
            result.stderr,
        )


if __name__ == "__main__":
    unittest.main()
